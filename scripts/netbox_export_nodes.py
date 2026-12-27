"""Print Playbook's Node Ops inventory as JSON for scripts/netbox_import_nodes.py.

Runs inside the portal container (read-only, apart from dropping planned nodes that have since called back):
  docker exec -i playbook-callback-site-1 python - < scripts/netbox_export_nodes.py
The portal's automatic NetBox sync (services/netbox_sync.py) calls export_nodes() directly.
Only inventory facts are emitted: names, groups, racks, models, serials, interfaces and addresses.
Sources: node reports, hardware-check callbacks, and facts collected from Node Terminal
inventory tasks (services/terminal_facts.py). A terminal fact is used when the report lacks
the field or the fact was observed after the report. Nodes flashed but not yet heard from
(services/planned_nodes.py) are added with "planned": true.
"""

import glob
import json
import os
import re

from services import planned_nodes, terminal_facts
from services.node_inventory import _latest_hardware_by_host, _node_ops_inventory_view, group_for_profile
from services.racks import with_racks

REPORTS = os.path.join(os.environ.get("CALLBACK_APPDATA_DIR", "/data"), "node_reports")
INTERFACE = re.compile(r"^(eth|en|wlan|wl|tailscale)\w*$")

def load_pi_port_profiles():
    profiles_json = os.environ.get("NETBOX_PI_PORT_PROFILES_JSON")
    if profiles_json:
        return json.loads(profiles_json)
    with open(os.path.join(os.path.dirname(__file__), "netbox_pi_ports.json"), encoding="utf-8") as handle:
        return json.load(handle)


PI_PORT_PROFILES = load_pi_port_profiles()


def pi_port_profile(model, group=""):
    """Return the known physical connectors for a Raspberry Pi model or inventory group."""
    model = str(model or "").casefold()
    group = str(group or "").casefold()
    if "raspberry pi 5" in model or group.startswith("rpi5_"):
        board = "pi5"
    elif "raspberry pi 4" in model or group.startswith("rpi4_"):
        board = "pi4"
    elif "raspberry pi 3 model b plus" in model or group.startswith("rpi_3bplus_"):
        board = "pi3bplus"
    else:
        return None
    return {
        "ports": [dict(port) for port in PI_PORT_PROFILES[board]["ports"]],
        "interfaces": [dict(iface) for iface in PI_PORT_PROFILES[board]["interfaces"]],
    }


def latest_reports():
    latest = {}
    for path in glob.glob(os.path.join(REPORTS, "*.json")):
        try:
            with open(path, encoding="utf-8") as handle:
                data = json.load(handle)
        except (OSError, ValueError):
            continue
        name = str(data.get("hostname") or "")
        if name and str(data.get("received_at", "")) >= str(latest.get(name, {}).get("received_at", "")):
            latest[name] = data
    return latest


def lshw_networks(node, found):
    if isinstance(node, dict):
        if node.get("class") == "network" and node.get("serial"):
            names = node.get("logicalname") or []
            for name in [names] if isinstance(names, str) else names:
                found[name] = node["serial"].lower()
        for child in node.get("children") or []:
            lshw_networks(child, found)
    return found


def interfaces(report):
    macs = lshw_networks(report.get("lshw") or {}, {})
    result = []
    for line in str(report.get("network") or "").splitlines():
        parts = line.split()
        if len(parts) < 2 or not INTERFACE.match(parts[0]):
            continue
        addresses = [p for p in parts[2:] if "/" in p and not p.lower().startswith("fe80:")]
        result.append({"name": parts[0], "up": parts[1] == "UP", "mac": macs.get(parts[0], ""),
                       "addresses": addresses})
    return result


def memory_gib(report):
    match = re.search(r"^Mem:\s+([\d.]+)(Gi|Mi)", str(report.get("memory") or ""), re.M)
    if not match:
        return None
    value = float(match.group(1))
    return round(value if match.group(2) == "Gi" else value / 1024, 1)


def nvme(report):
    for line in str(report.get("storage") or "").splitlines():
        parts = line.split()
        if parts and parts[0].startswith("nvme") and len(parts) >= 3 and parts[2] == "disk":
            return f"{' '.join(parts[3:])} {parts[1]}".strip()
    return ""


