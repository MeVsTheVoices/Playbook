"""Tests for the optional, one-way Kubernetes-to-NetBox inventory job."""

import base64
import datetime
import importlib.util
import io
import json
import stat
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from urllib.error import HTTPError
from urllib.parse import urlsplit
from unittest.mock import patch


SCRIPT = Path(__file__).resolve().parents[2] / "scripts" / "netbox_kubernetes_sync.py"
spec = importlib.util.spec_from_file_location("netbox_kubernetes_sync", SCRIPT)
syncer = importlib.util.module_from_spec(spec)
spec.loader.exec_module(syncer)

config_spec = importlib.util.spec_from_file_location(
    "netbox_kubernetes_kubeconfig", SCRIPT.with_name("netbox_kubernetes_kubeconfig.py")
)
kubeconfig_helper = importlib.util.module_from_spec(config_spec)
config_spec.loader.exec_module(kubeconfig_helper)


class FakeNetBox:
    def __init__(self, *, cluster=True):
        self.types = [{"id": 1, "slug": "kubernetes"}] if cluster else []
        self.clusters = [{"id": 2, "name": "rack", "type": {"id": 1}}] if cluster else []
        self.devices = {
            11: {"id": 11, "name": "alpha", "cluster": None},
            12: {"id": 12, "name": "bravo", "cluster": None},
        }
        self.etags = {11: 'W/"one"', 12: 'W/"two"'}
        self.writes = []

    def unique(self, path, **query):
        return self.types if path.endswith("cluster-types") else self.clusters

    def request(self, method, path, data=None, etag=None):
        if method == "GET":
            pk = int(path.split("/")[2])
            return self.devices[pk].copy(), self.etags[pk]
        self.writes.append((method, path, data, etag))
        if path == "virtualization/cluster-types/":
            self.types = [{"id": 1, **data}]
            return self.types[0], None
        if path == "virtualization/clusters/":
            self.clusters = [{"id": 2, **data, "type": {"id": data["type"]}}]
            return self.clusters[0], None
        pk = int(path.split("/")[2])
        self.devices[pk]["cluster"] = {"id": data["cluster"]}
        return self.devices[pk].copy(), None


CONFIG = {
    "cluster_name": "rack",
    "owner_id": 7,
    "nodes": {
        "alpha-123": {"id": 11, "name": "alpha"},
        "bravo-456": {"id": 12, "name": "bravo"},
    },
}


