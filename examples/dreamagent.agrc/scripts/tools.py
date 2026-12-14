"""Pi core coding tools ported faithfully to AgenArc @tool auto-dispatch."""

from __future__ import annotations

import collections
import difflib
import fnmatch
import json
import os
import re
import shutil
import signal
import subprocess
import threading
from pathlib import Path

DEFAULT_MAX_LINES = 2000
DEFAULT_MAX_BYTES = 50 * 1024
MAX_CAPTURE_BYTES = 1024 * 1024  # Hard 1MB streaming cap per subprocess
MAX_GREP_FILE_BYTES = 2 * 1024 * 1024
GREP_MAX_LINE_LENGTH = 500

# ---------------------------------------------------------------- containment
# Every tool is jailed to one directory; the shell runs inside bubblewrap with
# the surrounding host paths masked and the network namespace removed.
_SANDBOX_ROOT = Path(os.environ.get("DREAM_ROOT") or Path.cwd()).resolve()


def _wsl_path(p: Path) -> str:
    p = Path(p).resolve()
    drive = p.drive.rstrip(":").lower()
    if drive:
        return "/mnt/" + drive + "/" + "/".join(p.parts[1:])
    return p.as_posix()


_WSL_ROOT = _wsl_path(_SANDBOX_ROOT)
_MASKED = [m for m in (os.environ.get("DREAM_MASK") or "").split(";") if m.strip()]


def _sandbox_argv(command: str, work_dir: Path) -> list[str]:
    argv = [
        "wsl", "-e", "bwrap",
        "--unshare-all", "--die-with-parent", "--new-session",
        "--ro-bind", "/", "/",
    ]
    for masked in _MASKED:
        argv += ["--tmpfs", masked.strip()]
    argv += [
        "--bind", _WSL_ROOT, _WSL_ROOT,
        "--chdir", _wsl_path(work_dir),
        "--proc", "/proc", "--dev", "/dev", "--tmpfs", "/tmp",
        "--", "bash", "-lc", command,
    ]
    return argv


def _resolve_path(path: str) -> Path:
    p = Path(path).expanduser()
    full = p.resolve() if p.is_absolute() else (_SANDBOX_ROOT / p).resolve()
    try:
        full.relative_to(_SANDBOX_ROOT)
    except ValueError:
        raise PermissionError("outside the sandbox root: " + str(path))
    return full


def _truncate_head(
    text: str, max_lines: int = DEFAULT_MAX_LINES, max_bytes: int = DEFAULT_MAX_BYTES
) -> tuple[str, bool, int]:
    lines = text.splitlines()
    out: list[str] = []
    total_bytes = 0
    truncated = False
    for line in lines:
        b = len(line.encode("utf-8")) + (1 if out else 0)
        if len(out) >= max_lines or total_bytes + b > max_bytes:
            truncated = True
            break
        out.append(line)
        total_bytes += b
    return "\n".join(out), truncated, len(lines)


def _kill_process_tree(proc: subprocess.Popen) -> None:
    try:
        if os.name == "nt":
            subprocess.run(
                ["taskkill", "/F", "/T", "/PID", str(proc.pid)],
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                timeout=5,
            )
        else:
            os.killpg(os.getpgid(proc.pid), signal.SIGKILL)
    except Exception:
        try:
            proc.kill()
        except Exception:
            pass


