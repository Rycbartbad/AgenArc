# AGENTS.md — AgenArc

> Compact instruction file for AI agents working in this repository.
> Complements `CLAUDE.md`. Only includes things an agent would likely miss without help.

## ⛔ Before Push — MANDATORY CHECKLIST

**NEVER push without passing ALL three:**

```bash
# 1. Tests — must be 100% green
pytest tests/ -q

# 2. Lint — zero errors
ruff check agenarc/

# 3. Type check — zero errors
mypy agenarc/ --ignore-missing-imports
```

| Check | Command | Must Be |
|-------|---------|---------|
| Tests | `pytest tests/ -q` | All passed |
| Lint | `ruff check agenarc/` | All checks passed |
| Format | `ruff format --check agenarc/` | Already formatted |
| Types | `mypy agenarc/ --ignore-missing-imports` | 0 errors |

If any fails → fix it FIRST. Do NOT push broken code.

## First Reads

- `README.md` / `README.zh-CN.md` — project overview, features, quick start, CLI & SDK reference
- `docs/en/agents.md` / `docs/zh/agents.md` — complete user-facing guides for creating `.agrc` agents
- `docs/en/plugins.md` / `docs/zh/plugins.md` — plugin development guides

## Setup & Package

- **No `setup.py` / `setup.cfg`** — this is a from-source project with `pyproject.toml` based build. Run via `python -m agenarc.cli`.
- **Config loading order**: `~/.agenarc/config.yaml` (preferred) → project root `config.yaml` (legacy fallback)
- **Two config formats**: legacy flat keys (`openai.api_key`) and `providers.{name}` nested format (`providers.deepseek.api_key`). `Config.get_provider_config()` checks `providers.{name}` first, then falls back to flat keys.
- **Env vars override config**: `AGENARC_OPENAI_API_KEY`, `AGENARC_OPENAI_BASE_URL`, `AGENARC_OPENAI_MODEL`, `AGENARC_ANTHROPIC_API_KEY`, `AGENARC_ANTHROPIC_MODEL`, `AGENARC_CHECKPOINT_DIR`
- **CLI version**: `0.8.2` (in `agenarc/__init__.py`)
- **`.gitignore` includes**: `config.yaml`, `.env`, `CLAUDE.md`, `ARCHITECTURE.md`
- **CI workflows**: `.github/workflows/ci.yml` (pytest + ruff + mypy on 3.11/3.12/3.13), `.github/workflows/publish.yml` (PyPI + GitHub Release with exe)
- **Pre-commit hooks**: `.pre-commit-config.yaml` (ruff + ruff-format)

## Developer Commands

All CLI commands require `PYTHONIOENCODING=utf-8` on Windows to handle Unicode:

```bash
# Scaffold a new .agrc bundle (minimal | react)
python -m agenarc.cli new my_agent.agrc --template react

# Run agent (.agrc bundle or .json)
PYTHONIOENCODING=utf-8 python -m agenarc.cli <path> -i '{"payload":"Hello"}'

# Interactive shell (REPL / TUI)
PYTHONIOENCODING=utf-8 python -m agenarc.cli <path> --tui

# Background service with event plugins (auto-detects plugins from source nodes)
PYTHONIOENCODING=utf-8 python -m agenarc.cli <path> --serve

# Validate protocol
python -m agenarc.cli validate <path>

# Show agent info
python -m agenarc.cli info <path>

# Pack directory into .agrc ZIP bundle
python -m agenarc.cli pack <source_dir> [output.agrc]

# Interactive configuration wizard
python -m agenarc.cli init

# List configured providers and fetch available models
python -m agenarc.cli models [provider] [--json]

# Start visualization server (Web Studio)
python -m agenarc.cli <path> --gui --port 8765

# Run a single example (no LLM needed):
PYTHONIOENCODING=utf-8 python -m agenarc.cli examples/pi.agrc -i '{}'
```

### Run modes: `--mode sync | async | parallel` (default: async)

### Tests (900 passed)

```bash
pytest tests/                                                      # All tests
pytest tests/ --cov=agenarc --cov-report=term-missing              # With coverage
pytest tests/unit/test_builtin_operators.py -v                     # Single file
```

