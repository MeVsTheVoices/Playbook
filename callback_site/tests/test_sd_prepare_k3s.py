from __future__ import annotations

from pathlib import Path
from unittest.mock import patch

try:
    from .test_support import BaseCallbackSiteTest
except ImportError:
    from test_support import BaseCallbackSiteTest
import routes.sd
import services.k3s_config
import services.network
import services.racks
import services.sd_prepare
import threading
try:
    from .test_support import patch_in
except ImportError:
    from test_support import patch_in
try:
    from .sd_script import read_sd_script
except ImportError:
    from sd_script import read_sd_script


class SdPrepareK3sTests(BaseCallbackSiteTest):
    def test_sd_prepare_endpoint_accepts_pi3bplus_profile(self) -> None:
        with patch_in("_ensure_prereqs", return_value=[]), patch("routes.sd._list_sd_devices", return_value=[{"path": "/dev/sdb", "identity": "a" * 64}]), patch.object(
            threading, "Thread"
        ) as thread_cls:
            response = self.client.post(
                "/api/sd/prepare",
                json={
                    "profile": "pi3bplus",
                    "hostname": "rack-node-3b-01",
                    "device": "/dev/sdb",
                    "confirm_device": "/dev/sdb", "device_identity": "a" * 64,
                    "ssh_public_key": "ssh-ed25519 AAAA",
                    "callback_url": "http://192.0.2.10:8088/api/cloud-init/callback",
                    "distribution": "k3s",
                    "cloud_init_options": {"k3s_config": "server: https://k3s.example.test:6443"},
                },
            )
        self.assertEqual(response.status_code, 200)
        payload = response.get_json()
        self.assertTrue(payload["ok"])
        job_id = payload.get("job_id")
        self.assertTrue(job_id)
        with services.sd_prepare.JOBS_LOCK:
            job = services.sd_prepare.JOBS.get(job_id)
            self.assertIsNotNone(job)
            request_payload = dict(job.get("request", {})) if job else {}
            services.sd_prepare.JOBS.pop(job_id, None)
        self.assertEqual(request_payload.get("profile"), "pi3bplus")
        thread_cls.assert_called_once()

    def test_sd_prepare_records_the_chosen_rack_and_rejects_unknown_racks(self) -> None:
        services.racks.RACKS_FILE.unlink(missing_ok=True)
        self.addCleanup(lambda: services.racks.RACKS_FILE.unlink(missing_ok=True))
        self.client.put("/api/racks", json={"default": "", "racks": [{"name": "Desk", "hostname_prefix": ""}]})
        payload = {
            "profile": "pi5", "hostname": "bench-node-01", "device": "/dev/sdb",
            "confirm_device": "/dev/sdb", "device_identity": "a" * 64, "ssh_public_key": "ssh-ed25519 AAAA",
            "callback_url": "http://192.0.2.10:8088/api/cloud-init/callback", "cloud_init_options": {},
        }
        with patch_in("_ensure_prereqs", return_value=[]), patch("routes.sd._list_sd_devices", return_value=[{"path": "/dev/sdb", "identity": "a" * 64}]), patch.object(
            threading, "Thread"
        ) as thread_cls:
            rejected = self.client.post("/api/sd/prepare", json={**payload, "rack": "Nowhere"})
            accepted = self.client.post("/api/sd/prepare", json={**payload, "rack": "Desk"})
        self.assertEqual(rejected.status_code, 400)
        self.assertIn("Unknown rack", rejected.get_json()["errors"][0])
        self.assertEqual(accepted.status_code, 200, accepted.get_json())
        thread_cls.assert_called_once()
        with services.sd_prepare.JOBS_LOCK:
            job = services.sd_prepare.JOBS.pop(accepted.get_json()["job_id"])
        self.assertEqual(job["request"]["rack"], "Desk")
        self.assertEqual(services.racks.node_rack("bench-node-01"), ("Desk", "assigned"))

    def test_sanitize_sd_prepare_payload_supports_k3s_distribution(self) -> None:
        cleaned = services.sd_prepare._sanitize_sd_prepare_payload(
            {
                "profile": "pi5",
                "hostname": "rack-node-k3s",
                "device": "/dev/sdb",
                "ssh_public_key": "ssh-ed25519 AAAA",
                "callback_url": "http://127.0.0.1:8088/api/cloud-init/callback",
                "distribution": "k3s",
                "cloud_init_options": {
                    "k3s_config": "# pragma: k3s-config-v1\nserver: https://control-plane.example:6443\n",
                },
                "ignored": "value",
            }
        )
        self.assertNotIn("ignored", cleaned)
        self.assertEqual(cleaned["distribution"], "k3s")
        self.assertIn("pragma: k3s-config-v1", cleaned["cloud_init_options"]["k3s_config"])

    def test_sanitize_sd_prepare_payload_autofills_k3s_config_when_missing(self) -> None:
        with patch.dict("os.environ", {"K3S_SERVER_HOST": ""}), patch.object(
            services.k3s_config, "K3S_API_ENDPOINT_DEFAULT", "https://k3s.example.test:6443"
        ):
            cleaned = services.sd_prepare._sanitize_sd_prepare_payload(
                {
                    "profile": "pi5",
                    "hostname": "rack-node-k3s",
                    "device": "/dev/sdb",
                    "ssh_public_key": "ssh-ed25519 AAAA",
                    "callback_url": "http://127.0.0.1:8088/api/cloud-init/callback",
                    "distribution": "k3s",
                    "cloud_init_options": {},
                }
            )
        self.assertEqual(cleaned["distribution"], "k3s")
        self.assertIn("k3s_config", cleaned["cloud_init_options"])
        self.assertIn("pragma: k3s-config-v1", cleaned["cloud_init_options"]["k3s_config"])
        self.assertIn("server: https://k3s.example.test:6443", cleaned["cloud_init_options"]["k3s_config"])

    def test_worker_requires_an_explicit_cluster_address_when_unconfigured(self) -> None:
        with patch.dict("os.environ", {"K3S_SERVER_HOST": ""}), patch.object(
            services.k3s_config, "K3S_API_ENDPOINT_DEFAULT", ""
        ):
            response = self.client.post("/api/sd/prepare", json={
                "profile": "pi5", "distribution": "k3s", "hostname": "rack-node",
                "device": "/dev/sdb", "confirm_device": "/dev/sdb", "device_identity": "a" * 64,
                "ssh_public_key": "ssh-ed25519 AAAA",
                "callback_url": "http://192.0.2.10:8088/api/cloud-init/callback",
            })
        self.assertEqual(response.status_code, 400)
        self.assertIn("A K3s worker needs", response.json["errors"][0])

    def test_default_k3s_config_server_host_env_override(self) -> None:
        with patch.dict("os.environ", {"K3S_SERVER_HOST": "control-plane.example"}, clear=False):
            self.assertIn("server: https://control-plane.example:6443", services.k3s_config._default_k3s_config("rack-node"))

    def test_sanitize_sd_prepare_payload_infers_k3s_from_config_block(self) -> None:
        cleaned = services.sd_prepare._sanitize_sd_prepare_payload(
            {
                "profile": "pi5",
                "hostname": "rack-node-k3s",
                "device": "/dev/sdb",
                "ssh_public_key": "ssh-ed25519 AAAA",
                "callback_url": "http://127.0.0.1:8088/api/cloud-init/callback",
                "distribution": "standard",
                "cloud_init_options": {
                    "k3s_config": "# pragma: k3s-config-v1\nserver: https://10.255.45.164:6443",
                },
            }
        )
        self.assertEqual(cleaned["distribution"], "k3s")

    def test_sanitize_sd_prepare_payload_uses_user_hostname_for_default_k3s_node_name(self) -> None:
        cleaned = services.sd_prepare._sanitize_sd_prepare_payload(
            {
                "profile": "pi5",
                "hostname": "rack-node-k3s",
                "device": "/dev/sdb",
                "ssh_public_key": "ssh-ed25519 AAAA",
                "callback_url": "http://127.0.0.1:8088/api/cloud-init/callback",
                "distribution": "k3s",
                "cloud_init_options": {},
            }
        )
        config = cleaned["cloud_init_options"]["k3s_config"]
        self.assertIn("node-name: rack-node-k3s", config)
        self.assertEqual(1, sum(1 for line in config.splitlines() if line.strip().lower().startswith("node-name:")))

    def test_default_callback_url_respects_explicit_port_env(self) -> None:
        with patch.dict("os.environ", {"CALLBACK_PUBLIC_HOST": "callback.example", "CALLBACK_PUBLIC_PORT": "9821"}, clear=False):
            self.assertEqual(services.network._default_callback_url(), "http://callback.example:9821/api/cloud-init/callback")

        with patch.dict("os.environ", {"CALLBACK_PUBLIC_URL": "http://callback.example:9821/api/cloud-init/callback"}, clear=False):
            self.assertEqual(services.network._default_callback_url(), "http://callback.example:9821/api/cloud-init/callback")

        with patch.dict("os.environ", {"PORT": "9821"}, clear=False):
            with patch_in("_detect_local_ip", return_value="10.255.45.164"):
                self.assertEqual(services.network._default_callback_url(), "http://10.255.45.164:9821/api/cloud-init/callback")

    def test_default_callback_url_preserves_scheme_from_public_host_url(self) -> None:
        with patch.dict("os.environ", {"CALLBACK_PUBLIC_HOST": "https://callback.example", "CALLBACK_PUBLIC_PORT": "9821"}, clear=False):
            self.assertEqual(services.network._default_callback_url(), "https://callback.example:9821/api/cloud-init/callback")

        with patch.dict("os.environ", {"CALLBACK_PUBLIC_HOST": "https://callback.example:9443"}, clear=False):
            self.assertEqual(services.network._default_callback_url(), "https://callback.example:9443/api/cloud-init/callback")

    def test_prepare_sd_script_uses_unique_k3s_node_ids(self) -> None:
        script_text = read_sd_script()
        self.assertIn('--with-node-id', script_text)
        self.assertIn('node-name: ${HOSTNAME}', script_text)

    def test_sanitize_sd_prepare_payload_removes_stale_node_identity(self) -> None:
        cleaned = services.sd_prepare._sanitize_sd_prepare_payload(
            {
                "profile": "pi5",
                "hostname": "rack-node-01",
                "device": "/dev/sdb",
                "ssh_public_key": "ssh-ed25519 AAAA",
                "callback_url": "http://127.0.0.1:8088/api/cloud-init/callback",
                "distribution": "k3s",
                "cloud_init_options": {
                    "k3s_config": "# pragma: k3s-config-v1\nserver: https://10.255.45.164:6443\ntoken: test\nnode-name: jd-shorty-rack-pi5-4gb-k3s-1\nnode-ip: 10.255.45.94\n",
                },
            }
        )
        config = cleaned["cloud_init_options"]["k3s_config"]
        self.assertIn("server: https://", config)
        self.assertIn("node-name: rack-node-01", config)
        self.assertNotIn("node-ip:", config)

    def test_prepare_sd_script_escapes_runtime_callback_payload_vars(self) -> None:
        script_text = read_sd_script()
        self.assertIn('/usr/local/bin/rack-callback-payload', script_text)
        self.assertIn('-d "\\${PAYLOAD_JSON}"', script_text)

    def test_prepare_sd_script_escapes_runtime_callback_assignments(self) -> None:
        # The final callback runs on the node via bash, sourcing the baked /etc/rack-node.env.
        # Rendered behavior is covered in test_sd_cloud_init_render; this pins the shape.
        script_text = read_sd_script()
        self.assertIn('. /etc/rack-node.env; SOURCE_IP="$(/usr/local/bin/rack-local-ip', script_text)
        self.assertIn('NODE_REPORT_B64="$(/usr/local/bin/rack-node-report', script_text)
        self.assertIn('/usr/local/bin/rack-callback-payload', script_text)
        self.assertIn('INSTANCE_ID="$INSTANCE_ID"', script_text)
        self.assertIn('HOSTNAME="$HOSTNAME"', script_text)
        self.assertIn('PROFILE="$PROFILE"', script_text)
        self.assertIn('SOURCE_IP="$SOURCE_IP"', script_text)
        self.assertIn('NODE_REPORT_B64="$NODE_REPORT_B64"', script_text)

    def test_prepare_sd_script_supports_pcie_boot_toggles(self) -> None:
        script_text = read_sd_script()
        self.assertIn('CLOUD_INIT_PCIEX1_ENABLE', script_text)
        self.assertIn('CLOUD_INIT_PCIEX1_GEN3', script_text)
        self.assertIn('dtparam=pciex1', script_text)
        self.assertIn('dtparam=pciex1_gen=3', script_text)
        self.assertIn('[[ "$PROFILE" == "pi5" && ( "${CLOUD_INIT_PCIEX1_ENABLE:-false}" == "true"', script_text)
        self.assertIn('[[ "$PROFILE" == "pi5" && "${CLOUD_INIT_USB_MAX_CURRENT_ENABLE:-false}" == "true" ]]', script_text)

    def test_prepare_sd_script_accepts_pi3bplus_profile(self) -> None:
        script_text = read_sd_script()
        self.assertIn('"$PROFILE" != "pi3bplus"', script_text)
        self.assertIn('PROFILE_ROLE="pi-3bplus"', script_text)
        self.assertIn('PROFILE_ROLE="pi4"', script_text)
        self.assertIn('--profile pi5|pi4|pi3bplus', script_text)

    def test_prepare_sd_script_installs_fancy_motd_packages(self) -> None:
        script_text = read_sd_script()
        self.assertIn('CLOUD_INIT_FANCY_MOTD="${CLOUD_INIT_FANCY_MOTD:-false}"', script_text)
        self.assertIn('- fortune-mod', script_text)
        self.assertIn('- cowsay', script_text)
        self.assertIn('- lolcat', script_text)

    def test_sd_options_profile_save_persists_distribution(self) -> None:
        save = self.client.post(
            "/api/sd/options-profiles",
            json={
                "name": "k3s-template-test",
                "description": "k3s profile",
                "distribution": "k3s",
                "pi_only": True,
                "options": {
                    "k3s_config": "# pragma: k3s-config-v1\nserver: https://10.255.45.164:6443",
                    "usb_max_current_enable": True,
                },
            },
        )
        self.assertEqual(save.status_code, 200)
        save_payload = save.get_json()
        self.assertTrue(save_payload["ok"])
        self.assertEqual(save_payload["profile"].get("distribution"), "k3s")
        self.assertTrue(save_payload["profile"].get("pi_only"))

        listing = self.client.get("/api/sd/options-profiles")
        self.assertEqual(listing.status_code, 200)
        profiles = listing.get_json().get("profiles", [])
        match = [p for p in profiles if p.get("name") == "k3s-template-test"]
        self.assertTrue(match)
        self.assertEqual(match[0].get("distribution"), "k3s")
        self.assertTrue(match[0].get("pi_only"))
