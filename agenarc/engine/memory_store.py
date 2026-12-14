"""
Persistent Long-Term Memory Store for AgenArc (Storage).

Stores scoped, namespaced KV entries as atomic JSON buckets under:
    <memory_root>/<agent_id>/_shared/<namespace>.json        (scope="agent")
    <memory_root>/<agent_id>/sessions/<session_id>/<ns>.json (scope="session")
    in-memory only                                           (scope="ephemeral")

Default <memory_root>:
    AGENARC_MEMORY_DIR env var > config.yaml ("memory.dir") > ~/.agenarc/memory
"""

from __future__ import annotations

import contextlib
import json
import logging
import os
import re
import shutil
import tempfile
import threading
import time
from pathlib import Path
from typing import Any

logger = logging.getLogger(__name__)

VALID_SCOPES = frozenset({"agent", "session", "ephemeral"})
VALID_MODES = frozenset({"read", "write", "append", "merge", "delete", "list"})
_SAFE_SEG_RE = re.compile(r"[^A-Za-z0-9._-]+")
SESSION_META_FILENAME = "_session.json"


def _sanitize_segment(value: str, fallback: str = "default") -> str:
    cleaned = _SAFE_SEG_RE.sub("_", (value or "").strip()).strip("._")
    return cleaned or fallback


def resolve_memory_root(override: Path | str | None = None) -> Path:
    """Resolve persistent memory root directory."""
    if override is not None:
        return Path(override).expanduser()
    env_dir = os.environ.get("AGENARC_MEMORY_DIR")
    if env_dir:
        return Path(env_dir).expanduser()
    try:
        from agenarc.config import get_config

        cfg_dir = get_config().get("memory.dir")
        if cfg_dir:
            return Path(str(cfg_dir)).expanduser()
    except Exception:
        pass
    return Path.home() / ".agenarc" / "memory"


