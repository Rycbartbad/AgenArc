"""
Built-in Operators

Core operators that are always available:
- Trigger: Entry point for graph execution
- Memory_I/O: Read/write to persistent storage
- Script_Node: Execute inline Python scripts
- Log_Node: Output values for debugging
- Router: Conditional branching
"""

import asyncio
import json
import logging
from pathlib import Path
from typing import Any

logger = logging.getLogger(__name__)

from agenarc.engine.evaluator import ASTEvaluator
from agenarc.engine.state import ExecutionContext, StateManager
from agenarc.operators.operator import IOperator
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
        meta: Normalized event metadata (source, timestamp, user_id, group_id,
              message, message_type, raw, token)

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
                description="Event metadata (source, timestamp, user_id, group_id, message, message_type, raw, token)",
            ),
        ]

    async def execute(self, inputs: dict[str, Any], context: ExecutionContext) -> dict[str, Any]:
        # Trigger separates primary data (payload) from normalized event/request metadata (meta).
        raw_payload = context.get("payload")

        if isinstance(raw_payload, dict):
            payload: Any = raw_payload
            meta: dict[str, Any] = {
                "source": raw_payload.get("source") or context.get("source", "manual"),
                "timestamp": raw_payload.get("timestamp") or context.get("timestamp", 0),
                "user_id": raw_payload.get("user_id") or context.get("user_id"),
                "group_id": raw_payload.get("group_id") or context.get("group_id", 0),
                "message": raw_payload.get("message") or context.get("message"),
                "message_type": raw_payload.get("message_type") or context.get("message_type", "private"),
                "raw": raw_payload.get("raw", raw_payload),
                "token": raw_payload.get("token") or context.get("token"),
            }
        else:
            event_message = context.get("message")
            payload = (
                raw_payload
                if raw_payload is not None and raw_payload != ""
                else (event_message if event_message is not None else {})
            )
            meta = {
                "source": context.get("source", "manual"),
                "timestamp": context.get("timestamp", 0),
                "user_id": context.get("user_id"),
                "group_id": context.get("group_id", 0),
                "message": event_message if event_message is not None else raw_payload,
                "message_type": context.get("message_type", "private"),
                "raw": context.get("raw"),
                "token": context.get("token"),
            }

        return {"payload": payload, "meta": meta}


