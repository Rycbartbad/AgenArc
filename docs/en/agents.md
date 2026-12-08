**English** | [简体中文](../zh/agents.md)

# AgenArc Agent Development Guide

This guide covers building, configuring, testing, and distributing `.agrc` Agent bundles in AgenArc.

---

## Table of Contents

1. [Example Agents](#1-example-agents)
2. [What is an `.agrc` Bundle](#2-what-is-an-agrc-bundle)
3. [Bundle Directory Layout](#3-bundle-directory-layout)
4. [`manifest.json` Reference](#4-manifestjson-reference)
5. [`flow.json` Protocol Reference](#5-flowjson-protocol-reference)
6. [Built-in Node Types](#6-built-in-node-types)
7. [Templates & Control Flow](#7-templates--control-flow)
8. [VFS (`agrc://`) & Permissions](#8-vfs-agrc--permissions)
9. [Running, Debugging & Python SDK](#9-running-debugging--python-sdk)
10. [Event Plugins (`serve` mode)](#10-event-plugins-serve-mode)

---

## 1. Example Agents

The `examples/` directory contains three ready-to-run bundles:

| Agent | Description | Highlights |
|-------|-------------|-----------|
| `examples/my_first_agent.agrc` | Minimal ReAct core | Thought → Action → Observation loop (`LLM_Task` + `Router` + `Tool_Executor` + `Prompt_Builder`) |
| `examples/qq_bot_agent.agrc` | QQ bot service | `Plugin` event source + `LLM_Task` (`serve` mode) |
| `examples/euchea.agrc` | Hotkey PDF → code workflow | `Script_Node` + `LLM_Task` + embedded plugin (`serve` mode) |

---

## 2. What is an `.agrc` Bundle

An `.agrc` bundle is a self-contained Agent package containing its directed graph (`flow.json`), manifest & sandbox permissions (`manifest.json`), prompt templates, custom scripts, nested SubGraphs, and embedded plugins.

- **Directory format** (for development): `my_agent.agrc/`
- **ZIP archive format** (for distribution): packed via `agenarc pack my_agent.agrc`

---

## 3. Bundle Directory Layout

```text
my_agent.agrc/
├── manifest.json          # Metadata, VFS rwx permissions, autonomy level, resource limits
├── flow.json              # Directed-graph workflow definition (nodes + edges)
├── prompts/               # Prompt templates referenced via agrc://prompts/...
│   └── system.pt
├── scripts/               # Python scripts
├── sub/                   # Embedded SubGraph .agrc bundles (auto-embedded on pack)
│   └── helper.agrc/
├── plugins/               # Embedded Python plugins (auto-discovered)
│   └── my_plugin/
│       ├── agenarc.json
│       └── plugin.py
└── assets/                # Static files or assets/plugins/ (C++ / External plugins)
```

---

## 4. `manifest.json` Reference

```json
{
  "name": "my_agent",
  "version": "1.0.0",
  "entry": "flow.json",
  "description": "Assistant agent",
  "permissions": {
    "prompts": "r--",
    "scripts": "rw-",
    "assets": "r--",
    "autonomy_level": "level_1",
    "gas_budget": 1000,
    "max_memory_mb": 128
  },
  "immutable_nodes": ["agrc://prompts/system.pt"],
  "hot_reload": true
}
```

### Key Fields

| Field | Default | Description |
|-------|---------|-------------|
| `permissions.<dir>` | `"---"` (denied) | POSIX-style `rwx` permission string (`"r--"`, `"rw-"`, `"rwx"`, `"---"`). Subdirectories inherit parent permissions. |
| `permissions.autonomy_level` | `"level_1"` | `level_0` (zero VFS knowledge), `level_1` (supervised), `level_2` (autonomous), `level_3` (self-evolving). |
| `permissions.gas_budget` | `1000` | Operation budget for `ASTEvaluator` expression evaluation. |
| `permissions.max_memory_mb` | `128` | Memory limit enforced by `SafeContext`. |
| `immutable_nodes` | `[]` | List of `agrc://` paths blocked from modification/deletion by `Asset_Writer`. |

---

## 5. `flow.json` Protocol Reference

```json
{
  "version": "1.0.0",
  "errorNode": "global_error_handler",
  "nodes": [
    {
      "id": "trigger_1",
      "type": "Trigger",
      "label": "Start"
    },
    {
      "id": "llm_1",
      "type": "LLM_Task",
      "label": "Chat",
      "config": {
        "providers": ["deepseek", "openrouter"],
        "model": "deepseek-chat",
        "temperature": 0.7,
        "system_prompt": "agrc://prompts/system.pt",
        "output_to_context": {
          "last_reply": {"ref": "outputs.response"}
        }
      },
      "errorHandling": {
        "strategy": "retry",
        "maxRetries": 2,
        "fallbackNode": "fallback_log"
      }
    }
  ],
  "edges": [
    {
      "source": "trigger_1",
      "sourcePort": "payload",
      "target": "llm_1",
      "targetPort": "messages"
    }
  ]
}
```

- **Source nodes** are auto-detected (nodes with no incoming data edges).
- **Control-flow-only edges** omit `sourcePort`/`targetPort` (e.g., `pb_assistant -> trigger_1` to signal multi-turn session continuation).
- **Error Handling**: per-node `errorHandling.strategy` supports `abort` (default), `retry`, `fallback`, `skip`; unhandled failures route to top-level `errorNode` if configured.
- **`output_to_context`**: shorthand in `node.config` automatically expanded at load time into a downstream `Context_Set` node.

---

## 6. Built-in Node Types

| Type | Purpose | Key Config | Inputs → Outputs |
|------|---------|-----------|------------------|
| `Trigger` | Entry point normalizing manual/event payload | — | — → `payload`, `meta` (`meta.source`, `.user_id`, `.group_id`, `.message`, `.message_type`, `.raw`, `.timestamp`, `.token`) |
| `LLM_Task` | LLM inference with provider fallback, streaming, tool calling & thinking | `providers`, `model`, `temperature`, `max_tokens`, `thinking`, `thinking_effort`, `thinking_budget`, `tools`, `tool_choice`, `system_prompt`, `stream`, `raise_on_error` | `messages`, `tools` → `message`, `response`, `error` (`message` destructures to `.content`, `.reasoning`, `.tool_calls`, `.has_tool_calls`) |
| `Tool_Executor` | Execute LLM `tool_calls` against plugins, builtins, or scripts | `tools`, `allow_plugins`, `parallel`, `raise_on_error` | `tool_calls` → `tool_messages`, `results`, `success`, `error` |
| `Prompt_Builder` | Multi-turn conversation & tool history (alternating role guard) | `history`, `max_history` | `user`, `assistant`, `tool_results` → `messages` |
| `Router` | Conditional branching & feedback loops | `conditions` (`eq`, `ne`, `gt`, `gte`, `lt`, `lte`, `contains`, `startsWith`, `endsWith`, `in`, `notIn`, `exists`, `notExists`, `matchRegex`, `notMatchRegex`, `and`/`or`/`not`), `default`, `max_iterations` | `input` → dynamic output ports (unselected exclusive branches are `SKIPPED`) |
| `Join` | Synchronize parallel branches | `strategy` (`merge` \| `first` \| `last` \| `concat`) | dynamic incoming → `output` |
| `Script_Node` | Inline Python expression or statement execution | `script`, `timeout`, `script_trust_level` (`locked` \| `trusted` [default] \| `developer`) | `input` → `result`, `success`, `error` |
| `Memory_I/O` | Transactional & persistent KV storage | `mode` (`read` \| `write` \| `delete`), `transactional`, `checkpoint` | `key`, `value` → `value`, `success` |
| `Context_Set` | Write global execution context key | `_context_key` | `key`, `value` → `success` |
| `Context_Get` | Read global execution context key | — | `key`, `default` → `value` |
| `Log` | Log and pass through values | — | `message`, `data` → `message`, `data` |
| `SubGraph` | Execute a nested `.agrc` bundle in an isolated `StateManager` | `bundle` (path or name under `sub/`) | auto-resolved from child `Trigger` → auto-resolved from child terminal nodes |
| `Asset_Reader` | Read bundle file via manifest-enforced VFS | — | `path`, `encoding` → `content`, `metadata`, `success` |
| `Asset_Writer` | Create, update, or delete bundle files via VFS | — | `path`, `content`, `operation`, `encoding` → `success`, `path`, `error` |
| `Runtime_Reload` | Reload plugins or scan updated scripts | — | `target` (`plugins` \| `scripts` \| `both`) → `success`, `reloaded_scripts`, `error` |
| `Plugin` | Invoke external/custom plugin operator or event source | `plugin`, `function` | defined in `agenarc.json` |

### `Script_Node` Trust Levels

- `locked`: Expressions only via `ASTEvaluator` (gas & memory bounded, dangerous dunders/attributes blocked).
- `trusted` (**default**): Safe statements with AST pre-check (no `import` or dunder escapes), restricted builtins, `_SafeScriptContextProxy`, and execution timeout.
- `developer`: Full unrestricted Python access (must be explicitly configured).

---

## 7. Templates & Control Flow

Strings in node inputs and `config` support runtime `agrc://` loading and template resolution:

- **Variable interpolation**: `{{variable}}`, `{{user.name}}`
- **Conditionals (supports nesting)**: `{% if flag %}...{% else %}...{% endif %}`
- **Loops**: `{% for item in items %}{{ item }}{% endfor %}` (exposes `{{loop.iteration}}` and `{{loop.current_item}}`)

---

## 8. VFS (`agrc://`) & Permissions

- Paths like `agrc://prompts/system.pt` resolve strictly within the bundle root (`is_relative_to` traversal protection).
- Permissions in `manifest.json` (`rwx` per directory) are enforced by the engine (`_vfs_permissions`); nodes cannot override or escalate manifest permissions via node config.

---

## 9. Running, Debugging & Python SDK

### CLI Commands

```bash
agenarc run my_agent.agrc --input '{"payload": "Hello"}' --mode async --verbose
agenarc shell my_agent.agrc --mode async
agenarc serve my_agent.agrc --mode async
agenarc visualize my_agent.agrc --host 127.0.0.1 --port 8765
agenarc validate my_agent.agrc
agenarc info my_agent.agrc
agenarc pack my_agent.agrc/ my_agent.agrc
```

### Python SDK (`AgentRuntime`)

```python
import asyncio
from agenarc import AgentRuntime, ExecutionHook


class PrintHook(ExecutionHook):
    def on_node_complete(self, node_id: str, execution_id: str, outputs: dict) -> None:
        print(f"[{node_id}] -> {outputs}")


async def main() -> None:
    async with AgentRuntime.open("examples/my_first_agent.agrc", mode="async") as rt:
        rt.add_hook(PrintHook())
        result = await rt.run({"payload": "Hello!"})
        print(result.status, result.final_outputs)


asyncio.run(main())
```

---

## 10. Event Plugins (`serve` mode)

Place a `Plugin` node with no incoming data edges as a source node in `flow.json`. When running `agenarc serve`, `AgentRuntime` automatically discovers, configures (from `plugins.<name>` in `config.yaml`), and starts the event source, routing incoming events with per-user/per-group session isolation.

See [Plugin System Guide](plugins.md) for implementing custom plugins.
