"""Integration tests for modularized VisualizationServer (ExecutionHook + static assets + graph API + WS)."""

import asyncio
import base64
import contextlib
import json
import os
import shutil
from pathlib import Path

import pytest

from agenarc.engine.executor import ExecutionEngine
from agenarc.visualization.server import VisualizationServer


def _read_ws_frame_from_bytes(buf: bytearray) -> dict | None:
    """Decode one unmasked server-to-client WebSocket text frame from buf if complete."""
    if len(buf) < 2:
        return None
    length = buf[1] & 0x7F
    offset = 2
    if length == 126:
        if len(buf) < 4:
            return None
        length = int.from_bytes(buf[2:4], "big")
        offset = 4
    elif length == 127:
        if len(buf) < 10:
            return None
        length = int.from_bytes(buf[2:10], "big")
        offset = 10
    if len(buf) < offset + length:
        return None
    payload = bytes(buf[offset : offset + length])
    del buf[: offset + length]
    return json.loads(payload.decode("utf-8"))


async def _read_next_ws_json(reader: asyncio.StreamReader, buf: bytearray, timeout: float = 2.0) -> dict:
    while True:
        frame = _read_ws_frame_from_bytes(buf)
        if frame is not None:
            return frame
        chunk = await asyncio.wait_for(reader.read(4096), timeout=timeout)
        if not chunk:
            raise EOFError("WebSocket closed before complete frame")
        buf.extend(chunk)


async def _http_call(port: int, method: str, path: str, headers: dict | None = None, body: bytes = b""):
    reader, writer = await asyncio.open_connection("127.0.0.1", port)
    hdrs = {"Host": f"127.0.0.1:{port}"}
    if headers:
        hdrs.update(headers)
    if body:
        hdrs["Content-Length"] = str(len(body))
    raw_headers = "".join(f"{k}: {v}\r\n" for k, v in hdrs.items())
    writer.write(f"{method} {path} HTTP/1.1\r\n{raw_headers}\r\n".encode() + body)
    await writer.drain()
    data = await reader.read()
    writer.close()
    await writer.wait_closed()
    head, _, resp_body = data.partition(b"\r\n\r\n")
    status = int(head.decode("utf-8", errors="replace").split("\r\n")[0].split()[1])
    return status, resp_body


