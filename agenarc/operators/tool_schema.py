"""
Tool Schema Utilities for AgenArc

Converts IOperator instances, plugin operators, and explicit tool declarations
into OpenAI/Anthropic-compatible function tool schemas and resolves tool call names.
"""

import ast
import contextlib
import json
import logging
import re
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from agenarc.operators.operator import IOperator

logger = logging.getLogger(__name__)

_PORT_TO_JSON_SCHEMA_TYPE: dict[str, str] = {
    "string": "string",
    "number": "number",
    "boolean": "boolean",
    "object": "object",
    "array": "array",
}

_SAFE_TOOL_NAME_RE = re.compile(r"[^a-zA-Z0-9_-]")

# Spec type markers that identify a single tool declaration (as opposed to a
# {tool_name: spec} mapping).
_SINGLE_SPEC_TYPES = {"function", "plugin", "builtin", "script"}

_EMPTY_PARAMETERS: dict[str, Any] = {"type": "object", "properties": {}}


def tool(
    func: Any = None,
    description: str | None = None,
    *,
    name: str | None = None,
) -> Any:
    """
    Lightweight decorator marking a Python function as an AgenArc LLM tool.

    Works both when imported explicitly in IDE-checked scripts (`from agenarc.operators.tool_schema import tool`)
    and as an auto-injected built-in inside `Script_Node` scripts.

    Usage:
        @tool
        def get_weather(city: str) -> dict: ...

        @tool("run_pwsh", description="Execute PowerShell command")
        def pwsh(command: str) -> str: ...
    """
    if isinstance(func, str):
        custom_name = func
        custom_desc = description

        def _named_wrapper(fn: Any) -> Any:
            fn._agenarc_tool_meta = {
                "name": custom_name or getattr(fn, "__name__", ""),
                "description": custom_desc,
            }
            return fn

        return _named_wrapper

    def _wrapper(fn: Any) -> Any:
        fn._agenarc_tool_meta = {
            "name": name or getattr(fn, "__name__", ""),
            "description": description,
        }
        return fn

    if callable(func):
        return _wrapper(func)
    return _wrapper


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


def _normalize_function_schema(fn: dict[str, Any], name_override: str | None = None) -> dict[str, Any]:
    """
    Normalize a function object so it is always valid for OpenAI/Anthropic tool calling.

    Handles the common hand-written mistake of putting `properties`/`required` directly
    on the function object instead of nesting them under `parameters`.
    """
    normalized = dict(fn)
    if name_override:
        normalized["name"] = sanitize_tool_name(name_override)
    else:
        normalized["name"] = sanitize_tool_name(str(normalized.get("name", "tool")))

    loose_properties = normalized.pop("properties", None)
    loose_required = normalized.pop("required", None)

    parameters = normalized.get("parameters")
    if not isinstance(parameters, dict):
        parameters = {}

    if not parameters.get("properties") and isinstance(loose_properties, dict):
        # Strip misplaced schema-level metadata (e.g. `"type": "object"`) inside `properties`
        clean_props = {k: v for k, v in loose_properties.items() if isinstance(v, dict)}
        parameters = {"type": "object", "properties": clean_props}
        if loose_required is not None:
            parameters["required"] = loose_required

    parameters.setdefault("type", "object")
    parameters.setdefault("properties", {})
    normalized["parameters"] = parameters
    return normalized


def _dict_spec_to_tool_schema(spec: dict[str, Any], name_override: str | None = None) -> dict[str, Any]:
    """Normalize a manual dict tool spec into OpenAI function tool schema."""
    if spec.get("type") == "function" and isinstance(spec.get("function"), dict):
        return {"type": "function", "function": _normalize_function_schema(spec["function"], name_override)}

    # Shorthand: {"name": ..., "description": ..., "parameters": {...}}
    raw_name = name_override or str(spec.get("name", "tool"))
    fn_payload: dict[str, Any] = {
        "name": raw_name,
        "description": str(spec.get("description", "")),
    }
    if "parameters" in spec:
        fn_payload["parameters"] = spec.get("parameters")
    if "properties" in spec:
        fn_payload["properties"] = spec.get("properties")
    if "required" in spec:
        fn_payload["required"] = spec.get("required")
    return {
        "type": "function",
        "function": _normalize_function_schema(fn_payload),
    }


def _is_single_tool_schema(value: dict[str, Any]) -> bool:
    """Detect a single tool declaration instead of a {tool_name: spec} mapping."""
    spec_type = value.get("type")
    if isinstance(spec_type, str) and spec_type in _SINGLE_SPEC_TYPES:
        return True
    if isinstance(value.get("function"), dict) and "name" not in value:
        return True
    return isinstance(value.get("parameters"), dict) or isinstance(value.get("properties"), dict)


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


