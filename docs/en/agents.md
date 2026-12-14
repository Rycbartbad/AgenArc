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
| `examples/pi.agrc` | Full ReAct coding agent (`Pi`) | 7 `@tool`s, session `Storage`, `Message_Filter`, `SubGraph` auto-compaction (`sub/compact.agrc`) & `Display` v1.0 |
| `examples/qq_bot_agent.agrc` | Modern QQ bot service | Event `Plugin` + session `Storage` + `Message_Filter` + `LLM_Task` + `Display` v1.0 (`serve` mode) |
| `examples/euchea.agrc` | Hotkey PDF → C++ code workflow | Embedded hotkey `Plugin` + VFS `Script_Node` + `LLM_Task` + `Display` v1.0 (`serve` mode) |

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

## 4. `manifest.json` Reference (v1.0)

`manifest.json` uses a single canonical v1.0 schema parsed and validated by `agenarc.protocol.manifest.load_manifest()`, separating metadata, VFS path permissions, security policy, resource limits, and runtime options:

```json
{
  "manifest_version": "1.0",
  "name": "my_agent",
  "version": "1.0.0",
  "entry": "flow.json",
  "description": "Assistant agent",
  "author": "Your Name",

  "permissions": {
    "prompts": "r--",
    "scripts": "rw-",
    "assets": "r--"
  },

  "security": {
    "autonomy_level": "level_1",
    "immutable_paths": ["agrc://prompts/system.pt"]
  },

  "limits": {
    "gas_budget": 1000,
    "max_memory_mb": 128
  },

  "runtime": {
    "hot_reload": false,
    "large_object_keys": []
  }
}
```

### Key Fields

| Field | Default | Description |
|-------|---------|-------------|
| `manifest_version` | `"1.0"` | Manifest schema version (`"1.0"`). |
| `name`, `version`, `entry`, `description`, `author` | — | Bundle metadata (`entry` defaults to `"flow.json"`). |
| `permissions.<dir>` | `"---"` (denied) | Pure POSIX-style `rwx` map (`^[r-][w-][x-]$`). Subdirectories inherit parent permissions. |
| `security.autonomy_level` | `"level_1"` | `level_0` (zero VFS knowledge), `level_1` (supervised), `level_2` (autonomous), `level_3` (self-evolving). |
| `security.immutable_paths` | `[]` | List of `agrc://` paths blocked from modification/deletion by `Asset_Writer`. |
| `limits.gas_budget` | `1000` | Positive integer operation budget for `ASTEvaluator` expression evaluation. |
| `limits.max_memory_mb` | `128` | Positive integer memory limit (MB) enforced by `SafeContext`. |
| `runtime.hot_reload` | `false` | Enable hot reload for bundle assets/scripts. |
| `runtime.large_object_keys` | `[]` | State keys treated with Copy-on-Write caching in `StateManager`. |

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
- **`output_to_context`**: shorthand in `node.config` automatically expanded at load time into a downstream `Context` (`mode="write", scope="global"`) node.

---

## 6. Built-in Node Types