class MemoryStore:
    """
    Scoped, namespaced, transaction-aware KV store for Storage.
    """

    def __init__(self, root_dir: Path | str | None = None) -> None:
        self._root_dir = Path(root_dir).expanduser() if root_dir is not None else None
        self._lock = threading.Lock()
        self._ephemeral: dict[tuple[str, str, str, str], dict[str, dict[str, Any]]] = {}
        # Staged transactional mutations keyed by bucket_key -> {item_key: entry_or_None}
        self._tx_active: bool = False
        self._tx_pending: dict[tuple[str, str, str, str], dict[str, dict[str, Any] | None]] = {}

    @property
    def root_dir(self) -> Path:
        return resolve_memory_root(self._root_dir)

    def begin_transaction(self) -> None:
        with self._lock:
            self._tx_active = True

    @property
    def in_transaction(self) -> bool:
        return self._tx_active

    def commit_transaction(self) -> None:
        with self._lock:
            if not self._tx_active:
                return
            for bucket_key, ops in self._tx_pending.items():
                bucket = self._load_bucket_locked(bucket_key)
                changed = self._purge_expired(bucket)
                for item_key, entry in ops.items():
                    if entry is None:
                        if item_key in bucket:
                            del bucket[item_key]
                            changed = True
                    else:
                        bucket[item_key] = entry
                        changed = True
                if changed:
                    self._save_bucket_locked(bucket_key, bucket)
            self._tx_pending.clear()
            self._tx_active = False

    def rollback_transaction(self) -> None:
        with self._lock:
            self._tx_pending.clear()
            self._tx_active = False

    def _bucket_key(
        self,
        *,
        scope: str,
        agent_id: str,
        session_id: str,
        namespace: str,
    ) -> tuple[str, str, str, str]:
        sc = scope if scope in VALID_SCOPES else "agent"
        ag = _sanitize_segment(agent_id, "default")
        ss = _sanitize_segment(session_id, "default") if sc == "session" else "_shared"
        ns = _sanitize_segment(namespace, "default")
        return (sc, ag, ss, ns)

    def _bucket_path(self, bucket_key: tuple[str, str, str, str]) -> Path:
        sc, ag, ss, ns = bucket_key
        if sc == "session":
            return self.root_dir / ag / "sessions" / ss / f"{ns}.json"
        return self.root_dir / ag / "_shared" / f"{ns}.json"

    def _load_bucket_locked(self, bucket_key: tuple[str, str, str, str]) -> dict[str, dict[str, Any]]:
        sc = bucket_key[0]
        if sc == "ephemeral":
            return dict(self._ephemeral.get(bucket_key, {}))
        path = self._bucket_path(bucket_key)
        if not path.exists():
            return {}
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
            entries = data.get("entries", {})
            return dict(entries) if isinstance(entries, dict) else {}
        except Exception as exc:
            logger.warning("Failed to read memory bucket %s: %s", path, exc)
            return {}

    def _save_bucket_locked(
        self,
        bucket_key: tuple[str, str, str, str],
        entries: dict[str, dict[str, Any]],
    ) -> None:
        sc = bucket_key[0]
        if sc == "ephemeral":
            self._ephemeral[bucket_key] = dict(entries)
            return
        path = self._bucket_path(bucket_key)
        path.parent.mkdir(parents=True, exist_ok=True)
        payload = json.dumps({"entries": entries}, ensure_ascii=False, indent=2)
        fd, tmp_name = tempfile.mkstemp(prefix=".mem_", suffix=".tmp", dir=str(path.parent))
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as f:
                f.write(payload)
            os.replace(tmp_name, path)
        except Exception:
            with contextlib.suppress(OSError):
                os.unlink(tmp_name)
            raise

    @staticmethod
    def _is_expired(entry: dict[str, Any], now: float) -> bool:
        exp = entry.get("expires_at")
        return exp is not None and now >= float(exp)

    def _purge_expired(self, entries: dict[str, dict[str, Any]]) -> bool:
        now = time.time()
        expired = [k for k, v in entries.items() if isinstance(v, dict) and self._is_expired(v, now)]
        for k in expired:
            del entries[k]
        return bool(expired)

    def _effective_bucket_locked(self, bucket_key: tuple[str, str, str, str]) -> dict[str, dict[str, Any]]:
        bucket = self._load_bucket_locked(bucket_key)
        self._purge_expired(bucket)
        if self._tx_active and bucket_key in self._tx_pending:
            for item_key, entry in self._tx_pending[bucket_key].items():
                if entry is None:
                    bucket.pop(item_key, None)
                else:
                    bucket[item_key] = entry
        return bucket

    def execute(
        self,
        *,
        mode: str,
        key: str | None = None,
        value: Any = None,
        default: Any = None,
        scope: str = "agent",
        namespace: str = "default",
        agent_id: str = "default",
        session_id: str = "default",
        ttl: int | float | None = None,
        transactional: bool = False,
    ) -> tuple[Any, bool]:
        """
        Execute a memory operation and return ``(value, success)``.
        """
        if scope not in VALID_SCOPES:
            raise ValueError(f"Invalid Storage scope {scope!r}; expected one of {sorted(VALID_SCOPES)}")
        if mode not in VALID_MODES:
            raise ValueError(f"Invalid Storage mode {mode!r}; expected one of {sorted(VALID_MODES)}")

        bucket_key = self._bucket_key(
            scope=scope,
            agent_id=agent_id,
            session_id=session_id,
            namespace=namespace,
        )

        with self._lock:
            if transactional and not self._tx_active:
                self._tx_active = True

            if mode == "list":
                prefix = str(key or "")
                bucket = self._effective_bucket_locked(bucket_key)
                keys = sorted(k for k in bucket if k.startswith(prefix))
                return keys, True

            if not key:
                return (default if mode == "read" else None), False

            key_str = str(key)

            if mode == "read":
                bucket = self._load_bucket_locked(bucket_key)
                purged = self._purge_expired(bucket)
                if purged:
                    self._save_bucket_locked(bucket_key, bucket)
                if self._tx_active and bucket_key in self._tx_pending and key_str in self._tx_pending[bucket_key]:
                    pending_entry = self._tx_pending[bucket_key][key_str]
                    if pending_entry is None:
                        return default, False
                    return pending_entry.get("value"), True
                entry = bucket.get(key_str)
                if entry is None:
                    return default, False
                return entry.get("value"), True

            now = time.time()
            expires_at = (now + float(ttl)) if (ttl is not None and float(ttl) > 0) else None

            if mode == "write":
                entry = {"value": value, "expires_at": expires_at, "updated_at": now}
                self._apply_mutation_locked(bucket_key, key_str, entry, transactional=transactional)
                return value, True

            if mode == "append":
                bucket = self._effective_bucket_locked(bucket_key)
                existing = bucket.get(key_str, {}).get("value") if key_str in bucket else None
                if existing is None:
                    new_val: Any = [value]
                elif isinstance(existing, list):
                    new_val = [*existing, value]
                elif isinstance(existing, str) and isinstance(value, str):
                    new_val = existing + value
                else:
                    return None, False
                entry = {"value": new_val, "expires_at": expires_at, "updated_at": now}
                self._apply_mutation_locked(bucket_key, key_str, entry, transactional=transactional)
                return new_val, True

            if mode == "merge":
                if not isinstance(value, dict):
                    return None, False
                bucket = self._effective_bucket_locked(bucket_key)
                existing = bucket.get(key_str, {}).get("value") if key_str in bucket else None
                if existing is None:
                    new_val = dict(value)
                elif isinstance(existing, dict):
                    new_val = {**existing, **value}
                else:
                    return None, False
                entry = {"value": new_val, "expires_at": expires_at, "updated_at": now}
                self._apply_mutation_locked(bucket_key, key_str, entry, transactional=transactional)
                return new_val, True

            if mode == "delete":
                bucket = self._effective_bucket_locked(bucket_key)
                if key_str not in bucket:
                    return None, False
                self._apply_mutation_locked(bucket_key, key_str, None, transactional=transactional)
                return None, True

        return None, False

    def _apply_mutation_locked(
        self,
        bucket_key: tuple[str, str, str, str],
        item_key: str,
        entry: dict[str, Any] | None,
        *,
        transactional: bool,
    ) -> None:
        if transactional or self._tx_active:
            self._tx_pending.setdefault(bucket_key, {})[item_key] = entry
            return
        bucket = self._load_bucket_locked(bucket_key)
        self._purge_expired(bucket)
        if entry is None:
            bucket.pop(item_key, None)
        else:
            bucket[item_key] = entry
        self._save_bucket_locked(bucket_key, bucket)

    def _session_meta_path(self, *, agent_id: str = "default", session_id: str) -> Path:
        ag = _sanitize_segment(agent_id, "default")
        ss = _sanitize_segment(session_id, "default")
        return self.root_dir / ag / "sessions" / ss / SESSION_META_FILENAME

    def save_session_name(
        self,
        *,
        agent_id: str = "default",
        session_id: str,
        session_name: str,
    ) -> Path | None:
        """Persist session_name inside the session_id directory (_session.json)."""
        clean_name = str(session_name or "").strip()
        if not clean_name:
            return None
        ss = _sanitize_segment(session_id, "default")
        path = self._session_meta_path(agent_id=agent_id, session_id=ss)
        now = time.time()
        with self._lock:
            path.parent.mkdir(parents=True, exist_ok=True)
            data: dict[str, Any] = {}
            if path.exists():
                try:
                    existing = json.loads(path.read_text(encoding="utf-8"))
                    if isinstance(existing, dict):
                        data.update(existing)
                except Exception:
                    pass
            data["sessionId"] = ss
            data["sessionName"] = clean_name
            data["updatedAt"] = now
            payload = json.dumps(data, ensure_ascii=False, indent=2)
            fd, tmp_name = tempfile.mkstemp(prefix=".smeta_", suffix=".tmp", dir=str(path.parent))
            try:
                with os.fdopen(fd, "w", encoding="utf-8") as f:
                    f.write(payload)
                os.replace(tmp_name, path)
            except Exception:
                with contextlib.suppress(OSError):
                    os.unlink(tmp_name)
                raise
        return path

    def read_session_name(self, *, agent_id: str = "default", session_id: str) -> str:
        """Read sessionName from the session_id directory (_session.json), if present."""
        path = self._session_meta_path(agent_id=agent_id, session_id=session_id)
        if not path.is_file():
            return ""
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
            if isinstance(data, dict):
                return str(data.get("sessionName") or "").strip()
        except Exception:
            pass
        return ""

    def list_sessions(self, *, agent_id: str = "default") -> list[dict[str, Any]]:
        """Read-only enumeration of persisted session IDs and their metadata (no KV payloads)."""
        ag = _sanitize_segment(agent_id, "default")
        sessions_dir = self.root_dir / ag / "sessions"
        if not sessions_dir.is_dir():
            return []

        results: list[dict[str, Any]] = []
        with self._lock:
            for sdir in sorted(sessions_dir.iterdir()):
                if not sdir.is_dir():
                    continue
                sid = sdir.name
                session_name = ""
                updated_at = 0.0
                with contextlib.suppress(OSError):
                    updated_at = float(sdir.stat().st_mtime)
                meta_path = sdir / SESSION_META_FILENAME
                if meta_path.is_file():
                    try:
                        meta = json.loads(meta_path.read_text(encoding="utf-8"))
                        if isinstance(meta, dict):
                            session_name = str(meta.get("sessionName") or "").strip()
                            u = meta.get("updatedAt")
                            if isinstance(u, (int, float)) and float(u) > updated_at:
                                updated_at = float(u)
                    except Exception:
                        pass
                for jf in sdir.glob("*.json"):
                    try:
                        m = float(jf.stat().st_mtime)
                        if m > updated_at:
                            updated_at = m
                    except OSError:
                        continue
                results.append(
                    {
                        "sessionId": sid,
                        "sessionName": session_name,
                        "updatedAt": updated_at,
                    }
                )
        results.sort(key=lambda item: float(item.get("updatedAt") or 0.0), reverse=True)
        return results

    def delete_session(self, *, agent_id: str = "default", session_id: str) -> bool:
        """Delete a persisted session directory and any ephemeral buckets for session_id."""
        ag = _sanitize_segment(agent_id, "default")
        ss = _sanitize_segment(session_id, "default")
        sdir = self.root_dir / ag / "sessions" / ss
        removed = False
        with self._lock:
            for bkey in [k for k in self._ephemeral if k[1] == ag and k[2] == ss]:
                del self._ephemeral[bkey]
                removed = True
            for bkey in [k for k in self._tx_pending if k[1] == ag and k[2] == ss]:
                del self._tx_pending[bkey]
            if sdir.is_dir():
                shutil.rmtree(sdir)
                removed = True
        return removed
