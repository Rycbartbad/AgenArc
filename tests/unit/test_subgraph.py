"""Unit tests for SubGraphOperator (P1 fixes)."""

import json
from pathlib import Path

import pytest

from agenarc.engine.executor import ExecutionEngine, ExecutionMode
from agenarc.operators.operator import IOperator
from agenarc.operators.subgraph import MAX_SUBGRAPH_DEPTH, SubGraphError
from agenarc.protocol.schema import Port


def _write_bundle(bundle_dir: Path, flow: dict, manifest: dict | None = None) -> Path:
    bundle_dir.mkdir(parents=True, exist_ok=True)
    (bundle_dir / "flow.json").write_text(json.dumps(flow), encoding="utf-8")
    if manifest is not None:
        (bundle_dir / "manifest.json").write_text(json.dumps(manifest), encoding="utf-8")
    return bundle_dir


@pytest.mark.asyncio
async def test_subgraph_executes_sub_dir_router_and_propagates_plugins_and_trace(tmp_path):
    """SubGraph resolves sub/ bundles, propagates plugins/mode, and attaches child trace."""
    parent = tmp_path / "parent.agrc"
    child = parent / "sub" / "child.agrc"

    class EchoPluginOp(IOperator):
        @property
        def name(self) -> str:
            return "demo.echo"

        def get_input_ports(self) -> list[Port]:
            return [Port(name="text", type="any")]

        def get_output_ports(self) -> list[Port]:
            return [Port(name="out", type="any")]

        async def execute(self, inputs, context):
            return {"out": f"plugin:{inputs.get('text')}"}

    child_flow = {
        "version": "1.0.0",
        "nodes": [
            {"id": "ct", "type": "Trigger", "label": "Start"},
            {
                "id": "cr",
                "type": "Router",
                "label": "Route",
                "config": {
                    "conditions": [{"ref": "input", "operator": "EQ", "value": "go", "output": "ok"}],
                    "default": "skip",
                },
            },
            {"id": "cp", "type": "Plugin", "label": "Echo", "config": {"plugin": "demo", "function": "echo"}},
            {"id": "cs", "type": "Log", "label": "SkippedBranch"},
        ],
        "edges": [
            {"source": "ct", "sourcePort": "payload", "target": "cr", "targetPort": "input"},
            {"source": "cr", "sourcePort": "ok", "target": "cp", "targetPort": "text"},
            {"source": "cr", "sourcePort": "skip", "target": "cs", "targetPort": "message"},
        ],
    }
    _write_bundle(child, child_flow)

    parent_flow = {
        "version": "1.0.0",
        "nodes": [
            {"id": "pt", "type": "Trigger", "label": "Start"},
            {"id": "sg", "type": "SubGraph", "label": "Sub", "config": {"bundle": "child.agrc"}},
        ],
        "edges": [{"source": "pt", "sourcePort": "payload", "target": "sg", "targetPort": "payload"}],
    }
    _write_bundle(parent, parent_flow)

    from agenarc.plugins.manager import PluginManager

    pm = PluginManager()
    pm.register_operator("demo", "echo", EchoPluginOp())

    engine = ExecutionEngine(plugin_manager=pm, enable_checkpoint=False)
    engine.register_default_operators()
    engine.set_bundle_path(parent)
    engine.load_protocol(parent)

    res = await engine.execute({"payload": "go"}, mode=ExecutionMode.ASYNC)
    assert res.status == "success"
    sg_out = res.node_results["sg"].outputs
    assert sg_out.get("cp.out") == "plugin:go" or sg_out.get("out") == "plugin:go"

    latest_trace = engine._trace.get_latest()
    sg_trace = [t for t in latest_trace if t["node_id"] == "sg"][0]
    assert sg_trace["children"]
    assert sg_trace["children"][0]["subgraph_bundle"] == "child.agrc"


@pytest.mark.asyncio
async def test_subgraph_enforces_max_depth(tmp_path):
    """Runtime SubGraph depth exceeding MAX_SUBGRAPH_DEPTH raises SubGraphError."""
    from agenarc.engine.state import ExecutionContext, StateManager
    from agenarc.operators.subgraph import SubGraphOperator

    child = _write_bundle(
        tmp_path / "leaf.agrc",
        {"version": "1.0.0", "nodes": [{"id": "t", "type": "Trigger", "label": "Start"}], "edges": []},
    )
    sm = StateManager()
    sm.initialize("exec", "graph")
    ctx = ExecutionContext(
        sm,
        node_id="sg",
        node_config={"bundle": str(child)},
        node_meta={"_subgraph_depth": MAX_SUBGRAPH_DEPTH},
    )
    op = SubGraphOperator()
    with pytest.raises(SubGraphError, match="Maximum SubGraph nesting depth"):
        await op.execute({}, ctx)
