**English** | [中文示例说明](../docs/zh/agents.md#示例-agents)

# AgenArc Examples

Runnable sample `.agrc` Agent bundles:

| Agent | Description | Key Features |
|-------|-------------|--------------|
| **`my_first_agent.agrc`** | Minimal ReAct core | Thought → Action → Observation loop (`Trigger` + `Prompt_Builder` + `LLM_Task` + `Router` + `Tool_Executor`) |
| **`tool_agent.agrc`** | Explicit graph tool-call loop | `LLM_Task` (`tools` + `thinking`) + `Router` + `Tool_Executor` + `Prompt_Builder` loop |
| **`qq_bot_agent.agrc`** | QQ bot service | Event `Plugin` + `LLM_Task` (`serve` mode) |
| **`euchea.agrc`** | Hotkey PDF → C++ code helper | `Script_Node` + `LLM_Task` + embedded hotkey plugin (`serve` mode) |

## Quick Run

```bash
# Multi-turn chat (uses configured LLM provider)
agenarc run examples/my_first_agent.agrc --input '{"payload":"Hello"}'

# Interactive REPL
agenarc shell examples/my_first_agent.agrc
```

## Service Mode Examples (`serve`)

Agents driven by external event plugins run via `agenarc serve`:

```bash
# QQ bot (requires NapCat WebSocket server)
agenarc serve examples/qq_bot_agent.agrc

# euchea — global Alt+A hotkey listener
pip install -r examples/euchea.agrc/requirements.txt
agenarc serve examples/euchea.agrc
```

## Documentation

- [English Agent Development Guide](../docs/en/agents.md)
- [中文 Agent 开发完全指南](../docs/zh/agents.md)
