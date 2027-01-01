import os
from pathlib import Path
import shutil
import subprocess
import tempfile
import unittest

import yaml


SCRIPT = Path(__file__).with_name("healthcheck.sh")


class HealthCheckTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        root = Path(self.temp.name)
        self.credentials = root / "credentials"
        self.credentials.mkdir()
        (self.credentials / "username").write_text("test-user")
        (self.credentials / "password").write_text("test-password")
        self.capture = root / "request"
        commands = {
            "ip": 'printf "%s\\n" "$MOCK_ROUTE"',
            "tailscale": 'printf \'{"ExitNodeStatus": {"Online": %s}}\\n\' "$MOCK_ONLINE"',
            "nc": 'cat > "$MOCK_CAPTURE"; printf "%s\\r\\n" "$MOCK_RESPONSE"',
        }
        for name, body in commands.items():
            path = root / name
            path.write_text("#!/bin/sh\n" + body + "\n")
            path.chmod(0o755)
        self.env = os.environ | {
            "PATH": f"{root}:{os.environ['PATH']}",
            "MOCK_ROUTE": "1.1.1.1 dev tailscale0 table 52",
            "MOCK_ONLINE": "true",
            "MOCK_RESPONSE": "HTTP/1.1 200 Connection established",
            "MOCK_CAPTURE": str(self.capture),
        }

    def check(self, mode="proxy"):
        return subprocess.run(
            ["sh", str(SCRIPT), mode, str(self.credentials)],
            env=self.env,
            capture_output=True,
            text=True,
            timeout=10,
        )

    def test_healthy_proxy_and_route(self):
        self.assertEqual(self.check("route").returncode, 0)
        result = self.check()
        self.assertEqual(result.returncode, 0, result.stderr)
        request = self.capture.read_text()
        self.assertIn("CONNECT am.i.mullvad.net:443 HTTP/1.1", request)
        self.assertIn("Proxy-Authorization: Basic dGVzdC11c2VyOnRlc3QtcGFzc3dvcmQ=", request)
        self.assertNotIn("test-password", result.stdout + result.stderr)

    def test_missing_route_or_offline_exit_rejects_backend(self):
        for setting, value in (("MOCK_ROUTE", "1.1.1.1 via 10.42.0.1 dev eth0"), ("MOCK_ONLINE", "false")):
            with self.subTest(setting=setting):
                previous = self.env[setting]
                self.env[setting] = value
                self.assertNotEqual(self.check().returncode, 0)
                self.assertNotEqual(self.check("route").returncode, 0)
                self.assertFalse(self.capture.exists())
                self.env[setting] = previous

    def test_proxy_failure_does_not_pass_readiness(self):
        for response in ("HTTP/1.1 502 Bad Gateway", "HTTP/1.0 407 Proxy Authentication Required"):
            with self.subTest(response=response):
                self.env["MOCK_RESPONSE"] = response
                result = self.check()
                self.assertNotEqual(result.returncode, 0)
                self.assertNotIn("test-password", result.stdout + result.stderr)
                self.assertEqual(self.check("route").returncode, 0)

    def test_overlays_set_each_named_exit_without_losing_auth(self):
        if not shutil.which("kubectl"):
            self.skipTest("kubectl is required to render the proxy overlays")
        rendered = subprocess.run(
            ["kubectl", "kustomize", str(SCRIPT.parent)],
            capture_output=True, text=True, timeout=30, check=True,
        )
        deployments = {
            obj["metadata"]["name"]: obj
            for obj in yaml.safe_load_all(rendered.stdout)
            if obj and obj.get("kind") == "Deployment"
        }
        self.assertEqual(set(deployments), {"mullvad-proxy-exit-a", "mullvad-proxy-exit-b"})
        for exit_name, address in (("exit-a", "192.0.2.10"), ("exit-b", "192.0.2.20")):
            spec = deployments[f"mullvad-proxy-{exit_name}"]["spec"]
            self.assertEqual(spec["selector"]["matchLabels"]["exit"], exit_name)
            self.assertEqual(spec["template"]["metadata"]["labels"]["exit"], exit_name)
            pod = spec["template"]["spec"]
            sidecar = next(c for c in pod["containers"] if c["name"] == "tailscale")
            env = {item["name"]: item for item in sidecar["env"]}
            self.assertIn(f"--exit-node={address}", env["TS_EXTRA_ARGS"]["value"])
            self.assertEqual(env["TS_AUTHKEY"]["valueFrom"]["secretKeyRef"]["name"], "mullvad-proxy-tailscale")
            self.assertIn("readinessProbe", sidecar)


if __name__ == "__main__":
    unittest.main()
