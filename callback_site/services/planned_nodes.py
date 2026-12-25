"""Nodes Playbook has flashed but not yet heard from: they become planned devices in NetBox.

A successful flash records its hostname here. The record is dropped once the node shows up in
Node Ops (its first callback or report), and archiving the hostname hides it.
"""

from __future__ import annotations

import json
import logging
import threading
from datetime import datetime, timezone
from typing import Any, Dict, Iterable, List

from services.node_archive import active_nodes, node_key
from services.storage import APPDATA_DIR, _atomic_write_text

logger = logging.getLogger(__name__)
PLANNED_FILE = APPDATA_DIR / "planned_nodes.json"
PLANNED_LOCK = threading.Lock()


def _load() -> Dict[str, Dict[str, Any]]:
    if not PLANNED_FILE.exists():
        return {}
    try:
        data = json.loads(PLANNED_FILE.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        logger.warning("Planned node list unreadable; ignoring it until the next flash rewrites it.")
        return {}
    if not isinstance(data, dict):
        return {}
    return {key: value for key, value in data.items() if isinstance(value, dict) and value.get("name")}


def _write(data: Dict[str, Dict[str, Any]]) -> None:
    _atomic_write_text(PLANNED_FILE, json.dumps(data, indent=2, sort_keys=True))


def record(name: str, profile: str = "") -> None:
    name = str(name or "").strip()
    if not name:
        return
    with PLANNED_LOCK:
        data = _load()
        data[node_key(name)] = {"name": name, "profile": str(profile or ""),
                                "flashed_at": datetime.now(timezone.utc).isoformat()}
        _write(data)


def pending(seen: Iterable[str]) -> List[Dict[str, Any]]:
    """Planned nodes not yet seen in Node Ops; seen ones are dropped from the list for good."""
    seen_keys = {node_key(str(name)) for name in seen if name}
    with PLANNED_LOCK:
        data = _load()
        remaining = {key: value for key, value in data.items() if key not in seen_keys}
        if len(remaining) != len(data):
            _write(remaining)
    return active_nodes(sorted(remaining.values(), key=lambda item: item["name"]))
