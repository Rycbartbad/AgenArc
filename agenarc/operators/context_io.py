"""
Context Operator

Unified flat in-memory context (`ctx`) manipulation node, symmetric with Storage.
Operates directly on the mounted flat `ctx` tree (root for main graphs, auto-mounted
at `<node_id>` for SubGraphs), supporting dot/index path addressing
(e.g. `chat_history`, `user.profile.lang`, `chat_history[-1].content`, `sub_a.chat_history`)
and zero-code primitives: read, write, append, extend, merge, inc, slice, delete, list, clear.
"""

from __future__ import annotations

import copy
import re
from typing import Any

from agenarc.engine.state import ExecutionContext
from agenarc.operators.operator import IOperator
from agenarc.protocol.schema import Port

VALID_CTX_MODES = frozenset({"read", "write", "append", "extend", "merge", "inc", "slice", "delete", "list", "clear"})

_TOKEN_RE = re.compile(r"([^\.\[\]]+)|\[(-?\d+)\]")


def _parse_path(path: str) -> list[str | int]:
    """Parse dot + bracket-index path like 'chat_history[-1].content' into tokens."""
    tokens: list[str | int] = []
    for match in _TOKEN_RE.finditer(path.strip()):
        key_part, idx_part = match.groups()
        if key_part is not None:
            tokens.append(key_part)
        elif idx_part is not None:
            tokens.append(int(idx_part))
    return tokens


def _get_bucket(context: ExecutionContext) -> dict[str, Any]:
    if hasattr(context, "ctx_bucket"):
        return context.ctx_bucket()
    state = getattr(context, "_state", None)
    if state is not None and hasattr(state, "ctx_bucket"):
        return state.ctx_bucket()
    return {}


def _resolve_get(bucket: dict[str, Any], tokens: list[str | int]) -> tuple[Any, bool]:
    cur: Any = bucket
    for tok in tokens:
        if isinstance(tok, int):
            if isinstance(cur, list) and -len(cur) <= tok < len(cur):
                cur = cur[tok]
            else:
                return None, False
        else:
            if isinstance(cur, dict) and tok in cur:
                cur = cur[tok]
            else:
                return None, False
    return copy.deepcopy(cur), True


def _resolve_set(bucket: dict[str, Any], tokens: list[str | int], value: Any) -> bool:
    if not tokens:
        return False
    cur: Any = bucket
    for tok in tokens[:-1]:
        if isinstance(tok, int):
            if isinstance(cur, list) and -len(cur) <= tok < len(cur):
                cur = cur[tok]
            else:
                return False
        else:
            if not isinstance(cur, dict):
                return False
            if tok not in cur or not isinstance(cur[tok], (dict, list)):
                cur[tok] = {}
            cur = cur[tok]

    last = tokens[-1]
    val_copy = copy.deepcopy(value)
    if isinstance(last, int):
        if isinstance(cur, list) and -len(cur) <= last < len(cur):
            cur[last] = val_copy
            return True
        return False
    if isinstance(cur, dict):
        cur[last] = val_copy
        return True
    return False


def _resolve_delete(bucket: dict[str, Any], tokens: list[str | int]) -> bool:
    if not tokens:
        return False
    cur: Any = bucket
    for tok in tokens[:-1]:
        if isinstance(tok, int):
            if isinstance(cur, list) and -len(cur) <= tok < len(cur):
                cur = cur[tok]
            else:
                return False
        else:
            if isinstance(cur, dict) and tok in cur:
                cur = cur[tok]
            else:
                return False

    last = tokens[-1]
    if isinstance(last, int):
        if isinstance(cur, list) and -len(cur) <= last < len(cur):
            cur.pop(last)
            return True
        return False
    if isinstance(cur, dict) and last in cur:
        del cur[last]
        return True
    return False


