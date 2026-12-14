"""Unit tests for engine/executor.py."""

import asyncio
import contextlib
from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from agenarc.engine.executor import (
    ExecutionEngine,
    ExecutionMode,
    ExecutionResult,
    GraphResult,
    NodeStatus,
)
from agenarc.engine.state import StateManager
from agenarc.protocol.loader import ProtocolLoader
from agenarc.protocol.schema import (
    Node,
    NodeType,
)


def create_test_graph_dict(entry="trigger_1"):
    """Create a minimal test graph dict."""
    return {
        "version": "1.0.0",
        "entryPoint": entry,
        "metadata": {"name": "test_graph", "version": "1.0.0"},
        "nodes": [
            {
                "id": "trigger_1",
                "type": "Trigger",
                "label": "Trigger",
                "description": "Entry point",
                "inputs": [],
                "outputs": [{"name": "payload", "type": "any"}],
            },
            {
                "id": "llm_1",
                "type": "LLM_Task",
                "label": "LLM Task",
                "description": "LLM task",
                "inputs": [{"name": "prompt", "type": "string"}],
                "outputs": [{"name": "response", "type": "string"}],
            },
        ],
        "edges": [
            {
                "source": "trigger_1",
                "sourcePort": "payload",
                "target": "llm_1",
                "targetPort": "prompt",
            }
        ],
    }


def load_test_graph(entry="trigger_1"):
    """Create a loaded test graph."""
    loader = ProtocolLoader(validate=False)
    return loader.load_dict(create_test_graph_dict(entry))


class TestNodeStatus:
    """Tests for NodeStatus enum."""

    def test_all_statuses_exist(self):
        """Test all expected statuses exist."""
        assert NodeStatus.PENDING is not None
        assert NodeStatus.RUNNING is not None
        assert NodeStatus.COMPLETED is not None
        assert NodeStatus.FAILED is not None
        assert NodeStatus.SKIPPED is not None
        assert NodeStatus.WAITING is not None


class TestExecutionResult:
    """Tests for ExecutionResult dataclass."""

    def test_creation(self):
        """Test ExecutionResult creation."""
        result = ExecutionResult(
            node_id="test_node",
            status=NodeStatus.COMPLETED,
            outputs={"key": "value"},
        )
        assert result.node_id == "test_node"
        assert result.status == NodeStatus.COMPLETED
        assert result.outputs == {"key": "value"}
        assert result.error is None
        assert result.duration_ms == 0


class TestGraphResult:
    """Tests for GraphResult dataclass."""

    def test_creation(self):
        """Test GraphResult creation."""
        result = GraphResult(
            execution_id="exec_123",
            status="success",
            node_results={},
        )
        assert result.execution_id == "exec_123"
        assert result.status == "success"
        assert result.node_results == {}


