from __future__ import annotations

import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import services.storage as storage


class StoragePermissionTests(unittest.TestCase):
    def test_refuses_shared_system_directory_without_chmod(self) -> None:
        with patch.object(storage, "APPDATA_DIR", Path("/etc")), patch.object(
            storage.os, "chmod",
        ) as chmod:
            with self.assertRaisesRegex(RuntimeError, "unsafe application data directory"):
                storage._secure_appdata()

        chmod.assert_not_called()

    def test_secret_state_stays_private_under_permissive_umask(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            appdata = Path(tmp) / "appdata"
            appdata.mkdir()
            appdata.chmod(0o777)
            secret_file = appdata / "node_provisioning.json"
            secret_file.write_text('{"password":"old"}', encoding="utf-8")
            secret_file.chmod(0o666)

            with patch.object(storage, "APPDATA_DIR", appdata), \
                 patch.object(storage, "DATA_DIR", appdata), \
                 patch.object(storage, "NODE_PROVISION_FILE", secret_file):
                old_umask = os.umask(0)
                try:
                    storage._secure_appdata()
                    self.assertEqual(appdata.stat().st_mode & 0o777, 0o700)
                    self.assertEqual(secret_file.stat().st_mode & 0o777, 0o600)
                    storage._atomic_write_text(secret_file, '{"password":"new"}')
                finally:
                    os.umask(old_umask)

            self.assertEqual(secret_file.stat().st_mode & 0o777, 0o600)
            self.assertEqual(secret_file.read_text(encoding="utf-8"), '{"password":"new"}')

    def test_rejects_symlinked_provisioning_state(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            appdata = Path(tmp) / "appdata"
            appdata.mkdir()
            secret_file = Path(tmp) / "secret.json"
            secret_file.write_text('{"password":"old"}', encoding="utf-8")
            symlink = appdata / "node_provisioning.json"
            symlink.symlink_to(secret_file)

            with patch.object(storage, "APPDATA_DIR", appdata), patch.object(
                storage, "NODE_PROVISION_FILE", symlink,
            ):
                with self.assertRaisesRegex(RuntimeError, "symlink for node provisioning state"):
                    storage._secure_appdata()