class Context_Operator(IOperator):
    """
    Context operator - unified flat in-memory context (`ctx`) operations.

    Symmetric with Storage (same ports and mode conventions):
    - Inputs: `key` (supports dot + index path), `value`, `default`
    - Outputs: `value`, `success`
    - Modes: `read`, `write`, `append`, `extend`, `merge`, `inc`, `slice`, `delete`, `list`, `clear`
    """

    @property
    def name(self) -> str:
        return "builtin.context"

    @property
    def description(self) -> str:
        return "Read, write, append, extend, merge, inc, slice, delete, list, or clear flat in-memory ctx"

    def get_input_ports(self) -> list[Port]:
        return [
            Port(
                name="key",
                type="string",
                description="Context key or path (e.g. chat_history, user.name, chat_history[-1].content)",
                default="",
            ),
            Port(name="value", type="any", description="Value to write/append/extend/merge/inc", default=None),
            Port(name="default", type="any", description="Fallback value when read misses", default=None),
        ]

    def get_output_ports(self) -> list[Port]:
        return [
            Port(name="value", type="any", description="Read/updated value or key list"),
            Port(name="success", type="boolean", description="Whether the operation succeeded / key was found"),
        ]

    async def execute(self, inputs: dict[str, Any], context: ExecutionContext) -> dict[str, Any]:
        node_config = context.get("_node_config", {})
        mode = str(node_config.get("mode", "read"))

        if mode not in VALID_CTX_MODES:
            raise ValueError(f"Invalid Context mode {mode!r}; expected one of {sorted(VALID_CTX_MODES)}")

        raw_key = inputs.get("key")
        key = str(
            raw_key
            if (raw_key is not None and raw_key != "")
            else (node_config.get("key") or node_config.get("_context_key") or "")
        ).strip()
        value = inputs.get("value")
        default = inputs.get("default")

        bucket = _get_bucket(context)

        if mode == "list":
            prefix = key
            keys = sorted(k for k in bucket if str(k).startswith(prefix))
            return {"value": keys, "success": True}

        if mode == "clear":
            if not key:
                bucket.clear()
                return {"value": None, "success": True}
            tokens = _parse_path(key)
            existing, found = _resolve_get(bucket, tokens)
            if not found:
                return {"value": None, "success": False}
            if isinstance(existing, list):
                ok = _resolve_set(bucket, tokens, [])
                return {"value": [], "success": ok}
            if isinstance(existing, dict):
                ok = _resolve_set(bucket, tokens, {})
                return {"value": {}, "success": ok}
            ok = _resolve_delete(bucket, tokens)
            return {"value": None, "success": ok}

        if not key:
            return {"value": default if mode == "read" else None, "success": False}

        tokens = _parse_path(key)
        if not tokens:
            return {"value": default if mode == "read" else None, "success": False}

        if mode == "read":
            val, found = _resolve_get(bucket, tokens)
            return {"value": val if found else default, "success": found}

        if mode == "write":
            ok = _resolve_set(bucket, tokens, value)
            return {"value": value if ok else None, "success": ok}

        if mode == "delete":
            ok = _resolve_delete(bucket, tokens)
            return {"value": None, "success": ok}

        if mode == "append":
            existing, found = _resolve_get(bucket, tokens)
            if not found or existing is None:
                new_val: Any = [value]
            elif isinstance(existing, list):
                new_val = [*existing, value]
            elif isinstance(existing, str) and isinstance(value, str):
                new_val = existing + value
            else:
                return {"value": None, "success": False}
            ok = _resolve_set(bucket, tokens, new_val)
            return {"value": new_val if ok else None, "success": ok}

        if mode == "extend":
            if not isinstance(value, list):
                return {"value": None, "success": False}
            existing, found = _resolve_get(bucket, tokens)
            if not found or existing is None:
                new_val = list(value)
            elif isinstance(existing, list):
                new_val = [*existing, *value]
            else:
                return {"value": None, "success": False}
            ok = _resolve_set(bucket, tokens, new_val)
            return {"value": new_val if ok else None, "success": ok}

        if mode == "merge":
            if not isinstance(value, dict):
                return {"value": None, "success": False}
            existing, found = _resolve_get(bucket, tokens)
            if not found or existing is None:
                new_val = dict(value)
            elif isinstance(existing, dict):
                new_val = {**existing, **value}
            else:
                return {"value": None, "success": False}
            ok = _resolve_set(bucket, tokens, new_val)
            return {"value": new_val if ok else None, "success": ok}

        if mode == "inc":
            delta = 1 if value is None else value
            if not isinstance(delta, (int, float)) or isinstance(delta, bool):
                return {"value": None, "success": False}
            existing, found = _resolve_get(bucket, tokens)
            if not found or existing is None:
                base: int | float = 0
            elif isinstance(existing, (int, float)) and not isinstance(existing, bool):
                base = existing
            else:
                return {"value": None, "success": False}
            new_val = base + delta
            ok = _resolve_set(bucket, tokens, new_val)
            return {"value": new_val if ok else None, "success": ok}

        if mode == "slice":
            existing, found = _resolve_get(bucket, tokens)
            if not found or not isinstance(existing, (list, str)):
                return {"value": None, "success": False}
            start = node_config.get("start")
            end = node_config.get("end")
            s_idx = None if start in (None, "") else int(start)
            e_idx = None if end in (None, "") else int(end)
            new_val = existing[s_idx:e_idx]
            ok = _resolve_set(bucket, tokens, new_val)
            return {"value": new_val if ok else None, "success": ok}

        return {"value": None, "success": False}