_PY_TYPE_TO_JSON_SCHEMA: dict[str, str] = {
    "str": "string",
    "int": "integer",
    "float": "number",
    "bool": "boolean",
    "list": "array",
    "tuple": "array",
    "set": "array",
    "dict": "object",
}

_DOCSTRING_SECTION_RE = re.compile(
    r"^\s*(?:Args|Arguments|Parameters|Params|Returns|Return|Raises|Yields|Examples|Note|Notes)\s*:\s*$",
    re.IGNORECASE,
)
_GOOGLE_PARAM_RE = re.compile(r"^\s{2,}([a-zA-Z_][a-zA-Z0-9_]*)\s*(?:\([^)]*\))?\s*:\s*(.+)$")
_SPHINX_PARAM_RE = re.compile(r"^\s*:param\s+(?:[^:]+\s+)?([a-zA-Z_][a-zA-Z0-9_]*)\s*:\s*(.+)$")


def _parse_docstring(docstring: str | None) -> tuple[str, dict[str, str]]:
    """Extract summary description and per-parameter descriptions from a Python docstring."""
    if not docstring:
        return "", {}

    lines = docstring.splitlines()
    summary_lines: list[str] = []
    summary_done = False
    param_docs: dict[str, str] = {}
    in_args_section = False
    current_param: str | None = None

    for line in lines:
        stripped = line.strip()

        sphinx_match = _SPHINX_PARAM_RE.match(line)
        if sphinx_match:
            in_args_section = False
            summary_done = True
            current_param = sphinx_match.group(1)
            param_docs[current_param] = sphinx_match.group(2).strip()
            continue

        if _DOCSTRING_SECTION_RE.match(line):
            header = stripped.rstrip(":").lower()
            in_args_section = header in {"args", "arguments", "parameters", "params"}
            summary_done = True
            current_param = None
            continue

        if in_args_section:
            param_match = _GOOGLE_PARAM_RE.match(line)
            if param_match:
                current_param = param_match.group(1)
                param_docs[current_param] = param_match.group(2).strip()
            elif current_param and stripped:
                param_docs[current_param] = f"{param_docs[current_param]} {stripped}".strip()
            continue

        if not summary_done:
            if stripped and not stripped.startswith((":return", ":rtype", ":raises")):
                summary_lines.append(stripped)
            elif summary_lines and not stripped:
                # Stop summary at first blank line after opening paragraph, but keep scanning Args/:param
                summary_done = True

    return " ".join(summary_lines).strip(), param_docs


def _annotation_to_json_schema(ann: ast.expr | None) -> tuple[dict[str, Any], bool]:
    """
    Convert a Python AST type annotation node into (json_schema_dict, is_optional).
    """
    if ann is None:
        return {}, False

    if isinstance(ann, ast.Constant) and ann.value is None:
        return {}, True

    if isinstance(ann, ast.Name):
        json_type = _PY_TYPE_TO_JSON_SCHEMA.get(ann.id)
        return ({"type": json_type} if json_type else {}), False

    if isinstance(ann, ast.Attribute):
        json_type = _PY_TYPE_TO_JSON_SCHEMA.get(ann.attr.lower())
        return ({"type": json_type} if json_type else {}), False

    # PEP 604 union: T | None
    if isinstance(ann, ast.BinOp) and isinstance(ann.op, ast.BitOr):
        left_schema, left_opt = _annotation_to_json_schema(ann.left)
        right_schema, right_opt = _annotation_to_json_schema(ann.right)
        if right_opt and not left_opt:
            return left_schema, True
        if left_opt and not right_opt:
            return right_schema, True
        return left_schema or right_schema, left_opt or right_opt

    if isinstance(ann, ast.Subscript):
        base_name = ""
        if isinstance(ann.value, ast.Name):
            base_name = ann.value.id
        elif isinstance(ann.value, ast.Attribute):
            base_name = ann.value.attr

        slice_node = ann.slice
        if base_name == "Optional":
            inner, _ = _annotation_to_json_schema(slice_node)
            return inner, True

        if base_name == "Union" and isinstance(slice_node, ast.Tuple):
            non_none = [elt for elt in slice_node.elts if not (isinstance(elt, ast.Constant) and elt.value is None)]
            is_opt = len(non_none) < len(slice_node.elts)
            if non_none:
                inner, inner_opt = _annotation_to_json_schema(non_none[0])
                return inner, is_opt or inner_opt
            return {}, is_opt

        if base_name == "Literal":
            raw_elts = slice_node.elts if isinstance(slice_node, ast.Tuple) else [slice_node]
            values: list[Any] = []
            for elt in raw_elts:
                with contextlib.suppress(ValueError, SyntaxError):
                    values.append(ast.literal_eval(elt))
            schema: dict[str, Any] = {}
            if values:
                first = values[0]
                if isinstance(first, bool):
                    schema["type"] = "boolean"
                elif isinstance(first, int):
                    schema["type"] = "integer"
                elif isinstance(first, float):
                    schema["type"] = "number"
                elif isinstance(first, str):
                    schema["type"] = "string"
                schema["enum"] = values
            return schema, False

        if base_name in {"list", "List", "Sequence", "Iterable", "tuple", "Tuple", "set", "Set"}:
            item_node = slice_node.elts[0] if isinstance(slice_node, ast.Tuple) and slice_node.elts else slice_node
            item_schema, _ = _annotation_to_json_schema(item_node)
            schema = {"type": "array"}
            if item_schema:
                schema["items"] = item_schema
            return schema, False

        if base_name in {"dict", "Dict", "Mapping"}:
            return {"type": "object"}, False

    return {}, False


