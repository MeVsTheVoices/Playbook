"""Rack registry: the racks nodes can live in, and which rack each node is assigned to.

A node's rack is its explicit assignment when one exists (an empty string means "not racked"),
otherwise the rack whose hostname prefix the node name starts with.
"""

from __future__ import annotations

import json
import logging
import re
import threading
from typing import Any, Dict, List, Optional, Tuple

from services.node_state import _node_aliases
from services.settings import _load_app_settings
from services.storage import APPDATA_DIR, _atomic_write_text

logger = logging.getLogger(__name__)
RACKS_FILE = APPDATA_DIR / "racks.json"
RACKS_LOCK = threading.Lock()
RACK_NAME = re.compile(r"[A-Za-z0-9][A-Za-z0-9 ._()-]{0,63}")
MAX_RACKS = 100


def _clean_prefix(value: Any) -> str:
    return re.sub(r"[^a-z0-9-]+", "-", str(value or "").strip().lower()).lstrip("-")[:40]


def _clean_name(value: Any) -> str:
    name = " ".join(str(value or "").split())
    if not RACK_NAME.fullmatch(name):
        raise ValueError(f"Invalid rack name {name!r}: use 1-64 letters, digits, spaces or . _ ( ) -")
    return name


def _seed() -> Dict[str, Any]:
    # Before multiple racks existed, the single "rack name" setting was the hostname prefix of every node.
    legacy = str(_load_app_settings().get("rack_name") or "").strip()
    racks = [{"name": legacy, "hostname_prefix": f"{legacy}-"}] if legacy else []
    return {"racks": racks, "default": legacy, "nodes": {}}


def _load() -> Dict[str, Any]:
    if not RACKS_FILE.exists():
        return _seed()
    try:
        data = json.loads(RACKS_FILE.read_text(encoding="utf-8"))
    except json.JSONDecodeError as exc:
        raise RuntimeError("Rack registry is corrupt; restore racks.json from a backup.") from exc
    if not isinstance(data, dict) or not isinstance(data.get("racks"), list) or not isinstance(data.get("nodes"), dict):
        raise RuntimeError("Rack registry is invalid; restore racks.json from a backup.")
    data.setdefault("default", "")
    return data


def _write(data: Dict[str, Any]) -> None:
    _atomic_write_text(RACKS_FILE, json.dumps(data, indent=2, sort_keys=True))


def rack_registry() -> Dict[str, Any]:
    data = _load()
    return {"racks": data["racks"], "default": data["default"]}


def save_racks(items: Any, default: Any) -> Dict[str, Any]:
    """Replace the rack list. An item's `previous_name` renames a rack and keeps its nodes assigned."""
    if not isinstance(items, list) or len(items) > MAX_RACKS:
        raise ValueError(f"racks must be a list of at most {MAX_RACKS} racks.")
    racks: List[Dict[str, str]] = []
    renames: Dict[str, str] = {}
    for item in items:
        if not isinstance(item, dict):
            raise ValueError("Each rack must be an object.")
        name = _clean_name(item.get("name"))
        if any(rack["name"].lower() == name.lower() for rack in racks):
            raise ValueError(f"Rack {name!r} is listed twice.")
        racks.append({"name": name, "hostname_prefix": _clean_prefix(item.get("hostname_prefix"))})
        previous = str(item.get("previous_name") or "").strip()
        if previous and previous != name:
            renames[previous] = name
    default = renames.get(str(default or "").strip(), str(default or "").strip())
    if default and default not in {rack["name"] for rack in racks}:
        raise ValueError(f"Default rack {default!r} is not in the rack list.")
    with RACKS_LOCK:
        data = _load()
        names = {rack["name"] for rack in racks}
        nodes = {}
        for node, rack in data["nodes"].items():
            rack = renames.get(rack, rack)
            # Nodes in a removed rack fall back to hostname-prefix matching.
            if rack == "" or rack in names:
                nodes[node] = rack
        data.update(racks=racks, default=default, nodes=nodes)
        _write(data)
    return rack_registry()


def validate_rack_choice(value: Any) -> Optional[str]:
    """None leaves a node's rack to prefix matching, "" marks it not racked, else it must be a known rack."""
    if value is None:
        return None
    rack = str(value).strip()
    if rack and rack not in {item["name"] for item in _load()["racks"]}:
        raise ValueError(f"Unknown rack {rack!r}; add it under Settings > Racks first.")
    return rack


def assign_node_rack(node: str, rack: Any) -> None:
    choice = validate_rack_choice(rack)
    name = str(node or "").strip()
    if not name:
        raise ValueError("node name is required")
    with RACKS_LOCK:
        data = _load()
        aliases = _node_aliases(name)
        data["nodes"] = {key: value for key, value in data["nodes"].items() if key not in aliases}
        if choice is not None:
            data["nodes"][name.lower()] = choice
        _write(data)


def forget_node_rack(node: str) -> None:
    aliases = _node_aliases(str(node or "").strip())
    with RACKS_LOCK:
        data = _load()
        if any(key in aliases for key in data["nodes"]):
            data["nodes"] = {key: value for key, value in data["nodes"].items() if key not in aliases}
            _write(data)


def clear_node_racks() -> int:
    """Drop every node assignment but keep the rack list."""
    with RACKS_LOCK:
        if not RACKS_FILE.exists():
            return 0
        data = _load()
        cleared = len(data["nodes"])
        data["nodes"] = {}
        _write(data)
    return cleared


def node_rack(node: str, data: Optional[Dict[str, Any]] = None) -> Tuple[str, str]:
    """Return (rack name, source) where source is "assigned", "hostname" or "" when unknown."""
    data = data or _load()
    for alias in _node_aliases(str(node or "").strip()):
        if alias in data["nodes"]:
            return data["nodes"][alias], "assigned"
    name = str(node or "").strip().lower()
    matches = [rack for rack in data["racks"] if rack["hostname_prefix"] and name.startswith(rack["hostname_prefix"])]
    if matches:
        return max(matches, key=lambda rack: len(rack["hostname_prefix"]))["name"], "hostname"
    return "", ""


def with_racks(nodes: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    try:
        data = _load()
    except RuntimeError as exc:
        # Node Ops must keep working when only the rack registry is damaged.
        logger.warning("Rack registry unreadable; nodes shown without racks: %s", exc)
        data = {"racks": [], "nodes": {}}
    for node in nodes:
        node["rack"], node["rack_source"] = node_rack(str(node.get("name") or ""), data)
    return nodes
