"""
Zero-dependency cross-platform interactive TUI input editor for AgenArc.

Inspired by @mariozechner/pi-tui:
- Bottom-anchored framed input box (zero stray hairlines in scrollback)
- Live scrolling `/` command palette rendered above the input box
- Tab completion, Enter accept/submit, Esc dismiss, Ctrl+L clear
- Command history (Up/Down when menu is closed), cursor editing (Left/Right/Home/End/Ctrl+A/E/U)
- Interactive list picker (used by `/resume` to browse & filter saved sessions)
- Strict `<= cols - 1` line truncation so Windows Terminal / PowerShell never auto-wrap
- Zero dots (`·`), zero emoji
"""

from __future__ import annotations

import os
import shutil
import sys
import time
from collections.abc import Callable
from dataclasses import dataclass
from typing import Any

from agenarc.cli.style import (
    bold,
    cyan,
    dim,
    display_width,
    hairline,
    rail,
    soft,
    supports_color,
    supports_unicode_box,
    term_width,
    truncate_width,
    yellow,
)


@dataclass(frozen=True)
class CompletionItem:
    """Single item shown in the live autocomplete popup or interactive picker."""

    insert: str
    label: str
    description: str = ""
    submit_on_enter: bool = False


def _read_key_win32(last_size: tuple[int, int] | None = None) -> tuple[str, str] | None:
    """
    Native Win32 Console Input reader using `ReadConsoleInputW`.
    Properly receives Chinese/CJK IME Unicode input AND modifier keys (Shift+Enter, Alt+Enter, Ctrl+J).
    Returns None if stdin is not a Win32 console handle (caller falls back to msvcrt).
    """
    import ctypes
    from ctypes import wintypes

    ctypes_mod: Any = ctypes
    kernel32 = ctypes_mod.windll.kernel32
    STD_INPUT_HANDLE = -10
    h_in = kernel32.GetStdHandle(STD_INPUT_HANDLE)
    if not h_in or h_in == ctypes.c_void_p(-1).value:
        return None

    orig_mode = wintypes.DWORD()
    if not kernel32.GetConsoleMode(h_in, ctypes.byref(orig_mode)):
        return None

    class _COORD(ctypes.Structure):
        _fields_ = [("X", wintypes.SHORT), ("Y", wintypes.SHORT)]

    class _KEY_EVENT_RECORD(ctypes.Structure):
        _fields_ = [
            ("bKeyDown", wintypes.BOOL),
            ("wRepeatCount", wintypes.WORD),
            ("wVirtualKeyCode", wintypes.WORD),
            ("wVirtualScanCode", wintypes.WORD),
            ("uChar", wintypes.WCHAR),
            ("dwControlKeyState", wintypes.DWORD),
        ]

    class _WINDOW_BUFFER_SIZE_RECORD(ctypes.Structure):
        _fields_ = [("dwSize", _COORD)]

    class _EVENT_UNION(ctypes.Union):
        _fields_ = [
            ("KeyEvent", _KEY_EVENT_RECORD),
            ("WindowBufferSizeEvent", _WINDOW_BUFFER_SIZE_RECORD),
            ("_pad", ctypes.c_byte * 16),
        ]

    class _INPUT_RECORD(ctypes.Structure):
        _fields_ = [
            ("EventType", wintypes.WORD),
            ("_pad", wintypes.WORD),
            ("Event", _EVENT_UNION),
        ]

    ENABLE_PROCESSED_INPUT = 0x0001
    ENABLE_LINE_INPUT = 0x0002
    ENABLE_ECHO_INPUT = 0x0004
    ENABLE_WINDOW_INPUT = 0x0008
    ENABLE_VIRTUAL_TERMINAL_INPUT = 0x0200

    SHIFT_PRESSED = 0x0010
    RIGHT_ALT_PRESSED = 0x0001
    LEFT_ALT_PRESSED = 0x0002
    RIGHT_CTRL_PRESSED = 0x0004
    LEFT_CTRL_PRESSED = 0x0008
    CTRL_MASK = RIGHT_CTRL_PRESSED | LEFT_CTRL_PRESSED
    ALT_MASK = RIGHT_ALT_PRESSED | LEFT_ALT_PRESSED

    KEY_EVENT = 0x0001
    WINDOW_BUFFER_SIZE_EVENT = 0x0004
    WAIT_TIMEOUT = 0x00000102

    new_mode = (
        orig_mode.value
        & ~(ENABLE_LINE_INPUT | ENABLE_ECHO_INPUT | ENABLE_VIRTUAL_TERMINAL_INPUT | ENABLE_PROCESSED_INPUT)
    ) | ENABLE_WINDOW_INPUT
    kernel32.SetConsoleMode(h_in, new_mode)

    rec = _INPUT_RECORD()
    n_read = wintypes.DWORD()
    pending_high_surrogate: str | None = None

    try:
        while True:
            wait_ms = 60 if last_size is not None else 0xFFFFFFFF
            wait_rc = kernel32.WaitForSingleObject(h_in, wait_ms)
            if wait_rc == WAIT_TIMEOUT:
                if last_size is not None:
                    cur = shutil.get_terminal_size(fallback=(80, 24))
                    if (cur.columns, cur.lines) != last_size:
                        return ("RESIZE", "")
                continue

            if not kernel32.ReadConsoleInputW(h_in, ctypes.byref(rec), 1, ctypes.byref(n_read)):
                return None
            if n_read.value == 0:
                continue

            if rec.EventType == WINDOW_BUFFER_SIZE_EVENT:
                if last_size is not None:
                    cur = shutil.get_terminal_size(fallback=(80, 24))
                    if (cur.columns, cur.lines) != last_size:
                        return ("RESIZE", "")
                continue

            if rec.EventType != KEY_EVENT:
                continue

            ke = rec.Event.KeyEvent
            if not ke.bKeyDown:
                continue

            vk = ke.wVirtualKeyCode
            ctrl_state = ke.dwControlKeyState
            ch = ke.uChar
            ch_ord = ord(ch) if ch else 0
            has_ctrl = bool(ctrl_state & CTRL_MASK)
            has_alt = bool(ctrl_state & ALT_MASK)
            has_shift = bool(ctrl_state & SHIFT_PRESSED)

            # Combine UTF-16 surrogate pairs (e.g. supplementary CJK / emoji)
            if 0xD800 <= ch_ord <= 0xDBFF:
                pending_high_surrogate = ch
                continue
            if pending_high_surrogate is not None:
                hi = pending_high_surrogate
                pending_high_surrogate = None
                if 0xDC00 <= ch_ord <= 0xDFFF:
                    combined = (hi + ch).encode("utf-16", "surrogatepass").decode("utf-16")
                    return ("CHAR", combined)

            # Enter vs Shift+Enter / Alt+Enter
            if vk == 0x0D or ch == "\r":
                if has_shift or has_alt:
                    return ("NEWLINE", "")
                return ("ENTER", "")

            if vk == 0x09 or ch == "\t":
                return ("TAB", "")
            if vk == 0x08 or ch in ("\x08", "\x7f"):
                return ("BACKSPACE", "")
            if vk == 0x1B or ch == "\x1b":
                return ("ESC", "")

            # Navigation keys
            vk_map = {
                0x26: "UP",
                0x28: "DOWN",
                0x25: "LEFT",
                0x27: "RIGHT",
                0x24: "HOME",
                0x23: "END",
                0x2E: "DELETE",
            }
            if vk in vk_map:
                return (vk_map[vk], "")

            # Ctrl shortcuts (ignore AltGr which sets both Ctrl+Alt)
            if has_ctrl and not has_alt:
                if vk == 0x43 or ch == "\x03":
                    return ("CTRL_C", "")
                if vk == 0x44 or ch == "\x04":
                    return ("CTRL_D", "")
                if vk == 0x41 or ch == "\x01":
                    return ("CTRL_A", "")
                if vk == 0x45 or ch == "\x05":
                    return ("CTRL_E", "")
                if vk == 0x4A or ch == "\x0a":
                    return ("NEWLINE", "")
                if vk == 0x4C or ch == "\x0c":
                    return ("CTRL_L", "")
                if vk == 0x55 or ch == "\x15":
                    return ("CTRL_U", "")

            if ch == "\x0a":
                return ("NEWLINE", "")

            # Printable Unicode characters (ASCII, Chinese/CJK IME, full-width punctuation, etc.)
            if ch_ord >= 32:
                return ("CHAR", ch)
    finally:
        kernel32.SetConsoleMode(h_in, orig_mode.value)


