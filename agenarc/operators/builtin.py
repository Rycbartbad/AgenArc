"""
Built-in Operators

Core operators that are always available:
- Trigger: Entry point for graph execution
- Storage: Read/write to persistent storage
- Script_Node: Execute inline Python scripts
- Log_Node: Output values for debugging
- Router: Conditional branching
"""

import asyncio
import functools
import inspect
import json
import logging
from pathlib import Path
from typing import Any

logger = logging.getLogger(__name__)

from agenarc.engine.evaluator import ASTEvaluator
from agenarc.engine.state import ExecutionContext
from agenarc.operators.operator import IOperator
from agenarc.operators.tool_schema import sanitize_tool_name, serialize_tool_output
from agenarc.protocol.schema import MemoryMode, Port


class TriggerOperator(IOperator):
    """
    Trigger operator - entry point for graph execution.

    Generates the initial payload that starts the graph execution.
    Supports both manual triggering and event-driven triggering.

    Event-driven mode (from event plugins):
        Event data is passed as initial_inputs to engine.execute()
        and stored in context as payload.

    Outputs:
        payload: Primary input data (event message/data or manual payload)
        meta: Generic event metadata envelope. Core fields:
              (source, event_type, timestamp, session_id, raw),
              plus automatic pass-through of all fields from initial_inputs['meta']
              and flat event keys.

    Usage:
        # Event-driven: event plugin passes standardized event
        {
            "source": "qq",
            "user_id": 123456,
            "group_id": 789012,
            "message": "Hello",
            "raw": {...}
        }

        # Manual triggering via --input
        {"payload": "Hello"}
    """

    @property
    def name(self) -> str:
        return "builtin.trigger"

    @property
    def description(self) -> str:
        return "Entry point trigger for graph execution"

    def get_input_ports(self) -> list[Port]:
        return []

    def get_output_ports(self) -> list[Port]:
        return [
            Port(name="payload", type="any", description="Initial payload (event data or manual input)"),
            Port(
                name="meta",
                type="object",
                description=(
                    "Generic event metadata "
                    "(source, event_type, timestamp, session_id, raw, plus custom pass-through fields)"
                ),
            ),
        ]

    async def execute(self, inputs: dict[str, Any], context: ExecutionContext) -> dict[str, Any]:
        import time

        raw_payload = context.get("payload")
        explicit_meta = context.get("meta")
        explicit_meta_dict = dict(explicit_meta) if isinstance(explicit_meta, dict) else {}

        def _pick(key: str, default: Any = None) -> Any:
            if key in explicit_meta_dict and explicit_meta_dict[key] is not None:
                return explicit_meta_dict[key]
            if isinstance(raw_payload, dict) and key in raw_payload and raw_payload[key] is not None:
                return raw_payload[key]
            val = context.get(key)
            return val if val is not None else default

        if isinstance(raw_payload, dict):
            payload: Any = raw_payload
            default_raw: Any = raw_payload.get("raw", raw_payload)
            default_message: Any = _pick("message")
        else:
            event_message = context.get("message")
            payload = (
                raw_payload
                if raw_payload is not None and raw_payload != ""
                else (event_message if event_message is not None else {})
            )
            default_raw = explicit_meta_dict.get("raw", context.get("raw"))
            default_message = event_message if event_message is not None else raw_payload

        source = _pick("source", "manual")
        event_type = _pick("event_type") or _pick("message_type") or str(source)
        timestamp = _pick("timestamp")
        if timestamp is None:
            timestamp = time.time()

        meta: dict[str, Any] = {
            "source": source,
            "event_type": event_type,
            "timestamp": timestamp,
            "session_id": _pick("session_id") or getattr(context, "session_id", "default"),
            "raw": default_raw,
        }
        if default_message is not None:
            meta["message"] = default_message

        # Pass through all custom keys from explicit initial_inputs['meta']
        for k, v in explicit_meta_dict.items():
            if k not in meta:
                meta[k] = v

        # Pass through flat custom event keys seeded on global/run context (e.g. hotkey, headers, channel),
        # while excluding engine-internal state keys (execution_id, graph_id, nodes.*, etc.).
        reserved_keys = {
            "payload",
            "meta",
            "session_id",
            "iteration",
            "execution_id",
            "graph_id",
            "node_outputs",
            "nodeOutputs",
        }

        def _is_engine_internal_key(key: Any) -> bool:
            s = str(key)
            return s.startswith("_") or s.startswith("nodes.") or s in reserved_keys

        try:
            for k, v in context.keys_items() if hasattr(context, "keys_items") else []:
                if not _is_engine_internal_key(k) and k not in meta:
                    meta[k] = v
        except Exception:
            pass
        # Also inspect state global keys when ExecutionContext wraps StateManager (or context is StateManager)
        state_mgr = getattr(context, "_state", context)
        if state_mgr is not None and hasattr(state_mgr, "_global"):
            for k, v in state_mgr._global.items():
                if not _is_engine_internal_key(k) and k not in meta:
                    meta[k] = v

        return {"payload": payload, "meta": meta}


