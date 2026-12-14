"""Pre-LLM context guard: fold oversized old tool outputs and decide whether to invoke sub/compact.agrc."""

from __future__ import annotations

import json
import os

DEFAULT_THRESHOLD_TOKENS = 60000
DEFAULT_KEEP_RECENT_TOKENS = 15000
DEFAULT_DESIRED_MAX_TOKENS = 65536
TOOL_FOLD_CHARS = 4000
KEEP_FULL_TOOL_MSGS = 4
SUMMARY_MARKER = "[Compacted Conversation Summary]"


def _est_tokens(msg: dict) -> int:
    try:
        raw = json.dumps(msg, ensure_ascii=False)
    except Exception:
        raw = str(msg)
    return max(1, int(len(raw) / 3.5))


def _fold_old_tool_outputs(messages: list[dict]) -> list[dict]:
    tool_indices = [i for i, m in enumerate(messages) if isinstance(m, dict) and m.get("role") == "tool"]
    protected = set(tool_indices[-KEEP_FULL_TOOL_MSGS:])
    out = []
    for i, m in enumerate(messages):
        if i in protected or not isinstance(m, dict) or m.get("role") != "tool":
            out.append(m)
            continue
        content = m.get("content", "")
        if isinstance(content, str) and len(content) > TOOL_FOLD_CHARS:
            kb = len(content.encode("utf-8")) / 1024.0
            folded = dict(m)
            folded["content"] = f"{content[:600]}\n\n[Tool output folded ({kb:.1f}KB). Re-read or re-run if needed.]"
            out.append(folded)
        else:
            out.append(m)
    return out


def _extract_file_ops(messages: list[dict]) -> tuple[list[str], list[str]]:
    read_files: list[str] = []
    modified_files: list[str] = []
    for m in messages:
        if not isinstance(m, dict):
            continue
        for tc in m.get("tool_calls") or []:
            fn = (tc.get("function") or {}) if isinstance(tc, dict) else {}
            name = fn.get("name", "")
            raw_args = fn.get("arguments", "{}")
            try:
                args = json.loads(raw_args) if isinstance(raw_args, str) else (raw_args or {})
            except Exception:
                args = {}
            path = args.get("path") if isinstance(args, dict) else None
            if not path or not isinstance(path, str):
                continue
            if name == "read" and path not in read_files:
                read_files.append(path)
            elif name in ("write", "edit") and path not in modified_files:
                modified_files.append(path)
    return read_files, modified_files


def _has_summary_head(messages: list[dict]) -> bool:
    if not messages or not isinstance(messages[0], dict):
        return False
    content = messages[0].get("content")
    return isinstance(content, str) and SUMMARY_MARKER in content


def _find_safe_split_index(
    messages: list[dict],
    keep_recent_tokens: int,
    threshold: int = DEFAULT_THRESHOLD_TOKENS,
) -> int:
    """
    Find a safe cut index without splitting an assistant tool_calls message from its tool results.

    Prefers cutting at a `user` boundary so complete turns stay intact. When a single turn (or
    a history missing earlier `user` messages) exceeds the threshold, falls back to an `assistant`
    boundary so compaction can still run safely without overflowing context.
    """
    min_split = 1 if _has_summary_head(messages) else 0
    if len(messages) <= min_split + 1:
        return -1

    acc = 0
    first_user_idx = -1
    first_user_acc = 0
    first_assistant_idx = -1
    for i in range(len(messages) - 1, min_split, -1):
        acc += _est_tokens(messages[i])
        role = messages[i].get("role") if isinstance(messages[i], dict) else None
        if acc >= keep_recent_tokens:
            if first_assistant_idx == -1 and role == "assistant":
                first_assistant_idx = i
            if role == "user":
                first_user_idx = i
                first_user_acc = acc
                break

    user_budget_cap = max(keep_recent_tokens * 2, int(threshold * 0.7))
    if first_user_idx > min_split and (first_assistant_idx == -1 or first_user_acc <= user_budget_cap):
        return first_user_idx
    if first_assistant_idx > min_split:
        return first_assistant_idx
    if first_user_idx > min_split:
        return first_user_idx

    # Fallback: pick latest safe user or assistant boundary after min_split
    for target_role in ("user", "assistant"):
        for i in range(len(messages) - 1, min_split, -1):
            if isinstance(messages[i], dict) and messages[i].get("role") == target_role:
                return i
    return -1


def _build_compact_payload(cleaned: list[dict], split_idx: int) -> dict:
    """Slice cleaned messages at split_idx and build payload for sub/compact.agrc."""
    old_slice = cleaned[:split_idx]
    prev_summary = ""
    if old_slice and isinstance(old_slice[0].get("content"), str) and SUMMARY_MARKER in old_slice[0]["content"]:
        prev_summary = old_slice[0]["content"]
        old_slice = old_slice[1:]
    read_files, modified_files = _extract_file_ops(old_slice)
    return {
        "old_messages": old_slice,
        "recent_messages": cleaned[split_idx:],
        "prev_summary": prev_summary,
        "read_files": read_files,
        "modified_files": modified_files,
    }