def _read_key(last_size: tuple[int, int] | None = None) -> tuple[str, str]:
    """Read a single logical key event (or RESIZE when terminal dimensions change)."""
    if os.name == "nt":
        win_res = _read_key_win32(last_size=last_size)
        if win_res is not None:
            return win_res

        import msvcrt

        msvcrt_mod: Any = msvcrt

        if last_size is not None:
            while not msvcrt_mod.kbhit():
                cur = shutil.get_terminal_size(fallback=(80, 24))
                if (cur.columns, cur.lines) != last_size:
                    return ("RESIZE", "")
                time.sleep(0.06)

        ch = msvcrt_mod.getwch()
        if ch in ("\x00", "\xe0"):
            code = msvcrt_mod.getwch()
            mapping = {
                "H": "UP",
                "P": "DOWN",
                "K": "LEFT",
                "M": "RIGHT",
                "G": "HOME",
                "O": "END",
                "S": "DELETE",
            }
            return (mapping.get(code, "UNKNOWN"), "")
        if ch == "\r":
            return ("ENTER", "")
        if ch == "\n":
            return ("NEWLINE", "")
        if ch == "\t":
            return ("TAB", "")
        if ch in ("\x08", "\x7f"):
            return ("BACKSPACE", "")
        if ch == "\x1b":
            return ("ESC", "")
        if ch == "\x03":
            return ("CTRL_C", "")
        if ch == "\x04":
            return ("CTRL_D", "")
        if ch == "\x01":
            return ("CTRL_A", "")
        if ch == "\x05":
            return ("CTRL_E", "")
        if ch == "\x0c":
            return ("CTRL_L", "")
        if ch == "\x15":
            return ("CTRL_U", "")
        if ord(ch) >= 32:
            return ("CHAR", ch)
        return ("UNKNOWN", "")

    import select
    import termios
    import tty

    termios_mod: Any = termios
    tty_mod: Any = tty

    fd = sys.stdin.fileno()
    old_settings = termios_mod.tcgetattr(fd)
    try:
        tty_mod.setraw(fd)
        if last_size is not None:
            while not select.select([fd], [], [], 0.06)[0]:
                cur = shutil.get_terminal_size(fallback=(80, 24))
                if (cur.columns, cur.lines) != last_size:
                    return ("RESIZE", "")
        b0 = os.read(fd, 1)
        if not b0:
            return ("CTRL_D", "")
        c0 = b0[0]
        if c0 == 13:
            return ("ENTER", "")
        if c0 == 10:
            return ("NEWLINE", "")
        if c0 == 9:
            return ("TAB", "")
        if c0 in (8, 127):
            return ("BACKSPACE", "")
        if c0 == 3:
            return ("CTRL_C", "")
        if c0 == 4:
            return ("CTRL_D", "")
        if c0 == 1:
            return ("CTRL_A", "")
        if c0 == 5:
            return ("CTRL_E", "")
        if c0 == 12:
            return ("CTRL_L", "")
        if c0 == 21:
            return ("CTRL_U", "")
        if c0 == 27:
            if select.select([fd], [], [], 0.025)[0]:
                b1 = os.read(fd, 1)
                if b1 in (b"\r", b"\n"):
                    return ("NEWLINE", "")
                if b1 in (b"[", b"O") and select.select([fd], [], [], 0.025)[0]:
                    seq = bytearray()
                    while select.select([fd], [], [], 0.015)[0] and len(seq) < 16:
                        nxt = os.read(fd, 1)
                        if not nxt:
                            break
                        seq.extend(nxt)
                        if 64 <= nxt[0] <= 126:
                            break
                    s = seq.decode("ascii", errors="ignore")
                    seq_map = {
                        "A": "UP",
                        "B": "DOWN",
                        "C": "RIGHT",
                        "D": "LEFT",
                        "H": "HOME",
                        "F": "END",
                        "3~": "DELETE",
                        "1~": "HOME",
                        "7~": "HOME",
                        "4~": "END",
                        "8~": "END",
                        "13;2u": "NEWLINE",
                        "13;3u": "NEWLINE",
                        "27;2;13~": "NEWLINE",
                    }
                    return (seq_map.get(s, "UNKNOWN"), "")
            return ("ESC", "")

        # Decode UTF-8 multi-byte characters (including CJK)
        buf = bytearray(b0)
        if c0 >= 0xC0:
            needed = 1 if (c0 & 0xE0) == 0xC0 else (2 if (c0 & 0xF0) == 0xE0 else 3)
            for _ in range(needed):
                if select.select([fd], [], [], 0.05)[0]:
                    buf.extend(os.read(fd, 1))
        ch = buf.decode("utf-8", errors="ignore")
        if ch and ord(ch[0]) >= 32:
            return ("CHAR", ch)
        return ("UNKNOWN", "")
    finally:
        termios_mod.tcsetattr(fd, termios_mod.TCSADRAIN, old_settings)


