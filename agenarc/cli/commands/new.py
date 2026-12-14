"""
Command: new — One-click .agrc agent bundle template generator.

Generates a ready-to-run .agrc bundle directory (and optionally packs it into a
.agrc archive) with manifest.json, flow.json, prompts/system.pt, and optional
tools_schema.json.
"""

import json
from pathlib import Path
from typing import Any

from agenarc.cli.commands import pack_bundle, print_error, print_success

TEMPLATES = ("minimal", "react")


def _minimal_flow() -> dict[str, Any]:
    """Minimal chat agent template: Trigger -> Prompt_Builder -> LLM_Task -> Log."""
    return {
        "version": "1.0.0",
        "nodes": [
            {
                "id": "trigger_1",
                "type": "Trigger",
                "label": "Trigger",
                "config": {},
            },
            {
                "id": "pb_user",
                "type": "Prompt_Builder",
                "label": "Prompt Builder",
                "config": {
                    "history": "chat_history",
                },
            },
            {
                "id": "llm_1",
                "type": "LLM_Task",
                "label": "LLM Task",
                "config": {
                    "provider": "deepseek",
                    "model": "deepseek-chat",
                    "temperature": 0.7,
                    "thinking": "auto",
                    "thinking_effort": "medium",
                    "system_prompt": "agrc://prompts/system.pt",
                },
            },
            {
                "id": "pb_assistant",
                "type": "Prompt_Builder",
                "label": "Save Reply",
                "config": {
                    "history": "chat_history",
                },
            },
            {
                "id": "log_1",
                "type": "Log",
                "label": "Output",
                "config": {},
            },
        ],
        "edges": [
            {"source": "trigger_1", "sourcePort": "payload", "target": "pb_user", "targetPort": "user"},
            {"source": "pb_user", "sourcePort": "messages", "target": "llm_1", "targetPort": "messages"},
            {"source": "llm_1", "sourcePort": "message", "target": "pb_assistant", "targetPort": "assistant"},
            {"source": "pb_assistant", "sourcePort": "", "target": "log_1", "targetPort": ""},
            {"source": "llm_1", "sourcePort": "message.content", "target": "log_1", "targetPort": "message"},
            {"source": "pb_assistant", "sourcePort": "", "target": "trigger_1", "targetPort": ""},
        ],
    }


def _react_tools_schema() -> list[dict[str, Any]]:
    """Starter OpenAI-compatible function tool schema for ReAct template."""
    return [
        {
            "type": "function",
            "function": {
                "name": "calculate",
                "description": "Evaluate basic arithmetic (add, sub, mul, div) on two numbers",
                "parameters": {
                    "type": "object",
                    "properties": {
                        "a": {"type": "number", "description": "First operand"},
                        "b": {"type": "number", "description": "Second operand"},
                        "op": {
                            "type": "string",
                            "enum": ["add", "sub", "mul", "div"],
                            "description": "Arithmetic operation",
                        },
                    },
                    "required": ["a", "b", "op"],
                },
            },
        }
    ]


