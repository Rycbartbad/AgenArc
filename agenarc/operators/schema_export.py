"""
Unified Operator Schema Export (Single Source of Truth)

Exports built-in operators (from `OperatorRegistry`), Router condition operators
(from `ConditionOperator`), plugin operators (from `PluginManager`), port subfields,
and UI/config field schemas in a single JSON-serializable catalog consumed by the
Web Studio frontend (`GET /api/operators`) and tooling.
"""

from __future__ import annotations

import copy
from typing import TYPE_CHECKING, Any

from agenarc.operators.registry import OperatorRegistry, get_default_registry
from agenarc.protocol.schema import ConditionOperator, Port

if TYPE_CHECKING:
    from agenarc.operators.operator import IOperator

CATALOG_VERSION = "1.0.0"

CATEGORY_META: list[dict[str, str]] = [
    {"name": "Sources", "icon": "fa-circle-arrow-right"},
    {"name": "Logic", "icon": "fa-gears"},
    {"name": "Control Flow", "icon": "fa-code-fork"},
    {"name": "Data & State", "icon": "fa-database"},
    {"name": "Output & VFS", "icon": "fa-plug"},
]

_ROUTER_OPERATOR_LABELS: dict[str, str] = {
    "eq": "eq =",
    "ne": "ne ≠",
    "gt": "gt >",
    "gte": "gte ≥",
    "lt": "lt <",
    "lte": "lte ≤",
    "contains": "contains",
    "notContains": "notContains",
    "startsWith": "startsWith",
    "endsWith": "endsWith",
    "in": "in",
    "notIn": "notIn",
    "exists": "exists",
    "notExists": "notExists",
    "matchRegex": "matchRegex",
    "notMatchRegex": "notMatchRegex",
}