def _get_rows_available_below() -> int:
    """
    Return the number of terminal rows from the current cursor row down to the
    bottom of the visible window (inclusive), or 0 if unavailable.
    """
    if os.name == "nt":
        try:
            import ctypes
            from ctypes import wintypes

            class _COORD(ctypes.Structure):
                _fields_ = [("X", wintypes.SHORT), ("Y", wintypes.SHORT)]

            class _SMALL_RECT(ctypes.Structure):
                _fields_ = [
                    ("Left", wintypes.SHORT),
                    ("Top", wintypes.SHORT),
                    ("Right", wintypes.SHORT),
                    ("Bottom", wintypes.SHORT),
                ]

            class _CSBI(ctypes.Structure):
                _fields_ = [
                    ("dwSize", _COORD),
                    ("dwCursorPosition", _COORD),
                    ("wAttributes", wintypes.WORD),
                    ("srWindow", _SMALL_RECT),
                    ("dwMaximumWindowSize", _COORD),
                ]

            ctypes_mod: Any = ctypes
            kernel32 = ctypes_mod.windll.kernel32
            handle = kernel32.GetStdHandle(-11)  # STD_OUTPUT_HANDLE
            info = _CSBI()
            if kernel32.GetConsoleScreenBufferInfo(handle, ctypes.byref(info)):
                avail = int(info.srWindow.Bottom - info.dwCursorPosition.Y) + 1
                if avail > 0:
                    return avail
        except Exception:
            pass
    return 0