def _react_flow() -> dict[str, Any]:
    """ReAct tool-calling loop template using Router(finish_reason) + Script_Node."""
    tool_script = (
        "calls = _inputs.get('input') or []\n"
        "messages = []\n"
        "for call in calls:\n"
        "    fn = call.get('function') or {}\n"
        "    name = fn.get('name') or ''\n"
        "    raw_args = fn.get('arguments') or '{}'\n"
        "    args = json.loads(raw_args) if isinstance(raw_args, str) else (raw_args or {})\n"
        "    if name == 'calculate':\n"
        "        a = float(args.get('a', 0))\n"
        "        b = float(args.get('b', 0))\n"
        "        op = args.get('op', 'add')\n"
        "        if op == 'add':\n"
        "            value = a + b\n"
        "        elif op == 'sub':\n"
        "            value = a - b\n"
        "        elif op == 'mul':\n"
        "            value = a * b\n"
        "        elif op == 'div':\n"
        "            value = (a / b) if b != 0 else 'division by zero'\n"
        "        else:\n"
        "            value = 'unsupported op: ' + str(op)\n"
        "        content = str(value)\n"
        "    else:\n"
        "        content = 'Unknown tool: ' + str(name)\n"
        "    messages.append(\n"
        "        {'role': 'tool', 'tool_call_id': call.get('id') or 'call_0', 'name': name, 'content': content}\n"
        "    )\n"
        "_result = messages"
    )
    return {
        "version": "1.0.0",
        "nodes": [
            {"id": "trigger_1", "type": "Trigger", "label": "Trigger", "config": {}},
            {
                "id": "pb_user",
                "type": "Prompt_Builder",
                "label": "User Input",
                "config": {"history": "react_history"},
            },
            {
                "id": "llm_1",
                "type": "LLM_Task",
                "label": "ReAct LLM",
                "config": {
                    "provider": "deepseek",
                    "model": "deepseek-chat",
                    "temperature": 0.3,
                    "thinking": "auto",
                    "thinking_effort": "medium",
                    "system_prompt": "agrc://prompts/system.pt",
                    "tools": "agrc://tools_schema.json",
                    "tool_choice": "auto",
                },
            },
            {
                "id": "router_react",
                "type": "Router",
                "label": "Route (finish_reason)",
                "config": {
                    "max_iterations": 10,
                    "conditions": [
                        {
                            "ref": "input",
                            "operator": "matchRegex",
                            "value": "^tool_calls$",
                            "output": "act",
                        }
                    ],
                    "default": "finish",
                },
            },
            {
                "id": "tool_call",
                "type": "Script_Node",
                "label": "Tool Script",
                "config": {
                    "script": tool_script,
                    "timeout": 30,
                    "script_trust_level": "trusted",
                },
            },
            {
                "id": "pb_tool",
                "type": "Prompt_Builder",
                "label": "Append Observation",
                "config": {"history": "react_history"},
            },
            {
                "id": "pb_assistant",
                "type": "Prompt_Builder",
                "label": "Save Reply",
                "config": {"history": "react_history"},
            },
            {"id": "log_1", "type": "Log", "label": "Output", "config": {}},
        ],
        "edges": [
            {"source": "trigger_1", "sourcePort": "payload", "target": "pb_user", "targetPort": "user"},
            {"source": "pb_user", "sourcePort": "messages", "target": "llm_1", "targetPort": "messages"},
            {
                "source": "llm_1",
                "sourcePort": "response.finish_reason",
                "target": "router_react",
                "targetPort": "input",
            },
            {"source": "router_react", "sourcePort": "act", "target": "tool_call", "targetPort": ""},
            {"source": "llm_1", "sourcePort": "message.tool_calls", "target": "tool_call", "targetPort": "input"},
            {"source": "llm_1", "sourcePort": "message", "target": "pb_tool", "targetPort": "assistant"},
            {"source": "tool_call", "sourcePort": "result", "target": "pb_tool", "targetPort": "tool_results"},
            {"source": "pb_tool", "sourcePort": "messages", "target": "llm_1", "targetPort": "messages"},
            {"source": "router_react", "sourcePort": "finish", "target": "pb_assistant", "targetPort": ""},
            {"source": "llm_1", "sourcePort": "message", "target": "pb_assistant", "targetPort": "assistant"},
            {"source": "pb_assistant", "sourcePort": "", "target": "log_1", "targetPort": ""},
            {"source": "llm_1", "sourcePort": "message.content", "target": "log_1", "targetPort": "message"},
            {"source": "pb_assistant", "sourcePort": "", "target": "trigger_1", "targetPort": ""},
        ],
    }


