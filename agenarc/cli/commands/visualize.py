"""
Command: visualize — Start visualization studio for agent editing and debugging.
"""

import asyncio
import contextlib
import logging
import webbrowser
from pathlib import Path

from agenarc.protocol.loader import LoaderError
from agenarc.runtime import AgentRuntime

from . import print_error

logger = logging.getLogger(__name__)


def command_visualize(
    file: Path, host: str = "127.0.0.1", port: int = 8765, mode: str = "async", verbose: bool = False
) -> int:
    """
    Start visualization studio for agent editing and debugging.

    Args:
        file: Path to agent bundle (.agrc) or protocol (.json)
        host: Host to bind the visualization server
        port: Port for the visualization server
        mode: Execution mode
        verbose: Verbose output flag

    Returns:
        Exit code
    """
    from agenarc.visualization.server import VisualizationServer

    runtime = AgentRuntime(source=file, mode=mode, verbose=verbose)

    print(r"""
    ___                    ___
   /   | ____ ____  ____  /   |  __________
  / /| |/ __ `/ _ \/ __ \/ /| | / ___/ ___/
 / ___ / /_/ /  __/ / / / ___ |/ /  / /__
/_/  |_\__, /\___/_/ /_/_/  |_/_/   \___/
      /____/
""")

    try:
        engine = runtime.prepare_sync()
    except LoaderError as e:
        print_error(f"Failed to load protocol: {e}")
        return 1
    except ValueError as e:
        print_error(f"Invalid protocol: {e}")
        return 1

    assert runtime.protocol_path is not None
    print(f"  Loading {runtime.protocol_path.name}...")

    bundle_path_str = str(runtime.bundle_path) if runtime.bundle_path else None
    server = VisualizationServer(
        engine=engine,
        host=host,
        port=port,
        bundle_path=bundle_path_str,
        protocol_path=str(runtime.protocol_path),
        default_mode=mode,
    )

    url = f"http://{host}:{port}"

    def _open_browser_safe() -> None:
        with contextlib.suppress(Exception):
            webbrowser.open(url)

    async def _run_visualize() -> None:
        # Single event loop for plugin init, server run, and clean shutdown
        try:
            await runtime.initialize()
        except Exception as e:
            logger.warning("Plugin initialization failed: %s", e)
            if verbose:
                print("Warning: Plugin initialization failed, some plugins may not be available")

        print(f"  Studio  ->  {url}")
        print("  Press Ctrl+C to stop.")
        asyncio.get_running_loop().call_later(0.5, _open_browser_safe)
        try:
            await server.start()
        except asyncio.CancelledError:
            logger.debug("Visualization server task cancelled")
        finally:
            await server.stop()
            await runtime.close()

    try:
        asyncio.run(_run_visualize())
    except KeyboardInterrupt:
        logger.debug("Visualization server stopped by user (Ctrl+C)")

    return 0
