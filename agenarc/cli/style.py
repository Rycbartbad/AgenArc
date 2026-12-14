"""
Zero-dependency terminal typography & color system for AgenArc CLI & TUI.

Clean typographic solid lines + refined 256-color ANSI palette (zero emoji).
Automatically respects TTY detection, `NO_COLOR`, and `FORCE_COLOR`.
"""

from __future__ import annotations

import contextlib
import os
import re
import shutil
import sys
import unicodedata
from typing import TextIO

_RESET = "\033[0m"
_BOLD = "\033[1m"
_ITALIC = "\033[3m"
_UNDERLINE = "\033[4m"

# Refined dark-terminal 256-color palette
_FG_WHITE = "\033[38;5;255m"
_FG_SOFT = "\033[38;5;250m"
_FG_MUTED = "\033[38;5;244m"
_FG_DIMMER = "\033[38;5;240m"
_FG_HAIRLINE = "\033[38;5;238m"
_FG_CYAN = "\033[38;5;110m"
_FG_BLUE = "\033[38;5;109m"
_FG_ICE = "\033[38;5;111m"
_FG_PERIWINKLE = "\033[38;5;147m"
_FG_GREEN = "\033[38;5;114m"
_FG_RED = "\033[38;5;203m"
_FG_AMBER = "\033[38;5;221m"
_FG_LAVENDER = "\033[38;5;141m"

# TrueColor tinted backgrounds (clearly visible on dark #1C1C1C terminals)
_BG_USER = "\033[48;2;36;45;58m"
_BG_CARD = "\033[48;2;34;39;47m"

_ANSI_RE = re.compile(r"\033\[[0-9;]*m")
_VT_ENABLED = False


def _enable_windows_vt() -> None:
    global _VT_ENABLED
    if _VT_ENABLED or os.name != "nt":
        return
    _VT_ENABLED = True
    with contextlib.suppress(Exception):
        os.system("")


def supports_color(stream: TextIO | None = None) -> bool:
    """Return True when ANSI colors should be emitted for `stream`."""
    if os.environ.get("NO_COLOR"):
        return False
    if os.environ.get("FORCE_COLOR"):
        _enable_windows_vt()
        return True
    target = stream or sys.stdout
    is_tty = bool(hasattr(target, "isatty") and target.isatty())
    if is_tty:
        _enable_windows_vt()
    return is_tty


def supports_unicode_box(stream: TextIO | None = None) -> bool:
    enc = getattr(stream or sys.stdout, "encoding", None) or "utf-8"
    try:
        "─│↑↓".encode(enc)
        return True
    except Exception:
        return False


def term_width(default: int = 80, min_width: int = 40, right_margin: int = 2) -> int:
    """Return responsive terminal width stretched to window with a clean right margin."""
    try:
        cols = shutil.get_terminal_size(fallback=(default, 24)).columns
    except Exception:
        cols = default
    usable = max(20, cols - max(1, right_margin))
    return max(min(min_width, usable), usable)


def term_height(default: int = 24) -> int:
    """Return current terminal row height."""
    try:
        return max(10, shutil.get_terminal_size(fallback=(80, default)).lines)
    except Exception:
        return default


def display_width(text: str) -> int:
    """Compute visible terminal column width (ignores ANSI escapes, counts CJK as 2)."""
    plain = _ANSI_RE.sub("", text)
    w = 0
    for ch in plain:
        if ord(ch) < 32:
            continue
        ea = unicodedata.east_asian_width(ch)
        w += 2 if ea in ("W", "F") else 1
    return w


def truncate_width(text: str, max_cols: int) -> str:
    """Truncate plain text so its display width does not exceed `max_cols`."""
    if max_cols <= 0:
        return ""
    if display_width(text) <= max_cols:
        return text
    out: list[str] = []
    used = 0
    limit = max(0, max_cols - 3)
    for ch in text:
        cw = 2 if unicodedata.east_asian_width(ch) in ("W", "F") else 1
        if used + cw > limit:
            break
        out.append(ch)
        used += cw
    return "".join(out) + ("..." if max_cols >= 3 else "")