class Storage_Operator(IOperator):
    """
    Memory I/O operator - scoped, namespaced persistent KV storage.

    Modes:
    - read: Read key (returns default and success=False if missing/expired)
    - write: Persist value under key
    - append: Append item to list (or suffix to string); creates [value] if missing
    - merge: Shallow-merge dict into existing dict; creates dict if missing
    - delete: Remove key (returns success=True if key existed)
    - list: List non-expired keys in namespace matching prefix (via key input/config)

    Scopes:
    - agent (default): Shared across all sessions of the same agent
    - session: Isolated per agent + session_id
    - ephemeral: In-memory only (not persisted to disk)
    """

    def __init__(self):
        self._fallback_store = None

    @property
    def name(self) -> str:
        return "builtin.storage"

    @property
    def description(self) -> str:
        return "Read, write, append, merge, delete, or list scoped persistent agent memory"

    def get_input_ports(self) -> list[Port]:
        return [
            Port(name="key", type="string", description="Storage key (or prefix for list mode)", default=""),
            Port(name="value", type="any", description="Value to write/append/merge", default=None),
            Port(name="default", type="any", description="Fallback value when read misses", default=None),
        ]

    def get_output_ports(self) -> list[Port]:
        return [
            Port(name="value", type="any", description="Read/written value or matched key list"),
            Port(name="success", type="boolean", description="Whether the operation succeeded / key was found"),
        ]

    def _resolve_store(self, context: ExecutionContext):
        state = getattr(context, "_state", context)
        store = getattr(state, "_memory_store", None)
        if store is not None:
            return store
        if self._fallback_store is None:
            from agenarc.engine.memory_store import MemoryStore

            self._fallback_store = MemoryStore()
        return self._fallback_store

    async def execute(self, inputs: dict[str, Any], context: ExecutionContext) -> dict[str, Any]:
        node_config = context.get("_node_config", {})
        mode = str(node_config.get("mode", MemoryMode.READ.value))
        scope = str(node_config.get("scope", "agent"))
        namespace = str(node_config.get("namespace", "default"))
        ttl = node_config.get("ttl", 0)
        transactional = bool(node_config.get("transactional", False))

        raw_key = inputs.get("key")
        key = raw_key if (raw_key is not None and raw_key != "") else node_config.get("key", "")
        value = inputs.get("value")
        default = inputs.get("default")

        agent_id = str(context.get("_agent_id") or "default")
        session_id = str(getattr(context, "session_id", None) or context.get("session_id") or "default")

        if context.get("_dry_run") and mode not in ("read", "list"):
            return {"value": value, "success": True}

        store = self._resolve_store(context)
        result_val, ok = store.execute(
            mode=mode,
            key=key,
            value=value,
            default=default,
            scope=scope,
            namespace=namespace,
            agent_id=agent_id,
            session_id=session_id,
            ttl=ttl,
            transactional=transactional,
        )
        return {"value": result_val, "success": ok}


def _merge_unique_keys(target: list[str], keys: list[str]) -> list[str]:
    seen = set(target)
    for k in keys:
        if isinstance(k, str):
            ks = k.strip()
            if ks and "." not in ks and ks not in seen:
                seen.add(ks)
                target.append(ks)
    return target


def _extract_dict_keys_from_expr(
    expr: Any,
    var_dicts: dict[str, list[str]],
    fn_dicts: dict[str, list[str]],
) -> list[str] | None:
    """Return ordered literal string keys if `expr` statically produces a dict, else None."""
    import ast

    if isinstance(expr, ast.Dict):
        keys: list[str] = []
        for k, v in zip(expr.keys, expr.values, strict=True):
            if k is None:
                # Dict unpacking {**other}
                nested = _extract_dict_keys_from_expr(v, var_dicts, fn_dicts)
                if nested:
                    _merge_unique_keys(keys, nested)
            elif isinstance(k, ast.Constant) and isinstance(k.value, str):
                _merge_unique_keys(keys, [k.value])
        return keys

    if isinstance(expr, ast.Call):
        if isinstance(expr.func, ast.Name):
            fn_name = expr.func.id
            if fn_name == "dict":
                keys = []
                if expr.args:
                    first = _extract_dict_keys_from_expr(expr.args[0], var_dicts, fn_dicts)
                    if first:
                        _merge_unique_keys(keys, first)
                for kw in expr.keywords:
                    if kw.arg:
                        _merge_unique_keys(keys, [kw.arg])
                    elif kw.arg is None:
                        nested = _extract_dict_keys_from_expr(kw.value, var_dicts, fn_dicts)
                        if nested:
                            _merge_unique_keys(keys, nested)
                return keys
            if fn_name in fn_dicts:
                return list(fn_dicts[fn_name])
        return None

    if isinstance(expr, ast.Name):
        if expr.id in var_dicts:
            return list(var_dicts[expr.id])
        return None

    if isinstance(expr, ast.IfExp):
        left = _extract_dict_keys_from_expr(expr.body, var_dicts, fn_dicts)
        right = _extract_dict_keys_from_expr(expr.orelse, var_dicts, fn_dicts)
        if left is None and right is None:
            return None
        keys = []
        if left:
            _merge_unique_keys(keys, left)
        if right:
            _merge_unique_keys(keys, right)
        return keys

    if isinstance(expr, ast.BinOp) and isinstance(expr.op, ast.BitOr):
        left = _extract_dict_keys_from_expr(expr.left, var_dicts, fn_dicts)
        right = _extract_dict_keys_from_expr(expr.right, var_dicts, fn_dicts)
        if left is None and right is None:
            return None
        keys = []
        if left:
            _merge_unique_keys(keys, left)
        if right:
            _merge_unique_keys(keys, right)
        return keys

    return None


