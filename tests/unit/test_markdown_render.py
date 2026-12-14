"""Unit tests for TUI Markdown rendering and InteractiveREPL /md command."""

from pathlib import Path
from unittest.mock import MagicMock

from agenarc.cli.commands.shell import InteractiveREPL
from agenarc.cli.markdown_render import (
    _render_ansi_fallback,
    extract_display_text,
    render_markdown_to_console,
)


def test_extract_display_text():
    assert extract_display_text("hello **world**") == "hello **world**"
    assert extract_display_text({"llm_1": {"response": {"content": "# Title\n- item"}}}) == "# Title\n- item"
    assert extract_display_text({"result": "ok"}) == "ok"
    assert extract_display_text({"a": 1, "b": 2}) is None


def test_ansi_fallback_and_console_render():
    md = "# Heading\n\n- **bold** and `code`\n\n```python\nx = 1\n```\n\n> quote"
    ansi = _render_ansi_fallback(md)
    assert "Heading" in ansi
    assert "\033[" in ansi
    assert "x = 1" in ansi

    rendered = render_markdown_to_console(md, use_color=False, width=80)
    assert "Heading" in rendered
    assert "x = 1" in rendered


def test_shell_md_toggle_and_print_result(capsys):
    engine = MagicMock()
    repl = InteractiveREPL(engine=engine, protocol_path=Path("flow.json"))
    assert repl.render_markdown is True

    repl._print_result({"llm": {"content": "**Hello**"}}, 0.12)
    out_md = capsys.readouterr().out
    assert "Hello" in out_md

    repl.render_markdown = False
    repl._print_result({"llm": {"content": "**Hello**"}}, 0.12)
    out_raw = capsys.readouterr().out
    assert '"content": "**Hello**"' in out_raw


if __name__ == "__main__":
    for fn in (
        test_extract_display_text,
        test_ansi_fallback_and_console_render,
    ):
        fn()
        print(f"PASS: {fn.__name__}")
    print("All TUI Markdown tests passed!")
