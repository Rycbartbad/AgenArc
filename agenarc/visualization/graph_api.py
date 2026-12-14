"""Graph serialization, saving, persistence, and sub-graph loading for VisualizationServer."""

import json
import logging
from collections import defaultdict
from enum import Enum
from pathlib import Path
from typing import Any

from agenarc.engine.executor import ExecutionEngine, NodeStatus
from agenarc.graph.traversal import GraphTraversal
from agenarc.operators.builtin import infer_script_input_ports, infer_script_result_keys
from agenarc.protocol.loader import LoaderError, ProtocolLoader, SchemaValidationError
from agenarc.protocol.schema import Edge, Graph, Node, NodeConfig, NodeType, Port

logger = logging.getLogger(__name__)


def _to_jsonable(value: Any) -> Any:
    """Recursively convert protocol dataclasses (e.g. Condition) and Enums to JSON-safe values."""
    if isinstance(value, dict):
        return {k: _to_jsonable(v) for k, v in value.items()}
    if isinstance(value, (list, tuple)):
        return [_to_jsonable(v) for v in value]
    if hasattr(value, "to_dict") and callable(value.to_dict):
        return _to_jsonable(value.to_dict())
    if isinstance(value, Enum):
        return value.value
    return value


def _frontend_edges_to_protocol(raw_edges: list[dict[str, Any]]) -> list[Edge]:
    """Convert frontend/protocol edge dicts into canonical Edge list without dropping multi-port edges."""
    by_pair: dict[tuple[str, str], list[dict[str, Any]]] = defaultdict(list)
    for e in raw_edges:
        src = e.get("s") if "s" in e else e.get("source", "")
        tgt = e.get("t") if "t" in e else e.get("target", "")
        if src and tgt:
            by_pair[(src, tgt)].append(e)

    converted_edges: list[Edge] = []
    for (src, tgt), pair in by_pair.items():
        has_rich_edge = False
        has_explicit_plain_ctrl = False
        seen_data: set[tuple[str, str]] = set()
        seen_named_ctrl: set[str] = set()

        for e in pair:
            sp = e.get("sp") if "sp" in e else e.get("sourcePort", "")
            tp = e.get("tp") if "tp" in e else e.get("targetPort", "")
            flow_type = e.get("flowType")
            is_data = flow_type == "data" or (flow_type is None and bool(sp) and bool(tp))
            if is_data:
                has_rich_edge = True
                sig = (sp or "", tp or "")
                if sig not in seen_data:
                    seen_data.add(sig)
                    converted_edges.append(Edge(source=src, sourcePort=sp or "", target=tgt, targetPort=tp or ""))
            elif sp:
                has_rich_edge = True
                if sp not in seen_named_ctrl:
                    seen_named_ctrl.add(sp)
                    converted_edges.append(Edge(source=src, sourcePort=sp, target=tgt))
            elif flow_type == "control":
                has_explicit_plain_ctrl = True

        if not has_rich_edge or has_explicit_plain_ctrl:
            converted_edges.append(Edge(source=src, sourcePort="", target=tgt))

    return converted_edges


logger = logging.getLogger(__name__)


def resolve_script_source(raw_script: str, bundle_roots: list[Any]) -> str:
    """Resolve an inline script or bundle-relative/agrc:// .py path to source text."""
    if not isinstance(raw_script, str):
        return ""
    stripped_script = raw_script.strip()
    is_rel_script = (
        bool(stripped_script)
        and "\n" not in stripped_script
        and "\r" not in stripped_script
        and not stripped_script.startswith(("/", "~", "http://", "https://"))
        and stripped_script.endswith(".py")
    )
    if not (stripped_script.startswith("agrc://") or is_rel_script):
        return raw_script
    rel = (
        stripped_script[len("agrc://") :].lstrip("/")
        if stripped_script.startswith("agrc://")
        else (stripped_script[2:] if stripped_script.startswith("./") else stripped_script)
    )
    if not rel:
        return ""
    import zipfile

    for cand in bundle_roots:
        if not cand:
            continue
        try:
            broot = Path(cand).resolve()
            if broot.is_dir():
                target = (broot / rel).resolve()
                if target.is_relative_to(broot) and target.is_file():
                    return target.read_text(encoding="utf-8")
            elif broot.is_file() and zipfile.is_zipfile(broot):
                with zipfile.ZipFile(broot, "r") as zf:
                    if rel in zf.namelist():
                        return zf.read(rel).decode("utf-8", errors="replace")
        except (OSError, zipfile.BadZipFile):
            continue
    return ""