def _is_definite_none_expr(expr: Any) -> bool:
    import ast

    return isinstance(expr, ast.Constant) and expr.value is None


def _analyze_stmt_block(
    stmts: list[Any],
    var_dicts: dict[str, list[str]],
    fn_dicts: dict[str, list[str]],
    assigned_targets: dict[str, str],
    in_branch: bool = False,
) -> None:
    """Walk a list of AST statements to track dict-typed variables and `_result`/`result`."""
    import ast

    for stmt in stmts:
        if isinstance(stmt, (ast.FunctionDef, ast.AsyncFunctionDef)):
            local_vars: dict[str, list[str]] = {}
            ret_keys: list[str] = []
            has_dict_ret = False
            for sub in ast.walk(stmt):
                if isinstance(sub, ast.Assign):
                    for tgt in sub.targets:
                        if isinstance(tgt, ast.Name):
                            k = _extract_dict_keys_from_expr(sub.value, local_vars, fn_dicts)
                            if k is not None:
                                local_vars[tgt.id] = k
                        elif (
                            isinstance(tgt, ast.Subscript)
                            and isinstance(tgt.value, ast.Name)
                            and isinstance(tgt.slice, ast.Constant)
                            and isinstance(tgt.slice.value, str)
                        ):
                            _merge_unique_keys(local_vars.setdefault(tgt.value.id, []), [tgt.slice.value])
                elif isinstance(sub, ast.Return) and sub.value is not None:
                    k = _extract_dict_keys_from_expr(sub.value, local_vars, fn_dicts)
                    if k is not None:
                        has_dict_ret = True
                        _merge_unique_keys(ret_keys, k)
            if has_dict_ret:
                fn_dicts[stmt.name] = ret_keys
            continue

        if isinstance(stmt, ast.Assign):
            val_keys = _extract_dict_keys_from_expr(stmt.value, var_dicts, fn_dicts)
            is_none_val = _is_definite_none_expr(stmt.value)
            for tgt in stmt.targets:
                if isinstance(tgt, ast.Name):
                    name = tgt.id
                    if val_keys is not None:
                        if in_branch and name in var_dicts:
                            _merge_unique_keys(var_dicts[name], val_keys)
                        else:
                            var_dicts[name] = list(val_keys)
                        assigned_targets[name] = "dict"
                    else:
                        if not in_branch:
                            var_dicts.pop(name, None)
                        if not is_none_val and not (in_branch and assigned_targets.get(name) == "dict"):
                            assigned_targets[name] = "other"
                elif (
                    isinstance(tgt, ast.Subscript)
                    and isinstance(tgt.value, ast.Name)
                    and isinstance(tgt.slice, ast.Constant)
                    and isinstance(tgt.slice.value, str)
                ):
                    name = tgt.value.id
                    _merge_unique_keys(var_dicts.setdefault(name, []), [tgt.slice.value])
                    assigned_targets[name] = "dict"
            continue

        if isinstance(stmt, ast.AnnAssign) and stmt.value is not None:
            val_keys = _extract_dict_keys_from_expr(stmt.value, var_dicts, fn_dicts)
            is_none_val = _is_definite_none_expr(stmt.value)
            if isinstance(stmt.target, ast.Name):
                name = stmt.target.id
                if val_keys is not None:
                    if in_branch and name in var_dicts:
                        _merge_unique_keys(var_dicts[name], val_keys)
                    else:
                        var_dicts[name] = list(val_keys)
                    assigned_targets[name] = "dict"
                else:
                    if not in_branch:
                        var_dicts.pop(name, None)
                    if not is_none_val and not (in_branch and assigned_targets.get(name) == "dict"):
                        assigned_targets[name] = "other"
            continue

        if isinstance(stmt, ast.Expr) and isinstance(stmt.value, ast.Call):
            call = stmt.value
            if isinstance(call.func, ast.Attribute) and isinstance(call.func.value, ast.Name):
                name = call.func.value.id
                method = call.func.attr
                if method == "update":
                    added: list[str] = []
                    if call.args:
                        arg_keys = _extract_dict_keys_from_expr(call.args[0], var_dicts, fn_dicts)
                        if arg_keys:
                            _merge_unique_keys(added, arg_keys)
                    for kw in call.keywords:
                        if kw.arg:
                            _merge_unique_keys(added, [kw.arg])
                    if added:
                        _merge_unique_keys(var_dicts.setdefault(name, []), added)
                        assigned_targets[name] = "dict"
                elif (
                    method == "setdefault"
                    and call.args
                    and isinstance(call.args[0], ast.Constant)
                    and isinstance(call.args[0].value, str)
                ):
                    _merge_unique_keys(var_dicts.setdefault(name, []), [call.args[0].value])
                    assigned_targets[name] = "dict"
            continue

        if isinstance(stmt, ast.If):
            _analyze_stmt_block(stmt.body, var_dicts, fn_dicts, assigned_targets, in_branch=True)
            _analyze_stmt_block(stmt.orelse, var_dicts, fn_dicts, assigned_targets, in_branch=True)
        elif isinstance(stmt, (ast.For, ast.AsyncFor, ast.While, ast.With, ast.AsyncWith)):
            _analyze_stmt_block(stmt.body, var_dicts, fn_dicts, assigned_targets, in_branch=True)
            if hasattr(stmt, "orelse") and stmt.orelse:
                _analyze_stmt_block(stmt.orelse, var_dicts, fn_dicts, assigned_targets, in_branch=True)
        elif isinstance(stmt, ast.Try):
            _analyze_stmt_block(stmt.body, var_dicts, fn_dicts, assigned_targets, in_branch=True)
            for handler in stmt.handlers:
                _analyze_stmt_block(handler.body, var_dicts, fn_dicts, assigned_targets, in_branch=True)
            _analyze_stmt_block(stmt.orelse, var_dicts, fn_dicts, assigned_targets, in_branch=True)
            _analyze_stmt_block(stmt.finalbody, var_dicts, fn_dicts, assigned_targets, in_branch=True)


