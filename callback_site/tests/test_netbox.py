import io
import json
import os
import tempfile
import unittest
from unittest.mock import patch
from urllib.error import HTTPError
from urllib.parse import parse_qs, urlsplit

from test_support import app


class NetBoxTests(unittest.TestCase):
    endpoint = "/api/nodes/netbox?node=lab-01.example"
    env = {"NETBOX_URL": "https://netbox.example/inventory/", "NETBOX_API_TOKEN": "nbt_test.example",
           "NETBOX_ALLOW_HTTP": "", "NETBOX_PUBLIC_URL": ""}

    def test_dock_checks_inventory_with_one_read_and_surfaces_setup_errors(self):
        endpoint = "/api/activity/integrations/netbox"
        client = app.test_client()
        with patch.dict(os.environ, self.env), patch("services.netbox.build_opener") as opener:
            opener.return_value.open.return_value = io.BytesIO(b'{"results":[],"next":null}')
            response = client.get(endpoint)
            self.assertTrue(response.json["available"])
            self.assertEqual(response.json["state"], "Connected")
            opener.return_value.open.assert_called_once()
            request = opener.return_value.open.call_args.args[0]
            self.assertEqual(request.full_url, "https://netbox.example/inventory/api/dcim/devices/?limit=1")
            self.assertEqual(request.get_method(), "GET")
            self.assertEqual(request.get_header("Authorization"), "Bearer nbt_test.example")
            self.assertNotIn(self.env["NETBOX_API_TOKEN"], response.get_data(as_text=True))
            opener.return_value.open.reset_mock()
            with patch.dict(os.environ, {"NETBOX_API_TOKEN": "", "NETBOX_API_TOKEN_FILE": ""}):
                response = client.get(endpoint)
                self.assertFalse(response.json["available"])
                self.assertIn("NETBOX_API_TOKEN", response.json["detail"])
                opener.return_value.open.assert_not_called()
            with patch.dict(os.environ, {"NETBOX_URL": ""}):
                self.assertEqual(client.get(endpoint).status_code, 404)

    def test_selected_node_matches_devices_and_vms_without_using_upstream_links(self):
        requests = []

        def open_page(request, *, timeout):
            requests.append(request)
            path = urlsplit(request.full_url).path
            row = {
                "id": 17,
                "name": "LAB-01.example",
                "url": "https://unrelated.example/",
                "site": {"name": "Lab"},
                "status": {"label": "Active"},
                "primary_ip": {"address": "192.0.2.10/24"},
            }
            return io.BytesIO(json.dumps({
                "next": "https://unrelated.example/another-page" if "devices" in path else None,
                "results": [row, {"name": "lab-01.example-extra", "id": 18}],
            }).encode())

        with patch.dict(os.environ, self.env), patch("services.netbox.build_opener") as opener:
            opener.return_value.open.side_effect = open_page
            response = app.test_client().get(self.endpoint)

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json, {"ok": True, "truncated": True, "matches": [
            {"kind": "Device", "name": "LAB-01.example", "site": "Lab", "status": "Active",
             "primary_ip": "192.0.2.10/24", "url": "https://netbox.example/inventory/dcim/devices/17/",
             "rack": "", "position": "", "face": ""},
            {"kind": "VM", "name": "LAB-01.example", "site": "Lab", "status": "Active",
             "primary_ip": "192.0.2.10/24", "url": "https://netbox.example/inventory/virtualization/virtual-machines/17/",
             "rack": "", "position": "", "face": ""},
        ]})
        self.assertEqual(len(requests), 2)
        for request in requests:
            self.assertEqual(parse_qs(urlsplit(request.full_url).query)["name__ie"], ["lab-01.example"])
            self.assertEqual(request.get_method(), "GET")
            self.assertEqual(request.get_header("Authorization"), "Bearer nbt_test.example")

    def test_racked_devices_show_their_units_and_the_racks_reservations(self):
        device = {"id": 17, "name": "lab-01.example", "rack": {"id": 4, "name": "Lab rack"},
                  "position": "7.0", "face": {"value": "front", "label": "Front"}}
        reservations = {"next": None, "results": [
            {"units": [10, 9, 12], "description": "Switch", "user": {"username": "owner"}},
        ]}

        def lookup(reservation_reply):
            def open_page(request, *, timeout):
                url = urlsplit(request.full_url)
                if "rack-reservations" in url.path:
                    self.assertEqual(parse_qs(url.query)["rack_id"], ["4"])
                    return reservation_reply()
                rows = [device] if "devices" in url.path else []
                return io.BytesIO(json.dumps({"next": None, "results": rows}).encode())
            with patch.dict(os.environ, self.env), patch("services.netbox.build_opener") as opener:
                opener.return_value.open.side_effect = open_page
                response = app.test_client().get(self.endpoint)
            self.assertEqual(response.status_code, 200)
            return response.json["matches"][0]

        match = lookup(lambda: io.BytesIO(json.dumps(reservations).encode()))
        self.assertEqual((match["rack"], match["position"], match["face"]), ("Lab rack", "U7", "Front"))
        self.assertEqual(match["reservations"], {"available": True, "truncated": False, "items": [
            {"units": "U9-10, U12", "description": "Switch", "user": "owner"}]})

        def forbidden():
            raise HTTPError("https://netbox.example/", 403, "Forbidden", {}, io.BytesIO(b""))
        match = lookup(forbidden)
        self.assertEqual((match["rack"], match["reservations"]), ("Lab rack", {"available": False, "items": []}))

    def test_no_match_with_legacy_token(self):
        with patch.dict(os.environ, {**self.env, "NETBOX_API_TOKEN": "legacy-test"}), \
                patch("services.netbox.build_opener") as opener:
            opener.return_value.open.side_effect = lambda *a, **k: io.BytesIO(b'{"results":[],"next":null}')
            response = app.test_client().get(self.endpoint)
        self.assertEqual(response.json, {"ok": True, "matches": [], "truncated": False})
        request = opener.return_value.open.call_args.args[0]
        self.assertEqual(request.get_header("Authorization"), "Token legacy-test")

    def test_bundled_http_requires_opt_in_and_links_use_public_url(self):
        bundled = {**self.env, "NETBOX_URL": "http://netbox:8080", "NETBOX_ALLOW_HTTP": "true",
                   "NETBOX_PUBLIC_URL": "http://127.0.0.1:8000/"}
        body = b'{"next":null,"results":[{"id":3,"name":"lab-01.example"}]}'
        with patch.dict(os.environ, bundled), patch("services.netbox.build_opener") as opener:
            opener.return_value.open.side_effect = lambda *a, **k: io.BytesIO(body)
            response = app.test_client().get(self.endpoint)
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json["matches"][0]["url"], "http://127.0.0.1:8000/dcim/devices/3/")
        self.assertTrue(opener.return_value.open.call_args.args[0].full_url.startswith("http://netbox:8080/api/"))
        with patch.dict(os.environ, {**bundled, "NETBOX_PUBLIC_URL": "javascript:alert(1)"}), \
                patch("services.netbox.build_opener") as opener:
            response = app.test_client().get(self.endpoint)
            self.assertEqual(response.status_code, 502)
            self.assertIn("NETBOX_PUBLIC_URL", response.json["error"])
            opener.assert_not_called()

    def test_token_file_is_read_per_lookup_and_env_token_wins(self):
        body = b'{"next":null,"results":[]}'
        with tempfile.TemporaryDirectory() as tmp:
            path = os.path.join(tmp, "api-token")
            env = {**self.env, "NETBOX_API_TOKEN": "", "NETBOX_API_TOKEN_FILE": path}
            with patch.dict(os.environ, env), patch("services.netbox.build_opener") as opener:
                opener.return_value.open.side_effect = lambda *a, **k: io.BytesIO(body)
                self.assertEqual(app.test_client().get(self.endpoint).status_code, 503)
                with open(path, "w") as handle:
                    handle.write("")
                self.assertEqual(app.test_client().get(self.endpoint).status_code, 503)
                for token in ("nbt_first.one", "nbt_rotated.two"):
                    with open(path, "w") as handle:
                        handle.write(token + "\n")
                    self.assertEqual(app.test_client().get(self.endpoint).status_code, 200)
                    request = opener.return_value.open.call_args.args[0]
                    self.assertEqual(request.get_header("Authorization"), f"Bearer {token}")
                with patch.dict(os.environ, {"NETBOX_API_TOKEN": "nbt_env.wins"}):
                    app.test_client().get(self.endpoint)
                request = opener.return_value.open.call_args.args[0]
                self.assertEqual(request.get_header("Authorization"), "Bearer nbt_env.wins")

    def test_invalid_configuration_and_upstream_errors_are_explicit(self):
        with patch.dict(os.environ, {**self.env, "NETBOX_URL": "http://netbox.example"}), \
                patch("services.netbox.build_opener") as opener:
            response = app.test_client().get(self.endpoint)
            self.assertEqual(response.status_code, 502)
            self.assertIn("HTTPS", response.json["error"])
            opener.assert_not_called()
        with patch.dict(os.environ, self.env), patch("services.netbox.build_opener") as opener:
            opener.return_value.open.side_effect = HTTPError(self.env["NETBOX_URL"], 403, "", {}, None)
            response = app.test_client().get(self.endpoint)
            self.assertEqual(response.status_code, 502)
            self.assertIn("HTTP 403", response.json["error"])
            self.assertNotIn(self.env["NETBOX_API_TOKEN"], response.get_data(as_text=True))

    def test_panel_shows_setup_or_lookup_and_api_requires_sign_in(self):
        client = app.test_client()
        with patch.dict(os.environ, {"NETBOX_URL": "", "NETBOX_API_TOKEN": ""}):
            self.assertIn(b'href="/welcome">setup guide</a>', client.get("/nodes").data)
            self.assertEqual(client.get(self.endpoint).status_code, 503)
        with patch.dict(os.environ, self.env):
            page = client.get("/nodes").data
            self.assertIn(b"Look up selected node", page)
            self.assertNotIn(self.env["NETBOX_API_TOKEN"].encode(), page)
            self.assertEqual(client.get("/api/nodes/netbox?node=not%20a%20node").status_code, 400)
            self.assertEqual(app.test_client(authenticated=False).get(self.endpoint).status_code, 401)
