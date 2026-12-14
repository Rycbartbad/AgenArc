"""Unit tests for AgentRuntime unified facade and public SDK."""

import asyncio
import json

import pytest

from agenarc import AgentRuntime, ExecutionHook, NodeStatus
from agenarc.runtime import install_proactor_disconnect_filter


@pytest.mark.asyncio
async def test_agent_runtime_open_loads_manifest_and_executes(tmp_path):
    """AgentRuntime loads manifest permissions, registers operators, and executes in requested mode."""
    bundle = tmp_path / "demo.agrc"
    bundle.mkdir()
    (bundle / "prompts").mkdir()
    (bundle / "prompts" / "sys.pt").write_text("hi {{user}}", encoding="utf-8")

    manifest = {
        "name": "demo",
        "version": "1.0.0",
        "permissions": {"prompts": "r--", "scripts": "---"},
        "security": {"autonomy_level": "level_1"},
    }
    flow = {
        "version": "1.0.0",
        "nodes": [
            {"id": "t", "type": "Trigger", "label": "Start"},
            {"id": "log", "type": "Log", "label": "Echo"},
        ],
        "edges": [
            {"source": "t", "sourcePort": "payload", "target": "log", "targetPort": "message"},
        ],
    }
    (bundle / "manifest.json").write_text(json.dumps(manifest), encoding="utf-8")
    (bundle / "flow.json").write_text(json.dumps(flow), encoding="utf-8")

    events: list[tuple[str, str]] = []

    class RecordingHook(ExecutionHook):
        def on_execution_start(self, execution_id: str):
            events.append(("exec_start", execution_id))

        def on_node_complete(self, node_id: str, execution_id: str, outputs: dict):
            events.append(("node_done", node_id))

        def on_execution_end(self, execution_id: str, status: str):
            events.append(("exec_end", status))

    async with AgentRuntime.open(bundle, mode="parallel") as rt:
        assert rt.engine is not None
        assert rt.engine._permissions.to_vfs_permissions() == {"prompts": "r--", "scripts": "---"}
        rt.add_hook(RecordingHook())
        res = await rt.run({"payload": "hello"})

    assert res.status == "success"
    assert res.node_results["log"].status == NodeStatus.COMPLETED
    assert res.node_results["log"].outputs["message"] == "hello"
    assert any(k == "exec_start" for k, _ in events)
    assert ("node_done", "t") in events
    assert ("node_done", "log") in events
    assert ("exec_end", "success") in events


@pytest.mark.asyncio
async def test_install_proactor_disconnect_filter_suppresses_connection_lost_only():
    """Proactor disconnect filter suppresses benign socket shutdown resets while forwarding real errors."""
    loop = asyncio.get_running_loop()
    forwarded: list[dict] = []

    def prev_handler(_loop, context):
        forwarded.append(context)

    loop.set_exception_handler(prev_handler)
    prev = install_proactor_disconnect_filter(loop)
    assert prev is prev_handler
    try:
        handler = loop.get_exception_handler()
        assert handler is not None

        # Benign Proactor disconnect error -> suppressed
        handler(
            loop,
            {
                "message": "Exception in callback _ProactorBasePipeTransport._call_connection_lost()",
                "exception": ConnectionResetError(10054, "Connection reset by peer"),
            },
        )
        assert forwarded == []

        # Unrelated RuntimeError -> forwarded to previous handler
        err = RuntimeError("real failure")
        handler(loop, {"message": "Unhandled error", "exception": err})
        assert len(forwarded) == 1
        assert forwarded[0]["exception"] is err
    finally:
        loop.set_exception_handler(None)
