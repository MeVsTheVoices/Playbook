import io
import json
import os
import unittest
from unittest.mock import patch
from urllib.error import HTTPError
from urllib.parse import parse_qs, urlsplit

from test_support import app


class NetBoxTests(unittest.TestCase):
    endpoint = "/api/nodes/netbox?node=lab-01.example"
    env = {"NETBOX_URL": "https://netbox.example/inventory/", "NETBOX_API_TOKEN": "nbt_test.example"}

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
             "primary_ip": "192.0.2.10/24", "url": "https://netbox.example/inventory/dcim/devices/17/"},
            {"kind": "VM", "name": "LAB-01.example", "site": "Lab", "status": "Active",
             "primary_ip": "192.0.2.10/24", "url": "https://netbox.example/inventory/virtualization/virtual-machines/17/"},
        ]})
        self.assertEqual(len(requests), 2)
        for request in requests:
            self.assertEqual(parse_qs(urlsplit(request.full_url).query)["name__ie"], ["lab-01.example"])
            self.assertEqual(request.get_method(), "GET")
            self.assertEqual(request.get_header("Authorization"), "Bearer nbt_test.example")

    def test_no_match_with_legacy_token(self):
        with patch.dict(os.environ, {**self.env, "NETBOX_API_TOKEN": "legacy-test"}), \
                patch("services.netbox.build_opener") as opener:
            opener.return_value.open.side_effect = lambda *a, **k: io.BytesIO(b'{"results":[],"next":null}')
            response = app.test_client().get(self.endpoint)
        self.assertEqual(response.json, {"ok": True, "matches": [], "truncated": False})
        request = opener.return_value.open.call_args.args[0]
        self.assertEqual(request.get_header("Authorization"), "Token legacy-test")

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
            self.assertIn(b"Not configured. Set NETBOX_URL", client.get("/nodes").data)
            self.assertEqual(client.get(self.endpoint).status_code, 503)
        with patch.dict(os.environ, self.env):
            page = client.get("/nodes").data
            self.assertIn(b"Look up selected node", page)
            self.assertNotIn(self.env["NETBOX_API_TOKEN"].encode(), page)
            self.assertEqual(client.get("/api/nodes/netbox?node=not%20a%20node").status_code, 400)
            self.assertEqual(app.test_client(authenticated=False).get(self.endpoint).status_code, 401)
