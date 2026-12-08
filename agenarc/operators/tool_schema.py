"""
Tool Schema Utilities for AgenArc

Converts IOperator instances, plugin operators, and explicit tool declarations
into OpenAI/Anthropic-compatible function tool schemas and resolves tool call names.
"""

import json
import re
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from agenarc.operators.operator import IOperator

_PORT_TO_JSON_SCHEMA_TYPE: dict[str, str] = {
    "string": "string",
    "number": "number",
    "boolean": "boolean",
    "object": "object",
    "array": "array",
}

_SAFE_TOOL_NAME_RE = re.compile(r"[^a-zA-Z0-9_-]")


def sanitize_tool_name(name: str) -> str:
    """Convert an operator/plugin name (e.g. 'weather.get') into a valid LLM tool name ('weather__get')."""
    if "." in name:
        name = name.replace(".", "__")
    sanitized = _SAFE_TOOL_NAME_RE.sub("_", name).strip("_")
    return sanitized or "tool"


def serialize_tool_output(value: Any) -> str:
    """Serialize any tool return value to a string suitable for role='tool' messages."""
    if value is None:
        return ""
    if isinstance(value, str):
        return value
    try:
        return json.dumps(value, ensure_ascii=False, default=str)
    except (TypeError, ValueError):
        return str(value)


def operator_to_tool_schema(
    operator: "IOperator",
    tool_name: str | None = None,
    description: str | None = None,
) -> dict[str, Any]:
    """
    Build an OpenAI-compatible function tool schema from an IOperator instance.

    Args:
        operator: Operator instance whose input ports define parameters.
        tool_name: Optional override for the exposed function name.
        description: Optional override for the tool description.
    """
    raw_name = str(tool_name or getattr(operator, "name", "tool"))
    safe_name = sanitize_tool_name(raw_name)
    desc = description if description is not None else (getattr(operator, "description", "") or raw_name)

    properties: dict[str, Any] = {}
    required: list[str] = []

    for port in operator.get_input_ports():
        prop: dict[str, Any] = {}
        json_type = _PORT_TO_JSON_SCHEMA_TYPE.get(port.type)
        if json_type:
            prop["type"] = json_type
        if port.description:
            prop["description"] = port.description
        if port.default is not None:
            prop["default"] = port.default
        else:
            required.append(port.name)
        properties[port.name] = prop

    parameters: dict[str, Any] = {
        "type": "object",
        "properties": properties,
    }
    if required:
        parameters["required"] = required

    return {
        "type": "function",
        "function": {
            "name": safe_name,
            "description": desc,
            "parameters": parameters,
        },
    }


def _dict_spec_to_tool_schema(spec: dict[str, Any], name_override: str | None = None) -> dict[str, Any]:
    """Normalize a manual dict tool spec into OpenAI function tool schema."""
    if spec.get("type") == "function" and isinstance(spec.get("function"), dict):
        fn = dict(spec["function"])
        if name_override:
            fn["name"] = sanitize_tool_name(name_override)
        else:
            fn["name"] = sanitize_tool_name(str(fn.get("name", "tool")))
        fn.setdefault("parameters", {"type": "object", "properties": {}})
        return {"type": "function", "function": fn}

    # Shorthand: {"name": ..., "description": ..., "parameters": {...}}
    raw_name = name_override or str(spec.get("name", "tool"))
    fn_obj: dict[str, Any] = {
        "name": sanitize_tool_name(raw_name),
        "description": str(spec.get("description", "")),
        "parameters": spec.get("parameters") or {"type": "object", "properties": {}},
    }
    return {"type": "function", "function": fn_obj}


def _resolve_plugin_tools(
    plugin_manager: Any,
    plugin_name: str,
    function_name: str = "",
    alias: str | None = None,
    description: str | None = None,
) -> list[dict[str, Any]]:
    """Resolve one or wildcard (*) operators from PluginManager into tool schemas."""
    if plugin_manager is None:
        return []

    if function_name and function_name != "*":
        op = plugin_manager.get_operator(plugin_name, function_name)
        if op is None:
            return []
        tname = alias or f"{plugin_name}__{function_name}"
        return [operator_to_tool_schema(op, tool_name=tname, description=description)]

    # Wildcard or plugin-level: match all operators belonging to plugin_name
    schemas: list[dict[str, Any]] = []
    prefix = f"{plugin_name}."
    for op_key in plugin_manager.list_operators():
        if plugin_name == "*" or op_key == plugin_name or op_key.startswith(prefix):
            parts = op_key.split(".", 1)
            op = (
                plugin_manager.get_operator(parts[0], parts[1])
                if len(parts) == 2
                else plugin_manager.get_operator(op_key)
            )
            if op is not None:
                schemas.append(operator_to_tool_schema(op, tool_name=op_key, description=description))
    return schemas