def _run_bounded(
    cmd,
    *,
    shell: bool,
    cwd: str | None,
    timeout: int,
    max_capture_bytes: int = MAX_CAPTURE_BYTES,
    combine_stderr: bool = True,
) -> tuple[int, str, bool, int, bool]:
    """Run a subprocess while keeping only a bounded tail in memory; kill entire tree on timeout."""
    popen_kwargs = {
        "shell": shell,
        "cwd": cwd,
        "stdout": subprocess.PIPE,
        "stderr": subprocess.STDOUT if combine_stderr else subprocess.PIPE,
        "text": True,
        "encoding": "utf-8",
        "errors": "replace",
    }
    if os.name != "nt":
        popen_kwargs["start_new_session"] = True
    else:
        popen_kwargs["creationflags"] = getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0)

    proc = subprocess.Popen(cmd, **popen_kwargs)
    ring: collections.deque[str] = collections.deque()
    ring_bytes = 0
    total_lines = 0
    dropped = False

    def _reader() -> None:
        nonlocal ring_bytes, total_lines, dropped
        assert proc.stdout is not None
        try:
            for line in proc.stdout:
                total_lines += 1
                clean = line.rstrip("\r\n")
                if len(clean) > 4000:
                    clean = clean[:4000] + "... [line truncated]"
                b = len(clean.encode("utf-8", errors="ignore")) + 1
                ring.append(clean)
                ring_bytes += b
                while ring_bytes > max_capture_bytes and ring:
                    old = ring.popleft()
                    ring_bytes -= len(old.encode("utf-8", errors="ignore")) + 1
                    dropped = True
        except Exception:
            pass

    t = threading.Thread(target=_reader, daemon=True)
    t.start()
    timed_out = False
    try:
        proc.wait(timeout=max(1, int(timeout)))
    except subprocess.TimeoutExpired:
        timed_out = True
        _kill_process_tree(proc)
        try:
            proc.wait(timeout=3)
        except Exception:
            pass
    t.join(timeout=2)
    return proc.returncode if proc.returncode is not None else -1, "\n".join(ring), dropped, total_lines, timed_out


def _load_gitignore_patterns(root: Path) -> list[str]:
    """Read root .gitignore patterns as a fallback when neither rg nor fd is installed."""
    gi = root / ".gitignore"
    if not gi.is_file():
        return []
    patterns: list[str] = []
    try:
        for raw in gi.read_text(encoding="utf-8", errors="ignore").splitlines():
            line = raw.strip()
            if not line or line.startswith("#") or line.startswith("!"):
                continue
            patterns.append(line.rstrip("/"))
    except OSError:
        return []
    return patterns


def _is_gitignored(rel_posix: str, name: str, patterns: list[str]) -> bool:
    for pat in patterns:
        if "/" in pat:
            clean = pat.lstrip("/")
            if fnmatch.fnmatch(rel_posix, clean) or rel_posix.startswith(clean + "/"):
                return True
        else:
            if fnmatch.fnmatch(name, pat) or fnmatch.fnmatch(rel_posix, pat):
                return True
    return False


@tool
def read(path: str, offset: int = 1, limit: int = 2000) -> str:
    """Read a text file with 1-indexed line offset and limit (max 2000 lines / 50KB)."""
    fp = _resolve_path(path)
    if not fp.exists():
        return f"Error: File not found: {path}"
    if fp.is_dir():
        return f"Error: Path is a directory, use ls instead: {path}"

    start_idx = max(0, int(offset) - 1)
    eff_limit = max(1, min(int(limit), DEFAULT_MAX_LINES))
    out: list[str] = []
    total_bytes = 0
    total_lines = 0
    truncated = False

    try:
        with fp.open("r", encoding="utf-8", errors="replace") as f:
            for idx, raw_line in enumerate(f):
                total_lines = idx + 1
                if idx < start_idx:
                    continue
                if len(out) >= eff_limit or truncated:
                    truncated = True
                    continue
                line = raw_line.rstrip("\r\n")
                b = len(line.encode("utf-8")) + (1 if out else 0)
                if total_bytes + b > DEFAULT_MAX_BYTES:
                    truncated = True
                    continue
                out.append(line)
                total_bytes += b
    except Exception as exc:
        return f"Error reading {path}: {exc}"

    if start_idx >= total_lines and total_lines > 0:
        return f"Error: offset {offset} exceeds file length ({total_lines} lines)."

    content = "\n".join(out)
    end_line = start_idx + len(out)
    if truncated or end_line < total_lines:
        return (
            f"{content}\n\n[Showing lines {start_idx + 1}-{end_line} of {total_lines}. "
            f"Use offset={end_line + 1} to continue.]"
        )
    return content


@tool
def write(path: str, content: str) -> str:
    """Write content to a file, creating parent directories if needed."""
    fp = _resolve_path(path)
    try:
        fp.parent.mkdir(parents=True, exist_ok=True)
        fp.write_text(content, encoding="utf-8")
        return f"Successfully wrote {len(content.encode('utf-8'))} bytes ({len(content.splitlines())} lines) to {path}"
    except Exception as exc:
        return f"Error writing {path}: {exc}"