# Canonical UI metadata for built-in node types (can be overridden by IOperator.get_ui_metadata)
_BUILTIN_UI_META: dict[str, dict[str, Any]] = {
    "Trigger": {
        "category": "Sources",
        "desc": "Entry point with payload and normalized event metadata",
        "ic": "fas fa-bolt",
        "cl": "var(--orange)",
        "bd": "Trigger",
        "defaultConfig": {},
    },
    "LLM_Task": {
        "category": "Logic",
        "desc": "Invoke LLM provider with tool calling and thinking controls",
        "ic": "fas fa-brain",
        "cl": "var(--purple)",
        "bd": "LLM",
        "defaultConfig": {
            "provider": "deepseek",
            "model": "deepseek-flash",
            "temperature": 0.7,
            "max_tokens": 384000,
            "thinking": "on",
            "thinking_effort": "medium",
            "system_prompt": "prompts/system.pt",
            "tools": "scripts/tools.py",
        },
    },
    "Prompt_Builder": {
        "category": "Logic",
        "desc": "Construct structured chat and tool-call messages",
        "ic": "fas fa-message",
        "cl": "var(--cyan)",
        "bd": "Prompt",
        "defaultConfig": {"history": "chat_history", "template": ""},
    },
    "Message_Filter": {
        "category": "Logic",
        "desc": "Pure message-list filter (strip fields, trim turns, drop roles, truncate tool outputs)",
        "ic": "fas fa-filter",
        "cl": "var(--cyan)",
        "bd": "Filter",
        "defaultConfig": {
            "strip_fields": "reasoning_content",
            "keep_last_turns": 0,
            "truncate_tool_chars": 0,
        },
    },
    "String_Op": {
        "category": "Logic",
        "desc": "String manipulation (trim, replace, regex extract, split/join, concat, template, slice, JSON)",
        "ic": "fas fa-font",
        "cl": "var(--cyan)",
        "bd": "String",
        "defaultConfig": {
            "operation": "trim",
            "pattern": "",
            "replacement": "",
            "separator": "",
            "template": "",
            "prefix": "",
            "suffix": "",
            "regex": False,
            "ignore_case": False,
        },
    },
    "Script_Node": {
        "category": "Logic",
        "desc": "Execute sandboxed or developer Python script (supports @tool auto-dispatch)",
        "ic": "fas fa-code",
        "cl": "var(--blue)",
        "bd": "Script",
        "defaultConfig": {"script": "", "timeout": 30, "script_trust_level": "trusted"},
    },
    "Router": {
        "category": "Control Flow",
        "desc": "Conditional branching by expression or regex rules",
        "ic": "fas fa-random",
        "cl": "var(--cyan)",
        "bd": "Router",
        "dynamic": True,
        "defaultConfig": {
            "conditions": [{"ref": "input", "operator": "contains", "value": "keyword", "output": "out_0"}],
            "default": "fallback",
        },
    },
    "Join": {
        "category": "Control Flow",
        "desc": "Synchronize & merge parallel incoming branches",
        "ic": "fas fa-circle-nodes",
        "cl": "var(--green)",
        "bd": "Join",
        "defaultConfig": {},
    },
    "SubGraph": {
        "category": "Control Flow",
        "desc": "Invoke reusable child .agrc agent bundle",
        "ic": "fas fa-link",
        "cl": "var(--purple)",
        "bd": "SubGraph",
        "defaultConfig": {"bundle": "child.agrc"},
    },
    "Storage": {
        "category": "Data & State",
        "desc": "Read, write, or delete persistent agent memory",
        "ic": "fas fa-hard-drive",
        "cl": "var(--green)",
        "bd": "Storage",
        "defaultConfig": {"mode": "read"},
    },
    "Context": {
        "category": "Data & State",
        "desc": "Unified in-memory ctx operations (read/write/append/extend/merge/inc/slice/delete/list/clear)",
        "ic": "fas fa-layer-group",
        "cl": "var(--blue)",
        "bd": "Context",
        "defaultConfig": {"mode": "read", "key": ""},
    },
    "Display": {
        "category": "Output & VFS",
        "desc": "Collect structured content, reasoning, tool calls/results, errors, and metadata for UI rendering",
        "ic": "fas fa-display",
        "cl": "var(--blue)",
        "bd": "Display",
        "defaultConfig": {"collect_errors": True, "mode": "replace", "sender": ""},
    },
    "Log": {
        "category": "Output & VFS",
        "desc": "Log messages or structured data to output",
        "ic": "fas fa-terminal",
        "cl": "var(--text-dim)",
        "bd": "Log",
        "defaultConfig": {},
    },
    "Asset_Reader": {
        "category": "Output & VFS",
        "desc": "Read files safely via agrc:// VFS sandbox",
        "ic": "fas fa-file-import",
        "cl": "var(--blue)",
        "bd": "Reader",
        "defaultConfig": {},
    },
    "Asset_Writer": {
        "category": "Output & VFS",
        "desc": "Write or update files via agrc:// VFS sandbox",
        "ic": "fas fa-floppy-disk",
        "cl": "var(--green)",
        "bd": "Evolve",
        "defaultConfig": {"target_path": "agrc://manifest.json"},
    },
    "Runtime_Reload": {
        "category": "Output & VFS",
        "desc": "Reload bundle scripts and protocol at runtime",
        "ic": "fas fa-rotate",
        "cl": "var(--green)",
        "bd": "Reload",
        "defaultConfig": {},
    },
}

