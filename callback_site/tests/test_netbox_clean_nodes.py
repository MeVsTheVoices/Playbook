import importlib.util
import io
import json
import unittest
from contextlib import redirect_stderr
from pathlib import Path
from unittest.mock import patch

SCRIPT = Path(__file__).resolve().parents[2] / "scripts" / "netbox_clean_nodes.py"
spec = importlib.util.spec_from_file_location("netbox_clean_nodes", SCRIPT)
clean = importlib.util.module_from_spec(spec)
spec.loader.exec_module(clean)


def node(name, reported_at, interfaces, address="", model="", group="rpi5_active"):
    return {"name": name, "group": group, "address": address, "model": model, "vendor": "", "os": "",
            "reported_at": reported_at, "interfaces": interfaces}


class NetBoxCleanNodesTests(unittest.TestCase):
    def run_clean(self, nodes, peers):
        out = io.StringIO()
        with patch.object(clean, "tailnet_peers", return_value=peers), \
                patch("sys.stdin", io.StringIO(json.dumps(nodes))), patch("sys.stdout", out), \
                redirect_stderr(io.StringIO()):
            clean.main()
        return {n["name"]: n for n in json.loads(out.getvalue())}

    def test_portal_rack_assignment_wins_over_the_hostname_pattern(self):
        assigned = dict(node("lab-shelf-rack-a", "2026-01-01", []), rack="Workbench")
        unracked = dict(node("lab-shelf-rack-b", "2026-01-01", []), rack="")
        legacy = node("lab-shelf-rack-c", "2026-01-01", [])
        cleaned = self.run_clean([assigned, unracked, legacy], {})
        self.assertEqual(cleaned["lab-shelf-rack-a"]["rack"], "Workbench")
        self.assertEqual(cleaned["lab-shelf-rack-b"]["rack"], "")
        self.assertEqual(cleaned["lab-shelf-rack-c"]["rack"], "Shelf rack")

    def test_normalizes_names(self):
        self.assertEqual(clean.clean_model("NucBox_G3 Pro (G3 Pro-001)", "x"), ("NucBox G3 Pro", ""))
        self.assertEqual(clean.clean_model("Raspberry Pi 5 Model B Rev 1.1", "x")[0], "Raspberry Pi 5 Model B")
        self.assertEqual(clean.clean_model("", "lab-rack-GL-A1300-A60"), ("GL-A1300", "GL.iNet"))
        self.assertEqual(clean.clean_model("GL.iNet GL-A1300", "x"), ("GL-A1300", "GL.iNet"))
        self.assertEqual(clean.clean_os("Ubuntu 24.04.5 LTS", "rpi5_active"), "Ubuntu 24.04 LTS")

    def test_renamed_hardware_collapses_to_newest_report_using_eui64_macs(self):
        wifi = {"name": "wlan0", "up": True, "mac": "", "addresses": ["2001:db8::ba27:ebff:fe00:1234/64"]}
        cleaned = self.run_clean(
            [node("kit-old", "2026-01-01", [dict(wifi)]), node("kit-new", "2026-02-01", [dict(wifi)])], {})
        self.assertEqual(list(cleaned), ["kit-new"])
        self.assertEqual(cleaned["kit-new"]["interfaces"][0]["mac"], "b8:27:eb:00:12:34")

    def test_tailnet_state_sets_status_and_replaces_stale_primary(self):
        tail = {"name": "tailscale0", "up": True, "mac": "", "addresses": ["100.64.0.9/32"]}
        eth = {"name": "eth0", "up": True, "mac": "", "addresses": ["192.0.2.5/24"]}
        cleaned = self.run_clean([
            node("lab-rack-a", "2026-01-01", [dict(tail), dict(eth)], address="100.64.0.9"),
            node("lab-rack-b", "2026-01-01", [dict(tail), dict(eth)], address="hostname.example"),
            node("lab-router", "", [], address="192.0.2.1", group="openwrt"),
        ], {"lab-rack-a": {"TailscaleIPs": ["100.64.0.10", "fd7a:115c:a1e0::a"], "Online": True,
                           "DNSName": "lab-rack-a.example.ts.net."}})
        a, b, router = cleaned["lab-rack-a"], cleaned["lab-rack-b"], cleaned["lab-router"]
        self.assertEqual((a["status"], a["primary"], a["rack"]), ("active", "100.64.0.10/32", "Lab rack"))
        self.assertEqual(a["interfaces"][-1]["addresses"], ["100.64.0.10/32", "fd7a:115c:a1e0::a/128"])
        self.assertEqual(a["dns_names"], {"100.64.0.10": "lab-rack-a.example.ts.net",
                                          "fd7a:115c:a1e0::a": "lab-rack-a.example.ts.net"})
        self.assertEqual((b["status"], b["primary"]), ("offline", "192.0.2.5/24"))
        self.assertEqual([i["name"] for i in b["interfaces"]], ["eth0"])
        self.assertEqual((router["primary"], router["os"], router["rack"]), ("192.0.2.1/24", "OpenWrt", ""))

    def test_flashed_nodes_stay_planned_until_the_tailnet_knows_them(self):
        waiting = dict(node("lab-rack-a", "", []), planned=True, rack="Lab rack")
        joined = dict(node("lab-rack-b", "", []), planned=True)
        out = io.StringIO()
        with patch.object(clean, "tailnet_peers", return_value={
                    "lab-rack-b": {"TailscaleIPs": ["100.64.0.11"], "Online": False, "LastSeen": "2026-01-02"}}), \
                patch("sys.stdin", io.StringIO(json.dumps([waiting, joined]))), patch("sys.stdout", out), \
                redirect_stderr(io.StringIO()) as err:
            clean.main()
        cleaned = {n["name"]: n for n in json.loads(out.getvalue())}
        self.assertEqual((cleaned["lab-rack-a"]["status"], cleaned["lab-rack-a"]["rack"]), ("planned", "Lab rack"))
        self.assertEqual(cleaned["lab-rack-b"]["status"], "offline")
        self.assertNotIn("lab-rack-a", err.getvalue())

    def test_without_tailnet_status_reported_addresses_stay_and_unjoined_tailscale_goes(self):
        tail = {"name": "tailscale0", "up": True, "mac": "", "addresses": ["100.64.0.9/32"]}
        unjoined = {"name": "tailscale0", "up": False, "mac": "", "addresses": []}
        eth = {"name": "eth0", "up": True, "mac": "", "addresses": ["192.0.2.5/24"]}
        cleaned = self.run_clean([node("lab-rack-a", "2026-01-01", [dict(tail), dict(eth)]),
                                  node("lab-rack-b", "2026-01-01", [dict(unjoined), dict(eth)])], None)
        self.assertEqual(cleaned["lab-rack-a"]["interfaces"][0]["addresses"], ["100.64.0.9/32"])
        self.assertEqual([i["name"] for i in cleaned["lab-rack-b"]["interfaces"]], ["eth0"])


if __name__ == "__main__":
    unittest.main()
