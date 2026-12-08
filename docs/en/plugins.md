**English** | [简体中文](../zh/plugins.md)

# AgenArc Plugin System

Custom operator plugin system for extending AgenArc capabilities.

## Overview

AgenArc supports three plugin loader types:

| Type | Loader | Description |
|------|--------|-------------|
| **Python** | `PythonPluginLoader` | Pure Python operators implementing `IOperator` |
| **C++** | `CppPluginLoader` | Compiled shared libraries (`.so` / `.dll` / `.dylib`) loaded via `ctypes` |
| **External** | `ExternalPluginLoader` | Subprocess (`stdio` JSON-RPC 2.0) or HTTP REST services |

## Quick Start

### Python Plugin

Create a plugin directory:

```text
my_plugin/
├── agenarc.json    # Plugin manifest
└── plugin.py       # Operator implementation
```

**`agenarc.json`:**

Declare the plugin name, entry file, and operators. Input/output port declarations allow the Web Studio to render typed node ports automatically:

```json
{
  "name": "my_plugin",
  "version": "1.0.0",
  "entry": "plugin.py",
  "operators": [
    {
      "name": "MyOperator",
      "inputs": [
        {"name": "input", "type": "string", "description": "Input text"}
      ],
      "outputs": [
        {"name": "output", "type": "string", "description": "Processed text"}
      ]
    }
  ]
}
```

> Port declarations are optional. If an operator has no custom ports, you may omit `inputs`/`outputs` or use the shorthand `"operators": ["MyOperator"]`.

**`plugin.py`:**

```python
from typing import Any
from agenarc.operators.operator import IOperator
from agenarc.protocol.schema import Port


class MyOperator(IOperator):
    @property
    def name(self) -> str:
        return "my_plugin.my_operator"

    def get_input_ports(self) -> list[Port]:
        return [Port(name="input", type="string", description="Input text")]

    def get_output_ports(self) -> list[Port]:
        return [Port(name="output", type="string", description="Processed text")]

    async def execute(self, inputs: dict[str, Any], context: Any) -> dict[str, Any]:
        text = inputs.get("input", "")
        return {"output": str(text).upper()}
```

### C++ Plugin

Create a plugin directory:

```text
my_cpp_plugin/
├── agenarc.json      # Plugin manifest
└── libmy_plugin.so   # Compiled shared library (.dll on Windows, .dylib on macOS)
```

**`agenarc.json`:**

```json
{
  "name": "my_cpp_plugin",
  "version": "1.0.0",
  "loader": "cpp",
  "library": "libmy_plugin.so",
  "symbols": ["my_operator"]
}
```

**C++ Implementation:**

Export `create_<symbol>`, `destroy_<symbol>`, and `<symbol>_execute(void* op, const char* json_inputs)` (returning a JSON string) using C ABI:

```cpp
extern "C" {

void* create_my_operator() {
    return new int(42);
}

void destroy_my_operator(void* op) {
    delete static_cast<int*>(op);
}

const char* my_operator_execute(void* op, const char* json_inputs) {
    return "{\"result\": \"ok\"}";
}

}
```

### External Plugin (stdio / HTTP)

Create a plugin directory:

```text
my_http_plugin/
├── agenarc.json    # Plugin manifest
```

**`agenarc.json` (HTTP):**

```json
{
  "name": "my_http_plugin",
  "version": "1.0.0",
  "loader": "external",
  "config": {
    "protocol": "http",
    "url": "http://localhost:8080"
  }
}
```

An HTTP external plugin must implement:

| Endpoint | Method | Description |
|----------|--------|-------------|
| `/health` | `GET` | Health check (returns HTTP 200) |
| `/operators` | `GET` | Return `{"operators": ["op1", ...]}` |
| `/operators/{name}/{method}` | `POST` | Invoke an operator method (`execute` / `validate`) |

**`agenarc.json` (stdio JSON-RPC 2.0):**

```json
{
  "name": "my_stdio_plugin",
  "version": "1.0.0",
  "loader": "external",
  "config": {
    "protocol": "stdio",
    "command": ["python", "worker.py"]
  }
}
```

## Plugin Discovery & Bundling

Discover plugins programmatically via `PluginManager`:

```python
from agenarc.plugins.manager import PluginManager

manager = PluginManager(plugin_dirs=["~/.agenarc/plugins"])
await manager.initialize()
```

### Embedded Plugins (Distributed inside `.agrc` Bundles)

Plugins can be bundled directly inside an `.agrc` archive:

```text
my_agent.agrc/
├── manifest.json
├── flow.json
├── plugins/              # Embedded Python plugins (auto-discovered)
│   └── my_embedded_plugin/
│       ├── agenarc.json
│       └── plugin.py
└── assets/
    └── plugins/          # C++ / External plugins (auto-installed globally on run)
        └── my_cpp_plugin/
            ├── agenarc.json
            └── libmy_plugin.so
```

| Location | Type | Loading Behavior |
| :--- | :--- | :--- |
| `<bundle>/plugins/` | Python | Auto-discovered directly from bundle |
| `<bundle>/assets/plugins/` | C++ / External | Copied to `~/.agenarc/plugins/` on load |

## Hot Reload

`HotPluginLoader` watches plugin directories and reloads modified plugins automatically:

- **Atomic Swap**: Loads new operators first and swaps atomically; rolls back to previous operators on load failure
- **Debounced**: Default 500ms debounce window to avoid thrashing during multi-file edits
- **Clean Unload**: Releases previous modules, shared libraries, and child subprocesses on reload/shutdown

## External JSON-RPC 2.0 Wire Protocol

```json
// Request
{
  "jsonrpc": "2.0",
  "method": "my_operator.execute",
  "params": {"inputs": {"input": "hello"}, "context": {}},
  "id": 1
}

// Response
{
  "jsonrpc": "2.0",
  "result": {"output": "HELLO"},
  "id": 1
}
```

## Operator Interface (`IOperator`)

All operators implement `IOperator`:

```python
from abc import ABC, abstractmethod
from typing import Any
from agenarc.protocol.schema import Port


class IOperator(ABC):
    @property
    @abstractmethod
    def name(self) -> str:
        """Globally unique name, e.g. 'plugin.operator'."""

    @abstractmethod
    def get_input_ports(self) -> list[Port]:
        """Define input ports."""

    @abstractmethod
    def get_output_ports(self) -> list[Port]:
        """Define output ports."""

    @abstractmethod
    async def execute(self, inputs: dict[str, Any], context: Any) -> dict[str, Any]:
        """Execute the operator and return output port values."""
```

## Using Plugin Operators in `flow.json`

Use a node with `"type": "Plugin"`. Ports do not need to be repeated in `flow.json` — they are resolved from `agenarc.json`.

```json
{
  "version": "1.0.0",
  "nodes": [
    {"id": "trigger_1", "type": "Trigger", "label": "Start"},
    {
      "id": "my_op_1",
      "type": "Plugin",
      "label": "Custom Operator",
      "config": {
        "plugin": "my_plugin",
        "function": "MyOperator"
      }
    },
    {"id": "log_1", "type": "Log", "label": "Output"}
  ],
  "edges": [
    {"source": "trigger_1", "sourcePort": "payload", "target": "my_op_1", "targetPort": "input"},
    {"source": "my_op_1", "sourcePort": "output", "target": "log_1", "targetPort": "message"}
  ]
}
```

| Field | Description |
|-------|-------------|
| `type` | Must be `"Plugin"` |
| `config.plugin` | Plugin `name` from `agenarc.json` |
| `config.function` | Operator class/symbol name inside the plugin |
