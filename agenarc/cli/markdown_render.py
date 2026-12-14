"""Terminal Markdown renderer for AgenArc TUI (`shell`, `run`).

Uses `rich.markdown.Markdown` when available, with a zero-dependency pure-ASCII
ANSI fallback so Markdown headings, bold/italic, inline/fenced code, lists,
quotes, and links render cleanly in any terminal.
"""

from __future__ import annotations

import io
import re
import sys
from typing import Any

_TEXT_KEYS = ("content", "message", "response", "result", "text", "output", "data")


def extract_display_envelope(final_outputs: Any) -> dict[str, Any] | None:
    """Locate the canonical v1.0 DisplayEnvelope inside final_outputs if present."""
    if not isinstance(final_outputs, dict):
        return None
    if final_outputs.get("type") == "display" and isinstance(final_outputs.get("message"), dict):
        return final_outputs
    if isinstance(final_outputs.get("display"), dict):
        return final_outputs["display"]
    for node_out in final_outputs.values():
        if isinstance(node_out, dict):
            disp = node_out.get("display")
            if isinstance(disp, dict) and (disp.get("type") == "display" or isinstance(disp.get("message"), dict)):
                return disp
    return None


def extract_display_text(value: Any, _depth: int = 0) -> str | None:
    """Extract primary text/Markdown string from node outputs or DisplayEnvelope v1.0."""
    if _depth > 4 or value is None:
        return None
    if isinstance(value, str):
        return value
    if isinstance(value, dict):
        # Prefer canonical v1.0 DisplayEnvelope across multi-terminal outputs (e.g. pi.agrc)
        disp = extract_display_envelope(value)
        if disp is not None:
            msg = disp.get("message")
            if isinstance(msg, dict) and msg.get("content") is not None:
                c = msg["content"]
                return c if isinstance(c, str) else str(c)

        # First check well-known text keys directly
        for key in _TEXT_KEYS:
            if key in value and value[key] is not None:
                found = extract_display_text(value[key], _depth + 1)
                if found is not None:
                    return found

        # Single terminal node output wrapper: {node_id: {...}}
        if len(value) == 1:
            only_val = next(iter(value.values()))
            return extract_display_text(only_val, _depth + 1)
    return None


def _render_inline_ansi(line: str) -> str:
    """Render inline Markdown spans (code, bold, italic, links) with ANSI escapes."""
    code_spans: list[str] = []

    def _stash_code(m: re.Match[str]) -> str:
        code_spans.append(f"\033[38;5;110m{m.group(1)}\033[0m")
        return f"\x00CODE{len(code_spans) - 1}\x00"

    out = re.sub(r"`([^`]+)`", _stash_code, line)
    out = re.sub(r"\[([^\]]+)\]\((https?://[^\s)]+)\)", r"\033[4;38;5;110m\1\033[0m (\033[38;5;244m\2\033[0m)", out)
    out = re.sub(r"\*\*([^*]+)\*\*|__([^_]+)__", lambda m: f"\033[1;38;5;255m{m.group(1) or m.group(2)}\033[0m", out)
    out = re.sub(r"\*([^*]+)\*", r"\033[3m\1\033[0m", out)
    out = re.sub(r"~~([^~]+)~~", r"\033[9m\1\033[0m", out)

    for idx, code in enumerate(code_spans):
        out = out.replace(f"\x00CODE{idx}\x00", code)
    return out


