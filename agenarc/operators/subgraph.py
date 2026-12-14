"""
SubGraph Operator for AgenArc

Executes a nested .agrc agent as a sub-graph with isolated context.
Ports are auto-resolved by the ProtocolLoader from the child bundle.
"""

import tempfile
from pathlib import Path
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from agenarc.engine.executor import ExecutionEngine
    from agenarc.engine.state import ExecutionContext

from agenarc.operators.operator import IOperator
from agenarc.protocol.schema import Port

MAX_SUBGRAPH_DEPTH = 8


class SubGraphError(Exception):
    """Raised when SubGraph execution fails."""

    pass


class SubGraphOperator(IOperator):
    """
    SubGraph Operator — execute a nested .agrc agent as a sub-graph.

    The child agent runs in an isolated context with its own StateManager.
    Only terminal node outputs are returned to the parent graph.
    Ports are auto-resolved by the ProtocolLoader during graph loading.
    """

    def __init__(self) -> None:
        self._input_ports: list[Port] = []
        self._output_ports: list[Port] = []

    @property
    def name(self) -> str:
        return "builtin.subgraph"

    @property
    def description(self) -> str:
        return "Execute a nested .agrc agent as a sub-graph with isolated context"

    def get_input_ports(self) -> list[Port]:
        return self._input_ports

    def get_output_ports(self) -> list[Port]:
        return self._output_ports

    async def execute(self, inputs: dict[str, Any], context: "ExecutionContext") -> dict[str, Any]:
        # 0. Guard against recursive SubGraph infinite loops at runtime
        depth = int(context.get("_subgraph_depth", 0) or 0)
        if depth >= MAX_SUBGRAPH_DEPTH:
            raise SubGraphError(f"Maximum SubGraph nesting depth ({MAX_SUBGRAPH_DEPTH}) exceeded")

        # 1. Get bundle path from node config
        node_config = context.get("_node_config", {})
        bundle_ref = node_config.get("bundle", "")
        if not bundle_ref:
            raise SubGraphError("No bundle specified in SubGraph node config")

        # 2. Resolve bundle path using shared ProtocolLoader resolver (supports sub/ and containment)
        from agenarc.protocol.loader import LoaderError, ProtocolLoader

        parent_bundle_path = context.get("_bundle_path")
        if parent_bundle_path:
            parent_dir = Path(str(parent_bundle_path))
            if not parent_dir.is_dir():
                parent_dir = parent_dir.parent
            try:
                child_path = ProtocolLoader._resolve_bundle_ref(bundle_ref, parent_dir)
            except LoaderError as e:
                raise SubGraphError(f"Bundle not found: {bundle_ref}") from e
            # Enforce containment inside parent bundle unless explicit absolute path
            if not Path(bundle_ref).is_absolute():
                resolved_child = child_path.resolve()
                resolved_parent = parent_dir.resolve()
                if not resolved_child.is_relative_to(resolved_parent):
                    raise SubGraphError(f"SubGraph bundle path escapes parent bundle: {bundle_ref}")
        else:
            child_path = Path(bundle_ref)
            if not child_path.exists():
                raise SubGraphError(f"Bundle not found: {bundle_ref}")

        # 3. Extract ZIP .agrc child bundle into temporary directory if needed
        if child_path.is_file() and child_path.suffix == ".agrc":
            from agenarc.cli.commands import safe_extract_zip

            with tempfile.TemporaryDirectory(prefix="agenarc_sub_") as tmp_dir:
                extract_root = Path(tmp_dir)
                try:
                    safe_extract_zip(child_path, extract_root)
                except LoaderError as e:
                    raise SubGraphError(f"Failed to extract SubGraph bundle: {e}") from e
                resolved_dir = extract_root
                if not (extract_root / "flow.json").exists():
                    for item in extract_root.iterdir():
                        if item.is_dir() and (item / "flow.json").exists():
                            resolved_dir = item
                            break
                return await self._execute_resolved_bundle(resolved_dir, inputs, context, depth)

        return await self._execute_resolved_bundle(child_path, inputs, context, depth)

    async def _execute_resolved_bundle(
        self,
        child_path: Path,
        inputs: dict[str, Any],
        context: "ExecutionContext",
        depth: int,
    ) -> dict[str, Any]:
        """Instantiate an isolated child ExecutionEngine and execute the child graph."""
        from agenarc.engine.executor import ExecutionEngine, ExecutionMode

        parent_pm = context.get("_plugin_manager")
        child_pm = parent_pm
        temp_pm_initialized = False

        # If child bundle has its own embedded plugins, initialize a scoped PluginManager
        if child_path.is_dir() and (child_path / "plugins").is_dir():
            from agenarc.plugins.manager import PluginManager

            existing_dirs = list(getattr(parent_pm, "_plugin_dirs", [])) if parent_pm else []
            existing_bundles = list(getattr(parent_pm, "_bundle_paths", [])) if parent_pm else []
            if child_path not in existing_bundles:
                existing_bundles.append(child_path)
            child_pm = PluginManager(plugin_dirs=existing_dirs, bundle_paths=existing_bundles)
            await child_pm.initialize()
            temp_pm_initialized = True

        child_engine = ExecutionEngine(plugin_manager=child_pm)
        try:
            # 4. Set bundle path and manifest permissions
            bundle_dir = child_path if child_path.is_dir() else child_path.parent
            child_engine.set_bundle_path(bundle_dir)
            if child_path.is_dir():
                manifest_path = child_path / "manifest.json"
                if manifest_path.exists():
                    child_engine.load_manifest(manifest_path)

            # 5. Register all built-in operators (supports nested SubGraph)
            child_engine.register_default_operators()

            # 6. Load child protocol
            child_engine.load_protocol(str(child_path))

            # 7. Resolve auto-mount path in parent's flat ctx tree
            node_config = context.get("_node_config", {})
            parent_node_id = str(context.get("_node_id") or child_path.stem or "subgraph")
            parent_state = getattr(context, "_state", None)
            shared_ctx = parent_state.ctx_root if parent_state is not None else None
            parent_mount = parent_state.ctx_mount if parent_state is not None else ()
            mount_cfg = str(node_config.get("ctx_mount", "auto") or "auto").strip()
            if mount_cfg in ("/", "root"):
                child_mount: tuple[str, ...] = ()
            elif mount_cfg == "auto":
                child_mount = (*parent_mount, parent_node_id)
            else:
                parts = tuple(p for p in mount_cfg.split(".") if p)
                child_mount = (*parent_mount, *parts)

            # Run child preserving parent execution mode (default ASYNC)
            parent_mode = context.get("_execution_mode")
            exec_mode = parent_mode if isinstance(parent_mode, ExecutionMode) else ExecutionMode.ASYNC
            child_inputs = dict(inputs)
            child_inputs["_subgraph_depth"] = depth + 1

            result = await child_engine.execute(
                initial_inputs=child_inputs,
                mode=exec_mode,
                shared_ctx=shared_ctx,
                ctx_mount=child_mount,
            )

            # Propagate child trace into parent TraceCollector if active
            parent_trace = context.get("_trace_collector")
            parent_node_id = context.get("_node_id")
            if parent_trace is not None and parent_node_id:
                child_trace_nodes = child_engine._trace.get_latest()
                if child_trace_nodes:
                    exec_ids = parent_trace.list_executions()
                    if exec_ids:
                        await parent_trace.add_children(
                            exec_ids[-1],
                            parent_node_id,
                            [{"subgraph_bundle": str(child_path.name), "nodes": child_trace_nodes}],
                        )

            # 8. Handle child failure
            if result.status == "failed":
                error = result.error or Exception("SubGraph execution failed")
                raise SubGraphError(f"SubGraph execution failed: {error}") from error

            # 9. Collect terminal node outputs with port name collision handling
            return self._collect_terminal_outputs(child_engine)
        finally:
            await child_engine.close()
            if temp_pm_initialized and child_pm is not None:
                await child_pm.shutdown()

    def _collect_terminal_outputs(self, engine: "ExecutionEngine") -> dict[str, Any]:
        """Collect outputs from terminal nodes of child graph."""
        graph = engine.graph
        if not graph:
            return {}

        state = engine.state
        if not state:
            return {}

        terminal_nodes = graph.get_terminal_nodes()

        # Count port name occurrences for collision detection
        port_name_counts: dict[str, int] = {}
        node_ports: dict[str, dict[str, Any]] = {}
        for node in terminal_nodes:
            node_outputs = state.get_node_outputs(node.id)
            if not node_outputs:
                continue
            node_ports[node.id] = node_outputs
            for port_name in node_outputs:
                port_name_counts[port_name] = port_name_counts.get(port_name, 0) + 1

        # Build outputs with collision handling
        outputs: dict[str, Any] = {}
        for node_id, node_outputs in node_ports.items():
            for port_name, value in node_outputs.items():
                if port_name_counts.get(port_name, 0) > 1:
                    outputs[f"{node_id}.{port_name}"] = value
                else:
                    outputs[port_name] = value

        return outputs
