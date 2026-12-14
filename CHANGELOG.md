# Changelog

All notable changes to AgenArc will be documented in this file.

## [Unreleased]

## [0.8.2] - 2026-12-14

### Added
- **Unified Display Protocol v1.0 (`agenarc/protocol/display.py`)**: clean, versioned `DisplayEnvelope` with 10 canonical top-level keys (`schema_version`, `type`, `node_id`, `status`, `view`, `session`, `message`, `history`, `data`, `meta`) and `steps`-only `message` (zero legacy top-level aliases or flat `reasoning`/`tool_calls`/`tool_results` duplicates).
- **Decoupled Chat UI Bridge (`window.AgenArcChat`)**: pluggable Chat UI architecture supporting custom JS renderers (`ui/chat.js`), sandboxed iframe HTML UIs (`ui/chat.html` via `postMessage`), and `manifest.json` (`ui.chat`) discovery via `GET /api/chat-ui/config` and `GET /api/bundle-ui/{subpath}`.
- **Session Dry-Run History & Management**: `dry_run` empty execution (`POST /api/sessions/history`) plus inline session rename/delete (`POST /api/sessions/rename`, `POST /api/sessions/delete`) with `_session.json` persistence.
- **`String_Op` Built-in Operator (`agenarc/operators/string_op.py`)**: zero-code string manipulation (`trim`, `replace`, `regex_extract`, `regex_findall`, `split`, `join`, `concat`, `template`, `slice`, `lower`, `upper`, `contains`, `startswith`, `endswith`, `truncate`, `json_parse`, `json_stringify`) with `text`, `extra` → `result`, `matched`, `length`.
- **Auto Session Title Fallback**: `Display` falls back to the first 20 characters of the initial user input when no explicit `session_name` is wired, persisting to `_session.json`.
- **Provider & Model Discovery (`agenarc models`, `GET /api/llm/providers`, `GET /api/llm/models`)**: `Config.list_providers()` and `fetch_provider_models()` with Web Studio Inspector editable comboboxes for `LLM_Task.provider` and `LLM_Task.model`, plus OpenCode Go (`x-opencode-client`, `x-opencode-session`) header injection.

### Changed
- **Target-First CLI (`agenarc <agent.agrc> [--tui | --gui | -i <input> | --serve]`)**: removed legacy `run`/`shell`/`visualize`/`serve` subcommands in favor of unified target-first execution with mutually exclusive `--tui`, `--gui` (`-H`, `-p`, `--no-open`), `-i/--input` (plain text, JSON, `@file`, `--json`, `--dry-run`, piped stdin), `--serve`, and `-s/--session`.
- **`Display_Operator` (`agenarc/operators/display.py`)**: added unified `data` and `view` input ports, simplified output envelope to clean v1.0 `steps`-only format, and updated Web Studio Chat renderer (`panels.js`) to render per-step reasoning and tool calls chronologically from `message.steps`.
- **`Prompt_Builder` Default Unbounded History**: changed default `max_history` from `100` to `0` (unlimited unless explicitly set > 0) in `prompt_builder.py` and `schema_export.py`.
- **`LLM_Task` Default Inspector Config**: updated `defaultConfig` in `schema_export.py` and `state.js` (`deepseek` / `deepseek-flash`, `max_tokens: 384000`, `thinking: on`, `prompts/system.pt`, `scripts/tools.py`).

### Fixed
- **DeepSeek Thinking Mode `reasoning_content`**: automatically backfill `"reasoning_content": ""` on active-turn `assistant` messages (after the last `user` message) when missing in DeepSeek thinking mode (`llm.py`).
- **`examples/pi.agrc` Compaction & Recoverable Length Handling**: support safe `assistant` boundaries in `compact_guard.py` for single-turn tool loops and `user`-less histories, plus single-attempt overflow compaction on `isRecoverableLength`.

## [0.8.0] - 2026-12-08