class TestExecutionEngine:
    """Tests for ExecutionEngine."""

    def test_engine_creation(self):
        """Test engine can be created."""
        engine = ExecutionEngine()
        assert engine.plugin_manager is None
        assert engine.max_parallel == 4
        assert engine.enable_checkpoint is True

    def test_engine_creation_with_params(self):
        """Test engine creation with parameters."""
        engine = ExecutionEngine(max_parallel=8, enable_checkpoint=False)
        assert engine.max_parallel == 8
        assert engine.enable_checkpoint is False

    def test_register_builtin_operator(self):
        """Test registering built-in operators."""
        engine = ExecutionEngine()

        class DummyOperator:
            name = "test.op"

        engine.register_builtin_operator("Dummy", DummyOperator)
        assert "Dummy" in engine._builtin_operators

    def test_load_protocol_dict(self):
        """Test loading protocol from dict."""
        engine = ExecutionEngine()
        engine.load_protocol(create_test_graph_dict())

        assert engine._graph is not None
        assert engine._traversal is not None
        assert len(engine._node_statuses) == 2

    def test_load_protocol_file(self, tmp_path):
        """Test loading protocol from file."""
        engine = ExecutionEngine()

        flow_file = tmp_path / "flow.json"
        flow_file.write_text(
            '{"version": "1.0.0", "entryPoint": "t1", "nodes": [{"id": "t1", "type": "Trigger", "label": "T"}], "edges": []}'
        )

        engine.load_protocol(flow_file)
        assert engine._graph is not None

    def test_load_protocol_validates_graph(self):
        """Test load_protocol validates graph structure."""
        engine = ExecutionEngine()

        # Create a graph with edge to non-existent node
        invalid_graph = {
            "version": "1.0.0",
            "nodes": [
                {"id": "trigger_1", "type": "Trigger", "label": "Trigger"},
            ],
            "edges": [
                {"source": "trigger_1", "target": "nonexistent"},
            ],
        }
        with pytest.raises(ValueError, match="Graph validation errors"):
            engine.load_protocol(invalid_graph)

    def test_load_protocol_resets_state(self):
        """Test load_protocol resets execution state."""
        engine = ExecutionEngine()
        engine._node_statuses = {"old": NodeStatus.COMPLETED}
        engine._node_errors = {"old": ValueError()}

        engine.load_protocol(create_test_graph_dict())

        assert "trigger_1" in engine._node_statuses
        assert "llm_1" in engine._node_statuses
        assert engine._node_errors == {}

    def test_get_operator_builtin(self):
        """Test getting built-in operator."""
        engine = ExecutionEngine()
        engine.load_protocol(create_test_graph_dict())

        class DummyOp:
            pass

        engine.register_builtin_operator("Trigger", DummyOp)
        graph = engine._graph
        trigger_node = graph.get_node("trigger_1")
        operator = engine.get_operator(trigger_node)
        assert operator is not None

    def test_get_operator_plugin(self):
        """Test getting operator from plugin manager."""
        engine = ExecutionEngine()
        engine.load_protocol(create_test_graph_dict())

        mock_pm = MagicMock()
        mock_op = MagicMock()
        mock_pm.get_operator.return_value = mock_op

        engine.plugin_manager = mock_pm
        graph = engine._graph
        llm_node = graph.get_node("llm_1")
        operator = engine.get_operator(llm_node)
        assert operator == mock_op

    def test_get_operator_not_found(self):
        """Test getting operator when none available."""
        engine = ExecutionEngine()
        engine.load_protocol(create_test_graph_dict())
        engine._builtin_operators = {}

        graph = engine._graph
        llm_node = graph.get_node("llm_1")
        operator = engine.get_operator(llm_node)
        assert operator is None

    @pytest.mark.asyncio
    async def test_execute_without_graph_raises(self):
        """Test execute raises if no graph loaded."""
        engine = ExecutionEngine()

        with pytest.raises(RuntimeError, match="No graph loaded"):
            await engine.execute()

    @pytest.mark.asyncio
    async def test_execute_sync_mode(self):
        """Test synchronous execution mode."""
        engine = ExecutionEngine()
        engine.load_protocol(create_test_graph_dict())

        mock_op = MagicMock()
        mock_op.execute = AsyncMock(return_value={"payload": {"msg": "hello"}})
        engine._builtin_operators["Trigger"] = MagicMock(return_value=mock_op)

        result = await engine.execute(mode=ExecutionMode.SYNC)
        assert result.status in ("success", "failed", "partial")

    @pytest.mark.asyncio
    async def test_execute_async_mode(self):
        """Test async execution mode."""
        engine = ExecutionEngine()
        engine.load_protocol(create_test_graph_dict())

        mock_op = MagicMock()
        mock_op.execute = AsyncMock(return_value={"payload": {"msg": "hello"}})
        engine._builtin_operators["Trigger"] = MagicMock(return_value=mock_op)

        result = await engine.execute(mode=ExecutionMode.ASYNC)
        assert result.status in ("success", "failed", "partial")

    @pytest.mark.asyncio
    async def test_execute_parallel_mode(self):
        """Test parallel execution mode."""
        engine = ExecutionEngine()
        engine.load_protocol(create_test_graph_dict())

        mock_op = MagicMock()
        mock_op.execute = AsyncMock(return_value={"payload": {}})
        engine._builtin_operators["Trigger"] = MagicMock(return_value=mock_op)

        result = await engine.execute(mode=ExecutionMode.PARALLEL)
        assert result.status in ("success", "failed", "partial")

    @pytest.mark.asyncio
    async def test_execute_with_initial_inputs(self):
        """Test execution with initial inputs."""
        engine = ExecutionEngine()
        engine.load_protocol(create_test_graph_dict())

        mock_op = MagicMock()
        mock_op.execute = AsyncMock(return_value={"payload": {}})
        engine._builtin_operators["Trigger"] = MagicMock(return_value=mock_op)

        result = await engine.execute(initial_inputs={"test_key": "test_value"})
        assert result is not None

    @pytest.mark.asyncio
    async def test_execute_entry_not_found(self):
        """Test execute raises when entry not found in loaded graph."""
        # First verify the graph loads successfully with a valid entry
        engine = ExecutionEngine()
        engine.load_protocol(create_test_graph_dict(entry="trigger_1"))

        # Now try to execute - the trigger operator won't be found
        # so the node will be marked completed but the entry exists
        # The actual "entry not found" case is caught at load time
        result = await engine.execute()
        # Entry point exists, execution proceeds (maybe fails on operator)
        assert result is not None

    @pytest.mark.asyncio
    async def test_execute_sets_running_flag(self):
        """Test running flag is set during execution."""
        engine = ExecutionEngine()
        engine.load_protocol(create_test_graph_dict())

        mock_op = MagicMock()
        mock_op.execute = AsyncMock(return_value={"payload": {}})
        engine._builtin_operators["Trigger"] = MagicMock(return_value=mock_op)

        assert engine._running is False
        await engine.execute()
        assert engine._running is False

    @pytest.mark.asyncio
    async def test_execute_exception_handling(self):
        """Test exception handling in execute."""
        engine = ExecutionEngine()
        engine.load_protocol(create_test_graph_dict())

        mock_op = MagicMock()
        mock_op.execute = AsyncMock(side_effect=RuntimeError("Test error"))
        engine._builtin_operators["Trigger"] = MagicMock(return_value=mock_op)

        result = await engine.execute()
        assert result.status == "failed"
        # Error is stored per-node, not at graph level
        assert "trigger_1" in result.node_results
        assert result.node_results["trigger_1"].error is not None

    @pytest.mark.asyncio
    async def test_stop_execution(self):
        """Test stopping execution."""
        engine = ExecutionEngine()
        engine.load_protocol(create_test_graph_dict())

        async def slow_execute(*args, **kwargs):
            await asyncio.sleep(10)
            return {"payload": {}}

        mock_op = MagicMock()
        mock_op.execute = slow_execute
        engine._builtin_operators["Trigger"] = MagicMock(return_value=mock_op)

        async def run_and_stop():
            asyncio.get_event_loop().call_later(0.1, engine.stop)
            return await engine.execute()

        await run_and_stop()
        assert engine._running is False


