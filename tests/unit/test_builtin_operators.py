"""Unit tests for operators/builtin.py."""

import pytest

from agenarc.engine.state import StateManager
from agenarc.operators.builtin import (
    BUILTIN_OPERATORS,
    Context_Operator,
    Log_Node_Operator,
    Script_Node_Operator,
    Storage_Operator,
    TriggerOperator,
    get_builtin_operator,
)


def create_context():
    """Create a test execution context."""
    sm = StateManager()
    sm.initialize("test_exec", "test_graph")
    return sm


class TestTriggerOperator:
    """Tests for TriggerOperator."""

    def test_name(self):
        """Test operator name."""
        op = TriggerOperator()
        assert op.name == "builtin.trigger"

    def test_description(self):
        """Test operator description."""
        op = TriggerOperator()
        assert op.description == "Entry point trigger for graph execution"

    def test_version(self):
        """Test operator version."""
        op = TriggerOperator()
        assert op.version == "1.0.0"

    def test_input_ports(self):
        """Test operator has no input ports."""
        op = TriggerOperator()
        assert op.get_input_ports() == []

    def test_output_ports(self):
        """Test operator output ports."""
        op = TriggerOperator()
        ports = op.get_output_ports()
        assert len(ports) == 2
        port_names = {p.name for p in ports}
        assert port_names == {"payload", "meta"}

    @pytest.mark.asyncio
    async def test_execute_returns_payload_and_meta(self):
        """Test execute returns payload and normalized meta from context."""
        op = TriggerOperator()
        ctx = create_context()
        ctx.set("payload", {"key": "value"})

        result = await op.execute({}, ctx)

        assert result["payload"] == {"key": "value"}
        assert result["meta"]["source"] == "manual"
        assert "group_id" not in result["meta"]
        assert result["meta"]["raw"] == {"key": "value"}

    @pytest.mark.asyncio
    async def test_execute_event_mode_populates_payload_and_meta(self):
        """Test event-driven mode separates message payload and event meta."""
        op = TriggerOperator()
        ctx = create_context()
        ctx.set("source", "qq")
        ctx.set("user_id", 12345)
        ctx.set("group_id", 67890)
        ctx.set("message", "hello bot")
        ctx.set("message_type", "group")
        ctx.set("timestamp", 1700000000)

        result = await op.execute({}, ctx)

        assert result["payload"] == "hello bot"
        assert result["meta"]["source"] == "qq"
        assert result["meta"]["user_id"] == 12345
        assert result["meta"]["group_id"] == 67890
        assert result["meta"]["message"] == "hello bot"
        assert result["meta"]["message_type"] == "group"
        assert result["meta"]["timestamp"] == 1700000000

    @pytest.mark.asyncio
    async def test_execute_empty_payload(self):
        """Test execute with no payload set."""
        op = TriggerOperator()
        ctx = create_context()

        result = await op.execute({}, ctx)

        assert result["payload"] == {}
        assert result["meta"]["source"] == "manual"