# Canonical config field schemas for Inspector rendering (SSOT matching actual Python runtime)
_BUILTIN_CONFIG_SCHEMAS: dict[str, dict[str, dict[str, Any]]] = {
    "Display": {
        "collect_errors": {
            "type": "boolean",
            "default": True,
            "description": "Automatically collect run-level errors (_run_errors) without wiring error edges",
        },
        "mode": {
            "type": "select",
            "options": ["replace", "append"],
            "default": "replace",
            "description": "Use append inside ReAct loops to accumulate intermediate reasoning/tool steps",
        },
        "sender": {
            "type": "string",
            "default": "",
            "description": "Optional display sender / agent label",
        },
    },
    "Script_Node": {
        "script": {
            "type": "string",
            "widget": "textarea",
            "default": "",
            "description": "Inline Python code or agrc://scripts/*.py path",
        },
        "function": {
            "type": "string",
            "default": "",
            "description": (
                "Optional entry function name to invoke from the script (parameters bind to input ports by name)"
            ),
        },
        "timeout": {
            "type": "number",
            "default": 30,
            "description": "Script execution timeout in seconds",
        },
        "script_trust_level": {
            "type": "string",
            "widget": "select",
            "default": "trusted",
            "description": "Execution sandbox trust level",
            "options": [
                {"value": "locked", "label": "locked", "desc": "Restricted AST expression sandbox only"},
                {
                    "value": "trusted",
                    "label": "trusted",
                    "desc": "Safe Python statements with restricted builtins (no imports)",
                },
                {
                    "value": "developer",
                    "label": "developer",
                    "desc": "Full local Python runtime with imports & OS access",
                },
            ],
        },
    },
    "Storage": {
        "mode": {
            "type": "string",
            "widget": "select",
            "default": "read",
            "description": "Memory operation mode",
            "options": [
                {"value": "read", "label": "read", "desc": "Read stored key (returns default if missing)"},
                {"value": "write", "label": "write", "desc": "Persist key/value pair"},
                {"value": "append", "label": "append", "desc": "Append item to list or suffix to string"},
                {"value": "merge", "label": "merge", "desc": "Shallow-merge dict into existing dict"},
                {"value": "delete", "label": "delete", "desc": "Remove key from memory"},
                {"value": "list", "label": "list", "desc": "List keys matching prefix in namespace"},
            ],
        },
        "scope": {
            "type": "string",
            "widget": "select",
            "default": "agent",
            "description": "Persistence isolation scope",
            "options": [
                {"value": "agent", "label": "agent", "desc": "Shared across all sessions of this agent"},
                {"value": "session", "label": "session", "desc": "Isolated per session_id"},
                {"value": "ephemeral", "label": "ephemeral", "desc": "In-memory only (not persisted to disk)"},
            ],
        },
        "namespace": {
            "type": "string",
            "widget": "text",
            "default": "default",
            "description": "Bucket namespace (e.g. facts, user_profile)",
        },
        "key": {
            "type": "string",
            "widget": "text",
            "default": "",
            "description": "Static fallback key (used when key input port is unconnected)",
        },
        "ttl": {
            "type": "number",
            "widget": "number",
            "default": 0,
            "description": "Optional TTL in seconds (0 = never expire)",
        },
        "transactional": {
            "type": "boolean",
            "widget": "checkbox",
            "default": False,
            "description": "Buffer writes and commit atomically only when the graph succeeds",
        },
    },
    "LLM_Task": {
        "provider": {
            "type": "string",
            "widget": "datalist",
            "default": "deepseek",
            "description": "LLM provider identifier",
            "suggestions": [
                "deepseek",
                "openai",
                "anthropic",
                "openrouter",
                "qwen",
                "dashscope",
                "gemini",
                "ollama",
                "groq",
                "zhipu",
                "moonshot",
            ],
        },
        "model": {
            "type": "string",
            "default": "deepseek-flash",
            "description": "Model identifier",
        },
        "temperature": {
            "type": "number",
            "default": 0.7,
            "description": "Sampling temperature",
        },
        "max_tokens": {
            "type": "number",
            "default": 384000,
            "description": "Maximum completion tokens",
        },
        "stream": {
            "type": "boolean",
            "widget": "checkbox",
            "default": True,
            "description": "Stream tokens and reasoning chunks in real time",
        },
        "system_prompt": {
            "type": "string",
            "widget": "textarea",
            "default": "prompts/system.pt",
            "description": "System instruction or agrc://prompts/*.pt path",
        },
        "tools": {
            "type": "string",
            "default": "scripts/tools.py",
            "description": "Tool schema source: agrc://scripts/*.py, agrc://tools.json, plugin:*, or JSON list",
        },
        "thinking": {
            "type": "string",
            "widget": "select",
            "default": "on",
            "description": "Extended thinking / reasoning toggle",
            "options": [
                {"value": "auto", "label": "auto", "desc": "Use provider/model default behavior"},
                {"value": "on", "label": "on", "desc": "Enable extended thinking / reasoning"},
                {"value": "off", "label": "off", "desc": "Disable extended thinking / reasoning"},
            ],
        },
        "thinking_effort": {
            "type": "string",
            "widget": "select",
            "default": "medium",
            "description": "Reasoning token effort level",
            "options": [
                {"value": "none", "label": "none", "desc": "Disable reasoning effort"},
                {"value": "minimal", "label": "minimal", "desc": "Minimal reasoning tokens"},
                {"value": "low", "label": "low", "desc": "Low reasoning effort"},
                {"value": "medium", "label": "medium", "desc": "Balanced reasoning effort"},
                {"value": "high", "label": "high", "desc": "High reasoning effort"},
                {"value": "xhigh", "label": "xhigh", "desc": "Maximum reasoning effort"},
            ],
        },
        "dialect": {
            "type": "string",
            "widget": "select",
            "default": "auto",
            "description": "API wire dialect override",
            "options": [
                {"value": "auto", "label": "auto", "desc": "Auto-detect from provider/base_url/model"},
                {"value": "openai", "label": "openai", "desc": "OpenAI Chat Completions API"},
                {"value": "anthropic", "label": "anthropic", "desc": "Anthropic Messages API"},
                {"value": "deepseek", "label": "deepseek", "desc": "DeepSeek reasoning & thinking API"},
                {"value": "qwen", "label": "qwen", "desc": "Qwen / DashScope thinking API"},
                {"value": "openrouter", "label": "openrouter", "desc": "OpenRouter unified reasoning API"},
                {"value": "gemini", "label": "gemini", "desc": "Gemini OpenAI-compatible API"},
                {"value": "ollama", "label": "ollama", "desc": "Local Ollama API"},
            ],
        },
        "tool_choice": {
            "type": "string",
            "widget": "datalist",
            "default": "auto",
            "description": "Tool call selection policy",
            "suggestions": ["auto", "none", "required"],
        },
        "response_format": {
            "type": "string",
            "widget": "textarea",
            "default": "",
            "description": (
                "Structured output format: 'json_object', OpenAI {'type': 'json_schema', ...} JSON, "
                "or agrc://schemas/*.json path"
            ),
        },
    },
    "Router": {
        "max_iterations": {
            "type": "number",
            "default": 0,
            "description": "Maximum loop iterations (0 = unlimited)",
        },
        "on_max_iterations": {
            "type": "string",
            "widget": "select",
            "default": "fallback",
            "description": "Behavior when explicit max_iterations > 0 is exceeded",
            "options": [
                {"value": "fallback", "label": "fallback", "desc": "Exit loop gracefully via default branch"},
                {"value": "error", "label": "error", "desc": "Raise RuntimeError and abort graph"},
            ],
        },
    },
    "Prompt_Builder": {
        "history": {
            "type": "string",
            "default": "chat_history",
            "description": "Context key storing shared conversation history",
        },
        "template": {
            "type": "string",
            "widget": "textarea",
            "default": "",
            "description": "Optional prompt template",
        },
        "max_history": {
            "type": "number",
            "default": 0,
            "description": "Maximum number of messages to retain (0 = unlimited)",
        },
    },
    "String_Op": {
        "operation": {
            "type": "select",
            "label": "Operation",
            "options": [
                "trim",
                "replace",
                "regex_extract",
                "regex_findall",
                "split",
                "join",
                "concat",
                "template",
                "slice",
                "lower",
                "upper",
                "contains",
                "startswith",
                "endswith",
                "truncate",
                "json_parse",
                "json_stringify",
            ],
            "default": "trim",
        },
        "template": {
            "type": "textarea",
            "label": "Template",
            "placeholder": "e.g. User: {text} | Extra: {extra}",
            "default": "",
        },
        "pattern": {
            "type": "text",
            "label": "Pattern / Substring",
            "placeholder": "Substring, regex, or strip chars",
            "default": "",
        },
        "replacement": {
            "type": "text",
            "label": "Replacement",
            "placeholder": "Replacement text for replace",
            "default": "",
        },
        "separator": {
            "type": "text",
            "label": "Separator",
            "placeholder": "Delimiter for split / join / concat",
            "default": "",
        },
        "prefix": {
            "type": "text",
            "label": "Prefix",
            "default": "",
        },
        "suffix": {
            "type": "text",
            "label": "Suffix / Ellipsis",
            "default": "",
        },
        "regex": {
            "type": "checkbox",
            "label": "Use Regex",
            "default": False,
        },
        "ignore_case": {
            "type": "checkbox",
            "label": "Ignore Case",
            "default": False,
        },
        "start": {
            "type": "number",
            "label": "Slice Start",
            "default": "",
        },
        "end": {
            "type": "number",
            "label": "Slice End",
            "default": "",
        },
        "max_length": {
            "type": "number",
            "label": "Max Length (truncate)",
            "default": 0,
        },
        "group": {
            "type": "number",
            "label": "Regex Group Index",
            "default": 0,
        },
    },
    "Message_Filter": {
        "strip_fields": {
            "type": "string",
            "widget": "text",
            "default": "reasoning_content",
            "description": "Comma-separated fields to strip (e.g. reasoning_content)",
        },
        "keep_last_turns": {
            "type": "number",
            "widget": "number",
            "default": 0,
            "description": "Keep only the last N user turns (0 = unlimited)",
        },
        "drop_roles": {
            "type": "string",
            "widget": "text",
            "default": "",
            "description": "Optional comma-separated roles to drop (e.g. system)",
        },
        "truncate_tool_chars": {
            "type": "number",
            "widget": "number",
            "default": 0,
            "description": "Max chars for role='tool' content (0 = unlimited)",
        },
    },
    "Context": {
        "mode": {
            "type": "string",
            "widget": "select",
            "default": "read",
            "description": "Context operation mode",
            "options": [
                {"value": "read", "label": "read", "desc": "Read key/path (returns default if missing)"},
                {"value": "write", "label": "write", "desc": "Write value to key/path"},
                {"value": "append", "label": "append", "desc": "Append item to list or suffix to string"},
                {"value": "extend", "label": "extend", "desc": "Extend list with another list"},
                {"value": "merge", "label": "merge", "desc": "Shallow-merge dict into existing dict"},
                {"value": "inc", "label": "inc", "desc": "Increment/decrement numeric value (default +1)"},
                {"value": "slice", "label": "slice", "desc": "Slice list or string in place using start/end"},
                {"value": "delete", "label": "delete", "desc": "Delete key, nested field, or list index"},
                {"value": "list", "label": "list", "desc": "List non-internal keys matching prefix in scope"},
                {"value": "clear", "label": "clear", "desc": "Clear target container or entire scope"},
            ],
        },
        "key": {
            "type": "string",
            "widget": "text",
            "default": "",
            "description": "Static fallback key or path (e.g. chat_history, user.name, chat_history[-1].content)",
        },
        "start": {
            "type": "number",
            "widget": "number",
            "default": None,
            "description": "Slice start index (for mode=slice, supports negative index)",
        },
        "end": {
            "type": "number",
            "widget": "number",
            "default": None,
            "description": "Slice end index (for mode=slice, supports negative index)",
        },
    },
    "SubGraph": {
        "ctx_mount": {
            "type": "string",
            "widget": "text",
            "default": "auto",
            "description": "Flat ctx mount path (auto = node id, / = share root ctx, or custom dotted path)",
        },
        "bundle": {
            "type": "string",
            "default": "child.agrc",
            "description": "Path to child .agrc bundle",
        },
    },
    "Asset_Writer": {
        "target_path": {
            "type": "string",
            "default": "agrc://manifest.json",
            "description": "Target VFS path",
        },
    },
    "Plugin": {
        "plugin": {
            "type": "string",
            "default": "my_plugin",
            "description": "Plugin name declared in agenarc.json",
        },
        "function": {
            "type": "string",
            "default": "process",
            "description": "Operator function name inside the plugin",
        },
    },
}

