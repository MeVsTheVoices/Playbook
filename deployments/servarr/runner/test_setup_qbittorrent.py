import contextlib
import http.server
import json
import tempfile
import threading
import unittest
import urllib.parse
from pathlib import Path
from unittest.mock import patch

import setup_qbittorrent


class FakeQbittorrent(http.server.BaseHTTPRequestHandler):
    username = "admin"
    password = "temporary"
    interface = ""

    def log_message(self, format, *args):
        pass

    def do_POST(self):
        fields = urllib.parse.parse_qs(self.rfile.read(int(self.headers["Content-Length"])).decode())
        self.send_response(200)
        if self.path == "/api/v2/auth/login":
            valid = fields["username"][0] == self.username and fields["password"][0] == self.password
            if valid:
                self.send_header("Set-Cookie", "SID=valid; Path=/")
            self.end_headers()
            self.wfile.write(b"Ok." if valid else b"Fails.")
        elif self.path == "/api/v2/app/setPreferences" and self.headers.get("Cookie") == "SID=valid":
            prefs = json.loads(fields["json"][0])
            self.server.username = prefs.get("web_ui_username", self.server.username)
            self.server.password = prefs.get("web_ui_password", self.server.password)
            self.server.interface = prefs.get("current_network_interface", self.server.interface)
            self.server.save_path = prefs.get("save_path", self.server.save_path)
            self.end_headers()
        else:
            self.end_headers()

    @property
    def username(self):
        return self.server.username

    @property
    def password(self):
        return self.server.password

    def do_GET(self):
        self.send_response(200 if self.headers.get("Cookie") == "SID=valid" else 403)
        self.end_headers()
        self.wfile.write(json.dumps({
            "current_network_interface": self.server.interface,
            "save_path": self.server.save_path,
        }).encode())


class SetupTests(unittest.TestCase):
    def test_bootstrap_then_reapply_without_temporary_password(self):
        with http.server.HTTPServer(("127.0.0.1", 0), FakeQbittorrent) as server:
            server.username = "admin"
            server.password = "temporary"
            server.interface = ""
            server.save_path = "/downloads/"
            thread = threading.Thread(target=server.serve_forever)
            thread.start()
            try:
                with tempfile.TemporaryDirectory() as directory:
                    password = Path(directory) / "bootstrap"
                    password.write_text("temporary")
                    with patch.object(setup_qbittorrent, "URL", f"http://127.0.0.1:{server.server_port}"), \
                            patch.object(setup_qbittorrent, "BOOTSTRAP_PASSWORD", password), \
                            contextlib.redirect_stdout(None):
                        setup_qbittorrent.configure("new-user", "new-password")
                        password.unlink()
                        setup_qbittorrent.configure("new-user", "new-password")
                    self.assertEqual((server.username, server.password), ("new-user", "new-password"))
                    self.assertEqual(server.interface, "tailscale0")
                    self.assertEqual(server.save_path, "/media/downloads/")
            finally:
                server.shutdown()
                thread.join()

    def test_rejects_empty_credentials(self):
        with self.assertRaises(ValueError):
            setup_qbittorrent.configure("", "password")

    def test_preserves_custom_download_directory(self):
        with http.server.HTTPServer(("127.0.0.1", 0), FakeQbittorrent) as server:
            server.username = "user"
            server.password = "password"
            server.interface = "tailscale0"
            server.save_path = "/custom/"
            thread = threading.Thread(target=server.serve_forever)
            thread.start()
            try:
                with patch.object(setup_qbittorrent, "URL", f"http://127.0.0.1:{server.server_port}"):
                    with self.assertRaisesRegex(ValueError, "different downloads directory"):
                        setup_qbittorrent.configure("user", "password")
                self.assertEqual(server.save_path, "/custom/")
            finally:
                server.shutdown()
                thread.join()


if __name__ == "__main__":
    unittest.main()
