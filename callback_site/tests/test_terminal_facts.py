"""Inventory facts collected from Node Terminal output and their NetBox export."""

from __future__ import annotations

import importlib.util
import sys
import tempfile
from pathlib import Path
from unittest.mock import patch

try:
    from .test_support import APP_DIR, BaseCallbackSiteTest, patch_in
except ImportError:
    from test_support import APP_DIR, BaseCallbackSiteTest, patch_in

import services.terminal_checks
import services.terminal_facts as terminal_facts

REMOTE_INVENTORY = """=== identity ===
node-a
ops
uid=1000(ops) gid=1000(ops)
Linux node-a 6.8.0-1068-raspi #72-Ubuntu SMP PREEMPT_DYNAMIC Sat Oct 31 01:15:25 UTC 2026 aarch64 aarch64 aarch64 GNU/Linux
 Static hostname: node-a
Operating System: Ubuntu 24.04.5 LTS
    Architecture: arm64
 Hardware Vendor: ExampleCo
  Hardware Model: Example_Board X
Device model: Example Board X Rev 1.1
Device serial: Default string

=== os-release ===
PRETTY_NAME="Ubuntu 24.04.5 LTS"
ID=ubuntu

=== memory ===
MemTotal:        4079576 kB

=== network ===
lo               UNKNOWN        127.0.0.1/8 ::1/128
eth0             UP             192.0.2.10/24 metric 100 2001:db8::5ee:1/64 fe80::1/64 2001:db8::10/64
wlan0            DOWN
tailscale0       UNKNOWN        100.64.0.10/32
cni0             UP             10.42.2.1/24
veth1234@if2     UP
br-0123456789ab  UP             172.25.0.1/24
lo               UNKNOWN        00:00:00:00:00:00 <LOOPBACK,UP,LOWER_UP>
eth0             UP             02:00:00:00:00:10 <BROADCAST,MULTICAST,UP,LOWER_UP>
wlan0            DOWN           02:00:00:00:00:11 <NO-CARRIER,BROADCAST,MULTICAST,UP>
default via 192.0.2.1 dev eth0 proto dhcp src 192.0.2.10 metric 100

=== temporary-ipv6 ===
eth0             UP             2001:db8::5ee:1/64

=== disks ===
NAME="loop0" TYPE="loop" SIZE="38.7M" MODEL="" SERIAL="" TRAN=""
NAME="sda" TYPE="disk" SIZE="64G" MODEL="VIRTUAL-DISK" SERIAL="beaf11" TRAN="iscsi"
NAME="mmcblk0" TYPE="disk" SIZE="238.8G" MODEL="" SERIAL="0x1234" TRAN="mmc"
NAME="nvme0n1" TYPE="disk" SIZE="119.2G" MODEL="Example NVMe 128GB" SERIAL="SN123" TRAN="nvme"

=== k3s-config ===
node-name: node-a
token: <redacted>
"""

NODES = [
    {"name": "node-a", "address": "192.0.2.10"},
    {"name": "node-b", "address": "192.0.2.20", "callback_source_ip": "192.0.2.21"},
]