_BUILTIN_PORT_SUBFIELDS: dict[str, list[dict[str, str]]] = {
    "LLM_Task.message": [
        {"name": "content", "type": "string", "desc": "Assistant reply text"},
        {"name": "reasoning", "type": "string", "desc": "Thinking / reasoning text"},
        {"name": "tool_calls", "type": "array", "desc": "Tool call requests list"},
    ],
    "LLM_Task.response": [
        {"name": "content", "type": "string", "desc": "Assistant reply text"},
        {"name": "reasoning", "type": "string", "desc": "Thinking / reasoning text"},
        {"name": "tool_calls", "type": "array", "desc": "Tool call requests list"},
        {"name": "message", "type": "object", "desc": "Assistant message object"},
        {"name": "finish_reason", "type": "string", "desc": "Stop / completion reason"},
        {"name": "usage", "type": "object", "desc": "Token usage metrics"},
    ],
    "LLM_Task.error": [
        {"name": "type", "type": "string", "desc": "Error classification"},
        {"name": "message", "type": "string", "desc": "Error description"},
        {"name": "retryable", "type": "boolean", "desc": "Whether error is retryable"},
    ],
    "Trigger.meta": [
        {"name": "source", "type": "string", "desc": "Event source (manual, webhook, schedule, hotkey, ...)"},
        {"name": "event_type", "type": "string", "desc": "Normalized event type"},
        {"name": "timestamp", "type": "number", "desc": "Event timestamp (epoch seconds)"},
        {"name": "session_id", "type": "string", "desc": "Resolved session identifier"},
        {"name": "raw", "type": "any", "desc": "Raw event payload"},
    ],
    "response.usage": [
        {"name": "prompt_tokens", "type": "number", "desc": "Prompt token count"},
        {"name": "completion_tokens", "type": "number", "desc": "Completion token count"},
        {"name": "total_tokens", "type": "number", "desc": "Total token count"},
        {"name": "reasoning_tokens", "type": "number", "desc": "Reasoning token count"},
    ],
}


