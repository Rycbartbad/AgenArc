# AgenArc

**English** | [简体中文](README.zh-CN.md)

<div align="center">

**Directed-Graph Agent Orchestration Engine**

[![PyPI - Version](https://img.shields.io/pypi/v/agenarc?color=blue)](https://pypi.org/project/agenarc/)
[![Python](https://img.shields.io/pypi/pyversions/agenarc)](https://pypi.org/project/agenarc/)
[![License](https://img.shields.io/github/license/Rycbartbad/AgenArc)](LICENSE)
[![Tests](https://img.shields.io/badge/tests-785%20passed-brightgreen)](https://github.com/Rycbartbad/AgenArc)

</div>

---

## Philosophy

> **"Mechanism and Strategy Separation"**

| Layer | Role |
|-------|------|
| **Kernel** | Ultra-stable scheduler — secure execution, resource validation, VFS sandbox |
| **Self-repair** | Built by users within the graph flow — evolve agents without touching the engine |
| **Asset boundary** | `agrc://` virtual protocol — files, scripts, and prompts live in isolated bundles |

---

## Architecture

```
╔══════════════════════════════════════════════════════════════════════════════════╗
║                AgenArc v0.7  ·  Layered Agent Graph Architecture                 ║
╠══════════════════════════════════════════════════════════════════════════════════╣
║                                                                                  ║
║  ┌──────────────────┐  ┌──────────────────────────┐  ┌────────────────────────┐  ║
║  │       CLI        │  │        Python SDK        │  │       Web Studio       │  ║
║  │ agrc run / info  │  │     AgentRuntime API     │  │  Graph · Trace · VFS   │  ║
║  └────────┬─────────┘  └────────────┬─────────────┘  └───────────┬────────────┘  ║
║           │                         │                            │               ║
║           ▼                         ▼                            ▼               ║
║  ┌────────────────────────────────────────────────────────────────────────────┐  ║
║  │                           ExecutionEngine Kernel                           │  ║
║  ├──────────────────────────┬────────────────────────┬────────────────────────┤  ║
║  │  Scheduler (Sync/Async)  │     Router & Loops     │      Fan-in Join       │  ║
║  ├──────────────────────────┼────────────────────────┼────────────────────────┤  ║
║  │    State & Checkpoint    │     ExecutionHook      │     Trace & Events     │  ║
║  └──────────────────────────┴────────────────────────┴────────────────────────┘  ║
║          │                   │                   │                   │           ║
║          ▼                   ▼                   ▼                   ▼           ║
║  ┌────────────────┐  ┌────────────────┐  ┌────────────────┐  ┌────────────────┐  ║
║  │    Protocol    │  │   Operators    │  │  VFS Sandbox   │  │ Plugin Runtime │  ║
║  │   DSL Schema   │  │  LLM · Script  │  │  agrc:// URI   │  │  ToolRegistry  │  ║
║  │   Templates    │  │  Tool · HTTP   │  │   rwx Quota    │  │   OpRegistry   │  ║
║  │   Conditions   │  │    SubGraph    │  │   Isolation    │  │  Entry Points  │  ║
║  └────────────────┘  └────────────────┘  └────────────────┘  └────────────────┘  ║
║                                                                                  ║
╚══════════════════════════════════════════════════════════════════════════════════╝
```

---

## Features

| Category | Highlights |
|----------|-----------|
| **Execution** | Linear & parallel & async modes, Router (conditional branching), Join (branch sync), CheckpointManager |
| **LLM** | Streaming responses, multi-provider fallback, structured error classification |
| **Scripting** | `Script_Node` with AST-safe evaluator (3 trust levels), gas & memory limits |
| **Packaging** | `.agrc` self-contained bundles — JSON protocol + prompts + scripts + plugins in one ZIP |
| **VFS** | `agrc://` virtual filesystem with `rwx` permissions, path-traversal protection |
| **Plugins** | Python / C++ / External loaders, hot-reload (file watching), event plugins |
| **Visualization** | Web IDE — graph editor, file tree editor, syntax highlighting, context panel, trace waterfall |
| **SubGraph** | Embed `.agrc` bundles as nodes — isolated context, auto port resolution, pack embedding |
| **CLI** | `run` / `shell` / `serve` / `validate` / `info` / `pack` / `visualize` / `init` |

## Node Types

| Node | Description | Input → Output |
|------|-------------|---------------|
| SubGraph | Embed and execute a nested `.agrc` bundle as a sub-graph with isolated context | auto-resolved from child bundle: trigger outputs → inputs, terminal node outputs → outputs |
| `Trigger` | Entry point normalizing input & metadata | — → `payload`, `meta` (destructurable: `meta.source`, `meta.user_id`, etc.) |
| `LLM_Task` | LLM inference (streaming, tool calling, thinking control) | `messages`, `tools` → `message`, `response`, `error` (destructurable: `message.content`, `.reasoning`, `.tool_calls`, `.has_tool_calls`) |
| `Tool_Executor` | Execute tool calls via plugins, builtins, or scripts | `tool_calls` → `tool_messages`, `results`, `success`, `error` |
| `Router` | Conditional branching (all matches execute in parallel) | `input` → dynamic output ports |
| `Join` | Synchronize parallel branches (merge / concat / first) | dynamic → `output` |
| `Memory_I/O` | Persistent key-value storage (transactional + checkpoint) | `key`, `value` → `value`, `success` |
| `Script_Node` | Inline Python with AST safety (3 trust levels) | arbitrary → `result` |
| `Prompt_Builder` | Multi-turn conversation & tool history management | `user`, `assistant`, `tool_results` → `messages` |
| `Log` | Log and pass-through | `message` → `message` |
| `Context_Set` | Set global context values | `key`, `value` → `success` |
| `Context_Get` | Read global context values | `key` → `value` |
| `Asset_Reader` | Read files from bundle via VFS | `path` → `content`, `success` |
| `Asset_Writer` | Write files with atomic operations | `path`, `content` → `success` |
| `Runtime_Reload` | Hot reload scripts and plugins at runtime | `target` → `success` |

---

## Quick Start

```bash
pip install agenarc
```

```bash
# Run a chat agent
agenarc run examples/my_first_agent.agrc --input '{"payload":"Hello!"}'

# Interactive REPL
agenarc shell examples/my_first_agent.agrc

# Background service with plugins
agenarc serve examples/euchea.agrc

# Web-based graph editor
agenarc visualize examples/my_first_agent.agrc
```

### Python SDK

```python
import asyncio
from agenarc import AgentRuntime

async def main():
    async with AgentRuntime.open("examples/my_first_agent.agrc") as rt:
        result = await rt.run({"payload": "Hello!"})
        print(result.status, result.final_outputs)

asyncio.run(main())
```

### Examples

| Agent | Description |
|-------|-------------|
| `my_first_agent.agrc` | Minimal ReAct agent core — Thought → Action → Observation loop with multi-turn memory |
| `qq_bot_agent.agrc` | QQ bot with event plugin (`serve` mode) |
| `euchea.agrc` | PDF → C++ code generation via Alt+A hotkey (`serve` mode) |

---

## .agrc Bundle

```
my_agent.agrc/
├── manifest.json          # Metadata, permissions, hot_reload
├── flow.json              # Graph definition (nodes + edges)
├── prompts/
│   └── system.pt          # {{template}} prompt files
├── scripts/
│   └── tool.py            # Custom scripts (optional)
├── sub/                    # Embedded SubGraph bundles (auto-packed)
│   └── translator.agrc/
│       ├── flow.json
│       └── prompts/
├── plugins/                # Embedded plugins (auto-discovered)
│   └── my_plugin/
│       ├── agenarc.json
│       └── plugin.py
└── assets/                 # Static assets (optional)
```

<details>
<summary><b>Example flow.json</b></summary>

```json
{
  "version": "1.0.0",
  "nodes": [
    { "id": "trigger_1", "type": "Trigger", "label": "Start" },
    {
      "id": "llm_1",
      "type": "LLM_Task",
      "label": "Chat",
      "config": {
        "model": "deepseek-chat",
        "system_prompt": "agrc://prompts/system.pt",
        "stream": true,
        "providers": ["deepseek", "openrouter"]
      }
    },
    { "id": "log_1", "type": "Log", "label": "Output" }
  ],
  "edges": [
    { "source": "trigger_1", "sourcePort": "payload", "target": "llm_1", "targetPort": "messages" },
    { "source": "llm_1", "sourcePort": "response", "target": "log_1", "targetPort": "message" }
  ]
}
```

</details>

---

## SubGraph

An `.agrc` bundle can be embedded as a node in another graph:

```json
{
  "id": "translator",
  "type": "SubGraph",
  "label": "Translator Agent",
  "config": { "bundle": "translator.agrc" }
}
```

SubGraph ports are automatically resolved from the child bundle:
- **Input ports** = Trigger node output ports of the child bundle
- **Output ports** = Terminal node (no outgoing data edges) output ports of the child bundle

### Bundle Embedding

SubGraphs stored under `sub/` are automatically embedded when running `agenarc pack`:

```text
my_agent.agrc/
├── flow.json              # References translator.agrc
└── sub/
    └── translator.agrc/   # Auto-embedded during pack
        ├── flow.json
        └── prompts/
```

### Context Isolation

Each SubGraph runs with an isolated `StateManager` so it never pollutes the parent graph context. Parent graphs pass values via edges or `config.inputs` and consume outputs via downstream edges.

---

## Configuration

```yaml
# ~/.agenarc/config.yaml

providers:
  deepseek:
    api_key: sk-your-key
    base_url: https://api.deepseek.com
    default_model: deepseek-chat
    temperature: 0.7

  openrouter:
    api_key: sk-your-key
    base_url: https://openrouter.ai/api/v1
    default_model: openrouter/free

agent:
  checkpoint_dir: ~/.agenarc
```

| Provider | base_url |
|----------|----------|
| DeepSeek | `https://api.deepseek.com` |
| OpenAI | `https://api.openai.com/v1` |
| OpenRouter | `https://openrouter.ai/api/v1` |
| Ollama | `http://localhost:11434/v1` |

Environment variables override config: `AGENARC_OPENAI_API_KEY`, `AGENARC_OPENAI_BASE_URL`, `AGENARC_OPENAI_MODEL`, `AGENARC_ANTHROPIC_API_KEY`, `AGENARC_ANTHROPIC_MODEL`, `AGENARC_CHECKPOINT_DIR`

---

## Development

```
agenarc/
├── protocol/           # JSON Schema + protocol loader
├── engine/             # Executor, state manager, AST evaluator
├── operators/          # 13 built-in operators
├── vfs/                # agrc:// virtual filesystem
├── plugins/            # Plugin loader (Python/C++/External)
├── graph/              # Graph data structures + traversal
├── visualization/      # Web IDE server + static frontend
└── cli/                # Command-line interface
```

```bash
# Install dev dependencies
pip install -e ".[dev]"

# Run tests
pytest tests/                          # All (742 passed)
pytest tests/ --cov=agenarc            # With coverage (~62%)
pytest tests/unit/test_builtin_operators.py -v  # Single file

# Lint & type check
ruff check agenarc/
ruff format --check agenarc/
mypy agenarc/
```

---

## Documentation

| Document | Description |
|----------|-------------|
| [Documentation Index (EN)](docs/en/README.md) | English documentation hub |
| [Agent Development Guide (EN)](docs/en/agents.md) | Creating `.agrc` agents, DSL, VFS, and SDK |
| [Plugin System Guide (EN)](docs/en/plugins.md) | Python / C++ / External plugin development |
| [中文文档索引 (ZH)](docs/zh/README.md) | 简体中文文档导航（含 [Agent 开发指南](docs/zh/agents.md) 与 [插件指南](docs/zh/plugins.md)） |
| [CHANGELOG.md](CHANGELOG.md) | Release history and change log |
| [CONTRIBUTING.md](CONTRIBUTING.md) | Development setup, PR process, commit style |

---

## License

MIT © [Rycbartbad](https://github.com/Rycbartbad)
