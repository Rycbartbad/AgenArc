"""
Display Operator

Dedicated user-facing rendering output operator that decouples UI presentation
from debugging `Log` nodes and from any specific Chat UI implementation.
Accepts either a single unified `data` payload or fine-grained typed ports
(`content`, `reasoning`, `tool_calls`, `tool_results`, `session_name`, `history`,
`usage`, `attachments`, `sources`, `suggestions`, `error`, `view`, `meta`),
and emits the canonical v1.0 `DisplayEnvelope` defined in `agenarc.protocol.display`.
"""

from __future__ import annotations

from typing import Any

from agenarc.engine.state import ExecutionContext
from agenarc.operators.operator import IOperator
from agenarc.protocol.display import (
    as_list as _as_list,
)
from agenarc.protocol.display import (
    build_display_envelope,
    extract_unified_input,
)
from agenarc.protocol.display import (
    normalize_error as _normalize_error,
)
from agenarc.protocol.display import (
    normalize_usage as _normalize_usage,
)
from agenarc.protocol.schema import Port


class Display_Operator(IOperator):
    """
    Structured rendering output node for decoupled Chat / Custom UI / SDK consumers.

    Decouples user-facing presentation from `Log` (debugging) and abstracts all UI
    inputs into a single canonical v1.0 `DisplayEnvelope`. Automatically collects
    run-level errors (`_run_errors`) when `collect_errors` is True.
    """

    @property
    def name(self) -> str:
        return "builtin.display"

    @property
    def description(self) -> str:
        return "Unified display interface emitting canonical v1.0 DisplayEnvelope for built-in or custom Chat UIs"

    def get_input_ports(self) -> list[Port]:
        return [
            Port(
                name="data",
                type="any",
                description="Unified structured Display payload or custom UI data",
                default=None,
            ),
            Port(
                name="view",
                type="string",
                description="Optional target Chat renderer ID (default: 'chat')",
                default=None,
            ),
            Port(name="content", type="any", description="Primary Markdown/text response to display", default=None),
            Port(name="reasoning", type="string", description="Reasoning / chain-of-thought text", default=None),
            Port(name="tool_calls", type="array", description="Tool calls invoked by the model", default=None),
            Port(name="tool_results", type="array", description="Tool execution results", default=None),
            Port(name="session_name", type="string", description="Session title to update in UI", default=None),
            Port(
                name="history", type="array", description="Conversation history messages to render in UI", default=None
            ),
            Port(name="usage", type="object", description="Token/model usage metrics or LLM response", default=None),
            Port(name="attachments", type="array", description="Files, images, or artifact references", default=None),
            Port(name="sources", type="array", description="Citation links [{title, url}]", default=None),
            Port(name="suggestions", type="array", description="Follow-up quick-reply chips", default=None),
            Port(name="error", type="any", description="Optional explicit error to display", default=None),
            Port(name="meta", type="object", description="Additional display metadata", default=None),
        ]

    def get_output_ports(self) -> list[Port]:
        # Terminal UI sink node: expose no canvas data output ports;
        # execute() still returns {"display": envelope, "content": content} for server/SDK consumers.
        return []

    async def execute(self, inputs: dict[str, Any], context: ExecutionContext) -> dict[str, Any]:
        node_config = context.get("_node_config", {}) or {}
        node_id = str(context.get("_node_id", "display"))
        collect_errors = bool(node_config.get("collect_errors", True))
        mode = str(node_config.get("mode", "replace") or "replace").lower()
        sender = str(node_config.get("sender", "") or "").strip()
        default_view = str(node_config.get("view", "") or "").strip()

        # All Display inputs are optional. On loop re-entry, ignore stale upstream ports
        # whose write_seq is older than or equal to this node's previous execution watermark.
        last_exec_seq = int(context.get("_last_exec_seq") or 0)
        input_seqs = context.get("_input_seqs")

        def _opt(port_name: str) -> Any:
            if (
                last_exec_seq > 0
                and isinstance(input_seqs, dict)
                and (port_name in input_seqs and input_seqs[port_name] <= last_exec_seq)
            ):
                return None
            return inputs.get(port_name)

        raw_data = _opt("data")
        unified = extract_unified_input(raw_data)

        def _pick(port_name: str) -> Any:
            val = _opt(port_name)
            return val if val is not None else unified.get(port_name)

        view = _pick("view") or default_view or "chat"
        content = _pick("content")
        reasoning = _pick("reasoning")
        tool_calls = _as_list(_pick("tool_calls"))
        tool_results = _as_list(_pick("tool_results"))
        incoming_steps = [s for s in _as_list(unified.get("steps")) if isinstance(s, dict)]
        session_name = _pick("session_name")
        history = _pick("history")
        usage = _normalize_usage(_pick("usage"))
        attachments = _as_list(_pick("attachments"))
        sources = _as_list(_pick("sources"))
        suggestions = [str(x) for x in _as_list(_pick("suggestions")) if str(x).strip()]
        raw_meta = _pick("meta")
        meta = dict(raw_meta) if isinstance(raw_meta, dict) else {}
        custom_data = unified.get("data") if isinstance(raw_data, dict) else raw_data

        # Collect errors: explicit input + run-scoped implicit error bus + global errorNode context
        errors: list[dict[str, Any]] = []
        seen_err_keys: set[tuple[str, str]] = set()

        def _add_err(raw_err: Any, fallback_node: str = node_id) -> None:
            if raw_err is None or raw_err == "":
                return
            if isinstance(raw_err, list):
                for item in raw_err:
                    _add_err(item, fallback_node)
                return
            norm = _normalize_error(raw_err, fallback_node)
            key = (norm["node_id"], norm["message"])
            if key not in seen_err_keys:
                seen_err_keys.add(key)
                errors.append(norm)

        explicit_err = _pick("error")
        if explicit_err is not None:
            _add_err(explicit_err, node_id)

        if collect_errors:
            run_errors = context.get_run("_run_errors", []) if hasattr(context, "get_run") else []
            for err in _as_list(run_errors):
                _add_err(err)
            err_msg = context.get("_error_message")
            err_nid = context.get("_error_node_id")
            if err_msg:
                _add_err({"node_id": err_nid or "graph", "message": str(err_msg)})

        # Within a single run (e.g. multi-turn ReAct tool loop), accumulate per-turn
        # reasoning / tool_calls / tool_results into `steps` unless mode == "overwrite".
        steps: list[dict[str, Any]] = []
        acc_key = f"_display_acc_{node_id}"
        if mode != "overwrite" and hasattr(context, "get_run") and hasattr(context, "set_run"):
            prev = context.get_run(acc_key, {})
            if isinstance(prev, dict):
                steps = list(prev.get("steps", []))
                if (content is None or content == "") and prev.get("content"):
                    content = prev.get("content")
                if not session_name and prev.get("session_name"):
                    session_name = prev.get("session_name")
                if not attachments and prev.get("attachments"):
                    attachments = list(prev.get("attachments", []))
                if not sources and prev.get("sources"):
                    sources = list(prev.get("sources", []))
                if custom_data is None and prev.get("data") is not None:
                    custom_data = prev.get("data")

            if incoming_steps:
                steps.extend(incoming_steps)

            has_reasoning = reasoning is not None and str(reasoning).strip() != ""

            def _attach_tool_results_to_steps(tr_list: list[Any]) -> list[Any]:
                """Route tool_results by tool_call_id to the matching step; return unmatched."""
                unmatched: list[Any] = []
                for tr in tr_list:
                    tid = tr.get("tool_call_id") if isinstance(tr, dict) else None
                    placed = False
                    if tid:
                        for idx_s in range(len(steps) - 1, -1, -1):
                            st = steps[idx_s]
                            if not isinstance(st, dict):
                                continue
                            st_tcs = st.get("tool_calls") or []
                            if any(
                                isinstance(tc, dict) and (tc.get("id") or tc.get("tool_call_id")) == tid
                                for tc in st_tcs
                            ):
                                cur_trs = list(st.get("tool_results") or [])
                                if not any(isinstance(x, dict) and x.get("tool_call_id") == tid for x in cur_trs):
                                    cur_trs.append(tr)
                                    steps[idx_s] = {**st, "tool_results": cur_trs}
                                placed = True
                                break
                    if not placed:
                        unmatched.append(tr)
                return unmatched

            remaining_tr = list(tool_results)
            if remaining_tr and not has_reasoning and not tool_calls and steps:
                remaining_tr = _attach_tool_results_to_steps(remaining_tr)
                if remaining_tr and isinstance(steps[-1], dict) and steps[-1].get("tool_calls"):
                    merged_tr = list(steps[-1].get("tool_results") or [])
                    merged_tr.extend(remaining_tr)
                    steps[-1] = {**steps[-1], "tool_results": merged_tr}
                    remaining_tr = []
            elif remaining_tr and steps:
                # Even when arriving alongside a new step (async race), route matching IDs to prior steps first
                remaining_tr = _attach_tool_results_to_steps(remaining_tr)

            step_entry: dict[str, Any] = {}
            if has_reasoning:
                step_entry["reasoning"] = str(reasoning)
            if tool_calls:
                step_entry["tool_calls"] = tool_calls
            if remaining_tr:
                step_entry["tool_results"] = remaining_tr
            if step_entry:
                steps.append(step_entry)

            context.set_run(
                acc_key,
                {
                    "steps": steps,
                    "content": content,
                    "session_name": session_name,
                    "attachments": attachments,
                    "sources": sources,
                    "data": custom_data,
                },
            )
        else:
            if incoming_steps:
                steps.extend(incoming_steps)
            if (reasoning is not None and str(reasoning).strip()) or tool_calls or tool_results:
                step_entry = {}
                if reasoning is not None and str(reasoning).strip():
                    step_entry["reasoning"] = str(reasoning)
                if tool_calls:
                    step_entry["tool_calls"] = tool_calls
                if tool_results:
                    step_entry["tool_results"] = tool_results
                steps.append(step_entry)

        if not sender:
            cand_sender = unified.get("sender") or meta.get("sender")
            if isinstance(cand_sender, str):
                sender = cand_sender.strip()

        session_id = str(getattr(context, "session_id", None) or context.get("session_id") or "default")

        clean_session_name = str(session_name).strip() if session_name else None
        if not context.get("_dry_run"):
            try:
                state = getattr(context, "_state", context)
                store = getattr(state, "_memory_store", None)
                if store is not None and hasattr(store, "save_session_name"):
                    agent_id = str(context.get("_agent_id") or "default")
                    if clean_session_name:
                        store.save_session_name(
                            agent_id=agent_id,
                            session_id=session_id,
                            session_name=clean_session_name,
                        )
                    else:
                        existing_name = (
                            store.read_session_name(agent_id=agent_id, session_id=session_id)
                            if hasattr(store, "read_session_name")
                            else ""
                        )
                        if not existing_name:
                            raw_first = None
                            for k in ("payload", "message", "input"):
                                cand = context.get(k)
                                if isinstance(cand, str) and cand.strip():
                                    raw_first = cand.strip()
                                    break
                            if raw_first:
                                first_line = next((ln.strip() for ln in raw_first.splitlines() if ln.strip()), "")
                                if first_line:
                                    default_name = (first_line[:20] + "…") if len(first_line) > 20 else first_line
                                    store.save_session_name(
                                        agent_id=agent_id,
                                        session_id=session_id,
                                        session_name=default_name,
                                    )
                                    clean_session_name = default_name
            except Exception:
                pass

        envelope = build_display_envelope(
            node_id=node_id,
            session_id=session_id,
            session_name=clean_session_name,
            view=str(view),
            content=content,
            steps=steps,
            history=history if isinstance(history, list) else None,
            errors=errors,
            usage=usage,
            attachments=attachments,
            sources=sources,
            suggestions=suggestions,
            sender=sender or None,
            data=custom_data,
            meta=meta,
        )

        return {
            "display": envelope,
            "content": envelope["message"]["content"],
        }
