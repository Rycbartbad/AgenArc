"""
Pi-agent inspired interactive TUI shell for AgenArc.

Features:
- Clears terminal on startup and renders a geometric gradient AGENARC hero header
- Anchors the framed input dialog at the bottom of the terminal
- Full-width charcoal-tinted user message cards with cyan left accent rail
- Live scrolling `/` command palette & argument autocomplete (Tab / Enter / Up / Down)
- Interactive `/resume` session picker backed by MemoryStore
- Live single-line working spinner driven by ExecutionHook
- Zero dots (`·`), zero emoji, clean left-right footer spacing
"""

from __future__ import annotations

import asyncio
import contextlib
import json
import os
import sys
import threading
import time
import uuid
from pathlib import Path
from typing import Any

from agenarc import __version__
from agenarc.cli.commands import print_error
from agenarc.cli.markdown_render import (
    StreamingMarkdownWriter,
    extract_display_envelope,
    extract_display_text,
    print_markdown,
)
from agenarc.cli.style import (
    agenarc_logo_lines,
    blue,
    bold,
    cyan,
    dim,
    dimmer,
    footer_bar,
    format_duration,
    format_tokens,
    green,
    italic,
    magenta,
    rail,
    red,
    soft,
    status_badge,
    status_card,
    supports_color,
    term_width,
    truncate_width,
    user_bubble_lines,
    yellow,
)
from agenarc.cli.tui_input import CompletionItem, TuiLineEditor, pick_from_list
from agenarc.engine.executor import ExecutionEngine, ExecutionMode
from agenarc.engine.hooks import ExecutionHook
from agenarc.engine.memory_store import MemoryStore
from agenarc.engine.state import StateManager
from agenarc.protocol.loader import LoaderError
from agenarc.runtime import AgentRuntime, parse_execution_mode

_VERSION = __version__

_SLASH_COMMANDS: tuple[tuple[str, str, str, bool], ...] = (
    ("/resume", "/resume", "Resume a saved session", True),
    ("/new", "/new", "Start a new session", True),
    ("/clear", "/clear", "Clear screen", True),
    ("/steps", "/steps", "Toggle thinking & tool trace", True),
    ("/logs", "/logs", "Toggle node logs", True),
    ("/info", "/info", "Show agent & session info", True),
    ("/exit", "/exit", "Exit TUI", True),
)


def _new_session_id() -> str:
    return f"sess_{uuid.uuid4().hex[:8]}"


def _format_relative_time(ts: float) -> str:
    if not ts or ts <= 0:
        return ""
    delta = max(0.0, time.time() - ts)
    if delta < 60:
        return f"{int(delta)}s ago"
    if delta < 3600:
        return f"{int(delta // 60)}m ago"
    if delta < 86400:
        return f"{int(delta // 3600)}h ago"
    return f"{int(delta // 86400)}d ago"


def _format_tool_args(raw_args: Any, max_len: int = 72) -> str:
    if raw_args is None:
        return ""
    parsed: Any = raw_args
    if isinstance(raw_args, str):
        s = raw_args.strip()
        if not s:
            return ""
        try:
            parsed = json.loads(s)
        except Exception:
            return truncate_width(s, max_len)
    if isinstance(parsed, dict):
        parts: list[str] = []
        for k, v in parsed.items():
            vs = json.dumps(v, ensure_ascii=False) if isinstance(v, (dict, list)) else str(v)
            vs = " ".join(vs.splitlines()).strip()
            if len(vs) > 36:
                vs = vs[:33] + "..."
            parts.append(f"{k}={vs}")
        return truncate_width("  ".join(parts), max_len)
    return truncate_width(" ".join(str(parsed).splitlines()).strip(), max_len)


