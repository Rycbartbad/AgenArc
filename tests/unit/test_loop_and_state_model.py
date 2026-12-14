"""Unit & integration tests for the refactored Loop & Layered State model."""

import asyncio
import json
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from agenarc.engine.executor import ExecutionEngine


class TestLoopAndStateModel:
    def test_unlimited_loop_exceeds_old_100_cap_and_tracks_iteration(self):
        """Loops have no upper limit by default (runs 125 iterations cleanly) and expose context.iteration."""
        flow = {
            "version": "1.0.0",
            "nodes": [
                {"id": "trigger", "type": "Trigger", "label": "Start", "config": {}},
                {
                    "id": "step",
                    "type": "Script_Node",
                    "label": "Counter",
                    "config": {
                        "script": (
                            "n = (_ctx.get('count') or 0) + 1\n"
                            "_ctx.set('count', n)\n"
                            "_ctx.set('last_iter', _ctx.iteration)\n"
                            "result = 'done' if n >= 125 else 'again'\n"
                        ),
                        "script_trust_level": "trusted",
                    },
                },
                {
                    "id": "router",
                    "type": "Router",
                    "label": "Loop Router",
                    "config": {
                        "conditions": [{"ref": "input", "operator": "eq", "value": "again", "output": "loop"}],
                        "default": "exit",
                    },
                },
                {"id": "out", "type": "Log", "label": "Done", "config": {}},
            ],
            "edges": [
                {"source": "trigger", "sourcePort": "payload", "target": "step", "targetPort": "input"},
                {"source": "step", "sourcePort": "result", "target": "router", "targetPort": "input"},
                {"source": "router", "sourcePort": "loop", "target": "step", "targetPort": ""},
                {"source": "router", "sourcePort": "exit", "target": "out", "targetPort": "message"},
            ],
        }

        async def _run():
            engine = ExecutionEngine()
            engine.register_default_operators()
            engine.load_protocol(flow)
            res = await engine.execute(initial_inputs={"payload": "go"})
            return res, engine._state

        res, state = asyncio.run(_run())
        assert res.status == "success", res.error
        assert state.get_ctx("count") == 125
        assert state.get_ctx("last_iter") == 124

    def test_explicit_max_iterations_fallback_vs_error(self):
        """Explicit positive max_iterations supports graceful fallback (default) and hard error."""
        def _make_flow(on_max: str) -> dict:
            return {
                "version": "1.0.0",
                "nodes": [
                    {"id": "trigger", "type": "Trigger", "label": "Start", "config": {}},
                    {
                        "id": "step",
                        "type": "Script_Node",
                        "label": "Always Loop",
                        "config": {
                            "script": "c = (_ctx.get('c') or 0) + 1\n_ctx.set('c', c)\nresult = 'again'",
                            "script_trust_level": "trusted",
                        },
                    },
                    {
                        "id": "router",
                        "type": "Router",
                        "label": "Capped Router",
                        "config": {
                            "max_iterations": 3,
                            "on_max_iterations": on_max,
                            "conditions": [{"ref": "input", "operator": "eq", "value": "again", "output": "loop"}],
                            "default": "exit",
                        },
                    },
                    {"id": "out", "type": "Log", "label": "Exit", "config": {}},
                ],
                "edges": [
                    {"source": "trigger", "sourcePort": "payload", "target": "step", "targetPort": "input"},
                    {"source": "step", "sourcePort": "result", "target": "router", "targetPort": "input"},
                    {"source": "router", "sourcePort": "loop", "target": "step", "targetPort": ""},
                    {"source": "router", "sourcePort": "exit", "target": "out", "targetPort": "message"},
                ],
            }

        async def _run_fallback():
            engine = ExecutionEngine()
            engine.register_default_operators()
            engine.load_protocol(_make_flow("fallback"))
            res = await engine.execute(initial_inputs={"payload": "go"})
            return res, engine._state

        res_fb, state_fb = asyncio.run(_run_fallback())
        assert res_fb.status == "success", res_fb.error
        assert state_fb.get_run_flag("_loop_exhausted") is True
        assert res_fb.node_results["out"].status.value == "completed"

        async def _run_error():
            engine = ExecutionEngine()
            engine.register_default_operators()
            engine.load_protocol(_make_flow("error"))
            return await engine.execute(initial_inputs={"payload": "go"})

        res_err = asyncio.run(_run_error())
        assert res_err.status == "failed"
        assert "exceeded 3 iterations" in str(res_err.error)

    def test_flat_ctx_and_subgraph_auto_mount(self, tmp_path: Path):
        """Flat ctx is unified; SubGraphs auto-mount under their node_id so chat_history never collides."""
        sub_bundle = tmp_path / "research.agrc"
        sub_bundle.mkdir(parents=True)
        (sub_bundle / "manifest.json").write_text(
            json.dumps({
                "manifest_version": "1.0",
                "name": "research",
                "version": "1.0.0",
                "entry": "flow.json",
                "permissions": {},
            }),
            encoding="utf-8",
        )
        sub_flow = {
            "version": "1.0.0",
            "nodes": [
                {"id": "trigger", "type": "Trigger", "label": "Sub Start", "config": {}},
                {"id": "pb", "type": "Prompt_Builder", "label": "Sub History", "config": {"history": "chat_history"}},
                {"id": "out", "type": "Log", "label": "Sub Out", "config": {}},
            ],
            "edges": [
                {"source": "trigger", "sourcePort": "payload", "target": "pb", "targetPort": "user"},
                {"source": "pb", "sourcePort": "messages", "target": "out", "targetPort": "data"},
            ],
        }
        (sub_bundle / "flow.json").write_text(json.dumps(sub_flow), encoding="utf-8")

        parent_flow = {
            "version": "1.0.0",
            "nodes": [
                {"id": "trigger", "type": "Trigger", "label": "Start", "config": {}},
                {"id": "pb", "type": "Prompt_Builder", "label": "Parent History", "config": {"history": "chat_history"}},
                {
                    "id": "research_sub",
                    "type": "SubGraph",
                    "label": "Research Sub",
                    "config": {"bundle": str(sub_bundle)},
                },
                {
                    "id": "inspect_sub",
                    "type": "Context",
                    "label": "Inspect Sub History",
                    "config": {"mode": "read", "key": "research_sub.chat_history[0].content"},
                },
            ],
            "edges": [
                {"source": "trigger", "sourcePort": "payload", "target": "pb", "targetPort": "user"},
                {"source": "trigger", "sourcePort": "payload", "target": "research_sub", "targetPort": "payload"},
                {"source": "research_sub", "sourcePort": "data", "target": "inspect_sub", "targetPort": ""},
            ],
        }

        async def _run():
            engine = ExecutionEngine()
            engine.register_default_operators()
            engine.load_protocol(parent_flow)
            res = await engine.execute(initial_inputs={"payload": "hello world"})
            return res, engine._state

        res, state = asyncio.run(_run())
        assert res.status == "success", res.error
        # Parent and SubGraph chat_history coexist cleanly in one flat ctx tree!
        assert state.get_ctx("chat_history") == [{"role": "user", "content": "hello world"}]
        assert state.ctx_root["research_sub"]["chat_history"] == [{"role": "user", "content": "hello world"}]
        assert res.node_results["inspect_sub"].outputs == {"value": "hello world", "success": True}

    def test_single_prompt_builder_react_loop(self, tmp_path: Path):
        """A ReAct loop works with a SINGLE Prompt_Builder node thanks to per-port write_seq freshness."""
        bundle = tmp_path / "single_pb.agrc"
        (bundle / "scripts").mkdir(parents=True)
        (bundle / "manifest.json").write_text(
            json.dumps({"name": "single_pb", "version": "1.0.0", "permissions": {"autonomy_level": 2}}),
            encoding="utf-8",
        )
        (bundle / "scripts" / "tools.py").write_text(
            '@tool\ndef double(n: int) -> dict:\n    """Double an integer."""\n    return {"value": n * 2}\n',
            encoding="utf-8",
        )

        # Notice: ONLY ONE Prompt_Builder (`pb`) in the entire ReAct graph!
        flow = {
            "version": "1.0.0",
            "nodes": [
                {"id": "trigger", "type": "Trigger", "label": "Start", "config": {}},
                {"id": "pb", "type": "Prompt_Builder", "label": "Unified Prompt", "config": {"history": "chat_history"}},
                {
                    "id": "llm",
                    "type": "LLM_Task",
                    "label": "LLM",
                    "config": {
                        "provider": "openai",
                        "model": "gpt-4o-mini",
                        "tools": "agrc://scripts/tools.py",
                    },
                },
                {
                    "id": "router",
                    "type": "Router",
                    "label": "Route",
                    "config": {
                        "conditions": [{"ref": "input", "operator": "matchRegex", "value": "^tool_calls$", "output": "tool"}],
                        "default": "done",
                    },
                },
                {
                    "id": "exec_tools",
                    "type": "Script_Node",
                    "label": "Tools",
                    "config": {"script": "agrc://scripts/tools.py", "script_trust_level": "trusted"},
                },
                {"id": "out", "type": "Log", "label": "Output", "config": {}},
            ],
            "edges": [
                {"source": "trigger", "sourcePort": "payload", "target": "pb", "targetPort": "user"},
                {"source": "pb", "sourcePort": "messages", "target": "llm", "targetPort": "messages"},
                {"source": "llm", "sourcePort": "response.finish_reason", "target": "router", "targetPort": "input"},
                {"source": "router", "sourcePort": "tool", "target": "exec_tools", "targetPort": ""},
                {"source": "llm", "sourcePort": "response.tool_calls", "target": "exec_tools", "targetPort": "input"},
                {"source": "llm", "sourcePort": "message", "target": "pb", "targetPort": "assistant"},
                {"source": "exec_tools", "sourcePort": "result", "target": "pb", "targetPort": "tool_results"},
                {"source": "router", "sourcePort": "done", "target": "out", "targetPort": ""},
                {"source": "llm", "sourcePort": "response.content", "target": "out", "targetPort": "message"},
            ],
        }
        fp = bundle / "flow.json"
        fp.write_text(json.dumps(flow, indent=2), encoding="utf-8")

        captured = []

        class _FakeComp:
            async def create(self, **kwargs):
                captured.append(list(kwargs.get("messages", [])))
                if len(captured) == 1:
                    tc = SimpleNamespace(
                        id="call_dbl_1",
                        type="function",
                        function=SimpleNamespace(name="double", arguments='{"n": 21}'),
                    )
                    return SimpleNamespace(
                        choices=[SimpleNamespace(message=SimpleNamespace(content="", tool_calls=[tc]), finish_reason="tool_calls")],
                        usage=SimpleNamespace(prompt_tokens=10, completion_tokens=5, total_tokens=15),
                        model="gpt-4o-mini",
                    )
                return SimpleNamespace(
                    choices=[SimpleNamespace(message=SimpleNamespace(content="Final: 42", tool_calls=None), finish_reason="stop")],
                    usage=SimpleNamespace(prompt_tokens=10, completion_tokens=5, total_tokens=15),
                    model="gpt-4o-mini",
                )

        async def _run():
            engine = ExecutionEngine()
            engine.register_default_operators()
            engine.load_protocol(fp)
            with patch(
                "agenarc.operators.llm.LLM_Task_Operator._get_client",
                return_value=SimpleNamespace(chat=SimpleNamespace(completions=_FakeComp())),
            ), patch.dict("os.environ", {"OPENAI_API_KEY": "sk-test"}):
                return await engine.execute(initial_inputs={"payload": "Double 21"})

        res = asyncio.run(_run())
        assert res.status == "success", res.error
        assert len(captured) == 2
        # Turn 2 received [user, assistant(tool_calls), tool(42)] — no duplicate user, no alternation error!
        roles = [m["role"] for m in captured[1]]
        assert roles == ["user", "assistant", "tool"], captured[1]
        assert captured[1][2]["content"] == '{"value": 42}'
        assert res.node_results["out"].outputs["message"] == "Final: 42"
