"""Unit & integration tests for the unified Tool & Script contract."""

import asyncio
import json
from pathlib import Path
from unittest.mock import AsyncMock, patch

from agenarc.engine.executor import ExecutionEngine
from agenarc.engine.state import ExecutionContext, StateManager
from agenarc.operators.builtin import Script_Node_Operator
from agenarc.operators.prompt_builder import Prompt_Builder_Operator
from agenarc.operators.tool_schema import extract_tool_schemas_from_python, resolve_tool_schemas


SAMPLE_TOOLS_PY = '''
from typing import Literal, Optional

def _private_helper(x: str) -> str:
    return x.strip()

def ignored_public_helper(x: int) -> int:
    return x + 1

@tool
def run_pwsh(command: str, timeout: int = 15, shell: Literal["pwsh", "powershell"] = "pwsh") -> dict:
    """
    Execute a PowerShell command on the local host.

    Args:
        command: The PowerShell command string to execute.
        timeout: Maximum execution time in seconds.
        shell: PowerShell binary to invoke.
    """
    return {"stdout": f"[{shell}:{timeout}] {command}", "returncode": 0}

@tool("search_files", description="Search files matching a glob pattern")
async def find_files(pattern: str, tags: list[str] | None = None, metadata: Optional[dict] = None) -> list[str]:
    """
    :param pattern: Glob pattern to match.
    :param tags: Optional list of tags to filter by.
    """
    return [f"{pattern}:{len(tags or [])}"]
'''


class TestPythonAstToolSchemaExtraction:
    def test_extract_decorated_tools_with_docstrings_and_types(self):
        schemas = extract_tool_schemas_from_python(SAMPLE_TOOLS_PY)
        names = [s["function"]["name"] for s in schemas]
        # Only @tool-decorated functions are exported when @tool is present
        assert names == ["run_pwsh", "search_files"]

        pwsh_fn = schemas[0]["function"]
        assert pwsh_fn["description"] == "Execute a PowerShell command on the local host."
        pwsh_params = pwsh_fn["parameters"]
        assert pwsh_params["required"] == ["command"]
        assert pwsh_params["properties"]["command"] == {
            "type": "string",
            "description": "The PowerShell command string to execute.",
        }
        assert pwsh_params["properties"]["timeout"] == {
            "type": "integer",
            "description": "Maximum execution time in seconds.",
            "default": 15,
        }
        assert pwsh_params["properties"]["shell"] == {
            "type": "string",
            "enum": ["pwsh", "powershell"],
            "description": "PowerShell binary to invoke.",
            "default": "pwsh",
        }

        search_fn = schemas[1]["function"]
        assert search_fn["description"] == "Search files matching a glob pattern"
        search_params = search_fn["parameters"]
        assert search_params["required"] == ["pattern"]
        assert search_params["properties"]["tags"] == {
            "type": "array",
            "items": {"type": "string"},
            "description": "Optional list of tags to filter by.",
        }
        assert search_params["properties"]["metadata"]["type"] == "object"

    def test_extract_fallback_public_functions_without_decorator(self):
        src = '''
def _secret():
    pass

def add(a: int, b: int = 2) -> int:
    """Add two integers."""
    return a + b
'''
        schemas = extract_tool_schemas_from_python(src)
        assert len(schemas) == 1
        fn = schemas[0]["function"]
        assert fn["name"] == "add"
        assert fn["description"] == "Add two integers."
        assert fn["parameters"]["required"] == ["a"]
        assert fn["parameters"]["properties"]["b"]["default"] == 2

    def test_resolve_tool_schemas_accepts_python_source_string_and_list(self):
        schemas_str = resolve_tool_schemas(SAMPLE_TOOLS_PY)
        assert [s["function"]["name"] for s in schemas_str] == ["run_pwsh", "search_files"]

        schemas_list = resolve_tool_schemas(
            [
                SAMPLE_TOOLS_PY,
                {"name": "ping", "description": "Ping", "parameters": {"type": "object", "properties": {}}},
            ]
        )
        assert [s["function"]["name"] for s in schemas_list] == ["run_pwsh", "search_files", "ping"]