- `pyproject.toml` (`[tool.pytest.ini_options]`): `asyncio_mode = auto` — all async test functions work automatically
- `DeprecationWarning` and `PendingDeprecationWarning` are suppressed in pytest
- Tests: 25 unit test files in `tests/unit/`, 1 integration test in `tests/integration/`

## Architecture Gotchas

### Core Data Flow
Node outputs stored in context as `nodes.{node_id}.{port_name}`. Downstream nodes read via edge's `sourcePort`.

### OperatorRegistry (agenarc/operators/registry.py) & BUILTIN_OPERATORS (agenarc/operators/builtin.py)
```python
from agenarc.operators.registry import get_default_registry
registry = get_default_registry()
```
Key: `OperatorRegistry` explicitly registers all 16 built-in operators (`Trigger`, `Storage`, `Script_Node`, `Log`, `Display`, `Prompt_Builder`, `Message_Filter`, `String_Op`, `Context`, `Join`, `Router`, `LLM_Task`, `SubGraph`, `Asset_Reader`, `Asset_Writer`, `Runtime_Reload`) without placeholder `None` entries. `ExecutionEngine.register_default_operators()` and `AgentRuntime` register them automatically; `BUILTIN_OPERATORS` remains as a backward-compatible dict view.

### NodeType is a string Enum
Both `NodeType.TRIGGER` and the string `"Trigger"` work. But in JSON flow.json, always use the string value.

### Operators with Dynamic Ports
- **Router**: Does NOT declare fixed output ports. Output ports are determined by edges via `sourcePort`. `condition.output` labels match `edge.sourcePort`.
- **Join**: Does NOT declare fixed input ports. Reads dynamically from `_incoming_edges` (context `nodes.{source}.{sourcePort}`).

### Entry Point Deprecated
Source nodes are auto-detected (nodes with no incoming edges). Do NOT use `entryPoint` — it was removed.

### Edge Simplified Syntax
When edge target is `trigger`, only `source` and `target` fields are needed (control-flow only, no data passed):
```json
{"source": "pb_assistant", "target": "trigger_1"}
```

### Unified Contracts (Tool/Script, Operator Schema SSOT, Loop & State)
- **Single-File Tool & Script Contract (`agenarc/operators/tool_schema.py`, `builtin.py`)**:
  - `LLM_Task.config.tools` accepts `agrc://scripts/*.py` directly; `extract_tool_schemas_from_python()` statically extracts OpenAI schemas from `@tool` functions (type hints + Google/Sphinx docstrings, zero code execution).
  - `Script_Node` unifies `input`/`inputs`/`_inputs`, `result`/`_result`, `context`/`_ctx` across expression and statement modes, injects `@tool`, and auto-dispatches OpenAI `tool_calls` into `[{"role": "tool", "tool_call_id", "name", "content"}]` (directly wirable to `Prompt_Builder.tool_results`) whenever `@tool` functions are defined and neither `_result` nor `result` is explicitly assigned.
- **Backend Operator Schema SSOT (`agenarc/operators/schema_export.py`, `GET /api/operators`)**:
  - `export_operator_catalog()` dynamically exports all registered `OperatorRegistry` operators, `ConditionOperator` enum values, `configSchema`, and `portSubfields`.
  - Custom `IOperator` subclasses can override `get_ui_metadata()`, `get_config_schema()`, and `get_port_subfields()`. Web Studio hydrates `TYPES`, `CONFIG_SCHEMAS`, `PORT_SUBFIELDS`, `ROUTER_OPS`, and `CATEGORY_META` from `GET /api/operators` — do NOT duplicate operator metadata in frontend JS.
- **Unlimited Loops & Layered State (`agenarc/engine/executor.py`, `state.py`, `prompt_builder.py`)**:
  - `Router.config.max_iterations` defaults to `0` (**unlimited**). Explicit `max_iterations > 0` supports `on_max_iterations: "fallback"` (default: sets `run` state `_loop_exhausted=True` and routes to `default`) or `"error"` (raises `RuntimeError`). Current loop count is exposed as `context.iteration`.
  - `StateManager` / `ExecutionContext` provides layered scopes: `session` (`get_session`/`set_session`, isolated per `session_id` across `execute()` runs) and `run` (`get_run`/`set_run`, cleared on each `execute()`), alongside legacy global `get`/`set`.
  - **Single-`Prompt_Builder` ReAct**: `ExecutionEngine` tracks per-node `_node_last_exec_seq` and `_input_seqs`; on loop re-entry `Prompt_Builder` ignores stale ports (`seq <= _last_exec_seq`), so a single `Prompt_Builder` node suffices for ReAct loops (legacy multi-`Prompt_Builder` graphs remain compatible). `Prompt_Builder.config.max_history` defaults to `0` (unlimited).
