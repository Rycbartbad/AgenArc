"""Unit tests for Script_Node native entry function and external bundle script support."""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest

from agenarc.engine.state import ExecutionContext, StateManager
from agenarc.operators.builtin import Script_Node_Operator


def _make_context(node_config: dict[str, Any], bundle_path: Path | None = None) -> ExecutionContext:
    ctx = ExecutionContext(StateManager())
    ctx.set("_node_config", node_config)
    if bundle_path is not None:
        ctx.set("_bundle_path", str(bundle_path))
    return ctx


@pytest.mark.asyncio
async def test_entry_function_binds_ports_and_defaults():
    op = Script_Node_Operator()
    script = """
def combine(summary: str, meta: dict, prefix: str = "OK"):
    return {"prefix": prefix, "summary": summary, "count": len(meta.get("items", []))}
"""
    ctx = _make_context({"script": script, "function": "combine", "script_trust_level": "trusted"})
    out = await op.execute({"summary": "hello", "meta": {"items": [1, 2, 3]}}, ctx)
    assert out["success"] is True, out
    assert out["result"] == {"prefix": "OK", "summary": "hello", "count": 3}


@pytest.mark.asyncio
async def test_entry_function_async_and_context_injection():
    op = Script_Node_Operator()
    script = """
async def run_async(payload, context, inputs):
    return {
        "got": payload.get("x"),
        "ctx_val": context.get("k", "fallback"),
        "input_keys": sorted(inputs.keys()),
    }
"""
    ctx = _make_context({"script": script, "function": "run_async", "script_trust_level": "trusted"})
    out = await op.execute({"payload": {"x": 42}}, ctx)
    assert out["success"] is True, out
    assert out["result"] == {"got": 42, "ctx_val": "fallback", "input_keys": ["payload"]}


@pytest.mark.asyncio
async def test_entry_function_var_kwargs():
    op = Script_Node_Operator()
    script = """
def collect(a, **extra):
    return {"a": a, "extra": extra}
"""
    ctx = _make_context({"script": script, "function": "collect", "script_trust_level": "trusted"})
    out = await op.execute({"a": 1, "b": 2, "c": 3}, ctx)
    assert out["success"] is True, out
    assert out["result"] == {"a": 1, "extra": {"b": 2, "c": 3}}


@pytest.mark.asyncio
async def test_entry_function_missing_function_and_missing_arg():
    op = Script_Node_Operator()
    script = "def only_one(req_arg):\n    return req_arg\n"

    ctx_missing_fn = _make_context({"script": script, "function": "does_not_exist", "script_trust_level": "trusted"})
    out1 = await op.execute({}, ctx_missing_fn)
    assert out1["success"] is False
    assert "not found" in (out1["error"] or "")

    ctx_missing_arg = _make_context({"script": script, "function": "only_one", "script_trust_level": "trusted"})
    out2 = await op.execute({}, ctx_missing_arg)
    assert out2["success"] is False
    assert "Missing required argument 'req_arg'" in (out2["error"] or "")


@pytest.mark.asyncio
async def test_entry_function_rejected_in_locked_mode():
    op = Script_Node_Operator()
    ctx = _make_context({"script": "def f(): return 1", "function": "f", "script_trust_level": "locked"})
    out = await op.execute({}, ctx)
    assert out["success"] is False
    assert "locked" in (out["error"] or "") or "trusted" in (out["error"] or "")


@pytest.mark.asyncio
async def test_compact_bundle_external_script_and_entry_functions():
    compact_bundle = Path(__file__).resolve().parents[2] / "examples" / "pi.agrc" / "sub" / "compact.agrc"
    op = Script_Node_Operator()

    ctx_prep = _make_context(
        {
            "script": "scripts/compact_ops.py",
            "function": "prepare_compaction",
            "script_trust_level": "developer",
        },
        bundle_path=compact_bundle,
    )
    prep_out = await op.execute(
        {
            "payload": {
                "old_messages": [{"role": "user", "content": "hi"}],
                "recent_messages": [{"role": "assistant", "content": "latest"}],
                "read_files": ["a.py"],
                "modified_files": ["b.py"],
            }
        },
        ctx_prep,
    )
    assert prep_out["success"] is True, prep_out
    assert prep_out["result"]["read_files"] == ["a.py"]
    assert prep_out["result"]["modified_files"] == ["b.py"]
    assert prep_out["result"]["messages"][0]["role"] == "user"

    ctx_asm = _make_context(
        {
            "script": "agrc://scripts/compact_ops.py",
            "function": "assemble_compaction",
            "script_trust_level": "developer",
        },
        bundle_path=compact_bundle,
    )
    asm_out = await op.execute(
        {"summary": "Short summary.", "meta": prep_out["result"]},
        ctx_asm,
    )
    assert asm_out["success"] is True, asm_out
    assert "Short summary." in asm_out["result"]["summary"]
    assert "<read_files>\na.py\n</read_files>" in asm_out["result"]["summary"]
    assert len(asm_out["result"]["messages"]) == 2


@pytest.mark.asyncio
async def test_external_script_path_traversal_blocked(tmp_path: Path):
    op = Script_Node_Operator()
    ctx = _make_context(
        {
            "script": "agrc://../escape.py",
            "function": "run",
            "script_trust_level": "developer",
        },
        bundle_path=tmp_path,
    )
    out = await op.execute({}, ctx)
    assert out["success"] is False
    assert "escapes bundle root" in (out["error"] or "")
