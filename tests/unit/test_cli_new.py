"""Unit tests for `agenarc new` one-click .agrc template generator."""

import json
import zipfile

import pytest

from agenarc.cli.__main__ import main
from agenarc.cli.commands.new import command_new, create_agrc_template
from agenarc.protocol.loader import ProtocolLoader


class TestCliNew:
    def test_create_minimal_template_appends_suffix_and_validates(self, tmp_path):
        target = tmp_path / "demo_agent"
        bundle = create_agrc_template(target, template="minimal", description="Demo bot")

        assert bundle == tmp_path / "demo_agent.agrc"
        assert (bundle / "manifest.json").is_file()
        assert (bundle / "flow.json").is_file()
        assert (bundle / "prompts" / "system.pt").is_file()

        manifest = json.loads((bundle / "manifest.json").read_text(encoding="utf-8"))
        assert manifest["name"] == "demo_agent"
        assert manifest["description"] == "Demo bot"

        # Generated flow must pass full protocol validation
        ProtocolLoader(validate=True).load(bundle)

    def test_create_react_template_includes_tools_schema_and_validates(self, tmp_path):
        target = tmp_path / "react_bot.agrc"
        bundle = create_agrc_template(target, template="react")

        assert (bundle / "tools_schema.json").is_file()
        flow = json.loads((bundle / "flow.json").read_text(encoding="utf-8"))
        node_types = {n["type"] for n in flow["nodes"]}
        assert "Tool_Executor" not in node_types
        assert {"LLM_Task", "Router", "Script_Node"}.issubset(node_types)
        ProtocolLoader(validate=True).load(bundle)

    def test_existing_target_requires_force(self, tmp_path):
        target = tmp_path / "dup.agrc"
        create_agrc_template(target)
        with pytest.raises(FileExistsError):
            create_agrc_template(target)
        # Overwriting succeeds with force=True
        create_agrc_template(target, template="react", force=True)
        assert (target / "tools_schema.json").is_file()

    def test_command_new_pack_creates_zip_archive(self, tmp_path):
        target = tmp_path / "packed_bot"
        rc = command_new(target, template="minimal", pack=True)
        assert rc == 0
        archive = tmp_path / "packed_bot.agrc"
        assert archive.is_file()
        with zipfile.ZipFile(archive, "r") as zf:
            names = set(zf.namelist())
        assert "manifest.json" in names
        assert "flow.json" in names

    def test_cli_main_new_and_create_alias(self, tmp_path):
        rc1 = main(["new", str(tmp_path / "a1"), "--template", "minimal"])
        rc2 = main(["create", str(tmp_path / "a2"), "-t", "react"])
        assert rc1 == 0
        assert rc2 == 0
        assert (tmp_path / "a1.agrc" / "flow.json").is_file()
        assert (tmp_path / "a2.agrc" / "tools_schema.json").is_file()