class _LiveWorkingHook(ExecutionHook):
    """Single-line working spinner + real-time token streaming driven by ExecutionEngine hooks."""

    _FRAMES = ("-", "\\", "|", "/")

    def __init__(self, enabled: bool) -> None:
        self._enabled = enabled
        self._active = False
        self._lock = threading.Lock()
        self._start_ts = 0.0
        self._node_id = ""
        self._phase = "working"
        self._frame_idx = 0
        self._streaming_active = False
        self._streamed_chunks: list[str] = []
        self._last_streamed_text = ""
        self._md_writer: StreamingMarkdownWriter | None = None
        self._stop_evt = threading.Event()
        self._thread: threading.Thread | None = None

    def start(self) -> None:
        self._start_ts = time.monotonic()
        with self._lock:
            self._node_id = ""
            self._phase = "working"
            self._frame_idx = 0
            self._streaming_active = False
            self._streamed_chunks = []
            self._last_streamed_text = ""
            self._md_writer = None
            self._active = True
        if not self._enabled:
            return
        self._stop_evt.clear()
        self._thread = threading.Thread(target=self._run_loop, daemon=True)
        self._thread.start()

    def stop(self) -> float:
        elapsed = max(0.0, time.monotonic() - self._start_ts) if self._start_ts else 0.0
        with self._lock:
            self._active = False
            was_streaming = self._streaming_active
            if self._streamed_chunks:
                self._last_streamed_text = "".join(self._streamed_chunks)
            self._streaming_active = False
        if self._enabled:
            self._stop_evt.set()
            if self._thread is not None:
                self._thread.join(timeout=0.3)
                self._thread = None
            if was_streaming:
                if self._md_writer is not None:
                    self._md_writer.finish()
                    self._md_writer = None
                elif self._last_streamed_text and not self._last_streamed_text.endswith("\n"):
                    sys.stdout.write("\n")
            else:
                sys.stdout.write("\r\033[2K")
            sys.stdout.flush()
        return elapsed

    def consume_streamed_text(self) -> str:
        with self._lock:
            txt = self._last_streamed_text
            self._last_streamed_text = ""
            self._streamed_chunks = []
            return txt

    def on_node_start(self, node_id: str, execution_id: str) -> None:
        with self._lock:
            if self._streaming_active:
                if self._md_writer is not None:
                    self._md_writer.finish()
                    self._md_writer = None
                elif self._streamed_chunks and not self._streamed_chunks[-1].endswith("\n"):
                    sys.stdout.write("\n")
                    sys.stdout.flush()
                self._last_streamed_text = "".join(self._streamed_chunks)
                self._streamed_chunks = []
                self._streaming_active = False
            self._node_id = node_id
            self._phase = "running"

    def on_reasoning_chunk(self, node_id: str, execution_id: str, chunk: str) -> None:
        with self._lock:
            self._node_id = node_id
            if not self._streaming_active:
                self._phase = "thinking"

    def on_token_chunk(self, node_id: str, execution_id: str, chunk: str) -> None:
        if not chunk:
            return
        with self._lock:
            if not self._active:
                return
            self._node_id = node_id
            self._phase = "streaming"
            if not self._streaming_active:
                self._streaming_active = True
                self._streamed_chunks = []
                if self._enabled:
                    sys.stdout.write("\r\033[2K")
                    sys.stdout.flush()
                    self._md_writer = StreamingMarkdownWriter(
                        sys.stdout,
                        use_color=supports_color(sys.stdout),
                    )
            self._streamed_chunks.append(chunk)
            if self._enabled and self._md_writer is not None:
                self._md_writer.write(chunk)

    def _run_loop(self) -> None:
        while not self._stop_evt.is_set():
            with self._lock:
                if not self._active:
                    break
                if self._streaming_active:
                    skip = True
                else:
                    skip = False
                    frame = self._FRAMES[self._frame_idx % len(self._FRAMES)]
                    self._frame_idx += 1
                    node = self._node_id
                    phase = self._phase
            if not skip:
                elapsed = format_duration(max(0.0, time.monotonic() - self._start_ts))
                node_part = f"  {cyan(node)}" if node else ""
                line = f"  {rail('cyan')} {dim(f'[{frame}]')} {soft(phase)}{node_part}  {dim(elapsed)}"
                sys.stdout.write(f"\r\033[2K{line}")
                sys.stdout.flush()
            self._stop_evt.wait(0.1)