def _resolve_builtin_operator(node_type: str, operator_registry: dict[str, Any] | None) -> "IOperator | None":
    """Instantiate a built-in operator class from registry dict or default registry."""
    if operator_registry and node_type in operator_registry:
        op_cls = operator_registry[node_type]
        if op_cls is not None:
            return op_cls() if isinstance(op_cls, type) else op_cls
    from agenarc.operators.registry import get_default_registry

    return get_default_registry().create(node_type)


def resolve_tool_schemas(
    tools_spec: Any,
    plugin_manager: Any = None,
    operator_registry: dict[str, Any] | None = None,
) -> list[dict[str, Any]]:
    """
    Resolve diverse tool specifications into normalized OpenAI function tool schemas.

    Supported formats for `tools_spec`:
    - list of:
      - OpenAI schema dict: `{"type": "function", "function": {...}}`
      - Shorthand schema dict: `{"name": ..., "description": ..., "parameters": ...}`
      - Plugin ref dict: `{"type": "plugin", "plugin": "p", "function": "f", "name": ...}`
      - Builtin ref dict: `{"type": "builtin", "node_type": "Asset_Reader", "name": ...}`
      - String shorthand: `"plugin:p.f"`, `"plugin:p.*"`, `"plugin:*"`, `"builtin:Asset_Reader"`, or `"p.f"`
    - dict mapping tool_name -> tool spec dict (e.g. same format used by Tool_Executor config)
    """
    if not tools_spec:
        return []

    items: list[tuple[str | None, Any]] = []
    if isinstance(tools_spec, dict):
        items = [(str(k), v) for k, v in tools_spec.items()]
    elif isinstance(tools_spec, list):
        items = [(None, v) for v in tools_spec]
    else:
        return []

    schemas: list[dict[str, Any]] = []
    seen_names: set[str] = set()

    def _add(schema: dict[str, Any]) -> None:
        name = schema.get("function", {}).get("name", "")
        if name and name not in seen_names:
            seen_names.add(name)
            schemas.append(schema)

    for alias, entry in items:
        if isinstance(entry, str):
            if entry.startswith("plugin:"):
                ref = entry[len("plugin:") :]
                p_name, _, f_name = ref.partition(".")
                for s in _resolve_plugin_tools(plugin_manager, p_name, f_name, alias=alias):
                    _add(s)
            elif entry.startswith("builtin:"):
                node_type = entry[len("builtin:") :]
                op = _resolve_builtin_operator(node_type, operator_registry)
                if op is not None:
                    _add(operator_to_tool_schema(op, tool_name=alias or node_type))
            elif "." in entry:
                p_name, f_name = entry.split(".", 1)
                for s in _resolve_plugin_tools(plugin_manager, p_name, f_name, alias=alias):
                    _add(s)
            elif entry == "*":
                for s in _resolve_plugin_tools(plugin_manager, "*", "*", alias=None):
                    _add(s)
            continue

        if not isinstance(entry, dict):
            continue

        entry_type = entry.get("type", "")
        if entry_type == "plugin":
            p_name = str(entry.get("plugin", ""))
            f_name = str(entry.get("function", ""))
            desc = entry.get("description")
            tname = alias or entry.get("name")
            for s in _resolve_plugin_tools(plugin_manager, p_name, f_name, alias=tname, description=desc):
                _add(s)
        elif entry_type == "builtin":
            node_type = str(entry.get("node_type") or entry.get("operator") or "")
            op = _resolve_builtin_operator(node_type, operator_registry)
            if op is not None:
                _add(
                    operator_to_tool_schema(
                        op,
                        tool_name=alias or entry.get("name") or node_type,
                        description=entry.get("description"),
                    )
                )
        elif entry_type == "script":
            raw_name = alias or str(entry.get("name", "script_tool"))
            _add(
                _dict_spec_to_tool_schema(
                    {
                        "name": raw_name,
                        "description": entry.get("description", "Execute script tool"),
                        "parameters": entry.get(
                            "parameters",
                            {"type": "object", "properties": {"input": {"type": "string"}}},
                        ),
                    },
                    name_override=raw_name,
                )
            )
        else:
            _add(_dict_spec_to_tool_schema(entry, name_override=alias))

    return schemas