| Type | Purpose | Key Config | Inputs → Outputs |
|------|---------|-----------|------------------|
| `Trigger` | Entry point normalizing manual/event payload | — | — → `payload`, `meta` (`meta.source`, `.user_id`, `.group_id`, `.message`, `.message_type`, `.raw`, `.timestamp`, `.token`) |
| `LLM_Task` | LLM inference with provider fallback, streaming, tool calling & thinking | `providers`, `model`, `temperature`, `max_tokens`, `thinking`, `thinking_effort`, `thinking_budget`, `tools` (accepts `agrc://scripts/*.py` via static AST extraction, JSON, `plugin:*`), `tool_choice`, `system_prompt`, `stream`, `raise_on_error` | `messages`, `tools` → `message`, `response`, `error` (`message` destructures to `.content`, `.reasoning`, `.tool_calls`; `response.finish_reason` drives `Router` `matchRegex`) |
| `Prompt_Builder` | Session-scoped multi-turn & tool history (supports single-node ReAct re-entry via port freshness) | `history`, `max_history` (`0` = unlimited) | `user`, `assistant`, `tool_results` → `messages` |
| `Router` | Conditional branching & feedback loops (unlimited by default) | `conditions`, `default`, `max_iterations` (`0` = unlimited), `on_max_iterations` (`fallback` \| `error`) | `input` → dynamic output ports (unselected exclusive branches are `SKIPPED`) |
| `Join` | Synchronize parallel branches | `strategy` (`merge` \| `first` \| `last` \| `concat`) | dynamic incoming → `output` |
| `Script_Node` | Inline/VFS Python execution with unified `input`/`result` and `@tool` auto-dispatch | `script` (inline or `agrc://scripts/*.py`), `timeout`, `script_trust_level` (`locked` \| `trusted` [default] \| `developer`) | `input` → `result`, `success`, `error` |
| `Storage` | Transactional & persistent KV storage | `mode` (`read` \| `write` \| `delete`), `transactional`, `checkpoint` | `key`, `value` → `value`, `success` |
| `String_Op` | Zero-code string manipulation (`trim`, `replace`, regex, `split`/`join`, `template`, `slice`, JSON) | `operation`, `pattern`, `replacement`, `separator`, `template`, `prefix`, `suffix`, `regex`, `ignore_case`, `start`, `end`, `max_length`, `group` | `text`, `extra` → `result`, `matched`, `length` |
| `Context` | Unified in-memory `ctx` operations (symmetric with `Storage`, dot/index paths) | `mode` (`read`/`write`/`append`/`extend`/`merge`/`inc`/`slice`/`delete`/`list`/`clear`), `scope` (`session`/`run`/`global`), `key`, `start`, `end` | `key, value, default` → `value, success` |
| `Log` | Log and pass through values | — | `message`, `data` → `message`, `data` |
| `Display` | Unified v1.0 UI rendering sink (`steps`-only `DisplayEnvelope`, custom Chat UI bridge) | `view` (`"chat"`), `mode` (`"replace"` \| `"overwrite"`), `sender`, `collect_errors` | `data`, `view`, `content`, `reasoning`, `tool_calls`, `tool_results`, `session_name`, `history`, `usage`, `attachments`, `sources`, `suggestions`, `error`, `meta` → `display`, `content` |
| `SubGraph` | Execute a nested `.agrc` bundle in an isolated `StateManager` | `bundle` (path or name under `sub/`) | auto-resolved from child `Trigger` → auto-resolved from child terminal nodes |
| `Asset_Reader` | Read bundle file via manifest-enforced VFS | — | `path`, `encoding` → `content`, `metadata`, `success` |
| `Asset_Writer` | Create, update, or delete bundle files via VFS | — | `path`, `content`, `operation`, `encoding` → `success`, `path`, `error` |
| `Runtime_Reload` | Reload plugins or scan updated scripts | — | `target` (`plugins` \| `scripts` \| `both`) → `success`, `reloaded_scripts`, `error` |
| `Plugin` | Invoke external/custom plugin operator or event source | `plugin`, `function` | defined in `agenarc.json` |

### Unified `Script_Node` & `@tool` Contract

- **Single-file tools**: Point both `LLM_Task.config.tools` and `Script_Node.config.script` to the same `agrc://scripts/tools.py`. `LLM_Task` statically extracts OpenAI schemas from `@tool`-decorated functions (type hints, `Literal` enums, defaults, Google/Sphinx docstrings) without executing code; `Script_Node` auto-dispatches incoming `tool_calls` (sync or `async def`) into `[{"role": "tool", "tool_call_id", "name", "content"}]` ready for `Prompt_Builder.tool_results`.
- **Unified variables**: Expression and statement modes both expose `input`, `inputs` / `_inputs`, `result` / `_result`, `context` / `_ctx`, and `tool`. Explicit `_result` / `result` assignment overrides `@tool` auto-dispatch.
- **Trust levels (`script_trust_level`)**:
  - `locked`: Expressions only via `ASTEvaluator` (gas & memory bounded).
  - `trusted` (**default**): Safe statements + `@tool` with AST pre-check (no `import` or dunder escapes), restricted builtins, and `_SafeScriptContextProxy`.
  - `developer`: Full local Python runtime with imports and OS access (must be explicitly configured).

### Loops, Layered State & Operator Schema SSOT