class TestUnifiedScriptNodeContract:
    def test_unified_input_and_result_in_trusted_and_developer_modes(self):
        op = Script_Node_Operator()

        async def _run():
            for trust in ("trusted", "developer"):
                ctx = ExecutionContext(StateManager())
                ctx.set(
                    "_node_config",
                    {
                        "script": "items = input or []\nresult = [x * 2 for x in items]",
                        "script_trust_level": trust,
                    },
                )
                out = await op.execute({"input": [1, 2, 3]}, ctx)
                assert out["success"] is True, out
                assert out["result"] == [2, 4, 6]

                # Backward compatibility: _inputs and _result still work and _result wins if non-None
                ctx2 = ExecutionContext(StateManager())
                ctx2.set(
                    "_node_config",
                    {
                        "script": "result = 'ignored'\n_result = _inputs.get('input') + 10",
                        "script_trust_level": trust,
                    },
                )
                out2 = await op.execute({"input": 5}, ctx2)
                assert out2["success"] is True, out2
                assert out2["result"] == 15

        asyncio.run(_run())

    def test_tool_decorator_auto_dispatch_sync_async_and_errors(self):
        op = Script_Node_Operator()

        script = '''
@tool
def add(a: int, b: int) -> dict:
    return {"sum": a + b}

@tool("fail_tool")
async def broken(msg: str) -> str:
    raise RuntimeError(f"boom: {msg}")
'''

        async def _run():
            ctx = ExecutionContext(StateManager())
            ctx.set("_node_config", {"script": script, "script_trust_level": "trusted"})
            tool_calls = [
                {
                    "id": "call_1",
                    "type": "function",
                    "function": {"name": "add", "arguments": json.dumps({"a": 7, "b": 8})},
                },
                {
                    "id": "call_2",
                    "type": "function",
                    "function": {"name": "fail_tool", "arguments": {"msg": "bad"}},
                },
                {
                    "id": "call_3",
                    "type": "function",
                    "function": {"name": "missing_tool", "arguments": "{}"},
                },
            ]
            out = await op.execute({"input": tool_calls}, ctx)
            assert out["success"] is True, out
            results = out["result"]
            assert len(results) == 3
            assert results[0] == {
                "role": "tool",
                "tool_call_id": "call_1",
                "name": "add",
                "content": '{"sum": 15}',
            }
            assert results[1]["tool_call_id"] == "call_2"
            assert "boom: bad" in results[1]["content"]
            assert results[2]["tool_call_id"] == "call_3"
            assert "Unknown tool: missing_tool" in results[2]["content"]

            # Verify direct wiring into Prompt_Builder.tool_results (turn 1: user, turn 2: assistant + tool_results)
            pb = Prompt_Builder_Operator()
            pb_ctx = ExecutionContext(StateManager())
            await pb.execute({"user": "Compute 7 + 8"}, pb_ctx)
            pb_out = await pb.execute(
                {
                    "assistant": {"role": "assistant", "content": "", "tool_calls": tool_calls},
                    "tool_results": results,
                },
                pb_ctx,
            )
            tool_msgs = [m for m in pb_out["messages"] if m.get("role") == "tool"]
            assert len(tool_msgs) == 3
            assert tool_msgs[0]["tool_call_id"] == "call_1"

        asyncio.run(_run())

    def test_explicit_result_overrides_tool_auto_dispatch_and_imported_tool(self):
        op = Script_Node_Operator()

        async def _run():
            # Explicit result=[] suppresses auto-dispatch
            ctx = ExecutionContext(StateManager())
            ctx.set(
                "_node_config",
                {
                    "script": "@tool\ndef ping() -> str:\n    return 'pong'\nresult = 'manual'",
                    "script_trust_level": "trusted",
                },
            )
            out = await op.execute({"input": [{"id": "c1", "function": {"name": "ping", "arguments": "{}"}}]}, ctx)
            assert out["success"] is True
            assert out["result"] == "manual"

            # Explicit `from agenarc.operators.tool_schema import tool` in developer mode
            ctx_dev = ExecutionContext(StateManager())
            ctx_dev.set(
                "_node_config",
                {
                    "script": (
                        "from agenarc.operators.tool_schema import tool\n"
                        "@tool('greet')\n"
                        "def hello(who: str) -> str:\n"
                        "    return f'hi {who}'\n"
                    ),
                    "script_trust_level": "developer",
                },
            )
            out_dev = await op.execute(
                {"input": [{"id": "c2", "function": {"name": "greet", "arguments": '{"who": "AgenArc"}'}}]},
                ctx_dev,
            )
            assert out_dev["success"] is True, out_dev
            assert out_dev["result"] == [
                {"role": "tool", "tool_call_id": "c2", "name": "greet", "content": "hi AgenArc"}
            ]

        asyncio.run(_run())


