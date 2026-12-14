"""
Execution Tracing Engine

Provides NodeTrace dataclass and TraceCollector for recording
node-level execution traces with timing, status, and token usage.
"""

import asyncio
import json
import time
from dataclasses import asdict, dataclass, field
from typing import Any


@dataclass
class NodeTrace:
    """Trace record for a single node execution."""

    node_id: str
    node_type: str
    node_label: str
    start_time: float
    end_time: float | None = None
    duration_ms: float | None = None
    status: str = "pending"
    inputs: dict | None = None
    outputs: dict | None = None
    error: str | None = None
    tokens: dict | None = None
    children: list[dict] = field(default_factory=list)


def _truncate_value(
    value: Any,
    max_len: int = 500,
    max_items: int = 25,
    max_keys: int = 40,
    max_depth: int = 5,
    _depth: int = 0,
) -> Any:
    """Recursively truncate strings, lists, dicts, and depth to keep trace memory bounded."""
    if isinstance(value, str):
        return value[:max_len] + "..." if len(value) > max_len else value
    if _depth >= max_depth:
        if isinstance(value, (dict, list)):
            return f"<{type(value).__name__} len={len(value)}>"
        return value
    if isinstance(value, dict):
        items = list(value.items())
        out = {k: _truncate_value(v, max_len, max_items, max_keys, max_depth, _depth + 1) for k, v in items[:max_keys]}
        if len(items) > max_keys:
            out["__truncated_keys__"] = len(items) - max_keys
        return out
    if isinstance(value, list):
        out_list = [
            _truncate_value(item, max_len, max_items, max_keys, max_depth, _depth + 1) for item in value[:max_items]
        ]
        if len(value) > max_items:
            out_list.append(f"... (+{len(value) - max_items} more items)")
        return out_list
    return value


def _extract_tokens(outputs: dict | None) -> dict | None:
    """Extract token usage from LLM node outputs (supports top-level usage or response.usage)."""
    if not outputs or not isinstance(outputs, dict):
        return None
    usage = outputs.get("usage")
    if not isinstance(usage, dict):
        resp = outputs.get("response")
        usage = resp.get("usage") if isinstance(resp, dict) else None
    if not usage or not isinstance(usage, dict):
        return None
    tokens = {}
    if "prompt_tokens" in usage:
        tokens["prompt"] = usage["prompt_tokens"]
    if "completion_tokens" in usage:
        tokens["completion"] = usage["completion_tokens"]
    if "reasoning_tokens" in usage and usage["reasoning_tokens"]:
        tokens["reasoning"] = usage["reasoning_tokens"]
    return tokens if tokens else None


class TraceCollector:
    """
    Collects and manages execution traces for graph node execution.

    Thread-safe via asyncio.Lock. Each execution is keyed by exec_id.
    """

    def __init__(self, max_executions: int = 50, max_nodes_per_execution: int = 500) -> None:
        self._traces: dict[str, list[NodeTrace]] = {}
        self._active: dict[str, dict[str, NodeTrace]] = {}
        self._max_executions = max(1, max_executions)
        self._max_nodes_per_execution = max(10, max_nodes_per_execution)
        self._lock = asyncio.Lock()

    async def start_execution(self, exec_id: str) -> None:
        """Begin tracking a new execution, evicting oldest traces when full."""
        async with self._lock:
            self._traces[exec_id] = []
            self._active[exec_id] = {}
            while len(self._traces) > self._max_executions:
                oldest_id = next(iter(self._traces))
                self._traces.pop(oldest_id, None)
                self._active.pop(oldest_id, None)

    async def start_node(
        self,
        exec_id: str,
        node_id: str,
        node_type: str,
        label: str,
        inputs: dict | None = None,
    ) -> None:
        """Record the start of a node execution."""
        trace = NodeTrace(
            node_id=node_id,
            node_type=node_type,
            node_label=label,
            start_time=time.time(),
            status="running",
            inputs=_truncate_value(inputs) if inputs else None,
        )
        async with self._lock:
            if exec_id not in self._active:
                self._active[exec_id] = {}
            self._active[exec_id][node_id] = trace
            if exec_id not in self._traces:
                self._traces[exec_id] = []

    async def end_node(
        self,
        exec_id: str,
        node_id: str,
        outputs: dict | None = None,
        error: str | None = None,
        tokens: dict | None = None,
    ) -> None:
        """Record the completion of a node execution."""
        async with self._lock:
            active_nodes = self._active.get(exec_id, {})
            trace = active_nodes.pop(node_id, None)
            if trace is None:
                return

            now = time.time()
            trace.end_time = now
            trace.duration_ms = (now - trace.start_time) * 1000

            if error:
                trace.status = "failed"
                trace.error = error
            else:
                trace.status = "success"
                trace.outputs = _truncate_value(outputs) if outputs else None
                trace.tokens = tokens or _extract_tokens(outputs)

            exec_traces = self._traces[exec_id]
            exec_traces.append(trace)
            if len(exec_traces) > self._max_nodes_per_execution:
                del exec_traces[: len(exec_traces) - self._max_nodes_per_execution]

    async def add_children(self, exec_id: str, node_id: str, children: list[dict]) -> None:
        """Add child branch info to a running or completed node trace."""
        async with self._lock:
            active_trace = self._active.get(exec_id, {}).get(node_id)
            if active_trace is not None:
                active_trace.children.extend(children)
                return
            traces = self._traces.get(exec_id, [])
            # Search in reverse to find the most recent trace for this node
            for trace in reversed(traces):
                if trace.node_id == node_id:
                    trace.children.extend(children)
                    break

    def get_trace(self, exec_id: str) -> list[dict]:
        """Get the full trace for an execution as a list of dicts."""
        traces = self._traces.get(exec_id, [])
        return [asdict(t) for t in traces]

    def get_latest(self) -> list[dict] | None:
        """Get the trace for the most recent execution."""
        if not self._traces:
            return None
        latest_id = list(self._traces.keys())[-1]
        return self.get_trace(latest_id)

    def export(self, exec_id: str) -> str:
        """Export execution trace as a JSON string."""
        traces = self._traces.get(exec_id, [])
        total_duration = sum((t.duration_ms or 0) for t in traces)
        data = {
            "exec_id": exec_id,
            "nodes": [asdict(t) for t in traces],
            "total_duration_ms": total_duration,
        }
        return json.dumps(data, ensure_ascii=False, indent=2, default=str)

    def list_executions(self) -> list[str]:
        """Return list of all available execution IDs."""
        return list(self._traces.keys())

    def clear(self, exec_id: str | None = None) -> None:
        """Clear traces. If exec_id is None, clear all."""
        if exec_id:
            self._traces.pop(exec_id, None)
            self._active.pop(exec_id, None)
        else:
            self._traces.clear()
            self._active.clear()
