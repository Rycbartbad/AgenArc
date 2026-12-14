"""
Command: visualize (alias: studio) — Start Web Studio for agent editing and debugging.
"""

from __future__ import annotations

import asyncio
import contextlib
import json
import logging
import signal
import webbrowser
from pathlib import Path

from agenarc.cli.style import bold, dim, link, print_header, print_kv, print_warn
from agenarc.protocol.loader import LoaderError
from agenarc.runtime import AgentRuntime

from . import print_error

logger = logging.getLogger(__name__)


def command_visualize(
    file: Path,
    host: str = "127.0.0.1",
    port: int = 8765,
    mode: str = "async",
    verbose: bool = False,
    *,
    open_browser: bool = True,
) -> int:
    """
    Start Web Studio for agent editing, visualization, and live debugging.

    Args:
        file: Path to agent bundle (.agrc) or protocol (.json)
        host: Host to bind the server (default: 127.0.0.1)
        port: Port to bind the server (default: 8765)
        mode: Default execution mode (sync | async | parallel)
        verbose: Verbose output flag
        open_browser: Whether to auto-open the system browser (disable with --no-open)

    Returns:
        Exit code (0 for clean shutdown, 1 for error)
    """
    if not (1 <= int(port) <= 65535):
        print_error(f"Invalid port: {port} (must be between 1 and 65535)")
        return 1

    from agenarc.visualization.server import VisualizationServer

    runtime = AgentRuntime(source=file, mode=mode, verbose=verbose)

    try:
        engine = runtime.prepare_sync()
    except LoaderError as e:
        print_error(f"Failed to load protocol: {e}")
        return 1
    except ValueError as e:
        print_error(f"Invalid protocol: {e}")
        return 1

    assert runtime.protocol_path is not None
    bundle_path_str = str(runtime.bundle_path) if runtime.bundle_path else None
    source_archive_str = str(file.resolve()) if (file.is_file() and file.suffix == ".agrc") else None
    server = VisualizationServer(
        engine=engine,
        host=host,
        port=port,
        bundle_path=bundle_path_str,
        protocol_path=str(runtime.protocol_path),
        default_mode=mode,
        source_archive=source_archive_str,
    )

    url = f"http://{host}:{port}"

    def _open_browser_safe() -> None:
        with contextlib.suppress(Exception):
            webbrowser.open(url)

    async def _run_visualize() -> None:
        try:
            await runtime.initialize()
        except Exception as e:
            logger.warning("Plugin initialization failed: %s", e)
            if verbose:
                print_warn(f"Plugin initialization failed: {e}")

        print()
        print_header("Studio")
        agent_display = str(
            file.name if file.is_file() and file.suffix == ".agrc" else (runtime.bundle_path or runtime.protocol_path)
        )
        manifest_obj = getattr(engine, "_manifest", None)
        if manifest_obj is not None:
            m_name = manifest_obj.get("name") if isinstance(manifest_obj, dict) else getattr(manifest_obj, "name", None)
            if isinstance(m_name, str) and m_name.strip():
                agent_display = m_name.strip()
        elif runtime.bundle_path and (Path(runtime.bundle_path) / "manifest.json").is_file():
            try:
                m_data = json.loads((Path(runtime.bundle_path) / "manifest.json").read_text(encoding="utf-8"))
                if isinstance(m_data, dict) and isinstance(m_data.get("name"), str) and m_data["name"].strip():
                    agent_display = m_data["name"].strip()
            except Exception:
                pass
        agent_desc = ""
        if manifest_obj is not None:
            d_val = (
                manifest_obj.get("description")
                if isinstance(manifest_obj, dict)
                else getattr(manifest_obj, "description", None)
            )
            if isinstance(d_val, str) and d_val.strip():
                agent_desc = d_val.strip()
        if not agent_desc and runtime.bundle_path and (Path(runtime.bundle_path) / "manifest.json").is_file():
            try:
                m_data = json.loads((Path(runtime.bundle_path) / "manifest.json").read_text(encoding="utf-8"))
                if isinstance(m_data, dict) and isinstance(m_data.get("description"), str):
                    agent_desc = m_data["description"].strip()
            except Exception:
                pass
        print_kv("Agent", bold(agent_display))
        if agent_desc:
            print_kv("Desc", dim(agent_desc))
        print_kv("Mode", mode)
        print_kv("URL", link(url))
        print(f"  {dim('Press Ctrl+C to stop.')}\n")
        loop = asyncio.get_running_loop()
        stop_event = asyncio.Event()
        browser_handle = loop.call_later(0.5, _open_browser_safe) if open_browser else None

        prev_sigint = signal.getsignal(signal.SIGINT)

        def _on_sigint(_signum: int, _frame: object) -> None:
            if not loop.is_closed():
                loop.call_soon_threadsafe(stop_event.set)

        with contextlib.suppress(ValueError, OSError):
            signal.signal(signal.SIGINT, _on_sigint)

        server_task = asyncio.create_task(server.start(), name="agenarc-studio-server")
        stop_task = asyncio.create_task(stop_event.wait(), name="agenarc-studio-stop")
        try:
            done, _ = await asyncio.wait(
                {server_task, stop_task},
                return_when=asyncio.FIRST_COMPLETED,
            )
            if server_task in done and not server_task.cancelled():
                exc = server_task.exception()
                if exc is not None:
                    raise exc
        except asyncio.CancelledError:
            logger.debug("Visualization server task cancelled")
        finally:
            with contextlib.suppress(ValueError, OSError):
                signal.signal(signal.SIGINT, prev_sigint)
            if browser_handle is not None:
                browser_handle.cancel()
            if not stop_task.done():
                stop_task.cancel()
                with contextlib.suppress(asyncio.CancelledError):
                    await stop_task
            await server.stop()
            if not server_task.done():
                server_task.cancel()
                with contextlib.suppress(asyncio.CancelledError, Exception):
                    await server_task
            await runtime.close()

    try:
        asyncio.run(_run_visualize())
    except KeyboardInterrupt:
        logger.debug("Visualization server stopped by user (Ctrl+C)")
    except OSError as e:
        print_error(f"Failed to bind {host}:{port}: {e}")
        return 1

    return 0
