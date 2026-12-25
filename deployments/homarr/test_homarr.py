import contextlib
import io
import json
import subprocess
import threading
import unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlsplit
from unittest.mock import patch

import integrate_servarr as setup


DIRECTORY = Path(__file__).resolve().parent


class FakeHomarr:
    def __init__(self):
        self.apps = []
        self.integrations = []
        self.boards = []
        self.items = []
        self.mutations = 0
        self.fail_test = False
        self.fail_jellyfin_auth = False

    def request(self, path, data=None, method="GET"):
        if path == "/api/apps":
            if method == "GET":
                return list(self.apps)
            app = {**data, "id": f"app-{len(self.apps)}"}
            self.apps.append(app)
            self.mutations += 1
            return app
        if path == "/api/boards":
            if method == "GET":
                return list(self.boards)
            self.boards.append({"id": "board", "name": data["name"], "isPublic": data["isPublic"]})
            self.mutations += 1
            return {"boardId": "board"}
        if path == "/api/boards/items":
            self.items.append({"kind": data["kind"], "options": data["options"]})
            self.mutations += 1
            return {"itemId": str(len(self.items))}
        if path == "/api/integrations/request":
            return {"ok": not self.fail_jellyfin_auth, "status": 401 if self.fail_jellyfin_auth else 200}
        if path.startswith("/api/integrations/"):
            return {"success": not self.fail_test}
        raise AssertionError(path)

    def query(self, procedure, data=None):
        if procedure == "integration.all":
            return list(self.integrations)
        if procedure == "integration.byId":
            return next(item for item in self.integrations if item["id"] == data["id"])
        if procedure == "board.getBoardByName":
            return {**self.boards[0], "items": list(self.items)}
        raise AssertionError(procedure)

    def mutate(self, procedure, data):
        assert procedure == "integration.create"
        item = {
            "id": f"integration-{len(self.integrations)}", "name": data["name"],
            "url": data["url"], "kind": data["kind"], "app": data["app"],
        }
        self.integrations.append(item)
        self.mutations += 1
        return {"integration": item}


class IntegrationTest(unittest.TestCase):
    def setUp(self):
        self.client = FakeHomarr()

    def test_api_key_reads_existing_container_and_rejects_missing_value(self):
        for app, config_path in (
            ("sonarr", "/config/config/config.xml"),
            ("bazarr", "/config/config/config.yaml"),
        ):
            result = subprocess.CompletedProcess([], 0, b"test-api-key\n", b"")
            with self.subTest(app=app), patch.object(
                setup.subprocess, "run", return_value=result
            ) as run:
                self.assertEqual(setup.api_key(app), "test-api-key")
                command = run.call_args.args[0]
                self.assertIn(f"deployment/servarr-{app}", command)
                self.assertIn(config_path, command[-1])

        result = subprocess.CompletedProcess([], 0, b"", b"")
        with patch.object(setup.subprocess, "run", return_value=result):
            with self.assertRaisesRegex(RuntimeError, "Could not read"):
                setup.api_key("sonarr")

    def run_setup(self):
        with patch.object(setup, "credentials", return_value=[{"kind": "apiKey", "value": "test"}]):
            with contextlib.redirect_stdout(io.StringIO()):
                setup.configure(self.client, {
                    name: f"https://{ingress}.example.ts.net"
                    for name, _, _, _, ingress in setup.SERVICES
                })

    def test_creates_connections_and_tiles_and_reruns_without_writes(self):
        self.run_setup()
        self.assertEqual(len(self.client.integrations), len(setup.SERVICES))
        self.assertEqual(len(self.client.items), len(setup.SERVICES))
        self.assertFalse(self.client.boards[0]["isPublic"])
        mutations = self.client.mutations
        self.run_setup()
        self.assertEqual(self.client.mutations, mutations)

    def test_rejects_public_board_and_conflicting_app(self):
        self.client.boards.append({"id": "board", "name": setup.BOARD, "isPublic": True})
        with self.assertRaisesRegex(RuntimeError, "public"):
            self.run_setup()
        self.assertEqual(self.client.mutations, 0)
        self.client.boards[0]["isPublic"] = False
        self.client.apps.append({"id": "existing", "name": "Sonarr", "href": "https://other"})
        with self.assertRaisesRegex(RuntimeError, "conflicting"):
            self.run_setup()
        self.assertEqual(self.client.mutations, 0)

    def test_failed_connection_stops_before_tile(self):
        self.client.fail_test = True
        with self.assertRaisesRegex(RuntimeError, "failed its test"):
            self.run_setup()
        self.assertEqual(self.client.items, [])

    def test_jellyfin_rejects_unauthenticated_native_test(self):
        self.client.fail_jellyfin_auth = True
        with self.assertRaisesRegex(RuntimeError, "Jellyfin authentication failed"):
            self.run_setup()
        self.assertNotIn("Jellyfin", [
            app["name"] for app in self.client.apps
            if any(item["options"]["appId"] == app["id"] for item in self.client.items)
        ])

    def test_conflicting_external_url_and_duplicate_tiles_are_rejected(self):
        self.run_setup()
        self.client.integrations[0]["externalUrl"] = "https://other.example"
        with self.assertRaisesRegex(RuntimeError, "conflicting Homarr integration"):
            self.run_setup()
        del self.client.integrations[0]["externalUrl"]
        self.client.items.append(self.client.items[0].copy())
        with self.assertRaisesRegex(RuntimeError, "duplicate board tiles"):
            self.run_setup()

    def test_homarr_address_restricted_to_local_port_forward(self):
        for url in ("http://example.com:7575", "http://localhost.evil:7575",
                    "http://user@localhost:7575", "https://localhost:7575"):
            with self.subTest(url=url), self.assertRaises(ValueError):
                setup.Homarr(url, "key")

    def test_discovers_assigned_hostnames_and_rejects_unready_ingresses(self):
        entries = [
            {"metadata": {"name": f"servarr-{ingress}"},
             "spec": {"ingressClassName": "tailscale"},
             "status": {"loadBalancer": {"ingress": [{"hostname": f"{ingress}-2.example.ts.net"}]}}}
            for _, _, _, _, ingress in setup.SERVICES
        ]
        result = subprocess.CompletedProcess([], 0, json.dumps({"items": entries}).encode(), b"")
        with patch.object(setup.subprocess, "run", return_value=result):
            self.assertEqual(setup.ingress_urls()["Bazarr"], "https://bazarr-2.example.ts.net")
            entries[0]["status"]["loadBalancer"]["ingress"] = []
            result.stdout = json.dumps({"items": entries}).encode()
            with self.assertRaisesRegex(RuntimeError, "assigned hostname"):
                setup.ingress_urls()