def paint(text: str, *codes: str, stream: TextIO | None = None) -> str:
    if not codes or not supports_color(stream):
        return text
    return f"{''.join(codes)}{text}{_RESET}"


def bold(text: str, stream: TextIO | None = None) -> str:
    return paint(text, _BOLD, _FG_WHITE, stream=stream)


def soft(text: str, stream: TextIO | None = None) -> str:
    return paint(text, _FG_SOFT, stream=stream)


def dim(text: str, stream: TextIO | None = None) -> str:
    return paint(text, _FG_MUTED, stream=stream)


def dimmer(text: str, stream: TextIO | None = None) -> str:
    return paint(text, _FG_DIMMER, stream=stream)


def italic(text: str, stream: TextIO | None = None) -> str:
    return paint(text, _ITALIC, _FG_MUTED, stream=stream)


def cyan(text: str, stream: TextIO | None = None) -> str:
    return paint(text, _FG_CYAN, stream=stream)


def blue(text: str, stream: TextIO | None = None) -> str:
    return paint(text, _FG_BLUE, stream=stream)


def green(text: str, stream: TextIO | None = None) -> str:
    return paint(text, _FG_GREEN, stream=stream)


def red(text: str, stream: TextIO | None = None) -> str:
    return paint(text, _FG_RED, stream=stream)


def yellow(text: str, stream: TextIO | None = None) -> str:
    return paint(text, _FG_AMBER, stream=stream)


def magenta(text: str, stream: TextIO | None = None) -> str:
    return paint(text, _FG_LAVENDER, stream=stream)


def link(url: str, stream: TextIO | None = None) -> str:
    return paint(url, _BOLD, _UNDERLINE, _FG_CYAN, stream=stream)


def hairline(width: int | None = None, char: str | None = None, stream: TextIO | None = None) -> str:
    """Return a full-width subtle solid divider line."""
    w = width if width is not None else term_width()
    ch = char if char is not None else ("─" if supports_unicode_box(stream) else "-")
    return paint(ch * max(1, w), _FG_HAIRLINE, stream=stream)


def rail(color: str = "muted", stream: TextIO | None = None) -> str:
    """Return a solid vertical left-rail accent character."""
    cmap = {
        "muted": _FG_HAIRLINE,
        "cyan": _FG_CYAN,
        "blue": _FG_BLUE,
        "green": _FG_GREEN,
        "amber": _FG_AMBER,
        "red": _FG_RED,
        "lavender": _FG_LAVENDER,
    }
    ch = "│" if supports_unicode_box(stream) else "|"
    return paint(ch, cmap.get(color, _FG_HAIRLINE), stream=stream)


def user_bubble_lines(text: str, width: int | None = None, stream: TextIO | None = None) -> list[str]:
    """
    Format user message lines with a full-width subtle dark background card
    and a solid cyan left accent bar.
    """
    w = width if width is not None else term_width()
    bar_ch = "│" if supports_unicode_box(stream) else "|"
    inner_max = max(12, w - 4)  # "│  " (3 cols) + 1 trailing pad
    use_color = supports_color(stream)

    # Wrap long lines cleanly by display width so background fills evenly
    wrapped: list[str] = []
    for raw_line in text.splitlines() or [""]:
        if display_width(raw_line) <= inner_max:
            wrapped.append(raw_line)
            continue
        cur: list[str] = []
        cur_w = 0
        for ch in raw_line:
            cw = display_width(ch)
            if cur_w + cw > inner_max and cur:
                wrapped.append("".join(cur))
                cur = [ch]
                cur_w = cw
            else:
                cur.append(ch)
                cur_w += cw
        if cur:
            wrapped.append("".join(cur))

    rendered: list[str] = []
    for ln in wrapped:
        pad = max(1, w - 3 - display_width(ln))
        if use_color:
            rendered.append(f"{_BG_USER}{_FG_CYAN}{bar_ch}{_FG_WHITE}  {ln}{' ' * pad}{_RESET}")
        else:
            rendered.append(f"{bar_ch}  {ln}")
    return rendered


