"""
AgentRuntime Facade & Public SDK Entry Point

Unifies bundle resolution, manifest loading, PluginManager lifecycle,
built-in operator registration, and event-plugin startup across CLI and SDK callers.
"""

import asyncio
import importlib
import importlib.util
import json
import logging
from pathlib import Path
from typing import Any

from agenarc.engine.executor import ExecutionEngine, ExecutionMode, GraphResult
from agenarc.engine.hooks import ExecutionHook
from agenarc.plugins.event_plugin import TriggerCallback
from agenarc.plugins.manager import PluginManager

logger = logging.getLogger(__name__)

BUILTIN_EVENT_PLUGINS: dict[str, str] = {
    "qq": "agenarc.plugins.qq_plugin.plugin.QQ_Event_Plugin",
}


def install_proactor_disconnect_filter(loop: asyncio.AbstractEventLoop) -> Any:
    """
    Suppress benign Windows ProactorEventLoop socket shutdown errors (WinError 10054)
    raised when a remote HTTP/WebSocket peer drops the connection abruptly.

    Returns the previous exception handler so callers can restore it on shutdown.
    """
    prev_handler = loop.get_exception_handler()

    def _filtered_handler(active_loop: asyncio.AbstractEventLoop, context: dict[str, Any]) -> None:
        exc = context.get("exception")
        if isinstance(exc, (ConnectionResetError, ConnectionAbortedError, BrokenPipeError)):
            msg = str(context.get("message", ""))
            handle_repr = repr(context.get("handle", ""))
            if (
                "_ProactorBasePipeTransport" in msg
                or "_call_connection_lost" in msg
                or "_call_connection_lost" in handle_repr
            ):
                logger.debug("Ignored benign peer disconnect on Proactor transport: %s", exc)
                return
        if prev_handler is not None:
            prev_handler(active_loop, context)
        else:
            active_loop.default_exception_handler(context)

    loop.set_exception_handler(_filtered_handler)
    return prev_handler


def parse_execution_mode(mode: str | ExecutionMode) -> ExecutionMode:
    """Normalize string or ExecutionMode into ExecutionMode."""
    if isinstance(mode, ExecutionMode):
        return mode
    return {
        "sync": ExecutionMode.SYNC,
        "async": ExecutionMode.ASYNC,
        "parallel": ExecutionMode.PARALLEL,
    }.get(str(mode).lower(), ExecutionMode.ASYNC)