- **LLM Provider & Thinking Behavior (`agenarc/operators/llm.py`, `schema_export.py`)**:
  - `fetch_provider_models()` + `GET /api/llm/providers` + `GET /api/llm/models` dynamically expose configured providers and `/models` listings to CLI (`agenarc models`) and Web Studio Inspector comboboxes.
  - DeepSeek thinking mode automatically backfills `"reasoning_content": ""` on prior assistant tool-call turns lacking reasoning fields so multi-turn thinking requests do not fail with HTTP 400.

### Script_Node Trust Levels
- `locked`: Expressions only (via AST evaluator with gas & memory limits)
- `trusted` (**default**): Safe statements + `@tool` with AST pre-check (no imports or dunder escapes) and restricted builtins/context proxy
- `developer`: **Unrestricted** — full Python access with imports & OS access (must be explicitly configured).

### Storage Features
- Modes: `read` | `write` | `append` | `merge` | `delete` | `list`
- Supports `transactional` writes (pending list, commit on success) and `checkpoint` persistence to disk
- **Session Metadata & History Contract**:
  - `Display.session_name` auto-persists to `<memory_root>/<agent_id>/sessions/<session_id>/_session.json` (when omitted on first non-dry-run turn, falls back to the first 20 chars of the user's first input).
  - `MemoryStore.list_sessions()` / `GET /api/sessions` is strictly **read-only** and returns only `{id, name, updatedAt}` (never reads/guesses KV `history`).
  - **Constraint**: `history` may **only** be read by the flow itself — the frontend MUST obtain `history` for `Display` rendering via an empty execution of the flow on the target `session_id` (running with `dry_run=True`: every `LLM_Task` short-circuits immediately with `finish_reason="stop"` and `message=None`, `Prompt_Builder` ignores empty `user`, and `Storage` skips all mutating writes).
- **Unified Display Protocol v1.0 & Decoupled Chat UI (`agenarc/protocol/display.py`, `agenarc/operators/display.py`, `chat_bridge.js`)**:
  - `Display_Operator` accepts a unified `data` dict + optional `view` hint alongside fine-grained optional ports (`content`, `reasoning`, `tool_calls`, `tool_results`, `session_name`, `history`, `usage`, `attachments`, `sources`, `suggestions`, `error`, `meta`) and emits the clean v1.0 `DisplayEnvelope` (10 top-level keys: `schema_version`, `type`, `node_id`, `status`, `view`, `session`, `message`, `history`, `data`, `meta`; zero legacy top-level aliases).
  - `DisplayEnvelope.message` keeps **only** `steps` (`[{reasoning?, tool_calls?, tool_results?}]`) alongside `role`, `sender`, `content`, `attachments`, `sources`, `suggestions`, `errors`, `usage` (no flat `reasoning`/`tool_calls`/`tool_results` duplicates).
  - Decoupled frontend Chat bridge (`window.AgenArcChat`) supports custom JS renderers (`ui/chat.js` via `registerRenderer`) and sandboxed iframe HTML UIs (`ui/chat.html` via `postMessage`: `agenarc:snapshot` / `agenarc:stream` / `agenarc:display` ↔ `agenarc:action`), discovered via `GET /api/chat-ui/config` and served strictly under `<bundle_root>/ui/` via `GET /api/bundle-ui/{subpath}`.
  - Session lifecycle APIs: `POST /api/sessions/history` (dry-run empty execution), `POST /api/sessions/rename`, `POST /api/sessions/delete`.

## Shell REPL Commands

| Command | Action |
|---------|--------|
| `:reset` | Reset session (clear context, new conversation) |
| `:quit` / `:exit` | Exit shell |
| `:info` | Show source nodes, node/edge count |
| `:logs` | Toggle execution log display |
| `:results` | Toggle result display |
| `:load <path>` | Load new agent without restarting |
| `:mode <mode>` | Set execution mode |

Shell input: plain text → `{"payload": "<text>"}`, JSON object → used as-is.

## .agrc Bundle Format

Bundles can be either:
- **Directory** (development): `my_agent.agrc/` with `manifest.json` + `flow.json`
- **ZIP archive** (distribution): Packed via `agenarc pack` command (like JAR files)

The CLI auto-detects which format is being used via `_resolve_bundle_path()` in `cli/__main__.py`.

## Plugin System Details

Three loader types (all in `agenarc/plugins/loaders/`):
- `python.py` — Dynamic import from `agenarc.json` manifests
- `cpp.py` — ctypes loading of `.so`/`.dll`/`.dylib`
- `external.py` — IPC via stdio JSON-RPC or HTTP REST

**Plugin locations** (checked in order):
1. Global: `~/.agenarc/plugins/`
2. Embedded in bundle: `<bundle>/plugins/` (Python only, auto-discovered)
3. Bundle assets: `<bundle>/assets/plugins/` (C++/External, auto-installed to global)

**Event plugins** are separate from regular operators — they listen for external events via `agenarc <agent.agrc> --serve` command. Auto-detected from source Plugin nodes in the graph.

## MCP Directory
The `agenarc/mcp/` directory referenced in `CLAUDE.md` does NOT exist in the codebase. MCP support was planned but not implemented.

## Router & Join
Router and Join operators now function correctly. Router conditions evaluate against context values, and Join collects inputs from all incoming edges. No workaround needed.

## Visualization Module
Located in `agenarc/visualization/` (server.py, events.py, state.py). Started via `agenarc <path> --gui`, serving a web-based IDE at `http://localhost:8765` for node editing and execution preview.

## Template Resolution
- `{{key}}` resolved at **execution time** (not load time)
- Max recursive depth: 10
- Dot access: `{{user.name}}`
- VFS integration: `agrc://prompts/system.pt` reads file content first, then resolves templates
- Functions: `resolve_template()`, `resolve_template_dict()`, `resolve_template_any()`, `resolve_vfs_and_template()` in `engine/evaluator.py`

## VFS Permission Model (rwx)
In `manifest.json` permissions:
```json
{"permissions": {"prompts": "r--", "scripts": "rw-", "assets": "r--"}}
```
- `r`: read, `w`: write, `x`: execute
- Subdirectories inherit parent permissions
- Unconfigured paths default to `---` (inaccessible, list_dir returns empty)

## Important File Locations

| What | Where |
|------|-------|
| Public SDK / Runtime | `agenarc/runtime.py` (`AgentRuntime`), `agenarc/__init__.py` |
| Lifecycle Hooks | `agenarc/engine/hooks.py` (`ExecutionHook`) |
| Operator Registry | `agenarc/operators/registry.py` (`OperatorRegistry`) |
| CLI entry | `agenarc/cli/__main__.py` (~150 lines, dispatches to `commands/` subpackage) |
| CLI commands | `agenarc/cli/commands/` (run, shell, serve, validate, info, pack, visualize, init, new, models) |
| Core builtin operators | `agenarc/operators/builtin.py` (Trigger, Storage, Script_Node, Log, Context), `prompt_builder.py`, `message_filter.py` |
| Evolution operators | `agenarc/operators/evolution.py` (Asset_Reader, Asset_Writer, Runtime_Reload) |
| Execution tracing | `agenarc/engine/trace.py` (NodeTrace, TraceCollector) |
| Graph types | `agenarc/graph/traversal.py`, `agenarc/protocol/schema.py` |
| State management | `agenarc/engine/state.py` |
| AST evaluator | `agenarc/engine/evaluator.py` |
| Executor | `agenarc/engine/executor.py` |
| Examples | `examples/*.agrc/` (directories: pi, qq_bot_agent, euchea) |
| User guides | `docs/en/agents.md` (English), `docs/zh/agents.md` (Chinese) |
| PyInstaller spec | `AgenArc.spec` (standalone exe build) |
