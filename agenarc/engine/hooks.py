"""
Execution Hooks for AgenArc

Provides a native observer interface (ExecutionHook) so visualization servers,
loggers, and SDK consumers can subscribe to engine lifecycle events without
monkey-patching internal engine methods.
"""

import inspect
import logging
from typing import Any

logger = logging.getLogger(__name__)


class ExecutionHook:
    """Base class for ExecutionEngine lifecycle hooks (sync or async handlers)."""

    def on_execution_start(self, execution_id: str) -> Any:
        """Called when a graph execution starts."""
        return None

    def on_execution_end(self, execution_id: str, status: str) -> Any:
        """Called when a graph execution finishes."""
        return None

    def on_node_start(self, node_id: str, execution_id: str) -> Any:
        """Called right before a node operator executes."""
        return None

    def on_node_complete(self, node_id: str, execution_id: str, outputs: dict[str, Any]) -> Any:
        """Called when a node completes successfully."""
        return None

    def on_node_error(self, node_id: str, execution_id: str, error: str) -> Any:
        """Called when a node fails."""
        return None

    def on_node_skip(self, node_id: str, execution_id: str) -> Any:
        """Called when a node is skipped (Router pruning or ErrorStrategy.SKIP)."""
        return None

    def on_context_update(self, global_state: dict[str, Any], local_states: dict[str, dict[str, Any]]) -> Any:
        """Called after node completion with a snapshot of execution state."""
        return None

    def on_token_chunk(self, node_id: str, execution_id: str, chunk: str) -> Any:
        """Called for streaming LLM token chunks."""
        return None

    def on_reasoning_chunk(self, node_id: str, execution_id: str, chunk: str) -> Any:
        """Called for streaming LLM thinking/reasoning chunks."""
        return None


async def dispatch_hook(hooks: list[ExecutionHook], method_name: str, *args: Any, **kwargs: Any) -> None:
    """Invoke a hook callback on all registered hooks, awaiting coroutines safely."""
    for hook in list(hooks):
        fn = getattr(hook, method_name, None)
        if not callable(fn):
            continue
        try:
            res = fn(*args, **kwargs)
            if inspect.isawaitable(res):
                await res
        except Exception as e:
            logger.warning("ExecutionHook.%s failed: %s", method_name, e)
