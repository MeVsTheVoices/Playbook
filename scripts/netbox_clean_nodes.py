"""Clean a Node Ops export (scripts/netbox_export_nodes.py) before importing it into NetBox.

Reads the export on stdin and writes the cleaned list to stdout. Every decision is printed
to stderr so it can be reviewed before importing. Uses `tailscale status --json` when the
tailscale CLI is available.

Cleaning rules:
- Normalize model and OS names ("NucBox_G3 Pro (G3 Pro-001)" -> "NucBox G3 Pro",
  "Ubuntu 24.04.5 LTS" -> "Ubuntu 24.04 LTS"); take GL.iNet models from GL-<model> names.
- Derive missing MACs from EUI-64 IPv6 addresses.
- Collapse names that report the same hardware (shared MAC) to the newest report.
- Replace reported Tailscale addresses with the tailnet's current ones, and set status:
  online in the tailnet -> active; offline, or gone from a tailnet it used to be in -> offline.
- Choose the management address only from addresses on the node's interfaces.
- Keep the rack the portal assigned (Settings > Racks). Exports from portals without racks
  fall back to placing "<prefix>-<word>-rack-<node>" names in a "<Word> rack".
- Nodes flashed but not yet heard from ("planned": true) get status planned, unless the
  tailnet already knows them.
"""

import ipaddress
import json
import re
import shutil
import subprocess
import sys

TAILNET = ipaddress.ip_network("100.64.0.0/10")


def in_tailnet(address):
    try:
        return ipaddress.ip_address(address) in TAILNET
    except ValueError:
        return False


def note(name, message):
    print(f"{name}: {message}", file=sys.stderr)


def tailnet_peers():
    if not shutil.which("tailscale"):
        return None
    try:
        status = json.loads(subprocess.run(["tailscale", "status", "--json"], capture_output=True,
                                           text=True, timeout=20, check=True).stdout)
    except (OSError, ValueError, subprocess.SubprocessError):
        return None
    peers = {}
    for peer in list((status.get("Peer") or {}).values()) + [status.get("Self") or {}]:
        names = {str(peer.get("HostName") or "").lower(), str(peer.get("DNSName") or "").split(".")[0].lower()}
        for name in names - {""}:
            peers[name] = peer
    return peers


def find_peer(peers, name):
    name = name.lower()
    if name in peers:
        return peers[name]
    # Tailnet names may drop a site prefix, e.g. "site-toolkit-a" -> "toolkit-a".
    matches = [peer for key, peer in peers.items() if len(key) > 3 and name.endswith("-" + key)]
    return matches[0] if len(matches) == 1 else None


def clean_model(model, name):
    model = re.sub(r"\s+Rev\s+[\w.]+$", "", model.replace("_", " "))
    model = re.sub(r"\s*\([^)]*\)", "", model).strip()
    match = re.fullmatch(r"GL\.?iNet\s+(GL-\w+)", model, re.I)
    if match:
        return match.group(1).upper(), "GL.iNet"
    if not model:
        match = re.search(r"\bGL-([A-Z0-9]+)\b", name, re.I)
        if match:
            return f"GL-{match.group(1).upper()}", "GL.iNet"
    return model, ""


def clean_os(value, group):
    if not value and group == "openwrt":
        return "OpenWrt"
    return re.sub(r"\b(\d+\.\d+)\.\d+\b", r"\1", value)


def eui64_mac(address):
    try:
        ip = ipaddress.ip_interface(address).ip
    except ValueError:
        return ""
    if ip.version != 6:
        return ""
    host = ip.packed[8:]
    if host[3:5] != b"\xff\xfe":
        return ""
    mac = bytes([host[0] ^ 0x02]) + host[1:3] + host[5:]
    return ":".join(f"{b:02x}" for b in mac)


def main():
    nodes = json.load(sys.stdin)
    peers = tailnet_peers()
    if peers is None:
        print("tailscale CLI unavailable; keeping reported Tailscale addresses and status.", file=sys.stderr)
    json.dump(clean_nodes(nodes, peers), sys.stdout, indent=1)
    print(file=sys.stdout)


