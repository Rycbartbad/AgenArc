"""
Unified Display Protocol (`agenarc.protocol.display`)

Canonical, versioned v1.0 interface between any AgenArc flow's `Display` operator
and decoupled frontend Chat / Custom UI renderers.

All reasoning, tool calls, and tool results are grouped chronologically inside
`message.steps` (no flat duplicate fields).
"""

from __future__ import annotations

from typing import Any

DISPLAY_SCHEMA_VERSION = "1.0"


def as_list(val: Any) -> list[Any]:
    if val is None or val == "":
        return []
    if isinstance(val, list):
        return [x for x in val if x is not None and x != ""]
    return [val]


def normalize_usage(raw: Any) -> dict[str, Any] | None:
    if not isinstance(raw, dict):
        return None
    raw_usage = raw.get("usage")
    usage: dict[str, Any] = raw_usage if isinstance(raw_usage, dict) else raw
    out: dict[str, Any] = {}
    for k in ("model", "provider"):
        if raw.get(k) is not None:
            out[k] = raw[k]
    for k in ("prompt_tokens", "completion_tokens", "total_tokens"):
        if usage.get(k) is not None:
            out[k] = usage[k]
    if usage.get("duration_ms") is not None:
        out["duration_ms"] = usage["duration_ms"]
    return out or None


def normalize_error(err: Any, fallback_node: str = "Display") -> dict[str, Any]:
    if isinstance(err, dict):
        return {
            "node_id": str(err.get("node_id") or fallback_node),
            "label": str(err.get("label") or err.get("node_id") or fallback_node),
            "message": str(err.get("message") or err.get("error") or err),
            **({"code": err["code"]} if err.get("code") is not None else {}),
        }
    return {
        "node_id": fallback_node,
        "label": fallback_node,
        "message": str(err),
    }


def extract_unified_input(raw_data: Any) -> dict[str, Any]:
    """
    Extract known Display fields when a graph passes a single unified dict
    into the `data` port (or a pre-built DisplayEnvelope).
    """
    if not isinstance(raw_data, dict):
        return {}
    raw_msg = raw_data.get("message")
    msg: dict[str, Any] = raw_msg if isinstance(raw_msg, dict) else {}
    raw_sess = raw_data.get("session")
    sess: dict[str, Any] = raw_sess if isinstance(raw_sess, dict) else {}

    def _pick(key: str) -> Any:
        if key in msg and msg[key] is not None:
            return msg[key]
        return raw_data.get(key)

    return {
        "view": raw_data.get("view"),
        "session_name": sess.get("name") or raw_data.get("session_name"),
        "content": _pick("content"),
        "reasoning": _pick("reasoning"),
        "tool_calls": _pick("tool_calls"),
        "tool_results": _pick("tool_results"),
        "steps": _pick("steps"),
        "history": raw_data.get("history"),
        "usage": _pick("usage"),
        "attachments": _pick("attachments"),
        "sources": _pick("sources"),
        "suggestions": _pick("suggestions"),
        "error": _pick("errors") or _pick("error"),
        "sender": _pick("sender"),
        "meta": raw_data.get("meta"),
        "data": raw_data.get("data") if "data" in raw_data else raw_data,
    }


def build_display_envelope(
    *,
    node_id: str = "display",
    session_id: str | None = None,
    session_name: str | None = None,
    view: str | None = None,
    content: Any = "",
    steps: list[dict[str, Any]] | None = None,
    history: list[Any] | None = None,
    errors: list[dict[str, Any]] | None = None,
    usage: dict[str, Any] | None = None,
    attachments: list[Any] | None = None,
    sources: list[Any] | None = None,
    suggestions: list[str] | None = None,
    sender: str | None = None,
    data: Any = None,
    meta: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Construct the canonical v1.0 DisplayEnvelope (steps-only, zero flat duplicates)."""
    norm_content = content if content is not None else ""
    norm_steps = list(steps or [])
    norm_errors = list(errors or [])
    norm_attachments = list(attachments or [])
    norm_sources = list(sources or [])
    norm_suggestions = list(suggestions or [])
    norm_meta = dict(meta) if isinstance(meta, dict) else {}
    norm_view = str(view).strip() if view else "chat"
    clean_sender = str(sender).strip() if sender else None
    clean_session_name = str(session_name).strip() if session_name else None
    status = "error" if (norm_errors and not norm_content) else ("warning" if norm_errors else "ok")

    message_obj: dict[str, Any] = {
        "role": "assistant",
        "sender": clean_sender,
        "content": norm_content,
        "steps": norm_steps,
        "attachments": norm_attachments,
        "sources": norm_sources,
        "suggestions": norm_suggestions,
        "errors": norm_errors,
        "usage": usage,
    }

    return {
        "schema_version": DISPLAY_SCHEMA_VERSION,
        "type": "display",
        "node_id": str(node_id or "display"),
        "status": status,
        "view": norm_view,
        "session": {
            "id": str(session_id or "default"),
            "name": clean_session_name,
        },
        "message": message_obj,
        "history": list(history) if isinstance(history, list) else None,
        "data": data,
        "meta": norm_meta,
    }