def node_to_dict(engine: ExecutionEngine, n: Any, bundle_path: str | None = None) -> dict[str, Any]:
    """Convert a Node to a dict for Web Studio rendering."""
    raw_cfg = n.config.data if hasattr(n, "config") and hasattr(n.config, "data") else {}
    base: dict[str, Any] = {
        "id": n.id,
        "type": n.type.value if hasattr(n.type, "value") else str(n.type),
        "label": getattr(n, "label", ""),
        "config": _to_jsonable(raw_cfg),
        "inputs": [],
        "outputs": [],
    }
    if getattr(n, "position", None):
        base["position"] = n.position
    is_join = n.type.value == "Join"

    # Ensure Script_Node has default config keys & statically inferred input/output ports
    if n.type.value == "Script_Node":
        base["config"].setdefault("script", "")
        base["config"].setdefault("function", "")
        base["config"].setdefault("timeout", 30)
        base["config"].setdefault("script_trust_level", "developer")
        raw_script = base["config"].get("script", "")
        entry_fn = str(base["config"].get("function") or "").strip() or None
        resolved_script = resolve_script_source(
            raw_script if isinstance(raw_script, str) else "",
            [
                bundle_path,
                getattr(engine, "_bundle_path", None),
                getattr(engine, "bundle_path", None),
            ],
        )
        inferred_inputs = infer_script_input_ports(resolved_script, entry_function=entry_fn)
        if inferred_inputs:
            base["inputs"] = inferred_inputs
        base["inferredResultKeys"] = infer_script_result_keys(resolved_script, entry_function=entry_fn)

    # Plugin node ports from agenarc.json manifest
    if n.type.value == "Plugin":
        try:
            config = n.config.data if hasattr(n, "config") and hasattr(n.config, "data") else {}
            plugin_name = config.get("plugin", "")
            function_name = config.get("function", "")
            if plugin_name and engine.plugin_manager:
                manifest = engine.plugin_manager.get_plugin_manifest(plugin_name)
                if manifest and "operators" in manifest:
                    for op in manifest["operators"]:
                        if isinstance(op, dict):
                            if not function_name or op.get("name") == function_name:
                                base["inputs"] = op.get("inputs", [])
                                base["outputs"] = op.get("outputs", [])
                                return base
                        elif isinstance(op, str) and (not function_name or op == function_name):
                            return base
        except Exception as e:
            logger.warning("Failed to get Plugin node ports for %s: %s", n.id, e)
        return base

    # Join dynamic output ports
    if is_join:
        try:
            if engine.graph and hasattr(engine.graph, "edges"):
                dynamic_out = []
                seen = set()
                for edge in engine.graph.edges:
                    if edge.target == n.id:
                        src_node = engine.graph.get_node(edge.source)
                        source_ports = []
                        if src_node:
                            src_dict = node_to_dict(engine, src_node)
                            source_ports = [p["name"] for p in src_dict.get("outputs", [])]
                        ports_to_add = [edge.sourcePort] if edge.sourcePort else source_ports
                        for p in ports_to_add:
                            out_name = f"{edge.source}_{p}"
                            if out_name not in seen:
                                seen.add(out_name)
                                dynamic_out.append({"name": out_name, "type": "any"})
                if dynamic_out:
                    base["outputs"] = dynamic_out
                    return base
        except Exception as e:
            logger.warning("Failed to compute dynamic Join ports for %s: %s", n.id, e)

    # SubGraph ports resolved by loader
    if n.type.value == "SubGraph" and hasattr(n, "inputs") and hasattr(n, "outputs"):
        if n.inputs:
            base["inputs"] = [{"name": p.name, "type": p.type} for p in n.inputs]
        if n.outputs:
            base["outputs"] = [{"name": p.name, "type": p.type} for p in n.outputs]
        return base

    # Standard operators
    try:
        operator = engine.get_operator(n)
        if operator:
            inp_ports = operator.get_input_ports()
            out_ports = operator.get_output_ports()
            if inp_ports and not base["inputs"]:
                base["inputs"] = [{"name": p.name, "type": p.type} for p in inp_ports]
            if out_ports and not base["outputs"]:
                base["outputs"] = [{"name": p.name, "type": p.type} for p in out_ports]
    except Exception as e:
        logger.warning("Failed to get operator ports for %s: %s", n.id, e)

    return base


