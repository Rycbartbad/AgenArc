"""
Router Operator

Conditional branching based on condition expressions.
Supports if-else and switch-case style routing.
"""

import re
from typing import Any

from agenarc.engine.state import ExecutionContext
from agenarc.operators.operator import IOperator
from agenarc.protocol.schema import Condition, ConditionOperator, Port


class RouterOperator(IOperator):
    """
    Router operator - route execution based on conditions.

    Evaluates condition expressions and selects an output branch.
    Control flow is determined by edges: condition.output matches edge.sourcePort.

    Inputs:
        input: The value to evaluate conditions against

    Config:
        conditions: List[Condition] - conditions to evaluate
        default: str - default output identifier

    Note:
        Router does not declare fixed output ports. Instead, output ports
        are determined by edges with matching sourcePort values.
        The condition.output value should match an edge's sourcePort.
    """

    @property
    def name(self) -> str:
        return "builtin.router"

    @property
    def description(self) -> str:
        return "Route execution based on condition expressions"

    def get_input_ports(self) -> list[Port]:
        return [
            Port(name="input", type="any", description="Value to evaluate"),
        ]

    def get_output_ports(self) -> list[Port]:
        # Router does not declare fixed output ports.
        # Output ports are determined by edges with matching sourcePort values.
        return []

    async def execute(self, inputs: dict[str, Any], context: ExecutionContext) -> dict[str, Any]:
        input_value = inputs.get("input")

        # Get conditions from config
        conditions = context.get("_router_conditions", [])
        default_branch = context.get("_router_default", "")

        # Evaluate ALL conditions - collect all matching outputs
        # Return outputs to the Engine, which calls store_output()
        # Router no longer writes to context directly
        outputs = {}
        selected = []
        for condition in conditions:
            if self._evaluate_condition(condition, input_value, context):
                output_label = condition.output
                outputs[output_label] = input_value
                selected.append(output_label)

        # If no conditions matched, use default
        if not selected and default_branch:
            outputs[default_branch] = input_value
            selected.append(default_branch)

        outputs["_selected"] = selected
        return outputs

    def _evaluate_condition(self, condition: Condition, input_value: Any, context: ExecutionContext) -> bool:
        """Evaluate a single condition."""
        # Handle compound conditions
        if condition.and_conditions:
            return all(self._evaluate_condition(c, input_value, context) for c in condition.and_conditions)

        if condition.or_conditions:
            return any(self._evaluate_condition(c, input_value, context) for c in condition.or_conditions)

        if condition.not_condition:
            return not self._evaluate_condition(condition.not_condition, input_value, context)

        # Simple condition
        ref = condition.ref or "input"
        operator = condition.operator or ConditionOperator.EQ
        expected_value = condition.value

        # Resolve the actual value to compare
        if ref == "input":
            actual_value = input_value
        elif ref.startswith("input."):
            actual_value = self._traverse_path(input_value, ref[6:].split("."))
        elif ref.startswith("context."):
            actual_value = self._resolve_context_path(context, ref[8:])
        elif ref.startswith("nodes."):
            # nodes.<node_id>.outputs.<port_name>[.nested...]
            parts = ref.split(".")
            if len(parts) >= 4:
                node_id = parts[1]
                port_name = parts[3]
                actual_value = context.get_node_output(node_id, port_name)
                if len(parts) > 4:
                    actual_value = self._traverse_path(actual_value, parts[4:])
            else:
                actual_value = None
        else:
            actual_value = self._resolve_context_path(context, ref)

        return self._compare_values(actual_value, operator, expected_value)

    @staticmethod
    def _traverse_path(value: Any, parts: list[str]) -> Any:
        """Traverse nested dicts and lists by dot-separated key/index path."""
        curr = value
        for part in parts:
            if curr is None:
                return None
            if isinstance(curr, dict):
                curr = curr.get(part)
            elif isinstance(curr, (list, tuple)):
                try:
                    idx = int(part)
                    curr = curr[idx] if -len(curr) <= idx < len(curr) else None
                except ValueError:
                    return None
            else:
                curr = getattr(curr, part, None)
        return curr

    def _resolve_context_path(self, context: ExecutionContext, path: str) -> Any:
        """Resolve a possibly nested dotted key from session ctx first, then global ExecutionContext."""
        if hasattr(context, "get_ctx"):
            ctx_val = context.get_ctx(path, None)
            if ctx_val is not None:
                return ctx_val
            if "." in path:
                parts = path.split(".")
                ctx_root = context.get_ctx(parts[0], None)
                if ctx_root is not None:
                    return self._traverse_path(ctx_root, parts[1:])
        val = context.get(path, None)
        if val is not None or "." not in path:
            return val
        parts = path.split(".")
        root = context.get(parts[0], None)
        return self._traverse_path(root, parts[1:])

    def _compare_values(self, actual: Any, operator: ConditionOperator, expected: Any) -> bool:
        """Compare actual value with expected using operator."""
        if operator == ConditionOperator.EQ:
            if isinstance(actual, bool) and isinstance(expected, str):
                low = expected.strip().lower()
                if low in ("true", "false"):
                    return actual == (low == "true")
            return actual == expected
        elif operator == ConditionOperator.NE:
            if isinstance(actual, bool) and isinstance(expected, str):
                low = expected.strip().lower()
                if low in ("true", "false"):
                    return actual != (low == "true")
            return actual != expected
        elif operator == ConditionOperator.GT:
            return actual > expected
        elif operator == ConditionOperator.GTE:
            return actual >= expected
        elif operator == ConditionOperator.LT:
            return actual < expected
        elif operator == ConditionOperator.LTE:
            return actual <= expected
        elif operator == ConditionOperator.CONTAINS:
            if isinstance(actual, (str, list, tuple)):
                return expected in actual
            elif isinstance(actual, dict):
                return expected in actual.values()
            return False
        elif operator == ConditionOperator.NOT_CONTAINS:
            if isinstance(actual, (str, list, tuple)):
                return expected not in actual
            elif isinstance(actual, dict):
                return expected not in actual.values()
            return True
        elif operator == ConditionOperator.STARTS_WITH:
            if isinstance(actual, str):
                return actual.startswith(expected)
            return False
        elif operator == ConditionOperator.ENDS_WITH:
            if isinstance(actual, str):
                return actual.endswith(expected)
            return False
        elif operator == ConditionOperator.IN:
            return actual in expected if expected else False
        elif operator == ConditionOperator.NOT_IN:
            return actual not in expected if expected else True
        elif operator == ConditionOperator.EXISTS:
            return actual is not None
        elif operator == ConditionOperator.NOT_EXISTS:
            return actual is None
        elif operator == ConditionOperator.MATCH_REGEX:
            if isinstance(actual, str) and isinstance(expected, str):
                try:
                    return bool(re.search(expected, actual))
                except re.error:
                    return False
            return False
        elif operator == ConditionOperator.NOT_MATCH_REGEX:
            if isinstance(actual, str) and isinstance(expected, str):
                try:
                    return not bool(re.search(expected, actual))
                except re.error:
                    return True  # Invalid regex = doesn't match
            return True

        return False


# Registry reference
def get_operator():
    return RouterOperator()