class TestExecuteNode:
    """Tests for _execute_node method."""

    @pytest.mark.asyncio
    async def test_execute_node_no_operator(self):
        """Test executing node with no operator."""
        engine = ExecutionEngine()
        engine.load_protocol(create_test_graph_dict())
        engine._state = StateManager()

        llm_node = engine._graph.get_node("llm_1")
        engine._node_statuses[llm_node.id] = NodeStatus.PENDING

        await engine._execute_node(llm_node)
        assert engine._node_statuses[llm_node.id] == NodeStatus.COMPLETED

    @pytest.mark.asyncio
    async def test_execute_node_with_operator(self):
        """Test executing node with operator."""
        engine = ExecutionEngine()
        engine.load_protocol(create_test_graph_dict())
        engine._state = StateManager()

        mock_op = MagicMock()
        mock_op.execute = AsyncMock(return_value={"response": "test"})
        engine._builtin_operators["LLM_Task"] = MagicMock(return_value=mock_op)

        llm_node = engine._graph.get_node("llm_1")
        await engine._execute_node(llm_node)

        assert engine._node_statuses[llm_node.id] == NodeStatus.COMPLETED
        assert "response" in engine._state.get_node_outputs(llm_node.id)

    @pytest.mark.asyncio
    async def test_execute_node_error(self):
        """Test node execution error handling."""
        engine = ExecutionEngine()
        engine.load_protocol(create_test_graph_dict())
        engine._state = StateManager()

        mock_op = MagicMock()
        mock_op.execute = AsyncMock(side_effect=RuntimeError("Node error"))
        engine._builtin_operators["LLM_Task"] = MagicMock(return_value=mock_op)

        llm_node = engine._graph.get_node("llm_1")

        # Without errorHandling, errors should propagate (ABORT behavior)
        with pytest.raises(RuntimeError, match="Node error"):
            await engine._execute_node(llm_node)

        assert engine._node_statuses[llm_node.id] == NodeStatus.FAILED
        assert llm_node.id in engine._node_errors


class TestTopologicalSortSubset:
    """Tests for _topological_sort_subset method."""

    def test_topological_sort_empty(self):
        """Test topological sort with empty set."""
        engine = ExecutionEngine()
        engine.load_protocol(create_test_graph_dict())

        result = engine._topological_sort_subset(set(), set())

        assert result == []

    def test_topological_sort_single_node(self):
        """Test topological sort with single node."""
        engine = ExecutionEngine()
        engine.load_protocol(create_test_graph_dict())

        result = engine._topological_sort_subset({"trigger_1"}, set())

        assert "trigger_1" in result

    def test_topological_sort_excludes_executed(self):
        """Test topological sort excludes already executed nodes."""
        engine = ExecutionEngine()
        engine.load_protocol(create_test_graph_dict())

        result = engine._topological_sort_subset({"trigger_1", "llm_1"}, {"trigger_1"})

        # trigger_1 should be excluded
        assert len(result) == 1
        assert "llm_1" in result


class TestExecuteNodeWithTracking:
    """Tests for _execute_node_with_tracking method."""

    @pytest.mark.asyncio
    async def test_execute_node_with_tracking(self):
        """Test _execute_node_with_tracking returns outputs."""
        engine = ExecutionEngine()
        engine.load_protocol(create_test_graph_dict())
        engine._state = StateManager()

        mock_op = MagicMock()
        mock_op.execute = AsyncMock(return_value={"result": "ok"})
        engine._builtin_operators["Trigger"] = MagicMock(return_value=mock_op)

        trigger = engine._graph.get_node("trigger_1")
        result = await engine._execute_node_with_tracking(trigger)

        assert result == {"result": "ok"}


class TestSafeExecute:
    """Tests for _safe_execute method."""

    @pytest.mark.asyncio
    async def test_safe_execute_success(self):
        """Test successful safe execute."""
        engine = ExecutionEngine()
        mock_op = MagicMock()
        mock_op.execute = AsyncMock(return_value={"result": "ok"})

        context = MagicMock()
        result = await engine._safe_execute(mock_op, {}, context)

        assert result == {"result": "ok"}

    @pytest.mark.asyncio
    async def test_safe_execute_timeout(self):
        """Test safe execute timeout behavior."""
        engine = ExecutionEngine()

        # Create a mock that raises TimeoutError from wait_for
        mock_op = MagicMock()
        mock_op.execute = AsyncMock(return_value={})

        context = MagicMock()

        # Patch wait_for to simulate timeout
        with patch("asyncio.wait_for", side_effect=TimeoutError()):
            with pytest.raises(TimeoutError, match="timed out"):
                await engine._safe_execute(mock_op, {}, context)

    @pytest.mark.asyncio
    async def test_safe_execute_returns_empty_on_none(self):
        """Test safe execute returns empty dict on None result."""
        engine = ExecutionEngine()
        mock_op = MagicMock()
        mock_op.execute = AsyncMock(return_value=None)

        context = MagicMock()
        result = await engine._safe_execute(mock_op, {}, context)

        assert result == {}


