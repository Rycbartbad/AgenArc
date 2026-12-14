"""Unit tests for Message_Filter_Operator, flat Context_Operator, and mount views."""

import asyncio

from agenarc.engine.state import ExecutionContext, StateManager
from agenarc.operators.context_io import Context_Operator
from agenarc.operators.message_filter import Message_Filter_Operator
from agenarc.operators.schema_export import export_operator_catalog


def _make_ctx(node_config: dict | None = None, ctx_root: dict | None = None, ctx_mount: tuple[str, ...] = ()):
    sm = StateManager(ctx_root=ctx_root, ctx_mount=ctx_mount)
    sm.initialize("exec_1", "graph_1")
    sm.begin_run()
    if node_config is not None:
        sm.set_global("_node_config", node_config)
    return sm, ExecutionContext(sm, "n1")


def test_context_operator_flat_and_mounted_views():
    op = Context_Operator()
    shared_root: dict = {}

    # Parent graph writes chat_history at root
    sm_parent, ctx_parent = _make_ctx(ctx_root=shared_root)
    sm_parent.set_global("_node_config", {"mode": "write", "key": "chat_history"})
    assert asyncio.run(op.execute({"value": [{"role": "user", "content": "parent hi"}]}, ctx_parent))["success"] is True

    # Auto-mounted SubGraph view at ("research",) writes its own chat_history without colliding
    sm_sub, ctx_sub = _make_ctx(ctx_root=shared_root, ctx_mount=("research",))
    sm_sub.set_global("_node_config", {"mode": "write", "key": "chat_history"})
    assert asyncio.run(op.execute({"value": [{"role": "user", "content": "sub hi"}]}, ctx_sub))["success"] is True

    # Parent still sees its own chat_history AND can inspect sub's mounted chat_history via path!
    sm_parent.set_global("_node_config", {"mode": "read", "key": "chat_history[0].content"})
    assert asyncio.run(op.execute({}, ctx_parent)) == {"value": "parent hi", "success": True}

    sm_parent.set_global("_node_config", {"mode": "read", "key": "research.chat_history[0].content"})
    assert asyncio.run(op.execute({}, ctx_parent)) == {"value": "sub hi", "success": True}


def test_context_operator_modes_and_paths():
    op = Context_Operator()
    sm, ctx = _make_ctx()

    # write nested dict path (auto-creates intermediate dicts)
    sm.set_global("_node_config", {"mode": "write", "key": "user.profile.lang"})
    assert asyncio.run(op.execute({"value": "zh"}, ctx))["success"] is True

    sm.set_global("_node_config", {"mode": "read", "key": "user.profile.lang"})
    assert asyncio.run(op.execute({}, ctx)) == {"value": "zh", "success": True}

    # merge into dict
    sm.set_global("_node_config", {"mode": "merge", "key": "user.profile"})
    res = asyncio.run(op.execute({"value": {"tz": "Asia/Tokyo"}}, ctx))
    assert res == {"value": {"lang": "zh", "tz": "Asia/Tokyo"}, "success": True}

    # append & extend on list
    sm.set_global("_node_config", {"mode": "append", "key": "chat_history"})
    asyncio.run(op.execute({"value": {"role": "user", "content": "hello"}}, ctx))
    sm.set_global("_node_config", {"mode": "extend", "key": "chat_history"})
    asyncio.run(
        op.execute(
            {
                "value": [
                    {"role": "assistant", "content": "world"},
                    {"role": "user", "content": "next"},
                ]
            },
            ctx,
        )
    )

    # negative index + nested key read/write
    sm.set_global("_node_config", {"mode": "read", "key": "chat_history[-1].content"})
    assert asyncio.run(op.execute({}, ctx)) == {"value": "next", "success": True}

    sm.set_global("_node_config", {"mode": "write", "key": "chat_history[-1].content"})
    asyncio.run(op.execute({"value": "updated"}, ctx))
    sm.set_global("_node_config", {"mode": "read", "key": "chat_history[-1].content"})
    assert asyncio.run(op.execute({}, ctx)) == {"value": "updated", "success": True}

    # slice list in-place (keep last 2)
    sm.set_global("_node_config", {"mode": "slice", "key": "chat_history", "start": -2})
    res = asyncio.run(op.execute({}, ctx))
    assert res["success"] is True
    assert len(res["value"]) == 2
    assert res["value"][-1]["content"] == "updated"

    # inc counter
    sm.set_global("_node_config", {"mode": "inc", "key": "turns"})
    assert asyncio.run(op.execute({"value": 1}, ctx)) == {"value": 1, "success": True}
    assert asyncio.run(op.execute({"value": 2}, ctx)) == {"value": 3, "success": True}

    # list keys
    sm.set_global("_node_config", {"mode": "list"})
    listed = asyncio.run(op.execute({}, ctx))
    assert listed["success"] is True
    assert {"user", "chat_history", "turns"}.issubset(set(listed["value"]))

    # delete nested key
    sm.set_global("_node_config", {"mode": "delete", "key": "user.profile.tz"})
    assert asyncio.run(op.execute({}, ctx))["success"] is True
    sm.set_global("_node_config", {"mode": "read", "key": "user.profile.tz"})
    assert asyncio.run(op.execute({"default": "missing"}, ctx)) == {"value": "missing", "success": False}

    # clear all
    sm.set_global("_node_config", {"mode": "clear"})
    assert asyncio.run(op.execute({}, ctx))["success"] is True
    sm.set_global("_node_config", {"mode": "list"})
    assert asyncio.run(op.execute({}, ctx)) == {"value": [], "success": True}


