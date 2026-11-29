import os
from pathlib import Path
import subprocess
import tempfile
import unittest

import yaml


HERE = Path(__file__).resolve().parent


class MullvadCheckTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        patch = yaml.safe_load((HERE / "qbittorrent-vpn.patch.yaml").read_text())
        containers = patch["spec"]["template"]["spec"]["containers"]
        cls.script = next(c for c in containers if c["name"] == "mullvad-check")["command"][-1]

    def run_check(self, result):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory)
            curl = path / "curl"
            curl.write_text(
                '#!/bin/sh\nprintf "%s\\n" "$@" > "$CHECK_ARGS"\n'
                'case "$CHECK_RESULT" in\n'
                '  success) echo \'{"mullvad_exit_ip":true}\' ;;\n'
                '  non_mullvad) echo \'{"mullvad_exit_ip":false}\' ;;\n'
                '  bad_json) echo invalid ;;\n'
                '  http_error) echo \'{"mullvad_exit_ip":true}\'; exit 22 ;;\n'
                'esac\n'
            )
            sleep = path / "sleep"
            sleep.write_text(
                '#!/bin/sh\n[ "$1" = 60 ] && exit 0\n'
                'printf "%s" "$1" > "$CHECK_DELAY"\nexit 77\n'
            )
            curl.chmod(0o755)
            sleep.chmod(0o755)
            env = {
                **os.environ,
                "PATH": f"{path}{os.pathsep}{os.environ['PATH']}",
                "CHECK_RESULT": result,
                "CHECK_ARGS": str(path / "args"),
                "CHECK_DELAY": str(path / "delay"),
            }
            completed = subprocess.run(["/bin/sh", "-ec", self.script], env=env,
                                       text=True, capture_output=True, timeout=10)
            self.assertEqual(completed.returncode, 77)
            return completed, (path / "delay").read_text(), (path / "args").read_text().splitlines()

    def test_success_uses_vpn_interface_and_waits_twelve_hours(self):
        completed, delay, args = self.run_check("success")
        self.assertIn("Mullvad connectivity verified", completed.stdout)
        self.assertEqual(delay, "43200")
        self.assertIn("--interface", args)
        self.assertEqual(args[args.index("--interface") + 1], "tailscale0")
        self.assertIn("https://am.i.mullvad.net/json", args)

    def test_failure_retries_without_reporting_success(self):
        for result in ("non_mullvad", "bad_json", "http_error"):
            with self.subTest(result=result):
                completed, delay, _ = self.run_check(result)
                self.assertEqual(delay, "300")
                self.assertIn("Mullvad connectivity check failed", completed.stderr)
                self.assertNotIn("connectivity verified", completed.stdout)


if __name__ == "__main__":
    unittest.main()
