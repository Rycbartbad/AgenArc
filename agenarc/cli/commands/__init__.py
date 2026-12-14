"""
Commands package for AgenArc CLI.

Each subcommand has its own module for maintainability.
Shared helpers used across commands are defined here.
All public symbols are re-exported for backward compatibility.
"""

import argparse
import asyncio
import code
import json
import logging
import sys
from pathlib import Path
from typing import Any, Optional

logger = logging.getLogger(__name__)

from agenarc import __version__
from agenarc.engine.executor import ExecutionEngine, ExecutionMode
from agenarc.engine.state import StateManager
from agenarc.operators.builtin import BUILTIN_OPERATORS
from agenarc.plugins.manager import PluginManager
from agenarc.protocol.loader import LoaderError, ProtocolLoader


def _install_bundle_plugins(bundle_path: Path, verbose: bool = False) -> None:
    """
    Install plugins from bundle's assets/plugins/ to global plugins directory.

    Args:
        bundle_path: Path to the agent bundle
        verbose: Print verbose output
    """
    import shutil

    assets_plugins_dir = bundle_path / "assets" / "plugins"
    if not assets_plugins_dir.exists():
        return

    global_plugins_dir = Path("~/.agenarc/plugins").expanduser()
    global_plugins_dir.mkdir(parents=True, exist_ok=True)

    for plugin_dir in assets_plugins_dir.iterdir():
        if not plugin_dir.is_dir():
            continue

        agenarc_json = plugin_dir / "agenarc.json"
        if not agenarc_json.exists():
            continue

        target_dir = global_plugins_dir / plugin_dir.name

        # Check if already installed (skip if same or older)
        if target_dir.exists():
            target_meta = target_dir / "agenarc.json"
            if target_meta.exists():
                try:
                    with open(target_meta, encoding="utf-8") as f:
                        target_version = json.load(f).get("version", "0")
                    with open(agenarc_json, encoding="utf-8") as f:
                        source_version = json.load(f).get("version", "0")
                    if target_version >= source_version:
                        if verbose:
                            print(f"Plugin '{plugin_dir.name}' already installed (v{target_version})")
                        continue
                except Exception as e:
                    logger.warning("Failed to read plugin versions: %s", e)

        # Copy plugin to global directory
        if verbose:
            print(f"Installing plugin '{plugin_dir.name}' to global plugins directory...")

        if target_dir.exists():
            shutil.rmtree(target_dir)
        shutil.copytree(plugin_dir, target_dir)


# Cache for extracted .agrc bundles: bundle_path -> extraction_dir
_agrc_cache: dict[Path, Path] = {}
_agrc_temp_roots: list[Path] = []


def _cleanup_agrc_temps() -> None:
    """Clean up temporary extraction directories on process exit."""
    import shutil

    for d in _agrc_temp_roots:
        if d.exists():
            shutil.rmtree(d, ignore_errors=True)
    _agrc_temp_roots.clear()
    _agrc_cache.clear()


import atexit  # noqa: E402

atexit.register(_cleanup_agrc_temps)


def safe_extract_zip(zip_path: Path, dest_dir: Path) -> None:
    """Safely extract a ZIP archive, blocking Zip Slip path traversal."""
    import zipfile

    dest_resolved = dest_dir.resolve()
    with zipfile.ZipFile(zip_path, "r") as zf:
        for info in zf.infolist():
            member_path = (dest_dir / info.filename).resolve()
            if not member_path.is_relative_to(dest_resolved):
                raise LoaderError(f"Zip Slip path traversal detected: {info.filename}")
        zf.extractall(dest_dir)


def _extract_agrc(agrc_path: Path, verbose: bool = False) -> Path:
    """
    Extract .agrc bundle to a temp directory.

    .agrc is a ZIP-based archive format like JAR.
    Extracted contents are cached for the session.

    Args:
        agrc_path: Path to .agrc file
        verbose: Print verbose output

    Returns:
        Path to extracted bundle directory (path containing flow.json)
    """
    import tempfile

    if agrc_path in _agrc_cache:
        return _agrc_cache[agrc_path]

    if verbose:
        print(f"Extracting {agrc_path}...")

    extract_dir = Path(tempfile.mkdtemp(prefix="agenarc_"))
    _agrc_temp_roots.append(extract_dir)

    safe_extract_zip(agrc_path, extract_dir)

    # Find the directory containing flow.json
    # Handle case where zip contains a subdirectory (e.g., my_agent/flow.json)
    flow_file = extract_dir / "flow.json"
    if flow_file.exists():
        _agrc_cache[agrc_path] = extract_dir
        return extract_dir

    # Look for flow.json in subdirectories
    for item in extract_dir.iterdir():
        if item.is_dir() and (item / "flow.json").exists():
            _agrc_cache[agrc_path] = item
            return item

    # Fallback: return root
    _agrc_cache[agrc_path] = extract_dir
    return extract_dir


