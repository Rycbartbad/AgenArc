"""Integration tests for explicit graph-orchestrated LLM tool calling loops."""

from unittest.mock import AsyncMock, MagicMock

import pytest

from agenarc.cli.commands.new import create_agrc_template
from agenarc.config import Config
from agenarc.engine.executor import ExecutionEngine, ExecutionMode, NodeStatus
from agenarc.operators.registry import get_default_registry
from agenarc.plugins.manager import PluginManager
from agenarc.protocol.loader import ProtocolLoader


def _build_engine():
    pm = PluginManager()
    engine = ExecutionEngine(plugin_manager=pm)
    engine.register_default_operators()
    return engine


class TestExplicitToolGraphLoop:
    @pytest.mark.asyncio
    @pytest.mark.parametrize("mode", [ExecutionMode.SYNC, ExecutionMode.ASYNC, ExecutionMode.PARALLEL])
    async def test_explicit_multi_turn_tool_loop_all_modes(self, monkeypatch, tmp_path, mode):
        """Verify PB -> LLM_Task -> Router(finish_reason) -> Script_Node tool calling loop."""
        cfg = Config(
            config_dict={
                "providers": {
                    "deepseek": {
                        "api_key": "test-key",
                        "base_url": "https://api.deepseek.com",
                        "default_model": "deepseek-chat",
                    }
                }
            },
            env_overrides=False,
        )
        monkeypatch.setattr("agenarc.operators.llm._get_llm_config", lambda: cfg)

        recorded_messages: list[list[dict]] = []
        turn = {"count": 0}

        class FakeFn:
            def __init__(self, name, arguments):
                self.name = name
                self.arguments = arguments

        class FakeTC:
            def __init__(self, tid, name, arguments):
                self.id = tid
                self.type = "function"
                self.function = FakeFn(name, arguments)

        class FakeMsg:
            def __init__(self, content, reasoning_content="", tool_calls=None):
                self.content = content
                self.reasoning_content = reasoning_content
                self.tool_calls = tool_calls

        class FakeChoice:
            def __init__(self, msg, finish_reason):
                self.message = msg
                self.finish_reason = finish_reason

        class FakeResp:
            def __init__(self, msg, finish_reason):
                self.choices = [FakeChoice(msg, finish_reason)]
                self.usage = MagicMock(prompt_tokens=10, completion_tokens=5, total_tokens=15)

        fake_client = MagicMock()

        async def fake_create(**kwargs):
            recorded_messages.append([dict(m) for m in kwargs["messages"]])
            turn["count"] += 1
            if turn["count"] == 1:
                return FakeResp(
                    FakeMsg(
                        "",
                        reasoning_content="Need to multiply 5 and 6.",
                        tool_calls=[FakeTC("call_1", "calculate", '{"a": 5, "b": 6, "op": "mul"}')],
                    ),
                    "tool_calls",
                )
            if turn["count"] == 2:
                return FakeResp(
                    FakeMsg(
                        "",
                        reasoning_content="Now add 10.",
                        tool_calls=[FakeTC("call_2", "calculate", '{"a": 30, "b": 10, "op": "add"}')],
                    ),
                    "tool_calls",
                )
            return FakeResp(FakeMsg("Final answer is 40.", reasoning_content="Done."), "stop")

        fake_client.chat.completions.create = fake_create
        fake_client.close = AsyncMock()

        engine = _build_engine()
        example_dir = create_agrc_template(tmp_path / "my_first_agent.agrc", template="react")
        ProtocolLoader(validate=True).load(example_dir)
        engine.load_protocol(example_dir)

        # Patch the instantiated LLM_Task operator's client factory
        assert engine.graph is not None
        llm_node = engine.graph.get_node("llm_1")
        assert llm_node is not None
        llm_op = engine.get_operator(llm_node)
        monkeypatch.setattr(llm_op, "_get_client", lambda **kw: fake_client)

        result = await engine.execute({"payload": "Compute 5*6+10"}, mode=mode)

        assert result.status == "success"
        assert turn["count"] == 3
        assert result.node_results["tool_call"].status == NodeStatus.COMPLETED
        assert result.node_results["pb_assistant"].status == NodeStatus.COMPLETED
        assert result.node_results["log_1"].status == NodeStatus.COMPLETED
        assert result.final_outputs["log_1"]["message"] == "Final answer is 40."

        # Verify turn 3 saw both tool call/result pairs in chronological order
        last_msgs = recorded_messages[-1]
        assert [m["role"] for m in last_msgs] == [
            "system",
            "user",
            "assistant",
            "tool",
            "assistant",
            "tool",
        ]
        assert last_msgs[3]["content"] == "30.0"
        assert last_msgs[5]["content"] == "40.0"

        # Verify TraceCollector extracted token usage from LLM_Task response.usage
        traces = engine.trace.get_latest()
        llm_traces = [t for t in traces if t["node_id"] == "llm_1"]
        assert len(llm_traces) == 3
        assert llm_traces[-1]["tokens"] == {"prompt": 10, "completion": 5}

    @pytest.mark.asyncio
    async def test_explicit_tool_graph_zero_tool_calls_prunes_tool_branch(self, monkeypatch, tmp_path):
        """When LLM returns no tool calls on turn 1, tool_call and pb_tool are skipped cleanly."""
        cfg = Config(
            config_dict={
                "providers": {
                    "deepseek": {
                        "api_key": "test-key",
                        "base_url": "https://api.deepseek.com",
                        "default_model": "deepseek-chat",
                    }
                }
            },
            env_overrides=False,
        )
        monkeypatch.setattr("agenarc.operators.llm._get_llm_config", lambda: cfg)

        class FakeMsg:
            content = "Hello directly!"
            reasoning_content = ""
            tool_calls = None

        class FakeChoice:
            message = FakeMsg()
            finish_reason = "stop"

        class FakeResp:
            choices = [FakeChoice()]
            usage = MagicMock(prompt_tokens=5, completion_tokens=3, total_tokens=8)

        fake_client = MagicMock()
        fake_client.chat.completions.create = AsyncMock(return_value=FakeResp())
        fake_client.close = AsyncMock()

        engine = _build_engine()
        example_dir = create_agrc_template(tmp_path / "my_first_agent.agrc", template="react")
        ProtocolLoader(validate=True).load(example_dir)
        engine.load_protocol(example_dir)

        assert engine.graph is not None
        llm_node = engine.graph.get_node("llm_1")
        assert llm_node is not None
        llm_op = engine.get_operator(llm_node)
        monkeypatch.setattr(llm_op, "_get_client", lambda **kw: fake_client)

        result = await engine.execute({"payload": "Hi"})

        assert result.status == "success"
        assert result.node_results["tool_call"].status == NodeStatus.SKIPPED
        assert result.node_results["pb_tool"].status == NodeStatus.SKIPPED
        assert result.node_results["pb_assistant"].status == NodeStatus.COMPLETED
        assert result.final_outputs["log_1"]["message"] == "Hello directly!"

    def test_tool_executor_replaced_by_script_node_in_default_registry(self):
        reg = get_default_registry()
        assert "Tool_Executor" not in reg.list_types()
        assert "Script_Node" in reg.list_types()

    @pytest.mark.asyncio
    async def test_explicit_tool_loop_enforces_router_max_iterations(self, monkeypatch, tmp_path):
        """Infinite tool-call loop is bounded cleanly by Router max_iterations."""
        cfg = Config(
            config_dict={
                "providers": {
                    "deepseek": {
                        "api_key": "test-key",
                        "base_url": "https://api.deepseek.com",
                        "default_model": "deepseek-chat",
                    }
                }
            },
            env_overrides=False,
        )
        monkeypatch.setattr("agenarc.operators.llm._get_llm_config", lambda: cfg)

        class FakeFn:
            name = "calculate"
            arguments = '{"a": 1, "b": 2, "op": "add"}'

        class FakeTC:
            id = "call_loop"
            type = "function"
            function = FakeFn()

        class FakeMsg:
            content = ""
            reasoning_content = ""
            tool_calls = [FakeTC()]

        fake_client = MagicMock()
        fake_client.chat.completions.create = AsyncMock(
            return_value=MagicMock(
                choices=[MagicMock(message=FakeMsg(), finish_reason="tool_calls")],
                usage=MagicMock(prompt_tokens=1, completion_tokens=1, total_tokens=2),
            )
        )
        fake_client.close = AsyncMock()

        engine = _build_engine()
        example_dir = create_agrc_template(tmp_path / "my_first_agent.agrc", template="react")
        engine.load_protocol(example_dir)
        assert engine.graph is not None
        router_node = engine.graph.get_node("router_react")
        assert router_node is not None
        router_node.config.data["max_iterations"] = 2
        router_node.config.data["on_max_iterations"] = "error"

        llm_node = engine.graph.get_node("llm_1")
        assert llm_node is not None
        llm_op = engine.get_operator(llm_node)
        monkeypatch.setattr(llm_op, "_get_client", lambda **kw: fake_client)

        res = await engine.execute({"payload": "loop forever"})
        assert res.status == "failed"
        assert "exceeded 2 iterations" in str(res.error)

    @pytest.mark.asyncio
    async def test_my_first_agent_react_core_and_multi_turn(self, monkeypatch, tmp_path):
        """Verify ReAct react template bundle implements minimal ReAct loop + multi-turn shell session."""
        cfg = Config(
            config_dict={
                "providers": {
                    "deepseek": {
                        "api_key": "test-key",
                        "base_url": "https://api.deepseek.com",
                        "default_model": "deepseek-chat",
                    }
                }
            },
            env_overrides=False,
        )
        monkeypatch.setattr("agenarc.operators.llm._get_llm_config", lambda: cfg)

        class FakeFn:
            def __init__(self, name, arguments):
                self.name = name
                self.arguments = arguments

        class FakeTC:
            def __init__(self, tid, name, arguments):
                self.id = tid
                self.type = "function"
                self.function = FakeFn(name, arguments)

        class FakeMsg:
            def __init__(self, content, reasoning_content="", tool_calls=None):
                self.content = content
                self.reasoning_content = reasoning_content
                self.tool_calls = tool_calls

        class FakeResp:
            def __init__(self, msg, finish_reason):
                self.choices = [MagicMock(message=msg, finish_reason=finish_reason)]
                self.usage = MagicMock(prompt_tokens=8, completion_tokens=4, total_tokens=12)

        calls = {"n": 0}
        seen_roles: list[list[str]] = []
        fake_client = MagicMock()

        async def fake_create(**kwargs):
            seen_roles.append([m["role"] for m in kwargs["messages"]])
            calls["n"] += 1
            if calls["n"] == 1:
                return FakeResp(
                    FakeMsg(
                        "",
                        reasoning_content="Compute 3 * 7.",
                        tool_calls=[FakeTC("call_1", "calculate", '{"a": 3, "b": 7, "op": "mul"}')],
                    ),
                    "tool_calls",
                )
            if calls["n"] == 2:
                return FakeResp(FakeMsg("Result is 21.0."), "stop")
            return FakeResp(FakeMsg("Previous result was 21.0."), "stop")

        fake_client.chat.completions.create = fake_create
        fake_client.close = AsyncMock()

        engine = _build_engine()
        example_dir = create_agrc_template(tmp_path / "my_first_agent.agrc", template="react")
        ProtocolLoader(validate=True).load(example_dir)
        engine.load_protocol(example_dir)
        assert engine.graph is not None

        llm_node = engine.graph.get_node("llm_1")
        assert llm_node is not None
        monkeypatch.setattr(engine.get_operator(llm_node), "_get_client", lambda **kw: fake_client)

        res1 = await engine.execute({"payload": "What is 3 * 7?"})
        assert res1.status == "success"
        assert res1.final_outputs["log_1"]["message"] == "Result is 21.0."

        res2 = await engine.execute({"payload": "What was that result?"})
        assert res2.status == "success"
        assert res2.final_outputs["log_1"]["message"] == "Previous result was 21.0."
        assert seen_roles == [
            ["system", "user"],
            ["system", "user", "assistant", "tool"],
            ["system", "user", "assistant", "tool", "assistant", "user"],
        ]
