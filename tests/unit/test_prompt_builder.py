"""Unit tests for Prompt_Builder operator."""

import pytest

from agenarc.engine.state import ExecutionContext, StateManager
from agenarc.operators.builtin import Prompt_Builder_Operator


def create_context():
    """Create a test execution context."""
    sm = StateManager()
    sm.initialize("test_exec", "test_graph")
    return ExecutionContext(sm)


class TestPromptBuilderOperator:
    """Tests for Prompt_Builder_Operator."""

    def test_name(self):
        """Test operator name."""
        op = Prompt_Builder_Operator()
        assert op.name == "builtin.prompt_builder"

    def test_description(self):
        """Test operator description."""
        op = Prompt_Builder_Operator()
        assert op.description == "Build and manage conversation message history"

    def test_input_ports(self):
        """Test operator input ports."""
        op = Prompt_Builder_Operator()
        ports = op.get_input_ports()
        assert len(ports) == 3
        port_names = {p.name for p in ports}
        assert {"user", "assistant", "tool_results"} <= port_names

    def test_output_ports(self):
        """Test operator output ports."""
        op = Prompt_Builder_Operator()
        ports = op.get_output_ports()
        assert len(ports) == 1
        port_names = {p.name for p in ports}
        assert "messages" in port_names

    @pytest.mark.asyncio
    async def test_first_message_user(self):
        """Test first message can be user."""
        op = Prompt_Builder_Operator()
        ctx = create_context()
        ctx.set("_node_id", "pb_1")

        result = await op.execute({"user": "Hello!"}, ctx)

        assert result["messages"] == [{"role": "user", "content": "Hello!"}]

    @pytest.mark.asyncio
    async def test_first_message_assistant(self):
        """Test first message can be assistant."""
        op = Prompt_Builder_Operator()
        ctx = create_context()
        ctx.set("_node_id", "pb_1")

        result = await op.execute({"assistant": "Hi, how can I help?"}, ctx)

        assert result["messages"] == [{"role": "assistant", "content": "Hi, how can I help?"}]

    @pytest.mark.asyncio
    async def test_alternating_user_assistant(self):
        """Test alternating user and assistant messages."""
        op = Prompt_Builder_Operator()
        ctx = create_context()
        ctx.set("_node_id", "pb_1")

        # First: user
        await op.execute({"user": "Hello!"}, ctx)
        # Second: assistant
        await op.execute({"assistant": "Hi!"}, ctx)
        # Third: user
        result2 = await op.execute({"user": "How are you?"}, ctx)

        assert result2["messages"] == [
            {"role": "user", "content": "Hello!"},
            {"role": "assistant", "content": "Hi!"},
            {"role": "user", "content": "How are you?"},
        ]

    @pytest.mark.asyncio
    async def test_violation_user_after_user(self):
        """Test error when user follows user."""
        op = Prompt_Builder_Operator()
        ctx = create_context()
        ctx.set("_node_id", "pb_1")

        # First: user
        await op.execute({"user": "Hello!"}, ctx)
        # Second: user (violation!)
        result = await op.execute({"user": "Again!"}, ctx)

        assert "error" in result
        assert "alternation violation" in result["error"].lower()

    @pytest.mark.asyncio
    async def test_violation_assistant_after_assistant(self):
        """Test error when assistant follows assistant."""
        op = Prompt_Builder_Operator()
        ctx = create_context()
        ctx.set("_node_id", "pb_1")

        # First: assistant
        await op.execute({"assistant": "Hi!"}, ctx)
        # Second: assistant (violation!)
        result = await op.execute({"assistant": "Again!"}, ctx)

        assert "error" in result
        assert "alternation violation" in result["error"].lower()

    @pytest.mark.asyncio
    async def test_max_history(self):
        """Test max_history limits messages."""
        op = Prompt_Builder_Operator()
        ctx = create_context()
        ctx.set("_node_id", "pb_1")
        ctx.set("_node_config", {"max_history": 3})

        # Add more than max_history messages
        await op.execute({"user": "1"}, ctx)
        await op.execute({"assistant": "2"}, ctx)
        await op.execute({"user": "3"}, ctx)
        await op.execute({"assistant": "4"}, ctx)
        result = await op.execute({"user": "5"}, ctx)

        # Should keep only last 3
        messages = result["messages"]
        assert len(messages) == 3
        # First message should be "3" (user), not "1"
        assert messages[0]["content"] == "3"
        assert messages[2]["content"] == "5"

    @pytest.mark.asyncio
    async def test_no_message_provided(self):
        """Test when neither user nor assistant provided."""
        op = Prompt_Builder_Operator()
        ctx = create_context()
        ctx.set("_node_id", "pb_1")

        result = await op.execute({}, ctx)

        # Should return empty messages (no error for first empty call)
        assert result["messages"] == []

    @pytest.mark.asyncio
    async def test_context_key_isolation(self):
        """Test different nodes have isolated message lists."""
        op1 = Prompt_Builder_Operator()
        op2 = Prompt_Builder_Operator()
        ctx = create_context()
        ctx.set("_node_id", "pb_1")

        # Add message to pb_1
        await op1.execute({"user": "Hello from pb_1"}, ctx)

        # pb_2 should have empty messages
        ctx.set("_node_id", "pb_2")
        result = await op2.execute({"user": "Hello from pb_2"}, ctx)

        # pb_2's messages should only have its own message
        assert len(result["messages"]) == 1
        assert result["messages"][0]["content"] == "Hello from pb_2"

    @pytest.mark.asyncio
    async def test_tool_call_sequence_and_safe_trim(self):
        """Test appending assistant_message + tool_results and trimming without orphaned tool messages."""
        op = Prompt_Builder_Operator()
        ctx = create_context()
        ctx.set("_node_id", "pb_tool")
        ctx.set("_node_config", {"history": "chat", "max_history": 3})

        await op.execute({"user": "Turn 1"}, ctx)
        await op.execute({"assistant": "Reply 1"}, ctx)
        await op.execute({"user": "Compute 2+3"}, ctx)

        res = await op.execute(
            {
                "assistant": {
                    "role": "assistant",
                    "content": "",
                    "tool_calls": [
                        {"id": "call_1", "type": "function", "function": {"name": "add", "arguments": '{"a":2,"b":3}'}}
                    ],
                },
                "tool_results": [{"role": "tool", "tool_call_id": "call_1", "name": "add", "content": "5"}],
            },
            ctx,
        )

        # Total 5 messages; max_history=3 keeps last 3: [user, assistant(tool_calls), tool]
        assert len(res["messages"]) == 3
        assert [m["role"] for m in res["messages"]] == ["user", "assistant", "tool"]

        # Now add a final assistant reply and verify max_history=2 trims leading orphaned tool message
        ctx.set("_node_config", {"history": "chat", "max_history": 2})
        res2 = await op.execute({"assistant": "The result is 5."}, ctx)
        assert res2["messages"][0]["role"] != "tool"
        assert res2["messages"] == [{"role": "assistant", "content": "The result is 5."}]

    @pytest.mark.asyncio
    async def test_raw_tool_result_wrapping(self):
        """Test wrapping a scalar/dict raw output into role='tool' using preceding tool_calls."""
        op = Prompt_Builder_Operator()
        ctx = create_context()
        ctx.set("_node_id", "pb_1")

        await op.execute({"user": "hi"}, ctx)
        await op.execute(
            {
                "assistant": {
                    "role": "assistant",
                    "content": "",
                    "tool_calls": [
                        {"id": "tc_99", "type": "function", "function": {"name": "ping", "arguments": "{}"}}
                    ],
                }
            },
            ctx,
        )
        res = await op.execute({"tool_results": {"ok": True}}, ctx)
        assert res["messages"][-1] == {
            "role": "tool",
            "tool_call_id": "tc_99",
            "name": "ping",
            "content": '{"ok": true}',
        }

    @pytest.mark.asyncio
    async def test_assistant_unwraps_full_llm_response_dict(self):
        """Passing full LLM_Task.response dict to Prompt_Builder.assistant extracts its inner message."""
        op = Prompt_Builder_Operator()
        ctx = create_context()
        ctx.set("_node_id", "pb_resp")

        await op.execute({"user": "hello"}, ctx)
        res = await op.execute(
            {
                "assistant": {
                    "content": "world",
                    "reasoning": "thought",
                    "message": {"role": "assistant", "content": "world", "reasoning_content": "thought"},
                }
            },
            ctx,
        )
        assert res["messages"][-1] == {"role": "assistant", "content": "world", "reasoning_content": "thought"}

    @pytest.mark.asyncio
    async def test_default_max_history_is_unlimited(self):
        """By default (without explicit max_history > 0), history is not truncated at 100."""
        op = Prompt_Builder_Operator()
        ctx = create_context()
        ctx.set("_node_id", "pb_unbounded")

        for i in range(60):
            await op.execute({"user": f"u{i}"}, ctx)
            res = await op.execute({"assistant": f"a{i}"}, ctx)

        assert len(res["messages"]) == 120
        assert res["messages"][0] == {"role": "user", "content": "u0"}
        assert res["messages"][-1] == {"role": "assistant", "content": "a59"}
