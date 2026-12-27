"""Automatic NetBox sync: the portal publishes cleaned inventory snapshots for netbox-sync."""

from __future__ import annotations

import json
import os
import stat
import sys
import tempfile
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

try:
    from .test_support import BaseCallbackSiteTest, patch_in
except ImportError:
    from test_support import BaseCallbackSiteTest, patch_in

import services.netbox_sync as netbox_sync
import services.terminal_checks
import services.terminal_facts as terminal_facts

NODES = [{"name": "node-a", "address": "192.0.2.10"}]


class NetBoxSyncTests(BaseCallbackSiteTest):
    def setUp(self) -> None:
        super().setUp()
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.folder = Path(folder.name)
        facts_file = patch.object(terminal_facts, "FACTS_FILE", self.folder / "terminal_facts.json")
        facts_file.start()
        self.addCleanup(facts_file.stop)
        state = patch.dict(netbox_sync._STATE, {"published_at": "", "checked_at": "", "error": ""})
        state.start()
        self.addCleanup(state.stop)
        self.addCleanup(netbox_sync._WAKE.clear)

    def enable(self) -> Path:
        directory = self.folder / "netbox-sync"
        env = patch.dict(os.environ, {"NETBOX_SYNC_DIR": str(directory), "NETBOX_SYNC_OWNER": "owner"})
        env.start()
        self.addCleanup(env.stop)
        return directory

    def test_disabled_without_sync_dir(self) -> None:
        with patch.dict(os.environ, {"NETBOX_SYNC_DIR": ""}):
            self.assertFalse(netbox_sync.publish())
            self.assertFalse(netbox_sync.request())
            self.assertFalse(netbox_sync.start())
            self.assertFalse(netbox_sync.status()["enabled"])
        self.assertFalse(netbox_sync._WAKE.is_set())

    def test_publishes_only_when_the_snapshot_changes(self) -> None:
        directory = self.enable()
        snapshot = [{"name": "node-a", "primary": "192.0.2.10/24"}]
        with patch.object(netbox_sync, "build_snapshot", side_effect=lambda: list(snapshot)):
            self.assertTrue(netbox_sync.publish())
            target = directory / "nodes.json"
            self.assertEqual(json.loads(target.read_text()), snapshot)
            # netbox-sync runs as another user and only needs to read it.
            self.assertEqual(stat.S_IMODE(target.stat().st_mode), 0o644)
            first = netbox_sync.status()["published_at"]
            os.utime(target, (0, 0))
            self.assertFalse(netbox_sync.publish())
            self.assertEqual(target.stat().st_mtime, 0)
            snapshot.append({"name": "node-b"})
            self.assertTrue(netbox_sync.publish())
        status = netbox_sync.status()
        self.assertEqual((status["enabled"], status["owner"], status["error"]), (True, "owner", ""))
        self.assertTrue(first and status["published_at"])

    def test_snapshot_is_the_cleaned_export(self) -> None:
        self.enable()
        export = [{"name": "node-a", "group": "x64_active", "address": "192.0.2.10", "reported_at": "",
                   "model": "", "vendor": "", "os": "", "interfaces": [
                       {"name": "eth0", "up": True, "mac": "02:00:00:00:00:10", "addresses": ["192.0.2.10/24"]}]}]
        original = netbox_sync._script

        def script(name):
            module = original(name)
            if name == "netbox_export_nodes":
                module.export_nodes = lambda: [dict(node) for node in export]
            if name == "netbox_clean_nodes":
                module.tailnet_peers = lambda: None
            return module

        with patch.object(netbox_sync, "_script", side_effect=script):
            nodes = netbox_sync.build_snapshot()
        self.assertEqual([node["name"] for node in nodes], ["node-a"])
        self.assertEqual(nodes[0]["primary"], "192.0.2.10/24")

    def test_applied_config_is_persisted_without_secrets_or_arbitrary_text(self) -> None:
        directory = self.enable()
        inputs = {
            "node_role": "control-plane", "server_token": "secret-token",
            "k3s_config": "password: secret", "node_ip": "100.64.0.9",
            "k3s_max_pods": "42", "k3s_taint": "true", "etcd_s3_access_key": "access-key",
        }
        self.assertTrue(netbox_sync.record_apply("node-a", "kubernetes", inputs))
        record = netbox_sync._applied_configs(directory)["node-a"]["kubernetes"]
        self.assertEqual(record["inputs"], {
            "node_role": "control-plane", "node_ip": "100.64.0.9",
            "k3s_max_pods": 42, "k3s_taint": True,
        })
        self.assertNotIn("secret", (directory / "applied-configs.json").read_text())
        self.assertEqual(stat.S_IMODE((directory / "applied-configs.json").stat().st_mode), 0o600)
        self.assertTrue(netbox_sync._WAKE.is_set())

    def test_published_inventory_contains_the_recorded_node_configuration(self) -> None:
        self.enable()
        netbox_sync.record_apply("node-a", "baseline", {"timezone": "Etc/UTC", "enable_fail2ban": "true"})
        node = {"name": "node-a", "address": "", "interfaces": []}
        export = SimpleNamespace(export_nodes=lambda: [node])
        clean = SimpleNamespace(clean_nodes=lambda nodes, peers, note: nodes, tailnet_peers=lambda: None)
        with patch.object(netbox_sync, "_script", side_effect=[export, clean]), \
             patch.object(netbox_sync, "tailnet_dns_names", return_value={}), \
             patch("services.node_state._load_node_provisioning", return_value={"results": {}}):
            snapshot = netbox_sync.build_snapshot()
        self.assertEqual(snapshot[0]["playbook_applied"]["baseline"]["inputs"],
                         {"timezone": "Etc/UTC", "enable_fail2ban": True})

    def test_retained_successful_applies_are_backfilled_but_not_checks(self) -> None:
        directory = self.enable()
        results = {"node-a": {
            "baseline": {"status": "ok", "mode": "apply", "checked_at": "2026-01-01T00:00:00+00:00",
                         "inputs": {"timezone": "Etc/UTC", "enable_fail2ban": "true"}},
            "tailscale": {"status": "ok", "mode": "check", "checked_at": "2026-01-01T00:00:00+00:00",
                          "inputs": {"enable_ssh": "true"}},
        }}
        with patch("services.node_state._load_node_provisioning", return_value={"results": results}):
            records = netbox_sync._applied_configs(directory)
        self.assertEqual(records["node-a"]["baseline"]["inputs"], {"timezone": "Etc/UTC", "enable_fail2ban": True})
        self.assertNotIn("tailscale", records["node-a"])
        with patch("services.node_state._load_node_provisioning", return_value={"results": {}}):
            self.assertEqual(netbox_sync._applied_configs(directory), records)

    def test_callback_sites_are_validated_and_empty_configuration_is_preserved(self) -> None:
        self.assertEqual(netbox_sync._safe_inputs("callback-sites", {
            "sites": "https://callbacks.example.net/api/cloud-init/callback\nhttp://100.64.0.7:8088",
        }), {"sites": ["https://callbacks.example.net", "http://100.64.0.7:8088"]})
        self.assertEqual(netbox_sync._safe_inputs("callback-sites", {"sites": ""}), {"sites": []})
        self.assertEqual(netbox_sync._safe_inputs("callback-sites", {
            "sites": "https://user:secret@callbacks.example.net",
        }), {})

    def test_newer_retained_apply_wins_over_older_persisted_record(self) -> None:
        directory = self.enable()
        netbox_sync.record_apply("node-a", "baseline", {"timezone": "Etc/UTC"})
        results = {"node-a": {"baseline": {
            "status": "ok", "mode": "apply", "checked_at": "2999-01-01T00:00:00+00:00",
            "inputs": {"timezone": "Europe/London"},
        }}}
        with patch("services.node_state._load_node_provisioning", return_value={"results": results}):
            records = netbox_sync._applied_configs(directory)
        self.assertEqual(records["node-a"]["baseline"]["inputs"]["timezone"], "Europe/London")

    def test_flashed_nodes_are_planned_until_they_report(self) -> None:
        from services import node_archive, planned_nodes
        with patch.object(planned_nodes, "PLANNED_FILE", self.folder / "planned.json"), \
                patch.object(node_archive, "ARCHIVE_FILE", self.folder / "archive.json"):
            for name, profile in (("node-a", "pi5"), ("node-b", "pi5"), ("node-c", "pi5")):
                planned_nodes.record(name, profile)
            node_archive.set_archived("node-c", True)
            export = netbox_sync._script("netbox_export_nodes")
            nodes = export.planned([{"name": "NODE-A"}])
            self.assertEqual([n["name"] for n in nodes], ["node-b"])
            self.assertTrue(nodes[0]["planned"] and nodes[0]["flashed_at"])
            self.assertEqual((nodes[0]["group"], nodes[0]["interfaces"]), ("rpi5_active", []))
            self.assertEqual(len(nodes[0]["pi_port_profile"]["ports"]), 15)
            # Once seen, node-a stays gone even if a later snapshot no longer lists it.
            self.assertEqual([n["name"] for n in export.planned([])], ["node-b"])
            node_archive.set_archived("node-c", False)
            self.assertEqual([n["name"] for n in export.planned([])], ["node-b", "node-c"])

    def test_tailnet_dns_names_must_resolve_to_the_nodes_own_address(self) -> None:
        node = {"name": "site-kit-echo", "address": "100.64.0.7", "interfaces": [
            {"name": "eth0", "addresses": ["192.0.2.7/24"]},
            {"name": "tailscale0", "addresses": ["100.64.0.7/32", "fd7a:115c:a1e0::7/128"]}]}
        # The tailnet name drops the "site-" prefix; another device answers to "echo".
        dns = {"site-kit-echo": "", "kit-echo": "100.64.0.7", "echo": "100.64.0.42"}
        with patch("services.network._configured_tailnet_suffix", return_value="example.ts.net"), \
                patch("services.network._magicdns_peer_ip", side_effect=lambda name: dns.get(name, "")):
            self.assertEqual(netbox_sync.tailnet_dns_names(node), {
                "100.64.0.7": "kit-echo.example.ts.net", "fd7a:115c:a1e0::7": "kit-echo.example.ts.net"})
            dns["kit-echo"] = "100.64.0.99"
            self.assertEqual(netbox_sync.tailnet_dns_names(node), {})
            self.assertEqual(netbox_sync.tailnet_dns_names({"name": "lan-only", "address": "host.example",
                                                            "interfaces": node["interfaces"][:1]}), {})

    def test_publish_errors_are_reported_and_the_loop_survives(self) -> None:
        self.enable()
        with patch.object(netbox_sync, "build_snapshot", side_effect=OSError("disk full")), \
                patch.object(netbox_sync._WAKE, "wait", side_effect=[False, SystemExit]), \
                self.assertLogs("services.netbox_sync", "ERROR"), self.assertRaises(SystemExit):
            netbox_sync._loop()
        self.assertEqual(netbox_sync.status()["error"], "disk full")

    def test_terminal_facts_queue_a_sync(self) -> None:
        self.enable()
        module = services.terminal_checks
        job_id = "netbox-sync-terminal-test"
        module.TEST_TERMINAL_JOBS[job_id] = {"status": "running", "check_id": "identity", "requested_host": "192.0.2.10", "resolved_host": "192.0.2.10"}
        self.addCleanup(module.TEST_TERMINAL_JOBS.pop, job_id, None)
        output = "node-a\\nops\\nLinux node-a 6.1.0 #1 SMP x86_64 GNU/Linux\\n"
        with patch_in("_node_ops_inventory_view", ["services.terminal_facts"], return_value=NODES):
            module._run_test_terminal_job(job_id, [sys.executable, "-c", f"print('{output}', end='')"])
        self.assertEqual(module.TEST_TERMINAL_JOBS[job_id]["facts_node"], "node-a")
        self.assertTrue(module.TEST_TERMINAL_JOBS[job_id]["netbox_sync_queued"])
        self.assertTrue(netbox_sync._WAKE.is_set())

    def test_node_facts_endpoint_reports_sync_status(self) -> None:
        self.enable()
        data = self.client.get("/api/nodes/facts?node=node-a").json
        self.assertEqual((data["netbox_sync"]["enabled"], data["netbox_sync"]["owner"]), (True, "owner"))