class TransportTest(unittest.TestCase):
    def test_trpc_transport_and_rejects_redirects(self):
        requests = []

        class Handler(BaseHTTPRequestHandler):
            def do_GET(self):
                requests.append((self.path, self.headers.get("ApiKey")))
                if self.path == "/redirect":
                    self.send_response(302)
                    self.send_header("Location", "/leaked")
                    self.end_headers()
                    return
                self.send_response(200)
                self.end_headers()
                self.wfile.write(b'{"result":{"data":{"json":[{"name":"Sonarr"}]}}}')

            def log_message(self, format, *args):
                pass

        server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        thread = threading.Thread(target=server.serve_forever)
        thread.start()
        try:
            client = setup.Homarr(f"http://127.0.0.1:{server.server_port}", "secret")
            self.assertEqual(client.query("integration.byId", {"id": "abc"}), [{"name": "Sonarr"}])
            path, header = requests[0]
            self.assertEqual(header, "secret")
            self.assertEqual(json.loads(parse_qs(urlsplit(path).query)["input"][0]), {"json": {"id": "abc"}})
            with self.assertRaisesRegex(RuntimeError, "HTTP 302"):
                client.request("/redirect")
            self.assertEqual(len(requests), 2)
        finally:
            server.shutdown()
            thread.join()
            server.server_close()


class RenderTest(unittest.TestCase):
    def test_standalone_persistence_ingress_and_secret(self):
        manifest = subprocess.run(
            ["kubectl", "kustomize", str(DIRECTORY), "--enable-helm"],
            check=True, capture_output=True, text=True,
        ).stdout
        output = subprocess.run(
            ["kubectl", "create", "--dry-run=client", "--validate=false", "-f", "-", "-o", "json"],
            input=manifest, check=True, capture_output=True, text=True,
        ).stdout
        decoder = json.JSONDecoder()
        resources = {}
        while output.strip():
            resource, end = decoder.raw_decode(output.lstrip())
            output = output.lstrip()[end:]
            resources[resource["kind"], resource["metadata"]["name"]] = resource
        for (kind, _), resource in resources.items():
            if kind != "Namespace":
                self.assertEqual(resource["metadata"].get("namespace"), "homarr")
        claim = resources["PersistentVolumeClaim", "homarr-database"]["spec"]
        self.assertEqual(claim["storageClassName"], "longhorn")
        self.assertEqual(claim["accessModes"], ["ReadWriteOnce"])
        deployment = resources["Deployment", "homarr"]["spec"]
        self.assertEqual(deployment["strategy"]["type"], "Recreate")
        pod = deployment["template"]["spec"]
        self.assertFalse(pod["automountServiceAccountToken"])
        env = {entry["name"]: entry for entry in pod["containers"][0]["env"]}
        self.assertEqual(env["SECRET_ENCRYPTION_KEY"]["valueFrom"]["secretKeyRef"]["name"], "db-encryption")
        self.assertEqual(env["ENABLE_KUBERNETES"]["value"], "false")
        self.assertEqual(env["ENABLE_DOCKER"]["value"], "false")
        ingress = resources["Ingress", "homarr"]["spec"]
        self.assertEqual(ingress["ingressClassName"], "tailscale")
        self.assertEqual(ingress["tls"][0]["hosts"], ["homarr"])
        self.assertEqual({name for kind, name in resources if kind == "Deployment"}, {"homarr"})


if __name__ == "__main__":
    unittest.main()
