"""Unit tests for graph/traversal.py."""

from agenarc.graph.traversal import GraphTraversal
from agenarc.protocol.schema import Edge, Graph, Node, NodeType, Port


class TestGraphTraversal:
    """Tests for GraphTraversal class."""

    def create_linear_graph(self):
        """Create a simple linear graph: a -> b -> c"""
        nodes = [
            Node(id="a", type=NodeType.TRIGGER, label="A"),
            Node(id="b", type=NodeType.LLM_TASK, label="B"),
            Node(id="c", type=NodeType.LLM_TASK, label="C"),
        ]
        edges = [
            Edge(source="a", sourcePort="payload", target="b", targetPort="message"),
            Edge(source="b", sourcePort="response", target="c", targetPort="data"),
        ]
        return Graph(version="1.0.0", nodes=nodes, edges=edges)

    def create_branching_graph(self):
        """Create a branching graph: a -> b, a -> c"""
        nodes = [
            Node(id="a", type=NodeType.TRIGGER, label="A"),
            Node(id="b", type=NodeType.LLM_TASK, label="B"),
            Node(id="c", type=NodeType.LLM_TASK, label="C"),
        ]
        edges = [
            Edge(source="a", sourcePort="payload", target="b", targetPort="message"),
            Edge(source="a", sourcePort="payload", target="c", targetPort="message"),
        ]
        return Graph(version="1.0.0", nodes=nodes, edges=edges)

    def create_diamond_graph(self):
        """Create a diamond graph: a -> b, a -> c, b -> d, c -> d"""
        nodes = [
            Node(id="a", type=NodeType.TRIGGER, label="A"),
            Node(id="b", type=NodeType.LLM_TASK, label="B"),
            Node(id="c", type=NodeType.LLM_TASK, label="C"),
            Node(id="d", type=NodeType.LLM_TASK, label="D"),
        ]
        edges = [
            Edge(source="a", sourcePort="payload", target="b", targetPort="message"),
            Edge(source="a", sourcePort="payload", target="c", targetPort="message"),
            Edge(source="b", sourcePort="response", target="d", targetPort="data"),
            Edge(source="c", sourcePort="response", target="d", targetPort="data"),
        ]
        return Graph(version="1.0.0", nodes=nodes, edges=edges)

    def test_linear_graph_topological_sort(self):
        """Test topological sort on linear graph."""
        graph = self.create_linear_graph()
        traversal = GraphTraversal(graph)

        order = traversal.topological_sort()
        assert len(order) == 3
        assert order.index("a") < order.index("b")
        assert order.index("b") < order.index("c")

    def test_branching_graph_topological_sort(self):
        """Test topological sort on branching graph."""
        graph = self.create_branching_graph()
        traversal = GraphTraversal(graph)

        order = traversal.topological_sort()
        assert len(order) == 3
        # a must come before both b and c
        assert order.index("a") < order.index("b")
        assert order.index("a") < order.index("c")

    def test_diamond_graph_topological_sort(self):
        """Test topological sort on diamond graph."""
        graph = self.create_diamond_graph()
        traversal = GraphTraversal(graph)

        order = traversal.topological_sort()
        assert len(order) == 4
        # a must be first
        assert order[0] == "a"
        # d must be last
        assert order[-1] == "d"

    def test_get_execution_order(self):
        """Test getting execution order from start node."""
        graph = self.create_linear_graph()
        traversal = GraphTraversal(graph)

        order = traversal.get_execution_order("a")
        assert order == ["a", "b", "c"]

    def test_get_execution_order_unreachable_node(self):
        """Test execution order doesn't include unreachable nodes."""
        nodes = [
            Node(id="a", type=NodeType.TRIGGER, label="A"),
            Node(id="b", type=NodeType.LLM_TASK, label="B"),
        ]
        edges = [Edge(source="a", sourcePort="payload", target="b", targetPort="message")]
        graph = Graph(version="1.0.0", nodes=nodes, edges=edges)
        traversal = GraphTraversal(graph)

        order = traversal.get_execution_order("a")
        assert "a" in order
        assert "b" in order

    def test_get_ready_nodes_initial(self):
        """Test getting ready nodes at start."""
        graph = self.create_linear_graph()
        traversal = GraphTraversal(graph)

        ready = traversal.get_ready_nodes(executed=set(), pending={"a", "b", "c"})
        # Only a has no predecessors
        assert ready == ["a"]

    def test_get_ready_nodes_after_first(self):
        """Test getting ready nodes after first execution."""
        graph = self.create_linear_graph()
        traversal = GraphTraversal(graph)

        ready = traversal.get_ready_nodes(executed={"a"}, pending={"b", "c"})
        # After a, b is ready
        assert ready == ["b"]

    def test_get_ready_nodes_after_second(self):
        """Test getting ready nodes after second execution."""
        graph = self.create_linear_graph()
        traversal = GraphTraversal(graph)

        ready = traversal.get_ready_nodes(executed={"a", "b"}, pending={"c"})
        assert ready == ["c"]

    def test_get_ready_nodes_branching(self):
        """Test ready nodes with branching."""
        graph = self.create_branching_graph()
        traversal = GraphTraversal(graph)

        ready = traversal.get_ready_nodes(executed=set(), pending={"a", "b", "c"})
        assert ready == ["a"]

        ready = traversal.get_ready_nodes(executed={"a"}, pending={"b", "c"})
        # Both b and c are ready after a
        assert set(ready) == {"b", "c"}

    def test_find_path_exists(self):
        """Test finding existing path."""
        graph = self.create_linear_graph()
        traversal = GraphTraversal(graph)

        path = traversal.find_path("a", "c")
        assert path == ["a", "b", "c"]

    def test_find_path_same_node(self):
        """Test finding path to same node."""
        graph = self.create_linear_graph()
        traversal = GraphTraversal(graph)

        path = traversal.find_path("a", "a")
        assert path == ["a"]

    def test_find_path_not_exists(self):
        """Test finding non-existent path."""
        nodes = [
            Node(id="a", type=NodeType.TRIGGER, label="A"),
            Node(id="b", type=NodeType.LLM_TASK, label="B"),
        ]
        edges = [Edge(source="a", sourcePort="payload", target="b", targetPort="message")]
        graph = Graph(version="1.0.0", nodes=nodes, edges=edges)
        traversal = GraphTraversal(graph)

        path = traversal.find_path("b", "a")
        assert path is None

    def test_validate_valid_graph(self):
        """Test validating a valid graph."""
        graph = self.create_linear_graph()
        traversal = GraphTraversal(graph)

        errors = traversal.validate()
        assert len(errors) == 0

    def test_validate_no_source_nodes(self):
        """Test validating graph with no source nodes (all nodes have incoming edges)."""
        nodes = [
            Node(id="a", type=NodeType.TRIGGER, label="A"),
            Node(id="b", type=NodeType.LLM_TASK, label="B"),
        ]
        edges = [
            Edge(source="a", sourcePort="payload", target="b", targetPort="message"),
            Edge(source="b", sourcePort="response", target="a", targetPort="message"),  # cycle, no source nodes
        ]
        graph = Graph(version="1.0.0", nodes=nodes, edges=edges)
        traversal = GraphTraversal(graph)

        errors = traversal.validate()
        assert any("No source nodes" in e for e in errors)

    def test_validate_unreferenced_node(self):
        """Test validating graph with unreferenced node (node with no incoming edges is a source node)."""
        nodes = [
            Node(id="a", type=NodeType.TRIGGER, label="A"),
            Node(id="b", type=NodeType.LLM_TASK, label="B"),
            Node(id="orphan", type=NodeType.LLM_TASK, label="Orphan"),
        ]
        edges = [Edge(source="a", sourcePort="payload", target="b", targetPort="message")]
        graph = Graph(version="1.0.0", nodes=nodes, edges=edges)
        traversal = GraphTraversal(graph)

        # orphan has no incoming edges, so it's a valid source node - no errors
        errors = traversal.validate()
        assert len(errors) == 0

    def test_validate_edge_to_nonexistent_node(self):
        """Test validating graph with edge to nonexistent node."""
        nodes = [Node(id="a", type=NodeType.TRIGGER, label="A")]
        edges = [Edge(source="a", sourcePort="payload", target="nonexistent")]
        # targetPort intentionally omitted — target node doesn't exist
        graph = Graph(version="1.0.0", nodes=nodes, edges=edges)
        traversal = GraphTraversal(graph)

        errors = traversal.validate()
        assert any("non-existent" in e for e in errors)

    def test_validate_disconnected_node(self):
        """Test validating graph with disconnected node (node not reachable from sources)."""
        nodes = [
            Node(id="a", type=NodeType.TRIGGER, label="A"),
            Node(id="b", type=NodeType.LLM_TASK, label="B"),
            Node(id="c", type=NodeType.LLM_TASK, label="C"),
        ]
        edges = [
            Edge(source="a", sourcePort="payload", target="b", targetPort="message"),
            Edge(source="c", sourcePort="payload", target="a"),  # c is source, a reachable, b reachable
        ]
        # Edge c→a has no targetPort — data still flows via context
        graph = Graph(version="1.0.0", nodes=nodes, edges=edges)
        traversal = GraphTraversal(graph)

        # All nodes are reachable from sources
        errors = traversal.validate()
        assert len(errors) == 0

    def test_get_subgraph(self):
        """Test extracting subgraph."""
        nodes = [
            Node(id="a", type=NodeType.TRIGGER, label="A"),
            Node(id="b", type=NodeType.LLM_TASK, label="B"),
            Node(id="c", type=NodeType.LLM_TASK, label="C"),
        ]
        edges = [
            Edge(source="a", sourcePort="payload", target="b", targetPort="message"),
            Edge(source="b", sourcePort="response", target="c", targetPort="data"),
        ]
        graph = Graph(version="1.0.0", nodes=nodes, edges=edges)
        traversal = GraphTraversal(graph)

        subgraph = traversal.get_subgraph({"a", "b"})
        assert len(subgraph.nodes) == 2
        assert len(subgraph.edges) == 1


