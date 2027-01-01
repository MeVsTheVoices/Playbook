"""Automatic NetBox sync, portal side: publish the cleaned node inventory for the netbox-sync service.

When NETBOX_SYNC_DIR is set (compose.netbox.yaml sets it), a background thread writes the
same cleaned inventory that `scripts/netbox.sh import-nodes` builds to <dir>/nodes.json: on
start, every NETBOX_SYNC_INTERVAL seconds, and shortly after a Terminal task stores new
facts. The file is only rewritten when its content changes. The netbox-sync service
(deployments/netbox/sync.sh) imports inventory fill-only as NETBOX_SYNC_OWNER and
updates the Playbook-managed configuration context. The portal never writes to NetBox.
"""

from __future__ import annotations

import fcntl
import importlib.util
import ipaddress
import json
import logging
import os
import re
import threading
import time
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path
from types import ModuleType
from typing import Any, Dict, Optional

from package_options import package_names
from services import integrations
from services.storage import BASE_DIR, _atomic_write_text

logger = logging.getLogger(__name__)

SCRIPTS_DIR = BASE_DIR.parent / "scripts"
# Several Terminal tasks often finish together; publish once after they settle.
DEBOUNCE_SECONDS = 5.0
_WAKE = threading.Event()
_STATE_LOCK = threading.Lock()
_STATE: Dict[str, Any] = {"published_at": "", "checked_at": "", "error": ""}
_THREAD: Optional[threading.Thread] = None
_APPLIED_LOCK = threading.Lock()

TAILNET_RANGES = (ipaddress.ip_network("100.64.0.0/10"), ipaddress.ip_network("fd7a:115c:a1e0::/48"))

# Only these free-form fields are exported; arbitrary text, credentials and
# custom configuration blobs stay in Playbook.
_TEXT_FIELDS = {
    "callback-sites": {"sites"},
    "linux-x64": {"timezone", "packages"},
    "package-manager": {"packages"},
    "tcp-congestion": {"algorithm"},
    "systemd": {"service_name"},
    "network-toolkit": {"toolkit_max_clients"},
    "baseline": {"timezone", "ntp_servers", "packages"},
    "tailscale": {"node_ip"},
    "kubernetes": {"node_ip", "k3s_max_pods", "etcd_snapshot_retention"},
    "longhorn": {"default_replica_count"},
}
_NUMBER_FIELDS = {"toolkit_max_clients", "k3s_max_pods", "etcd_snapshot_retention", "default_replica_count"}


def sync_dir() -> Optional[Path]:
    value = os.environ.get("NETBOX_SYNC_DIR", "").strip()
    return Path(value) if value else None


def owner() -> str:
    return os.environ.get("NETBOX_SYNC_OWNER", "").strip()


def enabled() -> bool:
    if not integrations.available()["netbox_sync"]:
        return False
    try:
        return integrations.current()["netbox_sync"]
    except (OSError, ValueError):
        logger.exception("NetBox sync paused: could not read integration choices")
        return False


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


def _safe_inputs(profile_id: str, inputs: Dict[str, Any]) -> Dict[str, Any]:
    from services.node_state import _profile_input_specs

    safe: Dict[str, Any] = {}
    for spec in _profile_input_specs(profile_id):
        key = str(spec.get("id") or "")
        value = inputs.get(key)
        if spec.get("sensitive") or not isinstance(value, str):
            continue
        kind = spec.get("input_type")
        if kind == "checkbox":
            if value.lower() in {"true", "false"}:
                safe[key] = value.lower() == "true"
        elif kind == "select":
            options = list(spec.get("options") or [])
            for group_options in (spec.get("options_by_group") or {}).values():
                options.extend(group_options)
            if value in options:
                safe[key] = value
        elif key in _TEXT_FIELDS.get(profile_id, set()):
            if key == "sites":
                from services.network import _normalize_callback_sites

                try:
                    safe[key] = _normalize_callback_sites(value)
                except ValueError:
                    continue
            elif key == "packages":
                try:
                    safe[key] = package_names(value, debian_only=profile_id != "package-manager")
                except ValueError:
                    continue
            elif not value:
                safe[key] = ""
            elif key in _NUMBER_FIELDS and re.fullmatch(r"[0-9]{1,6}", value):
                safe[key] = int(value)
            elif key == "node_ip":
                try:
                    safe[key] = str(ipaddress.ip_address(value))
                except ValueError:
                    continue
            elif key not in _NUMBER_FIELDS and re.fullmatch(r"[A-Za-z0-9_./,+ -]{1,256}", value):
                safe[key] = value
    return safe


