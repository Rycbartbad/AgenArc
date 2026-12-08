"""
Tool Executor Operator

Executes LLM tool_calls against registered AgenArc plugins, built-in operators,
inline scripts, or runtime handlers, and emits normalized role='tool' messages
for explicit graph-based tool loops.
"""

import asyncio
import inspect
import json
import logging
from typing import Any

from agenarc.engine.state import ExecutionContext
from agenarc.operators.operator import IOperator
from agenarc.operators.tool_schema import sanitize_tool_name, serialize_tool_output
from agenarc.protocol.schema import Port

logger = logging.getLogger(__name__)


class ToolExecutorOperator(IOperator):
    """
    Tool Executor operator - dispatches LLM tool calls in an explicit graph loop.

    Inputs:
        tool_calls: List of OpenAI-compatible tool call dicts from LLM_Task

    Outputs:
        tool_messages: List of {"role": "tool", "tool_call_id": ..., "name": ..., "content": ...}
        results: List of detailed per-call result dicts
        success: True if all tool calls succeeded
        error: Combined error summary string (empty if all succeeded)

    Config:
        tools: Optional dict/list mapping tool names to plugin/builtin/script/callable specs
        allow_plugins: Allow resolving tool names directly against PluginManager (default: True)
        parallel: Execute multiple tool calls concurrently (default: True)
        raise_on_error: Raise RuntimeError on tool failure instead of returning error tool message (default: False)
    """

    @property
    def name(self) -> str:
        return "builtin.tool_executor"

    @property
    def description(self) -> str:
        return "Execute LLM tool calls and format tool result messages"

    @property
    def version(self) -> str:
        return "1.0.0"

    def get_input_ports(self) -> list[Port]:
        return [
            Port(name="tool_calls", type="array", description="Tool calls from LLM_Task", default=[]),
        ]

    def get_output_ports(self) -> list[Port]:
        return [
            Port(name="tool_messages", type="array", description="Formatted role='tool' messages"),
            Port(name="results", type="array", description="Detailed tool execution results"),
            Port(name="success", type="boolean", description="Whether all tool calls succeeded"),
            Port(name="error", type="string", description="Error summary if any tool failed"),
        ]

    async def execute(self, inputs: dict[str, Any], context: ExecutionContext) -> dict[str, Any]:
        raw_calls = inputs.get("tool_calls") or []
        if not isinstance(raw_calls, list) or not raw_calls:
            return {
                "tool_messages": [],
                "results": [],
                "success": True,
                "error": "",
            }

        node_config = context.get("_node_config", {})
        parallel = bool(node_config.get("parallel", True))
        raise_on_error = bool(node_config.get("raise_on_error", False))

        if parallel and len(raw_calls) > 1:
            call_outcomes = await asyncio.gather(
                *(self._execute_single_call(tc, context, node_config) for tc in raw_calls)
            )
        else:
            call_outcomes = [await self._execute_single_call(tc, context, node_config) for tc in raw_calls]

        tool_messages: list[dict[str, Any]] = []
        results: list[dict[str, Any]] = []
        errors: list[str] = []

        for outcome in call_outcomes:
            tool_messages.append(outcome["tool_message"])
            results.append(outcome["result"])
            if not outcome["result"]["success"]:
                errors.append(f"{outcome['result']['name']}: {outcome['result']['error']}")

        all_ok = len(errors) == 0
        combined_error = "; ".join(errors)

        if not all_ok and raise_on_error:
            raise RuntimeError(combined_error)

        return {
            "tool_messages": tool_messages,
            "results": results,
            "success": all_ok,
            "error": combined_error,
        }

    async def _execute_single_call(
        self,
        tool_call: dict[str, Any],
        context: ExecutionContext,
        node_config: dict[str, Any],
    ) -> dict[str, Any]:
        tc_id = str(tool_call.get("id") or "call_0")
        raw_fn = tool_call.get("function")
        fn: dict[str, Any] = raw_fn if isinstance(raw_fn, dict) else {}
        tc_name = str(fn.get("name") or tool_call.get("name") or "")
        raw_args = fn.get("arguments") if "arguments" in fn else tool_call.get("arguments", {})

        parsed_args, parse_err = self._parse_arguments(raw_args)
        if parse_err is not None:
            return self._build_outcome(tc_id, tc_name, parsed_args, None, parse_err, False)

        try:
            output = await self._dispatch_tool(tc_name, parsed_args, context, node_config)
            return self._build_outcome(tc_id, tc_name, parsed_args, output, None, True)
        except Exception as exc:
            logger.warning("Tool '%s' execution failed: %s", tc_name, exc)
            return self._build_outcome(tc_id, tc_name, parsed_args, None, str(exc), False)

    @staticmethod
    def _parse_arguments(raw_args: Any) -> tuple[dict[str, Any], str | None]:
        if raw_args is None or raw_args == "":
            return {}, None
        if isinstance(raw_args, dict):
            return raw_args, None
        if isinstance(raw_args, str):
            try:
                parsed = json.loads(raw_args)
                if isinstance(parsed, dict):
                    return parsed, None
                return {"value": parsed}, None
            except json.JSONDecodeError as exc:
                return {}, f"Invalid JSON arguments: {exc}"
        return {"value": raw_args}, None

    @staticmethod
    def _build_outcome(
        tc_id: str,
        tc_name: str,
        args: dict[str, Any],
        output: Any,
        error: str | None,
        ok: bool,
    ) -> dict[str, Any]:
        content = serialize_tool_output(output) if ok else serialize_tool_output({"error": error})
        return {
            "tool_message": {
                "role": "tool",
                "tool_call_id": tc_id,
                "name": tc_name,
                "content": content,
            },
            "result": {
                "id": tc_id,
                "name": tc_name,
                "arguments": args,
                "output": output,
                "error": error,
                "success": ok,
            },
        }

    def _build_child_context(
        self, parent: ExecutionContext, tool_name: str, child_config: dict[str, Any]
    ) -> ExecutionContext:
        """Create an isolated ExecutionContext for a tool invocation."""
        node_meta = dict(parent._node_meta) if parent._node_meta else {}
        return ExecutionContext(
            parent._state,
            node_id=f"{parent.node_id or 'tool_executor'}:{tool_name}",
            node_type="Tool_Call",
            node_config=child_config,
            node_meta=node_meta,
        )

    async def _dispatch_tool(
        self,
        tool_name: str,
        args: dict[str, Any],
        context: ExecutionContext,
        node_config: dict[str, Any],
    ) -> Any:
        if not tool_name:
            raise ValueError("Tool call has empty function name")

        # 1. Runtime Python handlers from context (e.g. SDK or test harness)
        runtime_handlers = context.get("_tool_handlers")
        if isinstance(runtime_handlers, dict):
            handler = runtime_handlers.get(tool_name)
            if handler is None:
                for k, v in runtime_handlers.items():
                    if sanitize_tool_name(str(k)) == tool_name:
                        handler = v
                        break
            if callable(handler):
                return await self._invoke_callable(handler, args)

        # 2. Explicit tools config on Tool_Executor node
        tools_cfg = node_config.get("tools")
        spec = self._find_tool_spec(tool_name, tools_cfg)
        if spec is not None:
            return await self._execute_spec(tool_name, spec, args, context)

        # 3. Direct PluginManager lookup (when allow_plugins is enabled)
        allow_plugins = bool(node_config.get("allow_plugins", True))
        if allow_plugins:
            plugin_op = self._find_plugin_operator(tool_name, context.get("_plugin_manager"))
            if plugin_op is not None:
                child_ctx = self._build_child_context(context, tool_name, {})
                return await self._invoke_operator(plugin_op, args, child_ctx)

        raise KeyError(f"Unknown tool: {tool_name}")

    @staticmethod
    def _find_tool_spec(tool_name: str, tools_cfg: Any) -> dict[str, Any] | str | None:
        if isinstance(tools_cfg, dict):
            if tool_name in tools_cfg:
                return tools_cfg[tool_name]
            for k, v in tools_cfg.items():
                if sanitize_tool_name(str(k)) == tool_name:
                    return v
        elif isinstance(tools_cfg, list):
            for entry in tools_cfg:
                if isinstance(entry, str):
                    candidate = entry[len("plugin:") :] if entry.startswith("plugin:") else entry
                    if candidate.startswith("builtin:"):
                        candidate = candidate[len("builtin:") :]
                    if entry == tool_name or sanitize_tool_name(candidate) == tool_name:
                        return entry
                elif isinstance(entry, dict):
                    raw = entry.get("name") or (entry.get("function") or {}).get("name")
                    if raw and (raw == tool_name or sanitize_tool_name(str(raw)) == tool_name):
                        return entry
                    if entry.get("type") == "plugin":
                        p = entry.get("plugin", "")
                        f = entry.get("function", "")
                        if p and f and sanitize_tool_name(f"{p}.{f}") == tool_name:
                            return entry
                    if entry.get("type") == "builtin":
                        nt = entry.get("node_type") or entry.get("operator") or ""
                        if nt and sanitize_tool_name(str(nt)) == tool_name:
                            return entry
        return None

    async def _execute_spec(
        self,
        tool_name: str,
        spec: dict[str, Any] | str,
        args: dict[str, Any],
        context: ExecutionContext,
    ) -> Any:
        if isinstance(spec, str):
            if spec.startswith("plugin:"):
                ref = spec[len("plugin:") :]
                p_name, _, f_name = ref.partition(".")
                op = self._get_plugin_op(context.get("_plugin_manager"), p_name, f_name)
                if op is None:
                    raise KeyError(f"Plugin operator not found: {ref}")
                return await self._invoke_operator(op, args, self._build_child_context(context, tool_name, {}))
            if spec.startswith("builtin:"):
                nt = spec[len("builtin:") :]
                return await self._invoke_builtin(nt, {}, args, context, tool_name)
            op = self._find_plugin_operator(spec, context.get("_plugin_manager"))
            if op is not None:
                return await self._invoke_operator(op, args, self._build_child_context(context, tool_name, {}))
            raise KeyError(f"Tool spec target not found: {spec}")

        spec_type = spec.get("type", "")
        if spec_type == "callable" and callable(spec.get("handler")):
            return await self._invoke_callable(spec["handler"], args)

        if spec_type == "plugin":
            p_name = str(spec.get("plugin", ""))
            f_name = str(spec.get("function", ""))
            op = self._get_plugin_op(context.get("_plugin_manager"), p_name, f_name)
            if op is None:
                raise KeyError(f"Plugin operator not found: {p_name}.{f_name}")
            child_cfg = dict(spec.get("config") or {})
            return await self._invoke_operator(op, args, self._build_child_context(context, tool_name, child_cfg))

        if spec_type == "builtin":
            nt = str(spec.get("node_type") or spec.get("operator") or "")
            child_cfg = dict(spec.get("config") or {})
            return await self._invoke_builtin(nt, child_cfg, args, context, tool_name)

        if spec_type == "script":
            from agenarc.operators.builtin import Script_Node_Operator

            script_cfg = {
                "script": spec.get("script", ""),
                "timeout": spec.get("timeout", 30),
                "script_trust_level": spec.get("script_trust_level", "trusted"),
            }
            op = Script_Node_Operator()
            child_ctx = self._build_child_context(context, tool_name, script_cfg)
            res = await self._invoke_operator(op, args, child_ctx)
            if isinstance(res, dict) and res.get("success") is False:
                raise RuntimeError(res.get("error") or "Script tool failed")
            return res.get("result") if isinstance(res, dict) and "result" in res else res

        raise ValueError(f"Unsupported tool spec type '{spec_type}' for tool '{tool_name}'")

    async def _invoke_builtin(
        self,
        node_type: str,
        child_cfg: dict[str, Any],
        args: dict[str, Any],
        context: ExecutionContext,
        tool_name: str,
    ) -> Any:
        op_registry = context.get("_operator_registry")
        op: IOperator | None = None
        if isinstance(op_registry, dict) and node_type in op_registry:
            cls = op_registry[node_type]
            if cls is not None:
                op = cls() if isinstance(cls, type) else cls
        if op is None:
            from agenarc.operators.registry import get_default_registry

            op = get_default_registry().create(node_type)
        if op is None:
            raise KeyError(f"Built-in operator '{node_type}' not found")
        child_ctx = self._build_child_context(context, tool_name, child_cfg)
        return await self._invoke_operator(op, args, child_ctx)

    @staticmethod
    def _get_plugin_op(plugin_manager: Any, plugin_name: str, func_name: str) -> IOperator | None:
        if plugin_manager is None:
            return None
        return plugin_manager.get_operator(plugin_name, func_name)

    @classmethod
    def _find_plugin_operator(cls, tool_name: str, plugin_manager: Any) -> IOperator | None:
        if plugin_manager is None:
            return None
        if "." in tool_name:
            p, f = tool_name.split(".", 1)
            op = cls._get_plugin_op(plugin_manager, p, f)
            if op is not None:
                return op
        if "__" in tool_name:
            p, f = tool_name.split("__", 1)
            op = cls._get_plugin_op(plugin_manager, p, f)
            if op is not None:
                return op
        for op_key in plugin_manager.list_operators():
            if sanitize_tool_name(op_key) == tool_name or op_key == tool_name:
                parts = op_key.split(".", 1)
                return cls._get_plugin_op(plugin_manager, parts[0], parts[1] if len(parts) == 2 else "")
        return cls._get_plugin_op(plugin_manager, tool_name, "")

    @staticmethod
    async def _invoke_operator(op: IOperator, args: dict[str, Any], context: ExecutionContext) -> Any:
        prepare_fn = getattr(op, "prepare", None)
        cleanup_fn = getattr(op, "cleanup", None)
        if callable(prepare_fn):
            res = prepare_fn()
            if inspect.isawaitable(res):
                await res
        try:
            return await op.execute(args, context)
        finally:
            if callable(cleanup_fn):
                res = cleanup_fn()
                if inspect.isawaitable(res):
                    await res

    @staticmethod
    async def _invoke_callable(handler: Any, args: dict[str, Any]) -> Any:
        try:
            sig = inspect.signature(handler)
            params = list(sig.parameters.values())
            accepts_kwargs = any(p.kind == inspect.Parameter.VAR_KEYWORD for p in params)
            if accepts_kwargs or (args and all(k in sig.parameters for k in args)):
                res = handler(**args)
            elif len(params) == 1:
                res = handler(args)
            else:
                res = handler(**args)
        except (ValueError, TypeError):
            res = handler(**args)
        if inspect.isawaitable(res):
            return await res
        return res