class TestStorage_Operator:
    """Tests for Storage_Operator."""

    def test_name(self):
        """Test operator name."""
        op = Storage_Operator()
        assert op.name == "builtin.storage"

    def test_input_ports(self):
        """Test operator input ports."""
        op = Storage_Operator()
        ports = op.get_input_ports()
        assert len(ports) == 3
        port_names = {p.name for p in ports}
        assert port_names == {"key", "value", "default"}

    def test_output_ports(self):
        """Test operator output ports."""
        op = Storage_Operator()
        ports = op.get_output_ports()
        assert len(ports) == 2
        port_names = {p.name for p in ports}
        assert port_names == {"value", "success"}

    @pytest.mark.asyncio
    async def test_write(self):
        """Test storage write operation (ephemeral scope)."""
        op = Storage_Operator()
        ctx = create_context()
        ctx.set("_node_config", {"mode": "write", "scope": "ephemeral"})

        result = await op.execute({"key": "test_key", "value": "test_value"}, ctx)

        assert result["success"] is True
        assert result["value"] == "test_value"

    @pytest.mark.asyncio
    async def test_read(self):
        """Test storage read operation."""
        op = Storage_Operator()
        ctx = create_context()
        ctx.set("_node_config", {"mode": "write", "scope": "ephemeral"})
        await op.execute({"key": "read_key", "value": "read_value"}, ctx)

        ctx.set("_node_config", {"mode": "read", "scope": "ephemeral"})
        result = await op.execute({"key": "read_key"}, ctx)

        assert result["success"] is True
        assert result["value"] == "read_value"

    @pytest.mark.asyncio
    async def test_read_missing_key(self):
        """Test reading non-existent key."""
        op = Storage_Operator()
        ctx = create_context()
        ctx.set("_node_config", {"mode": "read", "scope": "ephemeral"})

        result = await op.execute({"key": "nonexistent", "default": "fallback"}, ctx)

        assert result["success"] is False
        assert result["value"] == "fallback"

    @pytest.mark.asyncio
    async def test_delete(self):
        """Test storage delete operation."""
        op = Storage_Operator()
        ctx = create_context()
        ctx.set("_node_config", {"mode": "write", "scope": "ephemeral"})
        await op.execute({"key": "delete_key", "value": "to_delete"}, ctx)

        ctx.set("_node_config", {"mode": "delete", "scope": "ephemeral"})
        result = await op.execute({"key": "delete_key"}, ctx)

        assert result["success"] is True

    @pytest.mark.asyncio
    async def test_missing_key(self):
        """Test operation without key."""
        op = Storage_Operator()
        ctx = create_context()
        ctx.set("_node_config", {"mode": "read", "scope": "ephemeral"})

        result = await op.execute({}, ctx)

        assert result["success"] is False


class TestContext_Operator:
    """Tests for Context_Operator."""

    def test_name(self):
        """Test operator name."""
        op = Context_Operator()
        assert op.name == "builtin.context"

    def test_input_ports(self):
        """Test operator input ports."""
        op = Context_Operator()
        ports = op.get_input_ports()
        assert len(ports) == 3
        port_names = {p.name for p in ports}
        assert port_names == {"key", "value", "default"}

    def test_output_ports(self):
        """Test operator output ports."""
        op = Context_Operator()
        ports = op.get_output_ports()
        assert len(ports) == 2
        port_names = {p.name for p in ports}
        assert port_names == {"value", "success"}

    @pytest.mark.asyncio
    async def test_write_and_read(self):
        """Test setting and reading value in context."""
        op = Context_Operator()
        ctx = create_context()
        ctx.set("_node_config", {"mode": "write"})

        write_res = await op.execute({"key": "test_key", "value": "test_value"}, ctx)
        assert write_res == {"value": "test_value", "success": True}

        ctx.set("_node_config", {"mode": "read"})
        read_res = await op.execute({"key": "test_key"}, ctx)
        assert read_res == {"value": "test_value", "success": True}

    @pytest.mark.asyncio
    async def test_read_with_default(self):
        """Test reading missing key returns default and success=False."""
        op = Context_Operator()
        ctx = create_context()
        ctx.set("_node_config", {"mode": "read"})

        result = await op.execute({"key": "nonexistent", "default": "default_val"}, ctx)
        assert result == {"value": "default_val", "success": False}


