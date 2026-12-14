"""
State Management

Hierarchical state management for AgenArc execution:
- Global Context (shared across all nodes)
- Local State (per-node state)
- Checkpoints (for interruption and recovery)
"""

import copy
import json
import time
import uuid
import warnings
from collections import OrderedDict
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any


def _safe_deepcopy(value: Any) -> Any:
    """Deep-copy value safely, falling back to shallow copy for unpicklable objects."""
    try:
        return copy.deepcopy(value)
    except Exception:
        return copy.copy(value)


@dataclass
class Checkpoint:
    """Represents a point-in-time snapshot of execution state."""

    id: str
    label: str
    timestamp: float
    global_state: dict[str, Any]
    local_states: dict[str, dict[str, Any]]
    metadata: dict[str, Any] = field(default_factory=dict)


class CheckpointManager:
    """
    Manages checkpoint persistence to disk.

    Provides:
    - File-based checkpoint storage
    - Automatic checkpoint cleanup
    - Checkpoint recovery on restart

    Checkpoints are stored as JSON files in:
        ~/.agenarc/checkpoints/<execution_id>/<checkpoint_id>.json
    """

    def __init__(self, checkpoint_dir: Path | None = None, max_checkpoints: int = 100):
        """
        Initialize CheckpointManager.

        Args:
            checkpoint_dir: Directory for checkpoint files
            max_checkpoints: Maximum checkpoints to keep per execution
        """
        if checkpoint_dir is None:
            checkpoint_dir = Path.home() / ".agenarc" / "checkpoints"

        self._checkpoint_dir = checkpoint_dir
        self._max_checkpoints = max_checkpoints
        self._checkpoints: OrderedDict[str, Checkpoint] = OrderedDict()

        # Ensure directory exists
        self._checkpoint_dir.mkdir(parents=True, exist_ok=True)

    @property
    def checkpoint_dir(self) -> Path:
        """Get checkpoint directory path."""
        return self._checkpoint_dir

    def save_checkpoint(self, checkpoint: Checkpoint) -> str:
        """
        Save checkpoint to disk and memory.

        Args:
            checkpoint: Checkpoint to save

        Returns:
            Checkpoint ID
        """
        # Save to memory
        self._checkpoints[checkpoint.id] = checkpoint

        # Enforce max checkpoints
        while len(self._checkpoints) > self._max_checkpoints:
            oldest = self._checkpoints.popitem(last=False)
            self._delete_checkpoint_file(oldest[1].id, checkpoint.metadata.get("execution_id", "default"))

        # Save to disk
        self._save_to_disk(checkpoint)

        return checkpoint.id

    def load_checkpoint(self, checkpoint_id: str, execution_id: str) -> Checkpoint | None:
        """
        Load checkpoint from disk or memory.

        Args:
            checkpoint_id: Checkpoint ID
            execution_id: Execution ID

        Returns:
            Checkpoint or None if not found
        """
        # Check memory first
        if checkpoint_id in self._checkpoints:
            return self._checkpoints[checkpoint_id]

        # Try to load from disk
        return self._load_from_disk(checkpoint_id, execution_id)

    def list_checkpoints(self, execution_id: str) -> list[Checkpoint]:
        """
        List all checkpoints for an execution.

        Args:
            execution_id: Execution ID

        Returns:
            List of checkpoints
        """
        checkpoints = []

        # Load from disk
        exec_dir = self._checkpoint_dir / execution_id
        if exec_dir.exists():
            for file_path in exec_dir.glob("*.json"):
                checkpoint = self._read_checkpoint_file(file_path)
                if checkpoint:
                    checkpoints.append(checkpoint)

        # Add memory checkpoints
        for checkpoint in self._checkpoints.values():
            if checkpoint.metadata.get("execution_id") == execution_id and checkpoint not in checkpoints:
                checkpoints.append(checkpoint)

        # Sort by timestamp
        checkpoints.sort(key=lambda c: c.timestamp)
        return checkpoints

    def delete_checkpoint(self, checkpoint_id: str, execution_id: str) -> bool:
        """
        Delete a checkpoint.

        Args:
            checkpoint_id: Checkpoint ID
            execution_id: Execution ID

        Returns:
            True if deleted
        """
        # Remove from memory
        if checkpoint_id in self._checkpoints:
            del self._checkpoints[checkpoint_id]

        # Remove from disk
        return self._delete_checkpoint_file(checkpoint_id, execution_id)

    def delete_all_checkpoints(self, execution_id: str) -> None:
        """Delete all checkpoints for an execution."""
        # Clear memory
        to_remove = [cid for cid, cp in self._checkpoints.items() if cp.metadata.get("execution_id") == execution_id]
        for cid in to_remove:
            del self._checkpoints[cid]

        # Clear disk
        exec_dir = self._checkpoint_dir / execution_id
        if exec_dir.exists():
            for file_path in exec_dir.glob("*.json"):
                file_path.unlink()
            exec_dir.rmdir()

    def _get_checkpoint_path(self, checkpoint_id: str, execution_id: str) -> Path:
        """Get file path for checkpoint."""
        exec_dir = self._checkpoint_dir / execution_id
        return exec_dir / f"{checkpoint_id}.json"

    def _save_to_disk(self, checkpoint: Checkpoint) -> None:
        """Save checkpoint to disk."""
        execution_id = checkpoint.metadata.get("execution_id", "default")
        file_path = self._get_checkpoint_path(checkpoint.id, execution_id)

        # Ensure directory exists
        file_path.parent.mkdir(parents=True, exist_ok=True)

        # Serialize checkpoint
        data = {
            "id": checkpoint.id,
            "label": checkpoint.label,
            "timestamp": checkpoint.timestamp,
            "global_state": checkpoint.global_state,
            "local_states": checkpoint.local_states,
            "metadata": checkpoint.metadata,
        }

        # Write atomically
        tmp_path = file_path.with_suffix(".tmp")
        with open(tmp_path, "w", encoding="utf-8") as f:
            json.dump(data, f, default=str)
        tmp_path.replace(file_path)

    def _load_from_disk(self, checkpoint_id: str, execution_id: str) -> Checkpoint | None:
        """Load checkpoint from disk."""
        file_path = self._get_checkpoint_path(checkpoint_id, execution_id)

        if not file_path.exists():
            return None

        return self._read_checkpoint_file(file_path)

    def _read_checkpoint_file(self, file_path: Path) -> Checkpoint | None:
        """Read checkpoint from file."""
        try:
            with open(file_path, encoding="utf-8") as f:
                data = json.load(f)

            return Checkpoint(
                id=data["id"],
                label=data["label"],
                timestamp=data["timestamp"],
                global_state=data["global_state"],
                local_states=data["local_states"],
                metadata=data.get("metadata", {}),
            )
        except (OSError, KeyError, TypeError, json.JSONDecodeError):
            return None

    def _delete_checkpoint_file(self, checkpoint_id: str, execution_id: str) -> bool:
        """Delete checkpoint file."""
        file_path = self._get_checkpoint_path(checkpoint_id, execution_id)
        if file_path.exists():
            file_path.unlink()
            return True
        return False


