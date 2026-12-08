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
from agenarc.runtime import AgentRuntime, install_proactor_disconnect_filter, parse_execution_mode
from agenarc.visualization.bundle_api import (
    build_bundle_tree,
    read_bundle_file,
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
    """Native ExecutionHook bridging ExecutionEngine events into StateTracker & EventEmitter."""

    def __init__(self, server: "VisualizationServer") -> None:
        self._server = server

    def on_execution_start(self, execution_id: str) -> None:
        self._server._state_tracker.start_execution(execution_id)
        self._server._event_emitter.emit_execution_start(execution_id)

    def on_execution_end(self, execution_id: str, status: str) -> None:
        self._server._state_tracker.end_execution(status)
        self._server._event_emitter.emit_execution_end(execution_id, status)

    def on_node_start(self, node_id: str, execution_id: str) -> None:
        self._server._state_tracker.update_node_status(node_id, NodeStatus.RUNNING)
        self._server._event_emitter.emit_node_start(node_id, execution_id)

    def on_node_complete(self, node_id: str, execution_id: str, outputs: dict[str, Any]) -> None:
        self._server._state_tracker.update_node_status(node_id, NodeStatus.COMPLETED)
        self._server._state_tracker.record_node_output(node_id, outputs)
        self._server._event_emitter.emit_node_complete(node_id, execution_id, outputs)

    def on_node_error(self, node_id: str, execution_id: str, error: str) -> None:
        self._server._state_tracker.update_node_status(node_id, NodeStatus.FAILED)
        self._server._state_tracker.record_node_output(node_id, {"error": error})
        self._server._event_emitter.emit_node_error(node_id, execution_id, error)

    def on_node_skip(self, node_id: str, execution_id: str) -> None:
        self._server._state_tracker.update_node_status(node_id, NodeStatus.SKIPPED)
        self._server._event_emitter.emit_node_skip(node_id, execution_id)

    def on_context_update(self, global_state: dict[str, Any], local_states: dict[str, dict[str, Any]]) -> None:
        self._server._state_tracker.capture_context_snapshot(global_state, local_states)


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
    ):
        self.engine = engine
        self.host = host
        self.port = port
        self.bundle_path = bundle_path
        self._protocol_path = protocol_path
        self._default_mode = parse_execution_mode(default_mode)
        self._ws_connections: set[Any] = set()
        self._event_emitter = ExecutionEventEmitter()
        self._state_tracker = GraphStateTracker()
        self._running = False
        self._server: Any | None = None
        self._session_state: StateManager | None = None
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
        if self._server:
            try:
                self._server.close()
                await asyncio.wait_for(self._server.wait_closed(), timeout=5)
            except (TimeoutError, AttributeError, Exception) as e:
                logger.warning("Failed to close server socket on stop: %s", e)
        logger.info("[VISUALIZATION] Server stopped")

    def _attach_to_engine(self) -> None:
        """Register native ExecutionHook and broadcast execution events via WebSocket."""
        if hasattr(self.engine, "add_hook"):
            self.engine.add_hook(self._hook)

        def _on_execution_event(event_type: ExecutionEvent, data: dict[str, Any]) -> None:
            payload = {
                "type": event_type.value if hasattr(event_type, "value") else str(event_type),
                "nodeId": data.get("nodeId", ""),
                "data": data,
                "timestamp": datetime.datetime.now().isoformat(),
            }
            try:
                loop = asyncio.get_running_loop()
            except RuntimeError:
                return
            loop.create_task(self.broadcast(payload))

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

        if method == "GET" and path == "/api/graph":
            return self._json_response(self._get_graph(), headers=headers)

        if method == "POST" and path == "/api/graph":
            data = json.loads(body) if body else {}
            return self._json_response(self._save_graph(data), headers=headers)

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

        if method == "POST" and path == "/api/session/reset":
            await self._reset_session()
            return self._json_response({"status": "reset"}, headers=headers)

        if method == "GET" and path.startswith("/api/execution/log"):
            qs = parse_qs(urlparse(path).query)
            since = int(qs.get("since", ["0"])[0])
            buf = self._serve_buffer
            if buf:
                return self._json_response({"lines": buf.get_since(since), "next": buf.length}, headers=headers)
            return self._json_response({"lines": [], "next": 0}, headers=headers)

        if method == "GET" and path == "/api/execution/status":
            return self._json_response(self._get_execution_status(), headers=headers)

        if method == "GET" and path.startswith("/api/node/"):
            parts = path.split("/")
            if len(parts) >= 4 and parts[3]:
                return self._json_response(self._get_node_outputs(parts[3]), headers=headers)

        if method == "GET" and path == "/api/context":
            return self._json_response(self._get_context_state(), headers=headers)

        if method == "GET" and path == "/api/execution/last":
            return self._json_response(self._last_event_result or {"status": "none"}, headers=headers)

        if method == "GET" and path == "/health":
            vfs_path = f"agrc://  {self.bundle_path}" if self.bundle_path else None
            return self._json_response(
                {
                    "status": "ok",
                    "vfs": vfs_path,
                    "bundlePath": str(self.bundle_path) if self.bundle_path else None,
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

    async def _reset_session(self) -> None:
        """Reset persistent session state and tracker snapshots."""
        self._session_state = None
        self.engine.reset_state()
        self._state_tracker.reset()
        await self.broadcast({"type": "session:reset", "nodeId": "", "data": {}})

    def _node_to_dict(self, n: Any) -> dict[str, Any]:
        return node_to_dict(self.engine, n)

    def _get_graph(self) -> dict[str, Any]:
        return get_graph_dict(self.engine, self.bundle_path)

    def _save_graph(self, data: dict[str, Any]) -> dict[str, Any]:
        return save_graph_from_frontend(self.engine, data, self.bundle_path, self._protocol_path)

    def _persist_graph(self, graph: Any) -> None:
        persist_graph(graph, self.bundle_path, self._protocol_path)

    def _load_graph_from_sub_path(self, sub_path: str) -> dict[str, Any]:
        result, new_bundle = load_sub_graph_into_engine(self.engine, self.bundle_path, sub_path, self._protocol_path)
        if new_bundle:
            self.bundle_path = new_bundle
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

        if self._session_state is None:
            self._session_state = StateManager(auto_checkpoint=False)
            source_nodes = self.engine.source_nodes
            graph_id = source_nodes[0].id if source_nodes else "graph"
            self._session_state.initialize(str(uuid.uuid4()), graph_id)
            self._session_state.set_global("_session_first_run", True)
        else:
            self._session_state.set_global("_session_first_run", False)

        self.engine.set_state(self._session_state)

        try:
            result = await asyncio.wait_for(
                self.engine.execute(initial_inputs, mode=exec_mode),
                timeout=300,
            )
            return {
                "status": result.status,
                "executionId": result.execution_id,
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
            self._state_tracker.end_execution("timeout")
            return {"status": "timeout", "error": "Execution timed out"}
        except Exception as e:
            return {"status": "failed", "error": str(e)}

    def _stop_execution(self) -> None:
        self.engine.stop()
        self._state_tracker.end_execution("stopped")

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

    def _get_context_state(self) -> dict[str, Any]:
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

                return {
                    "global": global_copy,
                    "local": local_copy,
                    "nodeOutputs": node_outputs,
                    "executionId": self.engine.execution_id or "",
                }
            except (AttributeError, TypeError):
                pass
        snap = self._state_tracker.get_context_snapshot()
        return {
            "global": snap.get("global", {}),
            "local": snap.get("local", {}),
            "nodeOutputs": tracker_outputs,
            "executionId": self._state_tracker.get_current_state().execution_id,
        }

    def _build_bundle_tree(self) -> dict[str, Any]:
        return build_bundle_tree(self.bundle_path)

    def _validate_bundle_path(self, rel_path: str) -> Path | None:
        return validate_bundle_path(self.bundle_path, rel_path)

    def _read_bundle_file(self, file_path: str) -> dict[str, Any] | None:
        return read_bundle_file(self.bundle_path, file_path)

    def _save_bundle_file(self, file_path: str, content: str) -> bool:
        return save_bundle_file(self.bundle_path, file_path, content)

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
                f"Content-Type: {mime}; charset=utf-8\r\nContent-Length: {len(body)}\r\nCache-Control: no-cache\r\n\r\n"
            )
            return ("HTTP/1.1 200 OK\r\n" + headers).encode() + body
        except Exception as e:
            return self._json_response({"error": str(e)}, status=500)

    async def broadcast(self, data: Any) -> None:
        disconnected = set()
        for w in self._ws_connections:
            try:
                payload = json.dumps(data) if isinstance(data, dict) else data
                frame = ws_frame(payload)
                w.write(frame)
                await w.drain()
            except (TypeError, ValueError, ConnectionError, OSError):
                disconnected.add(w)
        self._ws_connections -= disconnected
