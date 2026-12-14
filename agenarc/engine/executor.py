"""
Execution Engine

Core execution engine for AgenArc directed-graph Agent orchestration.

Architecture:
    ExecutionEngine
    ├── Loader (Graph parsing)
    ├── Scheduler (Control flow scheduling)
    ├── Executor (Node execution)
    ├── PluginManager (Operator loading)
    └── StateManager (Context + Checkpoint)
"""

import asyncio
import inspect
import logging
import uuid
from dataclasses import dataclass, field
from enum import Enum, StrEnum, auto
from pathlib import Path
from typing import TYPE_CHECKING, Any, Optional

from agenarc.engine.evaluator import resolve_vfs_and_template
from agenarc.engine.hooks import ExecutionHook, dispatch_hook
from agenarc.engine.state import ExecutionContext, StateManager
from agenarc.engine.trace import TraceCollector, _extract_tokens
from agenarc.graph.traversal import GraphTraversal
from agenarc.protocol.loader import ProtocolLoader
from agenarc.protocol.schema import (
    AutonomyLevel,
    ErrorHandling,
    ErrorStrategy,
    Graph,
    Node,
    NodeType,
    Permissions,
)

logger = logging.getLogger(__name__)

if TYPE_CHECKING:
    from agenarc.operators.operator import IOperator
    from agenarc.plugins.manager import PluginManager


class NodeStatus(StrEnum):
    """Node execution status."""

    PENDING = "pending"
    RUNNING = "running"
    COMPLETED = "completed"
    FAILED = "failed"
    SKIPPED = "skipped"
    WAITING = "waiting"


class ExecutionMode(Enum):
    """Execution mode."""

    SYNC = auto()
    ASYNC = auto()
    PARALLEL = auto()


@dataclass
class ExecutionResult:
    """Result of a node execution."""

    node_id: str
    status: NodeStatus
    outputs: dict[str, Any] = field(default_factory=dict)
    error: Exception | None = None
    duration_ms: float = 0


@dataclass
class GraphResult:
    """Result of a complete graph execution."""

    execution_id: str
    status: str  # "success", "failed", "partial"
    node_results: dict[str, ExecutionResult] = field(default_factory=dict)
    final_outputs: dict[str, Any] = field(default_factory=dict)
    error: Exception | None = None
    duration_ms: float = 0


