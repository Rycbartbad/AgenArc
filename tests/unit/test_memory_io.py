"""Unit & integration tests for Storage and MemoryStore."""

import asyncio
import json
import tempfile
import time
from pathlib import Path

from agenarc.engine.executor import ExecutionEngine
from agenarc.engine.memory_store import MemoryStore
from agenarc.engine.state import ExecutionContext, StateManager
from agenarc.operators.builtin import Storage_Operator


def _make_ctx(root_dir: Path, *, agent_id: str = "demo_agent", session_id: str = "default", node_config: dict | None = None):
    sm = StateManager()
    sm.initialize("exec_1", "graph_1")
    sm.begin_run(session_id=session_id)
    sm._memory_store = MemoryStore(root_dir=root_dir)
    sm.set_global("_agent_id", agent_id)
    ctx = ExecutionContext(sm, "mem_1")
    if node_config is not None:
        sm.set_global("_node_config", node_config)
    return sm, ctx


def test_persistent_roundtrip_across_restarts():
    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp)
        op = Storage_Operator()

        # Run 1: write to disk
        _, ctx1 = _make_ctx(root, agent_id="bot_a", node_config={"mode": "write", "namespace": "prefs"})
        res1 = asyncio.run(op.execute({"key": "theme", "value": "dark"}, ctx1))
        assert res1 == {"value": "dark", "success": True}

        # Run 2: brand new StateManager + MemoryStore instance (simulates process restart)
        _, ctx2 = _make_ctx(root, agent_id="bot_a", node_config={"mode": "read", "namespace": "prefs"})
        res2 = asyncio.run(op.execute({"key": "theme", "default": "light"}, ctx2))
        assert res2 == {"value": "dark", "success": True}

        # Miss returns default and success=False
        res_miss = asyncio.run(op.execute({"key": "missing", "default": "light"}, ctx2))
        assert res_miss == {"value": "light", "success": False}


def test_scope_isolation_agent_session_ephemeral():
    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp)
        op = Storage_Operator()

        # Agent A vs Agent B isolation
        _, ctx_a = _make_ctx(root, agent_id="agent_a", node_config={"mode": "write"})
        asyncio.run(op.execute({"key": "k", "value": "from_a"}, ctx_a))
        _, ctx_b = _make_ctx(root, agent_id="agent_b", node_config={"mode": "read"})
        assert asyncio.run(op.execute({"key": "k"}, ctx_b)) == {"value": None, "success": False}

        # Session scope isolation
        _, ctx_s1 = _make_ctx(root, agent_id="agent_a", session_id="alice", node_config={"mode": "write", "scope": "session"})
        asyncio.run(op.execute({"key": "nick", "value": "Alice"}, ctx_s1))
        _, ctx_s2 = _make_ctx(root, agent_id="agent_a", session_id="bob", node_config={"mode": "read", "scope": "session"})
        assert asyncio.run(op.execute({"key": "nick"}, ctx_s2)) == {"value": None, "success": False}

        # Ephemeral never touches disk
        _, ctx_eph = _make_ctx(root, agent_id="agent_eph", node_config={"mode": "write", "scope": "ephemeral"})
        asyncio.run(op.execute({"key": "tmp", "value": 123}, ctx_eph))
        assert not (root / "agent_eph").exists()


def test_append_merge_list_delete_and_static_key():
    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp)
        op = Storage_Operator()

        # append
        _, ctx_app = _make_ctx(root, node_config={"mode": "append", "key": "notes"})
        assert asyncio.run(op.execute({"value": "first"}, ctx_app)) == {"value": ["first"], "success": True}
        assert asyncio.run(op.execute({"value": "second"}, ctx_app)) == {"value": ["first", "second"], "success": True}

        # merge
        _, ctx_mrg = _make_ctx(root, node_config={"mode": "merge", "key": "profile"})
        assert asyncio.run(op.execute({"value": {"name": "Yanxi"}}, ctx_mrg)) == {"value": {"name": "Yanxi"}, "success": True}
        assert asyncio.run(op.execute({"value": {"lang": "zh"}}, ctx_mrg)) == {"value": {"name": "Yanxi", "lang": "zh"}, "success": True}

        # list with prefix
        _, ctx_lst = _make_ctx(root, node_config={"mode": "list"})
        assert asyncio.run(op.execute({"key": "pro"}, ctx_lst)) == {"value": ["profile"], "success": True}
        assert asyncio.run(op.execute({}, ctx_lst)) == {"value": ["notes", "profile"], "success": True}

        # delete
        _, ctx_del = _make_ctx(root, node_config={"mode": "delete"})
        assert asyncio.run(op.execute({"key": "notes"}, ctx_del)) == {"value": None, "success": True}
        assert asyncio.run(op.execute({"key": "notes"}, ctx_del)) == {"value": None, "success": False}


def test_ttl_expiration():
    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp)
        op = Storage_Operator()

        _, ctx_w = _make_ctx(root, node_config={"mode": "write", "ttl": 0.05})
        asyncio.run(op.execute({"key": "otp", "value": "9999"}, ctx_w))
        time.sleep(0.08)

        _, ctx_r = _make_ctx(root, node_config={"mode": "read"})
        assert asyncio.run(op.execute({"key": "otp", "default": "expired"}, ctx_r)) == {
            "value": "expired",
            "success": False,
        }


def test_transactional_commit_and_rollback(monkeypatch=None):
    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp)
        # 1. Commit on success
        sm_ok, ctx_ok = _make_ctx(root, agent_id="tx_agent", node_config={"mode": "write", "transactional": True})
        op = Storage_Operator()
        asyncio.run(op.execute({"key": "tx_k", "value": "committed"}, ctx_ok))
        # Not yet persisted to a fresh reader before commit
        _, ctx_check1 = _make_ctx(root, agent_id="tx_agent", node_config={"mode": "read"})
        assert asyncio.run(op.execute({"key": "tx_k"}, ctx_check1)) == {"value": None, "success": False}

        sm_ok.commit_transaction()
        _, ctx_check2 = _make_ctx(root, agent_id="tx_agent", node_config={"mode": "read"})
        assert asyncio.run(op.execute({"key": "tx_k"}, ctx_check2)) == {"value": "committed", "success": True}

        # 2. Rollback discards staged mutation
        sm_rb, ctx_rb = _make_ctx(root, agent_id="tx_agent", node_config={"mode": "write", "transactional": True})
        asyncio.run(op.execute({"key": "tx_k", "value": "should_not_persist"}, ctx_rb))
        sm_rb.rollback_transaction()
        _, ctx_check3 = _make_ctx(root, agent_id="tx_agent", node_config={"mode": "read"})
        assert asyncio.run(op.execute({"key": "tx_k"}, ctx_check3)) == {"value": "committed", "success": True}


if __name__ == "__main__":
    for fn in (
        test_persistent_roundtrip_across_restarts,
        test_scope_isolation_agent_session_ephemeral,
        test_append_merge_list_delete_and_static_key,
        test_ttl_expiration,
        test_transactional_commit_and_rollback,
    ):
        fn()
        print(f"PASS: {fn.__name__}")
    print("All Storage tests passed!")
