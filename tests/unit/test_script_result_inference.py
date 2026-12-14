"""Unit tests for static Script_Node result dictionary key inference."""

from pathlib import Path

from agenarc.operators.builtin import infer_script_result_keys
from agenarc.protocol.schema import Node, NodeConfig, NodeType
from agenarc.visualization.graph_api import node_to_dict


class _DummyEngine:
    graph = None
    plugin_manager = None

    def get_operator(self, node):
        return None


def test_infer_dict_literal_expression():
    assert infer_script_result_keys('{"a": 1, "b": "two"}') == ["a", "b"]
    assert infer_script_result_keys("dict(foo=1, bar=2)") == ["foo", "bar"]


def test_infer_statement_result_and_underscore_precedence():
    script = """
result = {"old": 1}
_result = {"need_compact": "yes", "messages": [], "compact_payload": {}}
"""
    assert infer_script_result_keys(script) == ["need_compact", "messages", "compact_payload"]

    non_dict_override = """
result = {"a": 1}
_result = "plain string"
"""
    assert infer_script_result_keys(non_dict_override) == []


def test_infer_variable_indirection_and_mutations():
    script = """
out = {"status": "ok"}
out["count"] = 3
out.update({"extra": True}, note="hi")
out.setdefault("fallback", 0)
result = out
"""
    assert infer_script_result_keys(script) == ["status", "count", "extra", "note", "fallback"]


def test_infer_conditional_branches_union():
    script = """
if True:
    _result = {"need_compact": "yes", "messages": [], "compact_payload": {"a": 1}}
else:
    _result = {"need_compact": "no", "messages": [], "extra_flag": False}
"""
    assert infer_script_result_keys(script) == ["need_compact", "messages", "compact_payload", "extra_flag"]


def test_infer_non_dict_and_tool_dispatch_return_empty():
    assert infer_script_result_keys("") == []
    assert infer_script_result_keys("1 + 2") == []
    assert infer_script_result_keys('result = "hello"') == []
    assert infer_script_result_keys("_result = [1, 2, 3]") == []
    tool_script = """
@tool
def read(path: str) -> str:
    return path
"""
    assert infer_script_result_keys(tool_script) == []


def test_node_to_dict_infers_inline_and_agrc_script(tmp_path: Path):
    scripts_dir = tmp_path / "scripts"
    scripts_dir.mkdir()
    (scripts_dir / "guard.py").write_text(
        '_result = {"need_compact": "no", "messages": []}\n', encoding="utf-8"
    )
    (scripts_dir / "tools.py").write_text(
        "@tool\ndef ls(path: str = '.') -> str:\n    return path\n", encoding="utf-8"
    )

    eng = _DummyEngine()
    guard_node = Node(
        id="guard",
        type=NodeType.SCRIPT_NODE,
        label="Guard",
        config=NodeConfig(data={"script": "agrc://scripts/guard.py"}),
    )
    tools_node = Node(
        id="tools",
        type=NodeType.SCRIPT_NODE,
        label="Tools",
        config=NodeConfig(data={"script": "agrc://scripts/tools.py"}),
    )
    inline_node = Node(
        id="inline",
        type=NodeType.SCRIPT_NODE,
        label="Inline",
        config=NodeConfig(data={"script": 'result = {"x": 1, "y": 2}'}),
    )

    assert node_to_dict(eng, guard_node, bundle_path=str(tmp_path))["inferredResultKeys"] == [
        "need_compact",
        "messages",
    ]
    assert node_to_dict(eng, tools_node, bundle_path=str(tmp_path))["inferredResultKeys"] == []
    assert node_to_dict(eng, inline_node, bundle_path=str(tmp_path))["inferredResultKeys"] == ["x", "y"]