def create_agrc_template(
    target: Path | str,
    template: str = "minimal",
    description: str | None = None,
    force: bool = False,
) -> Path:
    """
    Generate a .agrc bundle directory from a built-in template.

    Args:
        target: Destination directory path (auto-appends '.agrc' if missing).
        template: Template name ('minimal' or 'react').
        description: Optional manifest description.
        force: Overwrite files if target directory already exists.

    Returns:
        Path to the created .agrc bundle directory.

    Raises:
        ValueError: If template name is unknown.
        FileExistsError: If target already exists and force is False.
    """
    if template not in TEMPLATES:
        raise ValueError(f"Unknown template '{template}'. Choose from: {', '.join(TEMPLATES)}")

    bundle_dir = Path(target)
    if bundle_dir.suffix != ".agrc":
        bundle_dir = Path(f"{bundle_dir}.agrc")

    if bundle_dir.exists() and not force:
        raise FileExistsError(f"Target already exists: {bundle_dir} (use --force to overwrite)")

    agent_name = bundle_dir.stem or "my_agent"
    default_desc = (
        "Minimal ReAct agent template (LLM_Task + Router + Script_Node)"
        if template == "react"
        else "Minimal AgenArc agent template"
    )
    manifest_permissions: dict[str, str] = {"prompts": "r--"}
    if template == "react":
        manifest_permissions["scripts"] = "r--"
    manifest: dict[str, Any] = {
        "manifest_version": "1.0",
        "name": agent_name,
        "version": "0.1.0",
        "entry": "flow.json",
        "description": description or default_desc,
        "permissions": manifest_permissions,
        "security": {
            "autonomy_level": "level_1",
        },
        "limits": {
            "gas_budget": 1000,
            "max_memory_mb": 128,
        },
        "runtime": {
            "hot_reload": False,
        },
    }

    flow = _react_flow() if template == "react" else _minimal_flow()
    system_prompt = (
        "You are a helpful ReAct agent. Call tools when external computation is needed, "
        "then return a concise final answer.\n"
        if template == "react"
        else "You are a helpful assistant.\n"
    )

    bundle_dir.mkdir(parents=True, exist_ok=True)
    (bundle_dir / "prompts").mkdir(exist_ok=True)

    (bundle_dir / "manifest.json").write_text(
        json.dumps(manifest, indent=2, ensure_ascii=False) + "\n", encoding="utf-8"
    )
    (bundle_dir / "flow.json").write_text(json.dumps(flow, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    (bundle_dir / "prompts" / "system.pt").write_text(system_prompt, encoding="utf-8")

    if template == "react":
        (bundle_dir / "tools_schema.json").write_text(
            json.dumps(_react_tools_schema(), indent=2, ensure_ascii=False) + "\n", encoding="utf-8"
        )

    return bundle_dir


def command_new(
    target: Path,
    template: str = "minimal",
    description: str | None = None,
    force: bool = False,
    pack: bool = False,
) -> int:
    """
    CLI entry point for `agenarc new`.

    Returns:
        Exit code (0 on success, 1 on error).
    """
    try:
        bundle_dir = create_agrc_template(target, template=template, description=description, force=force)
    except (ValueError, FileExistsError, OSError) as exc:
        print_error(str(exc))
        return 1

    if pack:
        import shutil
        import tempfile

        tmp_archive = Path(tempfile.mkdtemp(prefix="agenarc_pack_")) / bundle_dir.name
        try:
            pack_bundle(bundle_dir, tmp_archive, verbose=False)
            shutil.rmtree(bundle_dir)
            shutil.move(str(tmp_archive), str(bundle_dir))
        finally:
            shutil.rmtree(tmp_archive.parent, ignore_errors=True)
        print_success(f"Created packed .agrc template ({template}): {bundle_dir}")
    else:
        print_success(f"Created .agrc template ({template}): {bundle_dir}")

    print(f'  Run:       agenarc run {bundle_dir} --input \'{{"payload":"Hello"}}\'')
    print(f"  Visualize: agenarc visualize {bundle_dir}")
    return 0
