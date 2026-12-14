"""
AgenArc Protocol Schema

Defines JSON Schema for directed-graph Agent orchestration protocol.
Based on ARCHITECTURE.md DSL specification.
"""

from dataclasses import dataclass, field
from enum import StrEnum
from typing import Any, Optional


class NodeType(StrEnum):
    """Node type enumeration."""

    TRIGGER = "Trigger"
    LLM_TASK = "LLM_Task"
    ROUTER = "Router"
    STORAGE = "Storage"
    SCRIPT_NODE = "Script_Node"
    SUBGRAPH = "SubGraph"
    LOG = "Log"
    DISPLAY = "Display"
    CONTEXT = "Context"
    JOIN = "Join"
    PLUGIN = "Plugin"  # Custom plugin operator
    PROMPT_BUILDER = "Prompt_Builder"
    MESSAGE_FILTER = "Message_Filter"
    STRING_OP = "String_Op"
    ASSET_READER = "Asset_Reader"
    ASSET_WRITER = "Asset_Writer"
    RUNTIME_RELOAD = "Runtime_Reload"


class ErrorStrategy(StrEnum):
    """Error handling strategies."""

    RETRY = "retry"
    FALLBACK = "fallback"
    SKIP = "skip"
    ABORT = "abort"


class TriggerSource(StrEnum):
    """Trigger source types."""

    MANUAL = "manual"
    WEBHOOK = "webhook"
    SCHEDULE = "schedule"
    EVENT = "event"


class MemoryMode(StrEnum):
    """Memory I/O modes."""

    READ = "read"
    WRITE = "write"
    APPEND = "append"
    MERGE = "merge"
    DELETE = "delete"
    LIST = "list"


class AutonomyLevel(StrEnum):
    """
    Trust-based autonomy levels for Agent self-evolution.

    level_0 (Zero Knowledge): Agent is unaware of agrc:// protocol and bundle system.
                              Cannot access prompts/, scripts/, or any VFS paths.
    level_1 (Supervised): Agent can only modify prompts/ and evaluate expressions.
    level_2 (Autonomous): Agent can modify flow.json and trigger Runtime_Reload.
    level_3 (Self-Evolving): Agent has full power including manifest.json and plugin installation.
    """

    LEVEL_0_ZERO_KNOWLEDGE = "level_0"
    LEVEL_1_SUPERVISED = "level_1"
    LEVEL_2_AUTONOMOUS = "level_2"
    LEVEL_3_SELF_EVOLVING = "level_3"


class ConditionOperator(StrEnum):
    """Condition operators."""

    EQ = "eq"
    NE = "ne"
    GT = "gt"
    GTE = "gte"
    LT = "lt"
    LTE = "lte"
    CONTAINS = "contains"
    NOT_CONTAINS = "notContains"
    STARTS_WITH = "startsWith"
    ENDS_WITH = "endsWith"
    IN = "in"
    NOT_IN = "notIn"
    EXISTS = "exists"
    NOT_EXISTS = "notExists"
    MATCH_REGEX = "matchRegex"
    NOT_MATCH_REGEX = "notMatchRegex"


# Valid port types
VALID_PORT_TYPES = {"any", "string", "number", "boolean", "object", "array"}


@dataclass
class Port:
    """Input or output port definition."""

    name: str
    type: str  # "any", "string", "number", "boolean", "object", "array"
    description: str = ""
    default: Any = None

    def __post_init__(self) -> None:
        """Validate port type on construction."""
        if self.type not in VALID_PORT_TYPES:
            import warnings

            warnings.warn(
                f"Invalid port type '{self.type}' for port '{self.name}'. "
                f"Valid types: {', '.join(sorted(VALID_PORT_TYPES))}",
                stacklevel=2,
            )


@dataclass
class Permissions:
    """
    Asset bundle permissions for VFS access control and sandbox policy.
    """

    autonomy_level: AutonomyLevel = AutonomyLevel.LEVEL_1_SUPERVISED
    gas_budget: int = 1000
    max_memory_mb: int = 128
    vfs_permissions: dict[str, str] = field(default_factory=dict)

    def to_vfs_permissions(self) -> dict[str, str]:
        """Return VFS rwx path permission map."""
        return dict(self.vfs_permissions)


@dataclass
class Manifest:
    """
    Manifest for .agrc asset bundle (v1.0 schema).
    """

    manifest_version: str = "1.0"
    name: str = ""
    version: str = "1.0.0"
    entry: str = "flow.json"
    description: str = ""
    author: str = ""
    permissions: Permissions = field(default_factory=Permissions)
    immutable_paths: list[str] = field(default_factory=list)
    hot_reload: bool = False
    large_object_keys: list[str] = field(default_factory=list)


@dataclass
class ErrorHandling:
    """Node error handling configuration."""

    strategy: ErrorStrategy = ErrorStrategy.ABORT
    maxRetries: int = 0
    errorPort: str = "error"
    fallbackNode: str | None = None


