"""
Graph Traversal

Graph traversal algorithms for AgenArc execution planning.
"""

from collections import deque

from agenarc.protocol.schema import Graph, Node


def _is_valid_output_port_ref(port_map: dict[str, str], source_port: str) -> bool:
    """Return True if source_port exists directly or destructures an object/any/array port."""
    if source_port in port_map:
        return True
    if "." not in source_port:
        return False
    parts = source_port.split(".")
    for i in range(len(parts) - 1, 0, -1):
        root_port = ".".join(parts[:i])
        if root_port in port_map:
            return port_map[root_port] in ("object", "any", "array", "dict", "json", "")
    return False


class CycleError(Exception):
    """Raised when a cycle is detected in the graph."""

    pass


class DisconnectedGraphError(Exception):
    """Raised when graph has nodes not reachable from entry point."""

    pass


class GraphTraversal:
    """
    Graph traversal utilities for execution planning.

    Provides:
    - Topological sorting (for execution order)
    - Reachability analysis
    - Cycle detection
    """

    def __init__(self, graph: Graph):
        self.graph = graph
        self._adjacency: dict[str, list[str]] = {}
        self._reverse_adjacency: dict[str, list[str]] = {}
        self._build_adjacency()

    def _build_adjacency(self) -> None:
        """Build adjacency lists from edges."""
        self._adjacency = {node.id: [] for node in self.graph.nodes}
        self._reverse_adjacency = {node.id: [] for node in self.graph.nodes}

        for edge in self.graph.edges:
            if edge.source in self._adjacency:
                self._adjacency[edge.source].append(edge.target)
            if edge.target in self._reverse_adjacency:
                self._reverse_adjacency[edge.target].append(edge.source)

    def topological_sort(self) -> list[str]:
        """
        Compute topological sort of the graph.

        Returns:
            List of node IDs in topological order

        Raises:
            CycleError: If graph contains a cycle
        """
        # Kahn's algorithm
        in_degree = {node.id: 0 for node in self.graph.nodes}
        for edge in self.graph.edges:
            if edge.target in in_degree:
                in_degree[edge.target] += 1

        queue = deque([node_id for node_id, degree in in_degree.items() if degree == 0])
        result = []

        while queue:
            node_id = queue.popleft()
            result.append(node_id)

            for neighbor in self._adjacency.get(node_id, []):
                if neighbor in in_degree:
                    in_degree[neighbor] -= 1
                    if in_degree[neighbor] == 0:
                        queue.append(neighbor)

        if len(result) != len(self.graph.nodes):
            raise CycleError("Graph contains a cycle")

        return result

    def get_execution_order(self, start_node_id: str) -> list[str]:
        """
        Get execution order starting from a specific node.

        Uses DFS to find all reachable nodes.

        Args:
            start_node_id: ID of the starting node

        Returns:
            List of node IDs in execution order
        """
        visited: set[str] = set()
        order: list[str] = []

        def dfs(node_id: str) -> None:
            if node_id in visited:
                return
            visited.add(node_id)
            order.append(node_id)

            for neighbor in self._adjacency.get(node_id, []):
                dfs(neighbor)

        dfs(start_node_id)
        return order

    def get_ready_nodes(
        self,
        executed: set[str],
        pending: set[str],
        ignored_edges: set[tuple[str, str]] | None = None,
        skipped: set[str] | None = None,
    ) -> list[str]:
        """
        Get nodes that are ready to execute.

        A node is ready if:
        1. It's pending (not yet executed)
        2. All its non-back-edge predecessors have been executed (or skipped for Join/merge)
        3. OR it's a source node (no incoming edges) - always ready first

        Args:
            executed: Set of executed node IDs
            pending: Set of pending node IDs
            ignored_edges: Optional set of (source, target) back-edges to ignore for initial scheduling
            skipped: Optional set of skipped node IDs

        Returns:
            List of node IDs that can now execute
        """
        ready = []
        done_set = executed | (skipped or set())

        # Find source nodes (nodes with no incoming edges) - they should be ready first
        source_nodes = self._find_source_nodes()
        source_ids = {node.id for node in source_nodes}

        for node_id in pending:
            # Source nodes are always ready first
            if node_id in source_ids and node_id not in executed:
                ready.append(node_id)
                continue

            # Check non-back-edge predecessors
            predecessors = self._reverse_adjacency.get(node_id, [])
            if ignored_edges:
                predecessors = [p for p in predecessors if (p, node_id) not in ignored_edges]
            if all(pred in done_set for pred in predecessors):
                ready.append(node_id)

        return ready

    def find_back_edges(self) -> set[tuple[str, str]]:
        """
        Identify DFS back-edges (loop return edges) in the graph.

        Starting DFS from source nodes (then any unvisited nodes) ensures
        edges pointing back to active ancestors on the DFS stack are classified
        as loop back-edges rather than forward dependencies.
        """
        back_edges: set[tuple[str, str]] = set()
        visited: set[str] = set()
        on_stack: set[str] = set()

        def dfs(node_id: str) -> None:
            visited.add(node_id)
            on_stack.add(node_id)
            for neighbor in self._adjacency.get(node_id, []):
                if neighbor in on_stack:
                    back_edges.add((node_id, neighbor))
                elif neighbor not in visited:
                    dfs(neighbor)
            on_stack.remove(node_id)

        for src in self._find_source_nodes():
            if src.id not in visited:
                dfs(src.id)
        for node in self.graph.nodes:
            if node.id not in visited:
                dfs(node.id)

        return back_edges

    def _find_source_nodes(self) -> list["Node"]:
        """Find all source nodes (nodes with no incoming data edges)."""
        if not self.graph.edges:
            return list(self.graph.nodes)

        # Only session back-edges pointing to a Trigger (control-flow-only -> Trigger)
        # should not block source node detection. All other control-flow edges (e.g. llm -> context_22)
        # are real execution dependencies and must prevent the target from being treated as a source node.
        trigger_ids = {
            node.id
            for node in self.graph.nodes
            if str(getattr(getattr(node, "type", None), "value", getattr(node, "type", ""))) == "Trigger"
        }
        target_nodes = {edge.target for edge in self.graph.edges if edge.sourcePort or edge.target not in trigger_ids}
        source_nodes = [node for node in self.graph.nodes if node.id not in target_nodes]
        return source_nodes

    def find_path(self, source: str, target: str) -> list[str] | None:
        """
        Find a path from source to target.

        Args:
            source: Source node ID
            target: Target node ID

        Returns:
            List of node IDs forming the path, or None if no path exists
        """
        if source == target:
            return [source]

        visited: set[str] = set()
        queue = deque([(source, [source])])

        while queue:
            node, path = queue.popleft()

            if node in visited:
                continue
            visited.add(node)

            for neighbor in self._adjacency.get(node, []):
                if neighbor == target:
                    return path + [neighbor]

                if neighbor not in visited:
                    queue.append((neighbor, path + [neighbor]))

        return None

    def get_subgraph(self, node_ids: set[str]) -> Graph:
        """
        Extract a subgraph containing only the specified nodes.

        Args:
            node_ids: Set of node IDs to include

        Returns:
            New Graph with only the specified nodes and their connecting edges
        """
        # This would create a new graph with filtered nodes/edges
        # For now, return a new graph with same structure but filtered
        nodes = [n for n in self.graph.nodes if n.id in node_ids]
        edges = [e for e in self.graph.edges if e.source in node_ids and e.target in node_ids]

        new_graph = Graph(
            version=self.graph.version,
            nodes=nodes,
            edges=edges,
        )
        return new_graph

    def find_cycles(self) -> list[list[str]]:
        """
        Find all cycles in the graph using DFS.

        Returns:
            List of cycles, where each cycle is a list of node IDs forming the cycle
        """
        cycles = []
        visited = set()
        rec_stack = set()
        path: list[str] = []

        def dfs(node_id: str) -> None:
            if node_id not in self._adjacency:
                return
            if node_id in rec_stack:
                # Found a cycle - extract it
                cycle_start = path.index(node_id)
                cycle = path[cycle_start:] + [node_id]
                cycles.append(cycle)
                return

            if node_id in visited:
                return

            visited.add(node_id)
            rec_stack.add(node_id)
            path.append(node_id)

            for neighbor in self._adjacency.get(node_id, []):
                dfs(neighbor)

            path.pop()
            rec_stack.remove(node_id)

        for node_id in self._adjacency:
            if node_id not in visited:
                dfs(node_id)

        return cycles

    def find_loop_regions(self) -> dict[str, set[str]]:
        """
        Find all loop regions in the graph.

        A loop region is a set of nodes that form a cycle with a designated "loop head".

        Returns:
            Dict mapping loop head node ID to set of node IDs in that loop
        """
        cycles = self.find_cycles()
        loop_regions = {}

        for cycle in cycles:
            # Find the loop head (first node in cycle that has an edge from outside)
            for node_id in cycle:
                # Check if any node outside the cycle has an edge into this node
                has_entry_from_outside = False
                for edge in self.graph.edges:
                    if edge.target == node_id and edge.source not in cycle:
                        has_entry_from_outside = True
                        break

                if has_entry_from_outside:
                    loop_regions[node_id] = set(cycle)
                    break

        return loop_regions

    def validate(self) -> list[str]:
        """
        Validate the graph structure.

        Allows cycles that are part of loop regions (feedback loops).
        A valid graph must have at least one source node (node with no incoming edges).

        Returns:
            List of validation error messages (empty if valid)
        """
        errors = []

        # Check for duplicate node IDs
        seen_ids = {}
        for node in self.graph.nodes:
            if node.id in seen_ids:
                errors.append(f"Duplicate node ID '{node.id}' (appears at least twice)")
            seen_ids[node.id] = True

        # Check for source nodes (entry points)
        source_nodes = self._find_source_nodes()
        if not source_nodes and self.graph.nodes:
            errors.append("No source nodes found. Graph may have cycles but must have at least one source node.")

        # Build node lookup
        node_map = {n.id: n for n in self.graph.nodes}

        # Check edges for orphan references and port validity
        for edge in self.graph.edges:
            src_node = node_map.get(edge.source)
            tgt_node = node_map.get(edge.target)

            # Orphan edge checks
            if not src_node:
                errors.append(f"Edge references non-existent source node '{edge.source}'")
            if not tgt_node:
                errors.append(f"Edge references non-existent target node '{edge.target}'")

            # Port existence validation (supports dotted destructuring on object/any/array ports)
            if src_node and edge.sourcePort:
                port_map = {p.name: (p.type or "any").lower() for p in src_node.outputs}
                if port_map and not _is_valid_output_port_ref(port_map, edge.sourcePort):
                    valid_ports = list(port_map)
                    errors.append(
                        f"Edge from '{edge.source}' uses sourcePort '{edge.sourcePort}' "
                        f"but node has outputs: {valid_ports}"
                    )
            if tgt_node and edge.targetPort:
                valid_ports = [p.name for p in tgt_node.inputs]
                if valid_ports and edge.targetPort not in valid_ports:
                    errors.append(
                        f"Edge to '{edge.target}' uses targetPort '{edge.targetPort}' "
                        f"but node has inputs: {valid_ports}"
                    )

            # Router condition-output matching
            if src_node and src_node.type.name == "ROUTER" and edge.sourcePort:
                conditions = src_node.config.get("conditions", []) if hasattr(src_node.config, "get") else []
                cond_outputs = [
                    c.output if hasattr(c, "output") else c.get("output")
                    for c in conditions
                    if hasattr(c, "output") or isinstance(c, dict)
                ]
                default_out = src_node.config.get("default", "") if hasattr(src_node.config, "get") else ""
                allowed_outputs = [o for o in cond_outputs if o] + ([default_out] if default_out else [])
                if allowed_outputs and edge.sourcePort not in allowed_outputs:
                    errors.append(
                        f"Router '{edge.source}' edge uses sourcePort '{edge.sourcePort}' "
                        f"but conditions define outputs: {allowed_outputs}"
                    )

        # Check for disconnected nodes: nodes that are not source, not reachable,
        # and not part of a loop region. Plugin source nodes in serve mode are exempt.
        reachable = set()
        for source in source_nodes:
            reachable.update(self.get_execution_order(source.id))

        loop_regions = self.find_loop_regions()
        for node in self.graph.nodes:
            if node.id in reachable:
                continue
            # Skip nodes in loop regions
            is_in_loop = any(node.id in loop_set for loop_set in loop_regions.values())
            if is_in_loop:
                continue
            if node.type.name == "PLUGIN":
                # Plugin must have outgoing edges to be a valid event source
                has_outgoing = any(e.source == node.id for e in self.graph.edges)
                if not has_outgoing:
                    errors.append(
                        f"Plugin node '{node.id}' has no outgoing edges. "
                        "A Plugin must connect to Trigger to be a valid event source."
                    )
                else:
                    errors.append(
                        f"Plugin node '{node.id}' is not reachable from any source node "
                        "(valid if triggered externally in serve mode)"
                    )
            elif node.type.name == "TRIGGER":
                errors.append(f"Trigger node '{node.id}' is disconnected from the graph")
            else:
                errors.append(f"Node '{node.id}' is not reachable from any source node")

        # Check global errorNode exists if specified
        if self.graph.errorNode and self.graph.errorNode not in node_map:
            errors.append(f"Global errorNode '{self.graph.errorNode}' not found in nodes list")

        return errors
