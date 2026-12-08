"""
Event Plugin Base Class

Base class for event-driven plugins that can trigger graph execution.
Event plugins listen for external events (QQ messages, webhooks, timers, etc.)
and trigger the graph when events arrive.
"""

import asyncio
import logging
from abc import ABC, abstractmethod
from collections import OrderedDict
from collections.abc import Callable
from typing import Any

logger = logging.getLogger(__name__)


class EventPlugin(ABC):
    """
    Base class for event-driven plugins.

    Event plugins listen for external events and trigger graph execution
    by calling the provided callback function.

    Usage:
        class MyEventPlugin(EventPlugin):
            @property
            def name(self) -> str:
                return "my_event"

            async def start(self, trigger_callback: Callable[[Dict[str, Any]], None]):
                # Start listening for events
                # When event arrives, call trigger_callback(event_data)

        # Register in agenarc.json:
        {
            "name": "my_event",
            "version": "1.0.0",
            "entry": "plugin.py",
            "type": "event",
            "operators": ["MyEventPlugin"]
        }
    """

    @property
    @abstractmethod
    def name(self) -> str:
        """Plugin name."""
        pass

    @property
    def version(self) -> str:
        """Plugin version."""
        return "1.0.0"

    @property
    def description(self) -> str:
        """Plugin description."""
        return ""

    @abstractmethod
    async def start(self, trigger_callback: Callable[[dict[str, Any]], None]) -> None:
        """
        Start listening for events.

        This method should start the event source (WebSocket, HTTP server, etc.)
        and call trigger_callback when events arrive.

        The trigger_callback expects a standardized event payload:
        {
            "source": str,        # Event source name (e.g., "qq", "webhook", "timer")
            "user_id": Any,       # User identifier (format depends on source)
            "group_id": Any,      # Group identifier (0 if not applicable)
            "message": Any,       # Message content (format depends on source)
            "raw": Any,           # Raw event data from source
            "timestamp": int      # Event timestamp (Unix seconds)
        }

        Args:
            trigger_callback: Function to call when an event is received.
                              The callback will trigger the graph execution.
        """
        pass

    async def stop(self) -> None:
        """
        Stop listening for events.

        Override this method to cleanup resources.
        """
        pass


class TriggerCallback:
    """
    Helper class to manage trigger callbacks and graph execution with per-session isolation.
    """

    def __init__(
        self,
        engine: Any,
        state_manager: Any | None = None,
        execution_mode: Any = None,
        max_sessions: int = 256,
    ):
        self.engine = engine
        self.state_manager = state_manager
        from agenarc.engine.executor import ExecutionMode

        self.execution_mode = execution_mode if execution_mode is not None else ExecutionMode.ASYNC
        self._running = False
        self._lock = asyncio.Lock()
        self._max_sessions = max(1, max_sessions)
        self._sessions: OrderedDict[str, Any] = OrderedDict()
        self._session_state: Any | None = None  # Latest/default session state

    def _get_graph_id(self) -> str:
        """Get a graph identifier from source nodes."""
        if not self.engine.graph:
            return "agent"
        source_nodes = (
            self.engine.source_nodes if hasattr(self.engine, "source_nodes") else self.engine._find_source_nodes()
        )
        return source_nodes[0].id if source_nodes else "agent"

    @staticmethod
    def _derive_session_key(event_data: dict[str, Any]) -> str:
        """Isolate multi-turn sessions by source + group/user when present."""
        source = str(event_data.get("source") or "default")
        group_id = event_data.get("group_id")
        user_id = event_data.get("user_id")
        if group_id:
            return f"{source}:group:{group_id}"
        if user_id:
            return f"{source}:user:{user_id}"
        return "default"

    def _get_or_create_session_state(self, session_key: str) -> Any:
        from agenarc.engine.state import StateManager

        if session_key == "default" and self._session_state is not None:
            return self._session_state

        if session_key in self._sessions:
            self._sessions.move_to_end(session_key)
            return self._sessions[session_key]

        state = StateManager(auto_checkpoint=self.engine.enable_checkpoint)
        exec_id = getattr(self.engine, "execution_id", "") or f"event_{session_key}"
        state.initialize(exec_id, self._get_graph_id())
        self._sessions[session_key] = state
        while len(self._sessions) > self._max_sessions:
            self._sessions.popitem(last=False)
        if session_key == "default":
            self._session_state = state
        return state

    async def __call__(self, event_data: dict[str, Any]) -> None:
        """
        Trigger callback - execute graph with event data as payload.

        Args:
            event_data: Standardized event payload
        """
        if not self._running:
            return

        async with self._lock:
            try:
                session_key = self._derive_session_key(event_data)
                state = self._get_or_create_session_state(session_key)

                # Attach session state to engine and execute
                if hasattr(self.engine, "set_state"):
                    self.engine.set_state(state)
                else:
                    self.engine._state = state
                await self.engine.execute(event_data, mode=self.execution_mode)

            except Exception as e:
                logger.error(f"[TriggerCallback] Error executing graph: {e}")
                import traceback

                traceback.print_exc()

    def start(self) -> None:
        """Mark as running."""
        self._running = True

    def stop(self) -> None:
        """Mark as stopped."""
        self._running = False

    def reset_session(self, session_key: str | None = None) -> None:
        """Reset one session or all sessions for new conversation."""
        if session_key is None:
            self._session_state = None
            self._sessions.clear()
        else:
            self._sessions.pop(session_key, None)
            if session_key == "default":
                self._session_state = None