def _extract_tool_decorator(func_node: ast.FunctionDef | ast.AsyncFunctionDef) -> dict[str, Any] | None:
    """Return metadata dict if function has a `@tool` / `@tool(...)` decorator, else None."""
    for dec in func_node.decorator_list:
        if isinstance(dec, ast.Name) and dec.id == "tool":
            return {}
        if isinstance(dec, ast.Attribute) and dec.attr == "tool":
            return {}
        if isinstance(dec, ast.Call):
            fn = dec.func
            is_tool = (isinstance(fn, ast.Name) and fn.id == "tool") or (
                isinstance(fn, ast.Attribute) and fn.attr == "tool"
            )
            if is_tool:
                meta: dict[str, Any] = {}
                if dec.args:
                    try:
                        val = ast.literal_eval(dec.args[0])
                        if isinstance(val, str):
                            meta["name"] = val
                    except (ValueError, SyntaxError):
                        pass
                if len(dec.args) >= 2:
                    try:
                        val = ast.literal_eval(dec.args[1])
                        if isinstance(val, str):
                            meta["description"] = val
                    except (ValueError, SyntaxError):
                        pass
                for kw in dec.keywords:
                    if kw.arg in {"name", "description"}:
                        try:
                            val = ast.literal_eval(kw.value)
                            if isinstance(val, str):
                                meta[kw.arg] = val
                        except (ValueError, SyntaxError):
                            pass
                return meta
    return None


def extract_tool_schemas_from_python(source: str, include_private: bool = False) -> list[dict[str, Any]]:
    """
    Statically extract OpenAI-compatible function tool schemas from Python source code.

    - If any top-level function is decorated with `@tool`, only `@tool`-decorated
      functions are exported (so helper functions stay private).
    - Otherwise, all top-level public functions (not starting with `_`) are exported.
    - Uses `ast` only; never executes the script.
    """
    try:
        tree = ast.parse(source)
    except SyntaxError as exc:
        logger.warning("Could not parse Python tool source for schema extraction: %s", exc)
        return []

    top_funcs = [node for node in tree.body if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef))]
    if not top_funcs:
        return []

    decorated = [(fn, meta) for fn in top_funcs if (meta := _extract_tool_decorator(fn)) is not None]
    targets: list[tuple[ast.FunctionDef | ast.AsyncFunctionDef, dict[str, Any]]] = decorated or [
        (fn, {}) for fn in top_funcs if include_private or not fn.name.startswith("_")
    ]

    def _add_arg(
        arg: ast.arg,
        default_expr: ast.expr | None,
        param_docs: dict[str, str],
        properties: dict[str, Any],
        required: list[str],
    ) -> None:
        if arg.arg in {"self", "cls"}:
            return
        prop, is_opt = _annotation_to_json_schema(arg.annotation)
        if arg.arg in param_docs:
            prop["description"] = param_docs[arg.arg]
        if default_expr is not None:
            with contextlib.suppress(ValueError, SyntaxError):
                default_val = ast.literal_eval(default_expr)
                if default_val is not None:
                    prop["default"] = default_val
        elif not is_opt:
            required.append(arg.arg)
        properties[arg.arg] = prop

    schemas: list[dict[str, Any]] = []
    for fn, meta in targets:
        summary, param_docs = _parse_docstring(ast.get_docstring(fn))
        raw_name = meta.get("name") or fn.name
        description = meta.get("description") if "description" in meta else summary

        all_args = list(fn.args.posonlyargs) + list(fn.args.args)
        num_defaults = len(fn.args.defaults)
        default_start = len(all_args) - num_defaults

        properties: dict[str, Any] = {}
        required: list[str] = []

        for idx, arg in enumerate(all_args):
            default_expr = fn.args.defaults[idx - default_start] if idx >= default_start else None
            _add_arg(arg, default_expr, param_docs, properties, required)

        for kw_arg, kw_default in zip(fn.args.kwonlyargs, fn.args.kw_defaults, strict=False):
            _add_arg(kw_arg, kw_default, param_docs, properties, required)

        parameters: dict[str, Any] = {"type": "object", "properties": properties}
        if required:
            parameters["required"] = required

        schemas.append(
            {
                "type": "function",
                "function": {
                    "name": sanitize_tool_name(raw_name),
                    "description": description or raw_name,
                    "parameters": parameters,
                },
            }
        )

    return schemas


