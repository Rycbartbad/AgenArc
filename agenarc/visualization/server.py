"""
Visualization Server

HTTP + WebSocket server for the AgenArc Web Studio.
Delegates HTTP/WS transport, graph CRUD, and bundle file I/O to focused modules
and observes engine execution cleanly via ExecutionHook (no monkey-patching).
"""

import asyncio
import contextlib
import datetime
import json
import logging
import os
import re
import secrets
import time
import uuid
from pathlib import Path
from typing import Any
from urllib.parse import parse_qs, urlparse

from agenarc.engine.executor import ExecutionEngine, ExecutionMode, NodeStatus
from agenarc.engine.hooks import ExecutionHook
from agenarc.engine.state import StateManager
from agenarc.operators.schema_export import export_operator_catalog
from agenarc.runtime import AgentRuntime, install_proactor_disconnect_filter, parse_execution_mode
from agenarc.visualization.bundle_api import (
    build_bundle_tree,
    read_bundle_file,
    repack_agrc_archive,
    save_bundle_file,
    validate_bundle_path,
)
from agenarc.visualization.events import ExecutionEvent, ExecutionEventEmitter
from agenarc.visualization.graph_api import (
    get_graph_dict,
    load_sub_graph_into_engine,
    node_to_dict,
    persist_graph,
    save_graph_from_frontend,
    validate_graph_dict,
)
from agenarc.visualization.http_utils import (
    is_allowed_origin,
    is_authorized,
    json_response,
    read_http_request,
    websocket_accept,
    ws_close_frame,
    ws_frame,
    ws_pong_frame,
)
from agenarc.visualization.state import GraphStateTracker

logger = logging.getLogger(__name__)

STATIC_MIME_MAP: dict[str, str] = {
    ".html": "text/html",
    ".css": "text/css",
    ".js": "application/javascript",
    ".json": "application/json",
    ".svg": "image/svg+xml",
    ".png": "image/png",
}


def _compact_ws_value(
    value: Any, max_str: int = 16384, max_items: int = 50, max_depth: int = 12, _depth: int = 0
) -> Any:
    """Cap WebSocket event payload sizes so high-frequency node updates never pile up multi-MB blobs."""
    if isinstance(value, str):
        return value[:max_str] + f"... [truncated {len(value) - max_str} chars]" if len(value) > max_str else value
    if _depth >= max_depth:
        return f"<{type(value).__name__} len={len(value)}>" if isinstance(value, (dict, list)) else value
    if isinstance(value, dict):
        return {k: _compact_ws_value(v, max_str, max_items, max_depth, _depth + 1) for k, v in value.items()}
    if isinstance(value, list):
        out = [_compact_ws_value(x, max_str, max_items, max_depth, _depth + 1) for x in value[:max_items]]
        if len(value) > max_items:
            out.append(f"... (+{len(value) - max_items} more items)")
        return out
    return value


class LiveBuffer:
    """Line buffer for real-time log capture during serve mode."""

    def __init__(self, max_lines: int = 2000) -> None:
        self._lines: list[str] = []
        self._max_lines = max_lines

    def write(self, text: str) -> None:
        if text:
            self._lines.append(text)
            if len(self._lines) > self._max_lines:
                self._lines = self._lines[-self._max_lines :]

    def flush(self) -> None:
        pass

    def get_since(self, index: int) -> list[str]:
        return self._lines[index:]

    @property
    def length(self) -> int:
        return len(self._lines)


class _ServeLogHandler(logging.Handler):
    """Scoped logging handler capturing AgenArc logs into LiveBuffer without touching sys.stdout."""

    def __init__(self, buffer: LiveBuffer) -> None:
        super().__init__()
        self._buffer = buffer

    def emit(self, record: logging.LogRecord) -> None:
        with contextlib.suppress(Exception):
            self._buffer.write(self.format(record) + "\n")


class _VisualizationHook(ExecutionHook):
    """Native ExecutionHook bridging ExecutionEngine events into StateTracker, EventEmitter, SSE & WebSocket."""

    def __init__(self, server: "VisualizationServer") -> None:
        self._server = server

    async def on_execution_start(self, execution_id: str) -> None:
        self._server._state_tracker.start_execution(execution_id)
        self._server._event_emitter.emit_execution_start(execution_id)
        await self._server._push_live_event(ExecutionEvent.EXECUTION_START.value, "", {"executionId": execution_id})

    async def on_execution_end(self, execution_id: str, status: str) -> None:
        self._server._state_tracker.end_execution(status)
        self._server._event_emitter.emit_execution_end(execution_id, status)
        await self._server._push_live_event(
            ExecutionEvent.EXECUTION_END.value, "", {"executionId": execution_id, "status": status}
        )

    async def on_node_start(self, node_id: str, execution_id: str) -> None:
        self._server._state_tracker.update_node_status(node_id, NodeStatus.RUNNING)
        self._server._event_emitter.emit_node_start(node_id, execution_id)
        await self._server._push_live_event(
            ExecutionEvent.NODE_START.value, node_id, {"nodeId": node_id, "executionId": execution_id}
        )

    async def on_node_complete(self, node_id: str, execution_id: str, outputs: dict[str, Any]) -> None:
        self._server._state_tracker.update_node_status(node_id, NodeStatus.COMPLETED)
        self._server._state_tracker.record_node_output(node_id, outputs)
        self._server._event_emitter.emit_node_complete(node_id, execution_id, outputs)
        safe_data = _compact_ws_value({"nodeId": node_id, "executionId": execution_id, "outputs": outputs})
        await self._server._push_live_event(ExecutionEvent.NODE_COMPLETE.value, node_id, safe_data)

    async def on_node_error(self, node_id: str, execution_id: str, error: str) -> None:
        self._server._state_tracker.update_node_status(node_id, NodeStatus.FAILED)
        self._server._state_tracker.record_node_output(node_id, {"error": error})
        self._server._event_emitter.emit_node_error(node_id, execution_id, error)
        await self._server._push_live_event(
            ExecutionEvent.NODE_ERROR.value, node_id, {"nodeId": node_id, "executionId": execution_id, "error": error}
        )

    async def on_node_skip(self, node_id: str, execution_id: str) -> None:
        self._server._state_tracker.update_node_status(node_id, NodeStatus.SKIPPED)
        self._server._event_emitter.emit_node_skip(node_id, execution_id)
        await self._server._push_live_event(
            ExecutionEvent.NODE_SKIP.value, node_id, {"nodeId": node_id, "executionId": execution_id}
        )

    def on_context_update(self, global_state: dict[str, Any], local_states: dict[str, dict[str, Any]]) -> None:
        self._server._state_tracker.capture_context_snapshot(global_state, local_states)

    async def on_token_chunk(self, node_id: str, execution_id: str, chunk: str) -> None:
        if not chunk:
            return
        self._server._event_emitter.emit_llm_token(node_id, execution_id, chunk)
        await self._server._push_live_event(
            ExecutionEvent.LLM_TOKEN.value,
            node_id,
            {"nodeId": node_id, "executionId": execution_id, "chunk": chunk},
        )

    async def on_reasoning_chunk(self, node_id: str, execution_id: str, chunk: str) -> None:
        if not chunk:
            return
        self._server._event_emitter.emit_llm_reasoning(node_id, execution_id, chunk)
        await self._server._push_live_event(
            ExecutionEvent.LLM_REASONING.value,
            node_id,
            {"nodeId": node_id, "executionId": execution_id, "chunk": chunk},
        )