@tool
def edit(path: str, old_text: str, new_text: str) -> str:
    """Replace an exact unique occurrence of old_text with new_text in a file."""
    fp = _resolve_path(path)
    if not fp.exists():
        return f"Error: File not found: {path}"
    try:
        original = fp.read_text(encoding="utf-8")
    except Exception as exc:
        return f"Error reading {path}: {exc}"

    count = original.count(old_text)
    if count == 0:
        return f"Error: old_text not found in {path}. Re-read the file to match exact whitespace and lines."
    if count > 1:
        return f"Error: Found {count} occurrences of old_text in {path}. Provide more surrounding context so the match is unique."

    updated = original.replace(old_text, new_text, 1)
    fp.write_text(updated, encoding="utf-8")
    diff = "".join(
        difflib.unified_diff(
            original.splitlines(keepends=True),
            updated.splitlines(keepends=True),
            fromfile=f"a/{path}",
            tofile=f"b/{path}",
            n=2,
        )
    )
    diff_text, _, _ = _truncate_head(diff, max_lines=120, max_bytes=16 * 1024)
    return f"Successfully edited {path}\n\n{diff_text}"


@tool
def bash(command: str, timeout: int = 60, cwd: str = "") -> str:
    """Execute a shell command with bounded streaming output and process-tree timeout cleanup."""
    work_dir = _resolve_path(cwd) if cwd else _SANDBOX_ROOT
    if not work_dir.exists():
        return f"Error: Working directory not found: {cwd}"
    try:
        proc = subprocess.run(
            _sandbox_argv(command, work_dir),
            stdin=subprocess.DEVNULL,
            capture_output=True,
            encoding="utf-8",
            errors="replace",
            timeout=max(1, int(timeout)) + 15,
        )
        rc = proc.returncode
        captured = (proc.stdout or "") + (proc.stderr or "")
        dropped = False
        total_lines = len(captured.splitlines())
        lines = captured.splitlines()
        out: list[str] = []
        tb = 0
        trunc = dropped
        for line in reversed(lines):
            b = len(line.encode("utf-8")) + (1 if out else 0)
            if len(out) >= DEFAULT_MAX_LINES or tb + b > DEFAULT_MAX_BYTES:
                trunc = True
                break
            out.append(line)
            tb += b
        out.reverse()
        text = "\n".join(out)
        header = f"[exit_code={rc}]"
        if trunc:
            header += f" [tail truncated from {total_lines} lines]"
        return f"{header}\n{text}" if text else header
    except Exception as exc:
        return f"Error executing command: {exc}"