### Added
- **Unified `AgentRuntime` & `ExecutionHook` SDK**: async context manager facade in `agenarc.runtime` with `ExecutionHook` observability (`on_token_chunk`, `on_reasoning_chunk`, node/execution lifecycle).
- **Single-File Tool & Script Orchestration (`Script_Node` `@tool` & `tool_schema.py`)**: static OpenAI tool schema extraction from `agrc://scripts/*.py` (`@tool` functions with type hints & docstrings) paired with `Script_Node` automatic `tool_calls` dispatch.
- **LLM Tool Calling & Thinking Dialects**: `LLM_Task_Operator` v2.0 with OpenAI & Anthropic providers, streaming `delta.tool_calls` assembly, `thinking` (`auto`/`on`/`off`), `thinking_effort` (`none`..`xhigh`), `thinking_budget`, and provider dialects (`openai`, `anthropic`, `deepseek`, `qwen`, `openrouter`, `gemini`, `ollama`).
- **Port Destructuring (`message.content`, `meta.user_id`, etc.)**: engine, `JoinOperator`, and `GraphTraversal.validate` resolution of dotted subfield paths plus virtual assistant `message` helpers (`content`, `reasoning`, `tool_calls`, `has_tool_calls`).
- **Minimal ReAct Core Example (`examples/my_first_agent.agrc`)**: Thought → Action → Observation loop with multi-turn session history.
- **Modularized Web Studio UI**: visual `Destructure` unpack nodes (drag output port to empty canvas, pure data edges compiled cleanly to dotted `sourcePort`s), DFS cycle-aware topological auto-layout, transitive-reduced control edges, and bundle/graph API split (`graph_api.py`, `bundle_api.py`, `http_utils.py`).

### Changed
- **Simplified Ports & Contracts**: `Trigger` outputs simplified to `payload` + `meta`; `LLM_Task` outputs simplified to `message`, `response`, `error`; `Prompt_Builder` unified to `user`, `assistant`, `tool_results`.
- **Router Multi-Round Loop & Branch Pruning**: forward-branch loop re-entry, monotonic `_port_write_seq` precedence for converging edges, and `max_iterations` enforcement.
- **Documentation & Tests**: reorganized bilingual docs (`docs/en/`, `docs/zh/`, `README.zh-CN.md`), updated examples (`qq_bot_agent.agrc`, `euchea.agrc`), and expanded unit/integration suite (`855 passed`).

### Fixed
- Fixed Studio `/api/graph` & `persist_graph` failing with `Object of type Condition is not JSON serializable` on `Router` nodes, plus parsed incoming `Router` dicts back into `Condition` objects.
- Fixed Studio `Router` branch port dot vertical alignment inside `.port-row-out`.
- Fixed Windows `ProactorEventLoop` `[WinError 10054]` disconnect noise in CLI/serve/Studio and `HotLoader` `is_relative_to()` path warning spam.

## [0.7.1] - 2026-05-10

### Added
- Bundle file tree editor (left panel) with real-time editing and auto-save
- Floating editor modal with syntax highlighting (JSON keys, strings, comments, keywords)
- Syntax highlighter: single-pass character-by-character tokenizer
- SubGraph node frontend features — purple visual indicator, Inspector Open button
- Breadcrumb navigation: VFS card display, parent graph navigation
- `POST /api/graph/load` endpoint for sub-graph loading
- `GET /api/bundle/tree`, `GET /api/bundle/file`, `POST /api/bundle/file` API endpoints
- Edge obstacle avoidance for backward loop edges (later reverted due to arrow artifacts)

### Fixed
- SubGraph port dynamic resolution from operator classes (not empty node.outputs)
- Terminal node detection: only nodes with NO outgoing edges (not just no data edges)
- Real-time port updates on config change (updCfg → syncWithBackend)
- Save sub-graph edits to correct flow.json via `saveSubGraph()` — prevents parent corruption
- Remove orphaned textarea causing extra invisible panel
- Node metadata preserved in `_save_graph` — fixes 0ms execution after add/delete nodes
- Node statuses reset after `_save_graph` — prevents stale execution state
- Config field Enter key now triggers save
- All nodes unified left-border accent style, each type its own color
- CI: ruff import ordering, mypy type fixes

## [0.7.0] - 2026-05-10

### Added
- **SubGraph operator** — embed one `.agrc` bundle as a node in another graph
- Isolated execution context for sub-graph (separate StateManager)
- Port auto-resolution from child bundle's trigger outputs (input) and terminal node outputs (output)
- Child bundle port exposure via operator classes (`BUILTIN_OPERATORS`)
- Recursive sub-graph reference detection (`_resolving_stack`)
- `_resolve_subgraph_ports` in protocol loader for automatic port derivation
- `_get_node_output_ports` / `_get_node_input_ports` — resolve ports from operators if node.outputs is empty
- `agenarc pack` auto-embeds SubGraph bundles into `sub/` directory
- Bundle resolution fallback: `sub/{path}` if direct path not found

