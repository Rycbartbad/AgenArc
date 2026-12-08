"""
Operator Registry for AgenArc

Provides explicit registration and discovery for built-in operators without
relying on placeholder None entries or import-order side effects.
"""

from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from agenarc.operators.operator import IOperator


class OperatorRegistry:
    """Explicit registry mapping node type strings to operator classes."""

    def __init__(self) -> None:
        self._operators: dict[str, type] = {}

    def register(self, node_type: str, operator_class: type) -> None:
        """Register an operator class for a node type."""
        self._operators[node_type] = operator_class

    def get(self, node_type: str) -> type | None:
        """Return the operator class for a node type, or None."""
        return self._operators.get(node_type)

    def create(self, node_type: str) -> "IOperator | None":
        """Instantiate an operator for a node type, or return None."""
        op_cls = self._operators.get(node_type)
        if op_cls is not None:
            return op_cls()
        return None

    def list_types(self) -> list[str]:
        """Return all registered node type names."""
        return list(self._operators.keys())

    def as_dict(self) -> dict[str, type]:
        """Return a shallow copy of the mapping."""
        return dict(self._operators)


def get_default_registry() -> OperatorRegistry:
    """Build and return an OperatorRegistry populated with all built-in operators."""
    from agenarc.operators.builtin import (
        Context_Get_Operator,
        Context_Set_Operator,
        Log_Node_Operator,
        Memory_IO_Operator,
        Script_Node_Operator,
        TriggerOperator,
    )
    from agenarc.operators.evolution import get_evolution_operators
    from agenarc.operators.join import JoinOperator
    from agenarc.operators.llm import LLM_Task_Operator
    from agenarc.operators.prompt_builder import Prompt_Builder_Operator
    from agenarc.operators.router import RouterOperator
    from agenarc.operators.subgraph import SubGraphOperator
    from agenarc.operators.tool_executor import ToolExecutorOperator

    registry = OperatorRegistry()
    registry.register("Trigger", TriggerOperator)
    registry.register("Memory_I/O", Memory_IO_Operator)
    registry.register("Script_Node", Script_Node_Operator)
    registry.register("Log", Log_Node_Operator)
    registry.register("Prompt_Builder", Prompt_Builder_Operator)
    registry.register("Context_Set", Context_Set_Operator)
    registry.register("Context_Get", Context_Get_Operator)
    registry.register("Join", JoinOperator)
    registry.register("Router", RouterOperator)
    registry.register("LLM_Task", LLM_Task_Operator)
    registry.register("Tool_Executor", ToolExecutorOperator)
    registry.register("SubGraph", SubGraphOperator)

    for name, op_class in get_evolution_operators().items():
        registry.register(name, op_class)

    return registry