@pytest.mark.asyncio
async def test_visualization_server_hook_execution_and_static_assets(tmp_path):
    """VisualizationServer drives execution via ExecutionHook and serves extracted static assets."""
    bundle = tmp_path / "viz.agrc"
    bundle.mkdir()
    flow = {
        "version": "1.0.0",
        "nodes": [
            {"id": "t", "type": "Trigger", "label": "Start"},
            {"id": "l", "type": "Log", "label": "Out"},
        ],
        "edges": [{"source": "t", "sourcePort": "payload", "target": "l", "targetPort": "message"}],
    }
    (bundle / "flow.json").write_text(json.dumps(flow), encoding="utf-8")

    engine = ExecutionEngine(enable_checkpoint=False)
    engine.register_default_operators()
    engine.load_protocol(bundle)
    engine.set_bundle_path(bundle)

    server = VisualizationServer(engine=engine, host="127.0.0.1", port=0, bundle_path=str(bundle))
    task = asyncio.create_task(server.start())
    while server._server is None:
        await asyncio.sleep(0.01)
    port = server._server.sockets[0].getsockname()[1]

    try:
        # 1. Static CSS & JS endpoints work and block traversal
        st_css, css_body = await _http_call(port, "GET", "/static/styles.css")
        assert st_css == 200
        assert b"--bg-canvas" in css_body

        st_js, js_body = await _http_call(port, "GET", "/static/api.js")
        assert st_js == 200
        assert b"X-AgenArc-Token" in js_body

        for mod in ("state.js", "ws.js", "canvas.js", "inspector.js", "panels.js", "editor.js", "app.js"):
            st_mod, mod_body = await _http_call(port, "GET", f"/static/js/{mod}")
            assert st_mod == 200, f"Expected 200 for /static/js/{mod}"
            assert len(mod_body) > 100

        st_bad, _ = await _http_call(port, "GET", "/static/../../secret.txt")
        assert st_bad == 403

        # 2. Health endpoint reports mode & WS metadata
        st_health, health_body = await _http_call(port, "GET", "/health")
        assert st_health == 200
        health_json = json.loads(health_body)
        assert health_json["defaultMode"] == "async"
        assert health_json["isServing"] is False
        assert health_json["wsClients"] == 0

        # 3. Execute graph via POST /api/execute (with explicit mode & invalid mode check)
        auth_hdrs = {"Content-Type": "application/json", "X-AgenArc-Token": server._auth_token}
        st_bad_mode, bad_mode_body = await _http_call(
            port,
            "POST",
            "/api/execute",
            headers=auth_hdrs,
            body=json.dumps({"initialInputs": {"payload": "x"}, "mode": "bogus"}).encode(),
        )
        assert st_bad_mode == 400
        assert "Invalid execution mode" in json.loads(bad_mode_body)["error"]

        payload = json.dumps({"initialInputs": {"payload": "viz-ok"}, "mode": "sync"}).encode()
        st_exec, exec_body = await _http_call(port, "POST", "/api/execute", headers=auth_hdrs, body=payload)
        assert st_exec == 200
        exec_json = json.loads(exec_body)
        assert exec_json["status"] == "success"
        assert exec_json["nodeResults"]["l"]["outputs"]["message"] == "viz-ok"

        # Verify hook populated state tracker and /api/context includes nodeOutputs
        st_status, status_body = await _http_call(port, "GET", "/api/execution/status")
        assert st_status == 200
        status_json = json.loads(status_body)
        assert status_json["status"] == "success"
        assert status_json["nodeStatuses"]["l"] == "completed"

        st_ctx, ctx_body = await _http_call(port, "GET", "/api/context")
        assert st_ctx == 200
        ctx_json = json.loads(ctx_body)
        assert ctx_json["nodeOutputs"]["l"]["message"] == "viz-ok"

        # 4. Reset session & stop serve endpoints
        st_reset, reset_body = await _http_call(port, "POST", "/api/session/reset", headers=auth_hdrs)
        assert st_reset == 200
        assert json.loads(reset_body)["status"] == "reset"

        st_srv_stop, srv_stop_body = await _http_call(port, "POST", "/api/serve/stop", headers=auth_hdrs)
        assert st_srv_stop == 200
        assert json.loads(srv_stop_body)["status"] == "stopped"

        # 5. Multi-edge preservation, Memory_IO normalization & graph validation
        multi_payload = {
            "nodes": [
                {"id": "t", "type": "Trigger", "label": "Start", "config": {}},
                {"id": "mem", "type": "Storage", "label": "Memory", "config": {"mode": "read"}},
                {"id": "l", "type": "Log", "label": "Out", "config": {}},
            ],
            "edges": [
                {"s": "t", "sp": "payload", "t": "l", "tp": "message", "flowType": "data"},
                {"s": "t", "sp": "source", "t": "l", "tp": "data", "flowType": "data"},
                {"s": "t", "sp": "", "t": "mem", "tp": "", "flowType": "control"},
            ],
        }
        st_val_ok, val_ok_body = await _http_call(
            port, "POST", "/api/graph/validate", headers=auth_hdrs, body=json.dumps(multi_payload).encode()
        )
        assert st_val_ok == 200
        val_ok = json.loads(val_ok_body)
        assert val_ok["valid"] is True
        assert val_ok["edgeCount"] == 3

        bad_val_payload = {
            "nodes": [{"id": "t", "type": "Trigger", "label": "Start", "config": {}}],
            "edges": [{"s": "t", "sp": "payload", "t": "missing_node", "tp": "message", "flowType": "data"}],
        }
        st_val_bad, val_bad_body = await _http_call(
            port, "POST", "/api/graph/validate", headers=auth_hdrs, body=json.dumps(bad_val_payload).encode()
        )
        assert st_val_bad == 200
        val_bad = json.loads(val_bad_body)
        assert val_bad["valid"] is False
        assert any("missing_node" in err for err in val_bad["errors"])

        st_save, save_body = await _http_call(
            port, "POST", "/api/graph", headers=auth_hdrs, body=json.dumps(multi_payload).encode()
        )
        assert st_save == 200
        assert json.loads(save_body)["success"] is True

        st_graph, graph_body = await _http_call(port, "GET", "/api/graph")
        assert st_graph == 200
        saved_graph = json.loads(graph_body)
        node_types = {n["id"]: n["type"] for n in saved_graph["nodes"]}
        assert node_types["mem"] == "Storage"
        t_to_l = [e for e in saved_graph["edges"] if e["source"] == "t" and e["target"] == "l"]
        assert len(t_to_l) == 2
        assert {(e["sourcePort"], e["targetPort"]) for e in t_to_l} == {("payload", "message"), ("source", "data")}
    finally:
        await server.stop()
        task.cancel()
        with contextlib.suppress(asyncio.CancelledError):
            await task


