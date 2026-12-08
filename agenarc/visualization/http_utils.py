"""HTTP & WebSocket transport helpers with CORS and token security checks."""

import asyncio
import base64
import hashlib
import json
import secrets
from typing import Any
from urllib.parse import urlparse

WS_MAGIC = "258EAFA5-E914-47DA-95CA-5AB9DC11B85B"
MAX_BODY_SIZE = 10 * 1024 * 1024  # 10 MB

STATUS_TEXT_MAP = {
    200: "OK",
    400: "Bad Request",
    403: "Forbidden",
    404: "Not Found",
    413: "Payload Too Large",
    500: "Internal Server Error",
}


def is_allowed_origin(origin: str, server_host: str, bound_port: int, configured_port: int) -> bool:
    """Allow only same-host loopback origins on this server's port."""
    if not origin:
        return False
    parsed = urlparse(origin)
    if parsed.scheme not in ("http", "https"):
        return False
    hostname = (parsed.hostname or "").lower()
    allowed_hosts = {"localhost", "127.0.0.1", "::1", server_host.lower()}
    if hostname not in allowed_hosts:
        return False
    return parsed.port in (None, bound_port, configured_port)


def is_authorized(
    headers: dict[str, str],
    auth_token: str,
    server_host: str,
    bound_port: int,
    configured_port: int,
) -> bool:
    """Verify per-session X-AgenArc-Token and Origin for state-mutating endpoints."""
    origin = headers.get("origin", "")
    if origin and not is_allowed_origin(origin, server_host, bound_port, configured_port):
        return False
    token = headers.get("x-agenarc-token", "")
    return bool(token) and secrets.compare_digest(token, auth_token)


def json_response(
    data: dict[str, Any],
    status: int = 200,
    headers: dict[str, str] | None = None,
    *,
    server_host: str = "127.0.0.1",
    bound_port: int = 8765,
    configured_port: int = 8765,
) -> bytes:
    """Build an HTTP/1.1 JSON response with restricted loopback CORS headers."""
    body = json.dumps(data, ensure_ascii=False).encode("utf-8")
    status_text = STATUS_TEXT_MAP.get(status, "Error")
    cors_headers = ""
    origin = (headers or {}).get("origin", "")
    if origin and is_allowed_origin(origin, server_host, bound_port, configured_port):
        cors_headers = (
            f"Access-Control-Allow-Origin: {origin}\r\n"
            f"Vary: Origin\r\n"
            f"Access-Control-Allow-Methods: GET, POST, OPTIONS\r\n"
            f"Access-Control-Allow-Headers: Content-Type, X-AgenArc-Token\r\n"
        )
    return (
        f"HTTP/1.1 {status} {status_text}\r\n"
        f"Content-Type: application/json; charset=utf-8\r\n"
        f"Content-Length: {len(body)}\r\n"
        f"{cors_headers}"
        f"\r\n"
    ).encode() + body


def websocket_accept(key: str) -> str:
    """Compute WebSocket Sec-WebSocket-Accept header."""
    return base64.b64encode(hashlib.sha1((key + WS_MAGIC).encode()).digest()).decode()


def ws_frame(text: str) -> bytes:
    """Encode a UTF-8 string into a WebSocket text frame (opcode 0x1)."""
    data = text.encode("utf-8")
    return _encode_ws_frame(0x81, data)


def ws_pong_frame(payload: bytes = b"") -> bytes:
    """Encode a WebSocket Pong control frame (opcode 0xA)."""
    return _encode_ws_frame(0x8A, payload[:125])


def ws_close_frame() -> bytes:
    """Encode a WebSocket Close control frame (opcode 0x8)."""
    return b"\x88\x00"


def _encode_ws_frame(first_byte: int, data: bytes) -> bytes:
    """Encode raw bytes into an RFC 6455 unmasked server-to-client WebSocket frame."""
    length = len(data)
    if length < 126:
        return bytes([first_byte, length]) + data
    if length < 65536:
        return bytes([first_byte, 126]) + length.to_bytes(2, "big") + data
    return bytes([first_byte, 127]) + length.to_bytes(8, "big") + data


async def read_http_request(reader: Any) -> tuple[str, str, dict[str, str], bytes] | None:
    """Parse HTTP/1.1 request line, headers, and exact-length body."""
    request_line = await reader.readline()
    if not request_line or request_line.strip() == b"":
        return None
    parts = request_line.decode(errors="replace").strip().split()
    if len(parts) < 2:
        return None
    method, path = parts[0], parts[1]

    headers: dict[str, str] = {}
    while True:
        line = await reader.readline()
        if not line or line == b"\r\n":
            break
        decoded = line.decode(errors="replace").strip()
        if ":" in decoded:
            k, v = decoded.split(":", 1)
            headers[k.lower().strip()] = v.strip()

    raw_cl = headers.get("content-length", "0")
    content_length = int(raw_cl)
    if content_length < 0:
        raise ValueError("Negative Content-Length")
    if content_length > MAX_BODY_SIZE:
        raise OverflowError("Request body too large")

    body = await asyncio.wait_for(reader.readexactly(content_length), timeout=30.0) if content_length > 0 else b""
    return method, path, headers, body