def _annotation_to_port_type(ann: Any) -> str:
    """Map a simple Python AST type annotation to a Studio port type string."""
    import ast

    if ann is None:
        return "any"
    if isinstance(ann, ast.Name):
        return {
            "str": "string",
            "int": "number",
            "float": "number",
            "bool": "boolean",
            "dict": "object",
            "list": "array",
        }.get(ann.id, "any")
    if isinstance(ann, ast.Subscript) and isinstance(ann.value, ast.Name):
        return _annotation_to_port_type(ann.value)
    if isinstance(ann, ast.BinOp) and isinstance(ann.op, ast.BitOr):
        left = _annotation_to_port_type(ann.left)
        return left if left != "any" else _annotation_to_port_type(ann.right)
    return "any"


def infer_script_input_ports(script: str, entry_function: str | None = None) -> list[dict[str, str]]:
    """
    Statically infer input port definitions for a Script_Node configured with `function`.

    Inspects the matching top-level `def` / `async def` signature and extracts parameter
    names (excluding injected runtime parameters `inputs`, `_inputs`, `context`, `_ctx`).
    """
    import ast

    if not isinstance(script, str) or not isinstance(entry_function, str):
        return []
    fn_name = entry_function.strip()
    stripped = script.strip()
    if not fn_name or not stripped:
        return []

    try:
        tree = ast.parse(stripped)
    except SyntaxError:
        return []

    injected = {"inputs", "_inputs", "context", "_ctx"}
    for node in tree.body:
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)) and node.name == fn_name:
            ports: list[dict[str, str]] = []
            seen: set[str] = set()
            all_args = list(node.args.posonlyargs) + list(node.args.args) + list(node.args.kwonlyargs)
            for arg in all_args:
                if arg.arg in injected or arg.arg.startswith("_") or arg.arg in seen:
                    continue
                seen.add(arg.arg)
                ports.append({"name": arg.arg, "type": _annotation_to_port_type(arg.annotation)})
            return ports
    return []


def infer_script_result_keys(script: str, entry_function: str | None = None) -> list[str]:
    """
    Statically infer destructurable dictionary output keys for a Script_Node's Python code.

    Matches `Script_Node_Operator` semantics:
    - Entry function: returns literal dict keys returned by `entry_function` if specified.
    - Single expression: returns literal string keys iff the expression evaluates to a dict.
    - Statements: follows precedence `_result` (non-None) > `result` > `@tool` (list -> `[]`).
    - Returns `[]` when the script outputs a non-dict (scalar, list, `@tool` auto-dispatch, None)
      or has no statically identifiable dictionary keys.
    """
    import ast

    if not isinstance(script, str):
        return []
    stripped = script.strip()
    if not stripped:
        return []

    try:
        tree = ast.parse(stripped)
    except SyntaxError:
        return []

    if not tree.body:
        return []

    # Single-expression mode (e.g. `{"a": 1, "b": 2}` or `dict(a=1, b=2)`)
    if not entry_function and len(tree.body) == 1 and isinstance(tree.body[0], ast.Expr):
        expr_keys = _extract_dict_keys_from_expr(tree.body[0].value, {}, {})
        return expr_keys if expr_keys else []

    var_dicts: dict[str, list[str]] = {}
    fn_dicts: dict[str, list[str]] = {}
    assigned_targets: dict[str, str] = {}
    _analyze_stmt_block(tree.body, var_dicts, fn_dicts, assigned_targets, in_branch=False)

    if entry_function:
        fn_name = entry_function.strip()
        return list(fn_dicts.get(fn_name, [])) if fn_name else []

    # Precedence matches Script_Node_Operator._execute_statements: `_result` (non-None) > `result`
    if "_result" in assigned_targets:
        return list(var_dicts.get("_result", [])) if assigned_targets["_result"] == "dict" else []
    if "result" in assigned_targets:
        return list(var_dicts.get("result", [])) if assigned_targets["result"] == "dict" else []
    return []


