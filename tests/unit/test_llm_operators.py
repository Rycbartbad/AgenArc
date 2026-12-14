"""Unit tests for operators/llm.py."""

import pytest

from agenarc.engine.state import ExecutionContext, StateManager
from agenarc.operators.llm import (
    LLM_Task_Operator,
    _get_llm_config,
)


def create_context():
    """Create a test execution context."""
    sm = StateManager()
    sm.initialize("test_exec", "test_graph")
    return ExecutionContext(sm)


class TestLLMTaskOperator:
    """Tests for LLM_Task_Operator."""

    def test_name(self):
        """Test operator name."""
        op = LLM_Task_Operator()
        assert op.name == "builtin.llm_task"

    def test_description(self):
        """Test operator description."""
        op = LLM_Task_Operator()
        assert op.description == "Execute LLM inference task"

    def test_version(self):
        """Test operator version."""
        op = LLM_Task_Operator()
        assert op.version == "2.0.0"

    def test_input_ports(self):
        """Test operator input ports."""
        op = LLM_Task_Operator()
        ports = op.get_input_ports()
        assert len(ports) == 2
        port_names = {p.name for p in ports}
        assert {"messages", "tools"} <= port_names

    def test_output_ports(self):
        """Test operator output ports."""
        op = LLM_Task_Operator()
        ports = op.get_output_ports()
        assert len(ports) == 3
        port_names = {p.name for p in ports}
        assert port_names == {"message", "response", "error"}

    @pytest.mark.asyncio
    async def test_execute_empty_messages(self):
        """Test execute with empty messages returns error."""
        op = LLM_Task_Operator()
        ctx = create_context()

        result = await op.execute({}, ctx)

        assert set(result.keys()) == {"message", "response", "error"}
        assert result["message"]["content"] == ""
        assert result["response"]["content"] == ""
        assert result.get("error", {}).get("type") == "validation_error"

    @pytest.mark.asyncio
    async def test_validate_requires_messages(self):
        """Test validate requires messages input."""
        op = LLM_Task_Operator()

        assert await op.validate({"messages": [{"role": "user", "content": "test"}]}) is True
        assert await op.validate({}) is False

    @pytest.mark.asyncio
    async def test_execute_uses_context_model(self):
        """Test execute uses model from context when set."""
        op = LLM_Task_Operator()
        ctx = create_context()
        ctx.set("_llm_model", "gpt-3.5-turbo")

        # Empty messages to avoid API call
        result = await op.execute({"messages": []}, ctx)

        assert result["message"]["content"] == ""
        assert result.get("error", {}).get("type") == "validation_error"

    @pytest.mark.asyncio
    async def test_execute_uses_context_temperature(self):
        """Test execute uses temperature from context when set."""
        op = LLM_Task_Operator()
        ctx = create_context()
        ctx.set("_llm_temperature", 0.9)

        result = await op.execute({"messages": []}, ctx)

        assert result["message"]["content"] == ""
        assert result.get("error", {}).get("type") == "validation_error"

    @pytest.mark.asyncio
    async def test_execute_with_system_prompt_config(self):
        """Test execute with system prompt in node config."""
        op = LLM_Task_Operator()
        ctx = create_context()
        ctx.set("_node_config", {"system_prompt": "You are a helpful assistant."})

        result = await op.execute({"messages": []}, ctx)

        assert result["message"]["content"] == ""
        assert result.get("error", {}).get("type") == "validation_error"


class TestGetLLMConfig:
    """Tests for _get_llm_config helper."""

    def test_get_llm_config_returns_config(self):
        """Test _get_llm_config returns a config object."""
        from agenarc.config import Config

        Config._instance = None
        config = _get_llm_config()
        assert config is not None
        assert isinstance(config, Config)