def _render_ansi_fallback(text: str, width: int = 80) -> str:
    """Zero-dependency pure-ASCII ANSI Markdown renderer."""
    lines = text.splitlines()
    out: list[str] = []
    in_code = False
    rule_w = max(24, min(64, width - 4))

    for raw in lines:
        stripped = raw.strip()
        if stripped.startswith("```"):
            in_code = not in_code
            lang = stripped[3:].strip()
            if in_code:
                label = f" {lang} " if lang else ""
                out.append(f"\033[38;5;238m┌──{label}{'─' * max(1, rule_w - len(label) - 3)}\033[0m")
            else:
                out.append(f"\033[38;5;238m└{'─' * (rule_w - 1)}\033[0m")
            continue

        if in_code:
            out.append(f"\033[38;5;238m│\033[0m \033[38;5;252m{raw}\033[0m")
            continue

        if re.match(r"^[-*_]{3,}$", stripped):
            out.append("\033[38;5;238m" + "─" * rule_w + "\033[0m")
            continue

        heading = re.match(r"^(#{1,6})\s+(.+)$", raw)
        if heading:
            level = len(heading.group(1))
            title = heading.group(2).strip()
            color = "\033[1;38;5;255m" if level == 1 else "\033[1;38;5;110m"
            out.append(f"{color}{title}\033[0m")
            continue

        quote = re.match(r"^\s*>\s?(.*)$", raw)
        if quote:
            out.append(f"\033[38;5;244m│\033[0m {_render_inline_ansi(quote.group(1))}")
            continue

        ul = re.match(r"^(\s*)[-*+]\s+(.+)$", raw)
        if ul:
            out.append(f"{ul.group(1)}\033[38;5;244m-\033[0m {_render_inline_ansi(ul.group(2))}")
            continue

        ol = re.match(r"^(\s*)(\d+\.)\s+(.+)$", raw)
        if ol:
            out.append(f"{ol.group(1)}\033[38;5;221m{ol.group(2)}\033[0m {_render_inline_ansi(ol.group(3))}")
            continue

        out.append(_render_inline_ansi(raw))

    return "\n".join(out)


def render_markdown_to_console(text: str, use_color: bool | None = None, width: int | None = None) -> str:
    """Render Markdown string for terminal display with a calm, low-glare palette."""
    if not text:
        return ""
    color_enabled = sys.stdout.isatty() if use_color is None else use_color
    render_w = width or 100

    try:
        from rich.console import Console
        from rich.markdown import Markdown
        from rich.theme import Theme

        calm_theme = Theme(
            {
                "markdown.h1": "bold #e5e7eb",
                "markdown.h1.border": "#374151",
                "markdown.h2": "bold #93c5fd",
                "markdown.h3": "bold #cbd5e1",
                "markdown.h4": "bold #94a3b8",
                "markdown.h5": "#94a3b8",
                "markdown.h6": "#6b7280",
                "markdown.code": "#8cb4d8",
                "markdown.code_block": "#cbd5e1",
                "markdown.strong": "bold #f3f4f6",
                "markdown.em": "italic #d1d5db",
                "markdown.item.bullet": "#6b7280",
                "markdown.item.number": "#8cb4d8",
                "markdown.block_quote": "italic #94a3b8",
                "markdown.link": "underline #8cb4d8",
                "markdown.link_url": "#6b7280",
                "markdown.hr": "#374151",
            }
        )

        buf = io.StringIO()
        console = Console(
            file=buf,
            theme=calm_theme,
            force_terminal=color_enabled,
            no_color=not color_enabled,
            width=render_w,
        )
        console.print(Markdown(text, code_theme="ansi_dark"))
        return buf.getvalue().rstrip("\n")
    except Exception:
        return _render_ansi_fallback(text, width=render_w) if color_enabled else text


def print_markdown(text: str, use_color: bool | None = None, width: int | None = None) -> None:
    """Print rendered Markdown directly to stdout."""
    rendered = render_markdown_to_console(text, use_color=use_color, width=width)
    if rendered:
        print(rendered)