@pytest.mark.asyncio
async def test_visualization_websocket_origin_and_realtime_events(tmp_path):
    """WebSocket /ws blocks foreign Origins, emits state:sync, and streams live execution events."""
    bundle = tmp_path / "ws_viz.agrc"
    bundle.mkdir()
    flow = {
        "version": "1.0.0",
        "nodes": [
            {"id": "t", "type": "Trigger", "label": "Start"},
            {"id": "l", "type": "Log", "label": "Out"},
        ],
        "edges": [{"source": "t", "sourcePort": "payload", "target": "l", "targetPort": "message"}],
    }
    (bundle / "flow.json").write_text(json.dumps(flow), encoding="utf-8")

    engine = ExecutionEngine(enable_checkpoint=False)
    engine.register_default_operators()
    engine.load_protocol(bundle)
    server = VisualizationServer(engine=engine, host="127.0.0.1", port=0, bundle_path=str(bundle))
    task = asyncio.create_task(server.start())
    while server._server is None:
        await asyncio.sleep(0.01)
    port = server._server.sockets[0].getsockname()[1]

    ws_writer = None
    try:
        # 1. Foreign Origin blocked on /ws
        st_bad, _ = await _http_call(
            port,
            "GET",
            "/ws",
            headers={
                "Upgrade": "websocket",
                "Connection": "Upgrade",
                "Origin": "https://evil.example.com",
                "Sec-WebSocket-Key": base64.b64encode(os.urandom(16)).decode(),
                "Sec-WebSocket-Version": "13",
            },
        )
        assert st_bad == 403

        # 2. Authorized localhost WS handshake + state:sync + live execution broadcast
        ws_reader, ws_writer = await asyncio.open_connection("127.0.0.1", port)
        key = base64.b64encode(os.urandom(16)).decode()
        handshake = (
            f"GET /ws HTTP/1.1\r\n"
            f"Host: 127.0.0.1:{port}\r\n"
            f"Origin: http://127.0.0.1:{port}\r\n"
            f"Upgrade: websocket\r\n"
            f"Connection: Upgrade\r\n"
            f"Sec-WebSocket-Key: {key}\r\n"
            f"Sec-WebSocket-Version: 13\r\n\r\n"
        )
        ws_writer.write(handshake.encode())
        await ws_writer.drain()

        raw_buf = bytearray()
        while b"\r\n\r\n" not in raw_buf:
            chunk = await asyncio.wait_for(ws_reader.read(4096), timeout=2.0)
            assert chunk
            raw_buf.extend(chunk)
        head_bytes, _, rest = bytes(raw_buf).partition(b"\r\n\r\n")
        assert b"101 Switching Protocols" in head_bytes
        raw_buf = bytearray(rest)

        sync_msg = await _read_next_ws_json(ws_reader, raw_buf)
        assert sync_msg["type"] == "state:sync"

        # Trigger execution and capture streamed events
        st_exec, _ = await _http_call(
            port,
            "POST",
            "/api/execute",
            headers={"Content-Type": "application/json", "X-AgenArc-Token": server._auth_token},
            body=json.dumps({"initialInputs": {"payload": "ws-live"}}).encode(),
        )
        assert st_exec == 200

        seen_types = []
        for _ in range(8):
            msg = await _read_next_ws_json(ws_reader, raw_buf, timeout=2.0)
            seen_types.append(msg["type"])
            if msg["type"] == "execution:end":
                break

        assert "execution:start" in seen_types
        assert "node:start" in seen_types
        assert "node:complete" in seen_types
        assert "execution:end" in seen_types
    finally:
        if ws_writer is not None:
            ws_writer.close()
        await server.stop()
        task.cancel()
        with contextlib.suppress(asyncio.CancelledError):
            await task