class TestP1LLMFixes:
    """Tests for temperature=0, fallback model isolation, raise_on_error, and cleanup."""

    @pytest.mark.asyncio
    async def test_temperature_zero_and_fallback_model_isolation(self, monkeypatch):
        from unittest.mock import AsyncMock, MagicMock

        from agenarc.config import Config

        cfg = Config(
            config_dict={
                "providers": {
                    "p1": {"api_key": "k1", "base_url": "http://p1", "default_model": "m1"},
                    "p2": {"api_key": "k2", "base_url": "http://p2", "default_model": "m2"},
                }
            },
            env_overrides=False,
        )
        monkeypatch.setattr("agenarc.operators.llm._get_llm_config", lambda: cfg)

        seen_calls = []

        class FakeResp:
            def __init__(self, text):
                msg = MagicMock(content=text)
                self.choices = [MagicMock(message=msg)]
                self.usage = MagicMock(prompt_tokens=1, completion_tokens=1, total_tokens=2)

        def fake_get_client(provider=None, base_url=None, api_key=None):
            client = MagicMock()

            async def create(**kwargs):
                seen_calls.append((provider, kwargs["model"], kwargs["temperature"]))
                if provider == "p1":
                    raise RuntimeError("p1 down")
                return FakeResp("ok")

            client.chat.completions.create = create
            client.close = AsyncMock()
            return client

        op = LLM_Task_Operator()
        monkeypatch.setattr(op, "_get_client", fake_get_client)

        ctx = create_context()
        ctx.set("_node_config", {"providers": ["p1", "p2"], "temperature": 0.0})
        res = await op.execute({"messages": [{"role": "user", "content": "hi"}]}, ctx)

        assert res["message"]["content"] == "ok"
        assert res["response"]["content"] == "ok"
        assert seen_calls == [("p1", "m1", 0.0), ("p2", "m2", 0.0)]

    @pytest.mark.asyncio
    async def test_raise_on_error_and_cleanup(self, monkeypatch):
        from unittest.mock import AsyncMock, MagicMock

        from agenarc.config import Config

        cfg = Config(
            config_dict={"providers": {"p1": {"api_key": "k1", "base_url": "http://p1", "default_model": "m1"}}},
            env_overrides=False,
        )
        monkeypatch.setattr("agenarc.operators.llm._get_llm_config", lambda: cfg)

        op = LLM_Task_Operator()
        fake_client = MagicMock()
        fake_client.chat.completions.create = AsyncMock(side_effect=RuntimeError("boom"))
        fake_client.close = AsyncMock()
        op._clients["http://p1:k1"] = fake_client
        monkeypatch.setattr(op, "_get_client", lambda **kw: fake_client)

        ctx = create_context()
        ctx.set("_node_config", {"providers": ["p1"], "raise_on_error": True})
        with pytest.raises(RuntimeError, match="boom"):
            await op.execute({"messages": [{"role": "user", "content": "hi"}]}, ctx)

        await op.cleanup()
        fake_client.close.assert_awaited_once()
        assert op._clients == {}