def get_graph_dict(engine: ExecutionEngine, bundle_path: str | None) -> dict[str, Any]:
    """Serialize engine's current graph for frontend."""
    if not engine.graph:
        return {"version": "1.0.0", "nodes": [], "edges": []}

    graph = engine.graph
    try:
        return {
            "version": getattr(graph, "version", "1.0.0"),
            "bundlePath": str(bundle_path) if bundle_path else None,
            "nodes": [node_to_dict(engine, n, bundle_path=bundle_path) for n in (getattr(graph, "nodes", []) or [])],
            "edges": [
                {
                    "source": e.source,
                    "sourcePort": getattr(e, "sourcePort", ""),
                    "target": e.target,
                    "targetPort": getattr(e, "targetPort", ""),
                }
                for e in (getattr(graph, "edges", []) or [])
            ],
            "groups": list(getattr(graph, "groups", []) or []),
            "destructures": list(getattr(graph, "destructures", []) or []),
        }
    except (AttributeError, TypeError):
        return {"version": "1.0.0", "nodes": [], "edges": []}


def persist_graph(graph: Graph, bundle_path: str | None, protocol_path: str | None) -> None:
    """Persist Graph atomically to flow.json on disk."""
    if bundle_path and Path(bundle_path).is_dir():
        file_path = Path(bundle_path) / "flow.json"
    elif protocol_path:
        file_path = Path(protocol_path)
        if file_path.is_dir():
            file_path = file_path / "flow.json"
    else:
        return

    type_reverse = {t: t.value for t in NodeType}
    try:
        flow_data = {
            "version": graph.version,
            "nodes": [
                {
                    "id": n.id,
                    "type": type_reverse.get(n.type, str(n.type)),
                    "label": n.label,
                    "config": _to_jsonable(n.config.data) if hasattr(n, "config") and hasattr(n.config, "data") else {},
                    **({"position": _to_jsonable(n.position)} if getattr(n, "position", None) else {}),
                }
                for n in graph.nodes
            ],
            "edges": [
                {
                    "source": e.source,
                    "sourcePort": e.sourcePort,
                    "target": e.target,
                    "targetPort": e.targetPort,
                }
                for e in graph.edges
            ],
        }
        if getattr(graph, "groups", None):
            flow_data["groups"] = _to_jsonable(graph.groups)
        if getattr(graph, "destructures", None):
            flow_data["destructures"] = _to_jsonable(graph.destructures)
        tmp_path = file_path.with_suffix(".flow.tmp")
        with open(tmp_path, "w", encoding="utf-8") as f:
            json.dump(flow_data, f, ensure_ascii=False, indent=2)
        tmp_path.replace(file_path)
    except Exception as e:
        logger.warning("Failed to persist graph to disk: %s", e)


