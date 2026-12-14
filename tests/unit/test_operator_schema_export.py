"""Unit & API tests for unified Operator Schema export (`GET /api/operators`)."""

import asyncio
import json

from agenarc.engine.executor import ExecutionEngine
from agenarc.operators.operator import IOperator
from agenarc.operators.registry import OperatorRegistry, get_default_registry
from agenarc.operators.schema_export import export_operator_catalog
from agenarc.protocol.schema import ConditionOperator, Port
from agenarc.visualization.server import VisualizationServer


class CustomDemoOperator(IOperator):
    @property
    def name(self) -> str:
        return "custom.demo"

    @property
    def description(self) -> str:
        return "Demo custom operator for SSOT export"

    def get_input_ports(self) -> list[Port]:
        return [Port(name="query", type="string", description="Search query")]

    def get_output_ports(self) -> list[Port]:
        return [Port(name="hits", type="array", description="Search results")]

    def get_ui_metadata(self) -> dict:
        return {"category": "Custom", "bd": "Demo", "ic": "fas fa-star", "cl": "var(--orange)"}

    def get_config_schema(self) -> dict:
        return {
            "top_k": {"type": "number", "default": 5, "description": "Max hits"},
        }

    def get_port_subfields(self) -> dict:
        return {
            "hits": [{"name": "score", "type": "number", "desc": "Relevance score"}],
        }

    async def execute(self, inputs, context):
        return {"hits": []}


class TestOperatorSchemaExport:
    def test_builtin_catalog_matches_registry_ports_exactly(self):
        reg = get_default_registry()
        catalog = export_operator_catalog(registry=reg)

        ops = catalog["operators"]
        # Every registered backend operator must exist in catalog with identical ports
        for node_type in reg.list_types():
            assert node_type in ops, f"Missing operator {node_type}"
            inst = reg.create(node_type)
            assert ops[node_type]["inp"] == [p.name for p in inst.get_input_ports()]
            assert ops[node_type]["out"] == [p.name for p in inst.get_output_ports()]

        # Studio helper & generic Plugin nodes are also exported
        assert "Plugin" in ops
        assert "Destructure" in ops
        assert ops["Destructure"]["visualOnly"] is True

        # Router operators match ConditionOperator enum 1-to-1
        assert [r["value"] for r in catalog["routerOperators"]] == [c.value for c in ConditionOperator]

        # Script_Node trust levels match backend runtime (locked / trusted / developer — no stale 'sandboxed')
        trust_opts = [
            o["value"]
            for o in ops["Script_Node"]["configSchema"]["script_trust_level"]["options"]
        ]
        assert trust_opts == ["locked", "trusted", "developer"]

    def test_custom_registered_operator_appears_automatically(self):
        reg = OperatorRegistry()
        reg.register("Custom_Demo", CustomDemoOperator)

        catalog = export_operator_catalog(registry=reg)
        assert "Custom_Demo" in catalog["operators"]
        entry = catalog["operators"]["Custom_Demo"]
        assert entry["category"] == "Custom"
        assert entry["bd"] == "Demo"
        assert entry["inp"] == ["query"]
        assert entry["out"] == ["hits"]
        assert entry["defaultConfig"] == {"top_k": 5}
        assert entry["configSchema"]["top_k"]["type"] == "number"
        assert catalog["portSubfields"]["Custom_Demo.hits"] == [
            {"name": "score", "type": "number", "desc": "Relevance score"}
        ]

    def test_visualization_server_exposes_api_operators(self):
        engine = ExecutionEngine()
        engine.register_default_operators()
        server = VisualizationServer(engine=engine)

        raw_resp = asyncio.run(server._route_request("GET", "/api/operators", {}, b""))
        header_bytes, _, body_bytes = raw_resp.partition(b"\r\n\r\n")
        assert b"200 OK" in header_bytes
        payload = json.loads(body_bytes.decode("utf-8"))
        assert "operators" in payload
        assert "LLM_Task" in payload["operators"]
        assert "Script_Node" in payload["operators"]
        assert "Asset_Reader" in payload["operators"]
        assert "encoding" in payload["operators"]["Asset_Reader"]["inp"]
        assert "success" in payload["operators"]["Asset_Reader"]["out"]
        assert payload["operators"]["LLM_Task"]["defaultConfig"] == {
            "provider": "deepseek",
            "model": "deepseek-flash",
            "temperature": 0.7,
            "max_tokens": 384000,
            "thinking": "on",
            "thinking_effort": "medium",
            "system_prompt": "prompts/system.pt",
            "tools": "scripts/tools.py",
        }