@pytest.mark.asyncio
async def test_visualization_serializes_and_roundtrips_router_conditions(tmp_path):
    """GET /api/graph and POST /api/graph serialize Router Condition objects cleanly without TypeError."""
    src_bundle = Path(__file__).resolve().parents[2] / "examples" / "pi.agrc"
    bundle = tmp_path / "pi.agrc"
    shutil.copytree(src_bundle, bundle)

    engine = ExecutionEngine()
    engine.set_bundle_path(bundle)
    engine.load_manifest(bundle)
    engine.load_protocol(bundle)

    server = VisualizationServer(engine=engine, host="127.0.0.1", port=0, bundle_path=str(bundle))
    task = asyncio.create_task(server.start())
    while server._server is None:
        await asyncio.sleep(0.01)
    port = server._server.sockets[0].getsockname()[1]

    try:
        status, body = await _http_call(port, "GET", "/api/graph")
        assert status == 200
        graph_json = json.loads(body.decode("utf-8"))
        router_ids = {n["id"] for n in graph_json["nodes"] if n["type"] == "Router"}
        router = next(n for n in graph_json["nodes"] if n["id"] == "router")
        assert isinstance(router["config"]["conditions"], list)
        assert router["config"]["conditions"][0]["output"] == "tool"

        save_payload = {
            "nodes": [
                {"id": n["id"], "type": n["type"], "label": n["label"], "config": n["config"], "x": 0, "y": 0}
                for n in graph_json["nodes"]
            ],
            "edges": [
                {
                    "s": e["source"],
                    "sp": e.get("sourcePort", ""),
                    "t": e["target"],
                    "tp": e.get("targetPort", ""),
                    "flowType": "control"
                    if (e["source"] in router_ids or (not e.get("sourcePort") and not e.get("targetPort")))
                    else "data",
                }
                for e in graph_json["edges"]
            ],
        }
        post_st, post_body = await _http_call(
            port,
            "POST",
            "/api/graph",
            headers={"Content-Type": "application/json", "X-AgenArc-Token": server._auth_token},
            body=json.dumps(save_payload).encode(),
        )
        assert post_st == 200
        assert json.loads(post_body.decode("utf-8"))["success"] is True

        # Re-read /api/graph and confirm flow.json on disk persisted clean JSON
        status2, body2 = await _http_call(port, "GET", "/api/graph")
        assert status2 == 200
        disk_flow = json.loads((bundle / "flow.json").read_text(encoding="utf-8"))
        disk_router = next(n for n in disk_flow["nodes"] if n["id"] == "router")
        assert disk_router["config"]["conditions"][0]["output"] == "tool"
        assert body2
    finally:
        await server.stop()
        task.cancel()
        with contextlib.suppress(asyncio.CancelledError):
            await task


@pytest.mark.asyncio
async def test_visualization_server_exposes_llm_providers_and_models(monkeypatch, tmp_path):
    from agenarc.config import Config

    cfg = Config(
        config_dict={
            "providers": {
                "opencode-go": {
                    "api_key": "oc_sk_secret",
                    "base_url": "https://opencode.ai/zen/go/v1",
                    "default_model": "deepseek-v4.1-flash",
                }
            }
        },
        env_overrides=False,
    )
    monkeypatch.setattr("agenarc.config.get_config", lambda: cfg)
    monkeypatch.setattr("agenarc.operators.llm._get_llm_config", lambda: cfg)
    monkeypatch.setattr(
        "agenarc.operators.llm.fetch_provider_models",
        lambda provider, base_url=None: {
            "provider": provider,
            "baseUrl": "https://opencode.ai/zen/go/v1",
            "defaultModel": "deepseek-v4.1-flash",
            "models": ["deepseek-v4.1-flash", "gpt-6-luna"],
            "details": [
                {"id": "deepseek-v4.1-flash", "name": "DeepSeek V4.1 Flash", "type": "chat"},
                {"id": "gpt-6-luna", "name": "GPT-6 Luna", "type": "chat"},
            ],
            "source": "remote",
            "error": None,
        },
    )

    bundle = tmp_path / "m.agrc"
    bundle.mkdir()
    flow = {"version": "1.0.0", "nodes": [{"id": "t", "type": "Trigger", "label": "Start"}], "edges": []}
    (bundle / "flow.json").write_text(json.dumps(flow), encoding="utf-8")

    engine = ExecutionEngine(enable_checkpoint=False)
    engine.register_default_operators()
    engine.load_protocol(bundle)
    server = VisualizationServer(engine=engine, host="127.0.0.1", port=0, bundle_path=str(bundle))
    task = asyncio.create_task(server.start())
    while server._server is None:
        await asyncio.sleep(0.01)
    port = server._server.sockets[0].getsockname()[1]

    try:
        st_p, body_p = await _http_call(port, "GET", "/api/llm/providers")
        assert st_p == 200
        p_json = json.loads(body_p.decode("utf-8"))
        assert "oc_sk_secret" not in body_p.decode("utf-8")
        oc = next(p for p in p_json["providers"] if p["name"] == "opencode-go")
        assert oc["configured"] is True
        assert oc["hasApiKey"] is True
        assert oc["defaultModel"] == "deepseek-v4.1-flash"

        st_m, body_m = await _http_call(port, "GET", "/api/llm/models?provider=opencode-go")
        assert st_m == 200
        m_json = json.loads(body_m.decode("utf-8"))
        assert m_json["models"] == ["deepseek-v4.1-flash", "gpt-6-luna"]
        assert m_json["source"] == "remote"
    finally:
        await server.stop()
        task.cancel()
        with contextlib.suppress(asyncio.CancelledError):
            await task