### Changed
- `NodeType.SUBGRAPH` value normalized to `"SubGraph"` (uppercase G)
- `_parse_node` now handles SubGraph port special case
- `_node_to_dict` reads SubGraph ports from Node object (not operator defaults)
- Path resolution order: direct → `sub/` → CWD

## [0.6.0] - 2026-05-09 / 0.6.1

### Added
- **Execution tracing**: TraceCollector engine with per-node timing, status, I/O snapshots, and token tracking
- **Trace API**: GET /api/trace/latest, GET /api/trace/{id}, GET /api/trace/list, POST /api/trace/export
- **Timeline panel**: Waterfall chart in visualization IDE — color-coded bars, auto-refresh, click-to-select, JSON export
- **agenarc init**: Interactive configuration wizard with 12 provider presets, real-time model fetching, connection testing, and config.yaml generation
- **Provider presets**: DeepSeek, OpenAI, Anthropic, Groq, OpenRouter, Ollama, 硅基流动, ZhipuAI, Moonshot, DashScope, 豆包, Custom
- **742 tests** (up from 638) — 48 trace + 56 init tests
- GitHub Release with standalone Windows exe (PyInstaller)
- `webbrowser.open()` auto-launch on `agenarc visualize`
- ASCII art startup banner
- `AGENTS.md` pre-push checklist (pytest + ruff + mypy)

## [0.5.0] - 2026-05-09

### Added
- **LLM streaming**: `stream=True` config option for real-time response streaming
- **Multi-provider fallback**: `providers` config tries multiple providers in order
- **Structured error output**: `error` port on LLM_Task with retryable/non-retryable classification
- **Visualization platform**: Web-based IDE with node graph editor, execution preview, context panel
- **Auto-save + undo/redo**: Lossless editing in visualization IDE
- **Integration tests**: 10 Router/Join tests covering conditions, strategies, and combined flows
- **CI workflow**: GitHub Actions with Python 3.11-3.13 matrix, pytest, ruff, mypy
- **EditorConfig + pre-commit hooks**: Consistent formatting across contributors
- **CONTRIBUTING.md**: Development setup, PR process, and commit style guide

### Changed
- **CLI refactor**: `__main__.py` split from 1348 lines into `commands/` subpackage (run, shell, serve, validate, info, pack, visualize)
- **Version bump**: 0.1.0 → 0.5.0
- **Classifier**: Alpha → Beta
- **Plugin module isolation**: Flat hash-based naming (`plug_{name}_{hash}`) for uniqueness

### Fixed
- **Context panel**: Now reads live engine state directly instead of stale tracker snapshots
- **Execution status**: Heartbeat no longer overwrites terminal "running" status
- **Router conditions**: Converted from dicts to `Condition` objects during parsing (fixes `'dict' object has no attribute 'and_conditions'`)
- **Condition operators**: Case-insensitive lookup (tests used uppercase, map had lowercase)
- **CheckpointManager**: Connected to engine state for proper persistence
- **Config**: Thread-safe singleton with double-lock, generic env var support
- **Operator timeout**: Added timeout support to prevent hung executions
- **VFS**: Path traversal safety improvements and encoding fixes
- **Plugin manager**: Initialization cleanup and hot loader edge cases

### Removed
- **Anthropic_Task_Operator**: Merged into LLM_Task_Operator with unified streaming/fallback

## [0.4.0] - 2026-04

### Added
- Plugin system with Python/C++/External loaders
- Hot_Plugin_Loader with file watching + atomic reload
- EventPlugin architecture (QQ bot, hotkey plugins)

## [0.3.0] - 2026-03

### Added
- .agrc bundle format (self-contained agent packages)
- VFS (`agrc://`) with rwx permission model
- Asset_Reader, Asset_Writer, Runtime_Reload operators
- Schema + AST sanitizer dual validation chain

## [0.2.0] - 2026-02

### Added
- Router operator (conditional branching)
- Join operator (parallel branch synchronization)
- Script_Node with AST safety levels
- CheckpointManager for interruption recovery
- AST evaluator for safe expression evaluation

## [0.1.0] - 2026-01

### Added
- JSON Schema protocol definition
- ExecutionEngine with linear flow
- Built-in operators: Trigger, Memory_I/O, Script_Node, Log, Context_Set, Context_Get
- CLI: `agenarc run`, `agenarc validate`, `agenarc info`
