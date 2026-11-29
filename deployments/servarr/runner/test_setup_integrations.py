import http.server
import json
import subprocess
import sys
import threading
import unittest
from unittest.mock import patch

import setup_integrations as setup
from test_setup_qbittorrent import FakeQbittorrent


def schema():
    return {
        "implementation": "Sonarr",
        "fields": [
            {"name": "prowlarrUrl"},
            {"name": "baseUrl"},
            {"name": "apiKey"},
            {"name": "syncCategories", "value": [5000]},
        ],
    }


class IntegrationTests(unittest.TestCase):
    def test_creates_and_verifies_prowlarr_connection(self):
        created = []
        requests = []

        def request(base, path, key, data=None, method="GET"):
            requests.append((path, method))
            if path.endswith("/schema"):
                return [schema()]
            if method == "POST" and path.endswith("/test"):
                return []
            if method == "POST":
                created.append(data)
                return data
            return created

        with patch.object(setup, "request", side_effect=request):
            setup.connect_app("sonarr", setup.APPS["sonarr"][0], "arr-key", "prowlarr-key")
            setup.connect_app("sonarr", setup.APPS["sonarr"][0], "arr-key", "prowlarr-key")
        self.assertEqual(len(created), 1)
        fields = {field["name"]: field["value"] for field in created[0]["fields"]}
        self.assertEqual(fields["baseUrl"], "http://servarr-sonarr:80")
        self.assertEqual(fields["prowlarrUrl"], setup.PROWLARR)
        self.assertEqual(fields["apiKey"], "arr-key")
        self.assertEqual(fields["syncCategories"], [5000])
        self.assertLess(requests.index(("/api/v1/applications/test", "POST")),
                        requests.index(("/api/v1/applications", "POST")))

    def test_refuses_to_replace_same_named_connection(self):
        existing = [{"name": "Sonarr", "implementation": "Sonarr", "fields": [
            {"name": "baseUrl", "value": "http://other-sonarr:8989"},
        ]}]
        with patch.object(setup, "request", return_value=existing) as request:
            with self.assertRaisesRegex(RuntimeError, "different sonarr"):
                setup.connect_app("sonarr", setup.APPS["sonarr"][0], "key", "key")
        self.assertEqual(request.call_count, 1)

    def test_creates_root_folder_once(self):
        folders = []

        def request(base, path, key, data=None, method="GET"):
            if method == "POST":
                folders.append(data)
            return folders

        with patch.object(setup, "request", side_effect=request):
            for _ in range(2):
                setup.root_folder("sonarr", setup.APPS["sonarr"][0], "v3", "/media/tv", "key")
        self.assertEqual(folders, [{"path": "/media/tv"}])

    def test_refuses_to_change_existing_root_folder(self):
        with patch.object(setup, "request", return_value=[{"path": "/existing"}]) as request:
            with self.assertRaisesRegex(RuntimeError, "different root folder"):
                setup.root_folder("sonarr", setup.APPS["sonarr"][0], "v3", "/media/tv", "key")
        self.assertEqual(request.call_count, 1)

    def test_creates_lidarr_root_using_default_profiles(self):
        folders = []

        def request(base, path, key, data=None, method="GET"):
            if path.endswith("/qualityprofile"):
                return [{"id": 1, "name": "Any"}]
            if path.endswith("/metadataprofile"):
                return [{"id": 2, "name": "Standard"}]
            if method == "POST":
                folders.append(data)
            return folders

        with patch.object(setup, "request", side_effect=request):
            setup.root_folder("lidarr", setup.APPS["lidarr"][0], "v1", "/media/music", "key")
        self.assertEqual(folders[0]["defaultQualityProfileId"], 1)
        self.assertEqual(folders[0]["defaultMetadataProfileId"], 2)

    def test_connects_bazarr_once(self):
        state = {"general": {"use_sonarr": False}, "sonarr": {"apikey": ""}}
        changes = []

        def request(base, path, key, data=None, method="GET", form=False):
            if method == "POST":
                self.assertTrue(form)
                changes.append(data)
                state["sonarr"].update(
                    apikey=data["settings-sonarr-apikey"],
                    ip=data["settings-sonarr-ip"],
                    port=int(data["settings-sonarr-port"]),
                    base_url="",
                    ssl=False,
                )
                state["general"]["use_sonarr"] = True
            return state

        with patch.object(setup, "request", side_effect=request):
            setup.connect_bazarr("sonarr", "arr-key", "bazarr-key")
            setup.connect_bazarr("sonarr", "arr-key", "bazarr-key")
        self.assertEqual(len(changes), 1)

    def test_preserves_existing_bazarr_connection(self):
        state = {"general": {"use_sonarr": True}, "sonarr": {
            "apikey": "other", "ip": "other-host", "port": 8989,
        }}
        with patch.object(setup, "request", return_value=state) as request:
            with self.assertRaisesRegex(RuntimeError, "different sonarr"):
                setup.connect_bazarr("sonarr", "arr-key", "bazarr-key")
        self.assertEqual(request.call_count, 1)

    def test_creates_download_client_once_with_current_credentials(self):
        created = []
        test_calls = []
        schema = {
            "implementation": "QBittorrent",
            "fields": [{"name": name} for name in ("host", "port", "username", "password")],
        }

        def request(base, path, key, data=None, method="GET"):
            if path.endswith("/schema"):
                return [schema]
            if path.endswith("/test"):
                test_calls.append(data)
                return {}
            if method == "POST":
                created.append(data)
                return data
            return created

        with patch.object(setup, "request", side_effect=request):
            for _ in range(2):
                setup.connect_download_client(
                    "sonarr", setup.APPS["sonarr"][0], "v3", "arr-key", "user", "password"
                )
        self.assertEqual(len(created), 1)
        self.assertEqual(len(test_calls), 2)
        fields = {field["name"]: field["value"] for field in created[0]["fields"]}
        self.assertEqual(fields["host"], "servarr-qbittorrent-web")
        self.assertEqual(fields["username"], "user")
        self.assertEqual(fields["password"], "password")

    def test_preserves_different_download_client(self):
        existing = [{"name": "qBittorrent", "implementation": "QBittorrent", "fields": [
            {"name": "host", "value": "other-host"},
            {"name": "port", "value": 8080},
        ]}]
        with patch.object(setup, "request", return_value=existing) as request:
            with self.assertRaisesRegex(RuntimeError, "different qBittorrent"):
                setup.connect_download_client(
                    "sonarr", setup.APPS["sonarr"][0], "v3", "key", "user", "password"
                )
        self.assertEqual(request.call_count, 1)

    def test_prepares_qbittorrent_without_changing_credentials(self):
        with http.server.HTTPServer(("127.0.0.1", 0), FakeQbittorrent) as server:
            server.username = "user"
            server.password = "password"
            server.interface = "tailscale0"
            server.save_path = "/downloads/"
            thread = threading.Thread(target=server.serve_forever)
            thread.start()
            try:
                script = setup.RUNNER_REQUEST.replace(
                    "http://servarr-qbittorrent-web:8080",
                    f"http://127.0.0.1:{server.server_port}",
                )
                payload = json.dumps({
                    "operation": "prepare_qbittorrent",
                    "username": "user", "password": "password",
                }).encode()
                result = subprocess.run(
                    [sys.executable, "-c", script], input=payload, capture_output=True
                )
                self.assertEqual(result.returncode, 0, result.stderr)
                self.assertEqual(server.save_path, "/media/downloads/")
                self.assertEqual((server.username, server.password), ("user", "password"))
                server.save_path = "/custom/"
                result = subprocess.run(
                    [sys.executable, "-c", script], input=payload, capture_output=True
                )
                self.assertNotEqual(result.returncode, 0)
                self.assertEqual(server.save_path, "/custom/")
            finally:
                server.shutdown()
                thread.join()


if __name__ == "__main__":
    unittest.main()