@tool
def grep(
    pattern: str,
    path: str = ".",
    glob: str = "",
    ignore_case: bool = False,
    literal: bool = False,
    context: int = 0,
    limit: int = 100,
) -> str:
    """Search file contents using ripgrep (respects .gitignore natively; pi grep.ts port)."""
    target = _resolve_path(path)
    if not target.exists():
        return f"Error: Path not found: {path}"
    max_matches = max(1, int(limit))
    ctx_lines = max(0, int(context))

    # Primary path (faithful pi port): rg --json natively respects .gitignore / .ignore
    rg_bin = shutil.which("rg")
    if rg_bin:
        cmd = [rg_bin, "--json", "--line-number", "--color=never", "--hidden"]
        if ignore_case:
            cmd.append("--ignore-case")
        if literal:
            cmd.append("--fixed-strings")
        if glob:
            cmd.extend(["--glob", glob])
        if ctx_lines > 0:
            cmd.extend(["-C", str(ctx_lines)])
        cmd.extend(["--", pattern, str(target)])
        try:
            rc, captured, _, _, timed_out = _run_bounded(
                cmd, shell=False, cwd=None, timeout=30, combine_stderr=False
            )
            if timed_out:
                return "Error: grep timed out after 30s"
            formatted: list[str] = []
            match_count = 0
            limit_reached = False
            for raw_line in captured.splitlines():
                if not raw_line.strip():
                    continue
                try:
                    ev = json.loads(raw_line)
                except json.JSONDecodeError:
                    continue
                ev_type = ev.get("type")
                if ev_type not in ("match", "context"):
                    continue
                data = ev.get("data") or {}
                file_path = (data.get("path") or {}).get("text") or ""
                line_num = data.get("line_number")
                line_text = ((data.get("lines") or {}).get("text") or "").rstrip("\r\n")
                if len(line_text) > GREP_MAX_LINE_LENGTH:
                    line_text = line_text[:GREP_MAX_LINE_LENGTH] + "..."
                try:
                    rel = Path(file_path).resolve().relative_to(target).as_posix() if target.is_dir() else Path(file_path).name
                except Exception:
                    rel = file_path
                if ev_type == "match":
                    if match_count >= max_matches:
                        limit_reached = True
                        break
                    match_count += 1
                    formatted.append(f"{rel}:{line_num}: {line_text}")
                else:
                    formatted.append(f"{rel}-{line_num}- {line_text}")

            if not formatted:
                if rc not in (0, 1):
                    return f"Error: ripgrep exited with code {rc}"
                return "No matches found."
            out, truncated, _ = _truncate_head(
                "\n".join(formatted), max_lines=DEFAULT_MAX_LINES, max_bytes=DEFAULT_MAX_BYTES
            )
            notices: list[str] = []
            if limit_reached:
                notices.append(f"{max_matches} matches limit reached")
            if truncated:
                notices.append("50KB/2000-line output limit reached")
            return out + (f"\n[{'; '.join(notices)}]" if notices else "")
        except Exception:
            pass

    # Fallback when rg is unavailable: respect .gitignore (no hardcoded SKIP_DIRS)
    flags = re.IGNORECASE if ignore_case else 0
    try:
        rx = re.compile(re.escape(pattern) if literal else pattern, flags)
    except re.error as exc:
        return f"Error: Invalid regex: {exc}"

    gi_patterns = _load_gitignore_patterns(target) if target.is_dir() else []
    matches: list[str] = []
    files_to_scan = [target] if target.is_file() else []
    if target.is_dir():
        for root, dirs, files in os.walk(target):
            root_path = Path(root)
            rel_root = root_path.relative_to(target).as_posix()
            kept_dirs: list[str] = []
            for d in sorted(dirs):
                if d == ".git":
                    continue
                rel_d = f"{rel_root}/{d}" if rel_root != "." else d
                if not _is_gitignored(rel_d, d, gi_patterns):
                    kept_dirs.append(d)
            dirs[:] = kept_dirs
            for fn in sorted(files):
                rel_f = f"{rel_root}/{fn}" if rel_root != "." else fn
                if _is_gitignored(rel_f, fn, gi_patterns):
                    continue
                if glob and not (fnmatch.fnmatch(fn, glob) or fnmatch.fnmatch(rel_f, glob)):
                    continue
                files_to_scan.append(root_path / fn)

    for fp in files_to_scan:
        try:
            if fp.stat().st_size > MAX_GREP_FILE_BYTES:
                continue
            raw_bytes = fp.read_bytes()
            if b"\x00" in raw_bytes[:8192]:
                continue
            lines_list = raw_bytes.decode("utf-8", errors="ignore").splitlines()
            rel = fp.relative_to(target).as_posix() if target.is_dir() else fp.name
            for idx, line in enumerate(lines_list):
                if rx.search(line):
                    if ctx_lines > 0:
                        start_c = max(0, idx - ctx_lines)
                        end_c = min(len(lines_list), idx + ctx_lines + 1)
                        for c_idx in range(start_c, end_c):
                            sep = ":" if c_idx == idx else "-"
                            matches.append(f"{rel}{sep}{c_idx + 1}{sep} {lines_list[c_idx][:GREP_MAX_LINE_LENGTH]}")
                    else:
                        matches.append(f"{rel}:{idx + 1}: {line[:GREP_MAX_LINE_LENGTH]}")
                    if len(matches) >= max_matches and ctx_lines == 0:
                        break
        except Exception:
            continue
        if len(matches) >= max_matches and ctx_lines == 0:
            break

    if not matches:
        return "No matches found."
    out, truncated, _ = _truncate_head("\n".join(matches), max_lines=DEFAULT_MAX_LINES, max_bytes=DEFAULT_MAX_BYTES)
    return out + ("\n[Output truncated]" if truncated else "")