- **Unlimited loops & graceful exit**: `Router.config.max_iterations` defaults to `0` (unlimited). When an explicit positive `max_iterations > 0` is set, `on_max_iterations` defaults to `"fallback"` (sets `run` state `_loop_exhausted = True` and exits via `default`) or `"error"` (raises `RuntimeError`). Current iteration is exposed via `context.iteration` / `_ctx.iteration`.
- **Layered state scopes**: `ExecutionContext` provides `session` (`get_session` / `set_session`, isolated per `session_id` across `execute()` calls) and `run` (`get_run` / `set_run`, cleared on every `execute()`), alongside backward-compatible global `get` / `set`.
- **Single-`Prompt_Builder` ReAct**: Because the engine tracks per-node `_last_exec_seq` and per-port `_input_seqs`, a single `Prompt_Builder` node can be re-entered inside a ReAct loop (ignoring stale `trigger.payload` while appending fresh `assistant` + `tool_results`).
- **Operator Schema SSOT (`GET /api/operators`)**: Custom `IOperator` subclasses registered in `OperatorRegistry` can override `get_ui_metadata()`, `get_config_schema()`, and `get_port_subfields()`, automatically populating Web Studio without editing frontend JS.
- **Session Discovery & History Display Contract**:
  - `GET /api/sessions` performs a **read-only** directory scan of `<memory_root>/<agent_id>/sessions/<session_id>/` and returns only `{id, name, updatedAt}` (where `name` is automatically persisted to `<session_id>/_session.json` whenever `Display` emits a non-empty `session_name`, or falls back to the first 20 chars of the user's first input). The backend **must not** read or infer `history` keys directly from `MemoryStore`.
  - **Mandatory Constraint — Retrieve `history` for Frontend Display via Empty Execution**: Conversation `history` is strictly owned by the flow and **may only be read by the flow**. When switching or restoring sessions, the frontend must trigger an empty execution targeting that `session_id` (with `dry_run=True`: every `LLM_Task` short-circuits immediately with `finish_reason="stop"` and `message=None`, `Prompt_Builder` ignores empty `user`, and `Storage` skips mutating writes) so the flow reads and delivers `history` to the frontend for `Display` rendering.

---

### Unified Display Protocol (v1.0) & Custom Chat UI

`Display` decouples flow outputs from any specific frontend Chat implementation by normalizing either a single unified `data` dict or fine-grained optional ports into a clean v1.0 `DisplayEnvelope` (no legacy top-level aliases, and no flat `reasoning`/`tool_calls`/`tool_results` duplicates — all per-turn reasoning and tool activity live chronologically in `message.steps`):

```json
{
  "schema_version": "1.0",
  "type": "display",
  "node_id": "display_15",
  "status": "ok",
  "view": "chat",
  "session": { "id": "s1", "name": "Session Title" },
  "message": {
    "role": "assistant",
    "sender": null,
    "content": "Final response text",
    "steps": [
      {
        "reasoning": "Turn 1 chain-of-thought",
        "tool_calls": [{ "id": "tc1", "name": "grep", "arguments": {} }],
        "tool_results": [{ "tool_call_id": "tc1", "name": "grep", "content": "..." }]
      }
    ],
    "attachments": [],
    "sources": [],
    "suggestions": [],
    "errors": [],
    "usage": null
  },
  "history": null,
  "data": null,
  "meta": {}
}
```

- **Customizing the Chat UI**: Web Studio exposes `window.AgenArcChat` and auto-discovers bundle UIs via `GET /api/chat-ui/config` (served strictly from `<bundle_root>/ui/` via `GET /api/bundle-ui/{subpath}`):
  1. **HTML iframe (`ui/chat.html` or `manifest.json` `"ui": { "chat": "ui/chat.html" }`)**: receives `postMessage` events (`agenarc:snapshot`, `agenarc:stream`, `agenarc:display`) and posts `agenarc:action` (`sendMessage`, `newSession`, `selectSession`, `renameSession`, `deleteSession`).
  2. **JS plugin (`ui/chat.js` or runtime script)**: registers a renderer with `window.AgenArcChat.registerRenderer(id, { mount, render, onStream, onDisplay, unmount })`.
- **Session APIs**: `POST /api/sessions/history` (dry-run empty execution), `POST /api/sessions/rename`, and `POST /api/sessions/delete`.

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
agenarc new my_agent.agrc --template react
agenarc init
agenarc models [provider] [--json]
agenarc my_agent.agrc -i "Hello" --mode async --verbose
agenarc my_agent.agrc --tui --mode async
agenarc my_agent.agrc --serve --mode async
agenarc my_agent.agrc --gui --host 127.0.0.1 --port 8765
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
    async with AgentRuntime.open("examples/pi.agrc", mode="async") as rt:
        rt.add_hook(PrintHook())
        result = await rt.run({"payload": "Hello!"})
        print(result.status, result.final_outputs)


asyncio.run(main())
```

---

## 10. Event Plugins (`serve` mode)

Place a `Plugin` node with no incoming data edges as a source node in `flow.json`. When running `agenarc <agent.agrc> --serve`, `AgentRuntime` automatically discovers, configures (from `plugins.<name>` in `config.yaml`), and starts the event source, routing incoming events with per-user/per-group session isolation.

See [Plugin System Guide](plugins.md) for implementing custom plugins.