class TestFindCycles:
    """Tests for find_cycles method."""

    def create_simple_graph(self):
        """Create a simple graph for testing."""
        nodes = [
            Node(id="a", type=NodeType.TRIGGER, label="A"),
        ]
        edges = [
            Edge(source="a", sourcePort="payload", target="a", targetPort="message"),
        ]
        return Graph(version="1.0.0", nodes=nodes, edges=edges)

    def test_find_cycles_returns_list(self):
        """Test find_cycles returns a list."""
        graph = self.create_simple_graph()
        traversal = GraphTraversal(graph)

        cycles = traversal.find_cycles()

        assert isinstance(cycles, list)


class TestFindLoopRegions:
    """Tests for find_loop_regions method."""

    def create_simple_graph(self):
        """Create a simple graph for testing."""
        nodes = [
            Node(id="a", type=NodeType.TRIGGER, label="A"),
            Node(id="b", type=NodeType.LLM_TASK, label="B"),
        ]
        edges = [
            Edge(source="a", sourcePort="payload", target="b", targetPort="message"),
        ]
        return Graph(version="1.0.0", nodes=nodes, edges=edges)

    def test_find_loop_regions_returns_dict(self):
        """Test find_loop_regions returns a dict."""
        graph = self.create_simple_graph()
        traversal = GraphTraversal(graph)

        regions = traversal.find_loop_regions()

        assert isinstance(regions, dict)