def status_card(text: str, accent: str = "cyan", width: int | None = None, stream: TextIO | None = None) -> str:
    """Render a full-width tinted notification strip with a colored left `│` bar."""
    w = width if width is not None else term_width()
    bar_ch = "│" if supports_unicode_box(stream) else "|"
    if not supports_color(stream):
        return f"{bar_ch}  {text}"
    cmap = {
        "muted": _FG_MUTED,
        "cyan": _FG_CYAN,
        "blue": _FG_BLUE,
        "green": _FG_GREEN,
        "amber": _FG_AMBER,
        "red": _FG_RED,
        "lavender": _FG_LAVENDER,
    }
    bar_fg = cmap.get(accent, _FG_CYAN)
    # Re-apply card background after any inner ANSI reset so the tint stays continuous edge-to-edge
    inner = text.replace(_RESET, f"{_RESET}{_BG_CARD}{_FG_SOFT}")
    pad = max(1, w - 3 - display_width(text))
    return f"{_BG_CARD}{bar_fg}{bar_ch}{_FG_SOFT}  {inner}{' ' * pad}{_RESET}"


def footer_bar(left: str, right: str, width: int | None = None) -> str:
    """Build a left-right aligned footer row without noisy separators."""
    w = width if width is not None else term_width()
    lw = display_width(left)
    rw = display_width(right)
    gap = w - lw - rw
    if gap >= 2:
        return f"{left}{' ' * gap}{right}"
    if lw + 2 < w:
        return left
    return left


def agenarc_logo_lines(version: str = "0.8.2", stream: TextIO | None = None) -> list[str]:
    """
    Return a compact transparent-background 6x6 per-pixel TrueColor half-block emblem
    (3 rows x 6 cols = exact 1:1 visual square, flush with the 3 header lines)
    matching `favicon.svg`.
    """
    if not supports_unicode_box(stream) or not supports_color(stream):
        return [
            "  /\\ ",
            " /o \\",
            "_/  \\",
        ]

    # Handcrafted 6x6 per-pixel RGB hex map (None = transparent terminal background)
    pixel_map: tuple[tuple[str | None, ...], ...] = (
        # Row 0: apex (#B2F5FF)
        (None, None, None, "#B2F5FF", None, None),
        # Row 1: upper arch (#B2F5FF -> #3EB6FF)
        (None, None, "#7AD9FF", "#3EB6FF", "#54A9FC", None),
        # Row 2: arch shoulders (#3EB6FF -> #7E85F2)
        (None, None, "#3EB6FF", None, "#6B95F6", "#7E85F2"),
        # Row 3: opening arch
        (None, "#3EB6FF", "#5B9EF8", None, None, "#9685F5"),
        # Row 4: sweeping left tail + floating center dot (#FFFFFF) + right leg
        ("#3EB6FF", "#5F9BF8", None, "#FFFFFF", None, "#B086F8"),
        # Row 5: baseline (#C686FA)
        ("#5B9EF8", None, None, None, None, "#C686FA"),
    )

    def _rgb(hex_c: str) -> tuple[int, int, int]:
        return int(hex_c[1:3], 16), int(hex_c[3:5], 16), int(hex_c[5:7], 16)

    def _cell(top_c: str | None, bot_c: str | None) -> str:
        if top_c is None and bot_c is None:
            return " "
        if top_c is None:
            r, g, b = _rgb(bot_c)  # type: ignore[arg-type]
            return f"\033[38;2;{r};{g};{b}m▄\033[0m"
        if bot_c is None:
            r, g, b = _rgb(top_c)
            return f"\033[38;2;{r};{g};{b}m▀\033[0m"
        if top_c == bot_c:
            r, g, b = _rgb(top_c)
            return f"\033[38;2;{r};{g};{b}m█\033[0m"
        tr, tg, tb = _rgb(top_c)
        br, bg, bb = _rgb(bot_c)
        return f"\033[38;2;{tr};{tg};{tb};48;2;{br};{bg};{bb}m▀\033[0m"

    out: list[str] = []
    for r in range(0, len(pixel_map), 2):
        row_top = pixel_map[r]
        row_bot = pixel_map[r + 1]
        out.append("".join(_cell(row_top[c], row_bot[c]) for c in range(len(row_top))))
    return out


def format_tokens(count: int) -> str:
    if count >= 1_000_000:
        return f"{count / 1_000_000:.1f}M"
    if count >= 1_000:
        return f"{count / 1_000:.1f}k"
    return str(count)