class VisualizationServer:
    """
    HTTP + WebSocket server for AgenArc visualization studio.
    """

    def __init__(
        self,
        engine: ExecutionEngine,
        host: str = "127.0.0.1",
        port: int = 8765,
        bundle_path: str | None = None,
        protocol_path: str | None = None,
        default_mode: str | ExecutionMode = ExecutionMode.ASYNC,
        source_archive: str | None = None,
    ):
        self.engine = engine
        self.host = host
        self.port = port
        self.bundle_path = bundle_path
        self._root_bundle_path = bundle_path
        self._source_archive = Path(source_archive).resolve() if source_archive else None
        self._protocol_path = protocol_path
        self._default_mode = parse_execution_mode(default_mode)
        self._ws_connections: set[Any] = set()
        self._ws_send_lock = asyncio.Lock()
        self._sse_writers: set[Any] = set()
        self._sse_send_lock = asyncio.Lock()
        self._ws_pending_tasks: set[asyncio.Task[Any]] = set()
        self._event_emitter = ExecutionEventEmitter()
        self._state_tracker = GraphStateTracker()
        self._running = False
        self._server: Any | None = None
        self._session_state: StateManager | None = None
        self._sessions: dict[str, StateManager] = {}
        self._active_session_id: str = "default"
        self._is_serving = False
        self._serve_status: dict[str, Any] = {"status": "stopped", "plugins": [], "error": None}
        self._last_event_result: dict[str, Any] | None = None
        self._event_seq = 0
        self._serve_buffer: LiveBuffer | None = None
        self._serve_log_handler: _ServeLogHandler | None = None
        self._serve_runtime: AgentRuntime | None = None
        self._auth_token = secrets.token_urlsafe(32)
        self._hook = _VisualizationHook(self)
        self._ws_listener: Any | None = None
        self._prev_loop_exception_handler: Any | None = None
        self._installed_loop: asyncio.AbstractEventLoop | None = None

    @property
    def _display_bundle_path(self) -> str | None:
        if self._source_archive:
            return str(self._source_archive)
        return str(self.bundle_path) if self.bundle_path else None

    def _read_manifest_meta(self) -> dict[str, str]:
        base = self._root_bundle_path or self.bundle_path
        if not base:
            return {"name": "", "description": "", "version": ""}
        mf_path = Path(base) / "manifest.json"
        if not mf_path.is_file():
            return {"name": "", "description": "", "version": ""}
        try:
            data = json.loads(mf_path.read_text(encoding="utf-8"))
            if not isinstance(data, dict):
                return {"name": "", "description": "", "version": ""}
            return {
                "name": str(data.get("name") or "").strip(),
                "description": str(data.get("description") or "").strip(),
                "version": str(data.get("version") or "").strip(),
            }
        except Exception:
            return {"name": "", "description": "", "version": ""}

    def _handle_chat_upload(self, data: dict[str, Any]) -> tuple[int, dict[str, Any]]:
        """Save a pasted or dropped chat attachment into the session uploads directory."""
        import base64
        import re
        import tempfile

        raw_name = str(data.get("filename") or "attachment.bin").strip()
        safe_name = re.sub(r"[^A-Za-z0-9._\-一-鿿]+", "_", Path(raw_name).name).strip("._") or "attachment.bin"
        b64_data = str(data.get("contentBase64") or "")
        if "," in b64_data and b64_data.startswith("data:"):
            b64_data = b64_data.split(",", 1)[1]
        try:
            raw_bytes = base64.b64decode(b64_data, validate=False)
        except Exception as e:
            return 400, {"error": f"Invalid base64 payload: {e}"}

        max_bytes = 10 * 1024 * 1024
        if len(raw_bytes) > max_bytes:
            return 413, {"error": "File exceeds 10MB upload limit"}

        session_id = re.sub(r"[^A-Za-z0-9._-]+", "_", str(data.get("sessionId") or "default")) or "default"
        try:
            store = self._get_memory_store()
            if store is not None and hasattr(store, "root"):
                agent_id = self._resolve_agent_id()
                upload_dir = Path(store.root) / agent_id / "sessions" / session_id / "_uploads"
            else:
                upload_dir = Path(tempfile.gettempdir()) / "agenarc_uploads" / session_id
            upload_dir.mkdir(parents=True, exist_ok=True)
            dest = upload_dir / safe_name
            if dest.exists():
                stem, suffix = dest.stem, dest.suffix
                idx = 1
                while dest.exists():
                    dest = upload_dir / f"{stem}_{idx}{suffix}"
                    idx += 1
            dest.write_bytes(raw_bytes)
            return 200, {
                "ok": True,
                "path": str(dest.resolve()),
            }
        except Exception as e:
            return 500, {"error": f"Failed to save upload: {e}"}

    def _get_chat_ui_config(self) -> dict[str, Any]:
        """Inspect bundle manifest (`ui.chat`) or auto-detect `ui/chat.html` / `ui/chat.js`."""
        base = self._root_bundle_path or self.bundle_path
        cfg: dict[str, Any] = {
            "displaySchemaVersion": "1.0",
            "defaultRenderer": "default",
            "bundleUi": None,
        }
        if not base:
            return cfg
        root = Path(base)
        entry_rel: str | None = None
        ui_name = "Custom Chat UI"
        auto_activate = True
        mf_path = root / "manifest.json"
        if mf_path.is_file():
            try:
                mf = json.loads(mf_path.read_text(encoding="utf-8"))
                ui_cfg = mf.get("ui") if isinstance(mf, dict) else None
                if isinstance(ui_cfg, dict):
                    chat_cfg = ui_cfg.get("chat")
                    if isinstance(chat_cfg, str) and chat_cfg.strip():
                        entry_rel = chat_cfg.strip()
                    elif isinstance(chat_cfg, dict):
                        entry_rel = str(chat_cfg.get("entry") or "").strip() or None
                        if chat_cfg.get("name"):
                            ui_name = str(chat_cfg["name"]).strip()
                        if "auto_activate" in chat_cfg:
                            auto_activate = bool(chat_cfg["auto_activate"])
                    if ui_cfg.get("default_renderer"):
                        cfg["defaultRenderer"] = str(ui_cfg["default_renderer"]).strip()
            except Exception:
                pass
        if not entry_rel:
            for cand in ("ui/chat.html", "ui/chat.js"):
                if (root / cand).is_file():
                    entry_rel = cand
                    break
        if entry_rel:
            norm_rel = entry_rel.lstrip("/")
            if norm_rel.startswith("ui/"):
                target = (root / norm_rel).resolve()
                ui_root = (root / "ui").resolve()
                try:
                    rel_under_ui = target.relative_to(ui_root).as_posix()
                    if target.is_file():
                        ext = target.suffix.lower()
                        ui_type = "html" if ext in (".html", ".htm") else ("js" if ext == ".js" else None)
                        if ui_type:
                            cfg["bundleUi"] = {
                                "type": ui_type,
                                "entry": norm_rel,
                                "url": f"/api/bundle-ui/{rel_under_ui}",
                                "name": ui_name,
                                "autoActivate": auto_activate,
                            }
                except ValueError:
                    pass
        return cfg

    def _serve_bundle_ui_file(self, rel_path: str, headers: dict[str, str] | None = None) -> bytes:
        base = self._root_bundle_path or self.bundle_path
        if not base:
            return self._json_response({"error": "No bundle loaded"}, status=404, headers=headers)
        ui_root = (Path(base) / "ui").resolve()
        clean_rel = urlparse(rel_path).path.lstrip("/")
        if not clean_rel or ".." in clean_rel.split("/"):
            return self._json_response({"error": "Invalid UI asset path"}, status=400, headers=headers)
        target = (ui_root / clean_rel).resolve()
        try:
            target.relative_to(ui_root)
        except ValueError:
            return self._json_response({"error": "Access denied"}, status=403, headers=headers)
        if not target.is_file():
            return self._json_response({"error": "UI asset not found"}, status=404, headers=headers)
        mime_map = {
            ".html": "text/html; charset=utf-8",
            ".htm": "text/html; charset=utf-8",
            ".js": "application/javascript; charset=utf-8",
            ".mjs": "application/javascript; charset=utf-8",
            ".css": "text/css; charset=utf-8",
            ".json": "application/json; charset=utf-8",
            ".svg": "image/svg+xml",
            ".png": "image/png",
            ".jpg": "image/jpeg",
            ".jpeg": "image/jpeg",
            ".woff2": "font/woff2",
        }
        ctype = mime_map.get(target.suffix.lower(), "application/octet-stream")
        body_bytes = target.read_bytes()
        resp_headers = (
            f"HTTP/1.1 200 OK\r\n"
            f"Content-Type: {ctype}\r\n"
            f"Content-Length: {len(body_bytes)}\r\n"
            f"Cache-Control: no-cache\r\n"
            f"Connection: close\r\n\r\n"
        ).encode()
        return resp_headers + body_bytes

    @property
    def event_emitter(self) -> ExecutionEventEmitter:
        return self._event_emitter

    @property
    def state_tracker(self) -> GraphStateTracker:
        return self._state_tracker

    def _bound_port(self) -> int:
        if self._server and getattr(self._server, "sockets", None):
            return int(self._server.sockets[0].getsockname()[1])
        return self.port

    async def start(self) -> None:
        """Start HTTP + WebSocket server and attach native ExecutionHook."""
        self._running = True
        loop = asyncio.get_running_loop()
        self._installed_loop = loop
        self._prev_loop_exception_handler = install_proactor_disconnect_filter(loop)
        self._attach_to_engine()
        self._server = await asyncio.start_server(self._handle_http, self.host, self.port)
        addr = self._server.sockets[0].getsockname()
        host_str = "127.0.0.1" if addr[0] == "::1" else (self.host if addr[0] == "::" else addr[0])
        logger.info("\n  [VISUALIZATION] Server started at http://%s:%s\n", host_str, addr[1])
        await self._server.serve_forever()

    async def stop(self) -> None:
        """Stop server, detach hooks, and clean up serve resources."""
        self._running = False
        self._detach_from_engine()
        self._stop_service()
        if self._installed_loop is not None and not self._installed_loop.is_closed():
            self._installed_loop.set_exception_handler(self._prev_loop_exception_handler)
            self._installed_loop = None
            self._prev_loop_exception_handler = None
        for ws in list(getattr(self, "_ws_connections", ())):
            with contextlib.suppress(Exception):
                ws.close()
        if hasattr(self, "_ws_connections"):
            self._ws_connections.clear()
        if self._server:
            try:
                self._server.close()
                if hasattr(self._server, "close_clients"):
                    self._server.close_clients()
                await asyncio.wait_for(self._server.wait_closed(), timeout=1.0)
            except (TimeoutError, asyncio.CancelledError):
                if hasattr(self._server, "abort_clients"):
                    with contextlib.suppress(Exception):
                        self._server.abort_clients()
            except (AttributeError, Exception) as e:
                logger.warning("Failed to close server socket on stop: %s", e)
            finally:
                self._server = None
        logger.info("[VISUALIZATION] Server stopped")

    def _attach_to_engine(self) -> None:
        """Register native ExecutionHook and broadcast execution events via WebSocket."""
        if hasattr(self.engine, "add_hook"):
            self.engine.add_hook(self._hook)

        def _on_execution_event(event_type: ExecutionEvent, data: dict[str, Any]) -> None:
            if not self._ws_connections:
                return
            ev_name = event_type.value if hasattr(event_type, "value") else str(event_type)
            # Streaming chunks are awaited directly in _VisualizationHook to guarantee strict ordering/flush
            if ev_name in (
                ExecutionEvent.EXECUTION_START.value,
                ExecutionEvent.EXECUTION_END.value,
                ExecutionEvent.NODE_START.value,
                ExecutionEvent.NODE_COMPLETE.value,
                ExecutionEvent.NODE_ERROR.value,
                ExecutionEvent.NODE_SKIP.value,
                ExecutionEvent.LLM_TOKEN.value,
                ExecutionEvent.LLM_REASONING.value,
            ):
                return
            # Drop non-critical node updates if WS broadcast queue is severely backpressured
            if len(self._ws_pending_tasks) >= 64 and ev_name in ("node:start", "node:complete"):
                return
            safe_data = _compact_ws_value(data) if ev_name == "node:complete" else data
            payload = {
                "type": ev_name,
                "nodeId": data.get("nodeId", ""),
                "data": safe_data,
                "timestamp": datetime.datetime.now().isoformat(),
            }
            try:
                loop = asyncio.get_running_loop()
            except RuntimeError:
                return
            task = loop.create_task(self.broadcast(payload))
            self._ws_pending_tasks.add(task)
            task.add_done_callback(self._ws_pending_tasks.discard)

        self._ws_listener = _on_execution_event
        self._event_emitter.add_listener(_on_execution_event)

    def _detach_from_engine(self) -> None:
        """Remove registered hook and WebSocket listener."""
        if hasattr(self.engine, "remove_hook"):
            self.engine.remove_hook(self._hook)
        if self._ws_listener is not None:
            self._event_emitter.remove_listener(self._ws_listener)
            self._ws_listener = None

    def _json_response(self, data: dict[str, Any], status: int = 200, headers: dict[str, str] | None = None) -> bytes:
        return json_response(
            data,
            status=status,
            headers=headers,
            server_host=self.host,
            bound_port=self._bound_port(),
            configured_port=self.port,
        )

    def _is_allowed_origin(self, origin: str) -> bool:
        return is_allowed_origin(origin, self.host, self._bound_port(), self.port)

    def _is_authorized(self, headers: dict[str, str]) -> bool:
        return is_authorized(headers, self._auth_token, self.host, self._bound_port(), self.port)

    async def _handle_http(self, reader: Any, writer: Any) -> None:
        """Handle incoming HTTP or WebSocket connection."""
        try:
            try:
                parsed_req = await read_http_request(reader)
            except ValueError:
                writer.write(self._json_response({"error": "Invalid Content-Length"}, status=400))
                await writer.drain()
                return
            except OverflowError:
                writer.write(self._json_response({"error": "Request body too large"}, status=413))
                await writer.drain()
                return

            if parsed_req is None:
                writer.close()
                return

            method, path, headers, body = parsed_req

            if method == "GET" and path == "/ws":
                await self._ws_upgrade(reader, writer, headers)
                return

            if method == "POST" and path == "/api/execute" and "text/event-stream" in headers.get("accept", "").lower():
                await self._handle_execute_sse(writer, headers, body)
                return

            response = await self._route_request(method, path, headers, body)
            writer.write(response)
            await writer.drain()
        except (ConnectionError, BrokenPipeError, EOFError) as conn_err:
            logger.debug("HTTP client disconnected: %s", conn_err)
        except Exception as e:
            try:
                writer.write(self._json_response({"error": str(e)}, status=500, headers={}))
                await writer.drain()
            except (ConnectionError, BrokenPipeError, OSError):
                pass
            except Exception as send_err:
                logger.warning("Failed to send error response: %s", send_err)
        finally:
            with contextlib.suppress(ConnectionError, OSError, RuntimeError):
                writer.close()

    async def _route_request(self, method: str, path: str, headers: dict[str, str], body: bytes) -> bytes:
        """Route HTTP requests to API handlers or static assets."""
        if method == "OPTIONS":
            origin = headers.get("origin", "")
            if origin and not self._is_allowed_origin(origin):
                return self._json_response({"error": "Origin not allowed"}, status=403, headers=headers)
            return self._json_response({"ok": True}, headers=headers)

        if method == "POST" and not self._is_authorized(headers):
            return self._json_response(
                {"error": "Unauthorized: missing or invalid X-AgenArc-Token"}, status=403, headers=headers
            )

        if method == "GET" and path == "/api/operators":
            catalog = export_operator_catalog(
                plugin_manager=getattr(self.engine, "plugin_manager", None),
            )
            return self._json_response(catalog, headers=headers)

        if method == "GET" and path == "/api/llm/providers":
            from agenarc.config import get_config
            from agenarc.operators.llm import _BUILTIN_PROVIDER_BASE_URLS

            cfg = get_config()
            configured = cfg.list_providers()
            providers_out: list[dict[str, Any]] = []
            seen_names: set[str] = set()
            for pname, pcfg in configured.items():
                seen_names.add(pname)
                providers_out.append(
                    {
                        "name": pname,
                        "baseUrl": pcfg.get("base_url") or _BUILTIN_PROVIDER_BASE_URLS.get(pname.lower(), ""),
                        "defaultModel": pcfg.get("default_model") or "",
                        "configured": True,
                        "hasApiKey": bool(pcfg.get("api_key")),
                    }
                )
            for pname, burl in _BUILTIN_PROVIDER_BASE_URLS.items():
                if pname not in seen_names:
                    providers_out.append(
                        {
                            "name": pname,
                            "baseUrl": burl,
                            "defaultModel": "",
                            "configured": False,
                            "hasApiKey": False,
                        }
                    )
            return self._json_response({"providers": providers_out}, headers=headers)

        if method == "GET" and (path == "/api/llm/models" or path.startswith("/api/llm/models?")):
            from agenarc.operators.llm import fetch_provider_models

            qs = parse_qs(urlparse(path).query)
            provider = str(qs.get("provider", [""])[0] or "").strip()
            base_url = str(qs.get("baseUrl", [""])[0] or "").strip() or None
            result = await asyncio.to_thread(fetch_provider_models, provider, base_url=base_url)
            return self._json_response(result, headers=headers)

        if method == "GET" and path == "/api/graph":
            return self._json_response(self._get_graph(), headers=headers)

        if method == "POST" and path == "/api/graph":
            data = json.loads(body) if body else {}
            return self._json_response(self._save_graph(data), headers=headers)

        if method == "POST" and path == "/api/script/infer":
            from agenarc.operators.builtin import infer_script_input_ports, infer_script_result_keys
            from agenarc.visualization.graph_api import resolve_script_source

            try:
                payload = json.loads(body) if body else {}
            except json.JSONDecodeError:
                payload = {}
            raw_script = str(payload.get("script") or "")
            entry_fn = str(payload.get("function") or "").strip() or None
            sub_path = str(payload.get("subPath") or "").strip().strip("/")
            roots: list[Any] = []
            base_bundle = self.bundle_path or getattr(self.engine, "_bundle_path", None)
            if base_bundle:
                broot = Path(base_bundle).resolve()
                if sub_path:
                    sub_dir = (broot / sub_path).resolve()
                    if sub_dir.is_relative_to(broot) and sub_dir.is_dir():
                        roots.append(sub_dir)
                roots.append(broot)
            resolved = resolve_script_source(raw_script, roots)
            return self._json_response(
                {
                    "inputs": infer_script_input_ports(resolved, entry_function=entry_fn),
                    "inferredResultKeys": infer_script_result_keys(resolved, entry_function=entry_fn),
                }
            )

        if method == "POST" and path == "/api/graph/validate":
            data = json.loads(body) if body else {}
            return self._json_response(
                validate_graph_dict(self.engine, data if data else None, self.bundle_path),
                headers=headers,
            )

        if method == "POST" and path == "/api/graph/load":
            data = json.loads(body) if body else {}
            sub_path = data.get("path", "")
            if not sub_path:
                return self._json_response({"error": "Missing path parameter"}, status=400, headers=headers)
            result = self._load_graph_from_sub_path(sub_path)
            status = 400 if "error" in result else 200
            return self._json_response(result, status=status, headers=headers)

        if method == "POST" and path == "/api/execute":
            data = json.loads(body) if body else {}
            result = await self._execute_graph(data)
            status = int(result.pop("_http_status", 200))
            return self._json_response(result, status=status, headers=headers)

        if method == "POST" and path == "/api/execute/stop":
            self._stop_execution()
            return self._json_response({"status": "stopped"}, headers=headers)

        if method == "GET" and (path == "/api/sessions" or path.startswith("/api/sessions?")):
            return self._json_response(self._list_persisted_sessions(), headers=headers)

        if method == "POST" and path == "/api/sessions/history":
            data = json.loads(body) if body else {}
            sid = (
                str(data.get("sessionId") or self._active_session_id or "default")
                if isinstance(data, dict)
                else "default"
            )
            res = await self._load_session_history_via_dry_run(sid)
            return self._json_response(res, headers=headers)

        if method == "POST" and path == "/api/sessions/rename":
            data = json.loads(body) if body else {}
            sid = str(data.get("sessionId") or "").strip() if isinstance(data, dict) else ""
            name = str(data.get("name") or "").strip() if isinstance(data, dict) else ""
            if not sid or not name:
                return self._json_response({"error": "sessionId and name are required"}, status=400, headers=headers)
            store = self._get_memory_store()
            store.save_session_name(agent_id=self._resolve_agent_id(), session_id=sid, session_name=name)
            return self._json_response({"status": "ok", "sessionId": sid, "name": name}, headers=headers)

        if method == "POST" and path == "/api/sessions/delete":
            data = json.loads(body) if body else {}
            sid = str(data.get("sessionId") or "").strip() if isinstance(data, dict) else ""
            if not sid:
                return self._json_response({"error": "sessionId is required"}, status=400, headers=headers)
            self._sessions.pop(sid, None)
            if self._active_session_id == sid:
                self._session_state = None
            store = self._get_memory_store()
            deleted = store.delete_session(agent_id=self._resolve_agent_id(), session_id=sid)
            return self._json_response({"status": "deleted", "sessionId": sid, "removed": deleted}, headers=headers)

        if method == "POST" and path == "/api/chat/upload":
            data = json.loads(body) if body else {}
            status_code, payload_res = self._handle_chat_upload(data if isinstance(data, dict) else {})
            return self._json_response(payload_res, status=status_code, headers=headers)

        if method == "POST" and path == "/api/session/reset":
            data = json.loads(body) if body else {}
            await self._reset_session(data.get("sessionId") if isinstance(data, dict) else None)
            return self._json_response({"status": "reset"}, headers=headers)

        if method == "GET" and path.startswith("/api/execution/log"):
            qs = parse_qs(urlparse(path).query)
            since = int(qs.get("since", ["0"])[0])
            buf = self._serve_buffer
            if buf:
                return self._json_response({"lines": buf.get_since(since), "next": buf.length}, headers=headers)
            return self._json_response({"lines": [], "next": 0}, headers=headers)

        if method == "GET" and path == "/api/chat-ui/config":
            return self._json_response(self._get_chat_ui_config(), headers=headers)

        if method == "GET" and path.startswith("/api/bundle-ui/"):
            rel = path[len("/api/bundle-ui/") :]
            return self._serve_bundle_ui_file(rel, headers=headers)

        if method == "GET" and path == "/api/execution/status":
            return self._json_response(self._get_execution_status(), headers=headers)

        if method == "GET" and path.startswith("/api/node/"):
            parts = path.split("/")
            if len(parts) >= 4 and parts[3]:
                return self._json_response(self._get_node_outputs(parts[3]), headers=headers)

        if method == "GET" and (path == "/api/context" or path.startswith("/api/context?")):
            qs = parse_qs(urlparse(path).query)
            sid_list = qs.get("sessionId")
            ctx_sid = sid_list[0] if sid_list else None
            if ctx_sid:
                self._active_session_id = ctx_sid
                self._session_state = self._sessions.get(ctx_sid)
            return self._json_response(self._get_context_state(ctx_sid), headers=headers)

        if method == "GET" and path == "/api/execution/last":
            return self._json_response(self._last_event_result or {"status": "none"}, headers=headers)

        if method == "GET" and path == "/health":
            disp_path = self._display_bundle_path
            vfs_path = f"agrc://  {disp_path}" if disp_path else None
            return self._json_response(
                {
                    "status": "ok",
                    "vfs": vfs_path,
                    "bundlePath": disp_path,
                    "manifest": self._read_manifest_meta(),
                    "nodeCount": len(self.engine.graph.nodes) if self.engine.graph else 0,
                    "edgeCount": len(self.engine.graph.edges) if self.engine.graph else 0,
                    "defaultMode": self._default_mode.name.lower(),
                    "isServing": self._is_serving,
                    "wsClients": len(self._ws_connections),
                },
                headers=headers,
            )

        if path == "/api/serve/stop" and method == "POST":
            return self._json_response(self._stop_service(), headers=headers)

        if path == "/api/serve":
            if method == "GET":
                return self._json_response(self._serve_status, headers=headers)
            if method == "POST":
                try:
                    return self._json_response(await self._start_service(), headers=headers)
                except Exception as e:
                    self._serve_status["status"] = "error"
                    self._serve_status["error"] = str(e)
                    return self._json_response(self._serve_status, status=500, headers=headers)

        if method == "GET" and path == "/api/trace/latest":
            return self._json_response(self._get_latest_trace_data(), headers=headers)

        if method == "GET" and path == "/api/trace/list":
            return self._json_response({"executions": self.engine.trace.list_executions()}, headers=headers)

        if method == "POST" and path == "/api/trace/export":
            data = json.loads(body) if body else {}
            exec_id = data.get("exec_id", "")
            if not exec_id:
                return self._json_response({"error": "Missing exec_id"}, status=400, headers=headers)
            return self._export_trace_file(exec_id, req_headers=headers)

        if method == "GET" and path.startswith("/api/trace/"):
            exec_id = path.split("/", 3)[-1]
            if exec_id:
                return self._json_response(self._build_trace_data(exec_id), headers=headers)

        if method == "GET" and path == "/api/bundle/tree":
            return self._json_response(self._build_bundle_tree(), headers=headers)

        if method == "GET" and path.startswith("/api/bundle/file"):
            qs = parse_qs(urlparse(path).query)
            file_path = qs.get("path", [None])[0]
            if not file_path:
                return self._json_response({"error": "Missing path parameter"}, status=400, headers=headers)
            file_result = self._read_bundle_file(file_path)
            if file_result is None:
                return self._json_response({"error": "File not found"}, status=404, headers=headers)
            return self._json_response(file_result, headers=headers)

        if method == "POST" and path == "/api/bundle/file":
            data = json.loads(body) if body else {}
            file_path = data.get("path", "")
            content = data.get("content", "")
            if not file_path:
                return self._json_response({"error": "Missing path"}, status=400, headers=headers)
            if self._save_bundle_file(file_path, content):
                return self._json_response({"success": True}, headers=headers)
            return self._json_response({"error": "Failed to save file"}, status=500, headers=headers)

        if method == "GET" and (path == "/" or path == "/index.html"):
            return await self._serve_static("index.html", "text/html")

        if method == "GET" and path.startswith("/static/"):
            rel_static = path[len("/static/") :].split("?", 1)[0]
            ext = Path(rel_static).suffix.lower()
            mime = STATIC_MIME_MAP.get(ext, "application/octet-stream")
            return await self._serve_static(rel_static, mime)

        return self._json_response({"error": "Not found"}, status=404, headers=headers)

    async def _start_service(self) -> dict[str, Any]:
        """Start event plugins in service mode via AgentRuntime."""
        from agenarc.plugins.event_plugin import TriggerCallback

        if self._is_serving:
            return self._serve_status

        if not self.engine.plugin_manager:
            self._serve_status = {"status": "error", "plugins": [], "error": "No plugin manager"}
            return self._serve_status

        self._serve_buffer = LiveBuffer()
        if self._serve_log_handler is None:
            self._serve_log_handler = _ServeLogHandler(self._serve_buffer)
            self._serve_log_handler.setFormatter(logging.Formatter("[%(levelname)s] %(message)s"))
            logging.getLogger("agenarc").addHandler(self._serve_log_handler)

        original_trigger = TriggerCallback(self.engine, execution_mode=self._default_mode)
        original_trigger.start()

        async def trigger_with_capture(event_data: dict[str, Any]) -> None:
            buf = self._serve_buffer
            assert buf is not None
            buf_idx_before = buf.length
            buf.write(f"[Event] source={event_data.get('source', 'unknown')} user={event_data.get('user_id', '')}\n")
            try:
                await original_trigger(event_data)
            except Exception as e:
                logger.error("[Serve] Graph execution error: %s", e)
                buf.write(f"[ERROR] {e}\n")

            try:
                if self.engine.state:
                    node_outputs: dict[str, Any] = {}
                    errors: list[str] = []
                    for node_id, data in self.engine.state._local.items():
                        if isinstance(data, dict) and "_outputs" in data:
                            out = data["_outputs"]
                            node_outputs[node_id] = out
                            if out.get("success") is False and out.get("error"):
                                errors.append(f"{node_id}: {out['error']}")
                    self._event_seq += 1
                    self._last_event_result = {
                        "id": self._event_seq,
                        "status": "executed",
                        "timestamp": time.time(),
                        "node_outputs": node_outputs,
                        "errors": errors,
                        "log": "".join(buf.get_since(buf_idx_before)),
                    }
            except Exception as e:
                logger.warning("Failed to capture execution result for frontend: %s", e)

        runtime = AgentRuntime(source=self.bundle_path or ".", mode=self._default_mode)
        runtime.engine = self.engine
        runtime.plugin_manager = self.engine.plugin_manager
        runtime.bundle_path = Path(self.bundle_path) if self.bundle_path else None
        runtime._initialized = True
        started = await runtime.start_event_plugins(callback=trigger_with_capture, mode=self._default_mode)
        self._serve_runtime = runtime

        if started:
            self._is_serving = True
        self._serve_status = {
            "status": "running" if started else "idle",
            "plugins": started,
            "error": None,
        }
        return self._serve_status

    def _stop_service(self) -> dict[str, Any]:
        """Stop active event plugin service mode and detach serve log handler."""
        if self._serve_log_handler is not None:
            logging.getLogger("agenarc").removeHandler(self._serve_log_handler)
            self._serve_log_handler = None
        if self._serve_runtime is not None and self._serve_runtime._trigger_callback is not None:
            cb = self._serve_runtime._trigger_callback
            if hasattr(cb, "stop"):
                cb.stop()
        self._serve_runtime = None
        self._is_serving = False
        self._serve_status = {"status": "stopped", "plugins": [], "error": None}
        return self._serve_status

    async def _reset_session(self, session_id: str | None = None) -> None:
        """Reset persistent session state (for a specific sessionId or all sessions)."""
        if session_id:
            self._sessions.pop(str(session_id), None)
            if self._active_session_id == str(session_id):
                self._session_state = None
        else:
            self._sessions.clear()
            self._session_state = None
        self.engine.reset_state()
        self._state_tracker.reset()
        await self.broadcast({"type": "session:reset", "nodeId": "", "data": {"sessionId": session_id or ""}})

    def _node_to_dict(self, n: Any) -> dict[str, Any]:
        return node_to_dict(self.engine, n, bundle_path=self.bundle_path)

    def _get_graph(self) -> dict[str, Any]:
        res = get_graph_dict(self.engine, self.bundle_path)
        if self._display_bundle_path:
            res["bundlePath"] = self._display_bundle_path
        return res

    def _sync_to_source_archive(self) -> None:
        if self._source_archive and self._root_bundle_path:
            ok = repack_agrc_archive(Path(self._root_bundle_path), self._source_archive)
            if not ok:
                logger.warning("Failed to repack changes back to %s", self._source_archive)

    def _save_graph(self, data: dict[str, Any]) -> dict[str, Any]:
        res = save_graph_from_frontend(self.engine, data, self.bundle_path, self._protocol_path)
        if res.get("success") is not False:
            self._sync_to_source_archive()
        return res

    def _persist_graph(self, graph: Any) -> None:
        persist_graph(graph, self.bundle_path, self._protocol_path)
        self._sync_to_source_archive()

    def _load_graph_from_sub_path(self, sub_path: str) -> dict[str, Any]:
        result, new_bundle = load_sub_graph_into_engine(self.engine, self.bundle_path, sub_path, self._protocol_path)
        if new_bundle:
            self.bundle_path = new_bundle
            self._sessions.clear()
            self._session_state = None
        return result

    async def _execute_graph(self, data: dict[str, Any]) -> dict[str, Any]:
        """Execute the loaded graph using persistent session state."""
        if not self.engine.graph or not self.engine.graph.nodes:
            return {"error": "No graph loaded", "status": "failed"}

        exec_mode = self._default_mode
        if "mode" in data and data["mode"] is not None:
            raw_mode = str(data["mode"])
            if raw_mode not in {"sync", "async", "parallel"}:
                return {"_http_status": 400, "error": f"Invalid execution mode: {raw_mode}"}
            exec_mode = parse_execution_mode(raw_mode)

        initial_inputs = data.get("initialInputs", {})
        session_id = str(data.get("sessionId") or self._active_session_id or "default")
        self._active_session_id = session_id

        state = self._sessions.get(session_id)
        if state is None:
            state = StateManager(auto_checkpoint=False)
            source_nodes = self.engine.source_nodes
            graph_id = source_nodes[0].id if source_nodes else "graph"
            state.initialize(str(uuid.uuid4()), graph_id)
            state.begin_run(session_id=session_id)
            state.set_global("_session_first_run", True)
            self._sessions[session_id] = state
        else:
            state.set_global("_session_first_run", False)

        self._session_state = state
        self.engine.set_state(state)

        raw_timeout = data.get("timeout")
        if raw_timeout is None:
            env_t = os.environ.get("AGENARC_EXECUTION_TIMEOUT", "").strip()
            raw_timeout = float(env_t) if env_t else 0
        exec_timeout = float(raw_timeout) if raw_timeout and float(raw_timeout) > 0 else None

        try:
            coro = self.engine.execute(initial_inputs, mode=exec_mode, session_id=session_id)
            result = await (asyncio.wait_for(coro, timeout=exec_timeout) if exec_timeout else coro)
            display_envelope = None
            for outs in (result.final_outputs or {}).values():
                if (
                    isinstance(outs, dict)
                    and isinstance(outs.get("display"), dict)
                    and outs["display"].get("type") == "display"
                ):
                    display_envelope = outs["display"]
            if display_envelope is None:
                for nr in (result.node_results or {}).values():
                    outs = getattr(nr, "outputs", None)
                    if (
                        isinstance(outs, dict)
                        and isinstance(outs.get("display"), dict)
                        and outs["display"].get("type") == "display"
                    ):
                        display_envelope = outs["display"]
            return {
                "status": result.status,
                "sessionId": session_id,
                "executionId": result.execution_id,
                "display": display_envelope,
                "finalOutputs": result.final_outputs,
                "nodeResults": {
                    nid: {
                        "status": er.status.value,
                        "outputs": er.outputs,
                        "error": str(er.error) if er.error else None,
                        "durationMs": er.duration_ms,
                    }
                    for nid, er in result.node_results.items()
                },
                "durationMs": result.duration_ms,
            }
        except TimeoutError:
            self.engine.stop()
            cur_state = self._state_tracker.get_current_state()
            exec_id = cur_state.execution_id or ""
            for nid, ns in cur_state.node_statuses.items():
                if ns == NodeStatus.RUNNING:
                    self._event_emitter.emit_node_error(nid, exec_id, "Execution timed out")
            self._state_tracker.end_execution("timeout")
            self._event_emitter.emit_execution_end(exec_id, "timeout")
            return {"status": "timeout", "error": "Execution timed out"}
        except Exception as e:
            self.engine.stop()
            cur_state = self._state_tracker.get_current_state()
            exec_id = cur_state.execution_id or ""
            for nid, ns in cur_state.node_statuses.items():
                if ns == NodeStatus.RUNNING:
                    self._event_emitter.emit_node_error(nid, exec_id, str(e))
            self._state_tracker.end_execution("failed")
            self._event_emitter.emit_execution_end(exec_id, "failed")
            return {"status": "failed", "error": str(e)}

    def _stop_execution(self) -> None:
        self.engine.stop()
        cur_state = self._state_tracker.get_current_state()
        exec_id = cur_state.execution_id or ""
        self._state_tracker.end_execution("stopped")
        self._event_emitter.emit_execution_end(exec_id, "stopped")

    def _get_execution_status(self) -> dict[str, Any]:
        state = self._state_tracker.get_current_state()
        return {
            "status": state.status,
            "executionId": state.execution_id,
            "currentNodeId": state.current_node_id,
            "startTime": state.start_time,
            "endTime": state.end_time,
            "nodeStatuses": {k: v.value for k, v in state.node_statuses.items()},
        }

    def _get_node_outputs(self, node_id: str) -> dict[str, Any]:
        return {
            "nodeId": node_id,
            "outputs": self._state_tracker.get_node_outputs(node_id),
            "status": self._state_tracker.get_node_status(node_id).value,
        }

    def _predict_context_schema(self) -> dict[str, dict[str, Any]]:
        """Statically infer ctx mounts and keys from graph & subgraph node configs before runtime."""
        import re

        mounts: dict[str, dict[str, Any]] = {"/": {}}
        visited_bundles: set[str] = set()

        def ensure_mount(m: str) -> dict[str, Any]:
            if m not in mounts:
                mounts[m] = {}
            return mounts[m]

        def record_key(
            mount: str, raw_key: str, node_id: str, node_type: str, mode: str, hint_type: str = "any"
        ) -> None:
            key = str(raw_key or "").strip()
            if not key:
                return
            # Extract root key name (before dot or bracket)
            m = re.match(r"^([^.\[\]]+)", key)
            root_key = m.group(1) if m else key
            bucket = ensure_mount(mount)
            entry = bucket.get(root_key)
            if not entry:
                entry = {"type": hint_type, "modes": [], "nodes": [], "paths": []}
                bucket[root_key] = entry
            elif entry["type"] == "any" and hint_type != "any":
                entry["type"] = hint_type
            if mode and mode not in entry["modes"]:
                entry["modes"].append(mode)
            ref = {"id": node_id, "type": node_type, "mode": mode}
            if ref not in entry["nodes"]:
                entry["nodes"].append(ref)
            if key != root_key and key not in entry["paths"]:
                entry["paths"].append(key)

        def walk_nodes(nodes: list[Any], mount: str, base_dir: Path | None, depth: int = 0) -> None:
            if depth > 4:
                return
            for node in nodes:
                if isinstance(node, dict):
                    nid = str(node.get("id") or "")
                    raw_type = node.get("type") or ""
                    raw_cfg = node.get("config") or {}
                else:
                    nid = str(getattr(node, "id", "") or "")
                    raw_type = getattr(node, "type", "") or ""
                    raw_cfg = getattr(node, "config", None) or {}
                ntype = str(getattr(raw_type, "value", raw_type) or "")
                if isinstance(raw_cfg, dict):
                    cfg = raw_cfg
                elif hasattr(raw_cfg, "data") and isinstance(raw_cfg.data, dict):
                    cfg = raw_cfg.data
                elif hasattr(raw_cfg, "to_dict"):
                    cfg = raw_cfg.to_dict()
                else:
                    cfg = {}

                if ntype == "Prompt_Builder":
                    hist = str(cfg.get("history") or "").strip()
                    if hist:
                        record_key(mount, hist, nid, ntype, "read/write", "list[message]")
                elif ntype == "Context":
                    mode = str(cfg.get("mode") or "read").strip()
                    key = str(cfg.get("key") or cfg.get("_context_key") or "").strip()
                    if key:
                        hint = (
                            "list"
                            if mode in ("append", "extend", "slice")
                            else ("number" if mode == "inc" else ("object" if mode == "merge" else "any"))
                        )
                        record_key(mount, key, nid, ntype, mode, hint)
                elif ntype == "SubGraph":
                    ctx_mount = str(cfg.get("ctx_mount") or "auto").strip()
                    if ctx_mount == "none":
                        continue
                    sub_mount = mount if ctx_mount == "shared" else (nid if ctx_mount == "auto" else ctx_mount)
                    ensure_mount(sub_mount)
                    bundle_ref = str(cfg.get("bundle") or "").strip()
                    if bundle_ref and base_dir:
                        sub_path = (base_dir / bundle_ref).resolve()
                        sig = f"{sub_mount}::{sub_path}"
                        if sig in visited_bundles:
                            continue
                        visited_bundles.add(sig)
                        flow_file = sub_path / "flow.json" if sub_path.is_dir() else None
                        if flow_file and flow_file.is_file():
                            try:
                                sub_data = json.loads(flow_file.read_text(encoding="utf-8"))
                                if isinstance(sub_data, dict) and isinstance(sub_data.get("nodes"), list):
                                    walk_nodes(sub_data["nodes"], sub_mount, sub_path, depth + 1)
                            except Exception:
                                pass

        if self.engine.graph and getattr(self.engine.graph, "nodes", None):
            base = Path(self.bundle_path).resolve() if self.bundle_path else None
            walk_nodes(list(self.engine.graph.nodes), "/", base, 0)
        return mounts

    def _resolve_agent_id(self) -> str:
        manifest_obj = getattr(self.engine, "_manifest", None)
        bundle_path = getattr(self.engine, "_bundle_path", None) or self.bundle_path
        return (
            (manifest_obj.name if manifest_obj and getattr(manifest_obj, "name", None) else None)
            or (Path(bundle_path).stem if bundle_path else None)
            or "default"
        )

    def _get_memory_store(self):
        from agenarc.engine.memory_store import MemoryStore

        for st in (self._session_state, *self._sessions.values()):
            if st is not None and getattr(st, "_memory_store", None) is not None:
                return st._memory_store
        return MemoryStore()

    def _list_persisted_sessions(self) -> dict[str, Any]:
        """Read-only enumeration of persisted session IDs and names from MemoryStore (no history reading)."""
        agent_id = self._resolve_agent_id()
        store = self._get_memory_store()
        sessions: list[dict[str, Any]] = []
        try:
            for item in store.list_sessions(agent_id=agent_id):
                sid = str(item.get("sessionId") or "")
                if not sid:
                    continue
                name = str(item.get("sessionName") or "").strip()
                sessions.append(
                    {
                        "id": sid,
                        "name": name,
                        "updatedAt": float(item.get("updatedAt") or 0.0),
                    }
                )
        except Exception as exc:
            logger.warning("Failed to list persisted sessions: %s", exc)
        return {"agentId": agent_id, "sessions": sessions}

    @staticmethod
    def _is_chat_message_list(val: Any) -> bool:
        return (
            isinstance(val, list)
            and len(val) > 0
            and all(isinstance(m, dict) and isinstance(m.get("role"), str) for m in val)
        )

    @classmethod
    def _extract_flow_history_messages(
        cls, ctx_map: dict[str, Any], node_outputs: dict[str, Any]
    ) -> list[dict[str, Any]]:
        # Priority 1: explicit `history` emitted by the final Display node
        if isinstance(node_outputs, dict):
            display_history: list[dict[str, Any]] = []
            for out in node_outputs.values():
                if isinstance(out, dict) and isinstance(out.get("display"), dict):
                    disp = out["display"]
                    if cls._is_chat_message_list(disp.get("history")):
                        display_history = list(disp["history"])
            if display_history:
                return display_history
        # Priority 2: fallback to flow Context / Prompt_Builder messages
        if isinstance(ctx_map, dict):
            for preferred in ("chat_history", "history", "messages"):
                if cls._is_chat_message_list(ctx_map.get(preferred)):
                    return list(ctx_map[preferred])
            for v in ctx_map.values():
                if cls._is_chat_message_list(v):
                    return list(v)
        if isinstance(node_outputs, dict):
            for out in node_outputs.values():
                if isinstance(out, dict) and cls._is_chat_message_list(out.get("messages")):
                    return list(out["messages"])
        return []

    async def _load_session_history_via_dry_run(self, session_id: str) -> dict[str, Any]:
        """Run a dry execution of the loaded flow on session_id so the flow reads history for Display."""
        if not self.engine or not getattr(self.engine, "graph", None):
            return {"sessionId": session_id, "messages": [], "dryRun": False}
        has_display = any(
            str(getattr(getattr(n, "type", None), "value", getattr(n, "type", ""))) == "Display"
            for n in (getattr(self.engine.graph, "nodes", None) or [])
        )
        if not has_display:
            return {"sessionId": session_id, "messages": [], "dryRun": False, "skipped": "no_display_node"}
        if bool(getattr(self.engine, "is_running", False)):
            st = self._sessions.get(session_id)
            raw_ctx = getattr(st, "ctx_root", None) if st else None
            ctx_map = raw_ctx if isinstance(raw_ctx, dict) else {}
            return {
                "sessionId": session_id,
                "messages": self._extract_flow_history_messages(ctx_map, {}),
                "dryRun": True,
                "busy": True,
            }

        self._active_session_id = session_id
        state = self._sessions.get(session_id)
        if state is None:
            state = StateManager()
            store = self._get_memory_store()
            if store is not None:
                state._memory_store = store
            source_nodes = self.engine._find_source_nodes()
            graph_id = source_nodes[0].id if source_nodes else "graph"
            state.initialize(str(uuid.uuid4()), graph_id)
            state.begin_run(session_id=session_id)
            self._sessions[session_id] = state
        self._session_state = state
        self.engine._state = state

        saved_hooks = list(getattr(self.engine, "_hooks", []))
        self.engine._hooks = []
        node_outputs: dict[str, Any] = {}
        try:
            result = await self.engine.execute(
                {"payload": ""},
                mode=ExecutionMode.ASYNC,
                session_id=session_id,
                dry_run=True,
            )
            raw_nr = getattr(result, "node_results", None) or {}
            node_outputs = {
                nid: nr.outputs for nid, nr in raw_nr.items() if isinstance(getattr(nr, "outputs", None), dict)
            }
        except Exception as exc:
            logger.warning("Dry-run history load failed for session %s: %s", session_id, exc)
        finally:
            self.engine._hooks = saved_hooks

        raw_ctx = getattr(state, "ctx_root", None)
        ctx_map = raw_ctx if isinstance(raw_ctx, dict) else {}
        messages = self._extract_flow_history_messages(ctx_map, node_outputs)
        return {
            "sessionId": session_id,
            "messages": messages,
            "dryRun": True,
        }

    def _get_context_state(self, session_id: str | None = None) -> dict[str, Any]:
        tracker_outputs = dict(self._state_tracker._node_outputs)
        if self.engine.state:
            try:
                global_copy = {}
                for k, v in self.engine.state._global.items():
                    if k.startswith("_") or k.startswith("nodes."):
                        continue
                    try:
                        json.dumps(v)
                        global_copy[k] = v
                    except (TypeError, ValueError):
                        global_copy[k] = str(v)

                local_copy = {}
                node_outputs = dict(tracker_outputs)
                for nid, st in self.engine.state._local.items():
                    if isinstance(st, dict):
                        safe_st = {}
                        for k, v in st.items():
                            try:
                                json.dumps(v)
                                safe_st[k] = v
                            except (TypeError, ValueError):
                                safe_st[k] = str(v)
                        local_copy[nid] = safe_st
                        if "_outputs" in safe_st:
                            node_outputs[nid] = safe_st["_outputs"]

                ctx_copy = {}
                raw_ctx = getattr(self.engine.state, "ctx_root", None)
                if isinstance(raw_ctx, dict):
                    for k, v in raw_ctx.items():
                        try:
                            json.dumps(v)
                            ctx_copy[k] = v
                        except (TypeError, ValueError):
                            ctx_copy[k] = str(v)

                return {
                    "ctx": ctx_copy,
                    "predicted": self._predict_context_schema(),
                    "global": global_copy,
                    "local": local_copy,
                    "nodeOutputs": node_outputs,
                    "executionId": self.engine.execution_id or "",
                }
            except (AttributeError, TypeError):
                pass
        snap = self._state_tracker.get_context_snapshot()
        return {
            "ctx": {},
            "predicted": self._predict_context_schema(),
            "global": snap.get("global", {}),
            "local": snap.get("local", {}),
            "nodeOutputs": tracker_outputs,
            "executionId": self._state_tracker.get_current_state().execution_id,
        }

    def _build_bundle_tree(self) -> dict[str, Any]:
        tree = build_bundle_tree(self.bundle_path)
        if self._source_archive and self.bundle_path == self._root_bundle_path:
            tree["root"] = self._source_archive.name
        return tree

    def _validate_bundle_path(self, rel_path: str) -> Path | None:
        return validate_bundle_path(self.bundle_path, rel_path)

    def _read_bundle_file(self, file_path: str) -> dict[str, Any] | None:
        return read_bundle_file(self.bundle_path, file_path)

    def _save_bundle_file(self, file_path: str, content: str) -> bool:
        ok = save_bundle_file(self.bundle_path, file_path, content)
        if ok:
            self._sync_to_source_archive()
        return ok

    def _build_trace_data(self, exec_id: str) -> dict[str, Any]:
        traces = self.engine.trace.get_trace(exec_id)
        total_duration = sum((t.get("duration_ms") or 0) for t in traces)
        return {"exec_id": exec_id, "nodes": traces, "total_duration_ms": total_duration}

    def _get_latest_trace_data(self) -> dict[str, Any]:
        exec_ids = self.engine.trace.list_executions()
        if not exec_ids:
            return {"exec_id": None, "nodes": [], "total_duration_ms": 0}
        return self._build_trace_data(exec_ids[-1])

    def _export_trace_file(self, exec_id: str, req_headers: dict[str, str] | None = None) -> bytes:
        safe_exec_id = re.sub(r"[^A-Za-z0-9_.-]", "_", exec_id)
        body = self.engine.trace.export(exec_id).encode("utf-8")
        cors_header = ""
        if req_headers and self._is_allowed_origin(req_headers.get("origin", "")):
            cors_header = f"Access-Control-Allow-Origin: {req_headers['origin']}\r\n"
        headers = (
            f"Content-Type: application/json; charset=utf-8\r\n"
            f"Content-Length: {len(body)}\r\n"
            f'Content-Disposition: attachment; filename="trace_{safe_exec_id}.json"\r\n'
            f"{cors_header}"
            f"\r\n"
        )
        return ("HTTP/1.1 200 OK\r\n" + headers).encode() + body

    async def _ws_upgrade(self, reader: Any, writer: Any, headers: dict[str, str]) -> None:
        origin = headers.get("origin", "")
        if origin and not self._is_allowed_origin(origin):
            writer.write(self._json_response({"error": "Origin not allowed"}, status=403, headers=headers))
            await writer.drain()
            return
        key = headers.get("sec-websocket-key", "")
        accept = websocket_accept(key)
        response = (
            "HTTP/1.1 101 Switching Protocols\r\n"
            "Upgrade: websocket\r\n"
            "Connection: Upgrade\r\n"
            f"Sec-WebSocket-Accept: {accept}\r\n"
            "\r\n"
        )
        writer.write(response.encode())
        await writer.drain()
        sync_payload = {
            "type": "state:sync",
            "nodeId": "",
            "data": {
                **self._get_execution_status(),
                "nodeOutputs": dict(self._state_tracker._node_outputs),
            },
            "timestamp": datetime.datetime.now().isoformat(),
        }
        writer.write(ws_frame(json.dumps(sync_payload, default=str)))
        await writer.drain()
        await self._handle_ws_client(reader, writer)

    def _ws_frame(self, text: str) -> bytes:
        return ws_frame(text)

    async def _handle_ws_client(self, reader: Any, writer: Any) -> None:
        self._ws_connections.add(writer)
        try:
            while True:
                data = await reader.read(1024)
                if not data:
                    break
                opcode = data[0] & 0x0F
                if opcode == 0x8:
                    writer.write(ws_close_frame())
                    await writer.drain()
                    break
                if opcode == 0x9:
                    writer.write(ws_pong_frame())
                    await writer.drain()
        except (ConnectionError, asyncio.IncompleteReadError) as e:
            logger.debug("WebSocket client disconnected: %s", e)
        finally:
            self._ws_connections.discard(writer)
            with contextlib.suppress(ConnectionError, OSError, RuntimeError):
                writer.close()

    async def _serve_static(self, filename: str, mime: str) -> bytes:
        import sys

        base = Path(getattr(sys, "_MEIPASS", ".")) if getattr(sys, "frozen", False) else Path(__file__).parent
        static_dir = (base / "static").resolve()
        filepath = (static_dir / filename).resolve()

        if not filepath.is_relative_to(static_dir):
            return self._json_response({"error": "Invalid static path"}, status=403)

        try:
            if not filepath.exists() or not filepath.is_file():
                return self._json_response({"error": f"Static file '{filename}' not found"}, status=404)

            if filename == "index.html":
                html_text = filepath.read_text(encoding="utf-8")
                meta_tag = f'<meta name="agenarc-token" content="{self._auth_token}">'
                if "</head>" in html_text:
                    html_text = html_text.replace("</head>", f"  {meta_tag}\n</head>", 1)
                else:
                    html_text = meta_tag + html_text
                body = html_text.encode("utf-8")
            else:
                body = filepath.read_bytes()

            headers = (
                f"Content-Type: {mime}; charset=utf-8\r\n"
                f"Content-Length: {len(body)}\r\n"
                "Cache-Control: no-store, no-cache, must-revalidate\r\n\r\n"
            )
            return ("HTTP/1.1 200 OK\r\n" + headers).encode() + body
        except Exception as e:
            return self._json_response({"error": str(e)}, status=500)

    async def _push_live_event(self, ev_type: str, node_id: str, data: dict[str, Any]) -> None:
        """Immediately flush an execution/streaming event to active SSE streams and WebSocket clients in order."""
        payload = {
            "type": ev_type,
            "nodeId": node_id,
            "data": data,
            "timestamp": datetime.datetime.now().isoformat(),
        }
        if self._sse_writers:
            try:
                line = f"data: {json.dumps(payload, ensure_ascii=False, default=str)}\n\n".encode()
            except (TypeError, ValueError):
                line = b""
            if line:
                async with self._sse_send_lock:
                    dead: set[Any] = set()
                    for w in list(self._sse_writers):
                        try:
                            w.write(line)
                            await w.drain()
                        except (ConnectionError, OSError, RuntimeError):
                            dead.add(w)
                    self._sse_writers -= dead
        if self._ws_connections:
            await self.broadcast(payload)

    async def _handle_execute_sse(self, writer: Any, headers: dict[str, str], body: bytes) -> None:
        """Stream live execution & LLM token events over SSE on the same POST /api/execute connection."""
        if not self._is_authorized(headers):
            writer.write(
                self._json_response(
                    {"error": "Unauthorized: missing or invalid X-AgenArc-Token"}, status=403, headers=headers
                )
            )
            await writer.drain()
            return
        origin = headers.get("origin", "")
        cors = ""
        if origin and self._is_allowed_origin(origin):
            cors = f"Access-Control-Allow-Origin: {origin}\r\nVary: Origin\r\n"
        resp_hdr = (
            "HTTP/1.1 200 OK\r\n"
            "Content-Type: text/event-stream; charset=utf-8\r\n"
            "Cache-Control: no-store, no-cache, must-revalidate\r\n"
            "X-Accel-Buffering: no\r\n"
            "Connection: close\r\n"
            f"{cors}\r\n"
        )
        writer.write(resp_hdr.encode("utf-8"))
        await writer.drain()
        self._sse_writers.add(writer)
        try:
            data = json.loads(body) if body else {}
            result = await self._execute_graph(data)
            result.pop("_http_status", None)
            final_frame = (
                f"data: {json.dumps({'type': 'execution:result', 'data': result}, ensure_ascii=False, default=str)}\n\n"
            )
            async with self._sse_send_lock:
                writer.write(final_frame.encode("utf-8"))
                await writer.drain()
        except (ConnectionError, BrokenPipeError, OSError):
            pass
        except Exception as e:
            with contextlib.suppress(ConnectionError, OSError, RuntimeError):
                err_payload = {"type": "execution:result", "data": {"status": "failed", "error": str(e)}}
                err_frame = f"data: {json.dumps(err_payload, ensure_ascii=False)}\n\n"
                async with self._sse_send_lock:
                    writer.write(err_frame.encode("utf-8"))
                    await writer.drain()
        finally:
            self._sse_writers.discard(writer)

    async def broadcast(self, data: Any) -> None:
        if not self._ws_connections:
            return
        try:
            payload = json.dumps(data, default=str) if isinstance(data, dict) else str(data)
            frame = ws_frame(payload)
        except (TypeError, ValueError):
            return
        async with self._ws_send_lock:
            disconnected = set()
            for w in list(self._ws_connections):
                try:
                    w.write(frame)
                    await w.drain()
                except (ConnectionError, OSError, RuntimeError):
                    disconnected.add(w)
            self._ws_connections -= disconnected
