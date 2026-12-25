"""Inventory facts collected from Node Terminal task output.

Each completed inventory task (identity, service baseline, block devices, remote inventory)
is parsed for facts NetBox can hold: OS, kernel, architecture, vendor/model/serial, memory,
disks and interfaces. Facts are merged per node into terminal_facts.json, newest value wins,
and scripts/netbox_export_nodes.py uses them where node reports and hardware callbacks are
silent. Nothing here writes to NetBox; the fill-only import does that.
"""

from __future__ import annotations

import json
import logging
import re
import shlex
import threading
from datetime import datetime, timezone
from typing import Any, Dict, Optional

from services.node_inventory import _node_ops_inventory_view
from services.node_state import _node_aliases
from services.storage import DATA_DIR, _atomic_write_text

FACTS_FILE = DATA_DIR / "terminal_facts.json"
FACT_CHECKS = {"identity", "service_baseline", "block_devices", "remote_inventory"}
ARCHITECTURES = {"aarch64", "arm64", "armv6l", "armv7l", "x86_64", "i686", "riscv64", "mips", "mipsel"}
# Container, CNI and loopback links are noise for an inventory.
SKIPPED_INTERFACE = re.compile(r"^(lo|veth|cni|flannel|docker|kube|cali|vxlan|tunl|virbr|cilium)|^br-[0-9a-f]{12}$")
MAC = re.compile(r"^[0-9a-f]{2}(:[0-9a-f]{2}){5}$", re.I)
PLACEHOLDER_SERIALS = {"", "0", "none", "default string", "to be filled by o.e.m.", "system serial number", "not specified"}
SECTION = re.compile(r"^=== (.+?) ===$")

logger = logging.getLogger(__name__)
_LOCK = threading.Lock()


def _sections(output: str) -> Dict[str, list[str]]:
    sections: Dict[str, list[str]] = {"": []}
    current = ""
    for line in output.splitlines():
        match = SECTION.match(line.strip())
        if match:
            current = match.group(1).strip().lower()
            sections.setdefault(current, [])
            continue
        sections[current].append(line.rstrip())
    return sections


def _uname(lines: list[str], facts: Dict[str, Any]) -> None:
    for line in lines:
        parts = line.split()
        if len(parts) < 4 or parts[0] != "Linux":
            continue
        facts["hostname"] = parts[1]
        facts["kernel"] = parts[2]
        arch = next((p for p in parts[3:] if p in ARCHITECTURES), "")
        if arch:
            facts["architecture"] = arch
        return


def _key_values(lines: list[str]) -> Dict[str, str]:
    values = {}
    for line in lines:
        key, sep, value = line.partition(":")
        if sep and value.strip():
            values.setdefault(key.strip().lower(), value.strip())
    return values


def _identity(lines: list[str], facts: Dict[str, Any]) -> None:
    _uname(lines, facts)
    values = _key_values(lines)
    if values.get("static hostname"):
        facts["hostname"] = values["static hostname"]
    if values.get("operating system"):
        facts.setdefault("os", values["operating system"])
    vendor = values.get("hardware vendor", "")
    model = values.get("device model") or values.get("hardware model", "")
    if vendor:
        facts["vendor"] = vendor
    if model:
        facts["model"] = model
    serial = values.get("device serial", "")
    if serial.lower() not in PLACEHOLDER_SERIALS:
        facts["serial"] = serial


def _os_release(lines: list[str], facts: Dict[str, Any]) -> None:
    for line in lines:
        if line.startswith("PRETTY_NAME="):
            try:
                value = " ".join(shlex.split(line.partition("=")[2]))
            except ValueError:
                value = line.partition("=")[2].strip("\"'")
            if value:
                facts["os"] = value
            return


def _memory(lines: list[str], facts: Dict[str, Any]) -> None:
    for line in lines:
        match = re.match(r"^MemTotal:\s+(\d+)\s*kB", line.strip(), re.I)
        if match:
            facts["memory_gib"] = round(int(match.group(1)) / 1024 / 1024, 1)
            return


def _interfaces(lines: list[str]) -> list[Dict[str, Any]]:
    """Parse `ip -brief address` and `ip -brief link` lines; both may appear in one section."""
    found: Dict[str, Dict[str, Any]] = {}
    for line in lines:
        parts = line.split()
        if len(parts) < 2 or parts[1] not in {"UP", "DOWN", "UNKNOWN", "LOWERLAYERDOWN", "DORMANT"}:
            continue
        name = parts[0].split("@", 1)[0]
        if SKIPPED_INTERFACE.match(name):
            continue
        iface = found.setdefault(name, {"name": name, "up": False, "mac": "", "addresses": []})
        iface["up"] = iface["up"] or parts[1] == "UP"
        rest = parts[2:]
        if rest and MAC.match(rest[0]):
            iface["mac"] = rest[0].lower()
            continue
        for value in rest:
            if "/" in value and not value.lower().startswith("fe80:") and value not in iface["addresses"]:
                iface["addresses"].append(value)
    return list(found.values())


def _disks(lines: list[str]) -> list[Dict[str, str]]:
    disks = []
    for line in lines:
        if 'NAME="' not in line:
            continue
        try:
            pairs = dict(item.split("=", 1) for item in shlex.split(line) if "=" in item)
        except ValueError:
            continue
        model = pairs.get("MODEL", "").strip()
        if pairs.get("TYPE") != "disk" or pairs.get("TRAN") == "iscsi" or model == "VIRTUAL-DISK":
            continue
        disks.append({key.lower(): pairs.get(key, "").strip() for key in ("NAME", "SIZE", "MODEL", "SERIAL", "TRAN")})
    return disks