def _resolve_guard_budgets(ctx: object | None) -> tuple[int, int, int]:
    cfg_threshold = ctx.get_ctx("compact_threshold") if hasattr(ctx, "get_ctx") else None
    cfg_keep = ctx.get_ctx("compact_keep_recent") if hasattr(ctx, "get_ctx") else None
    cfg_max_tokens = ctx.get_ctx("max_tokens") if hasattr(ctx, "get_ctx") else None
    threshold = int(
        cfg_threshold
        if cfg_threshold is not None
        else os.environ.get("PI_COMPACT_THRESHOLD_TOKENS", DEFAULT_THRESHOLD_TOKENS)
    )
    keep_recent = int(
        cfg_keep
        if cfg_keep is not None
        else os.environ.get("PI_COMPACT_KEEP_RECENT_TOKENS", DEFAULT_KEEP_RECENT_TOKENS)
    )
    desired_max_tokens = int(
        cfg_max_tokens
        if cfg_max_tokens is not None
        else os.environ.get("PI_DESIRED_MAX_TOKENS", DEFAULT_DESIRED_MAX_TOKENS)
    )
    return threshold, keep_recent, desired_max_tokens


def is_recoverable_length(response: dict | None, desired_max_tokens: int) -> bool:
    """Return True when finish_reason=='length' ended with fewer completion tokens than desired_max_tokens."""
    if not isinstance(response, dict) or desired_max_tokens <= 0:
        return False
    usage = response.get("usage")
    if not isinstance(usage, dict):
        return False
    completion_tokens = usage.get("completion_tokens")
    if not isinstance(completion_tokens, int) or isinstance(completion_tokens, bool):
        return False
    return 0 <= completion_tokens < desired_max_tokens


def evaluate_guard(
    raw_msgs: list[dict],
    threshold: int = DEFAULT_THRESHOLD_TOKENS,
    keep_recent: int = DEFAULT_KEEP_RECENT_TOKENS,
) -> dict:
    """Fold oversized old tool outputs and decide whether to run compaction."""
    cleaned = _fold_old_tool_outputs([m for m in (raw_msgs or []) if isinstance(m, dict)])
    total_tokens = sum(_est_tokens(m) for m in cleaned)

    split_idx = _find_safe_split_index(cleaned, keep_recent, threshold) if total_tokens > threshold else -1

    if total_tokens > threshold and split_idx > 0:
        return {
            "need_compact": "yes",
            "estimated_tokens": total_tokens,
            "messages": cleaned,
            "compact_payload": _build_compact_payload(cleaned, split_idx),
        }
    return {
        "need_compact": "no",
        "estimated_tokens": total_tokens,
        "messages": cleaned,
        "compact_payload": {},
    }


def evaluate_recoverable_length(
    response: dict | None,
    chat_history: list[dict] | None,
    *,
    already_attempted: bool = False,
    desired_max_tokens: int = DEFAULT_DESIRED_MAX_TOKENS,
    threshold: int = DEFAULT_THRESHOLD_TOKENS,
    keep_recent: int = DEFAULT_KEEP_RECENT_TOKENS,
) -> dict:
    """
    When context squeezes output space (completion_tokens < desired_max_tokens on finish_reason=='length'),
    prepare a single overflow compaction pass omitting the truncated assistant response.
    """
    if already_attempted or not is_recoverable_length(response, desired_max_tokens):
        return {"action": "done", "compact_payload": {}}

    cleaned = _fold_old_tool_outputs([m for m in (chat_history or []) if isinstance(m, dict)])
    split_idx = _find_safe_split_index(cleaned, keep_recent, threshold)
    if split_idx <= 0:
        return {"action": "done", "compact_payload": {}}

    return {
        "action": "compact",
        "compact_payload": _build_compact_payload(cleaned, split_idx),
    }


def run_compact_guard(messages: list[dict] | None = None, context: object | None = None) -> dict:
    """Entry function for ctx_guard Script_Node."""
    threshold, keep_recent, _ = _resolve_guard_budgets(context)
    force_overflow = bool(context.get_run("_force_overflow_compact", False)) if hasattr(context, "get_run") else False
    if force_overflow and hasattr(context, "set_run"):
        context.set_run("_force_overflow_compact", False)
        cleaned = _fold_old_tool_outputs([m for m in (messages or []) if isinstance(m, dict)])
        total_tokens = sum(_est_tokens(m) for m in cleaned)
        split_idx = _find_safe_split_index(cleaned, keep_recent, threshold)
        if split_idx > 0:
            return {
                "need_compact": "yes",
                "estimated_tokens": total_tokens,
                "messages": cleaned,
                "compact_payload": _build_compact_payload(cleaned, split_idx),
            }
    return evaluate_guard(messages or [], threshold=threshold, keep_recent=keep_recent)


def handle_recoverable_length(input: dict | None = None, context: object | None = None) -> dict:
    """Entry function for length_guard Script_Node (compact-and-retry once on isRecoverableLength)."""
    threshold, keep_recent, desired_max_tokens = _resolve_guard_budgets(context)
    already_attempted = (
        bool(context.get_run("_overflow_recovery_attempted", False)) if hasattr(context, "get_run") else False
    )
    chat_history = context.get_ctx("chat_history") if hasattr(context, "get_ctx") else []

    res = evaluate_recoverable_length(
        input,
        chat_history,
        already_attempted=already_attempted,
        desired_max_tokens=desired_max_tokens,
        threshold=threshold,
        keep_recent=keep_recent,
    )
    if res["action"] == "compact" and hasattr(context, "set_run"):
        context.set_run("_overflow_recovery_attempted", True)
        context.set_run("_force_overflow_compact", True)
    return {"action": res["action"]}
