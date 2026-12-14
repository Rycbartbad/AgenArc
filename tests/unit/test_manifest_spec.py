"""Unit tests for the unified manifest.json v1.0 specification (strict alpha contract)."""

import json
import tempfile
from pathlib import Path

from agenarc.cli.commands.new import create_agrc_template
from agenarc.engine.executor import ExecutionEngine
from agenarc.protocol.manifest import (
    MANIFEST_VERSION,
    ManifestError,
    load_manifest,
    manifest_to_dict,
    parse_manifest,
)
from agenarc.protocol.schema import AutonomyLevel


def test_canonical_v1_roundtrip():
    raw = {
        "manifest_version": "1.0",
        "name": "demo_agent",
        "version": "1.2.3",
        "entry": "flow.json",
        "description": "Demo",
        "author": "Tester",
        "permissions": {
            "prompts": "r--",
            "scripts": "rw-",
            "assets": "r--",
            "prompts/custom": "rwx",
        },
        "security": {
            "autonomy_level": "level_2",
            "immutable_paths": ["agrc://prompts/system.pt"],
        },
        "limits": {
            "gas_budget": 2500,
            "max_memory_mb": 256,
        },
        "runtime": {
            "hot_reload": True,
            "large_object_keys": ["big_blob"],
        },
    }
    m = parse_manifest(raw)
    assert m.manifest_version == MANIFEST_VERSION
    assert m.name == "demo_agent"
    assert m.author == "Tester"
    assert m.permissions.to_vfs_permissions() == raw["permissions"]
    assert m.permissions.autonomy_level == AutonomyLevel.LEVEL_2_AUTONOMOUS
    assert m.immutable_paths == ["agrc://prompts/system.pt"]
    assert m.permissions.gas_budget == 2500
    assert m.permissions.max_memory_mb == 256
    assert m.hot_reload is True
    assert m.large_object_keys == ["big_blob"]

    dumped = manifest_to_dict(m)
    assert parse_manifest(dumped).name == "demo_agent"


def test_strict_validation_rejects_bad_rwx_and_invalid_shapes():
    for bad in (
        {"name": "bad_rwx", "permissions": {"prompts": "read"}},
        {"name": "non_path_perm", "permissions": {"prompts": "r--", "autonomy_level": "level_1"}},
        {"name": "bool_perm", "permissions": {"allow_prompt_read": True}},
        {"name": "int_autonomy", "security": {"autonomy_level": 1}},
        {"name": "bad_gas", "limits": {"gas_budget": -5}},
        {"name": "bad_hot_reload", "runtime": {"hot_reload": "yes"}},
    ):
        try:
            parse_manifest(bad)
            raise AssertionError(f"Should reject invalid manifest: {bad}")
        except ManifestError:
            pass


def test_executor_loads_v1_manifest_and_wires_state():
    with tempfile.TemporaryDirectory() as tmp:
        bundle = Path(tmp) / "test.agrc"
        bundle.mkdir()
        (bundle / "manifest.json").write_text(
            json.dumps(
                {
                    "manifest_version": "1.0",
                    "name": "exec_test",
                    "version": "1.0.0",
                    "entry": "flow.json",
                    "permissions": {"prompts": "r--", "scripts": "rw-"},
                    "security": {
                        "autonomy_level": "level_2",
                        "immutable_paths": ["agrc://prompts/system.pt"],
                    },
                    "limits": {"gas_budget": 1500, "max_memory_mb": 64},
                    "runtime": {"hot_reload": True, "large_object_keys": ["huge_doc"]},
                }
            ),
            encoding="utf-8",
        )
        ex = ExecutionEngine()
        ex.load_manifest(bundle)
        assert ex._permissions.autonomy_level == AutonomyLevel.LEVEL_2_AUTONOMOUS
        assert ex._permissions.to_vfs_permissions() == {"prompts": "r--", "scripts": "rw-"}
        assert ex._immutable_paths == ["agrc://prompts/system.pt"]
        assert ex._hot_reload is True
        assert ex._large_object_keys == ["huge_doc"]


def test_all_examples_and_cli_templates_pass_v1():
    repo_root = Path(__file__).resolve().parents[2]
    examples_dir = repo_root / "examples"
    example_manifests = sorted(examples_dir.glob("*.agrc/manifest.json"))
    assert len(example_manifests) >= 3
    for mf in example_manifests:
        m = load_manifest(mf)
        assert m.manifest_version == "1.0"
        assert m.name

    with tempfile.TemporaryDirectory() as tmp:
        for tpl in ("minimal", "react"):
            out = create_agrc_template(Path(tmp) / f"tpl_{tpl}", template=tpl)
            m = load_manifest(out)
            assert m.manifest_version == "1.0"
            assert m.permissions.to_vfs_permissions()["prompts"] == "r--"


if __name__ == "__main__":
    tests = [
        test_canonical_v1_roundtrip,
        test_strict_validation_rejects_bad_rwx_and_invalid_shapes,
        test_executor_loads_v1_manifest_and_wires_state,
        test_all_examples_and_cli_templates_pass_v1,
    ]
    for fn in tests:
        fn()
        print(f"PASS: {fn.__name__}")
    print(f"All {len(tests)} manifest spec tests passed!")
