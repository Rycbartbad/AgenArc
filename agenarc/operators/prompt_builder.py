"""
Prompt Builder Operator

Manages conversation message history with alternating role enforcement
and tool-call / tool-result sequence support for explicit graph loops.
"""

import copy
from typing import Any

from agenarc.engine.state import ExecutionContext
from agenarc.operators.operator import IOperator
from agenarc.operators.tool_schema import serialize_tool_output
from agenarc.protocol.schema import Port


class Prompt_Builder_Operator(IOperator):
    """
    Prompt Builder operator - manages conversation message history.

    Maintains a messages list in context, appending user, assistant
    (string text or structured message object), and tool_results safely.

    Inputs:
        user: User message to append
        assistant: Assistant reply text (str) or structured assistant message (dict)
        tool_results: Tool execution messages or results to append as role='tool'

    Outputs:
        messages: The complete messages list

    Config:
        history: Custom history key name (default: node ID)
        max_history: Maximum number of messages to keep (default: 0, unlimited)
        tool_call_id: Fallback tool_call_id when tool_results is a raw scalar/dict
        tool_name: Fallback tool name when tool_results is a raw scalar/dict
    """

    def __init__(self):
        self._history_key = None

    @property
    def name(self) -> str:
        return "builtin.prompt_builder"

    @property
    def description(self) -> str:
        return "Build and manage conversation message history"

    def get_input_ports(self) -> list[Port]:
        return [
            Port(name="user", type="string", description="User message", default=None),
            Port(
                name="assistant",
                type="any",
                description="Assistant reply text (string) or structured message dict (with tool_calls)",
                default=None,
            ),
            Port(
                name="tool_results",
                type="any",
                description="Tool execution messages or results to append as role='tool'",
                default=None,
            ),
        ]

    def get_output_ports(self) -> list[Port]:
        return [
            Port(name="messages", type="array", description="Conversation messages list"),
        ]

    @staticmethod
    def _find_pending_tool_calls(messages: list[dict[str, Any]]) -> list[dict[str, Any]]:
        """Find tool_calls from the latest assistant message in messages."""
        for msg in reversed(messages):
            if msg.get("role") == "assistant":
                tcs = msg.get("tool_calls")
                return list(tcs) if isinstance(tcs, list) else []
            if msg.get("role") == "user":
                break
        return []

    @staticmethod
    def _normalize_assistant_input(raw_assistant: Any) -> dict[str, Any]:
        """Convert plain text, assistant message dict, or full LLM response dict into an assistant message."""
        if isinstance(raw_assistant, dict):
            # Support direct wiring from LLM_Task.response (which wraps the structured message under "message")
            if "role" not in raw_assistant and isinstance(raw_assistant.get("message"), dict):
                norm = copy.deepcopy(raw_assistant["message"])
            else:
                norm = copy.deepcopy(raw_assistant)
            norm.setdefault("role", "assistant")
            norm.setdefault("content", "")
            return norm
        if isinstance(raw_assistant, str):
            return {"role": "assistant", "content": raw_assistant}
        return {"role": "assistant", "content": serialize_tool_output(raw_assistant)}

    @classmethod
    def _normalize_tool_messages(
        cls,
        raw_results: Any,
        messages: list[dict[str, Any]],
        node_config: dict[str, Any],
    ) -> list[dict[str, Any]]:
        """Normalize raw tool results into OpenAI-compatible role='tool' messages."""
        pending_calls = cls._find_pending_tool_calls(messages)
        fallback_id = node_config.get("tool_call_id") or (
            pending_calls[0].get("id", "call_0") if pending_calls else "call_0"
        )
        fallback_name = node_config.get("tool_name") or (
            (pending_calls[0].get("function") or {}).get("name", "") if pending_calls else ""
        )

        # Unwrap dict with `tool_messages` list if passed directly
        if (
            isinstance(raw_results, dict)
            and "tool_messages" in raw_results
            and isinstance(raw_results["tool_messages"], list)
        ):
            raw_items: list[Any] = raw_results["tool_messages"]
        elif isinstance(raw_results, list):
            raw_items = raw_results
        else:
            raw_items = [raw_results]

        tool_msgs: list[dict[str, Any]] = []
        for idx, item in enumerate(raw_items):
            if isinstance(item, dict) and item.get("role") == "tool":
                msg_copy = copy.deepcopy(item)
                msg_copy["content"] = serialize_tool_output(msg_copy.get("content"))
                if not msg_copy.get("tool_call_id"):
                    default_tc = pending_calls[idx] if idx < len(pending_calls) else None
                    msg_copy["tool_call_id"] = default_tc.get("id", fallback_id) if default_tc else fallback_id
                tool_msgs.append(msg_copy)
            elif isinstance(item, dict) and ("tool_call_id" in item or ("id" in item and "output" in item)):
                tc_id = item.get("tool_call_id") or item.get("id") or fallback_id
                tc_name = item.get("name") or fallback_name
                raw_content = item["content"] if "content" in item else item.get("output")
                if item.get("error") and not raw_content:
                    raw_content = {"error": item["error"]}
                msg_entry: dict[str, Any] = {
                    "role": "tool",
                    "tool_call_id": str(tc_id),
                    "content": serialize_tool_output(raw_content),
                }
                if tc_name:
                    msg_entry["name"] = str(tc_name)
                tool_msgs.append(msg_entry)
            else:
                default_tc = pending_calls[idx] if idx < len(pending_calls) else None
                tc_id = default_tc.get("id", fallback_id) if default_tc else fallback_id
                tc_name = (default_tc.get("function") or {}).get("name", fallback_name) if default_tc else fallback_name
                msg_entry = {
                    "role": "tool",
                    "tool_call_id": str(tc_id),
                    "content": serialize_tool_output(item),
                }
                if tc_name:
                    msg_entry["name"] = str(tc_name)
                tool_msgs.append(msg_entry)

        return tool_msgs

    async def execute(self, inputs: dict[str, Any], context: ExecutionContext) -> dict[str, Any]:
        user_msg = inputs.get("user")
        assistant_input = inputs.get("assistant")
        tool_results = inputs.get("tool_results")

        # Freshness-aware port filtering on loop re-entry (enables single-Prompt_Builder ReAct graphs):
        # When this node has already executed in the current run, ignore stale upstream ports whose
        # write_seq is older than or equal to this node's previous execution watermark.
        last_exec_seq = int(context.get("_last_exec_seq") or 0)
        input_seqs = context.get("_input_seqs")
        if last_exec_seq > 0 and isinstance(input_seqs, dict):
            if "user" in input_seqs and input_seqs["user"] <= last_exec_seq:
                user_msg = None
            if "assistant" in input_seqs and input_seqs["assistant"] <= last_exec_seq:
                assistant_input = None
            if "tool_results" in input_seqs and input_seqs["tool_results"] <= last_exec_seq:
                tool_results = None

        node_config = context.get("_node_config", {})
        raw_max_history = node_config.get("max_history")
        max_history = int(raw_max_history) if raw_max_history not in (None, "") else 0
        node_id = context.get("_node_id", "prompt_builder")

        if self._history_key is None:
            history_name = node_config.get("history", node_id)
            self._history_key = history_name

        stored = (
            context.get_ctx(self._history_key, None)
            if hasattr(context, "get_ctx")
            else context.get(self._history_key, [])
        )
        messages: list[dict[str, Any]] = list(stored or [])
        last_role = messages[-1].get("role") if messages else None

        if context.get("_dry_run"):
            # Dry-run is strictly for inspecting/hydrating existing history; never append messages.
            return {"messages": messages}

        if user_msg is not None:
            if last_role == "user":
                return {"messages": messages, "error": "Cannot add user message after user (alternation violation)"}
            messages.append({"role": "user", "content": user_msg})
        else:
            if assistant_input is not None:
                if last_role == "assistant":
                    return {
                        "messages": messages,
                        "error": "Cannot add assistant message after assistant (alternation violation)",
                    }
                messages.append(self._normalize_assistant_input(assistant_input))

            if tool_results is not None:
                tool_msgs = self._normalize_tool_messages(tool_results, messages, node_config)
                messages.extend(tool_msgs)

        # Trim to max_history without leaving orphaned role='tool' messages at index 0
        if max_history > 0 and len(messages) > max_history:
            messages = messages[-max_history:]
            while messages and messages[0].get("role") == "tool":
                messages.pop(0)

        if hasattr(context, "set_ctx"):
            context.set_ctx(self._history_key, messages)
        else:
            context.set(self._history_key, messages)
        return {"messages": messages}