def _compute_scroll_window(total: int, selected: int, max_visible: int, prev_offset: int) -> int:
    """Keep `selected` inside `[offset, offset + max_visible)` with smooth scrolling."""
    if total <= max_visible:
        return 0
    offset = max(0, min(prev_offset, total - max_visible))
    if selected < offset:
        offset = selected
    elif selected >= offset + max_visible:
        offset = selected - max_visible + 1
    return offset


class TuiLineEditor:
    """Bottom-anchored framed input editor with live scrolling `/` command palette."""

    def __init__(
        self,
        *,
        completer: Callable[[str], list[CompletionItem]] | None = None,
        footer_provider: Callable[[], str] | None = None,
        max_menu_items: int = 7,
    ) -> None:
        self._completer = completer
        self._footer_provider = footer_provider
        self._max_menu_items = max_menu_items
        self._history: list[str] = []

    def add_history(self, line: str) -> None:
        cleaned = line.strip()
        if cleaned and (not self._history or self._history[-1] != cleaned):
            self._history.append(cleaned)

    def read_line(self, prompt_prefix: str = "> ") -> str:
        """Read one logical input (supports trailing `\\` multiline)."""
        is_tty = bool(
            hasattr(sys.stdin, "isatty")
            and sys.stdin.isatty()
            and hasattr(sys.stdout, "isatty")
            and sys.stdout.isatty()
        )
        if not is_tty:
            first = input(prompt_prefix)
            lines = [first]
            while lines[-1].endswith("\\"):
                lines[-1] = lines[-1][:-1]
                lines.append(input(". "))
            return "\n".join(lines).strip()

        first = self._read_interactive_line(prompt_prefix=prompt_prefix, allow_menu=True)
        if first == "\x0c":
            return "/clear"
        lines = [first]
        while lines[-1].endswith("\\"):
            lines[-1] = lines[-1][:-1]
            cont = self._read_interactive_line(prompt_prefix=". ", allow_menu=False)
            if cont == "\x0c":
                return "/clear"
            lines.append(cont)
        return "\n".join(lines).strip()

    def _read_interactive_line(self, *, prompt_prefix: str, allow_menu: bool) -> str:
        buf = ""
        cursor = 0
        hist_idx = len(self._history)
        saved_draft = ""
        menu_idx = 0
        menu_offset = 0
        menu_dismissed = False
        cursor_row = 0
        has_drawn = False
        last_line_widths: list[int] = []
        last_term_cols = shutil.get_terminal_size(fallback=(80, 24)).columns

        up_arrow = "↑" if supports_unicode_box() else "^"
        down_arrow = "↓" if supports_unicode_box() else "v"

        def get_items() -> list[CompletionItem]:
            if not allow_menu or menu_dismissed or not self._completer:
                return []
            if not buf.startswith("/"):
                return []
            return self._completer(buf)

        def build_frame() -> tuple[list[str], int, int]:
            nonlocal menu_idx, menu_offset
            w = term_width()
            items = get_items()
            if items:
                menu_idx = max(0, min(menu_idx, len(items) - 1))
                menu_offset = _compute_scroll_window(len(items), menu_idx, self._max_menu_items, menu_offset)
            else:
                menu_idx = 0
                menu_offset = 0

            lines: list[str] = []

            # 1. Live scrolling `/` popup ABOVE the bottom-anchored input box
            if items:
                end = min(len(items), menu_offset + self._max_menu_items)
                if menu_offset > 0:
                    lines.append(dim(f"    {up_arrow} {menu_offset} above"))
                for idx in range(menu_offset, end):
                    item = items[idx]
                    is_sel = idx == menu_idx
                    marker = cyan(">") if is_sel else " "
                    lbl_raw = truncate_width(item.label, 16)
                    lbl_pad = lbl_raw + (" " * max(0, 16 - display_width(lbl_raw)))
                    lbl = bold(lbl_pad) if is_sel else soft(lbl_pad)
                    desc_max = max(8, w - 24)
                    desc = truncate_width(item.description, desc_max)
                    desc_s = cyan(desc) if is_sel else dim(desc)
                    lines.append(f"  {marker} {lbl}  {desc_s}")
                remaining = len(items) - end
                if remaining > 0:
                    lines.append(dim(f"    {down_arrow} {remaining} more  ({menu_idx + 1}/{len(items)})"))
                elif len(items) > self._max_menu_items:
                    lines.append(dim(f"    {menu_idx + 1}/{len(items)}"))

            # 2. Top solid hairline
            if allow_menu:
                lines.append(hairline(w))

            # 3. Multiline input rows (supports Shift+Enter / Alt+Enter / Ctrl+J newlines + CJK)
            p_w = display_width(prompt_prefix)
            avail = max(12, w - p_w - 1)
            p_vis = cyan(prompt_prefix) if supports_color(sys.stdout) else prompt_prefix
            cont_prefix = " " * p_w

            buf_lines = buf.split("\n")
            before_cursor = buf[:cursor]
            cur_line_idx = before_cursor.count("\n")
            cur_col_in_line = len(before_cursor) - (before_cursor.rfind("\n") + 1)

            input_row = len(lines)
            cursor_col = p_w

            for line_i, raw_ln in enumerate(buf_lines):
                pfx = p_vis if line_i == 0 else cont_prefix
                is_cur_line = line_i == cur_line_idx
                vis_ln = raw_ln
                vis_cur = cur_col_in_line if is_cur_line else 0
                if display_width(raw_ln) > avail:
                    if is_cur_line:
                        start = 0
                        while display_width(raw_ln[start:cur_col_in_line]) > avail - 2 and start < cur_col_in_line:
                            start += 1
                        acc: list[str] = []
                        used = 0
                        for ch in raw_ln[start:]:
                            cw = display_width(ch)
                            if used + cw > avail:
                                break
                            acc.append(ch)
                            used += cw
                        vis_ln = "".join(acc)
                        vis_cur = cur_col_in_line - start
                    else:
                        vis_ln = truncate_width(raw_ln, avail)
                if is_cur_line:
                    input_row = len(lines)
                    cursor_col = p_w + display_width(vis_ln[:vis_cur])
                lines.append(f"{pfx}{vis_ln}")

            # 4. Bottom solid hairline + clean status footer (or keybind hint)
            if allow_menu:
                lines.append(hairline(w))
                if items:
                    hint = truncate_width(f"Tab complete   {up_arrow}{down_arrow} select   Enter run   Esc close", w)
                    lines.append(dim(hint))
                elif self._footer_provider:
                    footer = self._footer_provider()
                    if footer:
                        lines.append(footer)

            return lines, input_row, cursor_col

        def _wrapped_rows_above_cursor(new_cols: int) -> int:
            """Compute actual visual rows above the cursor after terminal soft-wrapping."""
            cols = max(1, new_cols)
            if not has_drawn or cursor_row <= 0:
                return 0
            if cols >= last_term_cols or not last_line_widths:
                return cursor_row
            rows = 0
            for w_ln in last_line_widths[:cursor_row]:
                rows += max(1, (w_ln + cols - 1) // cols) if w_ln > 0 else 1
            return rows

        def redraw(*, on_resize: bool = False) -> None:
            nonlocal cursor_row, has_drawn, last_line_widths, last_term_cols
            cur_cols = shutil.get_terminal_size(fallback=(80, 24)).columns
            lines, rel_input_row, cursor_col = build_frame()
            out: list[str] = []

            if has_drawn:
                rewind = _wrapped_rows_above_cursor(cur_cols) if on_resize else cursor_row
                if rewind > 0:
                    out.append(f"\033[{rewind}A")
                out.append("\r\033[J")

            for i, ln in enumerate(lines):
                out.append(ln)
                if i < len(lines) - 1:
                    out.append("\n")

            up = (len(lines) - 1) - rel_input_row
            if up > 0:
                out.append(f"\033[{up}A")
            out.append(f"\r\033[{cursor_col}C" if cursor_col > 0 else "\r")

            cursor_row = rel_input_row
            has_drawn = True
            last_line_widths = [display_width(ln) for ln in lines]
            last_term_cols = cur_cols
            sys.stdout.write("".join(out))
            sys.stdout.flush()

        def clear_frame() -> None:
            nonlocal cursor_row, has_drawn, last_line_widths
            if not has_drawn:
                return
            cur_cols = shutil.get_terminal_size(fallback=(80, 24)).columns
            rewind = _wrapped_rows_above_cursor(cur_cols)
            out: list[str] = []
            if rewind > 0:
                out.append(f"\033[{rewind}A")
            out.append("\r\033[J")
            cursor_row = 0
            has_drawn = False
            last_line_widths = []
            sys.stdout.write("".join(out))
            sys.stdout.flush()

        redraw()
        while True:
            cur_sz = shutil.get_terminal_size(fallback=(80, 24))
            ktype, kval = _read_key(last_size=(cur_sz.columns, cur_sz.lines))
            if ktype == "RESIZE":
                redraw(on_resize=True)
                continue
            items = get_items()

            if ktype == "CTRL_C":
                clear_frame()
                raise KeyboardInterrupt

            if ktype == "CTRL_D":
                if not buf:
                    clear_frame()
                    raise EOFError
                continue

            if ktype == "CTRL_L":
                clear_frame()
                return "\x0c"

            if ktype == "ESC":
                if items:
                    menu_dismissed = True
                elif buf:
                    buf = ""
                    cursor = 0
                redraw()
                continue

            if ktype == "TAB":
                if items:
                    sel = items[menu_idx]
                    buf = sel.insert
                    cursor = len(buf)
                    menu_idx = 0
                    menu_offset = 0
                    menu_dismissed = not buf.endswith(" ")
                    redraw()
                continue

            if ktype == "NEWLINE":
                buf = buf[:cursor] + "\n" + buf[cursor:]
                cursor += 1
                menu_dismissed = True
                redraw()
                continue

            if ktype == "ENTER":
                if items:
                    sel = items[menu_idx]
                    exact_match = buf.strip().lower() == sel.insert.strip().lower()
                    if not exact_match:
                        buf = sel.insert
                        cursor = len(buf)
                        if not sel.submit_on_enter:
                            menu_idx = 0
                            menu_offset = 0
                            menu_dismissed = False
                            redraw()
                            continue
                clear_frame()
                return buf

            if ktype == "UP":
                if items:
                    menu_idx = (menu_idx - 1) % len(items)
                elif "\n" in buf[:cursor]:
                    # Move cursor up one line inside multiline buffer
                    line_start = buf.rfind("\n", 0, cursor) + 1
                    col_offset = cursor - line_start
                    prev_end = line_start - 1
                    prev_start = buf.rfind("\n", 0, prev_end) + 1
                    cursor = min(prev_end, prev_start + col_offset)
                elif self._history and hist_idx > 0:
                    if hist_idx == len(self._history):
                        saved_draft = buf
                    hist_idx -= 1
                    buf = self._history[hist_idx]
                    cursor = len(buf)
                    menu_dismissed = True
                redraw()
                continue

            if ktype == "DOWN":
                if items:
                    menu_idx = (menu_idx + 1) % len(items)
                elif "\n" in buf[cursor:]:
                    # Move cursor down one line inside multiline buffer
                    line_start = buf.rfind("\n", 0, cursor) + 1
                    col_offset = cursor - line_start
                    next_nl = buf.find("\n", cursor)
                    next_start = next_nl + 1
                    next_end = buf.find("\n", next_start)
                    if next_end < 0:
                        next_end = len(buf)
                    cursor = min(next_end, next_start + col_offset)
                elif hist_idx < len(self._history):
                    hist_idx += 1
                    buf = saved_draft if hist_idx == len(self._history) else self._history[hist_idx]
                    cursor = len(buf)
                    menu_dismissed = True
                redraw()
                continue

            if ktype == "LEFT":
                if cursor > 0:
                    cursor -= 1
                redraw()
                continue

            if ktype == "RIGHT":
                if cursor < len(buf):
                    cursor += 1
                redraw()
                continue

            if ktype in ("HOME", "CTRL_A"):
                cursor = buf.rfind("\n", 0, cursor) + 1
                redraw()
                continue

            if ktype in ("END", "CTRL_E"):
                nxt_nl = buf.find("\n", cursor)
                cursor = len(buf) if nxt_nl < 0 else nxt_nl
                redraw()
                continue

            if ktype == "CTRL_U":
                buf = buf[cursor:]
                cursor = 0
                menu_dismissed = False
                redraw()
                continue

            if ktype == "BACKSPACE":
                if cursor > 0:
                    buf = buf[: cursor - 1] + buf[cursor:]
                    cursor -= 1
                    menu_idx = 0
                    menu_offset = 0
                    menu_dismissed = False
                redraw()
                continue

            if ktype == "DELETE":
                if cursor < len(buf):
                    buf = buf[:cursor] + buf[cursor + 1 :]
                    menu_idx = 0
                    menu_offset = 0
                    menu_dismissed = False
                redraw()
                continue

            if ktype == "CHAR" and kval:
                buf = buf[:cursor] + kval + buf[cursor:]
                cursor += len(kval)
                menu_idx = 0
                menu_offset = 0
                menu_dismissed = False
                redraw()


def pick_from_list(
    title: str,
    items: list[CompletionItem],
    *,
    max_visible: int = 10,
) -> CompletionItem | None:
    """Inline interactive picker with live search filter & scrolling viewport."""
    if not items:
        return None

    is_tty = bool(
        hasattr(sys.stdin, "isatty") and sys.stdin.isatty() and hasattr(sys.stdout, "isatty") and sys.stdout.isatty()
    )
    if not is_tty:
        print(bold(title))
        for i, it in enumerate(items, 1):
            print(f"  {cyan(str(i))}. {bold(it.label)}  {dim(it.description)}")
        try:
            raw = input("Select number (blank to cancel): ").strip()
        except (EOFError, KeyboardInterrupt):
            return None
        if raw.isdigit():
            idx = int(raw) - 1
            if 0 <= idx < len(items):
                return items[idx]
        return None

    up_arrow = "↑" if supports_unicode_box() else "^"
    down_arrow = "↓" if supports_unicode_box() else "v"
    query = ""
    sel_idx = 0
    scroll_offset = 0
    rendered_lines = 0

    def filtered() -> list[CompletionItem]:
        q = query.strip().lower()
        if not q:
            return items
        return [it for it in items if q in it.label.lower() or q in it.description.lower() or q in it.insert.lower()]

    def draw(clear_only: bool = False) -> None:
        nonlocal rendered_lines, sel_idx, scroll_offset
        w = term_width()
        lines: list[str] = []
        if not clear_only:
            matched = filtered()
            if matched:
                sel_idx = max(0, min(sel_idx, len(matched) - 1))
                scroll_offset = _compute_scroll_window(len(matched), sel_idx, max_visible, scroll_offset)
            else:
                sel_idx = 0
                scroll_offset = 0

            lines.append(f"{rail('cyan')} {bold(title)}  {dim(f'{len(matched)}/{len(items)}')}")
            filter_disp = soft(query) if query else dim("type to filter...")
            lines.append(f"{rail('muted')} {dim('filter')}  {filter_disp}")
            lines.append(hairline(w))

            if not matched:
                lines.append(f"  {yellow('No matching sessions')}")
            else:
                end = min(len(matched), scroll_offset + max_visible)
                if scroll_offset > 0:
                    lines.append(dim(f"    {up_arrow} {scroll_offset} above"))
                for idx in range(scroll_offset, end):
                    it = matched[idx]
                    is_sel = idx == sel_idx
                    marker = cyan(">") if is_sel else " "
                    lbl = bold(it.label) if is_sel else soft(it.label)
                    desc_max = max(10, w - display_width(it.label) - 8)
                    desc = truncate_width(it.description, desc_max)
                    desc_s = cyan(desc) if is_sel else dim(desc)
                    lines.append(f"  {marker} {lbl}  {desc_s}")
                rem = len(matched) - end
                if rem > 0:
                    lines.append(dim(f"    {down_arrow} {rem} more  ({sel_idx + 1}/{len(matched)})"))

            lines.append(hairline(w))
            lines.append(dim(truncate_width(f"  {up_arrow}{down_arrow} move   Enter resume   Esc cancel", w)))

        out: list[str] = []
        if rendered_lines > 0:
            out.append(f"\033[{rendered_lines}A")
        total = max(rendered_lines, len(lines))
        for i in range(total):
            out.append("\r\033[2K")
            if i < len(lines):
                out.append(lines[i])
            out.append("\n")
        if total > len(lines):
            out.append(f"\033[{total - len(lines)}A")
        rendered_lines = len(lines)
        sys.stdout.write("".join(out))
        sys.stdout.flush()

    draw()
    while True:
        cur_sz = shutil.get_terminal_size(fallback=(80, 24))
        ktype, kval = _read_key(last_size=(cur_sz.columns, cur_sz.lines))
        if ktype == "RESIZE":
            draw()
            continue
        matched = filtered()

        if ktype in ("ESC", "CTRL_C", "CTRL_D"):
            draw(clear_only=True)
            return None

        if ktype == "ENTER":
            chosen = matched[sel_idx] if matched else None
            draw(clear_only=True)
            return chosen

        if ktype == "UP":
            if matched:
                sel_idx = (sel_idx - 1) % len(matched)
            draw()
            continue

        if ktype == "DOWN":
            if matched:
                sel_idx = (sel_idx + 1) % len(matched)
            draw()
            continue

        if ktype == "BACKSPACE":
            if query:
                query = query[:-1]
                sel_idx = 0
                scroll_offset = 0
            draw()
            continue

        if ktype == "CTRL_U":
            query = ""
            sel_idx = 0
            scroll_offset = 0
            draw()
            continue

        if ktype == "CHAR" and kval:
            query += kval
            sel_idx = 0
            scroll_offset = 0
            draw()