def os_name(report):
    match = re.search(r'^PRETTY_NAME="?([^"\n]+)', str(report.get("os_release") or ""), re.M)
    return match.group(1) if match else ""


def with_terminal_facts(node, observed):
    facts = observed.get("facts") or {}
    seen = observed.get("observed_at") or {}
    reported = node["reported_at"]
    for key in ("model", "vendor", "serial", "architecture", "memory_gib", "nvme", "os"):
        value = facts.get(key)
        if value not in (None, "") and (not node[key] or str(seen.get(key, "")) > reported):
            node[key] = value
    every = [i for i in facts.get("interfaces") or [] if isinstance(i, dict)]
    # A port without addresses that shares its MAC with an addressed interface (br-lan) is a
    # bridge or switch member, represented by that interface.
    bridged = {i.get("mac") for i in every if i.get("mac") and i.get("addresses")}
    observed_ifaces = [dict(i) for i in every if INTERFACE.match(str(i.get("name", "")))
                       and (i.get("addresses") or i.get("mac") not in bridged)]
    if observed_ifaces and (not node["interfaces"] or str(seen.get("interfaces", "")) > reported):
        older = {i["name"]: i for i in node["interfaces"]}
        for iface in observed_ifaces:
            iface["mac"] = iface.get("mac") or older.get(iface["name"], {}).get("mac", "")
        node["interfaces"] = observed_ifaces
    else:
        macs = {i.get("name"): i.get("mac") for i in observed_ifaces}
        for iface in node["interfaces"]:
            iface["mac"] = iface["mac"] or macs.get(iface["name"]) or ""
    node["reported_at"] = max(reported, str(observed.get("updated_at") or ""))
    return node


def export_nodes():
    reports = latest_reports()
    # Hardware-check callbacks fill gaps for nodes whose reports lack lshw.
    hardware = _latest_hardware_by_host()
    observed = terminal_facts.load()
    nodes = []
    for entry in _node_ops_inventory_view():
        name = entry.get("name")
        data = reports.get(name, {})
        report = data.get("report") or {}
        lshw = report.get("lshw") or {}
        check = hardware.get(name) or {}
        arch = re.search(r"Architecture:\s+(\S+)", str(report.get("cpu") or ""))
        ram_mb = check.get("ram_mb") or 0
        node = {
            "name": name,
            "group": entry.get("group") or "",
            "rack": entry.get("rack") or "",
            "address": entry.get("address") or "",
            "model": str(lshw.get("product") or check.get("model") or "").strip().strip("\"'"),
            "vendor": str(lshw.get("vendor") or ""),
            "serial": str(lshw.get("serial") or ""),
            "architecture": arch.group(1) if arch else str(check.get("architecture") or ""),
            "memory_gib": memory_gib(report) or (round(ram_mb / 1024, 1) if ram_mb else None),
            "nvme": nvme(report) or ("present" if check.get("nvme") else ""),
            "os": os_name(report),
            "reported_at": str(data.get("received_at") or ""),
            "interfaces": interfaces(report),
        }
        node = with_terminal_facts(node, observed.get(str(name or "").lower()) or {})
        node["pi_port_profile"] = pi_port_profile(node["model"], node["group"])
        nodes.append(node)
    nodes.extend(planned(nodes))
    return nodes


def planned(seen):
    """Flashed nodes that have not called back yet, marked for NetBox as planned devices."""
    records = with_racks([dict(item) for item in planned_nodes.pending(n["name"] for n in seen)])
    return [{
        "name": item["name"],
        "group": group_for_profile(str(item.get("profile") or "").lower()),
        "rack": item.get("rack") or "",
        "address": "", "model": "", "vendor": "", "serial": "", "architecture": "",
        "memory_gib": None, "nvme": "", "os": "", "reported_at": "", "interfaces": [],
        "pi_port_profile": pi_port_profile("", group_for_profile(str(item.get("profile") or "").lower())),
        "planned": True, "flashed_at": str(item.get("flashed_at") or ""),
    } for item in records]


def main():
    print(json.dumps(export_nodes(), indent=1))


if __name__ == "__main__":
    main()
