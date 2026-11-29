import contextlib
import io
import json
import unittest
from unittest.mock import MagicMock, patch

import setup_arr


class SetupTests(unittest.TestCase):
    def setUp(self):
        self.client = MagicMock()
        self.info = {"apiRoot": "/api/v3", "apiKey": "test-key"}
        self.initial = {
            "id": 1, "authenticationMethod": "none", "authenticationRequired": "enabled",
            "username": "", "password": "", "unrelatedSetting": "unchanged",
        }

    def test_initial_setup_preserves_settings_and_verifies_login(self):
        configured = dict(self.initial, authenticationMethod="forms", username="test-user")
        with patch.object(setup_arr, "new_client", return_value=(self.client, object())), \
                patch.object(setup_arr, "initialize", side_effect=[self.info, self.info, None]), \
                patch.object(setup_arr, "get_config", side_effect=[self.initial, configured]), \
                patch.object(setup_arr, "login", return_value=True), \
                contextlib.redirect_stdout(io.StringIO()) as output:
            setup_arr.configure("sonarr", "test-user", "test-password")
        req = self.client.open.call_args.args[0]
        data = json.loads(req.data)
        self.assertEqual(req.get_method(), "PUT")
        self.assertEqual(data["unrelatedSetting"], "unchanged")
        self.assertEqual(data["passwordConfirmation"], "test-password")
        self.assertNotIn("test-password", output.getvalue())

    def test_refuses_incomplete_existing_credentials(self):
        self.initial["username"] = "existing-user"
        with patch.object(setup_arr, "new_client", return_value=(self.client, object())), \
                patch.object(setup_arr, "initialize", return_value=self.info), \
                patch.object(setup_arr, "get_config", return_value=self.initial), \
                self.assertRaisesRegex(ValueError, "refusing to overwrite"):
            setup_arr.configure("sonarr", "new-user", "new-password")
        self.client.open.assert_not_called()

    def test_refuses_to_change_local_address_bypass(self):
        self.initial["authenticationRequired"] = "disabledForLocalAddresses"
        with patch.object(setup_arr, "new_client", return_value=(self.client, object())), \
                patch.object(setup_arr, "initialize", return_value=self.info), \
                patch.object(setup_arr, "get_config", return_value=self.initial), \
                self.assertRaisesRegex(ValueError, "refusing to change"):
            setup_arr.configure("sonarr", "new-user", "new-password")
        self.client.open.assert_not_called()

    def test_refuses_wrong_existing_login(self):
        with patch.object(setup_arr, "new_client", return_value=(self.client, object())), \
                patch.object(setup_arr, "initialize", return_value=None), \
                patch.object(setup_arr, "login", return_value=False), \
                self.assertRaisesRegex(ValueError, "refusing to overwrite"):
            setup_arr.configure("sonarr", "new-user", "new-password")
        self.client.open.assert_not_called()


if __name__ == "__main__":
    unittest.main()