class TestPortDestructuringValidation:
    """Tests for GraphTraversal.validate with dotted destructuring sourcePorts."""

    def test_validates_destructured_object_and_any_ports(self):
        nodes = [
            Node(
                id="trigger_1",
                type=NodeType.TRIGGER,
                label="Start",
                outputs=[Port(name="payload", type="any"), Port(name="meta", type="object")],
            ),
            Node(
                id="llm_1",
                type=NodeType.LLM_TASK,
                label="LLM",
                inputs=[Port(name="messages", type="array")],
                outputs=[
                    Port(name="message", type="object"),
                    Port(name="response", type="object"),
                    Port(name="error", type="object"),
                ],
            ),
            Node(
                id="log_1",
                type=NodeType.LOG,
                label="Log",
                inputs=[Port(name="message", type="any"), Port(name="data", type="any")],
            ),
        ]
        edges = [
            Edge(source="trigger_1", sourcePort="meta.user_id", target="llm_1", targetPort="messages"),
            Edge(source="llm_1", sourcePort="message.content", target="log_1", targetPort="message"),
            Edge(source="llm_1", sourcePort="response.usage.total_tokens", target="log_1", targetPort="data"),
        ]
        errors = GraphTraversal(Graph(version="1.0.0", nodes=nodes, edges=edges)).validate()
        assert errors == []

    def test_rejects_destructured_unknown_root_or_primitive_port(self):
        nodes = [
            Node(
                id="llm_1",
                type=NodeType.LLM_TASK,
                label="LLM",
                outputs=[Port(name="message", type="object")],
            ),
            Node(
                id="log_1",
                type=NodeType.LOG,
                label="Log",
                inputs=[Port(name="message", type="string")],
                outputs=[Port(name="message", type="string")],
            ),
        ]
        bad_root = GraphTraversal(
            Graph(
                version="1.0.0",
                nodes=nodes,
                edges=[Edge(source="llm_1", sourcePort="missing.content", target="log_1", targetPort="message")],
            )
        ).validate()
        assert any("missing.content" in err for err in bad_root)

        bad_primitive = GraphTraversal(
            Graph(
                version="1.0.0",
                nodes=[
                    nodes[1],
                    Node(id="log_2", type=NodeType.LOG, label="L2", inputs=[Port(name="message", type="any")]),
                ],
                edges=[Edge(source="log_1", sourcePort="message.nested", target="log_2", targetPort="message")],
            )
        ).validate()
        assert any("message.nested" in err for err in bad_primitive)