def save_graph_from_frontend(
    engine: ExecutionEngine,
    data: dict[str, Any],
    bundle_path: str | None,
    protocol_path: str | None,
) -> dict[str, Any]:
    """Apply frontend graph edits to engine and persist to disk."""
    try:
        if "nodes" not in data or "edges" not in data:
            return {"success": False, "error": "Missing nodes or edges"}

        from agenarc.operators.builtin import BUILTIN_OPERATORS

        type_map = {t.value: t for t in NodeType}
        loader = ProtocolLoader()
        converted_nodes: list[Node] = []
        for n in data["nodes"]:
            norm_type = n.get("type", "")
            ntype = type_map.get(norm_type)
            if not ntype:
                continue
            cfg_data = dict(n.get("config") or {})
            if ntype == NodeType.ROUTER and isinstance(cfg_data.get("conditions"), list):
                cfg_data["conditions"] = [
                    loader._parse_condition(c) if isinstance(c, dict) else c for c in cfg_data["conditions"]
                ]
            raw_pos = n.get("position")
            if (
                isinstance(raw_pos, dict)
                and isinstance(raw_pos.get("x"), (int, float))
                and isinstance(raw_pos.get("y"), (int, float))
            ):
                node_pos = {"x": round(float(raw_pos["x"]), 1), "y": round(float(raw_pos["y"]), 1)}
            elif isinstance(n.get("x"), (int, float)) and isinstance(n.get("y"), (int, float)):
                node_pos = {"x": round(float(n["x"]), 1), "y": round(float(n["y"]), 1)}
            else:
                node_pos = None
            converted_nodes.append(
                Node(
                    id=n["id"],
                    type=ntype,
                    label=n.get("label", n["id"]),
                    config=NodeConfig(data=cfg_data),
                    position=node_pos,
                    metadata=n,
                )
            )

        def _get_node_op_ports(node: Node) -> tuple[list[Port], list[Port]]:
            if node.outputs:
                return node.outputs, node.inputs
            op_class = BUILTIN_OPERATORS.get(node.type.value)
            if op_class is not None:
                op = op_class()
                return op.get_output_ports(), op.get_input_ports()
            return [], []

        for node in converted_nodes:
            if node.type.value == "SubGraph":
                bundle_ref = node.config.data.get("bundle", "")
                if not bundle_ref or not bundle_path:
                    continue
                base = Path(bundle_path).resolve()
                child = base / bundle_ref
                if not child.exists():
                    child = base / "sub" / bundle_ref
                if child.exists():
                    try:
                        child_graph = ProtocolLoader().load(str(child))
                        inp: list[Port] = []
                        for cn in child_graph.nodes:
                            if cn.type.value == "Trigger":
                                op_outs, _ = _get_node_op_ports(cn)
                                for p in op_outs:
                                    inp.append(Port(name=p.name, type=p.type, description=f"From {cn.id}"))
                        if inp:
                            node.inputs = inp
                        outp: list[Port] = []
                        for cn in child_graph.get_terminal_nodes():
                            op_outs, _ = _get_node_op_ports(cn)
                            for p in op_outs:
                                outp.append(Port(name=p.name, type=p.type, description=f"From {cn.id}"))
                        if outp:
                            node.outputs = outp
                    except Exception:
                        pass

        converted_edges = _frontend_edges_to_protocol(data["edges"])

        raw_groups = data.get("groups")
        if isinstance(raw_groups, list):
            clean_groups = [dict(g) for g in raw_groups if isinstance(g, dict) and g.get("id")]
        else:
            clean_groups = list(getattr(engine.graph, "groups", []) or []) if engine.graph else []

        raw_destrs = data.get("destructures")
        if isinstance(raw_destrs, list):
            clean_destrs = [dict(d) for d in raw_destrs if isinstance(d, dict) and d.get("id")]
        else:
            clean_destrs = list(getattr(engine.graph, "destructures", []) or []) if engine.graph else []

        new_graph = Graph(
            version=engine.graph.version if engine.graph else "1.0.0",
            nodes=converted_nodes,
            edges=converted_edges,
            groups=clean_groups,
            destructures=clean_destrs,
        )
        engine._graph = new_graph
        engine._traversal = GraphTraversal(new_graph)
        engine._adjacency = {node.id: [] for node in new_graph.nodes}
        for edge in converted_edges:
            if edge.source in engine._adjacency:
                engine._adjacency[edge.source].append(edge.target)
        engine._node_statuses = {node.id: NodeStatus.PENDING for node in new_graph.nodes}
        engine._node_errors = {}
        engine._operators.clear()
        engine._prepared_operators.clear()

        persist_graph(new_graph, bundle_path, protocol_path)
        return {"success": True}
    except Exception as e:
        return {"success": False, "error": str(e)}


def load_sub_graph_into_engine(
    engine: ExecutionEngine,
    bundle_path: str | None,
    sub_path: str,
    protocol_path: str | None,
) -> tuple[dict[str, Any], str | None]:
    """Load a sub-graph bundle inside bundle_path and return (response_dict, new_bundle_path)."""
    if not bundle_path:
        return {"error": "No bundle path configured"}, None

    bundle = Path(bundle_path).resolve()
    sub_dir = (bundle / sub_path).resolve()
    if not sub_dir.exists():
        sub_dir = (bundle / "sub" / sub_path).resolve()

    try:
        sub_dir.relative_to(bundle)
    except ValueError:
        logger.warning("Path traversal attempt: %s", sub_path)
        return {"error": "Invalid path"}, None

    if not sub_dir.is_dir():
        return {"error": f"Sub-graph directory not found: {sub_path}"}, None

    flow_file = sub_dir / "flow.json"
    if not flow_file.is_file():
        return {"error": f"No flow.json found in {sub_path}"}, None

    try:
        flow_data = json.loads(flow_file.read_text(encoding="utf-8"))
    except (json.JSONDecodeError, OSError) as e:
        return {"error": f"Failed to read flow.json: {e}"}, None

    try:
        engine.set_bundle_path(sub_dir)
        engine.load_manifest(sub_dir)
        engine.load_protocol(flow_data, validate=False)
        engine.reset_state()
        return get_graph_dict(engine, str(sub_dir)), str(sub_dir)
    except Exception as e:
        logger.exception("Failed to load sub-graph: %s", e)
        return {"error": f"Failed to load sub-graph: {e}"}, None