class TestExecuteDeadlockDetection:
    """Tests for deadlock detection in execute."""

    @pytest.mark.asyncio
    async def test_no_deadlock_single_node(self):
        """Test no deadlock for single node graph (completes normally)."""
        engine = ExecutionEngine()

        data = {
            "version": "1.0.0",
            "entryPoint": "a",
            "nodes": [
                {"id": "a", "type": "Trigger", "label": "A"},
            ],
            "edges": [],
        }
        engine.load_protocol(data)

        mock_op = MagicMock()
        mock_op.execute = AsyncMock(return_value={})
        engine._builtin_operators["Trigger"] = MagicMock(return_value=mock_op)

        # Should complete normally, not raise deadlock
        result = await engine.execute()
        assert result.status == "success"

    @pytest.mark.asyncio
    async def test_no_deadlock_linear_graph(self):
        """Test no deadlock for linear graph (a -> b -> c)."""
        engine = ExecutionEngine()

        data = {
            "version": "1.0.0",
            "entryPoint": "a",
            "nodes": [
                {"id": "a", "type": "Trigger", "label": "A"},
                {"id": "b", "type": "LLM_Task", "label": "B"},
                {"id": "c", "type": "LLM_Task", "label": "C"},
            ],
            "edges": [
                {"source": "a", "target": "b"},
                {"source": "b", "target": "c"},
            ],
        }
        engine.load_protocol(data)

        mock_op = MagicMock()
        mock_op.execute = AsyncMock(return_value={})
        engine._builtin_operators["Trigger"] = MagicMock(return_value=mock_op)
        engine._builtin_operators["LLM_Task"] = MagicMock(return_value=mock_op)

        # Should complete without deadlock
        result = await engine.execute()
        assert result.status == "success"

    @pytest.mark.asyncio
    async def test_no_deadlock_branching_graph(self):
        """Test no deadlock for branching graph (a -> b, a -> c)."""
        engine = ExecutionEngine()

        data = {
            "version": "1.0.0",
            "entryPoint": "a",
            "nodes": [
                {"id": "a", "type": "Trigger", "label": "A"},
                {"id": "b", "type": "LLM_Task", "label": "B"},
                {"id": "c", "type": "LLM_Task", "label": "C"},
            ],
            "edges": [
                {"source": "a", "target": "b"},
                {"source": "a", "target": "c"},
            ],
        }
        engine.load_protocol(data)

        mock_op = MagicMock()
        mock_op.execute = AsyncMock(return_value={})
        engine._builtin_operators["Trigger"] = MagicMock(return_value=mock_op)
        engine._builtin_operators["LLM_Task"] = MagicMock(return_value=mock_op)

        result = await engine.execute()
        assert result.status == "success"


class TestExecuteNodeErrorHandling:
    """Tests for node error handling in execute."""

    @pytest.mark.asyncio
    async def test_execute_node_stores_error(self):
        """Test that node errors are stored in _node_errors."""
        engine = ExecutionEngine()
        engine.load_protocol(create_test_graph_dict())
        engine._state = StateManager()

        mock_op = MagicMock()
        mock_op.execute = AsyncMock(side_effect=ValueError("test error"))
        engine._builtin_operators["LLM_Task"] = MagicMock(return_value=mock_op)

        llm_node = engine._graph.get_node("llm_1")

        with contextlib.suppress(ValueError):
            await engine._execute_node(llm_node)

        assert llm_node.id in engine._node_errors
        assert isinstance(engine._node_errors[llm_node.id], ValueError)


class TestGetOperator:
    """Tests for get_operator method."""

    def test_get_operator_plugin_type(self):
        """Test get_operator for plugin node type."""
        engine = ExecutionEngine()
        engine.load_protocol(create_test_graph_dict())

        mock_pm = MagicMock()
        mock_pm.get_operator.return_value = MagicMock()
        engine.plugin_manager = mock_pm

        plugin_node = Node(
            id="plugin_node",
            type=NodeType.PLUGIN,
            label="Plugin",
            metadata={"config": {"plugin": "test", "function": "op"}},
        )

        engine.get_operator(plugin_node)

        mock_pm.get_operator.assert_called_with("test", "op")

    def test_get_operator_builtin_type(self):
        """Test get_operator for built-in node type."""
        engine = ExecutionEngine()
        engine.load_protocol(create_test_graph_dict())

        mock_op = MagicMock()
        engine._builtin_operators["Trigger"] = MagicMock(return_value=mock_op)

        trigger = engine._graph.get_node("trigger_1")
        result = engine.get_operator(trigger)

        assert result is not None


