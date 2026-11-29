import contextlib
import http.server
import io
import json
import threading
import unittest
import urllib.parse
from unittest.mock import patch

import setup_bazarr


class FakeBazarr(http.server.BaseHTTPRequestHandler):
    def log_message(self, format, *args):
        pass

    def respond(self, status, value=b"", cookie=False):
        self.send_response(status)
        if cookie:
            self.send_header("Set-Cookie", "session=valid; Path=/")
        self.end_headers()
        self.wfile.write(value)

    def do_GET(self):
        authenticated = "session=valid" in self.headers.get("Cookie", "")
        if self.path == "/":
            data = {}
            if self.server.method is None or authenticated:
                data["apiKey"] = "test-key"
            html = f"<script>window.Bazarr = JSON.parse(`{json.dumps(data)}`)</script>"
            self.respond(200, html.encode())
        elif self.path == "/api/system/settings" and self.headers.get("X-API-KEY") == "test-key":
            settings = {"auth": {
                "type": self.server.method,
                "username": self.server.username,
                "password": "stored" if self.server.password else "",
            }}
            self.respond(200, json.dumps(settings).encode())
        else:
            self.respond(401)

    def do_POST(self):
        fields = urllib.parse.parse_qs(self.rfile.read(int(self.headers["Content-Length"])).decode())
        if self.path == "/api/system/settings" and self.headers.get("X-API-KEY") == "test-key":
            self.server.username = fields["settings-auth-username"][0]
            self.server.password = fields["settings-auth-password"][0]
            self.server.method = fields["settings-auth-type"][0]
            self.server.updates += 1
            self.respond(204)
        elif self.path == "/api/system/account":
            if (self.server.method == "form" and fields.get("username") == [self.server.username]
                    and fields.get("password") == [self.server.password]):
                self.respond(204, cookie=True)
            else:
                self.respond(403)
        else:
            self.respond(404)


class SetupTests(unittest.TestCase):
    def setUp(self):
        self.server = http.server.HTTPServer(("127.0.0.1", 0), FakeBazarr)
        self.server.username = ""
        self.server.password = ""
        self.server.method = None
        self.server.updates = 0
        self.thread = threading.Thread(target=self.server.serve_forever)
        self.thread.start()
        self.url = patch.object(setup_bazarr, "URL", f"http://127.0.0.1:{self.server.server_port}")
        self.url.start()

    def tearDown(self):
        self.url.stop()
        self.server.shutdown()
        self.thread.join()
        self.server.server_close()

    def test_configures_form_login_once_then_verifies_existing_account(self):
        output = io.StringIO()
        with contextlib.redirect_stdout(output):
            setup_bazarr.configure("new-user", "new-password")
            setup_bazarr.configure("new-user", "new-password")
        self.assertEqual((self.server.method, self.server.username, self.server.password),
                         ("form", "new-user", "new-password"))
        self.assertEqual(self.server.updates, 1)
        self.assertNotIn("new-password", output.getvalue())

    def test_refuses_to_change_existing_account(self):
        self.server.method = "form"
        self.server.username = "existing-user"
        self.server.password = "existing-password"
        with self.assertRaisesRegex(ValueError, "refusing to overwrite"):
            setup_bazarr.configure("new-user", "new-password")
        self.assertEqual(self.server.updates, 0)
        self.assertEqual(self.server.password, "existing-password")

    def test_refuses_to_change_incomplete_existing_credentials(self):
        self.server.username = "existing-user"
        with self.assertRaisesRegex(ValueError, "refusing to overwrite"):
            setup_bazarr.configure("new-user", "new-password")
        self.assertEqual(self.server.updates, 0)

    def test_rejects_credentials_bazarr_would_convert(self):
        for username, password in (("007", "password"), ("user", "false"), ("", "password")):
            with self.subTest(username=username), self.assertRaises(ValueError):
                setup_bazarr.configure(username, password)
        self.assertEqual(self.server.updates, 0)


if __name__ == "__main__":
    unittest.main()