def test_message_filter_before_last_user_preserves_current_turn_and_tools():
    mf = Message_Filter_Operator()
    sm, ctx = _make_ctx(
        node_config={
            "strip_fields": "reasoning_content",
            "truncate_tool_chars": 10,
        },
    )

    history = [
        {"role": "user", "content": "turn 1"},
        {
            "role": "assistant",
            "content": "",
            "reasoning_content": "old thought 1",
            "tool_calls": [{"id": "c1", "type": "function", "function": {"name": "search", "arguments": "{}"}}],
        },
        {"role": "tool", "tool_call_id": "c1", "content": "0123456789ABCDEF"},
        {"role": "assistant", "content": "answer 1", "reasoning_content": "old thought 2"},
        {"role": "user", "content": "turn 2"},
        {
            "role": "assistant",
            "content": "",
            "reasoning_content": "active turn thought",
            "tool_calls": [{"id": "c2", "type": "function", "function": {"name": "calc", "arguments": "{}"}}],
        },
        {"role": "tool", "tool_call_id": "c2", "content": "0123456789ABCDEF"},
    ]

    res = asyncio.run(mf.execute({"messages": history}, ctx))
    out = res["messages"]

    # Pure filter strips reasoning_content, preserves tool_calls, and truncates tool outputs
    assert "reasoning_content" not in out[1]
    assert out[1]["tool_calls"][0]["id"] == "c1"
    assert out[2]["content"] == "0123456789... [truncated]"
    assert "reasoning_content" not in out[3]
    assert "reasoning_content" not in out[5]
    assert out[5]["tool_calls"][0]["id"] == "c2"
    assert out[6]["content"] == "0123456789... [truncated]"
    # Input list is not mutated in place
    assert history[5]["reasoning_content"] == "active turn thought"


def test_message_filter_direct_ctx_write_back_and_keep_last_turns():
    mf = Message_Filter_Operator()
    sm, ctx = _make_ctx(
        node_config={
            "strip_fields": "reasoning_content",
            "keep_last_turns": 1,
        },
    )
    history = [
        {"role": "system", "content": "sys"},
        {"role": "user", "content": "u1"},
        {"role": "assistant", "content": "a1", "reasoning_content": "r1"},
        {"role": "user", "content": "u2"},
        {"role": "assistant", "content": "a2", "reasoning_content": "r2"},
    ]

    res = asyncio.run(mf.execute({"messages": history}, ctx))
    msgs = res["messages"]
    assert [m["role"] for m in msgs] == ["system", "user", "assistant"]
    assert msgs[1]["content"] == "u2"
    assert "reasoning_content" not in msgs[2]


def test_schema_export_flat_context_without_scope():
    cat = export_operator_catalog()
    ops = cat["operators"]
    assert "Storage" in ops
    assert "Context" in ops
    assert "Message_Filter" in ops
    for legacy in ("Memory_I/O", "Context_I/O", "Context_Set", "Context_Get"):
        assert legacy not in ops, f"Legacy operator {legacy} should not exist"
    assert "scope" in ops["Storage"]["configSchema"]
    assert "scope" not in ops["Context"]["configSchema"]
    assert "mode" in ops["Context"]["configSchema"]
    assert "strip_fields" in ops["Message_Filter"]["configSchema"]


if __name__ == "__main__":
    for fn in (
        test_context_operator_flat_and_mounted_views,
        test_context_operator_modes_and_paths,
        test_message_filter_before_last_user_preserves_current_turn_and_tools,
        test_message_filter_direct_ctx_write_back_and_keep_last_turns,
        test_schema_export_flat_context_without_scope,
    ):
        fn()
        print(f"PASS: {fn.__name__}")
    print("All Message_Filter & Flat Context tests passed!")