class ExecutionEngine:
    """
    Core execution engine for directed-graph Agent orchestration.

    Loads protocol, parses graph, and executes nodes in topological order
    with support for:
    - Sequential and parallel execution
    - Error handling and retry
    - Checkpoint and resume
    - Custom operators via PluginManager

    Usage:
        engine = ExecutionEngine(plugin_manager)
        engine.load_protocol("flow.json")
        result = await engine.execute()
    """

    def __init__(
        self,
        plugin_manager: Optional["PluginManager"] = None,
        max_parallel: int = 4,
        enable_checkpoint: bool = True,
        checkpoint_dir: Path | None = None,
    ):
        self.plugin_manager = plugin_manager
        self.max_parallel = max_parallel
        self.enable_checkpoint = enable_checkpoint
        self._checkpoint_dir = checkpoint_dir

        # Internal state
        self._graph: Graph | None = None
        self._traversal: GraphTraversal | None = None
        self._state: StateManager | None = None
        self._operators: dict[str, IOperator] = {}
        self._prepared_operators: set[str] = set()
        self._adjacency: dict[str, list[str]] = {}  # For loop support

        # Manifest permissions (for Trust-based Autonomy) & immutable paths
        self._permissions: Permissions = Permissions()
        self._immutable_paths: list[str] = []
        self._hot_reload: bool = False
        self._large_object_keys: list[str] = []

        # Bundle path for VFS resolution
        self._bundle_path: Any | None = None

        # Execution tracking
        self._node_statuses: dict[str, NodeStatus] = {}
        self._node_errors: dict[str, Exception] = {}
        self._has_error_skip: bool = False
        self._execution_id: str = ""

        # Built-in operators registry
        self._builtin_operators: dict[str, type] = {}

        # Operator timeout
        self._operator_timeout: int = 300

        # Running flag
        self._running: bool = False

        # Execution tracing
        self._trace: TraceCollector = TraceCollector()
        self._exec_count: int = 0
        self._current_exec_id: str = ""
        self._current_exec_mode: ExecutionMode = ExecutionMode.ASYNC

        # Router iteration tracking for loop control
        self._router_iterations: dict[str, int] = {}
        # Per-node last execution write_seq watermark (for loop port freshness)
        self._node_last_exec_seq: dict[str, int] = {}

        # Lifecycle hooks (used by VisualizationServer / SDK observers)
        self._hooks: list[ExecutionHook] = []

    def add_hook(self, hook: ExecutionHook) -> None:
        """Register an ExecutionHook observer."""
        if hook not in self._hooks:
            self._hooks.append(hook)

    def remove_hook(self, hook: ExecutionHook) -> None:
        """Unregister an ExecutionHook observer."""
        if hook in self._hooks:
            self._hooks.remove(hook)

    def load_manifest(self, manifest_path: Any) -> None:
        """
        Load and validate manifest.json from .agrc bundle using the unified v1.0 parser.

        Args:
            manifest_path: Path to manifest.json or .agrc bundle directory
        """
        from agenarc.protocol.manifest import load_manifest as _load_manifest

        try:
            manifest = _load_manifest(manifest_path)
            self._manifest = manifest
            self._permissions = manifest.permissions
            self._immutable_paths = list(manifest.immutable_paths)
            self._hot_reload = manifest.hot_reload
            self._large_object_keys = list(manifest.large_object_keys)
            if self._large_object_keys and self._state is not None:
                self._state._large_object_keys.update(self._large_object_keys)
        except Exception as e:
            logger.warning("Failed to load manifest, using defaults: %s", e)

    def register_builtin_operator(self, node_type: str, operator_class: type) -> None:
        """
        Register a built-in operator class for a node type.

        Args:
            node_type: Node type string this operator handles
            operator_class: Operator class
        """
        self._builtin_operators[node_type] = operator_class

    def register_default_operators(self) -> None:
        """Register all standard built-in operators via OperatorRegistry."""
        from agenarc.operators.registry import get_default_registry

        for node_type, op_cls in get_default_registry().as_dict().items():
            self._builtin_operators[node_type] = op_cls

    def set_bundle_path(self, bundle_path: Any) -> None:
        """
        Set the bundle path for VFS resolution.

        Args:
            bundle_path: Path to the .agrc bundle directory
        """
        self._bundle_path = bundle_path

    def _find_source_nodes(self) -> list[Node]:
        """
        Find all source nodes (nodes with no incoming data edges).

        Control-flow-only edges (no sourcePort, e.g. →trigger for session)
        do not block source node detection.

        Returns:
            List of source nodes
        """
        if self._graph is None:
            return []

        if not self._graph.edges:
            # No edges at all - all nodes are source nodes
            return list(self._graph.nodes)

        # Ignore control-flow-only session back-edges pointing to Trigger nodes;
        # all other control-flow edges are real dependencies.
        trigger_ids = {
            node.id
            for node in self._graph.nodes
            if str(getattr(getattr(node, "type", None), "value", getattr(node, "type", ""))) == "Trigger"
        }
        target_nodes = {edge.target for edge in self._graph.edges if edge.sourcePort or edge.target not in trigger_ids}
        source_nodes = [node for node in self._graph.nodes if node.id not in target_nodes]
        return source_nodes

    def _get_entry_nodes(self) -> list[Node]:
        """
        Get entry node(s) for execution.

        Auto-detects source nodes (nodes with no incoming edges).

        Returns:
            List of entry nodes

        Raises:
            ValueError: If no entry point can be determined
        """
        # Auto-detect source nodes
        source_nodes = self._find_source_nodes()
        if not source_nodes:
            raise ValueError("No source nodes found. Graph may be empty or all nodes have incoming edges.")

        return source_nodes

    def load_protocol(self, source: Any, validate: bool = True) -> None:
        """
        Load and validate a protocol.

        Args:
            source: File path or dict containing protocol
            validate: Whether to validate against schema

        Raises:
            LoaderError: If loading fails
            SchemaValidationError: If validation fails
        """
        loader = ProtocolLoader(validate=validate)
        self._graph = loader.load(source)
        self._traversal = GraphTraversal(self._graph)
        if self._bundle_path is None and isinstance(source, (str, Path)):
            src_path = Path(source)
            if src_path.is_dir():
                self._bundle_path = src_path
            elif src_path.is_file() and src_path.name == "flow.json":
                self._bundle_path = src_path.parent

        # Build adjacency list for loop support
        self._adjacency = {node.id: [] for node in self._graph.nodes}
        for edge in self._graph.edges:
            if edge.source in self._adjacency:
                self._adjacency[edge.source].append(edge.target)

        # Validate graph structure
        errors = self._traversal.validate()
        if errors:
            raise ValueError(f"Graph validation errors: {', '.join(errors)}")

        # Reset execution state and operator cache
        self._node_statuses = {node.id: NodeStatus.PENDING for node in self._graph.nodes}
        self._node_errors = {}
        self._operators.clear()
        self._prepared_operators.clear()
        self._router_iterations.clear()

    def get_operator(self, node: Node) -> Optional["IOperator"]:
        """
        Get operator for a node (cached per node.id for stateful / client reuse).

        Args:
            node: Node to get operator for

        Returns:
            Operator instance or None
        """
        if node.id in self._operators:
            return self._operators[node.id]

        node_config = node.config.data if node.config and node.config.data else node.metadata.get("config", {})

        # Plugin node type - always use plugin manager
        if node.type == NodeType.PLUGIN:
            if self.plugin_manager:
                plugin_name = node_config.get("plugin", "")
                function_name = node_config.get("function", "")
                if plugin_name and function_name:
                    op = self.plugin_manager.get_operator(plugin_name, function_name)
                    if op is not None:
                        self._operators[node.id] = op
                    return op
            return None

        # Check built-in operators first
        if node.type.value in self._builtin_operators:
            operator_class = self._builtin_operators[node.type.value]
            op = operator_class()
            self._operators[node.id] = op
            return op

        # Check plugin manager for unknown types (backward compatibility)
        if self.plugin_manager:
            plugin_name = node_config.get("plugin", "builtin")
            function_name = node_config.get("function", "")
            op = self.plugin_manager.get_operator(plugin_name, function_name)
            if op is not None:
                self._operators[node.id] = op
            return op

        return None

    async def close(self) -> None:
        """Clean up all cached operator instances."""
        for op in self._operators.values():
            cleanup_fn = getattr(op, "cleanup", None)
            if callable(cleanup_fn):
                try:
                    res = cleanup_fn()
                    if inspect.isawaitable(res):
                        await res
                except Exception as e:
                    logger.warning("Operator cleanup failed for %s: %s", getattr(op, "name", op), e)
        self._operators.clear()
        self._prepared_operators.clear()

    async def __aenter__(self) -> "ExecutionEngine":
        return self

    async def __aexit__(self, exc_type: Any, exc_val: Any, exc_tb: Any) -> None:
        await self.close()

    async def execute(
        self,
        initial_inputs: dict[str, Any] = None,
        mode: ExecutionMode = ExecutionMode.ASYNC,
        session_id: str | None = None,
        shared_ctx: dict[str, Any] | None = None,
        ctx_mount: tuple[str, ...] = (),
        dry_run: bool = False,
    ) -> GraphResult:
        """
        Execute the loaded graph.

        Args:
            initial_inputs: Initial input values to set in context
            mode: Execution mode (sync/async/parallel)

        Returns:
            GraphResult with execution results

        Raises:
            RuntimeError: If no graph is loaded
        """
        if not self._graph:
            raise RuntimeError("No graph loaded. Call load_protocol() first.")

        # Initialize per-execution tracking
        self._execution_id = str(uuid.uuid4())
        self._node_statuses = {node.id: NodeStatus.PENDING for node in self._graph.nodes}
        self._node_errors = {}
        self._has_error_skip = False
        self._router_iterations.clear()
        self._node_last_exec_seq.clear()

        # Reuse existing state if already set (e.g., from REPL session)
        if self._state is None:
            cp_manager = None
            if self.enable_checkpoint and self._checkpoint_dir is not None:
                from agenarc.engine.state import CheckpointManager

                cp_manager = CheckpointManager(checkpoint_dir=self._checkpoint_dir)
            self._state = StateManager(
                auto_checkpoint=self.enable_checkpoint,
                checkpoint_manager=cp_manager,
                ctx_root=shared_ctx,
                ctx_mount=ctx_mount,
            )
            # Use first source node as graph_id, or "graph" if no nodes
            source_nodes = self._find_source_nodes()
            graph_id = source_nodes[0].id if source_nodes else "graph"
            self._state.initialize(self._execution_id, graph_id)
        elif shared_ctx is not None:
            self._state.attach_ctx(shared_ctx, ctx_mount)

        # Resolve session_id (explicit > initial_inputs['session_id'] > event meta > 'default')
        resolved_session_id = session_id
        if not resolved_session_id and isinstance(initial_inputs, dict):
            if initial_inputs.get("session_id"):
                resolved_session_id = str(initial_inputs["session_id"])
            elif isinstance(initial_inputs.get("meta"), dict):
                meta = initial_inputs["meta"]
                if meta.get("session_id"):
                    resolved_session_id = str(meta["session_id"])
                elif meta.get("group_id"):
                    resolved_session_id = f"group:{meta['group_id']}"
                elif meta.get("user_id"):
                    resolved_session_id = f"user:{meta['user_id']}"
        self._state.begin_run(session_id=resolved_session_id or self._state.session_id)
        self._state.set_global("_dry_run", bool(dry_run))

        # Seed initial inputs
        if initial_inputs:
            for key, value in initial_inputs.items():
                self._state.set_global(key, value)

        # Set manifest autonomy level for Script_Node operators
        autonomy_value = 1
        if self._permissions.autonomy_level == AutonomyLevel.LEVEL_2_AUTONOMOUS:
            autonomy_value = 2
        elif self._permissions.autonomy_level == AutonomyLevel.LEVEL_3_SELF_EVOLVING:
            autonomy_value = 3
        self._state.set_global("_manifest_autonomy_level", autonomy_value)
        self._state.set_global("_gas_budget", self._permissions.gas_budget)
        self._state.set_global("_max_memory_mb", self._permissions.max_memory_mb)
        manifest_obj = getattr(self, "_manifest", None)
        agent_id = (
            (manifest_obj.name if manifest_obj and manifest_obj.name else None)
            or (Path(self._bundle_path).stem if self._bundle_path else None)
            or "default"
        )
        self._state.set_global("_agent_id", agent_id)
        if self._immutable_paths:
            self._state.set_global("_immutable_paths", list(self._immutable_paths))
        if self._large_object_keys:
            self._state._large_object_keys.update(self._large_object_keys)

        # Set bundle path and rwx VFS permissions
        if self._bundle_path:
            self._state.set_global("_bundle_path", self._bundle_path)
            self._state.set_global("_vfs_permissions", self._permissions.to_vfs_permissions())

        # Get entry point(s) - auto-detect if not specified
        entry_nodes = self._get_entry_nodes()

        # Store active execution mode for SubGraph propagation
        self._current_exec_mode = mode
        # Initialize execution tracing
        self._current_exec_id = f"exec_{self._exec_count}"
        await self._trace.start_execution(self._current_exec_id)
        self._exec_count += 1

        # Track execution
        self._running = True
        start_time = asyncio.get_event_loop().time()
        await dispatch_hook(self._hooks, "on_execution_start", self._execution_id)

        try:
            # Execute from entry point(s)
            if mode == ExecutionMode.ASYNC:
                await self._execute_async(entry_nodes)
            elif mode == ExecutionMode.PARALLEL:
                await self._execute_parallel(entry_nodes)
            else:
                await self._execute_sync(entry_nodes)

            # Commit transactional Storage if any
            if self._state.in_transaction:
                self._state.commit_transaction()

        except Exception as e:
            # Rollback transactional Storage on failure
            if self._state.in_transaction:
                self._state.rollback_transaction()

            duration_ms = (asyncio.get_event_loop().time() - start_time) * 1000
            await dispatch_hook(self._hooks, "on_execution_end", self._execution_id, "failed")
            return GraphResult(
                execution_id=self._execution_id,
                status="failed",
                node_results=self._build_node_results(),
                error=e,
                duration_ms=duration_ms,
            )

        finally:
            self._running = False

        duration_ms = (asyncio.get_event_loop().time() - start_time) * 1000

        # Determine overall status (only error-induced SKIP produces "partial";
        # normal Router branch pruning still counts as "success").
        has_failed = any(s == NodeStatus.FAILED for s in self._node_statuses.values())

        if has_failed:
            status = "failed"
            # Rollback on failure even if committed above
            if self._state.in_transaction:
                self._state.rollback_transaction()
        elif self._has_error_skip:
            status = "partial"
        else:
            status = "success"

        await dispatch_hook(self._hooks, "on_execution_end", self._execution_id, status)

        return GraphResult(
            execution_id=self._execution_id,
            status=status,
            node_results=self._build_node_results(),
            final_outputs=self._collect_final_outputs(),
            duration_ms=duration_ms,
        )

    async def _execute_sync(self, entry_nodes: list[Node]) -> None:
        """
        Synchronous execution (sequential, respects Router pruning and loops).

        Args:
            entry_nodes: Entry point node(s)
        """
        await self._execute_graph_loop(entry_nodes, max_parallel=1)

    async def _execute_async(self, entry_nodes: list[Node]) -> None:
        """
        Async execution with dependency tracking, branch pruning, and loop support.

        Args:
            entry_nodes: Entry point node(s)
        """
        await self._execute_graph_loop(entry_nodes, max_parallel=1)

    async def _execute_parallel(self, entry_nodes: list[Node]) -> None:
        """
        Parallel execution with concurrency limiting, branch pruning, and loop support.

        Args:
            entry_nodes: Entry point node(s)
        """
        await self._execute_graph_loop(entry_nodes, max_parallel=max(1, self.max_parallel))

    async def _execute_graph_loop(self, entry_nodes: list[Node], max_parallel: int = 1) -> None:
        """
        Unified graph scheduler supporting sequential, async, and bounded parallel modes.

        Features:
        - Back-edge awareness so feedback loops do not deadlock on initial pass
        - Router branch pruning (marks unselected exclusive downstream nodes SKIPPED)
        - Router loop re-entry bounded by per-router max_iterations (default 100)
        """
        if self._graph is None or self._traversal is None:
            return

        back_edges = self._traversal.find_back_edges()
        session_edges: set[tuple[str, str]] = set()
        for edge in self._graph.edges:
            if not edge.sourcePort:
                tgt = self._graph.get_node(edge.target)
                if tgt is not None and tgt.type == NodeType.TRIGGER:
                    session_edges.add((edge.source, edge.target))
        loop_back_edges = back_edges - session_edges
        executed: set[str] = set()
        skipped: set[str] = set()
        pending: set[str] = {node.id for node in self._graph.nodes}
        armed_jumps: dict[str, list[tuple[str, str]]] = {}
        semaphore = asyncio.Semaphore(max_parallel) if max_parallel > 1 else None

        async def run_one(node: Node) -> tuple[Node, dict[str, Any] | None]:
            if semaphore is not None:
                async with semaphore:
                    out = await self._execute_node_with_tracking(node)
                    return node, out
            out = await self._execute_node_with_tracking(node)
            return node, out

        while pending and self._running:
            ready = self._traversal.get_ready_nodes(executed, pending, ignored_edges=back_edges, skipped=skipped)

            if not ready:
                if pending:
                    remaining = list(pending)
                    raise RuntimeError(f"Deadlock detected. Remaining nodes: {remaining}")
                break

            results: list[tuple[Node, dict[str, Any] | None]] = []
            if max_parallel > 1 and len(ready) > 1:
                tasks = []
                for node_id in ready:
                    node = self._graph.get_node(node_id)
                    if node:
                        tasks.append(asyncio.create_task(run_one(node)))
                gathered = await asyncio.gather(*tasks, return_exceptions=True)
                for item in gathered:
                    if isinstance(item, BaseException):
                        raise item
                    results.append(item)
            else:
                for node_id in ready:
                    if not self._running:
                        break
                    node = self._graph.get_node(node_id)
                    if not node:
                        pending.discard(node_id)
                        continue
                    results.append(await run_one(node))

            for node, outputs in results:
                reentered_self = False
                if node.type.value == "Router":
                    reentered_self = await self._handle_router_post_execute(
                        node,
                        outputs,
                        executed,
                        pending,
                        skipped,
                        back_edges=back_edges,
                        loop_back_edges=loop_back_edges,
                        armed_jumps=armed_jumps,
                    )
                if not reentered_self:
                    executed.add(node.id)
                    pending.discard(node.id)

                # Trigger armed back-edge jumps once the loop tail node completes
                if node.id in armed_jumps:
                    jumps = armed_jumps.pop(node.id)
                    if jumps and self._state is not None:
                        self._state.increment_iteration()
                    for loop_head, router_id in jumps:
                        head_region = self._collect_loop_region_nodes(loop_head, router_id, ignored_edges=back_edges)
                        for ln in head_region:
                            executed.discard(ln)
                            skipped.discard(ln)
                            pending.add(ln)
                            self._node_statuses[ln] = NodeStatus.PENDING
                        self._requeue_dependent_displays(head_region, executed, skipped, pending)

    async def _handle_router_post_execute(
        self,
        node: Node,
        outputs: dict[str, Any] | None,
        executed: set[str],
        pending: set[str],
        skipped: set[str],
        back_edges: set[tuple[str, str]] | None = None,
        loop_back_edges: set[tuple[str, str]] | None = None,
        armed_jumps: dict[str, list[tuple[str, str]]] | None = None,
    ) -> bool:
        """
        Handle Router branch selection, unselected branch pruning, and loop re-entry.

        Supports both direct Router back-edges (step -> router -> step) and
        forward-branch loops (head -> router -> branch -> tail -> head).

        Returns:
            True if the Router node itself was re-queued for another loop iteration.
        """
        if self._graph is None:
            return False

        back_edge_set = back_edges or set()
        jump_back_edge_set = loop_back_edges if loop_back_edges is not None else back_edge_set

        selected_raw = outputs.get("_selected", []) if outputs else []
        selected = [selected_raw] if isinstance(selected_raw, str) else list(selected_raw)

        # Record routing branches in trace
        router_children = []
        for port in selected:
            target = self._find_routing_target(node.id, port)
            if target:
                router_children.append({"port": port, "target": target})
        if router_children:
            await self._trace.add_children(self._current_exec_id, node.id, router_children)

        # Track iteration count per router (0 or unset = unlimited; positive value = explicit cap)
        node_config = node.config.data if node.config and node.config.data else node.metadata.get("config", {})
        raw_max_iter = node_config.get("max_iterations")
        max_iter = int(raw_max_iter) if raw_max_iter is not None and raw_max_iter != "" else 0
        router_key = f"router_{node.id}"
        self._router_iterations[router_key] = self._router_iterations.get(router_key, 0) + 1
        loop_exhausted = False
        if max_iter > 0 and self._router_iterations[router_key] > max_iter:
            on_max = str(node_config.get("on_max_iterations", "fallback")).lower()
            if on_max == "error":
                raise RuntimeError(
                    f"Router '{node.id}' exceeded {max_iter} iterations. "
                    "Set max_iterations to 0 for unlimited loops or on_max_iterations='fallback' for graceful exit."
                )
            loop_exhausted = True
            if self._state is not None:
                self._state.set_run_flag("_loop_exhausted", True)
                self._state.set_run_flag(f"_loop_exhausted_{node.id}", True)
            default_branch = str(node_config.get("default") or "").strip()
            selected = [default_branch] if default_branch else []

        outgoing = self._graph.get_outgoing_edges(node.id)
        selected_set = set(selected)
        selected_targets: list[str] = []
        unselected_targets: list[str] = []
        for edge in outgoing:
            if edge.sourcePort in selected_set:
                selected_targets.append(edge.target)
            elif edge.sourcePort:
                unselected_targets.append(edge.target)

        # Prune unselected branches (unless also reachable from selected targets or active nodes)
        unselected_downstream: set[str] = set()
        if unselected_targets:
            unselected_downstream = self._collect_reachable(set(unselected_targets), ignored_edges=back_edge_set)
            unselected_set = set(unselected_targets)
            # Protect convergent downstream nodes (not directly gated by this router's unselected branch)
            # that already have a live executed non-router predecessor via an explicit control edge,
            # or are Display sink nodes with any already-executed non-router predecessor.
            executed_protected: set[str] = set()
            for cand in unselected_downstream - unselected_set:
                cand_node = self._graph.get_node(cand)
                is_display = bool(cand_node and cand_node.type.value == "Display")
                for inc in self._graph.get_incoming_edges(cand):
                    if inc.source in executed and inc.source != node.id and (inc.source, cand) not in back_edge_set:
                        is_explicit_ctrl = not inc.sourcePort and not inc.targetPort
                        if is_explicit_ctrl or is_display:
                            executed_protected.add(cand)
                            break
            active_roots = (
                set(selected_targets)
                | ({nid for nid in pending if nid != node.id} - unselected_downstream)
                | executed_protected
            )
            active_reachable = self._collect_reachable(active_roots, ignored_edges=back_edge_set)
            for utarget in unselected_targets:
                if utarget in active_reachable:
                    continue
                for prune_id in self._collect_prunable(utarget, active_reachable, ignored_edges=back_edge_set):
                    if prune_id in pending and prune_id != node.id:
                        pending.discard(prune_id)
                        skipped.add(prune_id)
                        self._node_statuses[prune_id] = NodeStatus.SKIPPED
                        await dispatch_hook(self._hooks, "on_node_skip", prune_id, self._execution_id)

        # Handle loop re-entry and forward-branch loops (skip loop re-entry when gracefully exhausted)
        reentered_self = False
        for target in selected_targets:
            forward_from_target = self._collect_reachable({target}, ignored_edges=back_edge_set)
            is_direct_back_loop = node.id in forward_from_target

            if loop_exhausted:
                if target in skipped:
                    for reactivate_id in self._collect_reachable({target}, ignored_edges=back_edge_set):
                        if reactivate_id in skipped:
                            skipped.discard(reactivate_id)
                            pending.add(reactivate_id)
                            self._node_statuses[reactivate_id] = NodeStatus.PENDING
                continue

            if is_direct_back_loop and target in executed:
                if self._state is not None:
                    self._state.increment_iteration()
                loop_nodes = self._collect_loop_region_nodes(target, node.id)
                for ln in loop_nodes:
                    executed.discard(ln)
                    skipped.discard(ln)
                    pending.add(ln)
                    self._node_statuses[ln] = NodeStatus.PENDING
                    if ln == node.id:
                        reentered_self = True
                self._requeue_dependent_displays(loop_nodes, executed, skipped, pending)
                continue

            # Check if target leads to a loop back-edge (u, h) where h reaches this router.
            # Exclude back-edge tails also reachable from unselected branches (i.e. diamond
            # routers nested inside an outer loop that do not gate whether the back-edge runs).
            matched_back_jumps: list[tuple[str, str]] = []
            for u, h in jump_back_edge_set:
                if u in forward_from_target and u not in unselected_downstream:
                    forward_from_h = self._collect_reachable({h}, ignored_edges=back_edge_set)
                    if node.id in forward_from_h:
                        matched_back_jumps.append((u, h))

            if matched_back_jumps:
                if target in executed or target in skipped:
                    for u, _h in matched_back_jumps:
                        seg = self._collect_loop_region_nodes(target, u, ignored_edges=back_edge_set)
                        for ln in seg:
                            executed.discard(ln)
                            skipped.discard(ln)
                            pending.add(ln)
                            self._node_statuses[ln] = NodeStatus.PENDING
                        self._requeue_dependent_displays(seg, executed, skipped, pending)
                if armed_jumps is not None:
                    for u, h in matched_back_jumps:
                        entries = armed_jumps.setdefault(u, [])
                        if (h, node.id) not in entries:
                            entries.append((h, node.id))
            elif target in executed:
                loop_nodes = self._collect_loop_region_nodes(target, node.id)
                for ln in loop_nodes:
                    executed.discard(ln)
                    skipped.discard(ln)
                    pending.add(ln)
                    self._node_statuses[ln] = NodeStatus.PENDING
                    if ln == node.id:
                        reentered_self = True
            elif target in skipped:
                # Re-activate previously pruned branch and its skipped downstream nodes
                for reactivate_id in self._collect_reachable({target}, ignored_edges=back_edge_set):
                    if reactivate_id in skipped:
                        skipped.discard(reactivate_id)
                        pending.add(reactivate_id)
                        self._node_statuses[reactivate_id] = NodeStatus.PENDING

        return reentered_self

    def _requeue_dependent_displays(
        self,
        requeued: set[str] | list[str],
        executed: set[str],
        skipped: set[str],
        pending: set[str],
    ) -> None:
        """Re-queue Display sink nodes whose upstream predecessors were re-entered by a loop."""
        if self._graph is None or not requeued:
            return
        requeued_set = set(requeued)
        for cand in self._graph.nodes:
            if cand.type.value != "Display":
                continue
            if cand.id in pending:
                continue
            if cand.id not in executed and cand.id not in skipped:
                continue
            if any(inc.source in requeued_set for inc in self._graph.get_incoming_edges(cand.id)):
                executed.discard(cand.id)
                skipped.discard(cand.id)
                pending.add(cand.id)
                self._node_statuses[cand.id] = NodeStatus.PENDING

    def _collect_reachable(self, roots: set[str], ignored_edges: set[tuple[str, str]] | None = None) -> set[str]:
        """Collect all node IDs reachable from the given root node IDs."""
        visited: set[str] = set()
        stack = list(roots)
        ignored = ignored_edges or set()
        while stack:
            curr = stack.pop()
            if curr in visited:
                continue
            visited.add(curr)
            for nxt in self._adjacency.get(curr, []):
                if (curr, nxt) in ignored:
                    continue
                if nxt not in visited:
                    stack.append(nxt)
        return visited

    def _collect_prunable(
        self,
        start_id: str,
        active_reachable: set[str],
        ignored_edges: set[tuple[str, str]] | None = None,
    ) -> list[str]:
        """Collect downstream nodes exclusively reachable from an unselected branch."""
        pruned: list[str] = []
        visited: set[str] = set()
        stack = [start_id]
        ignored = ignored_edges or set()
        while stack:
            curr = stack.pop()
            if curr in visited or curr in active_reachable:
                continue
            visited.add(curr)
            pruned.append(curr)
            for nxt in self._adjacency.get(curr, []):
                if (curr, nxt) in ignored:
                    continue
                if nxt not in visited and nxt not in active_reachable:
                    stack.append(nxt)
        return pruned

    def _collect_loop_region_nodes(
        self,
        target_id: str,
        router_id: str,
        ignored_edges: set[tuple[str, str]] | None = None,
    ) -> set[str]:
        """Collect nodes on paths from target_id to router_id (inclusive)."""
        if target_id == router_id:
            return {router_id}
        ignored = ignored_edges or set()
        # Forward reachable from target_id without crossing past router_id
        forward: set[str] = set()
        stack = [target_id]
        while stack:
            curr = stack.pop()
            if curr in forward:
                continue
            forward.add(curr)
            if curr == router_id:
                continue
            for nxt in self._adjacency.get(curr, []):
                if (curr, nxt) in ignored:
                    continue
                if nxt not in forward:
                    stack.append(nxt)

        if router_id not in forward:
            return {target_id}

        # Backward reachable from router_id within forward set
        reverse_adj: dict[str, list[str]] = {n: [] for n in forward}
        for u in forward:
            for v in self._adjacency.get(u, []):
                if (u, v) in ignored:
                    continue
                if v in forward:
                    reverse_adj[v].append(u)

        region: set[str] = set()
        bstack = [router_id]
        while bstack:
            curr = bstack.pop()
            if curr in region:
                continue
            region.add(curr)
            for prev in reverse_adj.get(curr, []):
                if prev not in region:
                    bstack.append(prev)
        return region

    def _find_routing_target(self, source_node_id: str, source_port: str) -> str | None:
        """
        Find the target node for a Router output.

        Matches edge with sourcePort = source_port to determine
        which node to execute next (like assembly jump target).

        Args:
            source_node_id: Source node (Router) ID
            source_port: The sourcePort label to match

        Returns:
            Target node ID, or None if not found
        """
        if self._graph is None:
            return None

        for edge in self._graph.edges:
            if edge.source == source_node_id and edge.sourcePort == source_port:
                return edge.target
        return None

    def _topological_sort_subset(self, node_ids: set[str], exclude: set[str]) -> list[str]:
        """
        Topological sort of a subset of nodes.

        Args:
            node_ids: Set of node IDs to sort
            exclude: Node IDs to exclude from ordering

        Returns:
            List of node IDs in topological order
        """
        # Build subgraph
        subgraph_adj = {
            n: [t for t in self._adjacency.get(n, []) if t in node_ids and t not in exclude] for n in node_ids
        }

        in_degree = {n: 0 for n in node_ids if n not in exclude}
        for n in node_ids:
            if n in exclude:
                continue
            for succ in subgraph_adj.get(n, []):
                if succ in in_degree:
                    in_degree[succ] += 1

        queue = [n for n in node_ids if n not in exclude and in_degree.get(n, 0) == 0]
        result = []

        while queue:
            node_id = queue.pop(0)
            result.append(node_id)

            for succ in subgraph_adj.get(node_id, []):
                if succ in in_degree:
                    in_degree[succ] -= 1
                    if in_degree[succ] == 0:
                        queue.append(succ)

        return result

    async def _execute_node(self, node: Node) -> None:
        """
        Execute a single node.

        Args:
            node: Node to execute
        """
        await self._execute_node_with_tracking(node)

    async def _execute_node_with_tracking(self, node: Node) -> dict[str, Any] | None:
        """
        Execute a single node and return outputs.

        Used by async executor with loop support.

        Args:
            node: Node to execute

        Returns:
            Node outputs dict, or None if node has no operator
        """
        if self._state is None:
            return None

        # Update status
        self._node_statuses[node.id] = NodeStatus.RUNNING

        # Get operator (cached per node.id)
        operator = self.get_operator(node)

        if not operator:
            # No operator found, mark as completed with no outputs
            self._node_statuses[node.id] = NodeStatus.COMPLETED
            await self._trace.start_node(self._current_exec_id, node.id, node.type.value, node.label)
            await self._trace.end_node(self._current_exec_id, node.id, outputs={})
            return None

        # Create context getter for template resolution (block internal _ keys)
        _state = self._state

        def context_getter(key: str) -> Any:
            if not key or key.startswith("_"):
                return None
            # Support reading upstream node outputs:
            #   {{nodes.<node_id>.<port>[.<subfield>...]}}
            #   {{nodeOutputs.<node_id>.<port>[.<subfield>...]}}
            #   {{ctx.nodeOutputs.<node_id>.<port>[.<subfield>...]}}
            for prefix in ("ctx.nodeOutputs.", "nodeOutputs.", "nodes."):
                if key.startswith(prefix):
                    rest = key[len(prefix) :]
                    parts = rest.split(".", 1)
                    node_id = parts[0]
                    if not node_id or node_id.startswith("_"):
                        return None
                    if len(parts) == 1:
                        return _state.get_node_outputs(node_id)
                    return _state.get_output(node_id, parts[1])
            # Support reading session ctx: {{ctx.<path>}}
            if key.startswith("ctx."):
                ctx_path = key[4:]
                if not ctx_path or ctx_path.startswith("_"):
                    return None
                return _state.get_ctx(ctx_path)
            return _state.get_global(key)

        # Create bundle path getter for VFS resolution
        def bundle_path_getter() -> Any:
            return _state.get_global("_bundle_path")

        # Create permissions getter
        def permissions_getter() -> Any:
            return _state.get_global("_vfs_permissions")

        # Resolve inputs & per-port write_seq watermarks (templates resolved at execution time for freshness)
        inputs, input_seqs = self._resolve_inputs_with_seqs(node)
        inputs = resolve_vfs_and_template(
            inputs, context_getter, bundle_path_getter, permissions_getter(), allow_missing=True
        )

        # Resolve node config from node.config.data.
        # Static author-defined flow.json config may reference any bundle asset via agrc://
        # (still sandboxed to bundle_path by VFS path traversal checks); runtime inputs and
        # Asset_Reader/Asset_Writer continue to enforce manifest _vfs_permissions strictly.
        raw_config = node.config.data if node.config and node.config.data else {}
        _content_asset_keys = {
            "script",
            "system_prompt",
            "prompt",
            "template",
            "tools",
            "tool_schema",
            "tool_schemas",
            "response_format",
        }
        _raw_code_keys = {"script"}
        node_config = {
            k: resolve_vfs_and_template(
                v,
                context_getter,
                bundle_path_getter,
                None,
                allow_missing=True,
                allow_relative_file=(k in _content_asset_keys),
                resolve_templates=(k not in _raw_code_keys),
            )
            for k, v in raw_config.items()
        }
        # Strip secret keys without stripping legitimate keys like "key" or "_context_key"
        _exact_secrets = {
            "api_key",
            "apikey",
            "access_token",
            "refresh_token",
            "auth_token",
            "token",
            "secret",
            "client_secret",
            "password",
            "passwd",
        }
        node_config = {
            k: v
            for k, v in node_config.items()
            if k.lower() not in _exact_secrets
            and not k.lower().endswith(("_api_key", "_secret", "_password", "_token"))
        }

        # Build isolated node-scoped metadata (never written to global StateManager)
        async def _emit_token(chunk: str) -> None:
            await dispatch_hook(self._hooks, "on_token_chunk", node.id, self._execution_id, chunk)

        async def _emit_reasoning(chunk: str) -> None:
            await dispatch_hook(self._hooks, "on_reasoning_chunk", node.id, self._execution_id, chunk)

        node_meta: dict[str, Any] = {
            "_input_seqs": input_seqs,
            "_last_exec_seq": self._node_last_exec_seq.get(node.id, 0),
            "_plugin_manager": self.plugin_manager,
            "_operator_registry": self._builtin_operators,
            "_trace_collector": self._trace,
            "_execution_mode": self._current_exec_mode,
            "_on_token_chunk": _emit_token,
            "_on_reasoning_chunk": _emit_reasoning,
        }
        if node.type.value == "Router":
            node_meta["_router_conditions"] = node_config.get("conditions", [])
            node_meta["_router_default"] = node_config.get("default", "")
        elif node.type.value == "Join":
            node_meta["_join_strategy"] = node_config.get("strategy", "merge")
            incoming = (
                [{"source": e.source, "sourcePort": e.sourcePort} for e in self._graph.get_incoming_edges(node.id)]
                if self._graph
                else []
            )
            node_meta["_incoming_edges"] = incoming

        context = ExecutionContext(
            self._state,
            node_id=node.id,
            node_type=node.type.value,
            node_config=node_config,
            node_meta=node_meta,
        )

        # Call operator.prepare() once before first execution
        if node.id not in self._prepared_operators:
            prepare_fn = getattr(operator, "prepare", None)
            if callable(prepare_fn):
                res = prepare_fn()
                if inspect.isawaitable(res):
                    await res
            self._prepared_operators.add(node.id)

        # Create pre-node checkpoint (for retry / fault recovery)
        if self.enable_checkpoint and node.checkpoint:
            checkpoint_id = self._state.checkpoint(f"pre_{node.id}")
            context.set(f"checkpoint_{node.id}", checkpoint_id)

        # Trace node execution start and notify hooks
        await self._trace.start_node(self._current_exec_id, node.id, node.type.value, node.label, inputs)
        await dispatch_hook(self._hooks, "on_node_start", node.id, self._execution_id)

        try:
            # Execute operator
            outputs = await self._safe_execute(operator, inputs, context)

            # Store outputs & record execution watermark for loop freshness tracking
            self._state.store_output(node.id, outputs)
            self._node_last_exec_seq[node.id] = self._state.current_write_seq

            # Check for in-place mutations in strict mode
            context.post_node_execute(node.id)

            # Detect soft operator errors (LLM_Task raise_on_error=False, Script_Node success=False, etc.)
            err_val = None
            if isinstance(outputs, dict):
                err_val = outputs.get("error") or outputs.get("_error")
            has_soft_error = bool(err_val) and not (isinstance(outputs, dict) and outputs.get("success") is True)

            if has_soft_error:
                err_msg = err_val.get("message") or str(err_val) if isinstance(err_val, dict) else str(err_val)
                self._node_statuses[node.id] = NodeStatus.FAILED
                self._node_errors[node.id] = RuntimeError(err_msg)
                err_code = err_val.get("code") if isinstance(err_val, dict) else None
                self._record_run_error(node, err_msg, code=str(err_code) if err_code else None)
                await self._trace.end_node(self._current_exec_id, node.id, outputs=outputs, error=err_msg)
                await dispatch_hook(self._hooks, "on_node_error", node.id, self._execution_id, err_msg)
            else:
                # Update status
                self._node_statuses[node.id] = NodeStatus.COMPLETED

                # Trace node execution end (success)
                tokens = _extract_tokens(outputs)
                await self._trace.end_node(self._current_exec_id, node.id, outputs=outputs, tokens=tokens)
                await dispatch_hook(self._hooks, "on_node_complete", node.id, self._execution_id, outputs)
            await dispatch_hook(
                self._hooks,
                "on_context_update",
                dict(self._state._global),
                {nid: dict(st) for nid, st in self._state._local.items()},
            )

            return outputs

        except Exception as e:
            await self._trace.end_node(self._current_exec_id, node.id, error=str(e))
            await dispatch_hook(self._hooks, "on_node_error", node.id, self._execution_id, str(e))
            await self._handle_node_error(node, e, context)
            return None

    async def _safe_execute(
        self, operator: "IOperator", inputs: dict[str, Any], context: ExecutionContext
    ) -> dict[str, Any]:
        """
        Safely execute operator with timeout.

        Args:
            operator: Operator to execute
            inputs: Input values
            context: Execution context

        Returns:
            Operator outputs
        """
        timeout = self._operator_timeout if hasattr(self, "_operator_timeout") else 300

        try:
            result = await asyncio.wait_for(operator.execute(inputs, context), timeout=timeout)
            return result or {}
        except TimeoutError as e:
            raise TimeoutError(f"Operator execution timed out after {timeout}s") from e

    def _record_run_error(self, node: Node, message: str, code: str | None = None) -> None:
        """Append structured error entry to run-scoped `_run_errors` bus for Display nodes."""
        if not self._state:
            return
        errs = list(self._state.get_run_flag("_run_errors", []) or [])
        entry = {
            "node_id": node.id,
            "node_type": str(node.type),
            "label": node.label or node.id,
            "message": str(message),
        }
        if code:
            entry["code"] = code
        if not any(e.get("node_id") == entry["node_id"] and e.get("message") == entry["message"] for e in errs):
            errs.append(entry)
            self._state.set_run_flag("_run_errors", errs)

    async def _handle_node_error(self, node: Node, error: Exception, context: ExecutionContext) -> None:
        """
        Handle node execution error.

        Args:
            node: Node that failed
            error: Exception that occurred
            context: Execution context
        """
        self._node_errors[node.id] = error
        self._node_statuses[node.id] = NodeStatus.FAILED
        self._record_run_error(node, str(error), code=type(error).__name__)

        error_handling = node.errorHandling

        if not error_handling:
            # No local error handling configured
            # Check for global error node
            if self._graph and self._graph.errorNode:
                # Execute global error handler
                error_node = self._graph.get_node(self._graph.errorNode)
                if error_node:
                    # Set error info in context for the error handler
                    context.set("_error_node_id", node.id)
                    context.set("_error_message", str(error))
                    context.set("_error_type", type(error).__name__)
                    await self._execute_node(error_node)
                    return
            # Default to ABORT if no error handling configured
            # This prevents silent swallowing of errors
            raise error

        strategy = error_handling.strategy

        if strategy == ErrorStrategy.RETRY:
            max_retries = error_handling.maxRetries
            retry_count = context.get(f"retry_{node.id}", 0)

            if retry_count < max_retries:
                context.set(f"retry_{node.id}", retry_count + 1)
                # Retry the node
                await self._execute_node(node)
            else:
                # Max retries exceeded
                await self._handle_fallback(node, error_handling, context)

        elif strategy == ErrorStrategy.FALLBACK:
            await self._handle_fallback(node, error_handling, context)

        elif strategy == ErrorStrategy.SKIP:
            self._node_statuses[node.id] = NodeStatus.SKIPPED
            self._has_error_skip = True

        elif strategy == ErrorStrategy.ABORT:
            # Re-raise to abort execution
            raise error

    async def _handle_fallback(self, node: Node, error_handling: ErrorHandling, context: ExecutionContext) -> None:
        """
        Handle fallback for a failed node.

        Args:
            node: Failed node
            error_handling: Error handling configuration
            context: Execution context
        """
        if self._graph is None or self._state is None:
            return

        if error_handling.fallbackNode:
            fallback = self._graph.get_node(error_handling.fallbackNode)
            if fallback:
                # Store error info in context before fallback execution
                self._state.store_output(node.id, {"_error": str(self._node_errors[node.id])})
                await self._execute_node(fallback)

    def _resolve_inputs(self, node: Node) -> dict[str, Any]:
        """Resolve node inputs from upstream outputs and context."""
        inputs, _ = self._resolve_inputs_with_seqs(node)
        return inputs

    def _resolve_inputs_with_seqs(self, node: Node) -> tuple[dict[str, Any], dict[str, int]]:
        """
        Resolve node inputs along with per-port write_seq watermarks.

        When multiple edges converge on the same targetPort (e.g. initial entry + loop back-edge),
        the edge whose upstream output was written most recently wins.
        """
        if self._graph is None:
            return {}, {}

        inputs: dict[str, Any] = {}
        input_seqs: dict[str, int] = {}

        incoming = self._graph.get_incoming_edges(node.id)

        for edge in incoming:
            # For Join nodes: edges without sourcePort auto-collect ALL outputs from source node
            if not edge.sourcePort:
                if node.type.value == "Join":
                    source_outputs = self._state.get_global(f"nodes.{edge.source}.outputs", {}) if self._state else {}
                    if isinstance(source_outputs, dict):
                        for port_name, value in source_outputs.items():
                            inputs[port_name] = value
                continue

            # Read from context using namespaced key (supports dotted destructuring like 'message.content')
            if self._state:
                value, write_seq = self._state.resolve_output_value(edge.source, edge.sourcePort)
            else:
                value, write_seq = None, 0

            target_key = edge.targetPort or edge.sourcePort
            prev_seq = input_seqs.get(target_key, -1)
            if write_seq > prev_seq or (write_seq == prev_seq and value is not None):
                inputs[target_key] = value
                input_seqs[target_key] = write_seq

        # Fill in defaults from port definitions
        for port in node.inputs:
            if port.name not in inputs and port.default is not None:
                inputs[port.name] = port.default

        return inputs, input_seqs

    def _build_node_results(self) -> dict[str, ExecutionResult]:
        """Build node results dictionary."""
        results = {}
        for node_id, status in self._node_statuses.items():
            outputs = self._state.get_node_outputs(node_id) if self._state else {}
            results[node_id] = ExecutionResult(
                node_id=node_id, status=status, outputs=outputs, error=self._node_errors.get(node_id)
            )
        return results

    def _collect_final_outputs(self) -> dict[str, Any]:
        """Collect final outputs from terminal nodes."""
        if self._graph is None:
            return {}

        # Find nodes with no outgoing edges (terminal nodes)
        terminal_node_ids = set()
        for node in self._graph.nodes:
            outgoing = self._graph.get_outgoing_edges(node.id)
            if not outgoing:
                terminal_node_ids.add(node.id)

        # Collect outputs from terminal nodes
        final = {}
        for node_id in terminal_node_ids:
            outputs = self._state.get_node_outputs(node_id) if self._state else {}
            final[node_id] = outputs

        return final

    def stop(self) -> None:
        """Stop the running execution."""
        self._running = False

    @property
    def is_running(self) -> bool:
        """Check if execution is running."""
        return self._running

    @property
    def graph(self) -> Graph | None:
        """Get the loaded graph."""
        return self._graph

    @property
    def state(self) -> StateManager | None:
        """Get the state manager."""
        return self._state

    @property
    def trace(self) -> TraceCollector:
        """Get the execution trace collector."""
        return self._trace

    @property
    def source_nodes(self) -> list[Node]:
        """Get detected source nodes in the loaded graph."""
        return self._find_source_nodes()

    @property
    def execution_id(self) -> str:
        """Get the current or last execution ID."""
        return self._execution_id

    @property
    def bundle_path(self) -> Any | None:
        """Get the active bundle path."""
        return self._bundle_path

    def set_state(self, state: StateManager) -> None:
        """Attach an external StateManager (e.g., for multi-turn REPL/event sessions)."""
        self._state = state

    def reset_state(self) -> None:
        """Clear the attached StateManager."""
        self._state = None