class TerminalFactsTests(BaseCallbackSiteTest):
    def setUp(self) -> None:
        super().setUp()
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        facts_file = patch.object(terminal_facts, "FACTS_FILE", Path(folder.name) / "terminal_facts.json")
        facts_file.start()
        self.addCleanup(facts_file.stop)

    def test_remote_inventory_output_becomes_netbox_facts(self) -> None:
        facts = terminal_facts.extract("remote_inventory", REMOTE_INVENTORY)
        self.assertEqual(facts["hostname"], "node-a")
        self.assertEqual(facts["kernel"], "6.8.0-1068-raspi")
        self.assertEqual(facts["architecture"], "aarch64")
        self.assertEqual(facts["os"], "Ubuntu 24.04.5 LTS")
        self.assertEqual(facts["vendor"], "ExampleCo")
        self.assertEqual(facts["model"], "Example Board X Rev 1.1")
        self.assertNotIn("serial", facts)
        self.assertEqual(facts["memory_gib"], 3.9)
        self.assertEqual(facts["nvme"], "Example NVMe 128GB 119.2G")
        self.assertEqual([d["name"] for d in facts["disks"]], ["mmcblk0", "nvme0n1"])
        self.assertEqual(facts["interfaces"], [
            {"name": "eth0", "up": True, "mac": "02:00:00:00:00:10", "addresses": ["192.0.2.10/24", "2001:db8::10/64"]},
            {"name": "wlan0", "up": False, "mac": "02:00:00:00:00:11", "addresses": []},
            {"name": "tailscale0", "up": False, "mac": "", "addresses": ["100.64.0.10/32"]},
        ])
        self.assertNotIn("token", str(facts))

    def test_only_inventory_tasks_are_parsed(self) -> None:
        self.assertEqual(terminal_facts.extract("kube_nodes", REMOTE_INVENTORY), {})
        self.assertEqual(terminal_facts.extract("identity", "node-a\nops\nLinux node-a 6.1.0 #1 SMP x86_64 GNU/Linux\n"),
                         {"hostname": "node-a", "kernel": "6.1.0", "architecture": "x86_64"})

    def test_facts_go_to_the_node_the_machine_reports_and_accumulate(self) -> None:
        # Reached through node-b's address, but the machine says it is node-a.
        job = {"check_id": "remote_inventory", "stdout": REMOTE_INVENTORY, "requested_host": "192.0.2.20", "resolved_host": "192.0.2.20"}
        self.assertEqual(terminal_facts.record(job, NODES), "node-a")
        baseline = {"check_id": "service_baseline", "requested_host": "node-a", "resolved_host": "192.0.2.10",
                    "stdout": "running\neth0             UP             192.0.2.11/24\n"}
        self.assertEqual(terminal_facts.record(baseline, NODES), "node-a")
        entry = terminal_facts.for_node("NODE-A")
        eth0 = entry["facts"]["interfaces"][0]
        self.assertEqual(eth0, {"name": "eth0", "up": True, "mac": "02:00:00:00:00:10", "addresses": ["192.0.2.11/24"]})
        self.assertEqual(entry["facts"]["os"], "Ubuntu 24.04.5 LTS")
        self.assertEqual(entry["last_check"], "service_baseline")
        self.assertGreaterEqual(entry["observed_at"]["interfaces"], entry["observed_at"]["os"])

    def test_unmatched_or_ambiguous_hosts_store_nothing(self) -> None:
        disks = {"check_id": "block_devices", "stdout": REMOTE_INVENTORY.split("=== disks ===")[0] + "=== disks ===\n" +
                 'NAME="nvme0n1" TYPE="disk" SIZE="1T" MODEL="X" SERIAL="Y" TRAN="nvme"\n'}
        self.assertEqual(terminal_facts.record({**disks, "requested_host": "198.51.100.9"}, NODES), "")
        twins = NODES + [{"name": "node-c", "address": "192.0.2.21"}]
        self.assertEqual(terminal_facts.record({**disks, "requested_host": "192.0.2.21"}, twins), "node-c")
        self.assertEqual(terminal_facts.record({**disks, "requested_host": "192.0.2.21"}, NODES), "")
        self.assertEqual(sorted(terminal_facts.load()), ["node-c"])

    def test_addresses_seen_on_a_node_identify_it_later(self) -> None:
        terminal_facts.record({"check_id": "remote_inventory", "stdout": REMOTE_INVENTORY}, NODES)
        disks = {"check_id": "block_devices", "stdout": '=== disks ===\nNAME="sdb" TYPE="disk" SIZE="1T" MODEL="X" SERIAL="Y" TRAN="usb"\n'}
        # The tailnet address is not in Node Ops, but node-a reported it on tailscale0.
        self.assertEqual(terminal_facts.record({**disks, "requested_host": "100.64.0.10"}, NODES), "node-a")
        self.assertEqual(terminal_facts.for_node("node-a")["facts"]["disks"][0]["name"], "sdb")
        self.assertEqual(terminal_facts.record({**disks, "requested_host": "100.64.0.10"}, NODES[1:]), "")

    def test_finished_terminal_job_records_facts_before_completing(self) -> None:
        module = services.terminal_checks
        job_id = "facts-terminal-test"
        module.TEST_TERMINAL_JOBS[job_id] = {"status": "running", "check_id": "identity", "requested_host": "192.0.2.10", "resolved_host": "192.0.2.10"}
        self.addCleanup(module.TEST_TERMINAL_JOBS.pop, job_id, None)
        output = "node-a\\nops\\nLinux node-a 6.1.0 #1 SMP x86_64 GNU/Linux\\n"
        with patch_in("_node_ops_inventory_view", ["services.terminal_facts"], return_value=NODES):
            module._run_test_terminal_job(job_id, [sys.executable, "-c", f"print('{output}', end='')"])
        self.assertEqual(module.TEST_TERMINAL_JOBS[job_id]["status"], "completed")
        self.assertEqual(module.TEST_TERMINAL_JOBS[job_id]["facts_node"], "node-a")
        self.assertEqual(terminal_facts.for_node("node-a")["facts"]["architecture"], "x86_64")

    def test_node_facts_endpoint(self) -> None:
        terminal_facts.record({"check_id": "remote_inventory", "stdout": REMOTE_INVENTORY}, NODES)
        data = self.client.get("/api/nodes/facts?node=node-a").json
        self.assertEqual(data["collected"]["facts"]["vendor"], "ExampleCo")
        self.assertIsNone(self.client.get("/api/nodes/facts?node=node-b").json["collected"])
        self.assertEqual(self.client.get("/api/nodes/facts?node=bad name").status_code, 400)
        page = self.client.get("/nodes").get_data(as_text=True)
        self.assertIn('id="node-facts"', page)

    def test_netbox_export_prefers_newer_terminal_facts(self) -> None:
        spec = importlib.util.spec_from_file_location("netbox_export_nodes", APP_DIR.parent / "scripts" / "netbox_export_nodes.py")
        export = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(export)
        observed = {
            "facts": {"os": "Ubuntu 24.04.5 LTS", "vendor": "ExampleCo", "model": "Old Model", "nvme": "Example NVMe 119.2G",
                      "interfaces": [{"name": "eth0", "up": True, "mac": "02:00:00:00:00:10", "addresses": ["192.0.2.11/24"]},
                                     {"name": "cni0", "up": True, "mac": "", "addresses": ["10.42.0.1/24"]}]},
            "observed_at": {"os": "2026-12-01T00:00:00+00:00", "vendor": "2026-12-01T00:00:00+00:00",
                            "model": "2026-01-01T00:00:00+00:00", "nvme": "2026-12-01T00:00:00+00:00",
                            "interfaces": "2026-12-01T00:00:00+00:00"},
            "updated_at": "2026-12-01T00:00:00+00:00",
        }
        node = {"model": "Report Model", "vendor": "", "serial": "", "architecture": "aarch64", "memory_gib": 3.9,
                "nvme": "present", "os": "Ubuntu 22.04 LTS", "reported_at": "2026-06-01T00:00:00+00:00",
                "interfaces": [{"name": "eth0", "up": True, "mac": "", "addresses": ["192.0.2.10/24"]}]}
        result = export.with_terminal_facts(node, observed)
        self.assertEqual(result["os"], "Ubuntu 24.04.5 LTS")
        self.assertEqual(result["vendor"], "ExampleCo")
        self.assertEqual(result["model"], "Report Model")
        self.assertEqual(result["nvme"], "Example NVMe 119.2G")
        self.assertEqual(result["interfaces"], [{"name": "eth0", "up": True, "mac": "02:00:00:00:00:10", "addresses": ["192.0.2.11/24"]}])
        self.assertEqual(result["reported_at"], "2026-12-01T00:00:00+00:00")

        stale = dict(observed, observed_at={k: "2026-01-01T00:00:00+00:00" for k in observed["observed_at"]})
        node = {"model": "", "vendor": "", "serial": "", "architecture": "", "memory_gib": None, "nvme": "", "os": "Ubuntu 22.04 LTS",
                "reported_at": "2026-06-01T00:00:00+00:00", "interfaces": [{"name": "eth0", "up": True, "mac": "", "addresses": ["192.0.2.10/24"]}]}
        result = export.with_terminal_facts(node, stale)
        self.assertEqual(result["os"], "Ubuntu 22.04 LTS")
        self.assertEqual(result["model"], "Old Model")
        self.assertEqual(result["interfaces"][0]["addresses"], ["192.0.2.10/24"])
        self.assertEqual(result["interfaces"][0]["mac"], "02:00:00:00:00:10")

        # A router's switch port shares br-lan's MAC; the bridge (not exported) stands for it.
        router = {"facts": {"interfaces": [
            {"name": "eth0", "up": True, "mac": "02:00:00:00:00:20", "addresses": []},
            {"name": "eth1", "up": True, "mac": "02:00:00:00:00:21", "addresses": ["192.0.2.30/24"]},
            {"name": "br-lan", "up": True, "mac": "02:00:00:00:00:20", "addresses": ["198.51.100.1/24"]},
            {"name": "wlan0", "up": True, "mac": "02:00:00:00:00:22", "addresses": []}]},
            "observed_at": {"interfaces": "2026-12-01T00:00:00+00:00"}, "updated_at": "2026-12-01T00:00:00+00:00"}
        node = {k: "" for k in ("model", "vendor", "serial", "architecture", "nvme", "os")}
        node.update(memory_gib=None, reported_at="", interfaces=[])
        self.assertEqual([i["name"] for i in export.with_terminal_facts(node, router)["interfaces"]], ["eth1", "wlan0"])

    def test_netbox_export_includes_model_specific_pi_connectors(self) -> None:
        spec = importlib.util.spec_from_file_location("netbox_export_nodes", APP_DIR.parent / "scripts" / "netbox_export_nodes.py")
        export = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(export)

        pi5 = export.pi_port_profile("Raspberry Pi 5 Model B (4 GB)")
        pi4 = export.pi_port_profile("", "rpi4_active")
        pi3 = export.pi_port_profile("Raspberry Pi 3 Model B Plus")
        self.assertEqual(len(pi5["ports"]), 15)
        self.assertEqual(len(pi4["ports"]), 13)
        self.assertEqual(len(pi3["ports"]), 12)
        self.assertEqual([iface["name"] for iface in pi5["interfaces"]], ["eth0", "wlan0"])
        self.assertIsNone(export.pi_port_profile("NucBox G3 Pro", "linux_x64_active"))