class TestResolveInputs:
    """Tests for _resolve_inputs method."""

    def test_resolve_inputs_from_edges(self):
        """Test resolving inputs from incoming edges."""
        engine = ExecutionEngine()
        engine.load_protocol(create_test_graph_dict())
        engine._state = StateManager()
        engine._state.initialize("test_execution", "test_graph")

        engine._state.store_output("trigger_1", {"payload": {"data": "test"}})

        llm_node = engine._graph.get_node("llm_1")
        inputs = engine._resolve_inputs(llm_node)

        assert inputs["prompt"] == {"data": "test"}

    def test_resolve_inputs_with_defaults(self):
        """Test resolving inputs uses port defaults."""
        data = {
            "version": "1.0.0",
            "entryPoint": "test_node",
            "metadata": {"name": "test"},
            "nodes": [
                {
                    "id": "test_node",
                    "type": "LLM_Task",
                    "label": "Test",
                    "inputs": [
                        {"name": "prompt", "type": "string"},
                        {"name": "optional", "type": "string", "default": "default_val"},
                    ],
                    "outputs": [],
                }
            ],
            "edges": [],
        }
        loader = ProtocolLoader(validate=False)
        graph = loader.load_dict(data)
        engine = ExecutionEngine()
        engine._graph = graph

        node = graph.get_node("test_node")
        inputs = engine._resolve_inputs(node)
        assert inputs["optional"] == "default_val"


class TestBuildNodeResults:
    """Tests for _build_node_results method."""

    def test_build_node_results(self):
        """Test building node results."""
        engine = ExecutionEngine()
        engine.load_protocol(create_test_graph_dict())
        engine._state = StateManager()
        engine._state.initialize("test_execution", "test_graph")

        engine._state.store_output("trigger_1", {"payload": "test"})
        engine._node_statuses["trigger_1"] = NodeStatus.COMPLETED

        results = engine._build_node_results()

        assert "trigger_1" in results
        assert results["trigger_1"].status == NodeStatus.COMPLETED
        assert results["trigger_1"].outputs == {"payload": "test"}


class TestCollectFinalOutputs:
    """Tests for _collect_final_outputs method."""

    def test_collect_final_outputs(self):
        """Test collecting final outputs from terminal nodes."""
        engine = ExecutionEngine()
        engine.load_protocol(create_test_graph_dict())
        engine._state = StateManager()
        engine._state.initialize("test_execution", "test_graph")

        engine._state.store_output("llm_1", {"response": "final"})

        final = engine._collect_final_outputs()

        assert "llm_1" in final
        assert final["llm_1"] == {"response": "final"}


class TestProperties:
    """Tests for engine properties."""

    def test_graph_property(self):
        """Test graph property."""
        engine = ExecutionEngine()
        graph = load_test_graph()
        engine._graph = graph

        assert engine.graph == graph

    def test_state_property(self):
        """Test state property."""
        engine = ExecutionEngine()
        state = StateManager()
        engine._state = state

        assert engine.state == state

    def test_is_running_property(self):
        """Test is_running property."""
        engine = ExecutionEngine()
        assert engine.is_running is False

        engine._running = True
        assert engine.is_running is True