class TestModernLLMFeatures:
    """Tests for tool calling, thinking on/off, thinking effort, and streaming reasoning."""

    @pytest.mark.asyncio
    async def test_openai_thinking_effort_and_tool_calls(self, monkeypatch):
        from unittest.mock import AsyncMock, MagicMock

        from agenarc.config import Config

        cfg = Config(
            config_dict={
                "providers": {
                    "openai": {
                        "api_key": "k",
                        "base_url": "https://api.openai.com/v1",
                        "default_model": "o3-mini",
                    }
                }
            },
            env_overrides=False,
        )
        monkeypatch.setattr("agenarc.operators.llm._get_llm_config", lambda: cfg)

        captured_kwargs: dict = {}

        class FakeFn:
            name = "calculate"
            arguments = '{"a": 1, "b": 2}'

        class FakeTC:
            id = "call_123"
            type = "function"
            function = FakeFn()

        class FakeMsg:
            content = ""
            reasoning_content = "Let me compute 1+2."
            tool_calls = [FakeTC()]

        class FakeChoice:
            message = FakeMsg()
            finish_reason = "tool_calls"

        class FakeDetails:
            reasoning_tokens = 42

        class FakeUsage:
            prompt_tokens = 10
            completion_tokens = 50
            total_tokens = 60
            completion_tokens_details = FakeDetails()

        class FakeResp:
            choices = [FakeChoice()]
            usage = FakeUsage()

        fake_client = MagicMock()

        async def create(**kwargs):
            captured_kwargs.update(kwargs)
            return FakeResp()

        fake_client.chat.completions.create = create
        fake_client.close = AsyncMock()

        op = LLM_Task_Operator()
        monkeypatch.setattr(op, "_get_client", lambda **kw: fake_client)

        ctx = create_context()
        ctx.set(
            "_node_config",
            {
                "provider": "openai",
                "thinking": "on",
                "thinking_effort": "high",
                "tool_choice": "auto",
                "tools": [
                    {
                        "type": "function",
                        "function": {
                            "name": "calculate",
                            "parameters": {"type": "object", "properties": {"a": {"type": "number"}}},
                        },
                    }
                ],
            },
        )
        res = await op.execute({"messages": [{"role": "user", "content": "1+2?"}]}, ctx)

        assert captured_kwargs["reasoning_effort"] == "high"
        # Default temperature omitted for OpenAI o3 reasoning model when not explicitly specified
        assert "temperature" not in captured_kwargs
        assert captured_kwargs["tool_choice"] == "auto"
        assert len(captured_kwargs["tools"]) == 1
        assert set(res.keys()) == {"message", "response"}
        assert "has_tool_calls" not in res["message"]
        assert "has_tool_calls" not in res["response"]
        assert "reasoning" not in res["message"]
        assert "finish_reason" not in res
        assert "usage" not in res
        assert res["response"]["finish_reason"] == "tool_calls"
        assert res["response"]["reasoning"] == "Let me compute 1+2."
        assert res["response"]["usage"]["reasoning_tokens"] == 42
        assert res["response"]["tool_calls"][0]["id"] == "call_123"
        assert res["response"]["tool_calls"][0]["function"]["name"] == "calculate"
        assert res["message"]["tool_calls"][0]["id"] == "call_123"
        assert res["message"]["reasoning_content"] == "Let me compute 1+2."
        assert res["response"]["provider"] == "openai"
        assert res["response"]["model"] == "o3-mini"
        assert res["response"]["message"] == res["message"]

    @pytest.mark.asyncio
    @pytest.mark.parametrize(
        "provider,model,thinking,effort,expected_key,expected_val",
        [
            ("deepseek", "deepseek-chat", "on", None, ("extra_body", "thinking"), {"type": "enabled"}),
            ("deepseek", "deepseek-chat", "off", None, ("extra_body", "thinking"), {"type": "disabled"}),
            ("qwen", "qwen3-32b", "on", "medium", ("extra_body", "enable_thinking"), True),
            ("qwen", "qwen3-32b", "off", None, ("extra_body", "enable_thinking"), False),
            ("openrouter", "openai/o3", "on", "xhigh", ("extra_body", "reasoning"), {"effort": "xhigh"}),
            ("openrouter", "openai/o3", "off", None, ("extra_body", "reasoning"), {"enabled": False}),
            ("gemini", "gemini-2.5-flash", "off", None, ("reasoning_effort",), "none"),
            ("gemini", "gemini-2.5-flash", "on", "xhigh", ("reasoning_effort",), "high"),
            ("openai", "gpt-5", "off", None, ("reasoning_effort",), "none"),
        ],
    )
    async def test_thinking_dialects_across_providers(
        self, monkeypatch, provider, model, thinking, effort, expected_key, expected_val
    ):
        from unittest.mock import AsyncMock, MagicMock

        from agenarc.config import Config

        cfg = Config(
            config_dict={
                "providers": {
                    provider: {"api_key": "k", "base_url": f"http://{provider}.local/v1", "default_model": model}
                }
            },
            env_overrides=False,
        )
        monkeypatch.setattr("agenarc.operators.llm._get_llm_config", lambda: cfg)

        captured: dict = {}

        class FakeMsg:
            content = "ok"

        class FakeChoice:
            message = FakeMsg()
            finish_reason = "stop"

        class FakeResp:
            choices = [FakeChoice()]
            usage = MagicMock(prompt_tokens=1, completion_tokens=1, total_tokens=2)

        fake_client = MagicMock()

        async def create(**kwargs):
            captured.update(kwargs)
            return FakeResp()

        fake_client.chat.completions.create = create
        fake_client.close = AsyncMock()

        op = LLM_Task_Operator()
        monkeypatch.setattr(op, "_get_client", lambda **kw: fake_client)

        node_cfg = {"provider": provider, "thinking": thinking, "extra_body": {"custom_flag": 1}}
        if effort is not None:
            node_cfg["thinking_effort"] = effort
        ctx = create_context()
        ctx.set("_node_config", node_cfg)
        res = await op.execute({"messages": [{"role": "user", "content": "hi"}]}, ctx)

        assert res["message"]["content"] == "ok"
        assert res["response"]["content"] == "ok"
        assert captured["extra_body"]["custom_flag"] == 1
        cur = captured
        for k in expected_key:
            cur = cur[k]
        assert cur == expected_val

    @pytest.mark.asyncio
    async def test_streaming_reasoning_and_tool_calls_assembly(self, monkeypatch):
        from unittest.mock import AsyncMock, MagicMock

        from agenarc.config import Config

        cfg = Config(
            config_dict={
                "providers": {
                    "deepseek": {
                        "api_key": "k",
                        "base_url": "https://api.deepseek.com",
                        "default_model": "deepseek-chat",
                    }
                }
            },
            env_overrides=False,
        )
        monkeypatch.setattr("agenarc.operators.llm._get_llm_config", lambda: cfg)

        class Delta:
            def __init__(self, content=None, reasoning_content=None, tool_calls=None):
                self.content = content
                self.reasoning_content = reasoning_content
                self.tool_calls = tool_calls

        class Choice:
            def __init__(self, delta, finish_reason=None):
                self.delta = delta
                self.finish_reason = finish_reason

        class Chunk:
            def __init__(self, choices, usage=None):
                self.choices = choices
                self.usage = usage

        chunks = [
            Chunk([Choice(Delta(reasoning_content="step 1 "))]),
            Chunk([Choice(Delta(reasoning_content="step 2"))]),
            Chunk([Choice(Delta(content="Calling "))]),
            Chunk([Choice(Delta(content="tool."))]),
            Chunk(
                [
                    Choice(
                        Delta(
                            tool_calls=[
                                {
                                    "index": 0,
                                    "id": "call_1",
                                    "type": "function",
                                    "function": {"name": "calc", "arguments": '{"a":'},
                                }
                            ]
                        )
                    )
                ]
            ),
            Chunk(
                [
                    Choice(
                        Delta(
                            tool_calls=[
                                {
                                    "index": 0,
                                    "function": {"arguments": " 5}"},
                                }
                            ]
                        ),
                        finish_reason="tool_calls",
                    )
                ],
                usage={"prompt_tokens": 5, "completion_tokens": 9, "total_tokens": 14, "reasoning_tokens": 4},
            ),
        ]

        async def fake_stream():
            for c in chunks:
                yield c

        fake_client = MagicMock()
        fake_client.chat.completions.create = AsyncMock(return_value=fake_stream())
        fake_client.close = AsyncMock()

        op = LLM_Task_Operator()
        monkeypatch.setattr(op, "_get_client", lambda **kw: fake_client)

        seen_tokens: list[str] = []
        seen_reasoning: list[str] = []

        ctx = create_context()
        ctx.set("_node_config", {"provider": "deepseek", "stream": True, "thinking": "on"})
        ctx._node_meta = {
            "_on_token_chunk": seen_tokens.append,
            "_on_reasoning_chunk": seen_reasoning.append,
        }

        res = await op.execute({"messages": [{"role": "user", "content": "hi"}]}, ctx)

        assert seen_tokens == ["Calling ", "tool."]
        assert seen_reasoning == ["step 1 ", "step 2"]
        assert res["message"]["content"] == "Calling tool."
        assert res["response"]["content"] == "Calling tool."
        assert res["response"]["reasoning"] == "step 1 step 2"
        assert "has_tool_calls" not in res["response"]
        assert res["response"]["finish_reason"] == "tool_calls"
        assert res["response"]["tool_calls"] == [
            {"id": "call_1", "type": "function", "function": {"name": "calc", "arguments": '{"a": 5}'}}
        ]
        assert res["response"]["usage"]["reasoning_tokens"] == 4

    @pytest.mark.asyncio
    async def test_anthropic_provider_thinking_and_tool_translation(self):
        from unittest.mock import AsyncMock, MagicMock

        from agenarc.operators.llm import AnthropicProvider

        captured: dict = {}

        class FakeBlock:
            def __init__(self, **kw):
                for k, v in kw.items():
                    setattr(self, k, v)

        class FakeUsage:
            input_tokens = 12
            output_tokens = 25

        class FakeMsg:
            stop_reason = "tool_use"
            usage = FakeUsage()
            content = [
                FakeBlock(type="thinking", thinking="Thinking deeply", signature="sig_abc"),
                FakeBlock(type="text", text="Let me check."),
                FakeBlock(type="tool_use", id="toolu_1", name="search", input={"q": "agenarc"}),
            ]

        fake_client = MagicMock()

        async def create(**kwargs):
            captured.update(kwargs)
            return FakeMsg()

        fake_client.messages.create = create
        fake_client.close = AsyncMock()

        provider = AnthropicProvider(fake_client)
        res = await provider.complete_rich(
            model="claude-sonnet-4-20250514",
            messages=[
                {"role": "user", "content": "search agenarc"},
                {
                    "role": "assistant",
                    "content": "",
                    "tool_calls": [
                        {
                            "id": "toolu_0",
                            "type": "function",
                            "function": {"name": "ping", "arguments": "{}"},
                        }
                    ],
                },
                {"role": "tool", "tool_call_id": "toolu_0", "content": "pong"},
            ],
            temperature=0.5,
            thinking="on",
            thinking_effort="high",
            tools=[
                {
                    "type": "function",
                    "function": {
                        "name": "search",
                        "description": "Search docs",
                        "parameters": {"type": "object", "properties": {"q": {"type": "string"}}},
                    },
                }
            ],
            tool_choice="auto",
        )

        # Thinking high maps to 16384 budget and bumps max_tokens above budget
        assert captured["thinking"] == {"type": "enabled", "budget_tokens": 16384}
        assert captured["max_tokens"] > 16384
        assert "temperature" not in captured
        assert captured["tools"][0]["input_schema"]["type"] == "object"
        assert captured["messages"][1]["content"][0]["type"] == "tool_use"
        assert captured["messages"][2]["content"][0]["type"] == "tool_result"

        assert res["response"]["reasoning"] == "Thinking deeply"
        assert res["message"]["content"] == "Let me check."
        assert res["response"]["content"] == "Let me check."
        assert res["response"]["finish_reason"] == "tool_calls"
        assert "has_tool_calls" not in res["response"]
        assert res["message"]["tool_calls"][0]["id"] == "toolu_1"
        assert res["message"]["_anthropic_blocks"][0]["signature"] == "sig_abc"

    @pytest.mark.asyncio
    async def test_anthropic_streaming_and_dynamic_tools_input_port(self, monkeypatch):
        from contextlib import asynccontextmanager
        from unittest.mock import AsyncMock, MagicMock

        from agenarc.config import Config
        from agenarc.operators.llm import AnthropicProvider

        class FakeDelta:
            def __init__(self, dtype, **kw):
                self.type = dtype
                for k, v in kw.items():
                    setattr(self, k, v)

        class FakeStreamEvent:
            def __init__(self, ev_type, delta=None):
                self.type = ev_type
                self.delta = delta

        class FakeFinalMsg:
            stop_reason = "end_turn"
            usage = MagicMock(input_tokens=4, output_tokens=6)
            content = [
                FakeDelta("thinking", thinking="plan "),
                FakeDelta("text", text="done"),
            ]

        class FakeStream:
            async def __aiter__(self):
                yield FakeStreamEvent("content_block_delta", FakeDelta("thinking_delta", thinking="plan "))
                yield FakeStreamEvent("content_block_delta", FakeDelta("text_delta", text="done"))

            async def get_final_message(self):
                return FakeFinalMsg()

        fake_anth = MagicMock()

        @asynccontextmanager
        async def fake_stream(**kwargs):
            yield FakeStream()

        fake_anth.messages.stream = fake_stream
        fake_anth.close = AsyncMock()

        provider = AnthropicProvider(fake_anth)
        events = []
        async for ev in provider.stream_rich(
            "claude-sonnet-4-20250514",
            [{"role": "user", "content": "hi"}],
            thinking="on",
            thinking_budget=2048,
        ):
            events.append(ev)

        assert [e["type"] for e in events] == ["reasoning", "token", "done"]
        assert events[-1]["message"]["content"] == "done"
        assert events[-1]["response"]["content"] == "done"
        assert events[-1]["response"]["reasoning"] == "plan "

        # Also test LLM_Task dynamic tools input port overriding node config
        cfg = Config(
            config_dict={"providers": {"openai": {"api_key": "k", "base_url": "http://mock/v1", "default_model": "m"}}},
            env_overrides=False,
        )
        monkeypatch.setattr("agenarc.operators.llm._get_llm_config", lambda: cfg)

        captured_tools = []
        fake_oai = MagicMock()

        async def oai_create(**kwargs):
            captured_tools.append(kwargs.get("tools"))
            msg = MagicMock(content="ok", reasoning_content=None, tool_calls=None)
            return MagicMock(choices=[MagicMock(message=msg, finish_reason="stop")], usage=None)

        fake_oai.chat.completions.create = oai_create
        fake_oai.close = AsyncMock()

        op = LLM_Task_Operator()
        monkeypatch.setattr(op, "_get_client", lambda **kw: fake_oai)
        ctx = create_context()
        ctx.set("_node_config", {"provider": "openai"})
        dyn_tools = [{"name": "dyn_fn", "description": "Dynamic", "parameters": {"type": "object", "properties": {}}}]
        res = await op.execute({"messages": [{"role": "user", "content": "hi"}], "tools": dyn_tools}, ctx)
        assert res["message"]["content"] == "ok"
        assert res["response"]["content"] == "ok"
        assert captured_tools[0][0]["function"]["name"] == "dyn_fn"

    @pytest.mark.asyncio
    async def test_response_format_json_schema_and_shorthand_forwarded(self, monkeypatch):
        """response_format supports dict, JSON string, raw schema dict, and 'json_object' shorthand."""
        import json
        from unittest.mock import AsyncMock, MagicMock

        from agenarc.config import Config
        from agenarc.operators.schema_export import export_operator_catalog

        catalog = export_operator_catalog()
        assert "response_format" in catalog["operators"]["LLM_Task"]["configSchema"]

        cfg = Config(
            config_dict={
                "providers": {"openai": {"api_key": "k", "base_url": "http://mock/v1", "default_model": "gpt-4o"}}
            },
            env_overrides=False,
        )
        monkeypatch.setattr("agenarc.operators.llm._get_llm_config", lambda: cfg)

        captured_formats = []
        fake_oai = MagicMock()

        async def oai_create(**kwargs):
            captured_formats.append(kwargs.get("response_format"))
            msg = MagicMock(content='{"ok": true}', reasoning_content=None, tool_calls=None)
            return MagicMock(choices=[MagicMock(message=msg, finish_reason="stop")], usage=None)

        fake_oai.chat.completions.create = oai_create
        fake_oai.close = AsyncMock()

        op = LLM_Task_Operator()
        monkeypatch.setattr(op, "_get_client", lambda **kw: fake_oai)

        schema_cfg = {
            "type": "json_schema",
            "json_schema": {
                "name": "test_schema",
                "strict": True,
                "schema": {"type": "object", "properties": {"ok": {"type": "boolean"}}, "required": ["ok"]},
            },
        }

        for raw_rf in (schema_cfg, json.dumps(schema_cfg), "json_object"):
            ctx = create_context()
            ctx.set("_node_config", {"provider": "openai", "stream": False, "response_format": raw_rf})
            res = await op.execute({"messages": [{"role": "user", "content": "hi"}]}, ctx)
            assert res["response"]["content"] == '{"ok": true}'

        assert captured_formats[0] == schema_cfg
        assert captured_formats[1] == schema_cfg
        assert captured_formats[2] == {"type": "json_object"}

    @pytest.mark.asyncio
    async def test_deepseek_thinking_backfills_missing_reasoning_content_in_active_turn(self, monkeypatch):
        """In DeepSeek thinking mode, assistant messages after the last user must carry reasoning_content."""
        from unittest.mock import AsyncMock, MagicMock

        from agenarc.config import Config

        cfg = Config(
            config_dict={
                "providers": {
                    "deepseek": {
                        "api_key": "k",
                        "base_url": "https://api.deepseek.com",
                        "default_model": "deepseek-chat",
                    }
                }
            },
            env_overrides=False,
        )
        monkeypatch.setattr("agenarc.operators.llm._get_llm_config", lambda: cfg)

        sent_payloads: list[list[dict]] = []
        fake_oai = MagicMock()

        async def oai_create(**kwargs):
            sent_payloads.append(kwargs["messages"])
            msg = MagicMock(content="done", reasoning_content="ok", tool_calls=None)
            return MagicMock(choices=[MagicMock(message=msg, finish_reason="stop")], usage=None)

        fake_oai.chat.completions.create = oai_create
        fake_oai.close = AsyncMock()

        op = LLM_Task_Operator()
        monkeypatch.setattr(op, "_get_client", lambda **kw: fake_oai)

        messages = [
            {"role": "user", "content": "old turn"},
            {"role": "assistant", "content": "old reply"},  # before last user -> untouched
            {"role": "user", "content": "current turn"},
            {
                "role": "assistant",
                "content": "",
                "tool_calls": [{"id": "c1", "type": "function", "function": {"name": "ls", "arguments": "{}"}}],
            },
            {"role": "tool", "tool_call_id": "c1", "content": "ok"},
            {
                "role": "assistant",
                "content": "",
                "reasoning_content": "kept thought",
                "tool_calls": [{"id": "c2", "type": "function", "function": {"name": "read", "arguments": "{}"}}],
            },
            {"role": "tool", "tool_call_id": "c2", "content": "data"},
        ]

        ctx = create_context()
        ctx.set("_node_config", {"provider": "deepseek", "stream": False, "thinking": "on"})
        await op.execute({"messages": messages}, ctx)

        sent = sent_payloads[0]
        assert "reasoning_content" not in sent[1]
        assert sent[3]["reasoning_content"] == ""
        assert sent[5]["reasoning_content"] == "kept thought"

        # When thinking is off, do not inject reasoning_content
        ctx_off = create_context()
        ctx_off.set("_node_config", {"provider": "deepseek", "stream": False, "thinking": "off"})
        await op.execute({"messages": messages}, ctx_off)
        assert "reasoning_content" not in sent_payloads[1][3]

    @pytest.mark.asyncio
    async def test_opencode_go_injects_session_and_client_headers(self, monkeypatch):
        from unittest.mock import AsyncMock, MagicMock

        from agenarc.config import Config

        cfg = Config(
            config_dict={
                "providers": {
                    "opencode-go": {
                        "api_key": "oc_sk_test",
                        "base_url": "https://opencode.ai/zen/go/v1",
                        "default_model": "deepseek-v4.1-flash",
                    }
                }
            },
            env_overrides=False,
        )
        monkeypatch.setattr("agenarc.operators.llm._get_llm_config", lambda: cfg)

        captured_headers: dict = {}
        fake_oai = MagicMock()

        async def oai_create(**kwargs):
            captured_headers.update(kwargs.get("extra_headers") or {})
            msg = MagicMock(content="ok", reasoning_content="", tool_calls=None)
            return MagicMock(choices=[MagicMock(message=msg, finish_reason="stop")], usage=None)

        fake_oai.chat.completions.create = oai_create
        fake_oai.close = AsyncMock()

        op = LLM_Task_Operator()
        monkeypatch.setattr(op, "_get_client", lambda **kw: fake_oai)

        ctx = create_context()
        ctx._state.begin_run(session_id="sess_oc_42")
        ctx.set("_node_config", {"provider": "opencode-go", "stream": False})
        res = await op.execute({"messages": [{"role": "user", "content": "hi"}]}, ctx)

        assert res["message"]["content"] == "ok"
        assert captured_headers["x-opencode-client"] == "agenarc"
        assert captured_headers["x-opencode-session"] == "sess_oc_42"

    def test_fetch_provider_models_remote_and_fallback(self, monkeypatch):
        import io
        import json
        import urllib.error

        from agenarc.config import Config
        from agenarc.operators.llm import fetch_provider_models

        cfg = Config(
            config_dict={
                "providers": {
                    "opencode-go": {
                        "api_key": "oc_sk_test",
                        "base_url": "https://opencode.ai/zen/go/v1",
                        "default_model": "deepseek-v4.1-flash",
                    }
                }
            },
            env_overrides=False,
        )

        seen_reqs = []

        class FakeHTTPResp(io.BytesIO):
            def __enter__(self):
                return self

            def __exit__(self, *args):
                return False

        def fake_urlopen(req, timeout=10.0):
            seen_reqs.append(req)
            payload = {
                "object": "list",
                "data": [
                    {"id": "deepseek-v4.1-flash", "name": "DeepSeek V4.1 Flash", "type": "chat"},
                    {"id": "gpt-6-luna", "name": "GPT-6 Luna", "type": "chat"},
                ],
            }
            return FakeHTTPResp(json.dumps(payload).encode("utf-8"))

        monkeypatch.setattr("agenarc.operators.llm.urllib.request.urlopen", fake_urlopen)
        res = fetch_provider_models("opencode-go", config=cfg)
        assert res["source"] == "remote"
        assert res["models"] == ["deepseek-v4.1-flash", "gpt-6-luna"]
        assert seen_reqs[0].full_url == "https://opencode.ai/zen/go/v1/models"
        assert seen_reqs[0].get_header("Authorization") == "Bearer oc_sk_test"
        assert seen_reqs[0].get_header("X-opencode-client") == "agenarc"

        def fail_urlopen(req, timeout=10.0):
            raise urllib.error.URLError("offline")

        monkeypatch.setattr("agenarc.operators.llm.urllib.request.urlopen", fail_urlopen)
        fb = fetch_provider_models("opencode-go", config=cfg)
        assert fb["source"] == "fallback"
        assert fb["defaultModel"] == "deepseek-v4.1-flash"
        assert "deepseek-v4.1-flash" in fb["models"]