class Script_Node_Operator(IOperator):
    """
    Script Node operator - execute inline Python scripts.

    Allows custom logic to be written directly in the graph without
    requiring a separate plugin.

    Supports:
    - Expression evaluation (returns result)
    - Statement execution (modifies context)

    Inputs:
        input: Data input from graph edges

    Outputs:
        result: Script execution result
        success: Whether execution succeeded
        error: Error message if failed

    Config:
        script: Python script/expression to execute
        timeout: Timeout in seconds
        script_trust_level: Trust level for execution
    """

    def __init__(self):
        self._timeout = 30
        self._evaluator = ASTEvaluator()

    @property
    def name(self) -> str:
        return "builtin.script_node"

    @property
    def description(self) -> str:
        return "Execute inline Python scripts with AST safety"

    def get_input_ports(self) -> list[Port]:
        return [
            Port(name="input", type="any", description="Input data from graph edges"),
        ]

    def get_output_ports(self) -> list[Port]:
        return [
            Port(name="result", type="any", description="Script execution result"),
            Port(name="success", type="boolean", description="Execution success"),
            Port(name="error", type="string", description="Error message if failed"),
        ]

    async def execute(self, inputs: dict[str, Any], context: ExecutionContext) -> dict[str, Any]:
        # Script, optional entry function, and timeout come from node config, with fallback to inputs
        node_config = context.get("_node_config", {})
        script = node_config.get("script", "") or inputs.get("script", "")
        entry_fn = str(node_config.get("function", "") or inputs.get("function", "") or "").strip() or None
        self._timeout = int(node_config.get("timeout", inputs.get("timeout", self._timeout)))

        if not script:
            return {"result": None, "success": False, "error": "Empty script"}

        # Fallback VFS/bundle resolution when Script_Node is invoked directly without executor pre-resolution
        try:
            script = self._maybe_load_bundle_script(script, context)
        except Exception as e:
            return {"result": None, "success": False, "error": str(e)}

        # Get trust level from node config
        # Default to trusted (safe statements, restricted builtins)
        # Use "developer" only explicitly for full Python access
        node_config = context.get("_node_config", {})
        explicit_trust = node_config.get("script_trust_level", None)
        trust_level = explicit_trust if explicit_trust is not None else "trusted"

        # Get resource limits from manifest permissions
        gas_budget = context.get("_gas_budget", 1000)
        max_memory_mb = context.get("_max_memory_mb", 128)

        # Build evaluation context
        eval_context = self._build_context(context, inputs)

        try:
            # Check if it's a single expression or statements
            script_stripped = script.strip()

            # Create evaluator with autonomy level and resource limits
            # Use manifest autonomy level for gas/memory limits, but trust_level controls script access
            manifest_autonomy = context.get("_manifest_autonomy_level", 1)
            evaluator = ASTEvaluator(
                autonomy_level=manifest_autonomy,
                gas_budget=gas_budget,
                max_memory_mb=max_memory_mb,
            )

            # In "locked" mode: only allow AST-based expression evaluation
            if trust_level == "locked":
                if entry_fn:
                    return {
                        "result": None,
                        "success": False,
                        "error": "Script_Node 'function' entry point requires 'trusted' or 'developer' mode.",
                    }
                if self._is_expression(script_stripped):
                    result = evaluator.evaluate(script_stripped, eval_context)
                    return {"result": result, "success": True, "error": None}
                else:
                    return {
                        "result": None,
                        "success": False,
                        "error": "Script_Node in 'locked' mode only supports expressions. "
                        "Use 'trusted' or 'developer' mode for statements.",
                    }

            # In "trusted" or "developer" mode: allow statements with restrictions
            if not entry_fn and self._is_expression(script_stripped):
                result = evaluator.evaluate(script_stripped, eval_context)
                return {"result": result, "success": True, "error": None}
            else:
                # Execute as statements (for context modifications or entry function dispatch)
                # In "developer" mode, use less restricted globals
                result = await self._execute_statements(
                    script_stripped,
                    context,
                    eval_context,
                    inputs,
                    trust_level == "developer",
                    entry_function=entry_fn,
                )
                return {"result": result, "success": True, "error": None}

        except Exception as e:
            return {"result": None, "success": False, "error": str(e)}

    def _is_expression(self, script: str) -> bool:
        """Check if script is a single expression (not statements)."""
        import ast

        # Simple heuristic: doesn't contain newlines or semicolons
        # and looks like an expression
        if "\n" in script or ";" in script:
            return False
        # Check for common statement keywords
        statement_keywords = [
            "if ",
            "for ",
            "while ",
            "def ",
            "class ",
            "return ",
            "import ",
            "try ",
            "with ",
            "as ",
            "assert ",
            "pass ",
            "break ",
            "continue ",
            "raise ",
            "yield ",
            "del ",
            "global ",
            "nonlocal ",
        ]
        for keyword in statement_keywords:
            if script.startswith(keyword):
                return False
        # Check for assignment operators
        if "=" in script:
            # Might be an assignment - try parsing as expression first
            # If it fails with SyntaxError, it's likely a statement
            try:
                ast.parse(script, mode="eval")
                return True
            except SyntaxError:
                return False
        return True

    def _build_context(self, context: ExecutionContext, inputs: dict[str, Any] | None = None) -> dict[str, Any]:
        """Build context dictionary for evaluation."""
        # Get relevant values from execution context
        eval_context: dict[str, Any] = {
            # Access to context values
            "context": context,
            # Loop variables if available
        }

        # Add node inputs from graph edges
        if inputs:
            eval_context["inputs"] = inputs
            # Also add inputs directly to eval_context for convenience
            for key, value in inputs.items():
                eval_context[key] = value

        return eval_context

    @staticmethod
    def _maybe_load_bundle_script(script: str, context: ExecutionContext) -> str:
        """Load a bundle-relative or agrc:// .py script if not already resolved by the engine."""
        if not isinstance(script, str):
            return script
        stripped = script.strip()
        if not stripped or "\n" in stripped or ";" in stripped:
            return script
        rel_path: str | None = None
        if stripped.startswith("agrc://"):
            rel_path = stripped[len("agrc://") :].lstrip("/")
        elif stripped.endswith(".py") and not any(ch in stripped for ch in ("(", ")", "=", " ")):
            rel_path = stripped.lstrip("/")
        if not rel_path:
            return script
        bundle_path = context.get("_bundle_path")
        if not bundle_path:
            return script
        root = Path(str(bundle_path)).resolve()
        candidate = (root / rel_path).resolve()
        if not candidate.is_relative_to(root):
            raise ValueError(f"Script path escapes bundle root: {stripped}")
        if candidate.is_file():
            return candidate.read_text(encoding="utf-8")
        return script

    async def _execute_statements(
        self,
        script: str,
        context: ExecutionContext,
        eval_context: dict[str, Any],
        inputs: dict[str, Any] | None = None,
        developer_mode: bool = False,
        entry_function: str | None = None,
    ) -> Any:
        """
        Execute script as statements with context access.

        Unified variable contract (consistent with expression mode):
        - `input`: primary input port value (`inputs.get("input")`)
        - `inputs` / `_inputs`: full input port mapping (plus unfolded non-internal keys)
        - `context` / `_ctx`: execution context (proxied in `trusted` mode)
        - `result` / `_result`: explicit output value (`_result` takes priority if non-None)
        - `@tool`: decorator to register functions for automatic OpenAI `tool_calls` dispatch
          when neither `_result` nor `result` is explicitly assigned.

        Args:
            script: Python script to execute
            context: Execution context
            eval_context: Evaluation context
            inputs: Node inputs from graph edges
            developer_mode: If True, use less restricted globals (DANGEROUS)
        """
        # Build safe execution namespace and pre-check trusted AST
        if not developer_mode:
            self._validate_trusted_statements(script)

        safe_ctx: Any = context if developer_mode else _SafeScriptContextProxy(context)
        normalized_inputs: dict[str, Any] = dict(inputs) if inputs else {}
        registered_tools: dict[str, Any] = {}

        def _register_tool_fn(fn: Any, custom_name: str | None = None) -> Any:
            reg_name = custom_name or getattr(fn, "__name__", "")
            if reg_name:
                registered_tools[reg_name] = fn
                registered_tools[sanitize_tool_name(reg_name)] = fn
            return fn

        def _tool_decorator(
            func: Any = None,
            description: str | None = None,
            *,
            name: str | None = None,
        ) -> Any:
            if isinstance(func, str):
                custom_name = func

                def _named_wrapper(fn: Any) -> Any:
                    return _register_tool_fn(fn, custom_name)

                return _named_wrapper

            def _wrapper(fn: Any) -> Any:
                return _register_tool_fn(fn, name)

            if callable(func):
                return _wrapper(func)
            return _wrapper

        if developer_mode:
            # Developer mode: use unrestricted globals (DANGEROUS - full Python access)
            # Optional modules: gracefully degrade if not installed
            def _safe_import(name):
                try:
                    return __import__(name)
                except ImportError:
                    return None

            script_globals: dict[str, Any] = {
                "__builtins__": __builtins__,
                "context": safe_ctx,
                "_ctx": safe_ctx,
                "inputs": normalized_inputs,
                "_inputs": normalized_inputs,
                "input": normalized_inputs.get("input"),
                "_result": None,
                "tool": _tool_decorator,
                "asyncio": asyncio,
                "websockets": _safe_import("websockets"),
                "os": __import__("os"),
                "struct": __import__("struct"),
                "socket": __import__("socket"),
                "base64": __import__("base64"),
                "json": __import__("json"),
                "urllib": __import__("urllib"),
            }
        else:
            # Safe mode: limited builtins
            safe_globals: dict[str, Any] = {
                "__builtins__": {
                    "len": len,
                    "str": str,
                    "int": int,
                    "float": float,
                    "bool": bool,
                    "list": list,
                    "dict": dict,
                    "tuple": tuple,
                    "set": set,
                    "range": range,
                    "enumerate": enumerate,
                    "zip": zip,
                    "map": map,
                    "filter": filter,
                    "sorted": sorted,
                    "any": any,
                    "all": all,
                    "min": min,
                    "max": max,
                    "abs": abs,
                    "sum": sum,
                    "isinstance": isinstance,
                    "print": print,
                    "json": json,
                    "Exception": Exception,
                    "ValueError": ValueError,
                    "TypeError": TypeError,
                    "KeyError": KeyError,
                    "RuntimeError": RuntimeError,
                },
            }
            script_globals = safe_globals.copy()
            script_globals["context"] = safe_ctx
            script_globals["_ctx"] = safe_ctx
            script_globals["inputs"] = normalized_inputs
            script_globals["_inputs"] = normalized_inputs
            script_globals["input"] = normalized_inputs.get("input")
            script_globals["_result"] = None
            script_globals["tool"] = _tool_decorator

        # Unfold additional non-internal input keys without overriding reserved globals
        for key, value in normalized_inputs.items():
            if not key.startswith("_") and key not in script_globals:
                script_globals[key] = value

        # Run in executor to avoid blocking, bounded by timeout
        loop = asyncio.get_running_loop()
        await asyncio.wait_for(
            loop.run_in_executor(None, lambda: exec(script, script_globals)),
            timeout=max(1, self._timeout),
        )

        # Also pick up functions decorated via imported `from agenarc.operators.tool_schema import tool`
        for obj in script_globals.values():
            meta = getattr(obj, "_agenarc_tool_meta", None)
            if callable(obj) and isinstance(meta, dict):
                _register_tool_fn(obj, meta.get("name"))

        # Explicit entry function takes highest precedence when configured
        if entry_function:
            fn = script_globals.get(entry_function)
            if fn is None or not callable(fn):
                raise ValueError(f"Entry function '{entry_function}' not found or not callable in script")
            return await self._invoke_entry_function(fn, normalized_inputs, safe_ctx)

        # Explicit assignment takes precedence: `_result` (non-None) > `result` > `@tool` auto-dispatch
        if script_globals.get("_result") is not None:
            return script_globals["_result"]
        if "result" in script_globals:
            return script_globals["result"]
        if registered_tools:
            return await self._dispatch_registered_tools(
                registered_tools,
                normalized_inputs.get("input"),
            )

        return None

    async def _invoke_entry_function(
        self,
        fn: Any,
        normalized_inputs: dict[str, Any],
        safe_ctx: Any,
    ) -> Any:
        """Invoke a named entry function, binding parameters from node inputs and context."""
        sig = inspect.signature(fn)
        pos_args: list[Any] = []
        kw_args: dict[str, Any] = {}
        consumed_keys: set[str] = set()
        has_var_keyword = any(p.kind == inspect.Parameter.VAR_KEYWORD for p in sig.parameters.values())

        for param_name, param in sig.parameters.items():
            if param.kind in (inspect.Parameter.VAR_POSITIONAL, inspect.Parameter.VAR_KEYWORD):
                continue

            found = False
            val: Any = None
            if param_name in normalized_inputs:
                val = normalized_inputs[param_name]
                found = True
                consumed_keys.add(param_name)
            elif param_name in ("inputs", "_inputs"):
                val = normalized_inputs
                found = True
            elif param_name in ("context", "_ctx"):
                val = safe_ctx
                found = True

            if found:
                if param.kind == inspect.Parameter.POSITIONAL_ONLY:
                    pos_args.append(val)
                else:
                    kw_args[param_name] = val
            elif param.default is inspect.Parameter.empty:
                raise TypeError(
                    f"Missing required argument '{param_name}' for entry function '{getattr(fn, '__name__', fn)}'"
                )

        if has_var_keyword:
            for k, v in normalized_inputs.items():
                if k not in consumed_keys and not k.startswith("_") and k != "function":
                    kw_args[k] = v

        timeout_sec = max(1, self._timeout)
        if inspect.iscoroutinefunction(fn):
            return await asyncio.wait_for(fn(*pos_args, **kw_args), timeout=timeout_sec)

        loop = asyncio.get_running_loop()
        return await asyncio.wait_for(
            loop.run_in_executor(None, lambda: fn(*pos_args, **kw_args)),
            timeout=timeout_sec,
        )

    async def _dispatch_registered_tools(
        self,
        registered_tools: dict[str, Any],
        raw_calls: Any,
    ) -> list[dict[str, Any]]:
        """
        Automatically dispatch OpenAI-format `tool_calls` to `@tool`-decorated functions
        and return OpenAI-format `tool_results` ready for `Prompt_Builder.tool_results`.
        """
        if raw_calls is None:
            return []

        calls_payload = raw_calls
        if isinstance(calls_payload, str):
            stripped = calls_payload.strip()
            if not stripped:
                return []
            try:
                calls_payload = json.loads(stripped)
            except json.JSONDecodeError:
                return [
                    {
                        "role": "tool",
                        "tool_call_id": "",
                        "name": "",
                        "content": serialize_tool_output({"error": "Invalid tool_calls JSON payload"}),
                    }
                ]

        if isinstance(calls_payload, dict):
            calls: list[Any] = [calls_payload]
        elif isinstance(calls_payload, list):
            calls = calls_payload
        else:
            return []

        loop = asyncio.get_running_loop()
        timeout_sec = max(1, self._timeout)
        results: list[dict[str, Any]] = []

        for call in calls:
            if not isinstance(call, dict):
                continue

            call_id = str(call.get("id") or call.get("tool_call_id") or "")
            raw_fn = call.get("function")
            fn_block: dict[str, Any] = raw_fn if isinstance(raw_fn, dict) else {}
            fn_name = str(fn_block.get("name") or call.get("name") or "")
            raw_args = fn_block.get("arguments") if "arguments" in fn_block else call.get("arguments", {})

            handler = registered_tools.get(fn_name) or registered_tools.get(sanitize_tool_name(fn_name))
            if handler is None:
                results.append(
                    {
                        "role": "tool",
                        "tool_call_id": call_id,
                        "name": fn_name,
                        "content": serialize_tool_output({"error": f"Unknown tool: {fn_name}"}),
                    }
                )
                continue

            # Parse arguments (JSON string, dict, or empty)
            try:
                if raw_args is None or raw_args == "":
                    kwargs: dict[str, Any] = {}
                elif isinstance(raw_args, dict):
                    kwargs = raw_args
                elif isinstance(raw_args, str):
                    parsed = json.loads(raw_args)
                    if not isinstance(parsed, dict):
                        raise ValueError("Tool arguments must decode to a JSON object")
                    kwargs = parsed
                else:
                    raise ValueError(f"Unsupported tool arguments type: {type(raw_args).__name__}")
            except Exception as parse_err:
                results.append(
                    {
                        "role": "tool",
                        "tool_call_id": call_id,
                        "name": fn_name,
                        "content": serialize_tool_output({"error": f"Invalid arguments: {parse_err}"}),
                    }
                )
                continue

            try:
                if inspect.iscoroutinefunction(handler):
                    raw_output = await asyncio.wait_for(handler(**kwargs), timeout=timeout_sec)
                else:
                    raw_output = await asyncio.wait_for(
                        loop.run_in_executor(None, functools.partial(handler, **kwargs)),
                        timeout=timeout_sec,
                    )
                content = serialize_tool_output(raw_output)
            except Exception as exec_err:
                content = serialize_tool_output({"error": str(exec_err)})

            results.append(
                {
                    "role": "tool",
                    "tool_call_id": call_id,
                    "name": fn_name,
                    "content": content,
                }
            )

        return results

    @staticmethod
    def _validate_trusted_statements(script: str) -> None:
        """AST pre-check for trusted statement execution to block imports and dunder escapes."""
        import ast

        from agenarc.engine.ast_evaluator import DANGEROUS_ATTRIBUTES, ASTEvaluatorError

        tree = ast.parse(script, mode="exec")
        for node in ast.walk(tree):
            if isinstance(node, (ast.Import, ast.ImportFrom)):
                raise ASTEvaluatorError("Import statements are not allowed in 'trusted' mode")
            if isinstance(node, ast.Attribute) and (node.attr in DANGEROUS_ATTRIBUTES or node.attr.startswith("__")):
                raise ASTEvaluatorError(f"Attribute '{node.attr}' is not allowed in 'trusted' mode")
            if isinstance(node, ast.Name) and node.id.startswith("__"):
                raise ASTEvaluatorError(f"Identifier '{node.id}' is not allowed in 'trusted' mode")