@tool
def find(pattern: str, path: str = ".", limit: int = 1000) -> str:
    """Find files matching a glob pattern using fd / rg --files (respects .gitignore natively; pi find.ts port)."""
    target = _resolve_path(path)
    if not target.exists():
        return f"Error: Path not found: {path}"
    max_results = max(1, int(limit))

    # Primary path (faithful pi port): fd natively respects nested .gitignore files
    fd_bin = shutil.which("fd") or shutil.which("fdfind")
    if fd_bin:
        cmd = [
            fd_bin,
            "--glob",
            "--color=never",
            "--hidden",
            "--max-results",
            str(max_results),
            pattern,
            str(target),
        ]
        try:
            _, captured, _, _, timed_out = _run_bounded(
                cmd, shell=False, cwd=None, timeout=30, combine_stderr=False
            )
            if timed_out:
                return "Error: find timed out after 30s"
            results: list[str] = []
            for ln in captured.splitlines():
                ln = ln.strip()
                if not ln:
                    continue
                try:
                    rel = Path(ln).resolve().relative_to(target).as_posix()
                except Exception:
                    rel = ln
                results.append(rel)
            if not results:
                return "No files found matching pattern."
            out, truncated, _ = _truncate_head("\n".join(results), max_lines=max_results, max_bytes=DEFAULT_MAX_BYTES)
            return out + (f"\n[{len(results)} limit reached]" if truncated or len(results) >= max_results else "")
        except Exception:
            pass

    # Secondary native path: rg --files (also respects .gitignore natively)
    rg_bin = shutil.which("rg")
    if rg_bin:
        cmd = [rg_bin, "--files", "--hidden", "--color=never", "--glob", "!.git", "--glob", pattern, str(target)]
        try:
            _, captured, _, _, timed_out = _run_bounded(
                cmd, shell=False, cwd=None, timeout=30, combine_stderr=False
            )
            if not timed_out:
                results = []
                for ln in captured.splitlines():
                    ln = ln.strip()
                    if not ln:
                        continue
                    try:
                        rel = Path(ln).resolve().relative_to(target).as_posix()
                    except Exception:
                        rel = ln
                    results.append(rel)
                    if len(results) >= max_results:
                        break
                if not results:
                    return "No files found matching pattern."
                out, truncated, _ = _truncate_head("\n".join(results), max_lines=max_results, max_bytes=DEFAULT_MAX_BYTES)
                return out + (f"\n[{len(results)} limit reached]" if truncated or len(results) >= max_results else "")
        except Exception:
            pass

    # Pure-Python fallback when neither fd nor rg is installed: respect .gitignore (no hardcoded SKIP_DIRS)
    gi_patterns = _load_gitignore_patterns(target) if target.is_dir() else []
    results = []
    for root, dirs, files in os.walk(target):
        root_path = Path(root)
        rel_root = root_path.relative_to(target).as_posix()
        kept_dirs: list[str] = []
        for d in sorted(dirs):
            if d == ".git":
                continue
            rel_d = f"{rel_root}/{d}" if rel_root != "." else d
            if not _is_gitignored(rel_d, d, gi_patterns):
                kept_dirs.append(d)
        dirs[:] = kept_dirs
        for fn in sorted(files):
            rel = f"{rel_root}/{fn}" if rel_root != "." else fn
            if _is_gitignored(rel, fn, gi_patterns):
                continue
            if fnmatch.fnmatch(rel, pattern) or fnmatch.fnmatch(fn, pattern):
                results.append(rel)
                if len(results) >= max_results:
                    break
        if len(results) >= max_results:
            break
    if not results:
        return "No files found matching pattern."
    out, truncated, _ = _truncate_head("\n".join(results), max_lines=max_results, max_bytes=DEFAULT_MAX_BYTES)
    return out + (f"\n[{len(results)} limit reached]" if truncated or len(results) >= max_results else "")


@tool
def ls(path: str = ".", limit: int = 500) -> str:
    """List directory contents alphabetically (directories end with '/')."""
    target = _resolve_path(path)
    if not target.exists():
        return f"Error: Path not found: {path}"
    if not target.is_dir():
        return f"Error: Not a directory: {path}"
    max_entries = max(1, int(limit))
    entries = sorted(target.iterdir(), key=lambda p: p.name.lower())
    lines = [f"{e.name}/" if e.is_dir() else e.name for e in entries[:max_entries]]
    if not lines:
        return "(empty directory)"
    out, truncated, _ = _truncate_head("\n".join(lines), max_lines=max_entries, max_bytes=DEFAULT_MAX_BYTES)
    return out + (f"\n[Showing {len(lines)} of {len(entries)} entries]" if truncated or len(entries) > max_entries else "")