def extract(check_id: str, output: str) -> Dict[str, Any]:
    """Return the inventory facts a terminal task's output shows (empty for other tasks)."""
    if check_id not in FACT_CHECKS or not output:
        return {}
    sections = _sections(output)
    facts: Dict[str, Any] = {}
    if check_id == "remote_inventory":
        _identity(sections.get("identity", []), facts)
        _os_release(sections.get("os-release", []), facts)
        _memory(sections.get("memory", []), facts)
        network = sections.get("network", [])
    elif check_id == "identity":
        _uname(sections[""], facts)
        network = []
    elif check_id == "service_baseline":
        network = sections[""]
    else:
        network = []
    # Privacy addresses rotate daily; recording them would add new IPs to NetBox on every run.
    temporary = {a for iface in _interfaces(sections.get("temporary-ipv6", [])) for a in iface["addresses"]}
    interfaces = _interfaces(network)
    for iface in interfaces:
        iface["addresses"] = [a for a in iface["addresses"] if a not in temporary]
    if interfaces:
        facts["interfaces"] = interfaces
    disks = _disks(sections.get("disks", []))
    if disks:
        facts["disks"] = disks
        nvme = next((d for d in disks if d["name"].startswith("nvme") or d["tran"] == "nvme"), None)
        if nvme:
            facts["nvme"] = f"{nvme['model']} {nvme['size']}".strip()
    return facts


def _node_for(facts: Dict[str, Any], requested: str, resolved: str, nodes: list[Dict[str, Any]]) -> str:
    by_alias: Dict[str, str] = {}
    for node in nodes:
        name = str(node.get("name") or "").strip()
        for alias in _node_aliases(name):
            by_alias[alias] = name
    # The hostname the machine reports names what was measured, whatever address reached it.
    for alias in _node_aliases(str(facts.get("hostname") or "")):
        if alias in by_alias:
            return by_alias[alias]
    for alias in _node_aliases(requested):
        if alias in by_alias:
            return by_alias[alias]
    hosts = {h for h in (requested.strip(), resolved.strip()) if h}
    matches = {
        str(node.get("name") or "").strip()
        for node in nodes
        if hosts & {str(node.get(k) or "").strip() for k in ("address", "callback_connect_ip", "callback_source_ip")}
    } - {""}
    if matches:
        return matches.pop() if len(matches) == 1 else ""
    return _node_seen_at(hosts, {str(node.get("name") or "").strip() for node in nodes} - {""})


def _node_seen_at(hosts: set[str], names: set[str]) -> str:
    """The one node whose collected interfaces carry the address, e.g. a tailnet IP Node Ops does not list."""
    matches = set()
    for entry in load().values():
        if not isinstance(entry, dict) or entry.get("node") not in names:
            continue
        facts = entry.get("facts") if isinstance(entry.get("facts"), dict) else {}
        for iface in facts.get("interfaces") or []:
            if isinstance(iface, dict) and hosts & {str(a).split("/")[0] for a in iface.get("addresses") or []}:
                matches.add(entry["node"])
    return matches.pop() if len(matches) == 1 else ""


def load() -> Dict[str, Any]:
    try:
        data = json.loads(FACTS_FILE.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    return data if isinstance(data, dict) else {}


def for_node(name: str) -> Optional[Dict[str, Any]]:
    entry = load().get(str(name or "").strip().lower())
    return entry if isinstance(entry, dict) else None


def _merge_interfaces(old: list[Dict[str, Any]], new: list[Dict[str, Any]]) -> list[Dict[str, Any]]:
    previous = {i.get("name"): i for i in old if isinstance(i, dict)}
    merged = []
    for iface in new:
        prior = previous.get(iface["name"], {})
        merged.append({
            "name": iface["name"],
            "up": iface["up"],
            "mac": iface["mac"] or str(prior.get("mac") or ""),
            "addresses": iface["addresses"],
        })
    return merged


def record(job: Dict[str, Any], nodes: Optional[list[Dict[str, Any]]] = None) -> str:
    """Merge a finished job's facts into the store; returns the node name, or "" if none."""
    facts = extract(str(job.get("check_id") or ""), str(job.get("stdout") or ""))
    if not facts:
        return ""
    if nodes is None:
        nodes = _node_ops_inventory_view()
    node = _node_for(facts, str(job.get("requested_host") or ""), str(job.get("resolved_host") or ""), nodes)
    if not node:
        logger.info("Terminal facts from %s were not stored: no Node Ops node matches", job.get("requested_host"))
        return ""
    now = datetime.now(timezone.utc).isoformat()
    with _LOCK:
        store = load()
        entry = store.get(node.lower())
        if not isinstance(entry, dict):
            entry = {}
        current = entry.get("facts") if isinstance(entry.get("facts"), dict) else {}
        observed = entry.get("observed_at") if isinstance(entry.get("observed_at"), dict) else {}
        for key, value in facts.items():
            if key == "interfaces":
                value = _merge_interfaces(current.get("interfaces") or [], value)
            current[key] = value
            observed[key] = now
        store[node.lower()] = {
            "node": node,
            "facts": current,
            "observed_at": observed,
            "updated_at": now,
            "last_check": str(job.get("check_id") or ""),
        }
        _atomic_write_text(FACTS_FILE, json.dumps(store, indent=2, sort_keys=True) + "\n")
    return node
