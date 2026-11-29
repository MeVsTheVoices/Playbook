import contextlib
import io
import unittest
import urllib.error
from unittest.mock import call, patch

import setup_cleanuparr


class SetupTests(unittest.TestCase):
    def test_creates_account_and_verifies_login(self):
        responses = [
            {"setupCompleted": False}, {"userId": "id"}, {},
            {"requiresTwoFactor": False, "tokens": {"accessToken": "token"}},
            {"setupCompleted": True},
        ]
        with patch.object(setup_cleanuparr, "request", side_effect=responses) as request, \
                contextlib.redirect_stdout(io.StringIO()) as output:
            setup_cleanuparr.configure("test-user", "test-password")
        self.assertIn(call("/api/auth/setup/account", {"username": "test-user", "password": "test-password"}),
                      request.call_args_list)
        self.assertIn(call("/api/auth/setup/complete", {}), request.call_args_list)
        self.assertNotIn("test-password", output.getvalue())

    def test_existing_account_is_only_verified(self):
        responses = [
            {"setupCompleted": True},
            {"requiresTwoFactor": False, "tokens": {"accessToken": "token"}},
            {"setupCompleted": True},
        ]
        with patch.object(setup_cleanuparr, "request", side_effect=responses) as request, \
                contextlib.redirect_stdout(io.StringIO()):
            setup_cleanuparr.configure("test-user", "test-password")
        self.assertFalse(any("setup/" in c.args[0] for c in request.call_args_list))

    def test_refuses_to_complete_an_existing_unfinished_account(self):
        conflict = urllib.error.HTTPError("http://example.test", 409, "conflict", {}, None)
        with patch.object(setup_cleanuparr, "request",
                          side_effect=[{"setupCompleted": False}, conflict]) as request, \
                self.assertRaisesRegex(ValueError, "refusing to complete"):
            setup_cleanuparr.configure("test-user", "test-password")
        self.assertEqual(request.call_count, 2)

    def test_rejects_short_password_before_making_changes(self):
        with patch.object(setup_cleanuparr, "request") as request, \
                self.assertRaises(ValueError):
            setup_cleanuparr.configure("test-user", "short")
        request.assert_not_called()


if __name__ == "__main__":
    unittest.main()
