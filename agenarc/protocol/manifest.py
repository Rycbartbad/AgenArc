"""
Unified manifest.json v1.0 parser, validator, and serializer.

Canonical v1.0 schema:
{
  "manifest_version": "1.0",
  "name": "my_agent",
  "version": "1.0.0",
  "entry": "flow.json",
  "description": "",
  "author": "",
  "permissions": {
    "prompts": "r--",
    "scripts": "r--",
    "assets": "r--"
  },
  "security": {
    "autonomy_level": "level_1",
    "immutable_paths": []
  },
  "limits": {
    "gas_budget": 1000,
    "max_memory_mb": 128
  },
  "runtime": {
    "hot_reload": false,
    "large_object_keys": []
  }
}
"""

from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Any

from agenarc.protocol.schema import AutonomyLevel, Manifest, Permissions

MANIFEST_VERSION = "1.0"
VALID_RWX_RE = re.compile(r"^[r-][w-][x-]$")


class ManifestError(ValueError):
    """Raised when manifest.json fails v1.0 schema validation."""


def _parse_autonomy_level(raw: Any) -> AutonomyLevel:
    if isinstance(raw, AutonomyLevel):
        return raw
    if isinstance(raw, str):
        try:
            return AutonomyLevel(raw)
        except ValueError as exc:
            valid = ", ".join(lv.value for lv in AutonomyLevel)
            raise ManifestError(f"Invalid security.autonomy_level {raw!r}; expected one of: {valid}") from exc
    raise ManifestError(f"security.autonomy_level must be a string ('level_0'..'level_3'), got {type(raw).__name__}")


def _parse_positive_int(raw: Any, field_name: str, default: int) -> int:
    if raw is None:
        return default
    if isinstance(raw, bool) or not isinstance(raw, int) or raw <= 0:
        raise ManifestError(f"{field_name} must be a positive integer, got {raw!r}")
    return raw


def parse_manifest(data: dict[str, Any]) -> Manifest:
    """
    Parse and strictly validate a manifest.json dictionary into a ``Manifest`` instance.

    Raises:
        ManifestError: If structure, types, or permission strings are invalid.
    """
    if not isinstance(data, dict):
        raise ManifestError("manifest.json root must be a JSON object")

    manifest_version = str(data.get("manifest_version", MANIFEST_VERSION))
    name = str(data.get("name", "") or "")
    version = str(data.get("version", "1.0.0") or "1.0.0")
    entry = str(data.get("entry", "flow.json") or "flow.json")
    description = str(data.get("description", "") or "")
    author = str(data.get("author", "") or "")

    # 1. permissions: pure VFS path -> rwx map
    raw_perms = data.get("permissions")
    if raw_perms is None:
        raw_perms = {}
    elif not isinstance(raw_perms, dict):
        raise ManifestError("permissions must be a JSON object")

    vfs_perms: dict[str, str] = {}
    for key, val in raw_perms.items():
        if not isinstance(val, str) or not VALID_RWX_RE.match(val):
            raise ManifestError(
                f"permissions[{key!r}] must be a 3-char rwx string like 'r--', 'rw-', 'rwx', or '---'; got {val!r}"
            )
        vfs_perms[str(key)] = val

    # 2. security: autonomy_level & immutable_paths
    raw_security = data.get("security")
    if raw_security is None:
        raw_security = {}
    elif not isinstance(raw_security, dict):
        raise ManifestError("security must be a JSON object")

    autonomy_level = _parse_autonomy_level(raw_security.get("autonomy_level", AutonomyLevel.LEVEL_1_SUPERVISED))

    raw_immutable = raw_security.get("immutable_paths", [])
    if not isinstance(raw_immutable, list):
        raise ManifestError("security.immutable_paths must be a list of agrc:// paths")
    immutable_paths = [str(p) for p in raw_immutable]

    # 3. limits: gas_budget & max_memory_mb
    raw_limits = data.get("limits")
    if raw_limits is None:
        raw_limits = {}
    elif not isinstance(raw_limits, dict):
        raise ManifestError("limits must be a JSON object")

    gas_budget = _parse_positive_int(raw_limits.get("gas_budget"), "limits.gas_budget", 1000)
    max_memory_mb = _parse_positive_int(raw_limits.get("max_memory_mb"), "limits.max_memory_mb", 128)

    # 4. runtime: hot_reload & large_object_keys
    raw_runtime = data.get("runtime")
    if raw_runtime is None:
        raw_runtime = {}
    elif not isinstance(raw_runtime, dict):
        raise ManifestError("runtime must be a JSON object")

    raw_hot_reload = raw_runtime.get("hot_reload", False)
    if not isinstance(raw_hot_reload, bool):
        raise ManifestError(f"runtime.hot_reload must be a boolean, got {raw_hot_reload!r}")
    hot_reload = raw_hot_reload

    raw_large = raw_runtime.get("large_object_keys", [])
    if not isinstance(raw_large, list):
        raise ManifestError("runtime.large_object_keys must be a list of strings")
    large_object_keys = [str(k) for k in raw_large]

    permissions = Permissions(
        autonomy_level=autonomy_level,
        gas_budget=gas_budget,
        max_memory_mb=max_memory_mb,
        vfs_permissions=vfs_perms,
    )

    return Manifest(
        manifest_version=manifest_version,
        name=name,
        version=version,
        entry=entry,
        description=description,
        author=author,
        permissions=permissions,
        immutable_paths=immutable_paths,
        hot_reload=hot_reload,
        large_object_keys=large_object_keys,
    )


def load_manifest(manifest_path: Path | str) -> Manifest:
    """
    Load and validate ``manifest.json`` from a file path or ``.agrc`` bundle directory.

    Returns a default ``Manifest()`` if ``manifest.json`` does not exist.
    """
    path = Path(manifest_path)
    manifest_file = path / "manifest.json" if path.is_dir() else path
    if not manifest_file.exists():
        return Manifest()

    try:
        with open(manifest_file, encoding="utf-8") as f:
            data = json.load(f)
    except json.JSONDecodeError as exc:
        raise ManifestError(f"Invalid JSON in {manifest_file}: {exc}") from exc

    return parse_manifest(data)


def manifest_to_dict(manifest: Manifest) -> dict[str, Any]:
    """Serialize a ``Manifest`` instance into the canonical v1.0 JSON structure."""
    result: dict[str, Any] = {
        "manifest_version": manifest.manifest_version or MANIFEST_VERSION,
        "name": manifest.name,
        "version": manifest.version,
        "entry": manifest.entry,
    }
    if manifest.description:
        result["description"] = manifest.description
    if manifest.author:
        result["author"] = manifest.author

    result["permissions"] = manifest.permissions.to_vfs_permissions()
    security: dict[str, Any] = {
        "autonomy_level": manifest.permissions.autonomy_level.value,
    }
    if manifest.immutable_paths:
        security["immutable_paths"] = list(manifest.immutable_paths)
    result["security"] = security

    result["limits"] = {
        "gas_budget": manifest.permissions.gas_budget,
        "max_memory_mb": manifest.permissions.max_memory_mb,
    }

    runtime: dict[str, Any] = {
        "hot_reload": manifest.hot_reload,
    }
    if manifest.large_object_keys:
        runtime["large_object_keys"] = list(manifest.large_object_keys)
    result["runtime"] = runtime
    return result