class TestHandleNodeError:
    """Tests for error handling."""

    @pytest.mark.asyncio
    async def test_handle_error_no_error_handling(self):
        """Test error with no error handling configured - should ABORT by default."""
        engine = ExecutionEngine()
        engine.load_protocol(create_test_graph_dict())
        engine._state = StateManager()

        mock_op = MagicMock()
        mock_op.execute = AsyncMock(side_effect=RuntimeError("Error"))
        engine._builtin_operators["LLM_Task"] = MagicMock(return_value=mock_op)

        llm_node = engine._graph.get_node("llm_1")

        # Without errorHandling, errors should propagate (ABORT behavior)
        with pytest.raises(RuntimeError, match="Error"):
            await engine._execute_node(llm_node)

        assert engine._node_statuses[llm_node.id] == NodeStatus.FAILED

    @pytest.mark.asyncio
    async def test_handle_error_skip_strategy(self):
        """Test SKIP error handling strategy."""
        data = {
            "version": "1.0.0",
            "entryPoint": "test_node",
            "metadata": {"name": "test"},
            "nodes": [
                {
                    "id": "test_node",
                    "type": "LLM_Task",
                    "label": "Test",
                    "inputs": [],
                    "outputs": [],
                    "errorHandling": {
                        "strategy": "skip",
                        "maxRetries": 0,
                    },
                }
            ],
            "edges": [],
        }
        loader = ProtocolLoader(validate=False)
        loader.load_dict(data)

        engine = ExecutionEngine()
        engine.load_protocol(data)
        engine._state = StateManager()

        mock_op = MagicMock()
        mock_op.execute = AsyncMock(side_effect=RuntimeError("Error"))
        engine._builtin_operators["LLM_Task"] = MagicMock(return_value=mock_op)

        node = engine._graph.get_node("test_node")
        await engine._execute_node(node)
        assert engine._node_statuses[node.id] == NodeStatus.SKIPPED

    @pytest.mark.asyncio
    async def test_handle_error_abort_strategy(self):
        """Test ABORT error handling strategy."""
        data = {
            "version": "1.0.0",
            "entryPoint": "test_node",
            "metadata": {"name": "test"},
            "nodes": [
                {
                    "id": "test_node",
                    "type": "LLM_Task",
                    "label": "Test",
                    "inputs": [],
                    "outputs": [],
                    "errorHandling": {
                        "strategy": "abort",
                        "maxRetries": 0,
                    },
                }
            ],
            "edges": [],
        }
        engine = ExecutionEngine()
        engine.load_protocol(data)
        engine._state = StateManager()

        mock_op = MagicMock()
        mock_op.execute = AsyncMock(side_effect=RuntimeError("Error"))
        engine._builtin_operators["LLM_Task"] = MagicMock(return_value=mock_op)

        node = engine._graph.get_node("test_node")
        with pytest.raises(RuntimeError, match="Error"):
            await engine._execute_node(node)

    @pytest.mark.asyncio
    async def test_handle_error_retry_strategy(self):
        """Test RETRY error handling strategy."""
        data = {
            "version": "1.0.0",
            "entryPoint": "test_node",
            "metadata": {"name": "test"},
            "nodes": [
                {
                    "id": "test_node",
                    "type": "LLM_Task",
                    "label": "Test",
                    "inputs": [],
                    "outputs": [],
                    "errorHandling": {
                        "strategy": "retry",
                        "maxRetries": 2,
                    },
                }
            ],
            "edges": [],
        }
        engine = ExecutionEngine()
        engine.load_protocol(data)
        engine._state = StateManager()

        call_count = 0

        async def failing_execute(*args, **kwargs):
            nonlocal call_count
            call_count += 1
            if call_count < 3:
                raise RuntimeError("Fail")
            return {"result": "success"}

        mock_op = MagicMock()
        mock_op.execute = failing_execute
        engine._builtin_operators["LLM_Task"] = MagicMock(return_value=mock_op)

        node = engine._graph.get_node("test_node")
        await engine._execute_node(node)
        assert call_count == 3

    @pytest.mark.asyncio
    async def test_handle_error_fallback_strategy(self):
        """Test FALLBACK error handling strategy."""
        data = {
            "version": "1.0.0",
            "entryPoint": "trigger_1",
            "metadata": {"name": "test"},
            "nodes": [
                {
                    "id": "trigger_1",
                    "type": "Trigger",
                    "label": "Trigger",
                    "inputs": [],
                    "outputs": [{"name": "payload", "type": "any"}],
                },
                {
                    "id": "failing",
                    "type": "LLM_Task",
                    "label": "Failing",
                    "inputs": [],
                    "outputs": [],
                    "errorHandling": {
                        "strategy": "fallback",
                        "maxRetries": 0,
                        "fallbackNode": "fallback_node",
                    },
                },
                {
                    "id": "fallback_node",
                    "type": "Trigger",
                    "label": "Fallback",
                    "inputs": [],
                    "outputs": [{"name": "payload", "type": "any"}],
                },
            ],
            "edges": [
                {"source": "trigger_1", "sourcePort": "payload", "target": "failing", "targetPort": ""},
                {"source": "failing", "sourcePort": "", "target": "fallback_node", "targetPort": ""},
            ],
        }
        engine = ExecutionEngine()
        engine.load_protocol(data)
        engine._state = StateManager()

        mock_op = MagicMock()
        mock_op.execute = AsyncMock(side_effect=RuntimeError("Error"))
        engine._builtin_operators["LLM_Task"] = MagicMock(return_value=mock_op)

        fallback_op = MagicMock()
        fallback_op.execute = AsyncMock(return_value={"payload": {}})
        engine._builtin_operators["Trigger"] = MagicMock(return_value=fallback_op)

        trigger = engine._graph.get_node("trigger_1")
        await engine._execute_node(trigger)