def _port_to_dict(port: Port) -> dict[str, Any]:
    data: dict[str, Any] = {
        "name": port.name,
        "type": port.type,
        "description": port.description,
    }
    if port.default is not None:
        data["default"] = port.default
    return data


def _build_operator_entry(node_type: str, operator: IOperator) -> dict[str, Any]:
    """Serialize a registered IOperator instance into a Studio catalog entry."""
    ui_defaults = copy.deepcopy(_BUILTIN_UI_META.get(node_type, {}))
    ui_override = operator.get_ui_metadata() if hasattr(operator, "get_ui_metadata") else {}
    ui_meta = {**ui_defaults, **(ui_override or {})}

    cfg_defaults = copy.deepcopy(_BUILTIN_CONFIG_SCHEMAS.get(node_type, {}))
    cfg_override = operator.get_config_schema() if hasattr(operator, "get_config_schema") else {}
    config_schema = {**cfg_defaults, **(cfg_override or {})}

    # Build defaultConfig from ui_meta.defaultConfig or config_schema defaults
    if "defaultConfig" in ui_meta and isinstance(ui_meta["defaultConfig"], dict):
        default_config = copy.deepcopy(ui_meta["defaultConfig"])
    else:
        default_config = {
            k: copy.deepcopy(v["default"]) for k, v in config_schema.items() if isinstance(v, dict) and "default" in v
        }

    in_ports = [_port_to_dict(p) for p in operator.get_input_ports()]
    out_ports = [_port_to_dict(p) for p in operator.get_output_ports()]

    return {
        "type": node_type,
        "operatorName": getattr(operator, "name", node_type),
        "version": getattr(operator, "version", "1.0.0"),
        "category": ui_meta.get("category", "Logic"),
        "desc": ui_meta.get("desc") or getattr(operator, "description", "") or node_type,
        "ic": ui_meta.get("ic", "fas fa-cube"),
        "cl": ui_meta.get("cl", "var(--blue)"),
        "bd": ui_meta.get("bd", node_type),
        "dynamic": bool(ui_meta.get("dynamic", False)),
        "visualOnly": bool(ui_meta.get("visualOnly", False)),
        "inputs": in_ports,
        "outputs": out_ports,
        "inp": [p["name"] for p in in_ports],
        "out": [p["name"] for p in out_ports],
        "defaultConfig": default_config,
        "configSchema": config_schema,
    }


