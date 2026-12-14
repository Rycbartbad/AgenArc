**English** | [中文示例说明](../docs/zh/agents.md)

# AgenArc Examples

Runnable sample `.agrc` Agent bundles:

| Agent | Description | Key Features |
|-------|-------------|--------------|
| **`pi.agrc`** | Full ReAct coding agent (`Pi`) | 20-node ReAct graph with 7 `@tool`s (`read`/`write`/`edit`/`bash`/`grep`/`find`/`ls`), session `Storage`, `Message_Filter`, 80% context-guard `SubGraph` (`sub/compact.agrc`), and `Display` v1.0 |
| **`qq_bot_agent.agrc`** | Modern QQ bot service | Event `Plugin` (`qq` / `qq_reply`) + session `Storage` + `Message_Filter` + `Prompt_Builder` + `LLM_Task` + `Display` v1.0 (`serve` mode, `dry_run` compatible) |
| **`euchea.agrc`** | Hotkey PDF → C++ code helper | Embedded hotkey `Plugin` + clean VFS scripts (`agrc://scripts/preprocess.py` & `save_output.py`) + `LLM_Task` + `Display` v1.0 (`serve` mode) |

## Quick Run

```bash
# Run Pi coding agent
agenarc examples/pi.agrc -i "Hello"

# Interactive REPL
agenarc examples/pi.agrc --tui

# Web Studio
agenarc examples/pi.agrc --gui
```

## Service Mode Examples (`serve`)

Agents driven by external event plugins run via `agenarc <agent.agrc> --serve`:

```bash
# QQ bot (requires NapCat WebSocket server)
agenarc examples/qq_bot_agent.agrc --serve

# euchea — global Alt+A hotkey listener (optional env: EUCHEA_WATCH_DIR / EUCHEA_OUTPUT_DIR)
pip install -r examples/euchea.agrc/requirements.txt
agenarc examples/euchea.agrc --serve
```

## Documentation

- [English Agent Development Guide](../docs/en/agents.md)
- [中文 Agent 开发完全指南](../docs/zh/agents.md)
