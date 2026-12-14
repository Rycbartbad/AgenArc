"""Unit and graph-execution tests for String_Op_Operator."""

import pytest

from agenarc.engine.executor import ExecutionEngine
from agenarc.engine.state import ExecutionContext, StateManager
from agenarc.operators.registry import get_default_registry
from agenarc.operators.schema_export import export_operator_catalog
from agenarc.operators.string_op import String_Op_Operator
from agenarc.protocol.schema import NodeType


def test_string_op_registered_and_exported():
    assert NodeType.STRING_OP.value == "String_Op"
    reg = get_default_registry()
    assert reg.get("String_Op") is String_Op_Operator

    cat = export_operator_catalog()
    assert "String_Op" in cat["operators"]
    meta = cat["operators"]["String_Op"]
    assert "operation" in meta["configSchema"]
    assert {p["name"] for p in meta["inputs"]} == {"text", "extra"}
    assert {p["name"] for p in meta["outputs"]} == {"result", "matched", "length"}


async def _run_op(cfg, text="", extra=""):
    sm = StateManager(auto_checkpoint=False)
    sm.initialize("exec_str", "g_str")
    ctx = ExecutionContext(sm, "str_1")
    ctx._node_config = cfg
    op = String_Op_Operator()
    return await op.execute({"text": text, "extra": extra}, ctx)


@pytest.mark.asyncio
async def test_string_op_core_operations():
    assert (await _run_op({"operation": "trim"}, "  hello  "))["result"] == "hello"
    assert (await _run_op({"operation": "lower"}, "HeLLo"))["result"] == "hello"
    assert (await _run_op({"operation": "upper"}, "HeLLo"))["result"] == "HELLO"
    assert (await _run_op({"operation": "concat", "prefix": "[", "separator": "-", "suffix": "]"}, "a", "b"))["result"] == "[a-b]"
    assert (await _run_op({"operation": "template", "template": "Hi {text}, {extra}!"}, "Alice", "welcome"))["result"] == "Hi Alice, welcome!"
    assert (await _run_op({"operation": "replace", "pattern": "foo", "replacement": "bar"}, "foo baz foo"))["result"] == "bar baz bar"
    assert (await _run_op({"operation": "replace", "pattern": r"\d+", "replacement": "#", "regex": True}, "a12b34"))["result"] == "a#b#"
    assert (await _run_op({"operation": "regex_extract", "pattern": r"id=(\d+)", "group": 1}, "user id=42 ok")) == {"result": "42", "matched": True, "length": 2}
    assert (await _run_op({"operation": "regex_findall", "pattern": r"\d+"}, "a1 b22 c333"))["result"] == ["1", "22", "333"]
    assert (await _run_op({"operation": "split", "separator": ","}, "a,b,c"))["result"] == ["a", "b", "c"]
    assert (await _run_op({"operation": "join", "separator": " | "}, ["x", "y", "z"]))["result"] == "x | y | z"
    assert (await _run_op({"operation": "slice", "start": 1, "end": 4}, "abcdef"))["result"] == "bcd"
    assert (await _run_op({"operation": "contains", "pattern": "ARC", "ignore_case": True}, "AgenArc"))["matched"] is True
    assert (await _run_op({"operation": "startswith", "pattern": "Agen"}, "AgenArc"))["matched"] is True
    assert (await _run_op({"operation": "endswith", "pattern": "Arc"}, "AgenArc"))["matched"] is True
    assert (await _run_op({"operation": "truncate", "max_length": 8, "suffix": "..."}, "hello world!"))["result"] == "hello..."
    assert (await _run_op({"operation": "json_parse"}, '{"k": 1}'))["result"] == {"k": 1}
    assert '"k": 1' in (await _run_op({"operation": "json_stringify"}, {"k": 1}))["result"]


@pytest.mark.asyncio
async def test_string_op_in_validated_graph():
    proto = {
        "version": "1.0.0",
        "nodes": [
            {"id": "t", "type": "Trigger", "label": "Start"},
            {
                "id": "s1",
                "type": "String_Op",
                "label": "Clean & Format",
                "config": {"operation": "trim"},
            },
            {
                "id": "s2",
                "type": "String_Op",
                "label": "Wrap",
                "config": {"operation": "template", "template": "Result: {text}"},
            },
        ],
        "edges": [
            {"source": "t", "sourcePort": "payload", "target": "s1", "targetPort": "text"},
            {"source": "s1", "sourcePort": "result", "target": "s2", "targetPort": "text"},
        ],
    }
    engine = ExecutionEngine(enable_checkpoint=False)
    engine.register_default_operators()
    engine.load_protocol(proto, validate=True)
    res = await engine.execute({"payload": "  hello agenarc  "})
    assert res.status == "success"
    assert res.node_results["s2"].outputs["result"] == "Result: hello agenarc"
