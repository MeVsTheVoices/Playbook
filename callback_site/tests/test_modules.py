from __future__ import annotations

import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

APP_DIR = Path(__file__).resolve().parents[1]

PROBE = """
from app import app
from services import admin_auth
client = app.test_client()
account = admin_auth.create_account("test-admin", "test-admin-password")
with client.session_transaction() as session:
    session.update(admin_auth.session_claims(account))
print(client.get("/kubernetes").status_code)
print('href="/kubernetes"' in client.get("/welcome").get_data(as_text=True))
print(client.get("/api/helm/configurations").status_code)
"""


def run_portal(modules: str | None) -> subprocess.CompletedProcess[str]:
    env = {**os.environ, "PYTHONPATH": os.pathsep.join([str(APP_DIR), str(APP_DIR.parent)])}
    env.pop("PLAYBOOK_MODULES", None)
    if modules is not None:
        env["PLAYBOOK_MODULES"] = modules
    with tempfile.TemporaryDirectory(prefix="modules-test-") as data_dir:
        env["CALLBACK_APPDATA_DIR"] = data_dir
        return subprocess.run([sys.executable, "-c", PROBE], cwd=APP_DIR, env=env, capture_output=True, text=True, timeout=60)


class OptionalModuleTests(unittest.TestCase):
    def test_kubernetes_is_absent_unless_enabled(self) -> None:
        result = run_portal(None)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(result.stdout.split(), ["404", "False", "404"])

    def test_enabled_kubernetes_exposes_dashboard_but_not_helm(self) -> None:
        result = run_portal(" Kubernetes ")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(result.stdout.split(), ["200", "True", "404"])

    def test_unknown_module_fails_at_startup(self) -> None:
        result = run_portal("kubernetes,provisoner")
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("Unknown PLAYBOOK_MODULES entries: provisoner", result.stderr)


if __name__ == "__main__":
    unittest.main()