class AgentRuntime:
    """
    Unified runtime facade for loading, executing, and serving AgenArc agents.

    Usage:
        async with AgentRuntime.open("examples/my_first_agent.agrc") as rt:
            result = await rt.run({"payload": "Hello"})
    """

    def __init__(
        self,
        source: str | Path,
        mode: str | ExecutionMode = ExecutionMode.ASYNC,
        max_parallel: int = 4,
        enable_checkpoint: bool = True,
        checkpoint_dir: Path | None = None,
        initialize_plugins: bool = True,
        verbose: bool = False,
    ) -> None:
        self.source = Path(source)
        self.mode = parse_execution_mode(mode)
        self.max_parallel = max_parallel
        self.enable_checkpoint = enable_checkpoint
        self.checkpoint_dir = checkpoint_dir
        self.initialize_plugins = initialize_plugins
        self.verbose = verbose

        self.protocol_path: Path | None = None
        self.bundle_path: Path | None = None
        self.plugin_manager: PluginManager | None = None
        self.engine: ExecutionEngine | None = None
        self._trigger_callback: Any | None = None
        self._initialized = False

    @classmethod
    def open(
        cls,
        source: str | Path,
        mode: str | ExecutionMode = ExecutionMode.ASYNC,
        max_parallel: int = 4,
        enable_checkpoint: bool = True,
        checkpoint_dir: Path | None = None,
        initialize_plugins: bool = True,
        verbose: bool = False,
    ) -> "AgentRuntime":
        """Create an async context-managed AgentRuntime."""
        return cls(
            source=source,
            mode=mode,
            max_parallel=max_parallel,
            enable_checkpoint=enable_checkpoint,
            checkpoint_dir=checkpoint_dir,
            initialize_plugins=initialize_plugins,
            verbose=verbose,
        )

    async def __aenter__(self) -> "AgentRuntime":
        await self.initialize()
        return self

    async def __aexit__(self, exc_type: Any, exc_val: Any, exc_tb: Any) -> None:
        await self.close()

    def prepare_sync(self) -> ExecutionEngine:
        """Resolve bundle, build engine, register operators, load manifest & protocol."""
        if self.engine is not None:
            return self.engine

        from agenarc.cli.commands import _install_bundle_plugins, _resolve_bundle_path

        protocol_path = _resolve_bundle_path(self.source)
        self.protocol_path = protocol_path

        bundle_path: Path | None = None
        if protocol_path.is_dir():
            bundle_path = protocol_path
            _install_bundle_plugins(bundle_path, self.verbose)
        self.bundle_path = bundle_path

        import agenarc

        package_plugins_dir = str(Path(agenarc.__file__).parent / "plugins")
        global_plugins_dir = str(Path("~/.agenarc/plugins").expanduser())
        self.plugin_manager = PluginManager(
            plugin_dirs=[global_plugins_dir, package_plugins_dir],
            bundle_paths=[bundle_path] if bundle_path else [],
        )

        self.engine = ExecutionEngine(
            plugin_manager=self.plugin_manager,
            max_parallel=self.max_parallel,
            enable_checkpoint=self.enable_checkpoint,
            checkpoint_dir=self.checkpoint_dir,
        )
        self.engine.register_default_operators()

        if bundle_path:
            self.engine.set_bundle_path(bundle_path)
            self.engine.load_manifest(bundle_path)

        self.engine.load_protocol(protocol_path)
        return self.engine

    async def initialize(self) -> ExecutionEngine:
        """Prepare engine and initialize PluginManager inside the active event loop."""
        engine = self.prepare_sync()
        if not self._initialized and self.initialize_plugins and self.plugin_manager is not None:
            await self.plugin_manager.initialize()
            self._initialized = True
        return engine

    def add_hook(self, hook: ExecutionHook) -> None:
        """Attach an ExecutionHook to the underlying engine."""
        if self.engine is None:
            self.prepare_sync()
        assert self.engine is not None
        self.engine.add_hook(hook)

    async def run(
        self,
        initial_inputs: dict[str, Any] | None = None,
        mode: str | ExecutionMode | None = None,
        *,
        session_id: str | None = None,
        dry_run: bool = False,
    ) -> GraphResult:
        """Execute the loaded graph."""
        if self.engine is None:
            await self.initialize()
        assert self.engine is not None
        exec_mode = parse_execution_mode(mode) if mode is not None else self.mode
        kwargs: dict[str, Any] = {"initial_inputs": initial_inputs, "mode": exec_mode}
        if session_id is not None:
            kwargs["session_id"] = session_id
        if dry_run:
            kwargs["dry_run"] = True
        return await self.engine.execute(**kwargs)

    async def start_event_plugins(
        self,
        callback: Any | None = None,
        mode: str | ExecutionMode | None = None,
    ) -> list[str]:
        """Discover and start source EventPlugins declared in the graph."""
        engine = await self.initialize()
        pm = self.plugin_manager
        if pm is None:
            return []

        exec_mode = parse_execution_mode(mode) if mode is not None else self.mode
        trigger_cb = callback
        if trigger_cb is None:
            tc = TriggerCallback(engine, execution_mode=exec_mode)
            tc.start()
            trigger_cb = tc
        self._trigger_callback = trigger_cb

        detected: list[str] = []
        for node in engine.source_nodes:
            if node.type.value == "Plugin":
                cfg = node.config.data if node.config and node.config.data else node.metadata.get("config", {})
                pname = cfg.get("plugin", "")
                if pname and pname not in detected:
                    detected.append(pname)

        started: list[str] = []
        for plugin_name in detected:
            plugin_instance = self._instantiate_event_plugin(plugin_name, pm)
            if plugin_instance is None:
                continue

            plugin_cfg: dict[str, Any] = {}
            try:
                from agenarc.config import get_config

                file_cfg = get_config().get(f"plugins.{plugin_name}", {})
                if file_cfg:
                    plugin_cfg.update(file_cfg)
            except Exception as e:
                logger.warning("Failed to read plugin config for %s: %s", plugin_name, e)

            if hasattr(plugin_instance, "configure"):
                plugin_instance.configure(plugin_cfg)

            pm.register_event_plugin(plugin_name, plugin_instance)
            if await pm.start_event_plugin(plugin_name, trigger_cb):
                started.append(plugin_name)

        return started

    def _instantiate_event_plugin(self, plugin_name: str, pm: PluginManager) -> Any | None:
        """Instantiate an event plugin from built-in registry, PluginManager, or bundle plugins/."""
        if plugin_name in BUILTIN_EVENT_PLUGINS:
            try:
                module_path, class_name = BUILTIN_EVENT_PLUGINS[plugin_name].rsplit(".", 1)
                module = importlib.import_module(module_path)
                return getattr(module, class_name)()
            except Exception as e:
                logger.warning("Failed to load built-in event plugin '%s': %s", plugin_name, e)
                return None

        # Check discovered plugins in PluginManager or bundle plugins/
        candidate_dirs: list[Path] = []
        info = pm._plugins.get(plugin_name)
        if info and info.path:
            p = info.path if info.path.is_dir() else info.path.parent
            candidate_dirs.append(p)
        if self.bundle_path and (self.bundle_path / "plugins").is_dir():
            for subdir in (self.bundle_path / "plugins").iterdir():
                if subdir.is_dir() and subdir not in candidate_dirs:
                    candidate_dirs.append(subdir)

        for plugin_dir in candidate_dirs:
            mp = plugin_dir / "agenarc.json"
            if not mp.exists():
                continue
            try:
                manifest = json.loads(mp.read_text(encoding="utf-8"))
            except Exception:
                continue
            if manifest.get("name") != plugin_name:
                continue
            entry = manifest.get("entry", "plugin.py")
            ops = manifest.get("operators", [])
            entry_path = plugin_dir / entry
            if not ops or not entry_path.exists():
                continue
            first_op = ops[0]
            op_name = first_op if isinstance(first_op, str) else first_op.get("name")
            if not op_name:
                continue
            spec = importlib.util.spec_from_file_location(f"_event_plugin_{plugin_name}", entry_path)
            if spec and spec.loader:
                module = importlib.util.module_from_spec(spec)
                spec.loader.exec_module(module)
                return getattr(module, op_name)()

        logger.warning("Unknown event plugin '%s'", plugin_name)
        return None

    async def close(self) -> None:
        """Shut down event plugins, PluginManager, and engine operators."""
        if self._trigger_callback is not None and hasattr(self._trigger_callback, "stop"):
            self._trigger_callback.stop()
        if self.plugin_manager is not None:
            try:
                await self.plugin_manager.shutdown()
            except Exception as e:
                logger.warning("Error shutting down PluginManager: %s", e)
        if self.engine is not None:
            try:
                await self.engine.close()
            except Exception as e:
                logger.warning("Error closing ExecutionEngine: %s", e)
        self._initialized = False