def _resolve_subgraph_dir(bundle_path: str | None, bundle_ref: str) -> Path | None:
    """Resolve a SubGraph bundle reference inside bundle_path without traversing out."""
    if not bundle_path or not bundle_ref:
        return None
    base = Path(bundle_path).resolve()
    for candidate in ((base / bundle_ref).resolve(), (base / "sub" / bundle_ref).resolve()):
        try:
            candidate.relative_to(base)
        except ValueError:
            continue
        if candidate.is_dir():
            return candidate
    return None


def validate_graph_dict(
    engine: ExecutionEngine,
    data: dict[str, Any] | None,
    bundle_path: str | None,
) -> dict[str, Any]:
    """Validate a frontend or loaded graph against protocol schema and structural rules."""
    errors: list[str] = []
    warnings: list[str] = []

    if data is not None and "nodes" in data:
        raw_nodes = data.get("nodes") or []
        raw_edges = data.get("edges") or []
        version = str(data.get("version") or (engine.graph.version if engine.graph else "1.0.0"))
        norm_nodes: list[dict[str, Any]] = [
            {
                "id": str(n.get("id", "")),
                "type": (str(n.get("type", ""))),
                "label": str(n.get("label") or n.get("id") or ""),
                "config": n.get("config") if isinstance(n.get("config"), dict) else {},
            }
            for n in raw_nodes
            if isinstance(n, dict)
        ]
        proto_edges = _frontend_edges_to_protocol(raw_edges)
        norm_edges: list[dict[str, Any]] = [
            {
                "source": e.source,
                "sourcePort": e.sourcePort,
                "target": e.target,
                "targetPort": e.targetPort,
            }
            for e in proto_edges
        ]
        for raw_e in raw_edges:
            if not isinstance(raw_e, dict):
                continue
            src = raw_e.get("s") if "s" in raw_e else raw_e.get("source", "")
            tgt = raw_e.get("t") if "t" in raw_e else raw_e.get("target", "")
            if not src or not tgt:
                errors.append(f"Edge missing source or target: {raw_e}")
    elif engine.graph:
        flow_data = engine.graph.to_dict()
        version = str(flow_data.get("version", "1.0.0"))
        norm_nodes = list(flow_data.get("nodes", []))
        norm_edges = list(flow_data.get("edges", []))
    else:
        return {
            "valid": True,
            "errors": [],
            "warnings": ["Graph has no nodes"],
            "nodeCount": 0,
            "edgeCount": 0,
        }

    node_count = len(norm_nodes)
    edge_count = len(norm_edges)
    if node_count == 0:
        warnings.append("Graph has no nodes")
        return {
            "valid": len(errors) == 0,
            "errors": errors,
            "warnings": warnings,
            "nodeCount": 0,
            "edgeCount": edge_count,
        }

    valid_types = {t.value for t in NodeType}
    seen_ids: set[str] = set()
    connected_ids: set[str] = set()
    for n in norm_nodes:
        nid = n["id"]
        if not nid:
            errors.append("Node is missing an id")
        elif nid in seen_ids:
            errors.append(f"Duplicate node id: {nid}")
        else:
            seen_ids.add(nid)
        if n["type"] not in valid_types:
            errors.append(f"Unknown node type '{n['type']}' on node '{nid}'")

    for e in norm_edges:
        src, tgt = e.get("source", ""), e.get("target", "")
        if src not in seen_ids:
            errors.append(f"Edge references missing source node '{src}'")
        else:
            connected_ids.add(src)
        if tgt not in seen_ids:
            errors.append(f"Edge references missing target node '{tgt}'")
        else:
            connected_ids.add(tgt)

    if node_count > 1:
        for n in norm_nodes:
            nid = n["id"]
            if nid and nid not in connected_ids:
                warnings.append(f"Orphan node '{nid}' has no connections")

    for n in norm_nodes:
        if n["type"] == NodeType.SUBGRAPH.value:
            bundle_ref = str((n.get("config") or {}).get("bundle", "")).strip()
            if not bundle_ref:
                warnings.append(f"SubGraph '{n['id']}' has empty config.bundle")
            elif bundle_path and _resolve_subgraph_dir(bundle_path, bundle_ref) is None:
                warnings.append(f"SubGraph '{n['id']}' bundle not found: {bundle_ref}")

    if not errors:
        try:
            ProtocolLoader(validate=True).load_dict({"version": version, "nodes": norm_nodes, "edges": norm_edges})
        except (LoaderError, SchemaValidationError, ValueError) as exc:
            errors.append(str(exc))

    return {
        "valid": len(errors) == 0,
        "errors": errors,
        "warnings": warnings,
        "nodeCount": node_count,
        "edgeCount": edge_count,
    }