class InteractiveREPL:
    """Pi-agent inspired interactive TUI shell for executing an AgenArc agent."""

    def __init__(
        self,
        engine: ExecutionEngine,
        protocol_path: Path,
        verbose: bool = False,
        show_logs: bool = False,
        mode: str = "async",
        loop: asyncio.AbstractEventLoop | None = None,
        session_id: str | None = None,
        render_markdown: bool = True,
    ) -> None:
        self.engine = engine
        self.protocol_path = protocol_path
        self.verbose = verbose
        self.show_logs = show_logs
        self.show_results = True
        self.show_steps = False
        self.render_markdown = render_markdown
        self.session_id = session_id or _new_session_id()
        self._session_name = ""
        self._history: list[str] = []
        self._turns = 0
        self._total_in_tokens = 0
        self._total_out_tokens = 0
        self._session_state: StateManager | None = None
        self._session_initialized = bool(session_id)
        self._exec_mode: ExecutionMode = parse_execution_mode(mode)
        self._loop = loop
        self._is_tty = bool(hasattr(sys.stdout, "isatty") and sys.stdout.isatty())
        self._spinner = _LiveWorkingHook(enabled=self._is_tty and supports_color(sys.stdout))
        if hasattr(self.engine, "add_hook"):
            self.engine.add_hook(self._spinner)
        self._editor = TuiLineEditor(
            completer=self._complete_input,
            footer_provider=self._format_footer,
        )

    def _load_manifest_meta(self) -> dict[str, str]:
        meta: dict[str, str] = {}
        manifest_obj = getattr(self.engine, "_manifest", None)
        if manifest_obj is not None:
            for k in ("name", "description"):
                val = manifest_obj.get(k) if isinstance(manifest_obj, dict) else getattr(manifest_obj, k, None)
                if isinstance(val, str) and val.strip():
                    meta[k] = val.strip()
        if "name" not in meta or "description" not in meta:
            manifest_file = self.protocol_path.parent / "manifest.json"
            if manifest_file.is_file():
                try:
                    data = json.loads(manifest_file.read_text(encoding="utf-8"))
                    if isinstance(data, dict):
                        for k in ("name", "description"):
                            if k not in meta and isinstance(data.get(k), str) and data[k].strip():
                                meta[k] = data[k].strip()
                except Exception:
                    pass
        return meta

    def _agent_label(self) -> str:
        meta = self._load_manifest_meta()
        if meta.get("name"):
            return meta["name"]
        p = self.protocol_path
        if p.name == "flow.json" and p.parent.name:
            return p.parent.name
        return p.name

    def _agent_description(self) -> str:
        return self._load_manifest_meta().get("description", "")

    def _resolve_agent_id(self) -> str:
        manifest_obj = getattr(self.engine, "_manifest", None)
        bundle_path = getattr(self.engine, "_bundle_path", None) or self.protocol_path
        if manifest_obj and getattr(manifest_obj, "name", None):
            return str(manifest_obj.name)
        p = Path(bundle_path)
        if p.name == "flow.json" and p.parent.name:
            return p.parent.stem
        return p.stem or "default"

    def _get_memory_store(self) -> MemoryStore:
        if self._session_state is not None and getattr(self._session_state, "_memory_store", None) is not None:
            return self._session_state._memory_store
        return MemoryStore()

    def _list_saved_sessions(self) -> list[dict[str, Any]]:
        try:
            store = self._get_memory_store()
            items = store.list_sessions(agent_id=self._resolve_agent_id())
            return [it for it in items if it.get("sessionId")]
        except Exception:
            return []

    def _clear_screen(self) -> None:
        supports_color(sys.stdout)
        sys.stdout.write("\033[2J\033[H")
        sys.stdout.flush()

    def _print_banner(self, *, anchor_bottom: bool = True) -> None:
        """Print compact ANSI block emblem beside agent info and anchor input at bottom."""
        w = term_width()
        cwd = os.getcwd()
        max_cwd = max(20, w - 26)
        if len(cwd) > max_cwd:
            cwd = "..." + cwd[-(max_cwd - 3) :]

        emblem = agenarc_logo_lines(version=_VERSION)
        meta = [
            f"{bold('agenarc')}  {dim(f'v{_VERSION}')}",
            f"{dim('agent  ')}  {soft(self._agent_label())}",
            f"{dim('workdir')}  {dim(cwd)}",
        ]
        lines: list[str] = [""]
        for icon_row, info_row in zip(emblem, meta, strict=False):
            lines.append(f"  {icon_row}   {info_row}" if info_row else f"  {icon_row}")
        desc = self._agent_description()
        if desc:
            lines.append("")
            lines.append(f"  {dim(truncate_width(desc, max(20, w - 4)))}")
        lines.append("")

        for ln in lines:
            print(ln)

    def _format_footer(self) -> str:
        """Left-right aligned status footer with clean spacing (zero dots/pipes)."""
        left = cyan(self._agent_label())
        right_parts: list[str] = [soft(self.session_id)]
        total_tok = self._total_in_tokens + self._total_out_tokens
        if total_tok:
            right_parts.append(dim(f"{format_tokens(total_tok)} tok"))
        right = "   ".join(right_parts)
        return footer_bar(left, right)

    def _complete_input(self, buf: str) -> list[CompletionItem]:
        """Provide live `/` command and argument completions."""
        if not buf.startswith("/"):
            return []

        if " " in buf:
            cmd_part, arg_part = buf.split(" ", 1)
            cmd_low = cmd_part.lower()
            arg_q = arg_part.strip().lower()

            if cmd_low == "/resume":
                sessions = self._list_saved_sessions()
                out: list[CompletionItem] = []
                for item in sessions:
                    sid = str(item.get("sessionId") or "")
                    name = str(item.get("sessionName") or "").strip() or "(untitled)"
                    rel = _format_relative_time(float(item.get("updatedAt") or 0.0))
                    desc = f"{name}   {rel}" if rel else name
                    if not arg_q or arg_q in sid.lower() or arg_q in name.lower():
                        out.append(
                            CompletionItem(
                                insert=f"{cmd_low} {sid}",
                                label=sid,
                                description=desc,
                                submit_on_enter=True,
                            )
                        )
                return out

            return []

        q = buf.lower()
        prefix_matches: list[CompletionItem] = []
        sub_matches: list[CompletionItem] = []
        for cmd_name, label, desc, submit in _SLASH_COMMANDS:
            insert_val = cmd_name if submit else f"{cmd_name} "
            ci = CompletionItem(
                insert=insert_val,
                label=label,
                description=desc,
                submit_on_enter=submit,
            )
            if cmd_name.startswith(q):
                prefix_matches.append(ci)
            elif q[1:] and q[1:] in cmd_name[1:]:
                sub_matches.append(ci)
        return prefix_matches + sub_matches

    def _print_help(self) -> None:
        print()
        print(bold("COMMANDS"))
        for _, label, desc, _ in _SLASH_COMMANDS:
            print(f"  {cyan(f'{label:<16}')}  {dim(desc)}")
        print()

    def _resume_session(self, target: str) -> None:
        """Resume a persisted session by ID/prefix or via interactive picker."""
        sessions = self._list_saved_sessions()
        chosen_id = ""
        chosen_name = ""

        if target:
            exact = [s for s in sessions if str(s.get("sessionId")) == target]
            if exact:
                chosen_id = str(exact[0]["sessionId"])
                chosen_name = str(exact[0].get("sessionName") or "").strip()
            else:
                pref = [s for s in sessions if str(s.get("sessionId") or "").startswith(target)]
                if len(pref) == 1:
                    chosen_id = str(pref[0]["sessionId"])
                    chosen_name = str(pref[0].get("sessionName") or "").strip()
                elif len(pref) > 1:
                    print(
                        f"{rail('amber')} multiple sessions match {bold(target)}: "
                        f"{', '.join(str(s['sessionId']) for s in pref[:5])}\n"
                    )
                    return
                else:
                    chosen_id = target
        else:
            if not sessions:
                print(
                    status_card(
                        f"{yellow('No saved sessions found for')} {bold(self._resolve_agent_id())}", accent="amber"
                    )
                    + "\n"
                )
                return
            picker_items: list[CompletionItem] = []
            for s in sessions:
                sid = str(s.get("sessionId") or "")
                name = str(s.get("sessionName") or "").strip() or "(untitled)"
                rel = _format_relative_time(float(s.get("updatedAt") or 0.0))
                tag = "  [current]" if sid == self.session_id else ""
                desc = f"{name}   {rel}{tag}" if rel else f"{name}{tag}"
                picker_items.append(CompletionItem(insert=sid, label=sid, description=desc))

            picked = pick_from_list("RESUME SESSION", picker_items)
            if picked is None:
                print(status_card(dim("resume cancelled"), accent="muted") + "\n")
                return
            chosen_id = picked.insert
            for s in sessions:
                if str(s.get("sessionId")) == chosen_id:
                    chosen_name = str(s.get("sessionName") or "").strip()
                    break

        self.session_id = chosen_id
        self._session_name = chosen_name
        self._session_state = None
        self._session_initialized = True
        self._turns = 0
        self._total_in_tokens = 0
        self._total_out_tokens = 0
        self.engine._state = StateManager()
        source_nodes = self.engine._find_source_nodes()
        graph_id = source_nodes[0].id if source_nodes else "agent"
        self.engine._state.initialize(self.engine._execution_id or self.session_id, graph_id)

        name_part = f"   {dim(chosen_name)}" if chosen_name else ""
        print(status_card(f"{green('resumed')}  {bold(self.session_id)}{name_part}", accent="green") + "\n")

    def _print_steps(self, outputs: Any) -> int:
        """Render compact left-rail thinking and tool-call blocks. Returns tool call count."""
        env = extract_display_envelope(outputs)
        if not env:
            return 0
        steps = (env.get("message") or {}).get("steps") or []
        if not isinstance(steps, list) or not steps:
            return 0

        w = term_width()
        tool_count = 0
        printed_any = False

        for step in steps:
            if not isinstance(step, dict):
                continue
            reasoning = step.get("reasoning")
            tcs = step.get("tool_calls") or []
            trs = step.get("tool_results") or []

            if reasoning:
                lines = [ln.strip() for ln in str(reasoning).strip().splitlines() if ln.strip()]
                preview = truncate_width(" ".join(lines), max(40, w - 16))
                print(f"  {magenta('thinking')}  {italic(preview)}")
                printed_any = True

            for i, tc in enumerate(tcs):
                if not isinstance(tc, dict):
                    continue
                tool_count += 1
                raw_fn = tc.get("function")
                fn: dict[str, Any] = raw_fn if isinstance(raw_fn, dict) else tc
                name = str(fn.get("name") or tc.get("name") or "tool")
                args_str = _format_tool_args(
                    fn.get("arguments") if "arguments" in fn else tc.get("arguments"),
                    max_len=max(32, w - len(name) - 14),
                )
                arg_part = f"  {dim(args_str)}" if args_str else ""
                print(f"  {cyan(name)}{arg_part}")
                printed_any = True

                if i < len(trs) and isinstance(trs[i], dict):
                    tr = trs[i]
                    raw_out = str(tr.get("content") or tr.get("output") or "").strip()
                    out_lines = raw_out.splitlines()
                    if out_lines:
                        first_ln = truncate_width(out_lines[0].strip(), max(32, w - 18))
                        suffix = f" (+{len(out_lines) - 1} lines)" if len(out_lines) > 1 else ""
                        print(f"    {dimmer('->')} {dim(first_ln)}{dim(suffix)}")

            for tr in trs[len(tcs) :]:
                if isinstance(tr, dict):
                    name = str(tr.get("name") or "tool")
                    raw_out = str(tr.get("content") or tr.get("output") or "").strip()
                    first_ln = truncate_width(raw_out.splitlines()[0].strip(), max(32, w - 20)) if raw_out else ""
                    print(f"    {dimmer('->')} {soft(name)}  {dim(first_ln)}")
                    printed_any = True

        if printed_any:
            print()
        return tool_count

    def _extract_usage(self, outputs: Any) -> tuple[int, int]:
        env = extract_display_envelope(outputs)
        if not env:
            return 0, 0
        usage = (env.get("message") or {}).get("usage")
        if not isinstance(usage, dict):
            return 0, 0
        in_tok = int(usage.get("prompt_tokens") or usage.get("input_tokens") or 0)
        out_tok = int(usage.get("completion_tokens") or usage.get("output_tokens") or 0)
        return in_tok, out_tok

    def _summarize_tools(self, outputs: Any) -> tuple[int, list[str]]:
        env = extract_display_envelope(outputs)
        if not env:
            return 0, []
        steps = (env.get("message") or {}).get("steps") or []
        if not isinstance(steps, list):
            return 0, []
        counts: dict[str, int] = {}
        total = 0
        for step in steps:
            if not isinstance(step, dict):
                continue
            for tc in step.get("tool_calls") or []:
                if not isinstance(tc, dict):
                    continue
                raw_fn = tc.get("function")
                fn: dict[str, Any] = raw_fn if isinstance(raw_fn, dict) else tc
                name = str(fn.get("name") or tc.get("name") or "tool")
                counts[name] = counts.get(name, 0) + 1
                total += 1
        labels = [f"{k}×{v}" if v > 1 else k for k, v in counts.items()]
        return total, labels

    def _print_result(self, result: Any, elapsed: float, is_error: bool = False) -> None:
        streamed_text = self._spinner.consume_streamed_text()
        if is_error:
            print(status_card(f"{red('error')}  {result}", accent="red"))
            return

        tool_count, tool_labels = self._summarize_tools(result)
        if self.show_steps:
            self._print_steps(result)

        md_text = extract_display_text(result)
        already_streamed = bool(streamed_text and md_text is not None and streamed_text.strip() == md_text.strip())

        if not already_streamed:
            if self.render_markdown and md_text is not None:
                print_markdown(md_text, width=term_width())
            elif isinstance(result, dict):
                print(json.dumps(result, indent=2, ensure_ascii=False, default=str))
            else:
                print(result)

        in_tok, out_tok = self._extract_usage(result)
        self._total_in_tokens += in_tok
        self._total_out_tokens += out_tok

        meta_parts = [format_duration(elapsed)]
        if in_tok or out_tok:
            meta_parts.append(f"in {format_tokens(in_tok)}  out {format_tokens(out_tok)} tok")
        if tool_count:
            summary = ", ".join(tool_labels[:5])
            if len(tool_labels) > 5:
                summary += f" +{len(tool_labels) - 5}"
            meta_parts.append(f"{tool_count} {'tool' if tool_count == 1 else 'tools'} ({summary})")
        print(f"\n  {dimmer('   '.join(meta_parts))}")

    def _reset_session(self, new_session_id: str | None = None) -> None:
        self.session_id = new_session_id or _new_session_id()
        self._session_name = ""
        self._session_state = None
        self._session_initialized = False
        self._turns = 0
        self._total_in_tokens = 0
        self._total_out_tokens = 0
        self.engine._state = StateManager()
        source_nodes = self.engine._find_source_nodes()
        graph_id = source_nodes[0].id if source_nodes else "agent"
        self.engine._state.initialize(self.engine._execution_id or self.session_id, graph_id)

    def _handle_command(self, line: str) -> bool | None:
        raw = line.strip()
        if not raw.startswith("/"):
            return None
        cmd = raw.lower()
        norm = cmd[1:]

        if norm == "exit":
            return False

        if norm == "clear":
            if self._is_tty:
                self._clear_screen()
            self._print_banner(anchor_bottom=True)
            return True

        if norm == "resume" or norm.startswith("resume "):
            target = raw.split(None, 1)[1].strip() if " " in raw else ""
            self._resume_session(target)
            return True

        if norm == "new":
            self._reset_session()
            print(status_card(f"{green('new session')}  {dim(self.session_id)}", accent="green") + "\n")
            return True

        if norm == "info":
            if self.engine._graph:
                source_nodes = self.engine._find_source_nodes()
                source_ids = ", ".join(n.id for n in source_nodes)
                print()
                print(f"  {dim('Agent   ')}  {bold(str(self.protocol_path))}")
                print(f"  {dim('Session ')}  {cyan(self.session_id)}")
                print(
                    f"  {dim('Graph   ')}  {len(self.engine._graph.nodes)} nodes, {len(self.engine._graph.edges)} edges"
                )
                print(f"  {dim('Sources ')}  {source_ids}")
                print(f"  {dim('Turns   ')}  {self._turns}")
                if self._total_in_tokens or self._total_out_tokens:
                    tok_in = format_tokens(self._total_in_tokens)
                    tok_out = format_tokens(self._total_out_tokens)
                    print(f"  {dim('Tokens  ')}  in {tok_in}  out {tok_out}")
                print()
            else:
                print(status_card(yellow("No agent loaded."), accent="amber") + "\n")
            return True

        if norm == "steps":
            self.show_steps = not self.show_steps
            print(status_card(f"steps trace {green('on') if self.show_steps else dim('off')}", accent="cyan") + "\n")
            return True

        if norm == "logs":
            self.show_logs = not self.show_logs
            print(status_card(f"node logs {green('on') if self.show_logs else dim('off')}", accent="cyan") + "\n")
            return True

        print(status_card(f"unknown command {bold(raw.split()[0])}", accent="amber") + "\n")
        return True

    def _execute_payload(self, payload: Any) -> tuple[Any, str | None, Any, float]:
        exec_mode = self._exec_mode
        self._spinner.start()
        try:
            if self._session_state is None:
                self._session_state = StateManager(auto_checkpoint=self.engine.enable_checkpoint)
                source_nodes = self.engine._find_source_nodes()
                graph_id = source_nodes[0].id if source_nodes else "shell"
                self._session_state.initialize(self.engine._execution_id or self.session_id, graph_id)
                is_first = not self._session_initialized
                self._session_initialized = True
            else:
                is_first = False

            self.engine._state = self._session_state
            self.engine._state.set_global("_session_first_run", is_first)
            self.engine._state.set_global("payload", payload)

            initial_inputs = payload if isinstance(payload, dict) else {"payload": payload}

            if self._loop is not None and not self._loop.is_closed():
                result = self._loop.run_until_complete(
                    self.engine.execute(initial_inputs, exec_mode, session_id=self.session_id)
                )
            else:
                result = asyncio.run(self.engine.execute(initial_inputs, exec_mode, session_id=self.session_id))
            elapsed = self._spinner.stop()
            return (
                result.final_outputs,
                str(result.error) if result.error is not None else None,
                result.node_results,
                elapsed,
            )
        except Exception as e:
            elapsed = self._spinner.stop()
            return None, str(e), None, elapsed

    def run(self) -> None:
        if self._is_tty:
            self._clear_screen()
        self._print_banner(anchor_bottom=True)

        while True:
            try:
                line = self._editor.read_line("> ")
            except (EOFError, KeyboardInterrupt):
                print()
                break

            if not line:
                continue

            self._history.append(line)
            self._editor.add_history(line)

            cmd_result = self._handle_command(line)
            if cmd_result is False:
                break
            if cmd_result is True:
                continue

            if line.startswith("{"):
                try:
                    payload: Any = json.loads(line)
                except json.JSONDecodeError as e:
                    print(status_card(f"{red('invalid JSON:')} {e}", accent="red") + "\n")
                    continue
            else:
                payload = line

            # Render full-width dark-tinted user message card
            if self._is_tty:
                for card_line in user_bubble_lines(line):
                    print(card_line)
            print()

            if self.verbose:
                print(dim(f"  running (session={self.session_id}, mode={self._exec_mode.name.lower()})"))

            outputs, error, node_results, elapsed = self._execute_payload(payload)
            self._turns += 1

            if self.show_logs and node_results:
                print(blue("NODES"))
                for node_id, result in node_results.items():
                    status_name = result.status.name if hasattr(result.status, "name") else str(result.status)
                    print(f"  {status_badge(status_name)}  {node_id}")
                    if result.error:
                        print(f"             {red(str(result.error))}")
                print()

            if error:
                self._print_result(error, elapsed, is_error=True)
            elif self.show_results:
                self._print_result(outputs, elapsed)

            print()

        summary_parts = [f"session {self.session_id}", f"{self._turns} {'turn' if self._turns == 1 else 'turns'}"]
        if self._total_in_tokens or self._total_out_tokens:
            summary_parts.append(
                f"in {format_tokens(self._total_in_tokens)}  out {format_tokens(self._total_out_tokens)} tok"
            )
        print(dim("   ".join(summary_parts)))


