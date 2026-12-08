"""Security and HTTP framing tests for VisualizationServer and Zip Slip protection."""

import asyncio
import contextlib
import json
import zipfile

import pytest

from agenarc.cli.commands import _extract_agrc
from agenarc.engine.executor import ExecutionEngine
from agenarc.protocol.loader import LoaderError
from agenarc.visualization.server import VisualizationServer


async def _send_raw_http(port: int, raw: bytes) -> tuple[int, dict[str, str], bytes]:
    reader, writer = await asyncio.open_connection("127.0.0.1", port)
    writer.write(raw)
    await writer.drain()
    data = await reader.read()
    writer.close()
    await writer.wait_closed()
    head, _, body = data.partition(b"\r\n\r\n")
    lines = head.decode("utf-8", errors="replace").split("\r\n")
    status = int(lines[0].split()[1])
    headers: dict[str, str] = {}
    for line in lines[1:]:
        if ":" in line:
            k, v = line.split(":", 1)
            headers[k.lower().strip()] = v.strip()
    return status, headers, body


@pytest.mark.asyncio
async def test_visualization_auth_cors_and_body_limits(tmp_path):
    """POST endpoints require X-AgenArc-Token, block foreign Origins, and enforce Content-Length."""
    bundle = tmp_path / "agent.agrc"
    bundle.mkdir()
    flow = {
        "version": "1.0.0",
        "nodes": [{"id": "t", "type": "Trigger", "label": "Start"}],
        "edges": [],
    }
    (bundle / "flow.json").write_text(json.dumps(flow), encoding="utf-8")

    engine = ExecutionEngine(enable_checkpoint=False)
    engine.load_protocol(bundle)
    server = VisualizationServer(engine=engine, host="127.0.0.1", port=0, bundle_path=str(bundle))
    task = asyncio.create_task(server.start())
    while server._server is None:
        await asyncio.sleep(0.01)
    port = server._server.sockets[0].getsockname()[1]

    try:
        # 1. HTML injects meta token
        status, _, html = await _send_raw_http(port, b"GET / HTTP/1.1\r\nHost: localhost\r\n\r\n")
        assert status == 200
        assert f'<meta name="agenarc-token" content="{server._auth_token}">'.encode() in html

        # 2. POST without token -> 403
        payload = json.dumps({"path": "prompts/test.pt", "content": "hi"}).encode()
        req = (
            f"POST /api/bundle/file HTTP/1.1\r\nHost: localhost\r\nContent-Length: {len(payload)}\r\n\r\n"
        ).encode() + payload
        status, _, _ = await _send_raw_http(port, req)
        assert status == 403

        # 3. Foreign Origin rejected even with token
        req_bad_origin = (
            f"POST /api/bundle/file HTTP/1.1\r\n"
            f"Host: localhost\r\n"
            f"Origin: https://evil.example.com\r\n"
            f"X-AgenArc-Token: {server._auth_token}\r\n"
            f"Content-Length: {len(payload)}\r\n\r\n"
        ).encode() + payload
        status, resp_headers, _ = await _send_raw_http(port, req_bad_origin)
        assert status == 403
        assert "access-control-allow-origin" not in resp_headers

        # 4. Authorized large body (> 70KB) fully received
        big_content = "x" * 70000
        big_payload = json.dumps({"path": "prompts/big.pt", "content": big_content}).encode()
        req_ok = (
            f"POST /api/bundle/file HTTP/1.1\r\n"
            f"Host: localhost\r\n"
            f"Origin: http://127.0.0.1:{port}\r\n"
            f"X-AgenArc-Token: {server._auth_token}\r\n"
            f"Content-Length: {len(big_payload)}\r\n\r\n"
        ).encode() + big_payload
        status, resp_headers, _ = await _send_raw_http(port, req_ok)
        assert status == 200
        assert resp_headers.get("access-control-allow-origin") == f"http://127.0.0.1:{port}"
        assert (bundle / "prompts" / "big.pt").read_text(encoding="utf-8") == big_content

        # 5. Export trace sanitizes header injection
        exp_payload = json.dumps({"exec_id": "bad\r\nX-Injected: yes"}).encode()
        req_exp = (
            f"POST /api/trace/export HTTP/1.1\r\n"
            f"Host: localhost\r\n"
            f"X-AgenArc-Token: {server._auth_token}\r\n"
            f"Content-Length: {len(exp_payload)}\r\n\r\n"
        ).encode() + exp_payload
        status, resp_headers, _ = await _send_raw_http(port, req_exp)
        assert status == 200
        assert "x-injected" not in resp_headers
    finally:
        await server.stop()
        task.cancel()
        with pytest.MonkeyPatch.context(), contextlib.suppress(asyncio.CancelledError):
            await task


def test_extract_agrc_blocks_zip_slip(tmp_path):
    """_extract_agrc must reject ZIP entries containing path traversal."""
    bad_zip = tmp_path / "evil.agrc"
    with zipfile.ZipFile(bad_zip, "w") as zf:
        zf.writestr("../../outside.txt", "pwned")

    with pytest.raises(LoaderError, match="Zip Slip"):
        _extract_agrc(bad_zip)
