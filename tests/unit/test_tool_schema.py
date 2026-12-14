"""Unit tests for tool_schema utilities and normalization."""

import json

from agenarc.operators.operator import IOperator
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

    def test_resolve_json_string_with_loose_properties_and_type_key(self):
        """Hand-written JSON schema placing `properties` directly under `function` (with stray `type: object`)."""
        raw = json.dumps(
            {
                "type": "function",
                "function": {
                    "name": "pwsh",
                    "description": "powershell",
                    "properties": {
                        "type": "object",
                        "commands": {"type": "string", "description": "PowerShell command to execute"},
                    },
                    "required": ["commands"],
                },
            },
            ensure_ascii=False,
        )
        schemas = resolve_tool_schemas(raw)
        assert len(schemas) == 1
        fn = schemas[0]["function"]
        assert fn["name"] == "pwsh"
        assert "properties" not in fn
        assert "required" not in fn
        assert fn["parameters"] == {
            "type": "object",
            "properties": {
                "commands": {"type": "string", "description": "PowerShell command to execute"},
            },
            "required": ["commands"],
        }

    def test_resolve_shorthand_with_loose_properties_and_tools_wrapper(self):
        wrapped = {
            "tools": [
                {
                    "name": "calc",
                    "description": "Calculator",
                    "properties": {"x": {"type": "number"}},
                    "required": ["x"],
                }
            ]
        }
        schemas = resolve_tool_schemas(wrapped)
        assert len(schemas) == 1
        fn = schemas[0]["function"]
        assert fn["name"] == "calc"
        assert fn["parameters"]["properties"] == {"x": {"type": "number"}}
        assert fn["parameters"]["required"] == ["x"]

    def test_unresolved_agrc_uri_returns_empty(self):
        assert resolve_tool_schemas("agrc://tools_schema.json") == []