class TestEndToEndSingleFileToolReAct:
    def test_single_python_file_shared_by_llm_tools_and_script_node(self, tmp_path: Path):
        """A single `scripts/tools.py` file drives both LLM_Task.tools and Script_Node.script."""
        bundle = tmp_path / "demo.agrc"
        (bundle / "scripts").mkdir(parents=True)
        (bundle / "manifest.json").write_text(
            json.dumps(
                {
                    "name": "demo",
                    "version": "1.0.0",
                    "permissions": {
                        "vfs": {"read": ["scripts/*"], "write": []},
                        "autonomy_level": 2,
                    },
                }
            ),
            encoding="utf-8",
        )
        (bundle / "scripts" / "tools.py").write_text(
            '''@tool
def multiply(x: int, y: int) -> dict:
    """
    Multiply two integers.

    Args:
        x: Left operand.
        y: Right operand.
    """
    return {"product": x * y}
''',
            encoding="utf-8",
        )

        flow = {
            "version": "1.0.0",
            "nodes": [
                {"id": "trigger", "type": "Trigger", "label": "Trigger", "config": {"payload": "Compute 6 * 7"}},
                {"id": "pb_user", "type": "Prompt_Builder", "label": "User Prompt", "config": {"history": "chat_history"}},
                {
                    "id": "llm",
                    "type": "LLM_Task",
                    "label": "LLM",
                    "config": {
                        "provider": "openai",
                        "model": "gpt-4o-mini",
                        "system_prompt": "Use multiply tool.",
                        "tools": "agrc://scripts/tools.py",
                    },
                },
                {
                    "id": "router",
                    "type": "Router",
                    "label": "Router",
                    "config": {
                        "max_iterations": 10,
                        "conditions": [{"ref": "input", "operator": "matchRegex", "value": "^tool_calls$", "output": "tool"}],
                        "default": "done",
                    },
                },
                {
                    "id": "exec_tools",
                    "type": "Script_Node",
                    "label": "Exec Tools",
                    "config": {
                        "script": "agrc://scripts/tools.py",
                        "script_trust_level": "trusted",
                    },
                },
                {"id": "pb_tool", "type": "Prompt_Builder", "label": "Tool Prompt", "config": {"history": "chat_history"}},
                {"id": "out", "type": "Log", "label": "Output", "config": {"level": "INFO"}},
            ],
            "edges": [
                {"source": "trigger", "sourcePort": "payload", "target": "pb_user", "targetPort": "user"},
                {"source": "pb_user", "sourcePort": "messages", "target": "llm", "targetPort": "messages"},
                {"source": "llm", "sourcePort": "response.finish_reason", "target": "router", "targetPort": "input"},
                {"source": "router", "sourcePort": "tool", "target": "exec_tools", "targetPort": ""},
                {"source": "llm", "sourcePort": "response.tool_calls", "target": "exec_tools", "targetPort": "input"},
                {"source": "llm", "sourcePort": "message", "target": "pb_tool", "targetPort": "assistant"},
                {"source": "exec_tools", "sourcePort": "result", "target": "pb_tool", "targetPort": "tool_results"},
                {"source": "pb_tool", "sourcePort": "messages", "target": "llm", "targetPort": "messages"},
                {"source": "router", "sourcePort": "done", "target": "out", "targetPort": ""},
                {"source": "llm", "sourcePort": "response.content", "target": "out", "targetPort": "message"},
            ],
        }
        flow_path = bundle / "flow.json"
        flow_path.write_text(json.dumps(flow, indent=2), encoding="utf-8")

        captured_calls = []

        from types import SimpleNamespace

        class _FakeCompletions:
            async def create(self, **kwargs):
                captured_calls.append({"messages": list(kwargs.get("messages", [])), "tools": kwargs.get("tools")})
                if len(captured_calls) == 1:
                    tc = SimpleNamespace(
                        id="call_mul_1",
                        type="function",
                        function=SimpleNamespace(name="multiply", arguments='{"x": 6, "y": 7}'),
                    )
                    msg = SimpleNamespace(content="", tool_calls=[tc])
                    choice = SimpleNamespace(message=msg, finish_reason="tool_calls")
                else:
                    msg = SimpleNamespace(content="The answer is 42.", tool_calls=None)
                    choice = SimpleNamespace(message=msg, finish_reason="stop")
                usage = SimpleNamespace(prompt_tokens=10, completion_tokens=5, total_tokens=15)
                return SimpleNamespace(choices=[choice], usage=usage, model=kwargs.get("model", "gpt-4o-mini"))

        fake_client = SimpleNamespace(chat=SimpleNamespace(completions=_FakeCompletions()))

        async def _run():
            engine = ExecutionEngine()
            engine.register_default_operators()
            engine.load_protocol(flow_path)
            with patch(
                "agenarc.operators.llm.LLM_Task_Operator._get_client",
                return_value=fake_client,
            ), patch.dict("os.environ", {"OPENAI_API_KEY": "sk-test"}):
                result = await engine.execute(initial_inputs={"payload": "Compute 6 * 7"})
            return result

        result = asyncio.run(_run())
        assert result.status == "success", result.error
        assert len(captured_calls) == 2

        # 1. Verify LLM received auto-extracted schema from scripts/tools.py
        sent_tools = captured_calls[0]["tools"]
        assert sent_tools is not None and len(sent_tools) == 1
        assert sent_tools[0]["function"]["name"] == "multiply"
        assert sent_tools[0]["function"]["parameters"]["required"] == ["x", "y"]
        assert sent_tools[0]["function"]["parameters"]["properties"]["x"]["type"] == "integer"

        # 2. Verify second LLM turn received the auto-dispatched tool result
        second_msgs = captured_calls[1]["messages"]
        tool_msgs = [m for m in second_msgs if m.get("role") == "tool"]
        assert len(tool_msgs) == 1
        assert tool_msgs[0]["tool_call_id"] == "call_mul_1"
        assert tool_msgs[0]["content"] == '{"product": 42}'
