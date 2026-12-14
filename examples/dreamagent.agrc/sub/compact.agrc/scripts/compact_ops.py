"""SubGraph helper scripts for preparing compaction prompts and assembling compacted chat_history."""

from __future__ import annotations

import json

SUMMARY_MARKER = "[Compacted Conversation Summary]"


def prepare_compaction(payload: dict | None = None) -> dict:
    payload = payload or {}
    old_messages = payload.get("old_messages") or []
    recent_messages = payload.get("recent_messages") or []
    prev_summary = (payload.get("prev_summary") or "").strip()
    read_files = payload.get("read_files") or []
    modified_files = payload.get("modified_files") or []

    lines: list[str] = []
    if prev_summary:
        lines.append("<previous_summary>\n" + prev_summary + "\n</previous_summary>\n")

    lines.append("<conversation_to_compact>")
    for m in old_messages:
        role = m.get("role", "unknown")
        content = m.get("content", "")
        if isinstance(content, list):
            content = json.dumps(content, ensure_ascii=False)
        if m.get("tool_calls"):
            calls = ", ".join(
                f"{(tc.get('function') or {}).get('name', '?')}({(tc.get('function') or {}).get('arguments', '')})"
                for tc in m["tool_calls"]
                if isinstance(tc, dict)
            )
            lines.append(f"[{role} tool_calls]: {calls}")
        if content:
            text = str(content)
            if len(text) > 2000:
                text = text[:2000] + "... [truncated]"
            lines.append(f"[{role}]: {text}")
    lines.append("</conversation_to_compact>")

    user_prompt = "\n".join(lines)
    if "context" in globals() and hasattr(context, "set_ctx"):
        context.set_ctx("last_compacted_count", len(old_messages))
        context.set_ctx("read_files", read_files)
        context.set_ctx("modified_files", modified_files)
    return {
        "messages": [{"role": "user", "content": user_prompt}],
        "recent_messages": recent_messages,
        "read_files": read_files,
        "modified_files": modified_files,
    }


def assemble_compaction(summary: str = "", meta: dict | None = None) -> dict:
    meta = meta or {}
    recent_messages = meta.get("recent_messages") or []
    read_files = meta.get("read_files") or []
    modified_files = meta.get("modified_files") or []

    parts = [SUMMARY_MARKER, "", (summary or "").strip()]
    if read_files:
        parts.append("\n<read_files>\n" + "\n".join(read_files) + "\n</read_files>")
    if modified_files:
        parts.append("\n<modified_files>\n" + "\n".join(modified_files) + "\n</modified_files>")

    final_summary = "\n".join(parts).strip()
    summary_msg = {"role": "user", "content": final_summary}
    compacted_messages = [summary_msg, *recent_messages]
    if "context" in globals() and hasattr(context, "set_ctx"):
        context.set_ctx("last_summary", final_summary)
    return {
        "messages": compacted_messages,
        "summary": final_summary,
    }