def _looks_like_python_tools(text: str) -> bool:
    """Heuristic check for Python source containing function definitions."""
    return bool(re.search(r"(?m)^(?:async\s+)?def\s+[a-zA-Z_][a-zA-Z0-9_]*\s*\(", text))


def _parse_json_tools(text: str) -> Any:
    """Parse a JSON tool declaration string; return None when the text is not JSON."""
    stripped = text.strip()
    if not stripped or stripped[0] not in "{[":
        return None
    try:
        return json.loads(stripped)
    except json.JSONDecodeError as exc:
        logger.warning("Could not parse JSON tool schema: %s", exc)
        return None


def resolve_tool_schemas(
    tools_spec: Any,
    plugin_manager: Any = None,
    operator_registry: dict[str, Any] | None = None,
) -> list[dict[str, Any]]:
    """
    Resolve diverse tool specifications into normalized OpenAI function tool schemas.

    Supported formats for `tools_spec`:
    - JSON string holding any of the shapes below (e.g. content read from
      `agrc://tools.json` by the engine's VFS resolver)
    - a single schema dict: `{"type": "function", "function": {...}}`,
      `{"name": ..., "parameters": ...}`, or a single `plugin`/`builtin`/`script` ref
    - list of:
      - OpenAI schema dict: `{"type": "function", "function": {...}}`
      - Shorthand schema dict: `{"name": ..., "description": ..., "parameters": ...}`
      - Plugin ref dict: `{"type": "plugin", "plugin": "p", "function": "f", "name": ...}`
      - Builtin ref dict: `{"type": "builtin", "node_type": "Asset_Reader", "name": ...}`
      - String shorthand: `"plugin:p.f"`, `"plugin:p.*"`, `"plugin:*"`, `"builtin:Asset_Reader"`, or `"p.f"`
    - dict mapping tool_name -> tool spec dict
    """
    if not tools_spec:
        return []

    if isinstance(tools_spec, str):
        stripped = tools_spec.strip()
        if stripped.startswith("agrc://"):
            logger.warning(
                "Tool schema %r was not resolved to file content. Check that manifest.json permissions "
                'grant read access, e.g. {"permissions": {"tools.json": "r--"}}.',
                stripped,
            )
            return []
        parsed = _parse_json_tools(stripped)
        if parsed is not None:
            return resolve_tool_schemas(parsed, plugin_manager, operator_registry)
        if _looks_like_python_tools(stripped):
            return extract_tool_schemas_from_python(stripped)
        tools_spec = [stripped]

    if isinstance(tools_spec, dict):
        if isinstance(tools_spec.get("tools"), list) and len(tools_spec) == 1:
            tools_spec = tools_spec["tools"]
        elif _is_single_tool_schema(tools_spec):
            tools_spec = [tools_spec]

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
            elif _looks_like_python_tools(entry):
                for s in extract_tool_schemas_from_python(entry):
                    _add(s)
            elif entry.strip().startswith(("{", "[")):
                parsed_entry = _parse_json_tools(entry)
                if parsed_entry is not None:
                    for s in resolve_tool_schemas(parsed_entry, plugin_manager, operator_registry):
                        _add(s)
            elif "." in entry and "\n" not in entry:
                p_name, f_name = entry.split(".", 1)
                for s in _resolve_plugin_tools(plugin_manager, p_name, f_name, alias=alias):
                    _add(s)
            elif entry == "*":
                for s in _resolve_plugin_tools(plugin_manager, "*", "*", alias=None):
                    _add(s)
            else:
                parsed_entry = _parse_json_tools(entry)
                if parsed_entry is not None:
                    for s in resolve_tool_schemas(parsed_entry, plugin_manager, operator_registry):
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
