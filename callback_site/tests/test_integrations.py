import json
import os
import subprocess
import sys
import tempfile
from pathlib import Path
from unittest.mock import patch

try:
    from .test_support import APP_DIR, BaseCallbackSiteTest, app
except ImportError:
    from test_support import APP_DIR, BaseCallbackSiteTest, app
from services import integrations, netbox_sync


class IntegrationChoicesTests(BaseCallbackSiteTest):
    def setUp(self):
        super().setUp()
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        path = Path(folder.name)
        self.enterContext(patch.object(integrations, "PREFERENCES_DIR", path / "integrations"))
        self.env = self.enterContext(patch.dict(os.environ, {
            "NETBOX_URL": "https://inventory.example.test", "NETBOX_API_TOKEN": "fixture",
            "NETBOX_SYNC_DIR": str(path / "sync"), "NETBOX_SYNC_OWNER": "inventory-operator",
        }))

    def test_choices_take_effect_across_sessions_and_gate_each_integration(self):
        self.assertEqual(self.client.post("/welcome", data={}).status_code, 303)
        other = app.test_client()
        for path in ("/kubernetes", "/api/kubernetes/summary", "/api/kubernetes/tailscale-operator",
                     "/api/kubernetes/rbac/bindings", "/api/activity/integrations/netbox"):
            self.assertEqual(other.get(path).status_code, 404, path)
        self.assertFalse(netbox_sync.status()["enabled"])
        with patch.object(netbox_sync, "request") as queue:
            response = other.post("/welcome", data={"kubernetes": "on", "netbox": "on", "netbox_sync": "on"})
        self.assertEqual(response.status_code, 303)
        queue.assert_called_once()
        self.assertTrue(netbox_sync.status()["enabled"])
        with patch("routes.kubernetes._kubernetes_local_summary", return_value={"connected": True}):
            self.assertEqual(self.client.get("/api/kubernetes/summary").json, {"connected": True})
        with patch("services.netbox.check_inventory") as check:
            self.assertTrue(self.client.get("/api/activity/integrations/netbox").json["available"])
        check.assert_called_once()

    def test_sync_cannot_be_enabled_without_lookup_and_an_importer(self):
        for form in ({"netbox_sync": "on"}, {"netbox": "on", "netbox_sync": "on"}):
            self.env["NETBOX_SYNC_OWNER"] = ""
            response = self.client.post("/welcome", data=form)
            self.assertEqual(response.status_code, 400)
            self.assertIn("Inventory sync requires", response.get_data(as_text=True))
        self.assertFalse((integrations.PREFERENCES_DIR / "choices.json").exists())

    def test_choices_require_sign_in_and_csrf(self):
        client = app.test_client(authenticated=False)
        self.assertEqual(client.get("/welcome").status_code, 302)
        self.assertEqual(client.post("/welcome", data={"netbox": "on"}).status_code, 401)
        self.assertEqual(self.client.post("/welcome", headers={"X-CSRF-Token": "invalid"}).status_code, 403)

    def test_operator_requires_both_integrations_and_checks_status_only_on_request(self):
        state = integrations.PREFERENCES_DIR / "choices.json"
        state.parent.mkdir()
        state.write_text('{"kubernetes": true, "netbox": true, "netbox_sync": false}')
        self.assertNotIn('id="netbox-operator"', self.client.get("/kubernetes").text)
        for form in ({"kubernetes": "on"}, {"netbox": "on"}):
            self.assertEqual(self.client.post("/welcome", data={**form, "netbox_operator": "on"}).status_code, 400)
        self.assertEqual(self.client.post("/welcome", data={
            "kubernetes": "on", "netbox": "on", "netbox_operator": "on",
        }).status_code, 303)
        deployment = ('{"metadata":{"generation":1},"spec":{"replicas":1},'
                      '"status":{"observedGeneration":1,"readyReplicas":1}}')
        resources = json.dumps({"items": [
            {"kind": "Prefix", "metadata": {"namespace": "netbox-operator", "name": "k3s-pods"},
             "spec": {"prefix": "10.42.0.0/16", "tenant": "Kubernetes"},
             "status": {"conditions": [{"type": "Ready", "status": "True"}]}},
            {"kind": "IpAddress", "metadata": {"namespace": "apps", "name": "web"},
             "spec": {"ipAddress": "192.0.2.5/32", "tenant": "Kubernetes"},
             "status": {"conditions": [{"type": "Ready", "status": "False", "message": "tenant not found"}]}},
        ]})
        with patch("routes.kubernetes._kubectl_client", return_value=["kubectl"]), \
             patch("routes.kubernetes._kubectl_command", side_effect=[deployment, resources]) as kube:
            self.assertIn('id="netbox-operator"', self.client.get("/kubernetes").text)
            kube.assert_not_called()
            page = self.client.get("/kubernetes?netbox_operator=status").text
            self.assertIn("1/1 replicas ready. Not ready: 1 of 2 IPAM objects.", page)
            self.assertIn("10.42.0.0/16", page)
            self.assertIn("tenant not found", page)
            self.client.post("/welcome", data={"kubernetes": "on"})
            kube.reset_mock()
            self.assertNotIn('id="netbox-operator"', self.client.get("/kubernetes?netbox_operator=status").text)
            kube.assert_not_called()

    def test_operator_shows_pending_claims_and_does_not_trust_stale_ready_conditions(self):
        self.client.post("/welcome", data={"kubernetes": "on", "netbox": "on", "netbox_operator": "on"})
        deployment = {"metadata": {"generation": 1}, "spec": {"replicas": 0}}
        resources = {"items": [
            {"kind": "IpAddressClaim", "metadata": {"namespace": "apps", "name": "web", "generation": 1},
             "spec": {"parentPrefix": "192.0.2.0/24"}},
            {"kind": "Prefix", "metadata": {"namespace": "apps", "name": "pool", "generation": 2},
             "spec": {"prefix": "192.0.2.0/24"},
             "status": {"id": 123, "conditions": [{"type": "Ready", "status": "True", "observedGeneration": 1}]}},
            {"kind": "IpRangeClaim", "metadata": {"namespace": "apps", "name": "range", "generation": 1},
             "spec": {"parentPrefix": "192.0.2.0/24", "size": 2},
             "status": {"ipRange": "192.0.2.1/32-192.0.2.2/32",
                        "conditions": [{"type": "Ready", "status": "True", "observedGeneration": 1}]}},
        ]}
        with patch("routes.kubernetes._kubectl_client", return_value=["kubectl"]), \
             patch("routes.kubernetes._kubectl_command", side_effect=[json.dumps(deployment), json.dumps(resources)]) as kube:
            page = self.client.get("/kubernetes?netbox_operator=status").text
        self.assertIn("ipaddressclaims.netbox.dev", kube.call_args.args[1][1])
        self.assertIn("Paused (zero desired replicas). Not ready: 2 of 3 IPAM objects.", page)
        self.assertIn("Not assigned", page)
        self.assertIn("Waiting for the latest revision", page)
        self.assertIn("<td>123</td>", page)
        self.assertIn("192.0.2.1/32-192.0.2.2/32", page)

    def test_operator_checkbox_tracks_both_prerequisites(self):
        self.browser_probe("/welcome", ["welcome.js"], "", """
const kubernetes = document.querySelector('[name=kubernetes]');
const netbox = document.querySelector('[name=netbox]');
const operator = document.querySelector('[name=netbox_operator]');
check(!operator.disabled, "both configured integrations permit the option");
operator.click();
netbox.click();
check(operator.disabled && !operator.checked, "turning off NetBox clears the operator");
netbox.click();
kubernetes.click();
check(operator.disabled, "NetBox alone is not enough");
""")

    def test_import_worker_checks_the_same_choices_file_before_writing(self):
        state = integrations.PREFERENCES_DIR / "choices.json"
        gate = APP_DIR.parent / "deployments/netbox/sync_enabled.py"

        def permits_import():
            return subprocess.run([sys.executable, str(gate), str(state)], capture_output=True, check=False)

        self.assertEqual(permits_import().returncode, 0, "missing choices preserves legacy owner opt-in")
        self.client.post("/welcome", data={"netbox": "on"})
        self.assertNotEqual(permits_import().returncode, 0, "read-only lookup must not import an existing snapshot")
        self.client.post("/welcome", data={"netbox": "on", "netbox_sync": "on"})
        self.assertEqual(permits_import().returncode, 0)
        state.write_text('{"netbox": true, "netbox_sync": "true"}')
        rejected = permits_import()
        self.assertNotEqual(rejected.returncode, 0)
        self.assertIn(b"import paused", rejected.stderr)