@dataclass
class StateChange:
    """Represents a state change event."""

    scope: str  # "global", "local", "checkpoint", "restore"
    node_id: str | None = None
    key: str | None = None
    old_value: Any = None
    new_value: Any = None
    checkpoint_id: str | None = None


class StateManager:
    """
    Manages execution state with support for:
    - Hierarchical state (global context + local state)
    - Checkpointing for long-running tasks
    - Interrupt and resume capability

    Architecture:
        Global Context (shared across all nodes)
        ├── execution_id, graph_id
        ├── cross-node shared variables
        └── checkpoint history

        Local State (per-node)
        ├── node-specific variables
        ├── input/output values
        └── retry counters

        Checkpoints
        ├── full state snapshot
        └── used for recovery
    """

    def __init__(
        self,
        max_checkpoints: int = 100,
        auto_checkpoint: bool = False,
        large_object_keys: list[str] = None,
        strict_mode: bool = False,
        checkpoint_manager: CheckpointManager | None = None,
        ctx_root: dict[str, Any] | None = None,
        ctx_mount: tuple[str, ...] = (),
    ):
        self._max_checkpoints = max_checkpoints
        self._auto_checkpoint = auto_checkpoint
        self._checkpoint_manager = checkpoint_manager

        # Copy-on-write configuration
        self._large_object_keys: set[str] = set(large_object_keys or [])
        self._strict_mode = strict_mode

        # Global context (shared across all nodes)
        self._global: dict[str, Any] = {}

        # Per-node local states
        self._local: dict[str, dict[str, Any]] = {}

        # Transactional memory storage
        self._transactional_pending: dict[str, Any] = {}
        self._transactional_enabled: bool = False

        # Dedicated KV storage & persistent MemoryStore (for Storage)
        self._storage: dict[str, Any] = {}
        from agenarc.engine.memory_store import MemoryStore

        self._memory_store: MemoryStore = MemoryStore()

        # Checkpoints
        self._checkpoints: OrderedDict[str, Checkpoint] = OrderedDict()

        # State change listeners
        self._listeners: list[Callable[[StateChange], None]] = []

        # Object ID / fingerprint tracking for in-place mutation detection
        self._origin_ids: dict[str, int] = {}
        self._origin_snapshots: dict[str, Any] = {}

        # Execution metadata
        self._execution_id: str = ""
        self._graph_id: str = ""
        self._write_seq: int = 0
        self._port_write_seq: dict[tuple[str, str], int] = {}

        # Flat user memory tree (`ctx`) with optional mount path for SubGraph auto-mounting
        self._ctx: dict[str, Any] = ctx_root if ctx_root is not None else {}
        self._ctx_mount: tuple[str, ...] = tuple(ctx_mount)
        # Internal per-run engine metadata & control flags (not part of user ctx)
        self._current_session_id: str = "default"
        self._run_flags: dict[str, Any] = {}
        self._iteration: int = 0

    # ========== Execution Metadata ==========

    def initialize(self, execution_id: str, graph_id: str) -> None:
        """Initialize state manager with execution metadata."""
        self._execution_id = execution_id
        self._graph_id = graph_id
        self._global = {
            "execution_id": execution_id,
            "graph_id": graph_id,
        }
        self._write_seq = 0
        self._port_write_seq = {}

    @property
    def execution_id(self) -> str:
        return self._execution_id

    @property
    def graph_id(self) -> str:
        return self._graph_id

    @property
    def current_write_seq(self) -> int:
        return self._write_seq

    @property
    def session_id(self) -> str:
        return self._current_session_id

    @property
    def iteration(self) -> int:
        return self._iteration

    def increment_iteration(self) -> int:
        self._iteration += 1
        return self._iteration

    def begin_run(self, session_id: str | None = None) -> None:
        """Start a fresh execution run (resets internal run flags; flat ctx is untouched)."""
        if session_id:
            self._current_session_id = str(session_id)
        self._run_flags = {}
        self._iteration = 0

    # ========== Flat User Context (`ctx`) & Mount Point ==========

    @property
    def ctx_root(self) -> dict[str, Any]:
        return self._ctx

    @property
    def ctx_mount(self) -> tuple[str, ...]:
        return self._ctx_mount

    def attach_ctx(self, ctx_root: dict[str, Any], ctx_mount: tuple[str, ...] = ()) -> None:
        """Bind this StateManager to a shared flat ctx tree at the given mount path."""
        self._ctx = ctx_root
        self._ctx_mount = tuple(ctx_mount)

    def ctx_bucket(self) -> dict[str, Any]:
        """Return the mounted dict view inside the flat ctx tree (creating mount nodes as needed)."""
        cur = self._ctx
        for segment in self._ctx_mount:
            nxt = cur.get(segment)
            if not isinstance(nxt, dict):
                nxt = {}
                cur[segment] = nxt
            cur = nxt
        return cur

    def get_ctx(self, key: str, default: Any = None) -> Any:
        bucket = self.ctx_bucket()
        if key not in bucket:
            return default
        return bucket[key]

    def set_ctx(self, key: str, value: Any) -> None:
        bucket = self.ctx_bucket()
        bucket[key] = _safe_deepcopy(value)

    def delete_ctx(self, key: str) -> bool:
        bucket = self.ctx_bucket()
        if key in bucket:
            del bucket[key]
            return True
        return False

    def clear_ctx(self) -> None:
        self.ctx_bucket().clear()

    def get_run_flag(self, key: str, default: Any = None) -> Any:
        return self._run_flags.get(key, default)

    def set_run_flag(self, key: str, value: Any) -> None:
        self._run_flags[key] = value

    # ========== Global Context ==========

    def get_global(self, key: str, default: Any = None) -> Any:
        """
        Get value from global context.

        Args:
            key: Variable name
            default: Default value if not found

        Returns:
            Value or default
        """
        return self._global.get(key, default)

    def set_global(self, key: str, value: Any) -> None:
        """
        Set value in global context.

        Args:
            key: Variable name
            value: Value to set
        """
        old_value = self._global.get(key)
        self._global[key] = value
        self._notify(StateChange(scope="global", key=key, old_value=old_value, new_value=value))

    def get(self, key: str, default: Any = None) -> Any:
        """Alias for get_global."""
        return self.get_global(key, default)

    def set(self, key: str, value: Any) -> None:
        """Alias for set_global."""
        self.set_global(key, value)

    # ========== Transactional Memory ==========

    def enable_transaction(self) -> None:
        """Enable transactional mode for Storage operations."""
        self._transactional_enabled = True
        self._transactional_pending = {}

    def get_transactional(self, key: str, default: Any = None) -> Any:
        """Get value, checking pending transactional writes first."""
        if key in self._transactional_pending:
            return self._transactional_pending[key]
        return self._global.get(key, default)

    def set_transactional(self, key: str, value: Any) -> None:
        """Set value in transactional pending (not committed yet)."""
        self._transactional_pending[key] = value

    def commit_transaction(self) -> None:
        """Commit all pending transactional writes to global state, KV storage, and MemoryStore."""
        for key, value in self._transactional_pending.items():
            if value is None:
                self._global.pop(key, None)
                self._storage.pop(key, None)
            else:
                self._global[key] = value
                self._storage[key] = value
        self._transactional_pending = {}
        self._transactional_enabled = False
        if self._memory_store.in_transaction:
            self._memory_store.commit_transaction()

    def rollback_transaction(self) -> None:
        """Rollback all pending transactional writes."""
        self._transactional_pending = {}
        self._transactional_enabled = False
        if self._memory_store.in_transaction:
            self._memory_store.rollback_transaction()

    @property
    def in_transaction(self) -> bool:
        """Check if transaction is in progress."""
        return self._transactional_enabled or self._memory_store.in_transaction

    # ========== Dedicated KV Storage (Storage) ==========

    def get_storage(self, key: str, default: Any = None) -> tuple[Any, bool]:
        """Get value from KV storage; checks pending transactional writes first."""
        if self._transactional_enabled and key in self._transactional_pending:
            val = self._transactional_pending[key]
            return (val, val is not None)
        if key in self._storage:
            return (self._storage[key], True)
        return (default, False)

    def set_storage(self, key: str, value: Any) -> None:
        """Write value to KV storage (or transactional pending if active)."""
        if self._transactional_enabled:
            self._transactional_pending[key] = value
        else:
            self._storage[key] = value

    def delete_storage(self, key: str) -> None:
        """Delete key from KV storage (or mark deletion in transaction)."""
        if self._transactional_enabled:
            self._transactional_pending[key] = None
        else:
            self._storage.pop(key, None)

    # ========== Local State ==========

    def get_local(self, node_id: str, key: str, default: Any = None) -> Any:
        """
        Get value from node's local state.

        Args:
            node_id: Node ID
            key: Variable name
            default: Default value if not found

        Returns:
            Value or default
        """
        node_state = self._local.get(node_id, {})
        return node_state.get(key, default)

    def set_local(self, node_id: str, key: str, value: Any) -> None:
        """
        Set value in node's local state.

        Args:
            node_id: Node ID
            key: Variable name
            value: Value to set
        """
        if node_id not in self._local:
            self._local[node_id] = {}

        old_value = self._local[node_id].get(key)
        self._local[node_id][key] = value

        self._notify(StateChange(scope="local", node_id=node_id, key=key, old_value=old_value, new_value=value))

    def get_node_state(self, node_id: str) -> dict[str, Any]:
        """
        Get entire local state for a node.

        Args:
            node_id: Node ID

        Returns:
            Copy of node's local state
        """
        return self._local.get(node_id, {}).copy()

    def set_node_state(self, node_id: str, state: dict[str, Any]) -> None:
        """
        Set entire local state for a node.

        Args:
            node_id: Node ID
            state: State dictionary
        """
        self._local[node_id] = state.copy()
        self._notify(StateChange(scope="local", node_id=node_id, key="*", new_value=state))

    def clear_node_state(self, node_id: str) -> None:
        """
        Clear all state for a node.

        Args:
            node_id: Node ID
        """
        if node_id in self._local:
            old_state = self._local[node_id].copy()
            del self._local[node_id]
            self._notify(StateChange(scope="local", node_id=node_id, key="*", old_value=old_state, new_value=None))

    # ========== Node Output Storage ==========

    def store_output(self, node_id: str, outputs: dict[str, Any]) -> None:
        """
        Store node outputs for downstream consumption.

        Each output port value is stored directly in context with key:
        nodes.{node_id}.{port_name} = value

        Cleans up stale entries from previous executions before storing.

        Args:
            node_id: Node ID
            outputs: Output dictionary from node execution
        """
        if node_id not in self._local:
            self._local[node_id] = {}

        # Clean up stale entries from previous executions
        old_keys = [k for k in self._global if k.startswith(f"nodes.{node_id}.")]
        for k in old_keys:
            del self._global[k]

        # Store full outputs dict for backward compatibility
        self._local[node_id]["_outputs"] = outputs
        self._global[f"nodes.{node_id}.outputs"] = outputs

        # Store each output port directly with key = nodes.{node_id}.{port_name}
        self._write_seq += 1
        for port_name, value in outputs.items():
            self._global[f"nodes.{node_id}.{port_name}"] = value
            self._port_write_seq[(node_id, port_name)] = self._write_seq

    def get_port_write_seq(self, node_id: str, port_name: str) -> int:
        """Return the monotonic write sequence for a node output port (0 if never written)."""
        return self._port_write_seq.get((node_id, port_name), 0)

    @staticmethod
    def _extract_subpath(root_val: Any, sub_parts: list[str], *, is_message_root: bool = False) -> Any:
        """Resolve a nested dict/list/attribute path with virtual helpers on assistant messages."""
        cur = root_val
        for idx, seg in enumerate(sub_parts):
            if cur is None:
                return None
            if idx == 0 and is_message_root and isinstance(cur, dict) and cur.get("role") == "assistant":
                if seg == "reasoning" and "reasoning" not in cur:
                    cur = cur.get("reasoning_content", "")
                    continue
                if seg == "tool_calls" and "tool_calls" not in cur:
                    cur = []
                    continue
                if seg == "content" and "content" not in cur:
                    cur = ""
                    continue

            if isinstance(cur, dict):
                if seg not in cur:
                    return None
                cur = cur[seg]
            elif isinstance(cur, (list, tuple)):
                if not seg.isdigit():
                    return None
                pos = int(seg)
                if pos < 0 or pos >= len(cur):
                    return None
                cur = cur[pos]
            elif not seg.startswith("_") and hasattr(cur, seg):
                cur = getattr(cur, seg)
            else:
                return None
        return cur

    def resolve_output_value(self, node_id: str, port_path: str) -> tuple[Any, int]:
        """Resolve an output port or dotted subfield path (e.g. 'message.content') and its write seq."""
        if not port_path:
            return None, 0

        exact_key = f"nodes.{node_id}.{port_path}"
        if (node_id, port_path) in self._port_write_seq or exact_key in self._global:
            return self._global.get(exact_key), self._port_write_seq.get((node_id, port_path), 0)

        if "." in port_path:
            parts = port_path.split(".")
            for i in range(len(parts) - 1, 0, -1):
                root_port = ".".join(parts[:i])
                root_key = f"nodes.{node_id}.{root_port}"
                if (node_id, root_port) in self._port_write_seq or root_key in self._global:
                    root_val = self._global.get(root_key)
                    write_seq = self._port_write_seq.get((node_id, root_port), 0)
                    resolved = self._extract_subpath(
                        root_val,
                        parts[i:],
                        is_message_root=(parts[i - 1] == "message"),
                    )
                    return resolved, write_seq

        return None, 0

    def get_output(self, node_id: str, port_name: str) -> Any:
        """
        Get output from a specific node port (or dotted destructured subfield).

        Args:
            node_id: Node ID
            port_name: Output port name or dotted path (e.g. "message.content")

        Returns:
            Output value or None
        """
        outputs = self._local.get(node_id, {}).get("_outputs", {})
        if port_name in outputs:
            return outputs.get(port_name)
        value, write_seq = self.resolve_output_value(node_id, port_name)
        return value if write_seq > 0 or value is not None else None

    def get_node_outputs(self, node_id: str) -> dict[str, Any]:
        """
        Get all outputs from a node.

        Args:
            node_id: Node ID

        Returns:
            All node outputs
        """
        return self._local.get(node_id, {}).get("_outputs", {})

    # ========== Checkpointing ==========

    def checkpoint(self, label: str = None) -> str:
        """
        Create a checkpoint of current state.

        Args:
            label: Optional label for this checkpoint

        Returns:
            Checkpoint ID for later restoration
        """
        checkpoint_id = str(uuid.uuid4())

        checkpoint = Checkpoint(
            id=checkpoint_id,
            label=label or f"checkpoint_{len(self._checkpoints)}",
            timestamp=time.time(),
            global_state=_safe_deepcopy(self._global),
            local_states={node_id: _safe_deepcopy(state) for node_id, state in self._local.items()},
        )

        self._checkpoints[checkpoint_id] = checkpoint

        # Persist to disk via CheckpointManager if available
        if self._checkpoint_manager:
            checkpoint.metadata["execution_id"] = self._execution_id
            self._checkpoint_manager.save_checkpoint(checkpoint)

        # Enforce max checkpoints (FIFO eviction)
        while len(self._checkpoints) > self._max_checkpoints:
            self._checkpoints.popitem(last=False)

        self._notify(StateChange(scope="checkpoint", checkpoint_id=checkpoint_id))

        return checkpoint_id

    def restore(self, checkpoint_id: str) -> bool:
        """
        Restore state from checkpoint.

        Args:
            checkpoint_id: Checkpoint ID to restore

        Returns:
            True if successful, False if checkpoint not found
        """
        checkpoint = self._checkpoints.get(checkpoint_id)
        if not checkpoint and self._checkpoint_manager:
            checkpoint = self._checkpoint_manager.load_checkpoint(checkpoint_id, self._execution_id)
            if checkpoint:
                self._checkpoints[checkpoint_id] = checkpoint

        if not checkpoint:
            return False

        # Restore global state
        self._global = _safe_deepcopy(checkpoint.global_state)

        # Restore local states
        self._local = {node_id: _safe_deepcopy(state) for node_id, state in checkpoint.local_states.items()}

        self._notify(StateChange(scope="restore", checkpoint_id=checkpoint_id))

        return True

    def get_checkpoint(self, checkpoint_id: str) -> Checkpoint | None:
        """
        Get checkpoint metadata without restoring.

        Args:
            checkpoint_id: Checkpoint ID

        Returns:
            Checkpoint object or None
        """
        return self._checkpoints.get(checkpoint_id)

    def list_checkpoints(self) -> list[Checkpoint]:
        """
        List all checkpoints.

        Returns:
            List of checkpoints in creation order
        """
        return list(self._checkpoints.values())

    def get_latest_checkpoint(self) -> Checkpoint | None:
        """
        Get the most recent checkpoint.

        Returns:
            Latest checkpoint or None
        """
        if not self._checkpoints:
            return None
        return list(self._checkpoints.values())[-1]

    # ========== Snapshot & Restore ==========

    def snapshot(self) -> dict[str, Any]:
        """
        Create a snapshot of entire state.

        Returns:
            Snapshot dictionary
        """
        return {
            "execution_id": self._execution_id,
            "graph_id": self._graph_id,
            "global": self._global.copy(),
            "local": {node_id: state.copy() for node_id, state in self._local.items()},
            "checkpoint_ids": list(self._checkpoints.keys()),
        }

    def restore_snapshot(self, snapshot: dict[str, Any]) -> None:
        """
        Restore state from snapshot.

        Args:
            snapshot: Snapshot dictionary from snapshot()
        """
        self._execution_id = snapshot.get("execution_id", "")
        self._graph_id = snapshot.get("graph_id", "")
        self._global = snapshot.get("global", {}).copy()
        self._local = {node_id: state.copy() for node_id, state in snapshot.get("local", {}).items()}

    # ========== Listeners ==========

    def add_listener(self, listener: Callable[[StateChange], None]) -> None:
        """
        Add state change listener.

        Args:
            listener: Callback function
        """
        self._listeners.append(listener)

    def remove_listener(self, listener: Callable[[StateChange], None]) -> None:
        """
        Remove state change listener.

        Args:
            listener: Callback function to remove
        """
        if listener in self._listeners:
            self._listeners.remove(listener)

    def _notify(self, change: StateChange) -> None:
        """Notify all listeners of state change."""
        for listener in self._listeners:
            try:
                listener(change)
            except Exception as e:
                import logging

                logging.error(f"State listener error: {e}")

    # ========== Context Access ==========

    def get_context(self) -> "ExecutionContext":
        """
        Get ExecutionContext for operator execution.

        Returns:
            ExecutionContext object
        """
        return ExecutionContext(self)


