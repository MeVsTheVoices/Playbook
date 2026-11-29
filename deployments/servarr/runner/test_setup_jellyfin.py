import contextlib
import http.server
import io
import json
import threading
import unittest
from unittest.mock import patch

import setup_jellyfin


class FakeJellyfin(http.server.BaseHTTPRequestHandler):
    def log_message(self, format, *args):
        pass

    def respond(self, status, value=None):
        self.send_response(status)
        self.end_headers()
        if value is not None:
            self.wfile.write(json.dumps(value).encode())

    def do_GET(self):
        if self.path == "/System/Info/Public":
            self.respond(200, {"StartupWizardCompleted": self.server.completed})
        elif self.path == "/Startup/User":
            self.respond(200, {"Name": self.server.username, "Password": self.server.password})
        else:
            self.respond(404)

    def do_POST(self):
        data = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
        if self.path == "/Users/AuthenticateByName":
            if (data["Username"], data["Pw"]) == (self.server.username, self.server.password):
                self.respond(200, {"AccessToken": "token", "User": {"Name": self.server.username}})
            else:
                self.respond(401)
        elif self.path == "/Startup/User":
            self.server.username = data["Name"]
            self.server.password = data["Password"]
            self.server.updates += 1
            self.respond(204)
        elif self.path == "/Startup/Complete":
            self.server.completed = True
            self.server.completions += 1
            self.respond(204)
        else:
            self.respond(404)


class SetupTests(unittest.TestCase):
    def setUp(self):
        self.server = http.server.HTTPServer(("127.0.0.1", 0), FakeJellyfin)
        self.server.username = "initial"
        self.server.password = ""
        self.server.completed = False
        self.server.updates = 0
        self.server.completions = 0
        self.thread = threading.Thread(target=self.server.serve_forever)
        self.thread.start()
        self.url = patch.object(setup_jellyfin, "URL", f"http://127.0.0.1:{self.server.server_port}")
        self.url.start()

    def tearDown(self):
        self.url.stop()
        self.server.shutdown()
        self.thread.join()
        self.server.server_close()

    def test_initializes_once_and_verifies_again_without_overwriting(self):
        output = io.StringIO()
        with contextlib.redirect_stdout(output):
            setup_jellyfin.configure("new-user", "new-password")
            setup_jellyfin.configure("new-user", "new-password")
        self.assertEqual((self.server.username, self.server.password), ("new-user", "new-password"))
        self.assertEqual((self.server.updates, self.server.completions), (1, 1))
        self.assertNotIn("new-password", output.getvalue())

    def test_refuses_to_replace_an_existing_startup_password(self):
        self.server.password = "existing"
        with self.assertRaisesRegex(ValueError, "refusing to overwrite"):
            setup_jellyfin.configure("new-user", "new-password")
        self.assertEqual((self.server.username, self.server.password), ("initial", "existing"))
        self.assertEqual((self.server.updates, self.server.completions), (0, 0))

    def test_completed_server_with_different_credentials_is_not_changed(self):
        self.server.password = "existing"
        self.server.completed = True
        with self.assertRaisesRegex(ValueError, "did not accept"):
            setup_jellyfin.configure("new-user", "new-password")
        self.assertEqual((self.server.updates, self.server.completions), (0, 0))


if __name__ == "__main__":
    unittest.main()