class _SafeScriptContextProxy:
    """Restricted context proxy for trusted Script_Node execution (hides internal _state)."""

    def __init__(self, context: ExecutionContext):
        self._ctx = context

    @property
    def execution_id(self) -> str:
        return self._ctx.execution_id

    @property
    def session_id(self) -> str:
        return self._ctx.session_id

    @property
    def iteration(self) -> int:
        return self._ctx.iteration

    @property
    def graph_id(self) -> str:
        return self._ctx.graph_id

    def get(self, key: str, default: Any = None) -> Any:
        return self._ctx.get_ctx(key, default)

    def set(self, key: str, value: Any) -> None:
        self._ctx.set_ctx(key, value)

    def delete(self, key: str) -> bool:
        return self._ctx.delete_ctx(key)

    def clear(self) -> None:
        self._ctx.clear_ctx()

    def keys(self) -> list[str]:
        return sorted(self._ctx.ctx_bucket().keys())

    def get_node_output(self, node_id: str, port_name: str) -> Any:
        return self._ctx.get_node_output(node_id, port_name)

    def get_node_outputs(self, node_id: str) -> dict[str, Any]:
        return self._ctx.get_node_outputs(node_id)


class Log_Node_Operator(IOperator):
    """
    Log Node operator - output values for debugging.

    Simply passes through its input and logs the values.

    Inputs:
        *: Any input values

    Outputs:
        *: Pass through of inputs
    """

    @property
    def name(self) -> str:
        return "builtin.log"

    @property
    def description(self) -> str:
        return "Log and pass through values for debugging"

    def get_input_ports(self) -> list[Port]:
        return [
            Port(name="message", type="string", description="Log message", default=""),
            Port(name="data", type="any", description="Data to log", default=None),
        ]

    def get_output_ports(self) -> list[Port]:
        return [
            Port(name="message", type="string", description="Pass through message"),
            Port(name="data", type="any", description="Pass through data"),
        ]

    async def execute(self, inputs: dict[str, Any], context: ExecutionContext) -> dict[str, Any]:
        message = inputs.get("message", "")
        data = inputs.get("data")

        # Log to console
        if message or data:
            log_output = f"[AGENARC] {message}" if message else "[AGENARC]"
            if data is not None:
                log_output += f" {data}"
            logger.info(f"{log_output}")

        return {"message": message, "data": data}


from agenarc.operators.context_io import Context_Operator  # noqa: F401, E402
from agenarc.operators.display import Display_Operator  # noqa: F401, E402

# Prompt_Builder_Operator extracted to a dedicated module
from agenarc.operators.prompt_builder import Prompt_Builder_Operator  # noqa: F401
from agenarc.operators.registry import get_default_registry  # noqa: E402

# Backward-compatible dict view populated cleanly via OperatorRegistry (no None placeholders)
BUILTIN_OPERATORS: dict[str, type | None] = dict(get_default_registry().as_dict())


def get_builtin_operator(node_type: str) -> IOperator | None:
    """
    Get a built-in operator instance by node type.

    Args:
        node_type: Node type string

    Returns:
        Operator instance or None
    """
    operator_class = BUILTIN_OPERATORS.get(node_type)
    if operator_class:
        return operator_class()
    return None