class ExecutionContext:
    """
    Context object passed to operators during execution.

    Provides a clean interface to the StateManager with Copy-on-Write support
    for large objects and in-place mutation detection in strict mode.
    """

    def __init__(
        self,
        state_manager: StateManager,
        node_id: str | None = None,
        node_type: str | None = None,
        node_config: dict[str, Any] | None = None,
        node_meta: dict[str, Any] | None = None,
    ):
        self._state = state_manager
        self._node_id = node_id
        self._node_type = node_type
        self._node_config = node_config
        self._node_meta = node_meta
        self._cache: dict[str, Any] = {}  # CoW cache for large objects

    @property
    def node_id(self) -> str | None:
        return self._node_id

    @property
    def node_type(self) -> str | None:
        return self._node_type

    @property
    def node_config(self) -> dict[str, Any]:
        return self._node_config if self._node_config is not None else self._state.get_global("_node_config", {})

    @property
    def execution_id(self) -> str:
        return self._state.execution_id

    @property
    def graph_id(self) -> str:
        return self._state.graph_id

    @property
    def session_id(self) -> str:
        return self._state.session_id

    @property
    def iteration(self) -> int:
        return self._state.iteration

    @property
    def ctx_mount(self) -> tuple[str, ...]:
        return self._state.ctx_mount

    def ctx_bucket(self) -> dict[str, Any]:
        """Return the mounted flat ctx dict for this graph/subgraph."""
        return self._state.ctx_bucket()

    def get_run(self, key: str, default: Any = None) -> Any:
        """Read a per-run value (cleared automatically on each execute() call)."""
        return self._state.get_run_flag(key, default)

    def set_run(self, key: str, value: Any) -> None:
        """Write a per-run value (cleared automatically on each execute() call)."""
        self._state.set_run_flag(key, value)

    def get_ctx(self, key: str, default: Any = None) -> Any:
        """Read a value from the mounted flat ctx."""
        return self._state.get_ctx(key, default)

    def set_ctx(self, key: str, value: Any) -> None:
        """Write a value to the mounted flat ctx."""
        self._state.set_ctx(key, value)

    def delete_ctx(self, key: str) -> bool:
        """Delete a key from the mounted flat ctx."""
        return self._state.delete_ctx(key)

    def clear_ctx(self) -> None:
        """Clear all keys in the mounted flat ctx."""
        self._state.clear_ctx()

    def get(self, key: str, default: Any = None) -> Any:
        """
        Get value from node-scoped metadata or global context with CoW support.

        For large_object_keys: returns a cached deep copy (CoW)
        For strict_mode: tracks snapshot for in-place mutation detection
        """
        # Node-scoped metadata (isolated per concurrent node execution)
        if key == "_node_config" and self._node_config is not None:
            return self._node_config
        if key == "_node_id" and self._node_id is not None:
            return self._node_id
        if key == "_node_type" and self._node_type is not None:
            return self._node_type
        if self._node_meta is not None and key in self._node_meta:
            return self._node_meta[key]

        value = self._state.get_global(key, default)

        if value is None:
            return default

        # Large object keys use Copy-on-Write
        if key in self._state._large_object_keys:
            if key not in self._cache:
                self._cache[key] = copy.deepcopy(value)
            return self._cache[key]

        # Track snapshot for in-place mutation detection in strict mode
        if self._state._strict_mode and key not in self._cache and isinstance(value, (list, dict, set)):
            self._state._origin_ids[key] = id(value)
            self._state._origin_snapshots[key] = _safe_deepcopy(value)

        return value

    def set(self, key: str, value: Any) -> None:
        """
        Set value in global context.

        Always stores a deep copy to prevent external modification.
        """
        if key in self._state._large_object_keys:
            # Large object: invalidate cache and store deep copy
            self._cache[key] = copy.deepcopy(value)
            self._state.set_global(key, self._cache[key])
        else:
            # Normal object: store deep copy
            self._state.set_global(key, _safe_deepcopy(value))

        # Update tracking in strict mode
        if self._state._strict_mode:
            stored = self._state.get_global(key)
            self._state._origin_ids[key] = id(stored)
            if isinstance(stored, (list, dict, set)):
                self._state._origin_snapshots[key] = _safe_deepcopy(stored)
            else:
                self._state._origin_snapshots.pop(key, None)

    def post_node_execute(self, node_id: str) -> None:
        """
        Check for in-place mutations after node execution.

        Called by the executor after each node completes.
        Detects if a non-large_object mutable container was mutated in-place
        (e.g., list.append(), dict['key'] = value) without going through set().
        """
        if not self._state._strict_mode:
            return

        for key in list(self._state._origin_snapshots):
            if key in self._state._large_object_keys:
                continue  # Large objects use CoW, no mutation risk
            current = self._state.get_global(key)
            if current is None:
                continue
            original_snapshot = self._state._origin_snapshots[key]
            if current != original_snapshot:
                warnings.warn(
                    f"Node '{node_id}' performed in-place mutation on '{key}' "
                    f"without declaring it as large_object. This can cause "
                    f"data races in PARALLEL mode. Declare it in "
                    f"manifest.json runtime.large_object_keys or use "
                    f"context.set() instead of direct mutation.",
                    RuntimeWarning,
                    stacklevel=2,
                )
                # Update tracking to avoid repeated warnings
                self._state._origin_ids[key] = id(current)
                self._state._origin_snapshots[key] = _safe_deepcopy(current)

    def get_node_output(self, node_id: str, port_name: str) -> Any:
        """Get output from a specific node port."""
        return self._state.get_output(node_id, port_name)

    def get_node_outputs(self, node_id: str) -> dict[str, Any]:
        """Get all outputs from a node."""
        return self._state.get_node_outputs(node_id)

    def checkpoint(self, label: str = None) -> str:
        """Create a checkpoint."""
        return self._state.checkpoint(label)

    def restore(self, checkpoint_id: str) -> bool:
        """Restore from checkpoint."""
        return self._state.restore(checkpoint_id)

    def snapshot(self) -> dict[str, Any]:
        """Create a full state snapshot."""
        return self._state.snapshot()

    def restore_snapshot(self, snapshot: dict[str, Any]) -> None:
        """Restore from snapshot."""
        self._state.restore_snapshot(snapshot)
