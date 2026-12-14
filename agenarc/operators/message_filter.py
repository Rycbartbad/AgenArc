"""
Message Filter Operator

Pure, zero-code message-list transformation operator for context engineering.
Reads `messages` from its input port and emits the transformed `messages` list;
reading/writing session context (`ctx`) is handled explicitly by `Context` nodes.
"""

from __future__ import annotations

import copy
from typing import Any

from agenarc.engine.state import ExecutionContext
from agenarc.operators.operator import IOperator
from agenarc.protocol.schema import Port


def _parse_str_list(raw: Any) -> list[str]:
    if raw is None:
        return []
    if isinstance(raw, list):
        return [str(x).strip() for x in raw if str(x).strip()]
    if isinstance(raw, str):
        return [part.strip() for part in raw.split(",") if part.strip()]
    return []


class Message_Filter_Operator(IOperator):
    """
    Pure message-list transformation operator for context management.

    Supports:
    - Stripping fields (e.g. ``reasoning_content``) from messages via ``strip_fields``.
    - Turn-aware history trimming (``keep_last_turns`` splits on ``role="user"``).
    - Optional role filtering (``drop_roles``) and tool-output truncation
      (``truncate_tool_chars``).
    """

    @property
    def name(self) -> str:
        return "builtin.message_filter"

    @property
    def description(self) -> str:
        return "Pure message-list filter (strip fields, trim turns, drop roles, truncate tool outputs)"

    def get_input_ports(self) -> list[Port]:
        return [
            Port(
                name="messages",
                type="array",
                description="Conversation messages list",
                default=None,
            ),
        ]

    def get_output_ports(self) -> list[Port]:
        return [
            Port(name="messages", type="array", description="Transformed messages list"),
        ]

    async def execute(self, inputs: dict[str, Any], context: ExecutionContext) -> dict[str, Any]:
        node_config = context.get("_node_config", {})
        strip_fields = _parse_str_list(node_config.get("strip_fields", "reasoning_content"))
        drop_roles = set(_parse_str_list(node_config.get("drop_roles", "")))
        keep_last_turns = int(node_config.get("keep_last_turns", 0) or 0)
        truncate_tool_chars = int(node_config.get("truncate_tool_chars", 0) or 0)

        raw_messages = inputs.get("messages")
        if not isinstance(raw_messages, list):
            return {"messages": []}

        messages: list[dict[str, Any]] = [copy.deepcopy(m) for m in raw_messages if isinstance(m, dict)]

        # 1. Optional role drop
        if drop_roles:
            messages = [m for m in messages if m.get("role") not in drop_roles]

        # 2. Optional turn-aware trimming (split on role="user")
        if keep_last_turns > 0:
            user_indices = [i for i, m in enumerate(messages) if m.get("role") == "user"]
            if len(user_indices) > keep_last_turns:
                cut_idx = user_indices[-keep_last_turns]
                leading_system = [m for m in messages[:cut_idx] if m.get("role") == "system"]
                messages = leading_system + messages[cut_idx:]

        # 3. Apply strip_fields and truncate_tool_chars to all messages
        for msg in messages:
            for field_name in strip_fields:
                msg.pop(field_name, None)
                if field_name == "reasoning_content":
                    msg.pop("_anthropic_blocks", None)
            if truncate_tool_chars > 0 and msg.get("role") == "tool":
                content = msg.get("content")
                if isinstance(content, str) and len(content) > truncate_tool_chars:
                    msg["content"] = content[:truncate_tool_chars] + "... [truncated]"

        return {"messages": messages}
