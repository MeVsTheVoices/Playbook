"""Session-scoped cloud-init restore without exposing stored credentials."""

import json
import os
import subprocess
import tempfile
import time
from pathlib import Path
from unittest.mock import patch

from test_support import BaseCallbackSiteTest, app, patch_in
from services import sd_profile_sessions, sd_profiles
from services.sd_prepare import JOBS, JOBS_LOCK


class SdProfileSessionTests(BaseCallbackSiteTest):
    def setUp(self):
        super().setUp()
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        root = Path(directory.name)
        for module, name, value in (
            (sd_profile_sessions, "SESSION_DIR", root / "sessions"),
            (sd_profiles, "SD_OPTION_PROFILES_FILE", root / "profiles.json"),
            (sd_profiles, "SD_OPTION_PROFILE_STATE_FILE", root / "preferred.json"),
        ):
            guard = patch.object(module, name, value)
            guard.start()
            self.addCleanup(guard.stop)
        self.credentials = {
            "tailscale_auth_key": "tskey-auth-session-proof",
            "toolkit_wifi_password": "session-wifi-proof",
            "toolkit_terminal_password_hash": "$6$salt$" + "A" * 86,
            "password": "session-login-proof",
            "telegraf_influx_token": "session-influx-proof",
            "wifi_psk": "general-wifi-proof",
            "wifi_networks": json.dumps([{"ssid": "backup", "password": "backup-wifi-proof"}]),
        }

    def save(self, name="session-proof", options=None, **extra):
        return self.client.post("/api/sd/options-profiles", json={
            "name": name, "profile": "network-toolkit",
            "options": options if options is not None else {**self.credentials, "timezone": "UTC"},
            **extra,
        })

    def test_same_browser_tabs_restore_masks_other_browser_does_not(self):
        response = self.save()
        self.assertEqual(response.status_code, 200)
        cookie = self.client.get_cookie(sd_profile_sessions.SESSION_COOKIE)
        self.assertTrue(cookie.http_only)
        self.assertEqual(cookie.same_site, "Strict")
        self.assertIsNone(cookie.expires)
        other_tab = app.test_client()
        other_tab.set_cookie(sd_profile_sessions.SESSION_COOKIE, cookie.value)
        state = other_tab.get("/api/sd/options-profiles").get_json()
        self.assertEqual(state["selected_profile"], "session-proof")
        profile = state["profiles"][0]
        for key in self.credentials:
            self.assertEqual(profile["options"][key], "__CONFIGURED__")
        other_browser = app.test_client()
        isolated = other_browser.get("/api/sd/options-profiles").get_json()
        self.assertEqual(isolated["selected_profile"], "")
        for key in self.credentials:
            self.assertNotIn(key, isolated["profiles"][0]["options"])
        for secret in self.credentials.values():
            self.assertNotIn(secret, json.dumps(state))
            self.assertNotIn(secret, json.dumps(response.get_json()))
            self.assertNotIn(secret, self.client.get("/").get_data(as_text=True))
            self.assertNotIn(secret, sd_profiles.SD_OPTION_PROFILES_FILE.read_text())
        path = next(sd_profile_sessions.SESSION_DIR.glob("*.json"))
        self.assertEqual(json.loads(path.read_text())["credentials"]["session-proof"], self.credentials)
        if os.name != "nt":
            self.assertEqual(path.stat().st_mode & 0o777, 0o600)
            self.assertEqual(path.parent.stat().st_mode & 0o777, 0o700)

    def test_selection_is_per_browser_and_reset_does_not_delete_credentials(self):
        self.save("first")
        self.save("second")
        self.assertEqual(self.client.post("/api/sd/options-profiles/session", json={"name": "first"}).status_code, 200)
        self.assertEqual(self.client.get("/api/sd/options-profiles").get_json()["selected_profile"], "first")
        self.client.post("/api/sd/options-profiles/session", json={"name": ""})
        state = self.client.get("/api/sd/options-profiles").get_json()
        self.assertEqual(state["selected_profile"], "")
        first = next(item for item in state["profiles"] if item["name"] == "first")
        self.assertEqual(first["options"]["tailscale_auth_key"], "__CONFIGURED__")

    def test_replace_clear_and_save_as_preserve_private_credentials(self):
        self.save()
        self.assertEqual(self.save(options={"timezone": "Europe/London"}).status_code, 200)
        masked = {key: "__CONFIGURED__" for key in self.credentials}
        response = self.save("copy-proof", options=masked, secret_source_profile="session-proof")
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.get_json()["profile"]["options"]["tailscale_auth_key"], "__CONFIGURED__")
        response = self.save("copy-proof", options={"tailscale_auth_key": "tskey-auth-replaced-proof"}, clear_secret_options=["toolkit_wifi_password"])
        self.assertEqual(response.status_code, 200)
        public = response.get_json()["profile"]["options"]
        self.assertNotIn("toolkit_wifi_password", public)
        private = json.loads(next(sd_profile_sessions.SESSION_DIR.glob("*.json")).read_text())["credentials"]["copy-proof"]
        self.assertEqual(private["tailscale_auth_key"], "tskey-auth-replaced-proof")
        self.assertNotIn("toolkit_wifi_password", private)

    def assert_password_matches(self, password, password_hash):
        self.assertRegex(password_hash, r"^\$6\$[./A-Za-z0-9]{1,16}\$[./A-Za-z0-9]{86}$")
        candidate = subprocess.run(
            ["openssl", "passwd", "-6", "-salt", password_hash.split("$")[2], "-stdin"],
            input=password.encode("utf-8"), capture_output=True, check=True,
        ).stdout.decode("ascii").strip()
        self.assertEqual(candidate, password_hash)

    def test_terminal_password_is_hashed_before_saving_or_copying(self):
        password = "  portal-\u00e9-password-test  "
        response = self.save(options={"toolkit_terminal_password": password})
        self.assertEqual(response.status_code, 200, response.get_json())
        masked = {"toolkit_terminal_password_hash": "__CONFIGURED__"}
        self.assertEqual(response.get_json()["profile"]["options"], masked)
        path = next(sd_profile_sessions.SESSION_DIR.glob("*.json"))
        raw_session = path.read_text()
        password_hash = json.loads(raw_session)["credentials"]["session-proof"]["toolkit_terminal_password_hash"]
        self.assert_password_matches(password, password_hash)
        self.assertNotIn("portal-", raw_session)
        template = sd_profiles.SD_OPTION_PROFILES_FILE.read_text()
        self.assertNotIn("toolkit_terminal_password", template)
        self.assertNotIn(password_hash, template)
        response = self.save("copy-proof", options=masked, secret_source_profile="session-proof")
        self.assertEqual(response.status_code, 200)
        self.assertEqual(json.loads(path.read_text())["credentials"]["copy-proof"],
                         {"toolkit_terminal_password_hash": password_hash})

    def test_invalid_terminal_password_or_hash_failure_does_not_save(self):
        for password in ("", "test\nsecond-line", "test\0ignored", "\u00e9" * 129):
            with self.subTest(password=password):
                response = self.save(options={"toolkit_terminal_password": password})
                self.assertEqual(response.status_code, 400)
        with patch("services.sd_prepare.subprocess.run", side_effect=FileNotFoundError):
            response = self.save(options={"toolkit_terminal_password": "terminal-password-test"})
        self.assertEqual(response.status_code, 500)
        self.assertIn("Unable to hash", response.get_json()["error"])
        self.assertFalse(sd_profiles.SD_OPTION_PROFILES_FILE.exists())
        self.assertFalse(sd_profile_sessions.SESSION_DIR.exists())

    def test_prepare_resolves_credentials_before_validation_and_redacts_job(self):
        self.save()
        payload = {
            "profile": "pi5", "hostname": "session-prepare-proof", "device": "/dev/sdb",
            "confirm_device": "/dev/sdb", "device_identity": "a" * 64,
            "ssh_public_key": "ssh-ed25519 AAAA proof", "callback_url": "http://192.0.2.1:8088/api/cloud-init/callback",
            "sd_options_profile": "session-proof",
            "cloud_init_options": {"tailscale_auth_key": "__CONFIGURED__"},
        }
        with patch_in("_ensure_prereqs", return_value=[]), patch("routes.sd._list_sd_devices", return_value=[{"path": "/dev/sdb", "identity": "a" * 64}]), patch("routes.sd.threading.Thread") as worker:
            response = self.client.post("/api/sd/prepare", json=payload)
            self.assertEqual(response.status_code, 200)
            resolved = worker.call_args.kwargs["args"][1]
            self.assertEqual(resolved["cloud_init_options"]["tailscale_auth_key"], self.credentials["tailscale_auth_key"])
            job_id = response.get_json()["job_id"]
            with JOBS_LOCK:
                self.assertNotIn(self.credentials["tailscale_auth_key"], json.dumps(JOBS[job_id]))
                JOBS.pop(job_id)
        other = app.test_client()
        with patch_in("_ensure_prereqs", return_value=[]), patch("routes.sd.threading.Thread") as worker:
            response = other.post("/api/sd/prepare", json=payload)
            self.assertEqual(response.status_code, 400)
            worker.assert_not_called()

    def test_toolkit_masked_keys_are_resolved_before_required_checks(self):
        from test_network_toolkit import OPTIONS
        self.assertEqual(self.save(options=OPTIONS).status_code, 200)
        restored = self.client.get("/api/sd/options-profiles").get_json()["profiles"][0]["options"]
        payload = {
            "profile": "network-toolkit", "hostname": "toolkit-session-proof", "device": "/dev/sdb",
            "confirm_device": "/dev/sdb", "device_identity": "a" * 64,
            "ssh_public_key": "ssh-ed25519 AAAA proof", "callback_url": "http://192.0.2.1:8088/api/cloud-init/callback",
            "sd_options_profile": "session-proof", "cloud_init_options": restored,
        }
        with patch_in("_ensure_prereqs", return_value=[]), patch("routes.sd._list_sd_devices", return_value=[{"path": "/dev/sdb", "identity": "a" * 64}]), patch("routes.sd.threading.Thread") as worker:
            response = self.client.post("/api/sd/prepare", json=payload)
        self.assertEqual(response.status_code, 200, response.get_json())
        resolved = worker.call_args.kwargs["args"][1]["cloud_init_options"]
        for key in ("tailscale_auth_key", "toolkit_terminal_password_hash", "toolkit_wifi_password"):
            self.assertEqual(resolved[key], OPTIONS[key])
        with JOBS_LOCK:
            JOBS.pop(response.get_json()["job_id"])

        password = "  direct-write-password-test  "
        restored.pop("toolkit_terminal_password_hash")
        restored["toolkit_terminal_password"] = password
        with patch_in("_ensure_prereqs", return_value=[]), patch("routes.sd._list_sd_devices", return_value=[{"path": "/dev/sdb", "identity": "a" * 64}]), patch("routes.sd.threading.Thread") as worker:
            response = self.client.post("/api/sd/prepare", json=payload)
        self.assertEqual(response.status_code, 200, response.get_json())
        resolved = worker.call_args.kwargs["args"][1]["cloud_init_options"]
        self.assertNotIn("toolkit_terminal_password", resolved)
        self.assert_password_matches(password, resolved["toolkit_terminal_password_hash"])
        with JOBS_LOCK:
            job = JOBS.pop(response.get_json()["job_id"])
        self.assertNotIn("toolkit_terminal_password", json.dumps(job))

    def test_auto_generated_profile_retains_credentials_for_session(self):
        payload = {
            "profile": "pi5", "hostname": "session-generated-proof", "device": "/dev/sdb",
            "confirm_device": "/dev/sdb", "device_identity": "a" * 64,
            "ssh_public_key": "ssh-ed25519 AAAA proof", "callback_url": "http://192.0.2.1:8088/api/cloud-init/callback",
            "cloud_init_options": {"tailscale_auth_key": self.credentials["tailscale_auth_key"]},
        }
        with patch_in("_ensure_prereqs", return_value=[]), patch("routes.sd._list_sd_devices", return_value=[{"path": "/dev/sdb", "identity": "a" * 64}]), patch("routes.sd.threading.Thread"):
            response = self.client.post("/api/sd/prepare", json=payload)
        self.assertEqual(response.status_code, 200)
        state = self.client.get("/api/sd/options-profiles").get_json()
        self.assertTrue(state["selected_profile"].startswith("generated-session-generated-proof-"))
        self.assertEqual(state["profiles"][0]["options"]["tailscale_auth_key"], "__CONFIGURED__")
        with JOBS_LOCK:
            JOBS.pop(response.get_json()["job_id"])

    def test_missing_mask_source_and_invalid_session_requests_fail_explicitly(self):
        self.assertEqual(self.save(options={"tailscale_auth_key": "__CONFIGURED__"}).status_code, 400)
        for payload in ([], {}, {"name": 1}, {"unknown": ""}):
            self.assertEqual(self.client.post("/api/sd/options-profiles/session", json=payload).status_code, 400)
        self.assertEqual(self.client.post("/api/sd/options-profiles/session", json={"name": "unknown"}).status_code, 404)
        self.assertEqual(self.save(clear_secret_options=["timezone"]).status_code, 400)

    def test_ssh_key_selection_shared_with_tabs_but_not_other_sessions(self):
        key_dir = sd_profile_sessions.SESSION_DIR.parent / "keys"
        key_dir.mkdir()
        (key_dir / "session-key.pub").write_text("ssh-ed25519 AAAA proof")
        with patch("routes.sd.KEYS_DIR", key_dir):
            response = self.client.post("/api/sd/options-profiles/session", json={"ssh_key_name": "session-key"})
            self.assertEqual(response.status_code, 200)
        cookie = self.client.get_cookie(sd_profile_sessions.SESSION_COOKIE)
        tab = app.test_client()
        tab.set_cookie(sd_profile_sessions.SESSION_COOKIE, cookie.value)
        self.assertEqual(tab.get("/api/sd/options-profiles").get_json()["ssh_key_name"], "session-key")
        self.assertEqual(app.test_client().get("/api/sd/options-profiles").get_json()["ssh_key_name"], "")

    def test_delete_forgets_current_session_selection_and_credentials(self):
        self.save()
        self.assertEqual(self.client.delete("/api/sd/options-profiles/session-proof").status_code, 200)
        state = json.loads(next(sd_profile_sessions.SESSION_DIR.glob("*.json")).read_text())
        self.assertEqual(state["selected_profile"], "")
        self.assertNotIn("session-proof", state["credentials"])

    def test_idle_sessions_expire_and_are_deleted(self):
        self.save()
        path = next(sd_profile_sessions.SESSION_DIR.glob("*.json"))
        stale = time.time() - sd_profile_sessions.SESSION_IDLE_TTL_SECONDS - 60
        other = sd_profile_sessions.SESSION_DIR / f"{'b' * 64}.json"
        leftover = sd_profile_sessions.SESSION_DIR / f"{'c' * 64}.json.x1y2.tmp"
        unrelated = sd_profile_sessions.SESSION_DIR / "notes.json"
        for extra in (other, leftover, unrelated):
            extra.write_text("{}")
            os.utime(extra, (stale, stale))
        os.utime(path, (stale, stale))
        state = self.client.get("/api/sd/options-profiles").get_json()
        self.assertEqual(state["selected_profile"], "")
        self.assertNotIn("tailscale_auth_key", state["profiles"][0]["options"])
        self.assertFalse(path.exists())
        self.assertFalse(other.exists())
        self.assertFalse(leftover.exists())
        self.assertTrue(unrelated.exists())

    def test_using_a_session_keeps_it_alive(self):
        self.save()
        path = next(sd_profile_sessions.SESSION_DIR.glob("*.json"))
        nearly = time.time() - sd_profile_sessions.SESSION_IDLE_TTL_SECONDS + 60
        os.utime(path, (nearly, nearly))
        state = self.client.get("/api/sd/options-profiles").get_json()
        self.assertEqual(state["selected_profile"], "session-proof")
        self.assertGreater(path.stat().st_mtime, nearly + 30)

    def test_corrupt_or_unwritable_session_never_returns_success(self):
        self.save()
        path = next(sd_profile_sessions.SESSION_DIR.glob("*.json"))
        path.write_text("{")
        with self.assertLogs(level="ERROR"):
            response = self.client.get("/api/sd/options-profiles")
        self.assertEqual(response.status_code, 500)
        self.assertEqual(path.read_text(), "{")
        path.unlink()
        with patch("services.sd_profile_sessions._atomic_write_text", side_effect=OSError("Disk full")), self.assertLogs(level="ERROR"):
            response = self.client.post("/api/sd/options-profiles/session", json={"name": ""})
        self.assertEqual(response.status_code, 500)

    def test_legacy_public_wifi_credentials_are_not_returned(self):
        sd_profiles.SD_OPTION_PROFILES_FILE.write_text(json.dumps({
            "legacy": {"options": {"wifi_ssid": "home", "wifi_psk": "legacy-secret", "wifi_networks": "legacy-network-secret"}}
        }))
        state = self.client.get("/api/sd/options-profiles").get_json()
        self.assertNotIn("legacy-secret", json.dumps(state))
        self.assertNotIn("legacy-network-secret", json.dumps(state))
        self.assertEqual(state["profiles"][0]["options"]["wifi_ssid"], "home")