class TestLog_Node_Operator:
    """Tests for Log_Node_Operator."""

    def test_name(self):
        """Test operator name."""
        op = Log_Node_Operator()
        assert op.name == "builtin.log"

    def test_input_ports(self):
        """Test operator input ports."""
        op = Log_Node_Operator()
        ports = op.get_input_ports()
        assert len(ports) == 2
        port_names = {p.name for p in ports}
        assert "message" in port_names
        assert "data" in port_names

    def test_output_ports(self):
        """Test operator output ports."""
        op = Log_Node_Operator()
        ports = op.get_output_ports()
        assert len(ports) == 2
        port_names = {p.name for p in ports}
        assert "message" in port_names
        assert "data" in port_names

    @pytest.mark.asyncio
    async def test_execute_passthrough(self):
        """Test log operator passes through inputs."""
        op = Log_Node_Operator()
        ctx = create_context()

        result = await op.execute({"message": "test message", "data": {"key": "value"}}, ctx)

        assert result["message"] == "test message"
        assert result["data"] == {"key": "value"}


class TestBuiltinOperatorsRegistry:
    """Tests for built-in operators registry."""

    def test_registry_contains_expected_operators(self):
        """Test registry contains expected operators."""
        expected = ["Trigger", "Storage", "Context", "Script_Node", "Log"]
        for op_type in expected:
            assert op_type in BUILTIN_OPERATORS

    def test_get_builtin_operator(self):
        """Test getting built-in operator."""
        op = get_builtin_operator("Trigger")
        assert op is not None
        assert isinstance(op, TriggerOperator)

    def test_get_builtin_operator_unknown(self):
        """Test getting unknown operator returns None."""
        op = get_builtin_operator("UnknownType")
        assert op is None


class TestScript_Node_Operator:
    """Tests for Script_Node_Operator."""

    def test_name(self):
        """Test operator name."""
        op = Script_Node_Operator()
        assert op.name == "builtin.script_node"

    def test_input_ports(self):
        """Test operator input ports."""
        op = Script_Node_Operator()
        ports = op.get_input_ports()
        assert len(ports) == 1
        port_names = {p.name for p in ports}
        assert "input" in port_names

    @pytest.mark.asyncio
    async def test_execute_empty_script(self):
        """Test executing empty script."""
        op = Script_Node_Operator()
        ctx = create_context()

        result = await op.execute({}, ctx)

        assert result["success"] is False

    @pytest.mark.asyncio
    async def test_execute_simple_script(self):
        """Test executing simple script with default developer trust level."""
        op = Script_Node_Operator()
        ctx = create_context()
        # Script_Node defaults to developer mode
        ctx.set_global("_manifest_autonomy_level", 1)
        ctx.set_global("_node_config", {})

        result = await op.execute({"script": "x = 42"}, ctx)

        assert result["success"] is True


class TestScript_Node_TrustLevel:
    """Tests for Script_Node trust level (defaults to trusted, ignores manifest)."""

    @pytest.mark.asyncio
    async def test_default_is_developer(self):
        """Script_Node defaults to developer mode regardless of manifest."""
        op = Script_Node_Operator()
        ctx = create_context()
        ctx.set_global("_manifest_autonomy_level", 1)  # level_1 should be locked
        ctx.set_global("_node_config", {})

        # But Script_Node defaults to developer, so statement should work
        result = await op.execute({"script": "x = 1"}, ctx)

        assert result["success"] is True

    @pytest.mark.asyncio
    async def test_any_manifest_level_uses_developer(self):
        """Any manifest level should still result in developer mode."""
        op = Script_Node_Operator()
        ctx = create_context()
        ctx.set_global("_manifest_autonomy_level", 0)  # level_0
        ctx.set_global("_node_config", {})

        result = await op.execute({"script": "x = 42"}, ctx)
        assert result["success"] is True

    @pytest.mark.asyncio
    async def test_node_config_overrides_default(self):
        """Node config script_trust_level should override default developer."""
        op = Script_Node_Operator()
        ctx = create_context()
        ctx.set_global("_manifest_autonomy_level", 3)
        ctx.set_global("_node_config", {"script_trust_level": "locked"})

        result = await op.execute({"script": "x = 1"}, ctx)

        # locked should override developer, so statement should fail
        assert result["success"] is False
        assert "expressions" in result.get("error", "").lower()