def _load_applied(directory: Path) -> Dict[str, Any]:
    try:
        data = json.loads((directory / "applied-configs.json").read_text(encoding="utf-8"))
    except FileNotFoundError:
        return {}
    if not isinstance(data, dict):
        raise ValueError("Invalid NetBox applied configuration state.")
    return data


@contextmanager
def _applied_write_lock(directory: Path):
    directory.mkdir(parents=True, exist_ok=True)
    with _APPLIED_LOCK, (directory / ".applied-configs.lock").open("a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        try:
            yield
        finally:
            fcntl.flock(lock, fcntl.LOCK_UN)


def record_apply(node: str, profile_id: str, inputs: Dict[str, Any]) -> bool:
    """Persist a successful apply before requesting an asynchronous NetBox sync."""
    directory = sync_dir()
    if directory is None:
        return False
    with _applied_write_lock(directory):
        records = _load_applied(directory)
        modules = records.setdefault(node, {})
        if not isinstance(modules, dict):
            raise ValueError(f"Invalid NetBox applied configuration state for {node}.")
        modules[profile_id] = {
            "applied_at": datetime.now(timezone.utc).isoformat(),
            "inputs": _safe_inputs(profile_id, inputs),
        }
        _atomic_write_text(directory / "applied-configs.json", json.dumps(records, indent=1, sort_keys=True) + "\n")
    request()
    return True


def _applied_configs(directory: Path) -> Dict[str, Any]:
    """Include the latest retained successful applies when no newer record exists."""
    from services.node_state import _load_node_provisioning

    records: Dict[str, Any] = {}
    for node, results in _load_node_provisioning().get("results", {}).items():
        if not isinstance(results, dict):
            continue
        for profile_id, result in results.items():
            if not isinstance(result, dict) or result.get("status") != "ok" or result.get("mode") != "apply":
                continue
            inputs = result.get("inputs")
            timestamp = result.get("checked_at")
            if not isinstance(inputs, dict) or not isinstance(timestamp, str) or not timestamp:
                continue
            try:
                if datetime.fromisoformat(timestamp).utcoffset() is None:
                    raise ValueError("Missing timezone")
            except ValueError:
                logger.warning("NetBox sync: ignoring apply result with invalid timestamp for %s/%s", node, profile_id)
                continue
            records.setdefault(node, {})[profile_id] = {
                "applied_at": timestamp, "inputs": _safe_inputs(profile_id, inputs),
            }
    with _applied_write_lock(directory):
        stored = _load_applied(directory)
        for node, modules in stored.items():
            if not isinstance(modules, dict):
                raise ValueError(f"Invalid NetBox applied configuration state for {node}.")
            saved = records.setdefault(node, {})
            for profile_id, record in modules.items():
                if not isinstance(record, dict) or not isinstance(record.get("inputs"), dict):
                    raise ValueError(f"Invalid NetBox applied configuration for {node}/{profile_id}.")
                try:
                    stamp = datetime.fromisoformat(record["applied_at"])
                    if stamp.utcoffset() is None:
                        raise ValueError("Missing timezone")
                except (KeyError, TypeError, ValueError) as exc:
                    raise ValueError(f"Invalid NetBox applied configuration timestamp for {node}/{profile_id}.") from exc
                previous = saved.get(profile_id)
                if previous is None or stamp >= datetime.fromisoformat(previous["applied_at"]):
                    saved[profile_id] = record
        if records and records != stored:
            _atomic_write_text(directory / "applied-configs.json", json.dumps(records, indent=1, sort_keys=True) + "\n")
    return records


def build_snapshot() -> list[Dict[str, Any]]:
    export = _script("netbox_export_nodes")
    clean = _script("netbox_clean_nodes")
    notes: list[str] = []
    nodes = clean.clean_nodes(export.export_nodes(), clean.tailnet_peers(),
                              note=lambda name, message: notes.append(f"{name}: {message}"))
    for line in notes:
        logger.debug("NetBox sync: %s", line)
    directory = sync_dir()
    applied = _applied_configs(directory) if directory is not None else {}
    for node in nodes:
        if not node.get("dns_names"):
            node["dns_names"] = tailnet_dns_names(node)
        if node["name"] in applied:
            node["playbook_applied"] = applied[node["name"]]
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
    if directory is None or not enabled():
        return False
    nodes = build_snapshot()
    text = json.dumps(nodes, indent=1, sort_keys=True) + "\n"
    target = directory / "nodes.json"
    now = datetime.now(timezone.utc).isoformat()
    try:
        unchanged = target.read_text(encoding="utf-8") == text
    except FileNotFoundError:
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
    return {"enabled": enabled(), "owner": owner(), **state}


def request() -> bool:
    """Ask for a publish soon; returns whether automatic sync is on."""
    if not enabled():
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
    logger.info("NetBox sync: watching for enabled inventory publishing every %ds", interval())
    return True
