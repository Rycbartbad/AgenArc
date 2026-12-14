"""
String_Op Operator

Pure, zero-boilerplate string manipulation node for AgenArc graphs.
Supports trim, replace, regex extract/findall, split/join, concat, template,
slice, case conversion, contains/startswith/endswith, truncate, and JSON encode/decode.
"""

from __future__ import annotations

import json
import re
from typing import Any

from agenarc.engine.state import ExecutionContext
from agenarc.operators.operator import IOperator
from agenarc.protocol.schema import Port


def _to_text(val: Any) -> str:
    if val is None:
        return ""
    if isinstance(val, str):
        return val
    if isinstance(val, (dict, list)):
        try:
            return json.dumps(val, ensure_ascii=False)
        except (TypeError, ValueError):
            return str(val)
    return str(val)


def _to_opt_int(val: Any) -> int | None:
    if val is None or val == "":
        return None
    try:
        return int(val)
    except (TypeError, ValueError):
        return None


class String_Op_Operator(IOperator):
    """Pure string transformation and inspection operator."""

    @property
    def name(self) -> str:
        return "builtin.string_op"

    @property
    def description(self) -> str:
        return (
            "String operations (trim, replace, regex extract/findall, split, join, "
            "concat, template, slice, lower/upper, contains/startswith/endswith, truncate, JSON)"
        )

    def get_input_ports(self) -> list[Port]:
        return [
            Port(name="text", type="any", description="Primary input text (or list/object)", default=""),
            Port(name="extra", type="any", description="Optional secondary input for concat/join/template", default=""),
        ]

    def get_output_ports(self) -> list[Port]:
        return [
            Port(name="result", type="any", description="Transformed string, list, boolean, or parsed JSON"),
            Port(
                name="matched", type="boolean", description="Whether pattern/condition matched or result is non-empty"
            ),
            Port(name="length", type="number", description="Length of the resulting string or collection"),
        ]

    async def execute(self, inputs: dict[str, Any], context: ExecutionContext) -> dict[str, Any]:
        cfg = context.get("_node_config", {}) or {}
        op = str(cfg.get("operation", "trim") or "trim").strip().lower()
        raw_text = inputs.get("text")
        raw_extra = inputs.get("extra")
        text = _to_text(raw_text)
        extra = _to_text(raw_extra)

        pattern = str(cfg.get("pattern", "") or "")
        replacement = str(cfg.get("replacement", "") or "")
        separator = str(cfg.get("separator", "") or "")
        prefix = str(cfg.get("prefix", "") or "")
        suffix = str(cfg.get("suffix", "") or "")
        template = str(cfg.get("template", "") or "")
        use_regex = bool(cfg.get("regex", False))
        ignore_case = bool(cfg.get("ignore_case", False))
        flags = re.IGNORECASE if ignore_case else 0

        result: Any = text
        matched: bool | None = None

        if op == "trim":
            result = text.strip(pattern) if pattern else text.strip()
        elif op == "lower":
            result = text.lower()
        elif op == "upper":
            result = text.upper()
        elif op == "concat":
            parts = [p for p in (text, extra) if p != ""]
            body = separator.join(parts) if separator else "".join(parts)
            result = f"{prefix}{body}{suffix}"
        elif op == "template":
            tpl = template if template else "{text}"
            result = (
                tpl.replace("{{text}}", text)
                .replace("{{extra}}", extra)
                .replace("{text}", text)
                .replace("{extra}", extra)
            )
        elif op == "replace":
            rep = replacement if replacement != "" or raw_extra is None else extra
            if use_regex and pattern:
                result, count = re.subn(pattern, rep, text, flags=flags)
                matched = count > 0
            elif pattern:
                if ignore_case:
                    result, count = re.subn(re.escape(pattern), rep, text, flags=re.IGNORECASE)
                    matched = count > 0
                else:
                    matched = pattern in text
                    result = text.replace(pattern, rep)
            else:
                result = text
                matched = False
        elif op == "regex_extract":
            grp = _to_opt_int(cfg.get("group")) or 0
            if pattern:
                m = re.search(pattern, text, flags=flags)
                if m:
                    matched = True
                    try:
                        result = m.group(grp) or ""
                    except IndexError:
                        result = m.group(0) or ""
                else:
                    matched = False
                    result = ""
            else:
                matched = False
                result = ""
        elif op == "regex_findall":
            if pattern:
                found = re.findall(pattern, text, flags=flags)
                result = found
                matched = len(found) > 0
            else:
                result = []
                matched = False
        elif op == "split":
            if use_regex and pattern:
                result = re.split(pattern, text, flags=flags)
            elif separator:
                result = text.split(separator)
            elif pattern:
                result = text.split(pattern)
            else:
                result = text.split()
            matched = len(result) > 0
        elif op == "join":
            if isinstance(raw_text, list):
                items = [_to_text(x) for x in raw_text]
            elif raw_extra not in (None, ""):
                items = [text, extra]
            else:
                items = [text]
            result = separator.join(items)
        elif op == "slice":
            start = _to_opt_int(cfg.get("start"))
            end = _to_opt_int(cfg.get("end"))
            result = text[start:end]
        elif op == "contains":
            if use_regex and pattern:
                matched = bool(re.search(pattern, text, flags=flags))
            elif ignore_case:
                matched = pattern.lower() in text.lower()
            else:
                matched = pattern in text
            result = matched
        elif op == "startswith":
            matched = text.lower().startswith(pattern.lower()) if ignore_case else text.startswith(pattern)
            result = matched
        elif op == "endswith":
            matched = text.lower().endswith(pattern.lower()) if ignore_case else text.endswith(pattern)
            result = matched
        elif op == "truncate":
            max_len = _to_opt_int(cfg.get("max_length")) or 0
            ellipsis = suffix if suffix != "" else "..."
            if max_len > 0 and len(text) > max_len:
                cut = max(0, max_len - len(ellipsis)) if len(ellipsis) < max_len else max_len
                result = text[:cut] + (ellipsis if len(ellipsis) < max_len else "")
                matched = True
            else:
                result = text
                matched = False
        elif op == "json_parse":
            try:
                result = json.loads(text)
                matched = True
            except (json.JSONDecodeError, TypeError):
                result = None
                matched = False
        elif op == "json_stringify":
            target = raw_text if raw_text is not None else ""
            result = json.dumps(target, ensure_ascii=False, indent=2)
            matched = True
        else:
            result = text

        if matched is None:
            matched = bool(result)
        length = len(result) if isinstance(result, (str, list, dict)) else 0
        return {
            "result": result,
            "matched": bool(matched),
            "length": length,
        }
