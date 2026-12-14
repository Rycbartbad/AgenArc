"""
Command: serve — Start agent as a background service with event plugins.
"""

import asyncio
import contextlib
import logging
from pathlib import Path
from typing import Any

from agenarc.engine.executor import ExecutionEngine
from agenarc.plugins.manager import PluginManager
from agenarc.protocol.loader import LoaderError
from agenarc.runtime import AgentRuntime, install_proactor_disconnect_filter

from . import print_error

logger = logging.getLogger(__name__)


async def _start_event_plugins(
    engine: ExecutionEngine,
    plugin_manager: PluginManager,
    selected_plugins: list[str] | None = None,
    plugin_configs: dict[str, dict[str, Any]] | None = None,
    mode: str = "async",
) -> None:
    """Compatibility wrapper delegating event plugin startup to AgentRuntime."""
    runtime = AgentRuntime(source=".", mode=mode)
    runtime.engine = engine
    runtime.plugin_manager = plugin_manager
    runtime.bundle_path = engine.bundle_path
    runtime._initialized = True
    await runtime.start_event_plugins(mode=mode)
    setattr(engine, "_event_trigger_callback", runtime._trigger_callback)  # noqa: B010


def command_serve(file: Path, mode: str = "async", verbose: bool = False) -> int:
    """
    Start agent as a background service with event plugins.

    Plugins are auto-detected from source nodes (Plugin nodes with no incoming edges).

    Args:
        file: Path to agent bundle (.agrc) or protocol (.json)
        mode: Execution mode
        verbose: Verbose output flag

    Returns:
        Exit code
    """
    import signal

    runtime = AgentRuntime(source=file, mode=mode, verbose=verbose)
    if verbose:
        print(f"  Loading agent from {file}...")

    try:
        runtime.prepare_sync()
    except LoaderError as e:
        print_error(f"Failed to load protocol: {e}")
        return 1
    except ValueError as e:
        print_error(f"Invalid protocol: {e}")
        return 1

    # Create event loop and start event plugins
    loop = asyncio.new_event_loop()
    install_proactor_disconnect_filter(loop)
    asyncio.set_event_loop(loop)

    # Set up signal handlers for graceful shutdown
    stop_event = asyncio.Event()
    shutdown_done = asyncio.Event()

    def signal_handler(sig, frame):
        """Handle Ctrl+C by setting stop event."""
        import sys

        stop_event.set()
        loop.call_soon(loop.stop)
        sys.stdout.flush()
        sys.stderr.flush()

    signal.signal(signal.SIGINT, signal_handler)
    signal.signal(signal.SIGTERM, signal_handler)

    async def run_service():
        """Run the service with event plugins."""
        print("[CLI] AgenArc service started.", flush=True)
        await runtime.start_event_plugins(mode=mode)
        await stop_event.wait()
        shutdown_done.set()

    # Track shutdown completion
    shutdown_complete = False

    async def shutdown_with_timeout():
        """Perform shutdown with guaranteed timeout."""
        nonlocal shutdown_complete
        if shutdown_complete:
            return
        shutdown_complete = True
        stop_event.set()
        try:
            await asyncio.wait_for(runtime.close(), timeout=5.0)
        except TimeoutError:
            logger.warning("Timeout shutting down AgenArc runtime")
        except Exception as e:
            logger.warning("Failed to shutdown runtime: %s", e)
        shutdown_done.set()

    try:
        loop.run_until_complete(run_service())
    except (KeyboardInterrupt, RuntimeError):
        if not shutdown_complete:
            loop.run_until_complete(shutdown_with_timeout())
    finally:
        import sys

        sys.stdout.flush()
        sys.stderr.flush()
        if not loop.is_closed():
            pending = asyncio.all_tasks(loop)
            for task in pending:
                task.cancel()
            if pending:
                loop.run_until_complete(asyncio.gather(*pending, return_exceptions=True))
            with contextlib.suppress(Exception):
                loop.run_until_complete(loop.shutdown_asyncgens())
            with contextlib.suppress(Exception):
                loop.run_until_complete(loop.shutdown_default_executor())
            loop.close()

    return 0
