"""
AgenArc CLI

Target-first command-line interface for AgenArc execution engine.

Usage:
    agenarc <agent.agrc|flow.json> [--tui | --gui | -i <input> | --serve] [options]
    agenarc new <target> [-t minimal|react]
    agenarc validate <agent.agrc|flow.json>
    agenarc info <agent.agrc|flow.json>
    agenarc pack <directory> [output.agrc]
    agenarc init
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

_repo_root = Path(__file__).resolve().parents[2]
if (_repo_root / "agenarc" / "__init__.py").is_file() and str(_repo_root) not in sys.path:
    sys.path.insert(0, str(_repo_root))

from agenarc import __version__  # noqa: E402

# Import all command functions and helpers from the commands package
from agenarc.cli.commands import (  # noqa: E402, F401
    InteractiveREPL,
    _extract_agrc,
    _install_bundle_plugins,
    _resolve_bundle_path,
    command_info,
    command_init,
    command_models,
    command_new,
    command_run,
    command_serve,
    command_shell,
    command_validate,
    command_visualize,
    pack_bundle,
    print_error,
    print_success,
)

_SUBCOMMANDS = frozenset({"new", "create", "validate", "info", "pack", "init", "models"})


def create_agent_parser() -> argparse.ArgumentParser:
    """Create the target-first agent execution parser (`agenarc <agent> [flags]`)."""
    parser = argparse.ArgumentParser(
        prog="agenarc",
        usage="agenarc <agent.agrc|flow.json> [--tui | --gui | -i <input> | --serve] [options]",
        description="Run, chat with, visualize, or serve an AgenArc agent directly.",
    )
    parser.add_argument("file", type=Path, help="Path to agent bundle (.agrc) or protocol (.json)")

    mode_group = parser.add_mutually_exclusive_group()
    mode_group.add_argument(
        "--tui",
        action="store_true",
        help="Start interactive terminal chat (default on TTY)",
    )
    mode_group.add_argument(
        "--gui",
        action="store_true",
        help="Start Web Studio for visual editing and live debugging",
    )
    mode_group.add_argument(
        "--input",
        "-i",
        type=str,
        default=None,
        help="Single-shot execution input (plain text, JSON object string, or @path/to/file)",
    )
    mode_group.add_argument(
        "--serve",
        action="store_true",
        help="Run agent as a background service with event plugins",
    )

    # Shared execution options
    parser.add_argument(
        "--mode",
        "-m",
        choices=["sync", "async", "parallel"],
        default="async",
        help="Graph execution mode (default: async)",
    )
    parser.add_argument("--session", "-s", type=str, default=None, help="Session ID for persistent memory")
    parser.add_argument("--verbose", "-v", action="store_true", help="Verbose diagnostic output")

    # Single-shot (--input) options
    parser.add_argument("--json", dest="as_json", action="store_true", help="Emit machine-readable JSON to stdout")
    parser.add_argument(
        "--dry-run",
        action="store_true",
        help="Read-only empty execution (LLM short-circuits, Storage skips writes)",
    )

    # TUI / output options
    parser.add_argument("--log", "-l", action="store_true", help="Show per-node execution logs in --tui")
    parser.add_argument("--no-md", action="store_true", help="Disable terminal Markdown rendering")

    # GUI (--gui) options
    parser.add_argument(
        "--host",
        "-H",
        default="127.0.0.1",
        help="Host to bind Web Studio when using --gui (default: 127.0.0.1)",
    )
    parser.add_argument(
        "--port",
        "-p",
        type=int,
        default=8765,
        help="Port for Web Studio when using --gui (default: 8765)",
    )
    parser.add_argument(
        "--no-open",
        action="store_true",
        help="Do not auto-open the browser when using --gui",
    )

    return parser


def create_parser() -> argparse.ArgumentParser:
    """Create top-level CLI parser for management commands and help output."""
    epilog = (
        "Agent execution (default):\n"
        "  agenarc <agent.agrc>                    Interactive TUI (or piped single-shot)\n"
        "  agenarc <agent.agrc> --tui              Interactive terminal shell\n"
        "  agenarc <agent.agrc> --gui              Launch Web Studio\n"
        '  agenarc <agent.agrc> -i "Hello"         Single-shot run (text, JSON, or @file)\n'
        "  agenarc <agent.agrc> --serve            Background event-plugin service\n"
        "\n"
        "Run `agenarc <agent.agrc> --help` to see all execution flags."
    )
    parser = argparse.ArgumentParser(
        prog="agenarc",
        usage=(
            "agenarc <agent.agrc|flow.json> [--tui | --gui | -i <input> | --serve] [options]\n"
            "       agenarc <command> [options]"
        ),
        description="Directed-graph Agent Orchestration Engine",
        epilog=epilog,
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    parser.add_argument("--version", action="version", version=f"agenarc {__version__}")

    subparsers = parser.add_subparsers(dest="command", metavar="<command>", help="Management commands")

    # new (alias: create)
    new_parser = subparsers.add_parser(
        "new",
        aliases=["create"],
        help="Generate a ready-to-run .agrc agent template",
    )
    new_parser.add_argument("target", type=Path, help="Target bundle path (e.g. my_agent or my_agent.agrc)")
    new_parser.add_argument(
        "--template",
        "-t",
        choices=["minimal", "react"],
        default="minimal",
        help="Template preset (default: minimal)",
    )
    new_parser.add_argument("--description", "-d", type=str, default=None, help="Agent description")
    new_parser.add_argument("--force", "-f", action="store_true", help="Overwrite if target already exists")
    new_parser.add_argument("--pack", action="store_true", help="Pack the generated template into a .agrc archive")

    # validate
    validate_parser = subparsers.add_parser("validate", help="Validate an agent bundle or protocol")
    validate_parser.add_argument("file", type=Path, help="Path to agent bundle (.agrc) or protocol (.json)")

    # info
    info_parser = subparsers.add_parser("info", help="Show agent/protocol metadata and graph summary")
    info_parser.add_argument("file", type=Path, help="Path to agent bundle (.agrc) or protocol (.json)")

    # pack
    pack_parser = subparsers.add_parser("pack", help="Pack a directory into a .agrc archive")
    pack_parser.add_argument("source", type=Path, help="Source directory to pack")
    pack_parser.add_argument("output", type=Path, nargs="?", help="Output .agrc file path (default: <source>.agrc)")
    pack_parser.add_argument("--verbose", "-v", action="store_true", help="Verbose output")

    # init
    init_parser = subparsers.add_parser("init", help="Interactive configuration wizard")
    init_parser.set_defaults(func=command_init)

    # models
    models_parser = subparsers.add_parser("models", help="List providers and fetch available models")
    models_parser.add_argument("provider", nargs="?", default=None, help="Optional provider name")
    models_parser.add_argument("--json", dest="as_json", action="store_true", help="Emit JSON output")

    return parser


def main(argv: list[str] | None = None) -> int:
    """
    Main CLI entry point.

    Args:
        argv: Command line arguments (defaults to sys.argv[1:])

    Returns:
        Exit code
    """
    args_list = list(sys.argv[1:] if argv is None else argv)

    if not args_list:
        create_parser().print_help()
        return 0

    first = args_list[0]

    # Top-level help/version or known management subcommand
    if first in ("-h", "--help", "--version") or first in _SUBCOMMANDS:
        parser = create_parser()
        args = parser.parse_args(args_list)
        if args.command == "validate":
            return command_validate(file=args.file)
        if args.command == "info":
            return command_info(file=args.file)
        if args.command == "pack":
            output = args.output or Path(str(args.source) + ".agrc")
            pack_bundle(args.source, output, args.verbose)
            return 0
        if args.command == "init":
            return command_init()
        if args.command == "models":
            return command_models(provider=args.provider, as_json=args.as_json)
        if args.command in ("new", "create"):
            return command_new(
                target=args.target,
                template=args.template,
                description=args.description,
                force=args.force,
                pack=args.pack,
            )
        parser.print_help()
        return 0

    # Target-first agent execution: agenarc <agent.agrc> [--tui | --gui | -i <input> | --serve]
    agent_parser = create_agent_parser()
    args = agent_parser.parse_args(args_list)

    if args.gui:
        return command_visualize(
            file=args.file,
            host=args.host,
            port=args.port,
            mode=args.mode,
            verbose=args.verbose,
            open_browser=not args.no_open,
        )

    if args.serve:
        return command_serve(
            file=args.file,
            mode=args.mode,
            verbose=args.verbose,
        )

    if args.input is not None or args.as_json or args.dry_run:
        return command_run(
            file=args.file,
            input_json=args.input,
            mode=args.mode,
            verbose=args.verbose,
            session_id=args.session,
            as_json=args.as_json,
            render_markdown=not args.no_md,
            dry_run=args.dry_run,
        )

    if args.tui:
        return command_shell(
            file=args.file,
            mode=args.mode,
            verbose=args.verbose,
            show_logs=args.log,
            session_id=args.session,
            render_markdown=not args.no_md,
        )

    # Default mode: piped stdin -> single-shot run; interactive TTY -> TUI
    if not sys.stdin.isatty():
        piped = sys.stdin.read().strip()
        return command_run(
            file=args.file,
            input_json=piped or None,
            mode=args.mode,
            verbose=args.verbose,
            session_id=args.session,
            as_json=args.as_json,
            render_markdown=not args.no_md,
            dry_run=args.dry_run,
        )

    return command_shell(
        file=args.file,
        mode=args.mode,
        verbose=args.verbose,
        show_logs=args.log,
        session_id=args.session,
        render_markdown=not args.no_md,
    )


if __name__ == "__main__":
    sys.exit(main())