def command_shell(
    file: Path,
    mode: str = "async",
    verbose: bool = False,
    show_logs: bool = False,
    *,
    session_id: str | None = None,
    render_markdown: bool = True,
) -> int:
    """Start the interactive pi-style TUI for agent execution."""
    runtime = AgentRuntime(source=file, mode=mode, verbose=verbose)
    try:
        runtime.prepare_sync()
    except LoaderError as e:
        print_error(f"Failed to load protocol: {e}")
        return 1
    except ValueError as e:
        print_error(f"Invalid protocol: {e}")
        return 1

    loop = asyncio.new_event_loop()
    asyncio.set_event_loop(loop)
    try:
        engine = loop.run_until_complete(runtime.initialize())
        assert runtime.protocol_path is not None
        repl = InteractiveREPL(
            engine=engine,
            protocol_path=runtime.protocol_path,
            verbose=verbose,
            show_logs=show_logs,
            mode=mode,
            loop=loop,
            session_id=session_id,
            render_markdown=render_markdown,
        )
        repl.run()
    finally:
        try:
            loop.run_until_complete(runtime.close())
        finally:
            if not loop.is_closed():
                pending = [t for t in asyncio.all_tasks(loop) if not t.done()]
                for t in pending:
                    t.cancel()
                if pending:
                    loop.run_until_complete(asyncio.gather(*pending, return_exceptions=True))
                with contextlib.suppress(Exception):
                    loop.run_until_complete(loop.shutdown_asyncgens())
                with contextlib.suppress(Exception):
                    loop.run_until_complete(loop.shutdown_default_executor())
                loop.close()

    return 0