class KubernetesNetBoxSyncTests(unittest.TestCase):
    def test_creates_cluster_then_links_only_present_devices_conditionally(self):
        client = FakeNetBox(cluster=False)
        syncer.sync(CONFIG, client, {"alpha-123", "unmapped"})
        self.assertEqual(client.writes, [
            ("POST", "virtualization/cluster-types/", {"name": "Kubernetes", "slug": "kubernetes", "owner": 7}, None),
            ("POST", "virtualization/clusters/", {"name": "rack", "type": 1, "owner": 7}, None),
            ("PATCH", "dcim/devices/11/", {"cluster": 2}, 'W/"one"'),
        ])
        client.writes.clear()
        syncer.sync(CONFIG, client, {"alpha-123"})
        self.assertEqual(client.writes, [])

    def test_existing_link_is_a_no_op_and_missing_nodes_are_not_unlinked(self):
        client = FakeNetBox()
        client.devices[11]["cluster"] = {"id": 2}
        client.devices[12]["cluster"] = {"id": 2}
        syncer.sync(CONFIG, client, {"alpha-123"})
        self.assertEqual(client.writes, [])
        self.assertEqual(client.devices[12]["cluster"], {"id": 2})

    def test_conflict_prevents_all_writes(self):
        client = FakeNetBox()
        client.devices[12]["cluster"] = {"id": 99}
        with self.assertRaisesRegex(syncer.SyncError, "another cluster"):
            syncer.sync(CONFIG, client, {"alpha-123", "bravo-456"})
        self.assertEqual(client.writes, [])

    def test_wrong_device_name_or_invalid_etag_prevents_writes(self):
        for field in ("name", "missing-cluster", "missing", "wildcard"):
            with self.subTest(field=field):
                client = FakeNetBox(cluster=False)
                if field == "name":
                    client.devices[12]["name"] = "different"
                elif field == "missing-cluster":
                    del client.devices[12]["cluster"]
                else:
                    client.etags[12] = None if field == "missing" else "*"
                with self.assertRaises(syncer.SyncError):
                    syncer.sync(CONFIG, client, {"alpha-123", "bravo-456"})
                self.assertEqual(client.writes, [])

    def test_dry_run_never_writes(self):
        client = FakeNetBox(cluster=False)
        syncer.sync(CONFIG, client, {"alpha-123"}, dry_run=True)
        self.assertEqual(client.writes, [])

    def test_no_matching_nodes_prevents_cluster_creation(self):
        client = FakeNetBox(cluster=False)
        with self.assertRaisesRegex(syncer.SyncError, "No explicitly mapped"):
            syncer.sync(CONFIG, client, {"unknown"})
        self.assertEqual(client.writes, [])

    def test_ambiguous_cluster_prevents_writes(self):
        client = FakeNetBox()
        client.clusters.append({"id": 3, "name": "rack", "type": {"id": 1}})
        with self.assertRaisesRegex(syncer.SyncError, "Multiple NetBox clusters"):
            syncer.sync(CONFIG, client, {"alpha-123"})
        self.assertEqual(client.writes, [])

    def test_unexpected_created_cluster_is_not_used_for_device_links(self):
        client = FakeNetBox(cluster=False)
        original = client.request

        def request(method, path, data=None, etag=None):
            result, header = original(method, path, data, etag)
            if path == "virtualization/clusters/":
                result = {**result, "name": "unexpected"}
            return result, header

        with patch.object(client, "request", side_effect=request):
            with self.assertRaisesRegex(syncer.SyncError, "expected cluster"):
                syncer.sync(CONFIG, client, {"alpha-123"})
        self.assertFalse(any(method == "PATCH" for method, *_ in client.writes))

    def test_incomplete_pagination_metadata_is_rejected(self):
        with tempfile.TemporaryDirectory() as folder:
            token = Path(folder) / "token"
            token.write_text("example", encoding="utf-8")
            client = syncer.NetBox("https://netbox.example", token)
            with patch.object(client, "request", return_value=({"results": []}, None)):
                with self.assertRaisesRegex(syncer.SyncError, "paginated"):
                    client.unique("virtualization/clusters")

    def test_duplicate_device_mapping_is_rejected(self):
        config = {
            **CONFIG, "netbox_url": "https://netbox.example", "token_file": "/token", "kubeconfig": "/kubeconfig",
            "nodes": {"first": {"id": 11, "name": "alpha"}, "second": {"id": 11, "name": "alpha"}},
        }
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "config.json"
            path.write_text(json.dumps(config), encoding="utf-8")
            with self.assertRaisesRegex(syncer.SyncError, "different NetBox device"):
                syncer.load_config(path)

    def test_kubernetes_errors_do_not_become_empty_snapshots(self):
        with patch.object(syncer.subprocess, "run", side_effect=syncer.subprocess.TimeoutExpired("kubectl", 20)):
            with self.assertRaisesRegex(syncer.SyncError, "Cannot list"):
                syncer.kubernetes_nodes("/kubeconfig")

    def test_conflict_during_write_stops_remaining_links(self):
        client = FakeNetBox()
        original = client.request

        def request(method, path, data=None, etag=None):
            if method == "PATCH":
                raise syncer.SyncError("NetBox returned HTTP 412")
            return original(method, path, data, etag)

        with patch.object(client, "request", side_effect=request):
            with self.assertRaisesRegex(syncer.SyncError, "412"):
                syncer.sync(CONFIG, client, {"alpha-123", "bravo-456"})
        self.assertEqual(client.writes, [])

    def test_partial_failure_can_be_retried_without_rewriting_existing_link(self):
        client = FakeNetBox()
        original = client.request

        def request(method, path, data=None, etag=None):
            if method == "PATCH" and path.endswith("/12/"):
                raise syncer.SyncError("NetBox returned HTTP 412")
            return original(method, path, data, etag)

        with patch.object(client, "request", side_effect=request):
            with self.assertRaisesRegex(syncer.SyncError, "412"):
                syncer.sync(CONFIG, client, {"alpha-123", "bravo-456"})
        self.assertEqual(client.devices[11]["cluster"], {"id": 2})
        client.writes.clear()
        syncer.sync(CONFIG, client, {"alpha-123", "bravo-456"})
        self.assertEqual(client.writes, [
            ("PATCH", "dcim/devices/12/", {"cluster": 2}, 'W/"two"'),
        ])

    def test_patch_sends_etag_and_surfaces_http_conflicts(self):
        with tempfile.TemporaryDirectory() as folder:
            token = Path(folder) / "token"
            token.write_text("nbt_example", encoding="utf-8")
            client = syncer.NetBox("https://netbox.example", token)
            error = HTTPError("https://netbox.example/api/dcim/devices/11/", 412, "Conflict", {}, None)
            with patch.object(client.opener, "open", side_effect=error) as opened:
                with self.assertRaisesRegex(syncer.SyncError, "HTTP 412"):
                    client.request("PATCH", "dcim/devices/11/", {"cluster": 2}, 'W/"one"')
            request = opened.call_args.args[0]
            self.assertEqual(request.get_header("If-match"), 'W/"one"')
            self.assertEqual(json.loads(request.data), {"cluster": 2})

    def test_unsupported_version_is_rejected(self):
        with tempfile.TemporaryDirectory() as folder:
            token = Path(folder) / "token"
            token.write_text("example", encoding="utf-8")
            client = syncer.NetBox("https://netbox.example", token)
            for version in ("4.6.9", "4.7.7", "4.7.8-beta", None):
                with self.subTest(version=version), \
                        patch.object(client, "request", return_value=({"netbox-version": version}, None)):
                    with self.assertRaisesRegex(syncer.SyncError, "4.7.8"):
                        client.check_version()
            with patch.object(client, "request", return_value=({"netbox-version": "4.7.8"}, None)):
                client.check_version()

    def test_command_previews_applies_and_then_is_idempotent(self):
        state = {"cluster": None, "writes": []}

        def open_request(request, timeout):
            path = urlsplit(request.full_url).path
            method = request.get_method()
            if path == "/api/status/":
                result = {"netbox-version": "4.7.8"}
            elif path == "/api/virtualization/cluster-types/":
                result = {"results": [{"id": 1, "slug": "kubernetes"}], "next": None}
            elif path == "/api/virtualization/clusters/":
                result = {"results": [{"id": 2, "name": "rack", "type": {"id": 1}}], "next": None}
            elif path == "/api/dcim/devices/11/":
                if method == "PATCH":
                    self.assertEqual(request.get_header("If-match"), 'W/"one"')
                    self.assertEqual(json.loads(request.data), {"cluster": 2})
                    state["writes"].append(path)
                    state["cluster"] = {"id": 2}
                result = {"id": 11, "name": "alpha", "cluster": state["cluster"]}
            else:
                self.fail(f"Unexpected request: {method} {path}")
            response = io.BytesIO(json.dumps(result).encode())
            response.headers = {"ETag": 'W/"one"'}
            return response

        with tempfile.TemporaryDirectory() as directory:
            token = Path(directory) / "token"
            token.write_text("nbt_example", encoding="utf-8")
            config = Path(directory) / "config.json"
            config.write_text(json.dumps({
                **CONFIG, "netbox_url": "https://netbox.example", "token_file": str(token),
                "kubeconfig": "/kubeconfig", "nodes": {"alpha-123": CONFIG["nodes"]["alpha-123"]},
            }), encoding="utf-8")
            with patch.object(syncer, "build_opener", return_value=SimpleNamespace(open=open_request)), \
                    patch.object(syncer.subprocess, "run", return_value=SimpleNamespace(stdout="node/alpha-123\n")):
                with patch.object(syncer.sys, "argv", ["sync", "--config", str(config), "--dry-run"]):
                    self.assertEqual(syncer.main(), 0)
                self.assertEqual(state["writes"], [])
                for _ in range(2):
                    with patch.object(syncer.sys, "argv", ["sync", "--config", str(config)]):
                        self.assertEqual(syncer.main(), 0)
                self.assertEqual(state["writes"], ["/api/dcim/devices/11/"])

    def test_renewal_writes_only_the_restricted_identity(self):
        expiry = int((datetime.datetime.now(datetime.timezone.utc) + datetime.timedelta(days=1)).timestamp())
        claims = base64.urlsafe_b64encode(json.dumps({"exp": expiry}).encode()).decode().rstrip("=")
        token = f"header.{claims}.signature"
        source = {
            "clusters": [{"cluster": {"server": "https://127.0.0.1:6443", "certificate-authority-data": "CA"}}],
            "users": [{"user": {"token": "admin-secret"}}],
        }
        with tempfile.TemporaryDirectory() as folder, \
                patch.object(kubeconfig_helper.subprocess, "check_output",
                             side_effect=[json.dumps(source), token]):
            target = Path(folder) / "config"
            target.write_text("old", encoding="utf-8")
            expires = kubeconfig_helper.create_kubeconfig(target, "8760h")
            result = json.loads(target.read_text())
            self.assertEqual(result["users"][0]["user"]["token"], token)
            self.assertNotIn("admin-secret", target.read_text())
            self.assertEqual(stat.S_IMODE(target.stat().st_mode), 0o600)
            self.assertEqual(int(expires.timestamp()), expiry)

    def test_renewal_rejects_unverified_cluster_without_replacing_config(self):
        source = {"clusters": [{"cluster": {"server": "https://example", "insecure-skip-tls-verify": True}}]}
        with tempfile.TemporaryDirectory() as folder, \
                patch.object(kubeconfig_helper.subprocess, "check_output", return_value=json.dumps(source)):
            target = Path(folder) / "config"
            target.write_text("old", encoding="utf-8")
            with self.assertRaisesRegex(ValueError, "verified"):
                kubeconfig_helper.create_kubeconfig(target, "8760h")
            self.assertEqual(target.read_text(), "old")


if __name__ == "__main__":
    unittest.main()