class Memory_IO_Operator(IOperator):
    """
    Memory I/O operator - read/write to persistent storage.

    Supports:
    - read: Read value from storage
    - write: Write value to storage
    - delete: Delete value from storage
    - transactional: Write to pending list, commit on success

    Inputs:
        key: Storage key
        value: Value to write (for write mode)

    Outputs:
        value: Read value (for read mode)
        success: Operation success status
    """

    def __init__(self):
        self._storage: dict[str, Any] = {}
        self._lock = asyncio.Lock()

    @property
    def name(self) -> str:
        return "builtin.memory_io"

    @property
    def description(self) -> str:
        return "Read/write to persistent memory storage with optional transactions"

    def get_input_ports(self) -> list[Port]:
        return [
            Port(name="key", type="string", description="Storage key"),
            Port(name="value", type="any", description="Value to write", default=None),
        ]

    def get_output_ports(self) -> list[Port]:
        return [
            Port(name="value", type="any", description="Read value"),
            Port(name="success", type="boolean", description="Operation success"),
        ]

    async def execute(self, inputs: dict[str, Any], context: ExecutionContext) -> dict[str, Any]:
        key = inputs.get("key")
        if not key:
            return {"value": None, "success": False}

        # Get node config for transactional setting
        node_config = context.get("_node_config", {})
        transactional = node_config.get("transactional", False)

        # Get the underlying state manager (handles both ExecutionContext and raw StateManager)
        state = getattr(context, "_state", context)

        # Enable transaction mode if configured and not already enabled
        if transactional and isinstance(state, StateManager) and not state.in_transaction:
            state.enable_transaction()

        mode = node_config.get("mode") or context.get("_memory_mode", MemoryMode.READ.value)
        use_checkpoint = node_config.get("checkpoint") or context.get("_memory_checkpoint")

        async with self._lock:
            if mode == MemoryMode.READ.value or mode == "read":
                if isinstance(state, StateManager):
                    value, found = state.get_storage(key)
                    if found:
                        return {"value": value, "success": True}
                value = self._storage.get(key)
                return {"value": value, "success": value is not None}

            elif mode == MemoryMode.WRITE.value or mode == "write":
                value = inputs.get("value")

                if isinstance(state, StateManager):
                    state.set_storage(key, value)
                    if not state.in_transaction and use_checkpoint:
                        self._persist_to_disk(key, value)
                else:
                    self._storage[key] = value
                    if use_checkpoint:
                        self._persist_to_disk(key, value)

                return {"value": value, "success": True}

            elif mode == MemoryMode.DELETE.value or mode == "delete":
                if isinstance(state, StateManager):
                    state.delete_storage(key)
                else:
                    self._storage.pop(key, None)
                return {"value": None, "success": True}

        return {"value": None, "success": False}

    def _persist_to_disk(self, key: str, value: Any) -> None:
        """Persist value to disk for checkpoint recovery."""
        try:
            storage_dir = Path.home() / ".agenarc" / "storage"
            storage_dir.mkdir(parents=True, exist_ok=True)

            safe_key = key.replace("/", "_").replace("\\", "_")
            file_path = storage_dir / f"{safe_key}.json"

            with open(file_path, "w", encoding="utf-8") as f:
                json.dump({"key": key, "value": value}, f)
        except Exception as e:
            logger.warning("Failed to persist Memory_I/O to disk for key '%s': %s", key, e)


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
        # Script and timeout come from node config, with fallback to inputs
        node_config = context.get("_node_config", {})
        script = node_config.get("script", "") or inputs.get("script", "")
        self._timeout = int(node_config.get("timeout", inputs.get("timeout", self._timeout)))

        if not script:
            return {"result": None, "success": False, "error": "Empty script"}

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
            if self._is_expression(script_stripped):
                result = evaluator.evaluate(script_stripped, eval_context)
                return {"result": result, "success": True, "error": None}
            else:
                # Execute as statements (for context modifications)
                # In "developer" mode, use less restricted globals
                result = await self._execute_statements(
                    script_stripped, context, eval_context, inputs, trust_level == "developer"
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

    async def _execute_statements(
        self,
        script: str,
        context: ExecutionContext,
        eval_context: dict[str, Any],
        inputs: dict[str, Any] | None = None,
        developer_mode: bool = False,
    ) -> Any:
        """
        Execute script as statements with context access.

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

        if developer_mode:
            # Developer mode: use unrestricted globals (DANGEROUS - full Python access)
            # Optional modules: gracefully degrade if not installed
            def _safe_import(name):
                try:
                    return __import__(name)
                except ImportError:
                    return None

            script_globals = {
                "__builtins__": __builtins__,
                "context": safe_ctx,
                "_ctx": safe_ctx,
                "_inputs": inputs or {},
                "_result": None,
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
            safe_globals: dict[str, object] = {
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
                    "print": print,
                    "json": json,
                    "Exception": Exception,
                    "ValueError": ValueError,
                    "TypeError": TypeError,
                    "KeyError": KeyError,
                },
            }
            script_globals = safe_globals.copy()
            script_globals["context"] = safe_ctx
            script_globals["_ctx"] = safe_ctx
            script_globals["_inputs"] = inputs or {}
            script_globals["_result"] = None

        # Run in executor to avoid blocking, bounded by timeout
        loop = asyncio.get_running_loop()
        await asyncio.wait_for(
            loop.run_in_executor(None, lambda: exec(script, script_globals)),
            timeout=max(1, self._timeout),
        )

        return script_globals.get("_result")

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
    def graph_id(self) -> str:
        return self._ctx.graph_id

    def get(self, key: str, default: Any = None) -> Any:
        if isinstance(key, str) and key.startswith("_"):
            return default
        return self._ctx.get(key, default)

    def set(self, key: str, value: Any) -> None:
        if isinstance(key, str) and key.startswith("_"):
            raise PermissionError("Cannot overwrite internal engine keys from Script_Node")
        self._ctx.set(key, value)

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


class Context_Set_Operator(IOperator):
    """
    Context Set operator - set values in global context.

    Inputs:
        key: Context key
        value: Value to set

    Outputs:
        success: Whether the operation succeeded
    """

    @property
    def name(self) -> str:
        return "builtin.context_set"

    @property
    def description(self) -> str:
        return "Set values in global execution context"

    def get_input_ports(self) -> list[Port]:
        return [
            Port(name="key", type="string", description="Context key"),
            Port(name="value", type="any", description="Value to set"),
        ]

    def get_output_ports(self) -> list[Port]:
        return [Port(name="success", type="boolean", description="Operation success")]

    async def execute(self, inputs: dict[str, Any], context: ExecutionContext) -> dict[str, Any]:
        key = inputs.get("key")
        value = inputs.get("value")

        # If key not provided via input, check node config (for output_to_context expansion)
        if not key:
            node_config = context.get("_node_config", {})
            key = node_config.get("_context_key")

        if key:
            context.set(key, value)
            return {"success": True}
        return {"success": False}


class Context_Get_Operator(IOperator):
    """
    Context Get operator - get values from global context.

    Inputs:
        key: Context key
        default: Default value if key not found

    Outputs:
        value: Retrieved value
    """

    @property
    def name(self) -> str:
        return "builtin.context_get"

    @property
    def description(self) -> str:
        return "Get values from global execution context"

    def get_input_ports(self) -> list[Port]:
        return [
            Port(name="key", type="string", description="Context key"),
            Port(name="default", type="any", description="Default value", default=None),
        ]

    def get_output_ports(self) -> list[Port]:
        return [Port(name="value", type="any", description="Retrieved value")]

    async def execute(self, inputs: dict[str, Any], context: ExecutionContext) -> dict[str, Any]:
        key = inputs.get("key")
        default = inputs.get("default")

        if key:
            value = context.get(key, default)
            return {"value": value}
        return {"value": default}


# Prompt_Builder_Operator & ToolExecutorOperator extracted to dedicated modules
from agenarc.operators.prompt_builder import Prompt_Builder_Operator  # noqa: F401
from agenarc.operators.registry import get_default_registry  # noqa: E402
from agenarc.operators.tool_executor import ToolExecutorOperator  # noqa: F401, E402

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