def format_duration(seconds: float) -> str:
    if seconds < 60:
        return f"{seconds:.1f}s"
    mins = int(seconds // 60)
    rem = seconds % 60
    return f"{mins}m {rem:04.1f}s"


def print_rule(width: int = 56, stream: TextIO | None = None) -> None:
    out = stream or sys.stdout
    ch = "─" if supports_unicode_box(out) else "-"
    print(f"  {paint(ch * width, _FG_HAIRLINE, stream=out)}", file=out)


def print_header(title: str, subtitle: str | None = None, stream: TextIO | None = None) -> None:
    out = stream or sys.stdout
    brand = paint("AGENARC", _BOLD, _FG_CYAN, stream=out)
    sep = paint("/", _FG_HAIRLINE, stream=out)
    section = paint(title, _BOLD, _FG_WHITE, stream=out)
    line = f"  {brand} {sep} {section}"
    if subtitle:
        line += f"  {paint(subtitle, _FG_MUTED, stream=out)}"
    print(line, file=out)
    print_rule(stream=out)


def print_section(title: str, count: int | None = None, stream: TextIO | None = None) -> None:
    out = stream or sys.stdout
    suffix = f" {paint(f'({count})', _FG_MUTED, stream=out)}" if count is not None else ""
    print(f"\n  {paint(title.upper(), _BOLD, _FG_BLUE, stream=out)}{suffix}", file=out)


def print_kv(label: str, value: str, *, width: int = 10, stream: TextIO | None = None) -> None:
    out = stream or sys.stdout
    lbl = paint(f"{label:<{width}}", _FG_MUTED, stream=out)
    print(f"  {lbl}  {value}", file=out)


def print_ok(message: str, stream: TextIO | None = None) -> None:
    out = stream or sys.stdout
    tag = paint("OK", _BOLD, _FG_GREEN, stream=out)
    print(f"  {tag}    {message}", file=out)


def print_err(message: str, stream: TextIO | None = None) -> None:
    out = stream or sys.stderr
    tag = paint("ERR", _BOLD, _FG_RED, stream=out)
    print(f"  {tag}   {message}", file=out)


def print_warn(message: str, stream: TextIO | None = None) -> None:
    out = stream or sys.stderr
    tag = paint("WARN", _BOLD, _FG_AMBER, stream=out)
    print(f"  {tag}  {message}", file=out)


def node_type_badge(node_type: str, *, width: int = 16, stream: TextIO | None = None) -> str:
    palette = {
        "Trigger": _FG_GREEN,
        "LLM_Task": _FG_LAVENDER,
        "Prompt_Builder": _FG_BLUE,
        "Message_Filter": _FG_CYAN,
        "String_Op": _FG_CYAN,
        "Router": _FG_AMBER,
        "Join": _FG_AMBER,
        "Script_Node": _FG_CYAN,
        "Storage": _FG_BLUE,
        "Context": _FG_BLUE,
        "Display": _FG_GREEN,
        "SubGraph": _FG_LAVENDER,
        "Plugin": _FG_AMBER,
    }
    color = palette.get(node_type, _FG_MUTED)
    padded = f"{node_type:<{width}}"
    return paint(padded, color, stream=stream)


def status_badge(status: str, stream: TextIO | None = None) -> str:
    s = status.upper()
    if s in ("COMPLETED", "SUCCESS", "OK"):
        return paint(f"{s:<9}", _BOLD, _FG_GREEN, stream=stream)
    if s in ("FAILED", "ERROR", "ERR"):
        return paint(f"{s:<9}", _BOLD, _FG_RED, stream=stream)
    if s in ("SKIPPED", "WARNING", "WARN"):
        return paint(f"{s:<9}", _FG_AMBER, stream=stream)
    return paint(f"{s:<9}", _FG_MUTED, stream=stream)


def repl_prompt() -> str:
    if supports_color(sys.stdout):
        return f"{_FG_CYAN}>{_RESET} "
    return "> "


def repl_continuation_prompt() -> str:
    if supports_color(sys.stdout):
        return f"{_FG_MUTED}.{_RESET} "
    return ". "
