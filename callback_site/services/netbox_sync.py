"""Automatic NetBox sync, portal side: publish the cleaned node inventory for the netbox-sync service.

When NETBOX_SYNC_DIR is set (compose.netbox.yaml sets it), a background thread writes the
same cleaned inventory that `scripts/netbox.sh import-nodes` builds to <dir>/nodes.json: on
start, every NETBOX_SYNC_INTERVAL seconds, and shortly after a Terminal task stores new
facts. The file is only rewritten when its content changes. The netbox-sync service
(deployments/netbox/sync.sh) imports each new version, fill-only, as NETBOX_SYNC_OWNER.
The portal itself never writes to NetBox.
"""

from __future__ import annotations

import importlib.util
import ipaddress
import json
import logging
import os
import threading
import time
from datetime import datetime, timezone
from pathlib import Path
from types import ModuleType
from typing import Any, Dict, Optional

from services.storage import BASE_DIR, _atomic_write_text

logger = logging.getLogger(__name__)

SCRIPTS_DIR = BASE_DIR.parent / "scripts"
# Several Terminal tasks often finish together; publish once after they settle.
DEBOUNCE_SECONDS = 5.0
_WAKE = threading.Event()
_STATE_LOCK = threading.Lock()
_STATE: Dict[str, Any] = {"published_at": "", "checked_at": "", "error": ""}
_THREAD: Optional[threading.Thread] = None

TAILNET_RANGES = (ipaddress.ip_network("100.64.0.0/10"), ipaddress.ip_network("fd7a:115c:a1e0::/48"))


def sync_dir() -> Optional[Path]:
    value = os.environ.get("NETBOX_SYNC_DIR", "").strip()
    return Path(value) if value else None


def owner() -> str:
    return os.environ.get("NETBOX_SYNC_OWNER", "").strip()


def interval() -> float:
    try:
        return max(60.0, float(os.environ.get("NETBOX_SYNC_INTERVAL", "") or 600))
    except ValueError:
        return 600.0


def _script(name: str) -> ModuleType:
    spec = importlib.util.spec_from_file_location(name, SCRIPTS_DIR / f"{name}.py")
    if spec is None or spec.loader is None:
        raise RuntimeError(f"{name}.py is missing from {SCRIPTS_DIR}")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def build_snapshot() -> list[Dict[str, Any]]:
    export = _script("netbox_export_nodes")
    clean = _script("netbox_clean_nodes")
    notes: list[str] = []
    nodes = clean.clean_nodes(export.export_nodes(), clean.tailnet_peers(),
                              note=lambda name, message: notes.append(f"{name}: {message}"))
    for line in notes:
        logger.debug("NetBox sync: %s", line)
    for node in nodes:
        if not node.get("dns_names"):
            node["dns_names"] = tailnet_dns_names(node)
    return nodes


def tailnet_dns_names(node: Dict[str, Any]) -> Dict[str, str]:
    """MagicDNS names for a node's tailnet addresses, used when tailscale status is unavailable.

    A candidate name (the node name, or it without leading site segments, as tailnet names may
    drop them) counts only if it resolves to one of the node's own tailnet IPv4 addresses.
    """
    from services.network import _configured_tailnet_suffix, _magicdns_peer_ip

    addresses = {str(ipaddress.ip_interface(a).ip) for i in node.get("interfaces") or [] for a in i.get("addresses") or []}
    try:
        addresses.add(str(ipaddress.ip_address(node.get("address") or "")))
    except ValueError:
        pass  # a hostname, or no address
    tailnet = {a for a in addresses if any(ipaddress.ip_address(a) in r for r in TAILNET_RANGES)}
    suffix = _configured_tailnet_suffix()
    if not suffix or not any(":" not in a for a in tailnet):
        return {}
    parts = str(node.get("name") or "").lower().split("-")
    for index in range(len(parts)):
        candidate = "-".join(parts[index:])
        if len(candidate) > 3 and _magicdns_peer_ip(candidate) in tailnet:
            return {address: f"{candidate}.{suffix}" for address in sorted(tailnet)}
    return {}


def publish() -> bool:
    """Write the snapshot when it changed; returns True if a new version was written."""
    directory = sync_dir()
    if directory is None:
        return False
    nodes = build_snapshot()
    text = json.dumps(nodes, indent=1, sort_keys=True) + "\n"
    target = directory / "nodes.json"
    now = datetime.now(timezone.utc).isoformat()
    try:
        unchanged = target.read_text(encoding="utf-8") == text
    except OSError:
        unchanged = False
    if not unchanged:
        _atomic_write_text(target, text, mode=0o644)
        logger.info("NetBox sync: published a new inventory snapshot (%d nodes)", len(nodes))
    with _STATE_LOCK:
        _STATE.update(checked_at=now, error="")
        if not unchanged or not _STATE["published_at"]:
            _STATE["published_at"] = datetime.fromtimestamp(target.stat().st_mtime, timezone.utc).isoformat()
    return not unchanged


def status() -> Dict[str, Any]:
    with _STATE_LOCK:
        state = dict(_STATE)
    return {"enabled": sync_dir() is not None, "owner": owner(), **state}


def request() -> bool:
    """Ask for a publish soon; returns whether automatic sync is on."""
    if sync_dir() is None:
        return False
    _WAKE.set()
    return True


def _loop() -> None:
    woken = False
    while True:
        if woken:
            time.sleep(DEBOUNCE_SECONDS)
        try:
            publish()
        except Exception as exc:  # the loop must survive a bad export or a full disk
            logger.exception("NetBox sync: could not publish the inventory snapshot")
            with _STATE_LOCK:
                _STATE["error"] = str(exc) or type(exc).__name__
        woken = _WAKE.wait(interval())
        _WAKE.clear()


def start() -> bool:
    """Start the publisher thread once, when NETBOX_SYNC_DIR is set."""
    global _THREAD
    directory = sync_dir()
    if directory is None or _THREAD is not None:
        return False
    # netbox-sync mounts this directory, which must exist before that container starts.
    directory.mkdir(parents=True, exist_ok=True)
    _THREAD = threading.Thread(target=_loop, name="netbox-sync", daemon=True)
    _THREAD.start()
    logger.info("NetBox sync: publishing to %s every %ds (owner %s)", directory, interval(), owner() or "not set")
    return True