def export_operator_catalog(
    registry: OperatorRegistry | None = None,
    plugin_manager: Any = None,
) -> dict[str, Any]:
    """
    Build the complete unified operator catalog directly from backend registries.

    Args:
        registry: Optional OperatorRegistry (defaults to `get_default_registry()`).
        plugin_manager: Optional PluginManager to include discovered plugin metadata.

    Returns:
        JSON-serializable catalog dictionary consumed by Web Studio (`GET /api/operators`).
    """
    reg = registry if registry is not None else get_default_registry()
    operators: dict[str, dict[str, Any]] = {}
    port_subfields: dict[str, list[dict[str, str]]] = copy.deepcopy(_BUILTIN_PORT_SUBFIELDS)

    # Preserve preferred palette ordering for known built-in types, then append any custom registered types
    registered_types = reg.list_types()
    ordered_types: list[str] = [t for t in _BUILTIN_UI_META if t in registered_types]
    for t in registered_types:
        if t not in ordered_types:
            ordered_types.append(t)

    for node_type in ordered_types:
        op = reg.create(node_type)
        if op is None:
            continue
        operators[node_type] = _build_operator_entry(node_type, op)
        if hasattr(op, "get_port_subfields"):
            custom_subfields = op.get_port_subfields() or {}
            for port_name, fields in custom_subfields.items():
                key = port_name if "." in port_name else f"{node_type}.{port_name}"
                port_subfields[key] = copy.deepcopy(fields)

    # Built-in generic Plugin node (always available for referencing plugin manifests)
    if "Plugin" not in operators:
        operators["Plugin"] = {
            "type": "Plugin",
            "operatorName": "builtin.plugin",
            "version": "1.0.0",
            "category": "Output & VFS",
            "desc": "Invoke custom plugin operator or event source",
            "ic": "fas fa-puzzle-piece",
            "cl": "var(--orange)",
            "bd": "Plugin",
            "dynamic": False,
            "visualOnly": False,
            "inputs": [],
            "outputs": [],
            "inp": [],
            "out": [],
            "defaultConfig": {"plugin": "my_plugin", "function": "process"},
            "configSchema": copy.deepcopy(_BUILTIN_CONFIG_SCHEMAS["Plugin"]),
        }

    # Studio-only visual Destructure helper node (compiles into dotted sourcePort edges on save/run)
    operators["Destructure"] = {
        "type": "Destructure",
        "operatorName": "studio.destructure",
        "version": "1.0.0",
        "category": "Data & State",
        "desc": "Unpack an object port into subfield ports (visual only)",
        "ic": "fas fa-code-branch",
        "cl": "var(--cyan)",
        "bd": "Unpack",
        "dynamic": False,
        "visualOnly": True,
        "inputs": [{"name": "input", "type": "any", "description": "Object port to unpack"}],
        "outputs": [],
        "inp": ["input"],
        "out": [],
        "defaultConfig": {"sourcePort": "", "fields": []},
        "configSchema": {},
    }

    # Optional discovered plugins list (for autocomplete / future plugin palette)
    discovered_plugins: list[dict[str, Any]] = []
    if plugin_manager is not None and hasattr(plugin_manager, "list_operators"):
        for op_key in plugin_manager.list_operators():
            parts = op_key.split(".", 1)
            p_name = parts[0]
            f_name = parts[1] if len(parts) == 2 else ""
            op_inst = plugin_manager.get_operator(p_name, f_name) if f_name else plugin_manager.get_operator(p_name)
            if op_inst is not None:
                discovered_plugins.append(
                    {
                        "key": op_key,
                        "plugin": p_name,
                        "function": f_name,
                        "description": getattr(op_inst, "description", "") or op_key,
                        "inputs": [_port_to_dict(p) for p in op_inst.get_input_ports()],
                        "outputs": [_port_to_dict(p) for p in op_inst.get_output_ports()],
                    }
                )

    router_operators = [
        {"value": op.value, "label": _ROUTER_OPERATOR_LABELS.get(op.value, op.value)} for op in ConditionOperator
    ]

    if "LLM_Task" in operators:
        try:
            from agenarc.config import get_config

            provider_schema = operators["LLM_Task"].get("configSchema", {}).get("provider")
            if isinstance(provider_schema, dict):
                configured = list(get_config().list_providers().keys())
                existing = list(provider_schema.get("suggestions") or [])
                merged = configured + [p for p in existing if p not in configured]
                provider_schema["suggestions"] = merged
        except Exception:
            pass

    return {
        "version": CATALOG_VERSION,
        "categories": copy.deepcopy(CATEGORY_META),
        "routerOperators": router_operators,
        "portSubfields": port_subfields,
        "operators": operators,
        "plugins": discovered_plugins,
    }