def _render_single_md_line(raw: str, *, in_code: bool, rule_w: int) -> tuple[str, bool]:
    """Render one completed Markdown line with our calm low-glare ANSI palette."""
    stripped = raw.strip()
    if stripped.startswith("```"):
        next_in_code = not in_code
        lang = stripped[3:].strip()
        if next_in_code:
            label = f" {lang} " if lang else ""
            return f"\033[38;5;238m┌──{label}{'─' * max(1, rule_w - len(label) - 3)}\033[0m", True
        return f"\033[38;5;238m└{'─' * max(1, rule_w - 1)}\033[0m", False

    if in_code:
        return f"\033[38;5;238m│\033[0m \033[38;5;252m{raw}\033[0m", True

    if re.match(r"^[-*_]{3,}$", stripped):
        return "\033[38;5;238m" + "─" * rule_w + "\033[0m", False

    heading = re.match(r"^(#{1,6})\s+(.+)$", raw)
    if heading:
        level = len(heading.group(1))
        title = _render_inline_ansi(heading.group(2).strip())
        color = "\033[1;38;5;255m" if level == 1 else "\033[1;38;5;110m"
        return f"{color}{title}\033[0m", False

    quote = re.match(r"^\s*>\s?(.*)$", raw)
    if quote:
        return f"\033[38;5;244m│\033[0m \033[3;38;5;249m{_render_inline_ansi(quote.group(1))}\033[0m", False

    ul = re.match(r"^(\s*)[-*+]\s+(.+)$", raw)
    if ul:
        return f"{ul.group(1)}\033[38;5;244m•\033[0m {_render_inline_ansi(ul.group(2))}", False

    ol = re.match(r"^(\s*)(\d+\.)\s+(.+)$", raw)
    if ol:
        return f"{ol.group(1)}\033[38;5;110m{ol.group(2)}\033[0m {_render_inline_ansi(ol.group(3))}", False

    return _render_inline_ansi(raw), False


class StreamingMarkdownWriter:
    """
    Real-time line-by-line Markdown streamer for TTY output.
    Writes raw tokens immediately for zero latency, then cleanly styles each line
    in place the moment a newline arrives (zero full-screen flicker or scrollback drift).
    """

    def __init__(self, stream: Any = None, *, use_color: bool = True) -> None:
        self._stream = stream if stream is not None else sys.stdout
        self._use_color = use_color
        self._cur_line = ""
        self._in_code = False

    def _term_cols(self) -> int:
        import shutil

        try:
            return max(20, shutil.get_terminal_size(fallback=(80, 24)).columns)
        except Exception:
            return 80

    def _display_width(self, s: str) -> int:
        import unicodedata

        w = 0
        for ch in s:
            if ord(ch) < 32:
                continue
            w += 2 if unicodedata.east_asian_width(ch) in ("W", "F") else 1
        return w

    def _commit_current_line(self, *, trailing_newline: bool) -> None:
        raw = self._cur_line
        self._cur_line = ""
        if not self._use_color:
            if trailing_newline:
                self._stream.write("\n")
            self._stream.flush()
            return

        cols = self._term_cols()
        rule_w = max(24, min(72, cols - 4))
        raw_w = self._display_width(raw)
        wrapped_rows = max(1, (raw_w + cols - 1) // cols) if raw_w > 0 else 1
        rewind = wrapped_rows - 1

        rendered, self._in_code = _render_single_md_line(raw, in_code=self._in_code, rule_w=rule_w)
        prefix = (f"\033[{rewind}A" if rewind > 0 else "") + "\r\033[J"
        suffix = "\n" if trailing_newline else ""
        self._stream.write(f"{prefix}{rendered}{suffix}")
        self._stream.flush()

    def write(self, chunk: str) -> None:
        if not chunk:
            return
        text = chunk.replace("\r\n", "\n").replace("\r", "")
        parts = text.split("\n")
        for idx, part in enumerate(parts):
            if part:
                self._cur_line += part
                self._stream.write(part)
                self._stream.flush()
            if idx < len(parts) - 1:
                self._commit_current_line(trailing_newline=True)

    def finish(self) -> None:
        if self._cur_line:
            self._commit_current_line(trailing_newline=True)
        elif self._in_code and self._use_color:
            cols = self._term_cols()
            rule_w = max(24, min(72, cols - 4))
            self._stream.write(f"\033[38;5;238m└{'─' * max(1, rule_w - 1)}\033[0m\n")
            self._stream.flush()
            self._in_code = False