def clean_nodes(nodes, peers, note=note):
    """Return the cleaned nodes; peers is tailnet_peers() output, or None to keep reported tailnet data."""
    for node in nodes:
        name = node["name"]
        model, vendor = clean_model(node.get("model") or "", name)
        if model != node.get("model"):
            note(name, f"model {node.get('model')!r} -> {model!r}")
        node["model"] = model
        node["vendor"] = node.get("vendor") or vendor or ("Raspberry Pi" if model.startswith("Raspberry Pi") else "")
        node["os"] = clean_os(node.get("os") or "", node.get("group") or "")
        node["status"] = "planned" if node.get("planned") else "active"
        if "rack" not in node:
            rack = re.search(r"(?:^|-)([a-z0-9]+)-rack-", name, re.I)
            node["rack"] = f"{rack.group(1).capitalize()} rack" if rack else ""
        for iface in node["interfaces"]:
            if not iface["mac"] and not iface["name"].startswith("tailscale"):
                derived = next((m for m in map(eui64_mac, iface["addresses"]) if m), "")
                if derived:
                    iface["mac"] = derived
                    note(name, f"{iface['name']} MAC {derived} derived from its EUI-64 IPv6 address")

    # The same hardware re-provisioned under a new name keeps its MACs; keep only the newest name.
    newest = {}
    for node in sorted(nodes, key=lambda n: n.get("reported_at") or ""):
        for iface in node["interfaces"]:
            if iface["mac"]:
                newest[iface["mac"]] = node["name"]
    kept = []
    for node in nodes:
        owners = {newest[i["mac"]] for i in node["interfaces"] if i["mac"]} - {node["name"]}
        if owners:
            note(node["name"], f"skipped: same hardware as newer {', '.join(sorted(owners))}")
            continue
        kept.append(node)

    seen_networks = {ipaddress.ip_interface(a).network for n in kept for i in n["interfaces"]
                     if not i["name"].startswith("tailscale") for a in i["addresses"]}
    seen_networks = {n for n in seen_networks if n.prefixlen < n.max_prefixlen}

    for node in kept:
        name = node["name"]
        had_tailscale = any(i["name"].startswith("tailscale") for i in node["interfaces"])
        if peers is not None:
            peer = find_peer(peers, name)
            node["interfaces"] = [i for i in node["interfaces"] if not i["name"].startswith("tailscale")]
            if peer:
                # tailscale0 carries host addresses; the tailnet ranges become prefixes on import.
                addresses = [f"{ip}/{32 if ':' not in ip else 128}" for ip in peer.get("TailscaleIPs") or []]
                node["interfaces"].append({"name": "tailscale0", "up": bool(peer.get("Online")), "mac": "",
                                           "addresses": addresses})
                dns_name = str(peer.get("DNSName") or "").rstrip(".").lower()
                if dns_name:
                    node["dns_names"] = {ip: dns_name for ip in peer.get("TailscaleIPs") or []}
                node["status"] = "active" if peer.get("Online") else "offline"
                if not peer.get("Online"):
                    note(name, f"offline in the tailnet (last seen {str(peer.get('LastSeen'))[:10]})")
            elif had_tailscale:
                node["status"] = "offline"
                note(name, "offline: it used Tailscale but is no longer in the tailnet")
        else:
            # Without tailscale status, a tailscale0 with no address means the node never joined.
            node["interfaces"] = [i for i in node["interfaces"]
                                  if i["addresses"] or not i["name"].startswith("tailscale")]

        on_node = {str(ipaddress.ip_interface(a).ip): a for i in node["interfaces"] for a in i["addresses"]}
        address = node.get("address") or ""
        if address in on_node:
            node["primary"] = on_node[address]
        elif in_tailnet(address):
            current = next((a for a in on_node if in_tailnet(a) and ":" not in a), "")
            node["primary"] = on_node.get(current, "")
            note(name, f"Node Ops address {address} is stale; using tailnet address {current or 'none'}")
        elif address and not node["interfaces"]:
            # No node report: the Node Ops address is the only address known.
            # The mask comes from a network seen on another node, when there is one.
            ip = ipaddress.ip_address(address)
            prefixlen = next((n.prefixlen for n in seen_networks if ip in n), ip.max_prefixlen)
            node["interfaces"] = [{"name": "mgmt", "up": True, "mac": "", "addresses": [f"{address}/{prefixlen}"],
                                   "virtual": True}]
            node["primary"] = f"{address}/{prefixlen}"
        else:
            wired = [a for i in node["interfaces"] if i["up"] and not i["name"].startswith("tailscale")
                     for a in i["addresses"] if ":" not in a]
            node["primary"] = wired[0] if wired else ""
            if node["status"] == "planned" and not node["interfaces"]:
                continue
            note(name, f"Node Ops address {address or 'none'} is not on the node; using {node['primary'] or 'none'}")

    return kept


if __name__ == "__main__":
    main()
