"""
Command: validate - Validate an agent bundle or protocol file.
"""

from pathlib import Path

from agenarc.cli.style import bold, print_header, print_kv
from agenarc.protocol.loader import LoaderError, ProtocolLoader

from . import _resolve_bundle_path, print_error, print_success


def command_validate(file: Path) -> int:
    """Validate an agent bundle or protocol file."""
    protocol_path = _resolve_bundle_path(file)

    try:
        loader = ProtocolLoader(validate=True)
        graph = loader.load(protocol_path)

        print()
        print_header("Validate", subtitle=str(file))
        print_success(f"Protocol is valid ({bold(str(graph.version))})")
        print_kv("Nodes", str(len(graph.nodes)))
        print_kv("Edges", str(len(graph.edges)))
        print()
        return 0

    except LoaderError as e:
        print_error(f"Validation failed: {e}")
        return 1