@dataclass
class Condition:
    """Condition expression for Router."""

    ref: str | None = None
    operator: ConditionOperator | None = None
    value: Any = None
    output: str | None = None
    # Combinators
    and_conditions: list["Condition"] | None = None
    or_conditions: list["Condition"] | None = None
    not_condition: Optional["Condition"] = None

    def to_dict(self) -> dict[str, Any]:
        """Serialize condition back to protocol dictionary."""
        if self.and_conditions is not None:
            res: dict[str, Any] = {"and": [c.to_dict() for c in self.and_conditions]}
        elif self.or_conditions is not None:
            res = {"or": [c.to_dict() for c in self.or_conditions]}
        elif self.not_condition is not None:
            res = {"not": self.not_condition.to_dict()}
        else:
            res = {
                "ref": self.ref,
                "operator": self.operator.value if self.operator else None,
                "value": self.value,
            }
        if self.output is not None:
            res["output"] = self.output
        return res


@dataclass
class NodeConfig:
    """Node-specific configuration storage."""

    data: dict[str, Any] = field(default_factory=dict)

    def get(self, key: str, default: Any = None) -> Any:
        return self.data.get(key, default)

    def set(self, key: str, value: Any) -> None:
        self.data[key] = value

    def __getitem__(self, key: str) -> Any:
        return self.data[key]

    def __setitem__(self, key: str, value: Any) -> None:
        self.data[key] = value


@dataclass
class Node:
    """
    Base node structure for the directed graph.

    Represents an atomic unit of work in the Agent flow.
    """

    id: str
    type: NodeType
    label: str
    description: str = ""

    # Ports
    inputs: list[Port] = field(default_factory=list)
    outputs: list[Port] = field(default_factory=list)

    # Configuration
    config: NodeConfig = field(default_factory=NodeConfig)

    # Error handling
    errorHandling: ErrorHandling | None = None

    # Checkpoint settings
    checkpoint: bool = False
    idempotent: bool = True

    # Canvas layout position (persisted for Studio)
    position: dict[str, float] | None = None

    # Node-type specific data
    metadata: dict[str, Any] = field(default_factory=dict)


@dataclass
class Edge:
    """
    Edge structure representing control flow connection.

    Edges only carry control-flow semantics (execution order).
    Data is passed through global Context.
    """

    source: str
    target: str
    sourcePort: str = ""
    targetPort: str = ""

    # Metadata (for IDE rendering only)
    label: str = ""
    style: str = "solid"  # "solid" or "dashed"


@dataclass
class GraphMetadata:
    """Metadata for the graph."""

    name: str = ""
    description: str = ""
    author: str = ""
    version: str = "1.0.0"
    created: str = ""
    tags: list[str] = field(default_factory=list)


@dataclass
class Graph:
    """
    Complete directed graph structure.

    This is the root structure loaded from flow.json.
    """

    version: str = "1.0.0"
    errorNode: str = ""  # Global error handler node ID

    nodes: list[Node] = field(default_factory=list)
    edges: list[Edge] = field(default_factory=list)
    groups: list[dict[str, Any]] = field(default_factory=list)
    destructures: list[dict[str, Any]] = field(default_factory=list)

    def get_node(self, node_id: str) -> Node | None:
        """Get node by ID."""
        for node in self.nodes:
            if node.id == node_id:
                return node
        return None

    def get_outgoing_edges(self, node_id: str) -> list[Edge]:
        """Get all edges originating from a node."""
        return [e for e in self.edges if e.source == node_id]

    def get_incoming_edges(self, node_id: str) -> list[Edge]:
        """Get all edges targeting a node."""
        return [e for e in self.edges if e.target == node_id]

    def get_terminal_nodes(self) -> list[Node]:
        """Return nodes with no outgoing data edges."""
        terminal: list[Node] = []
        for node in self.nodes:
            outgoing = self.get_outgoing_edges(node.id)
            if not [e for e in outgoing if e.sourcePort]:
                terminal.append(node)
        return terminal

    def to_dict(self) -> dict[str, Any]:
        """Serialize graph back to protocol dictionary format."""
        nodes_data: list[dict[str, Any]] = []
        for node in self.nodes:
            config_data: dict[str, Any] = {}
            for k, v in node.config.data.items():
                if k == "conditions" and isinstance(v, list):
                    config_data[k] = [c.to_dict() if hasattr(c, "to_dict") else c for c in v]
                else:
                    config_data[k] = v
            node_dict: dict[str, Any] = {
                "id": node.id,
                "type": node.type.value if hasattr(node.type, "value") else str(node.type),
                "label": node.label,
            }
            if node.description:
                node_dict["description"] = node.description
            if node.position:
                node_dict["position"] = dict(node.position)
            if node.inputs:
                node_dict["inputs"] = [
                    {"name": p.name, "type": p.type, "description": p.description, "default": p.default}
                    for p in node.inputs
                ]
            if node.outputs:
                node_dict["outputs"] = [
                    {"name": p.name, "type": p.type, "description": p.description, "default": p.default}
                    for p in node.outputs
                ]
            if config_data:
                node_dict["config"] = config_data
            if node.errorHandling:
                node_dict["errorHandling"] = {
                    "strategy": node.errorHandling.strategy.value,
                    "maxRetries": node.errorHandling.maxRetries,
                    "errorPort": node.errorHandling.errorPort,
                    "fallbackNode": node.errorHandling.fallbackNode,
                }
            if node.checkpoint:
                node_dict["checkpoint"] = True
            if not node.idempotent:
                node_dict["idempotent"] = False
            nodes_data.append(node_dict)

        edges_data = [
            {
                "source": e.source,
                "sourcePort": e.sourcePort,
                "target": e.target,
                "targetPort": e.targetPort,
                "label": e.label,
                "style": e.style,
            }
            for e in self.edges
        ]
        result: dict[str, Any] = {"version": self.version, "nodes": nodes_data, "edges": edges_data}
        if self.errorNode:
            result["errorNode"] = self.errorNode
        if self.groups:
            result["groups"] = self.groups
        if self.destructures:
            result["destructures"] = self.destructures
        return result


