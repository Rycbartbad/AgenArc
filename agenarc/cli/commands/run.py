"""
Command: run — Execute an agent bundle or protocol file.
"""

from __future__ import annotations

import asyncio
import json
import sys
from pathlib import Path
from typing import Any

from agenarc.cli.markdown_render import (
    extract_display_envelope,
    extract_display_text,
    print_markdown,
)
from agenarc.cli.style import bold, dim, print_header, print_kv, print_section, status_badge
from agenarc.protocol.loader import LoaderError
from agenarc.runtime import AgentRuntime

from . import print_error, print_success

_ENVELOPE_OR_EVENT_KEYS = frozenset({"payload", "meta", "source", "event_type", "message"})


def _parse_cli_input(raw: str | None) -> dict[str, Any]:
    """
    Parse `--input` accepting:
      - None / empty  -> {}
      - @path/to/file -> load JSON object or plain text from file
      - JSON object   -> parsed dict (wrapped in {"payload": ...} unless it
                         already defines an envelope/event key)
      - Plain text    -> {"payload": raw}
    """
    if raw is None or raw == "":
        return {}

    text = raw
    if raw.startswith("@"):
        input_path = Path(raw[1:]).expanduser()
        if not input_path.is_file():
            raise ValueError(f"Input file not found: {input_path}")
        text = input_path.read_text(encoding="utf-8")

    stripped = text.strip()
    if stripped.startswith("{"):
        parsed = json.loads(stripped)
        if not isinstance(parsed, dict):
            raise ValueError("JSON input must be an object")
        if not parsed or (_ENVELOPE_OR_EVENT_KEYS & parsed.keys()) or set(parsed.keys()) == {"session_id"}:
            return parsed
        wrapped: dict[str, Any] = {"payload": parsed}
        if "session_id" in parsed:
            wrapped["session_id"] = parsed["session_id"]
        return wrapped

    return {"payload": text}


def command_run(
    file: Path,
    input_json: str | None = None,
    mode: str = "async",
    verbose: bool = False,
    *,
    session_id: str | None = None,
    as_json: bool = False,
    render_markdown: bool = True,
    dry_run: bool = False,
) -> int:
    """
    Execute an agent bundle or protocol file.

    Args:
        file: Path to agent bundle (.agrc) or protocol (.json)
        input_json: Initial input (plain text, JSON object string, or @file path)
        mode: Execution mode (sync | async | parallel)
        verbose: Verbose output flag
        session_id: Optional session ID for persistent multi-turn runs
        as_json: Emit machine-readable JSON to stdout
        render_markdown: Render Markdown output in terminal
        dry_run: Execute in read-only dry-run mode (LLM short-circuits, Storage skips writes)

    Returns:
        Exit code (0 for success, 1 for failure)
    """
    try:
        initial_inputs = _parse_cli_input(input_json)
    except json.JSONDecodeError as e:
        print_error(f"Invalid JSON in --input: {e}")
        return 1
    except ValueError as e:
        print_error(str(e))
        return 1

    runtime = AgentRuntime(source=file, mode=mode, verbose=verbose)
    try:
        runtime.prepare_sync()
    except LoaderError as e:
        print_error(f"Failed to load protocol: {e}")
        return 1
    except ValueError as e:
        print_error(f"Invalid protocol: {e}")
        return 1

    if verbose and not as_json:
        print(f"Agent   : {runtime.protocol_path}", file=sys.stderr)
        print(
            f"Options : mode={mode}, session={session_id or 'default'}, dry_run={dry_run}",
            file=sys.stderr,
        )

    async def _run() -> object:
        async with runtime:
            return await runtime.run(
                initial_inputs=initial_inputs,
                mode=mode,
                session_id=session_id,
                dry_run=dry_run,
            )

    try:
        result: object = asyncio.run(_run())
    except KeyboardInterrupt:
        print_error("Execution interrupted by user")
        return 130
    except Exception as e:
        print_error(f"Execution failed: {e}")
        if verbose:
            import traceback

            traceback.print_exc()
        return 1

    from agenarc.engine.executor import GraphResult

    assert isinstance(result, GraphResult)

    display_env = extract_display_envelope(result.final_outputs)
    exit_code = 0 if result.status == "success" else 1

    if as_json:
        payload: dict[str, Any] = {
            "status": result.status,
            "duration_ms": round(result.duration_ms, 2),
            "session_id": session_id or "default",
            "display": display_env,
            "final_outputs": result.final_outputs,
            "error": result.error,
        }
        print(json.dumps(payload, ensure_ascii=False, indent=2, default=str))
        return exit_code

    if verbose:
        print()
        print_header("Run", subtitle=f"{result.duration_ms:.1f}ms")
        print_kv("Status", status_badge(result.status))
        print_kv("Session", session_id or "default")
        if result.error:
            print_kv("Error", str(result.error))
        print_section("Node Results", len(result.node_results))
        id_w = min(max((len(nid) for nid in result.node_results), default=12), 24)
        for node_id, node_result in result.node_results.items():
            st = status_badge(node_result.status.name)
            print(f"  {st}  {bold(f'{node_id:<{id_w}}')}")
            if node_result.outputs:
                out_str = json.dumps(node_result.outputs, ensure_ascii=False, default=str)
                if len(out_str) > 140:
                    out_str = out_str[:137] + "..."
                print(f"             {dim(out_str)}")
        print()
        return exit_code

    if result.status == "success":
        print_success(f"Execution completed in {result.duration_ms:.2f}ms")
        md_text = extract_display_text(result.final_outputs)
        if md_text:
            print()
            if render_markdown:
                print_markdown(md_text)
            else:
                print(md_text)
        return 0

    print_error(f"Execution {result.status}")
    if result.error:
        print_error(str(result.error))
    return 1