def _resolve_bundle_path(file_path: Path) -> Path:
    """
    Resolve a bundle path to the actual protocol file.

    Supports:
    - .agrc ZIP bundles (like JAR)
    - .agrc directory bundles (for development)
    - .json files (direct protocol)

    Args:
        file_path: Input path from user

    Returns:
        Path to the protocol JSON file or extracted bundle directory
    """
    path = Path(file_path)

    # .agrc ZIP file
    if path.suffix == ".agrc" and path.is_file():
        extract_dir = _extract_agrc(path)
        return extract_dir

    # .agrc directory (development mode)
    if path.suffix == ".agrc" and path.is_dir():
        flow_file = path / "flow.json"
        if flow_file.exists():
            return path
        manifest_file = path / "manifest.json"
        if manifest_file.exists():
            return path

    # Regular JSON file
    if path.suffix == ".json":
        return path

    # Fallback: treat as directory bundle (legacy .agrc behavior)
    if path.is_dir():
        flow_file = path / "flow.json"
        if flow_file.exists():
            return path
        manifest_file = path / "manifest.json"
        if manifest_file.exists():
            return path

    return path


def pack_bundle(source_dir: Path, output_path: Path, verbose: bool = False) -> None:
    """
    Pack a directory into a .agrc ZIP bundle.

    Scans for SubGraph nodes in flow.json and embeds referenced child
    bundles into the output bundle's sub/ directory.

    Args:
        source_dir: Source directory to pack
        output_path: Output .agrc file path
        verbose: Print verbose output
    """
    import zipfile

    if verbose:
        print(f"Packing {source_dir} -> {output_path}...")

    output_path = Path(output_path)
    if output_path.suffix != ".agrc":
        output_path = Path(str(output_path) + ".agrc")

    # Find SubGraph bundles to embed
    subgraph_bundles = _find_subgraph_bundles(source_dir, verbose)

    with zipfile.ZipFile(output_path, "w", zipfile.ZIP_DEFLATED) as zf:
        for file_path in source_dir.rglob("*"):
            if file_path.is_file():
                arcname = file_path.relative_to(source_dir)
                zf.write(file_path, arcname)
                if verbose:
                    print(f"  Adding: {arcname}")

        # Embed SubGraph child bundles into sub/ directory
        for child_path, arc_dir in subgraph_bundles:
            for file_path in child_path.rglob("*"):
                if file_path.is_file():
                    sub_arcname = Path(arc_dir) / file_path.relative_to(child_path)
                    zf.write(file_path, sub_arcname)
                    if verbose:
                        print(f"  Adding child bundle: {sub_arcname}")

    if verbose:
        print(f"Bundle created: {output_path}")


def _find_subgraph_bundles(source_dir: Path, verbose: bool = False) -> list[tuple[Path, str]]:
    """
    Find SubGraph bundles referenced in flow.json.

    Scans the source directory's flow.json for SubGraph nodes and
    resolves their bundle references relative to the source directory.

    Args:
        source_dir: Source directory containing flow.json
        verbose: Print verbose output

    Returns:
        List of (child_bundle_path, archive_directory) tuples
    """
    import json

    flow_file = source_dir / "flow.json"
    if not flow_file.exists():
        return []

    with open(flow_file, encoding="utf-8") as f:
        data = json.load(f)

    bundles: list[tuple[Path, str]] = []
    for node in data.get("nodes", []):
        if node.get("type") != "SubGraph":
            continue

        bundle_ref = node.get("config", {}).get("bundle", "")
        if not bundle_ref:
            continue

        # Resolve bundle path relative to source directory
        child_path = source_dir / bundle_ref
        if child_path.exists():
            arc_dir = f"sub/{child_path.name}"
            bundles.append((child_path, arc_dir))
            if verbose:
                print(f"  Found SubGraph: {bundle_ref} -> embedded at {arc_dir}")
        elif verbose:
            print(f"  Warning: SubGraph bundle not found, skipping: {bundle_ref}")

    return bundles


def print_error(message: str) -> None:
    """Print styled error message to stderr."""
    from agenarc.cli.style import print_err

    print_err(message, stream=sys.stderr)


def print_success(message: str) -> None:
    """Print styled success message."""
    from agenarc.cli.style import print_ok

    print_ok(message, stream=sys.stdout)


# --- Import command functions from sub-modules ---

from .info import command_info
from .init import command_init
from .models import command_models
from .new import command_new, create_agrc_template
from .pack import command_pack
from .run import command_run
from .serve import command_serve
from .shell import InteractiveREPL, command_shell
from .validate import command_validate
from .visualize import command_visualize