# JSON Schema for validation (compatible with jsonschema library)
AGENARC_SCHEMA = {
    "$schema": "http://json-schema.org/draft-07/schema#",
    "title": "AgenArc Protocol",
    "description": "Directed-graph agent orchestration protocol",
    "type": "object",
    "required": ["version", "nodes", "edges"],
    "properties": {
        "version": {"type": "string", "pattern": "^\\d+\\.\\d+\\.\\d+$", "description": "Semantic version"},
        "errorNode": {"type": "string", "description": "Global error handler node ID"},
        "nodes": {
            "type": "array",
            "items": {
                "type": "object",
                "required": ["id", "type", "label"],
                "properties": {
                    "id": {"type": "string"},
                    "type": {"type": "string", "enum": [t.value for t in NodeType]},
                    "label": {"type": "string"},
                    "description": {"type": "string"},
                    "inputs": {
                        "type": "array",
                        "items": {
                            "type": "object",
                            "required": ["name", "type"],
                            "properties": {
                                "name": {"type": "string"},
                                "type": {"type": "string"},
                                "description": {"type": "string"},
                                "default": {},
                            },
                        },
                    },
                    "outputs": {
                        "type": "array",
                        "items": {
                            "type": "object",
                            "required": ["name", "type"],
                            "properties": {
                                "name": {"type": "string"},
                                "type": {"type": "string"},
                                "description": {"type": "string"},
                                "default": {},
                            },
                        },
                    },
                    "config": {"type": "object"},
                    "position": {
                        "type": "object",
                        "properties": {
                            "x": {"type": "number"},
                            "y": {"type": "number"},
                        },
                    },
                    "errorHandling": {
                        "type": "object",
                        "properties": {
                            "strategy": {"type": "string", "enum": [s.value for s in ErrorStrategy]},
                            "maxRetries": {"type": "integer"},
                            "errorPort": {"type": "string"},
                            "fallbackNode": {"type": "string"},
                        },
                    },
                    "checkpoint": {"type": "boolean"},
                    "idempotent": {"type": "boolean"},
                },
            },
        },
        "edges": {
            "type": "array",
            "items": {
                "type": "object",
                "required": ["source", "target"],
                "properties": {
                    "source": {"type": "string"},
                    "sourcePort": {"type": "string"},
                    "target": {"type": "string"},
                    "targetPort": {"type": "string"},
                    "label": {"type": "string"},
                    "style": {"type": "string", "enum": ["solid", "dashed"]},
                },
            },
        },
        "destructures": {
            "type": "array",
            "items": {
                "type": "object",
                "properties": {
                    "id": {"type": "string"},
                    "label": {"type": "string"},
                    "src": {"type": "string"},
                    "sp": {"type": "string"},
                    "fields": {"type": "array", "items": {"type": "string"}},
                    "position": {
                        "type": "object",
                        "properties": {
                            "x": {"type": "number"},
                            "y": {"type": "number"},
                        },
                    },
                },
            },
        },
        "groups": {
            "type": "array",
            "items": {
                "type": "object",
                "required": ["id", "title"],
                "properties": {
                    "id": {"type": "string"},
                    "title": {"type": "string"},
                    "color": {"type": "string"},
                    "x": {"type": "number"},
                    "y": {"type": "number"},
                    "w": {"type": "number"},
                    "h": {"type": "number"},
                    "nodeIds": {"type": "array", "items": {"type": "string"}},
                },
            },
        },
    },
}
