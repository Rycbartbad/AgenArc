"""Bundle directory tree and safe file I/O helpers for VisualizationServer."""

import base64
import logging
from pathlib import Path
from typing import Any

logger = logging.getLogger(__name__)

SKIP_DIRS: set[str] = {
    ".venv",
    "__pycache__",
    ".git",
    ".mypy_cache",
    ".pytest_cache",
    ".ruff_cache",
    "node_modules",
    ".idea",
}


def build_bundle_tree(bundle_path: str | None) -> dict[str, Any]:
    """Build recursive file tree of the active bundle directory."""
    if not bundle_path:
        return {"root": None, "tree": []}
    root = Path(bundle_path)
    if not root.is_dir():
        return {"root": str(bundle_path) if bundle_path else None, "tree": []}

    def _walk(dir_path: Path, rel_prefix: str = "") -> list[dict[str, Any]]:
        entries: list[dict[str, Any]] = []
        try:
            items = sorted(dir_path.iterdir(), key=lambda p: (not p.is_dir(), p.name.lower()))
            for item in items:
                if item.name.startswith(".") or item.name in SKIP_DIRS:
                    continue
                rel_path = f"{rel_prefix}/{item.name}" if rel_prefix else item.name
                if item.is_dir():
                    entries.append(
                        {"name": item.name, "type": "dir", "path": rel_path, "children": _walk(item, rel_path)}
                    )
                elif item.is_file():
                    entries.append({"name": item.name, "type": "file", "path": rel_path})
        except (PermissionError, OSError):
            pass
        return entries

    return {"root": root.name, "tree": _walk(root)}


def validate_bundle_path(bundle_path: str | None, rel_path: str) -> Path | None:
    """Validate and resolve a relative path strictly inside bundle_path."""
    if not bundle_path or not rel_path:
        return None
    bundle = Path(bundle_path).resolve()
    target = (bundle / rel_path).resolve()
    try:
        target.relative_to(bundle)
    except ValueError:
        logger.warning("Path traversal attempt: %s", rel_path)
        return None
    return target


def read_bundle_file(bundle_path: str | None, file_path: str) -> dict[str, Any] | None:
    """Read a file safely from the bundle directory."""
    target = validate_bundle_path(bundle_path, file_path)
    if not target or not target.is_file():
        return None
    try:
        content_bytes = target.read_bytes()
        try:
            content = content_bytes.decode("utf-8")
        except UnicodeDecodeError:
            content = base64.b64encode(content_bytes).decode("utf-8")
        return {"path": file_path, "content": content, "size": len(content_bytes)}
    except (PermissionError, OSError) as e:
        logger.warning("Failed to read bundle file %s: %s", file_path, e)
        return None


def save_bundle_file(bundle_path: str | None, file_path: str, content: str) -> bool:
    """Write content atomically to a file inside the bundle directory."""
    target = validate_bundle_path(bundle_path, file_path)
    if not target:
        return False
    try:
        target.parent.mkdir(parents=True, exist_ok=True)
        tmp_path = target.with_suffix(target.suffix + ".tmp")
        tmp_path.write_text(content, encoding="utf-8")
        tmp_path.replace(target)
        return True
    except (PermissionError, OSError) as e:
        logger.warning("Failed to save bundle file %s: %s", file_path, e)
        return False
