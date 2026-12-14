"""Unit & integration tests for Display_Operator, implicit _run_errors bus, and multi-session isolation."""

import json

import pytest

from agenarc.engine.executor import ExecutionEngine
from agenarc.operators.display import Display_Operator
from agenarc.operators.registry import get_default_registry
from agenarc.operators.schema_export import export_operator_catalog
from agenarc.protocol.schema import NodeType
from agenarc.visualization.server import VisualizationServer


def test_display_registered_and_exported_in_schema():
    assert NodeType.DISPLAY.value == "Display"
    reg = get_default_registry()
    assert reg.get("Display") is Display_Operator

    cat = export_operator_catalog()
    assert "Display" in cat["operators"]
    disp_meta = cat["operators"]["Display"]
    assert "collect_errors" in disp_meta["configSchema"]
    assert "mode" in disp_meta["configSchema"]
    in_names = {p["name"] for p in disp_meta["inputs"]}
    expected_ports = (
        "content",
        "reasoning",
        "tool_calls",
        "tool_results",
        "session_name",
        "usage",
        "attachments",
        "sources",
        "suggestions",
        "error",
        "meta",
    )
    for expected in expected_ports:
        assert expected in in_names


@pytest.mark.asyncio
async def test_display_collects_fields_and_implicit_run_errors_without_error_edges():
    """Display automatically collects upstream soft errors via _run_errors with zero error edges."""
    data = {
        "version": "1.0.0",
        "nodes": [
            {"id": "t", "type": "Trigger", "label": "Start"},
            {
                "id": "bad_script",
                "type": "Script_Node",
                "label": "Failing Tool",
                "config": {"script": "1 / 0", "script_trust_level": "trusted"},
            },
            {
                "id": "disp",
                "type": "Display",
                "label": "UI Display",
                "config": {"collect_errors": True, "sender": "HelperBot"},
            },
        ],
        "edges": [
            {"source": "t", "sourcePort": "payload", "target": "bad_script", "targetPort": "input"},
            {"source": "t", "sourcePort": "payload", "target": "disp", "targetPort": "content"},
            {"source": "bad_script", "target": "disp"},
        ],
    }
    engine = ExecutionEngine(enable_checkpoint=False)
    engine.register_default_operators()
    engine.load_protocol(data, validate=False)

    res = await engine.execute({"payload": "Hello user"})
    disp_out = res.node_results["disp"].outputs["display"]
    assert disp_out["schema_version"] == "1.0"
    assert disp_out["type"] == "display"
    assert disp_out["message"]["content"] == "Hello user"
    assert disp_out["message"]["sender"] == "HelperBot"
    assert len(disp_out["message"]["errors"]) == 1
    assert disp_out["message"]["errors"][0]["node_id"] == "bad_script"
    assert disp_out["status"] == "warning"


@pytest.mark.asyncio
async def test_display_append_mode_accumulates_steps():
    from agenarc.engine.state import ExecutionContext, StateManager

    sm = StateManager(auto_checkpoint=False)
    sm.initialize("exec_1", "g1")
    ctx = ExecutionContext(sm, "disp_1")
    ctx._node_config = {"mode": "append", "collect_errors": True}
    op = Display_Operator()

    await op.execute(
        {
            "reasoning": "Step 1 thought",
            "tool_calls": [{"id": "c1", "function": {"name": "search", "arguments": "{}"}}],
            "tool_results": [{"tool_call_id": "c1", "name": "search", "content": "found"}],
            "session_name": "Research Chat",
        },
        ctx,
    )
    out2 = await op.execute(
        {
            "reasoning": "Step 2 thought",
            "content": "Final answer",
            "suggestions": ["Tell me more", "Export"],
            "usage": {"model": "deepseek-chat", "usage": {"total_tokens": 120}},
        },
        ctx,
    )
    env = out2["display"]
    assert env["session"]["name"] == "Research Chat"
    assert env["message"]["content"] == "Final answer"
    assert len(env["message"]["steps"]) == 2
    assert env["message"]["steps"][0]["reasoning"] == "Step 1 thought"
    assert env["message"]["steps"][1]["reasoning"] == "Step 2 thought"
    assert len(env["message"]["steps"][0]["tool_calls"]) == 1
    assert len(env["message"]["steps"][0]["tool_results"]) == 1
    assert env["message"]["suggestions"] == ["Tell me more", "Export"]
    assert env["message"]["usage"]["model"] == "deepseek-chat"
    assert env["message"]["usage"]["total_tokens"] == 120


@pytest.mark.asyncio
async def test_visualization_server_multi_session_isolation_and_display_envelope(tmp_path):
    """Different sessionId values maintain isolated ctx and return Display envelope."""
    bundle = tmp_path / "chat.agrc"
    bundle.mkdir()
    flow = {
        "version": "1.0.0",
        "nodes": [
            {"id": "t", "type": "Trigger", "label": "Start"},
            {
                "id": "w",
                "type": "Context",
                "label": "Save",
                "config": {"mode": "write", "key": "last_msg"},
            },
            {
                "id": "d",
                "type": "Display",
                "label": "Display",
                "config": {"collect_errors": True},
            },
        ],
        "edges": [
            {"source": "t", "sourcePort": "payload", "target": "w", "targetPort": "value"},
            {"source": "t", "sourcePort": "payload", "target": "d", "targetPort": "content"},
        ],
    }
    (bundle / "flow.json").write_text(json.dumps(flow), encoding="utf-8")

    engine = ExecutionEngine(enable_checkpoint=False)
    engine.register_default_operators()
    engine.load_protocol(bundle)
    server = VisualizationServer(engine=engine, host="127.0.0.1", port=0, bundle_path=str(bundle))

    r1 = await server._execute_graph({"initialInputs": {"payload": "alpha"}, "sessionId": "s_1", "mode": "sync"})
    r2 = await server._execute_graph({"initialInputs": {"payload": "beta"}, "sessionId": "s_2", "mode": "sync"})

    assert r1["display"]["type"] == "display"
    assert r1["display"]["message"]["content"] == "alpha"
    assert r2["display"]["message"]["content"] == "beta"
    assert server._sessions["s_1"].get_ctx("last_msg") == "alpha"
    assert server._sessions["s_2"].get_ctx("last_msg") == "beta"