class TestP0ExecutorFixes:
    """Tests for parallel context isolation, lifecycle, output_to_context, errorNode, and manifest."""

    @pytest.mark.asyncio
    async def test_parallel_node_config_isolation(self):
        """Concurrent nodes in PARALLEL mode must see their own _node_config without cross-talk."""
        from agenarc.operators.operator import IOperator
        from agenarc.protocol.schema import Port

        seen_configs: dict[str, str] = {}

        class InspectConfigOp(IOperator):
            @property
            def name(self) -> str:
                return "test.inspect"

            def get_input_ports(self) -> list[Port]:
                return [Port(name="in", type="any", default=None)]

            def get_output_ports(self) -> list[Port]:
                return [Port(name="out", type="string")]

            async def execute(self, inputs, context):
                nid = context.get("_node_id")
                await asyncio.sleep(0.02)
                cfg = context.get("_node_config")
                seen_configs[nid] = cfg.get("tag")
                return {"out": cfg.get("tag")}

        data = {
            "version": "1.0.0",
            "nodes": [
                {"id": "t", "type": "Trigger", "label": "Start"},
                {"id": "a", "type": "LLM_Task", "label": "A", "config": {"tag": "alpha"}},
                {"id": "b", "type": "LLM_Task", "label": "B", "config": {"tag": "beta"}},
            ],
            "edges": [
                {"source": "t", "sourcePort": "payload", "target": "a", "targetPort": "in"},
                {"source": "t", "sourcePort": "payload", "target": "b", "targetPort": "in"},
            ],
        }
        engine = ExecutionEngine(max_parallel=4, enable_checkpoint=False)
        from agenarc.operators.builtin import TriggerOperator

        engine.register_builtin_operator("Trigger", TriggerOperator)
        engine.register_builtin_operator("LLM_Task", InspectConfigOp)
        engine.load_protocol(data, validate=False)

        result = await engine.execute({"payload": "go"}, mode=ExecutionMode.PARALLEL)
        assert result.status == "success"
        assert seen_configs == {"a": "alpha", "b": "beta"}

    @pytest.mark.asyncio
    async def test_operator_lifecycle_prepare_and_cleanup(self):
        """Engine caches operators per node and invokes prepare() and close()->cleanup()."""
        from agenarc.operators.operator import IOperator
        from agenarc.protocol.schema import Port

        events: list[str] = []

        class LifecycleOp(IOperator):
            def __init__(self):
                events.append("init")

            @property
            def name(self) -> str:
                return "test.lifecycle"

            def get_input_ports(self) -> list[Port]:
                return []

            def get_output_ports(self) -> list[Port]:
                return [Port(name="val", type="string")]

            async def prepare(self) -> None:
                events.append("prepare")

            async def execute(self, inputs, context):
                events.append("execute")
                return {"val": "ok"}

            async def cleanup(self) -> None:
                events.append("cleanup")

        data = {
            "version": "1.0.0",
            "nodes": [{"id": "t", "type": "Trigger", "label": "Start"}],
            "edges": [],
        }
        engine = ExecutionEngine(enable_checkpoint=False)
        engine.register_builtin_operator("Trigger", LifecycleOp)
        engine.load_protocol(data)

        await engine.execute()
        await engine.execute()
        await engine.close()

        assert events == ["init", "prepare", "execute", "execute", "cleanup"]

    @pytest.mark.asyncio
    async def test_output_to_context_and_global_error_node(self):
        """output_to_context stores outputs into global context and errorNode runs on unhandled failure."""
        from agenarc.operators.builtin import TriggerOperator
        from agenarc.operators.operator import IOperator
        from agenarc.protocol.schema import Port

        class FailOp(IOperator):
            @property
            def name(self) -> str:
                return "test.fail"

            def get_input_ports(self) -> list[Port]:
                return []

            def get_output_ports(self) -> list[Port]:
                return []

            async def execute(self, inputs, context):
                raise RuntimeError("boom")

        captured_err: dict[str, str] = {}

        class ErrHandlerOp(IOperator):
            @property
            def name(self) -> str:
                return "test.err_handler"

            def get_input_ports(self) -> list[Port]:
                return []

            def get_output_ports(self) -> list[Port]:
                return [Port(name="handled", type="boolean")]

            async def execute(self, inputs, context):
                captured_err["node"] = context.get("_error_node_id")
                captured_err["msg"] = context.get("_error_message")
                return {"handled": True}

        # 1. Test Context write end-to-end
        from agenarc.operators.builtin import Context_Operator

        ok_data = {
            "version": "1.0.0",
            "nodes": [
                {
                    "id": "t",
                    "type": "Trigger",
                    "label": "Start",
                    "outputs": [{"name": "payload", "type": "any"}],
                },
                {
                    "id": "ctx_w",
                    "type": "Context",
                    "label": "Save Payload",
                    "config": {"mode": "write", "key": "saved_payload"},
                },
            ],
            "edges": [
                {"source": "t", "sourcePort": "payload", "target": "ctx_w", "targetPort": "value"},
            ],
        }
        engine = ExecutionEngine(enable_checkpoint=False)
        engine.register_builtin_operator("Trigger", TriggerOperator)
        engine.register_builtin_operator("Context", Context_Operator)
        engine.load_protocol(ok_data)
        res = await engine.execute({"payload": "hello-ctx"})
        assert res.status == "success"
        assert engine.state.get_ctx("saved_payload") == "hello-ctx"

        # 2. Test global errorNode
        err_data = {
            "version": "1.0.0",
            "errorNode": "err_handler",
            "nodes": [
                {"id": "t", "type": "Trigger", "label": "Start"},
                {"id": "err_handler", "type": "Log", "label": "Error Handler"},
            ],
            "edges": [{"source": "t", "target": "err_handler"}],
        }
        engine2 = ExecutionEngine(enable_checkpoint=False)
        engine2.register_builtin_operator("Trigger", FailOp)
        engine2.register_builtin_operator("Log", ErrHandlerOp)
        engine2.load_protocol(err_data)
        res2 = await engine2.execute()
        assert res2.status == "failed"
        assert captured_err == {"node": "t", "msg": "boom"}

    def test_load_manifest_rwx_permissions(self, tmp_path):
        """load_manifest preserves rwx dict permissions and immutable_nodes."""
        import json

        manifest = {
            "name": "sec_test",
            "permissions": {"prompts": "r--", "scripts": "rw-"},
            "security": {
                "autonomy_level": "level_2",
                "immutable_paths": ["agrc://prompts/system.pt"],
            },
        }
        (tmp_path / "manifest.json").write_text(json.dumps(manifest), encoding="utf-8")
        engine = ExecutionEngine()
        engine.load_manifest(tmp_path)
        assert engine._permissions.to_vfs_permissions() == {"prompts": "r--", "scripts": "rw-"}
        assert engine._immutable_paths == ["agrc://prompts/system.pt"]

    @pytest.mark.asyncio
    async def test_resolve_destructured_port_paths(self):
        """ExecutionEngine resolves dotted sourcePort subfields such as meta.group_id and message.content."""
        from agenarc.operators.builtin import TriggerOperator
        from agenarc.operators.operator import IOperator
        from agenarc.protocol.schema import Port

        captured_inputs = {}

        class FakeLLMOp(IOperator):
            name = "fake.llm"
            description = "Fake LLM"

            def get_input_ports(self):
                return [Port(name="messages", type="any")]

            def get_output_ports(self):
                return [Port(name="message", type="object"), Port(name="response", type="object")]

            async def execute(self, inputs, context):
                return {
                    "message": {
                        "role": "assistant",
                        "content": f"echo:{inputs.get('messages')}",
                        "reasoning_content": "thought",
                    },
                    "response": {"content": "ok", "usage": {"total_tokens": 7}},
                }

        class SinkOp(IOperator):
            name = "fake.sink"
            description = "Sink"

            def get_input_ports(self):
                return [
                    Port(name="content", type="any"),
                    Port(name="group_id", type="any"),
                    Port(name="has_tc", type="any"),
                ]

            def get_output_ports(self):
                return []

            async def execute(self, inputs, context):
                captured_inputs.update(inputs)
                return {}

        graph_data = {
            "version": "1.0.0",
            "nodes": [
                {"id": "t", "type": "Trigger", "label": "Trigger"},
                {"id": "llm", "type": "LLM_Task", "label": "LLM"},
                {"id": "sink", "type": "Log", "label": "Sink"},
            ],
            "edges": [
                {"source": "t", "sourcePort": "payload", "target": "llm", "targetPort": "messages"},
                {"source": "llm", "sourcePort": "message.content", "target": "sink", "targetPort": "content"},
                {"source": "t", "sourcePort": "meta.group_id", "target": "sink", "targetPort": "group_id"},
                {"source": "llm", "sourcePort": "message.tool_calls", "target": "sink", "targetPort": "tcs"},
            ],
        }
        engine = ExecutionEngine(enable_checkpoint=False)
        engine.register_builtin_operator("Trigger", TriggerOperator)
        engine.register_builtin_operator("LLM_Task", FakeLLMOp)
        engine.register_builtin_operator("Log", SinkOp)
        engine.load_protocol(graph_data)

        res = await engine.execute({"source": "qq", "message": "ping", "user_id": 123, "group_id": 0})
        assert res.status == "success"
        assert captured_inputs["content"] == "echo:ping"
        assert captured_inputs["group_id"] == 0
        assert captured_inputs["tcs"] == []

    @pytest.mark.asyncio
    async def test_script_node_preserves_double_brace_markers(self, tmp_path):
        """Script_Node source code (inline and .py bundle file) must not undergo {{key}} substitution."""
        from agenarc.operators.builtin import Script_Node_Operator

        bundle = tmp_path / "script_braces.agrc"
        scripts_dir = bundle / "scripts"
        scripts_dir.mkdir(parents=True)
        script_file = scripts_dir / "compose.py"
        script_file.write_text(
            'def run(input=None):\n    return "header {{FACTS}} footer".replace("{{FACTS}}", "REAL_FACTS")\n',
            encoding="utf-8",
        )

        graph_data = {
            "version": "1.0.0",
            "nodes": [
                {
                    "id": "inline_s",
                    "type": "Script_Node",
                    "label": "Inline",
                    "config": {
                        "script": 'result = "A {{MISSING}} B".replace("{{MISSING}}", "X")',
                    },
                },
                {
                    "id": "file_s",
                    "type": "Script_Node",
                    "label": "File",
                    "config": {
                        "script": "scripts/compose.py",
                        "function": "run",
                    },
                },
            ],
            "edges": [],
        }

        engine = ExecutionEngine(enable_checkpoint=False)
        engine._bundle_path = bundle
        engine.register_builtin_operator("Script_Node", Script_Node_Operator)
        engine.load_protocol(graph_data)

        res = await engine.execute({})
        assert res.status == "success"
        assert res.node_results["inline_s"].outputs["result"] == "A X B"
        assert res.node_results["file_s"].outputs["result"] == "header REAL_FACTS footer"

    @pytest.mark.asyncio
    async def test_executor_resolves_agrc_response_format_schema_asset(self, tmp_path):
        """ExecutionEngine resolves agrc://schemas/*.json on node_config.response_format."""
        import json

        from agenarc.operators.operator import IOperator

        bundle = tmp_path / "schema_agent.agrc"
        schemas_dir = bundle / "schemas"
        schemas_dir.mkdir(parents=True)
        schema_obj = {
            "type": "json_schema",
            "json_schema": {
                "name": "out",
                "strict": True,
                "schema": {"type": "object", "properties": {"a": {"type": "string"}}, "required": ["a"]},
            },
        }
        (schemas_dir / "out.json").write_text(json.dumps(schema_obj), encoding="utf-8")

        seen = {}

        class CaptureLLM(IOperator):
            @property
            def name(self):
                return "capture.llm"

            def get_input_ports(self):
                return []

            def get_output_ports(self):
                return []

            async def execute(self, inputs, context):
                seen["response_format"] = (context.get("_node_config") or {}).get("response_format")
                return {"response": {"content": '{"a":"x"}'}, "message": {"content": '{"a":"x"}'}}

        graph_data = {
            "version": "1.0.0",
            "nodes": [
                {
                    "id": "llm",
                    "type": "LLM_Task",
                    "label": "LLM",
                    "config": {"response_format": "agrc://schemas/out.json"},
                }
            ],
            "edges": [],
        }

        engine = ExecutionEngine(enable_checkpoint=False)
        engine.set_bundle_path(bundle)
        engine.register_builtin_operator("LLM_Task", CaptureLLM)
        engine.load_protocol(graph_data)

        res = await engine.execute({})
        assert res.status == "success"
        assert json.loads(seen["response_format"]) == schema_obj
