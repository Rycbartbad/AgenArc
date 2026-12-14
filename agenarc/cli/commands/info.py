"""
Command: info - Show agent/protocol information.
"""

import logging
from pathlib import Path

from agenarc.cli.style import bold, dim, node_type_badge, print_header, print_kv, print_section
from agenarc.protocol.loader import LoaderError, ProtocolLoader

from . import _resolve_bundle_path, print_error

logger = logging.getLogger(__name__)


def command_info(file: Path) -> int:
    """Show agent/protocol metadata and graph summary."""
    protocol_path = _resolve_bundle_path(file)

    try:
        loader = ProtocolLoader(validate=False)
        graph = loader.load(protocol_path)

        from agenarc.protocol.manifest import load_manifest

        manifest_name = ""
        manifest_description = ""
        manifest_author = ""
        try:
            manifest = load_manifest(protocol_path if protocol_path.is_dir() else protocol_path.parent)
            manifest_name = manifest.name
            manifest_description = manifest.description
            manifest_author = manifest.author
        except Exception as e:
            logger.warning("Failed to load manifest: %s", e)

        print()
        print_header("Info", subtitle=str(file))
        if manifest_name:
            print_kv("Name", bold(manifest_name))
        print_kv("Version", str(graph.version))
        if manifest_description:
            print_kv("Desc", manifest_description)
        if manifest_author:
            print_kv("Author", manifest_author)
        print_kv("Graph", f"{len(graph.nodes)} nodes, {len(graph.edges)} edges")

        print_section("Nodes", len(graph.nodes))
        id_w = max((len(n.id) for n in graph.nodes), default=12)
        id_w = min(max(id_w, 12), 24)
        for node in graph.nodes:
            badge = node_type_badge(node.type.value, width=16)
            nid = bold(f"{node.id:<{id_w}}")
            lbl = dim(node.label) if node.label and node.label != node.id else ""
            print(f"  {badge}  {nid}  {lbl}".rstrip())

        print_section("Edges", len(graph.edges))
        src_strs = [f"{e.source}.{e.sourcePort}" if e.sourcePort else e.source for e in graph.edges]
        src_w = min(max((len(s) for s in src_strs), default=14), 32)
        for edge, src in zip(graph.edges, src_strs, strict=True):
            tgt = f"{edge.target}.{edge.targetPort}" if edge.targetPort else edge.target
            print(f"  {src:<{src_w}}  {dim('->')}  {tgt}")

        print()
        return 0

    except LoaderError as e:
        print_error(f"Failed to load protocol: {e}")
        return 1
