"""Unit tests for ToolExecutorOperator and tool_schema utilities."""

import pytest

from agenarc.engine.state import ExecutionContext, StateManager
from agenarc.operators.operator import IOperator
from agenarc.operators.tool_executor import ToolExecutorOperator
from agenarc.operators.tool_schema import operator_to_tool_schema, resolve_tool_schemas, sanitize_tool_name
from agenarc.plugins.manager import PluginManager
from agenarc.protocol.schema import Port


class DummyWeatherOp(IOperator):
    @property
    def name(self) -> str:
        return "weather.get_forecast"

    @property
    def description(self) -> str:
        return "Get weather forecast for a city"

    def get_input_ports(self) -> list[Port]:
        return [
            Port(name="city", type="string", description="Target city"),
            Port(name="days", type="number", description="Number of days", default=1),
        ]

    def get_output_ports(self) -> list[Port]:
        return [Port(name="forecast", type="string", description="Forecast summary")]

    async def execute(self, inputs, context):
        return {"forecast": f"{inputs.get('city')}: sunny ({inputs.get('days', 1)}d)"}


def _make_ctx(node_config=None, plugin_manager=None, extra_meta=None):
    sm = StateManager()
    sm.initialize("exec_tool", "graph_tool")
    meta = {"_plugin_manager": plugin_manager}
    if extra_meta:
        meta.update(extra_meta)
    return ExecutionContext(
        sm,
        node_id="tool_exec_1",
        node_type="Tool_Executor",
        node_config=node_config or {},
        node_meta=meta,
    )


class TestToolSchemaUtils:
    def test_sanitize_and_operator_to_schema(self):
        assert sanitize_tool_name("weather.get_forecast") == "weather__get_forecast"
        schema = operator_to_tool_schema(DummyWeatherOp())
        assert schema["type"] == "function"
        fn = schema["function"]
        assert fn["name"] == "weather__get_forecast"
        assert fn["description"] == "Get weather forecast for a city"
        assert fn["parameters"]["required"] == ["city"]
        assert fn["parameters"]["properties"]["days"]["default"] == 1

    def test_resolve_tool_schemas_from_plugin_and_builtin(self):
        pm = PluginManager()
        pm.register_operator("weather", "get_forecast", DummyWeatherOp())

        schemas = resolve_tool_schemas(
            [
                "plugin:weather.*",
                {"type": "builtin", "node_type": "Log", "name": "write_log"},
                {"name": "ping", "description": "Ping tool", "parameters": {"type": "object", "properties": {}}},
            ],
            plugin_manager=pm,
        )
        names = [s["function"]["name"] for s in schemas]
        assert names == ["weather__get_forecast", "write_log", "ping"]


class TestToolExecutorOperator:
    def test_ports(self):
        op = ToolExecutorOperator()
        assert op.name == "builtin.tool_executor"
        assert [p.name for p in op.get_input_ports()] == ["tool_calls"]
        assert {p.name for p in op.get_output_ports()} == {"tool_messages", "results", "success", "error"}

    @pytest.mark.asyncio
    async def test_execute_plugin_and_script_tools_in_parallel(self):
        pm = PluginManager()
        pm.register_operator("weather", "get_forecast", DummyWeatherOp())

        op = ToolExecutorOperator()
        ctx = _make_ctx(
            node_config={
                "parallel": True,
                "tools": {
                    "add_nums": {
                        "type": "script",
                        "script_trust_level": "trusted",
                        "script": "_result = int(_inputs['a']) + int(_inputs['b'])",
                    }
                },
            },
            plugin_manager=pm,
        )

        res = await op.execute(
            {
                "tool_calls": [
                    {
                        "id": "c1",
                        "type": "function",
                        "function": {"name": "weather__get_forecast", "arguments": '{"city": "Tokyo", "days": 3}'},
                    },
                    {
                        "id": "c2",
                        "type": "function",
                        "function": {"name": "add_nums", "arguments": '{"a": 4, "b": 6}'},
                    },
                ]
            },
            ctx,
        )

        assert res["success"] is True
        assert res["error"] == ""
        assert len(res["tool_messages"]) == 2
        assert res["tool_messages"][0]["role"] == "tool"
        assert res["tool_messages"][0]["tool_call_id"] == "c1"
        assert "Tokyo: sunny (3d)" in res["tool_messages"][0]["content"]
        assert res["tool_messages"][1]["content"] == "10"

    @pytest.mark.asyncio
    async def test_error_returns_tool_message_or_raises(self):
        op = ToolExecutorOperator()
        ctx = _make_ctx(node_config={"allow_plugins": False})
        calls = [{"id": "bad_1", "type": "function", "function": {"name": "missing_tool", "arguments": "{}"}}]

        res = await op.execute({"tool_calls": calls}, ctx)
        assert res["success"] is False
        assert "Unknown tool" in res["error"]
        assert res["tool_messages"][0]["role"] == "tool"
        assert "Unknown tool" in res["tool_messages"][0]["content"]

        ctx_strict = _make_ctx(node_config={"allow_plugins": False, "raise_on_error": True})
        with pytest.raises(RuntimeError, match="Unknown tool"):
            await op.execute({"tool_calls": calls}, ctx_strict)
