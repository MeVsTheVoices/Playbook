import copy
import unittest
from unittest.mock import patch

import setup_indexers as setup


def indexer_schema():
    return {
        "definitionName": "example",
        "implementation": "Cardigann",
        "fields": [
            {"name": "baseUrl", "value": "https://default.example/"},
            {"name": "apikey", "value": ""},
        ],
    }


def config():
    return {
        "name": "Example",
        "definitionName": "example",
        "implementation": "Cardigann",
        "enabled": True,
        "priority": 25,
        "fields": {"baseUrl": "https://custom.example/"},
    }


class IndexerSetupTests(unittest.TestCase):
    def test_creates_and_verifies_indexer_then_is_idempotent(self):
        state = []
        test_calls = []
        create_calls = []

        def request(base, path, key, data=None, method="GET"):
            if path.endswith("/schema"):
                return [indexer_schema()]
            if method == "POST" and path.endswith("/test"):
                test_calls.append(copy.deepcopy(data))
                return []
            if path == setup.INDEXER_API:
                if method == "POST":
                    create_calls.append(copy.deepcopy(data))
                    state.append({**copy.deepcopy(data), "id": 1})
                return copy.deepcopy(state)
            raise AssertionError((path, method))

        with patch.object(setup, "api_key", return_value="prowlarr-key"), patch.object(
            setup, "request", side_effect=request
        ):
            setup.configure([config()])
            setup.configure([config()])

        self.assertEqual(len(create_calls), 1)
        self.assertEqual(len(test_calls), 1)
        self.assertEqual(create_calls[0]["fields"][0]["value"], "https://custom.example/")

    def test_updates_managed_fields_and_preserves_unmanaged_credentials(self):
        desired_config = config()
        desired_config["enabled"] = False
        state = [{
            "id": 4,
            "name": "Example",
            "definitionName": "example",
            "implementation": "Cardigann",
            "enable": True,
            "priority": 25,
            "fields": [
                {"name": "baseUrl", "value": "https://old.example/"},
                {"name": "apikey", "value": "private-value"},
            ],
        }]
        updates = []

        def request(base, path, key, data=None, method="GET"):
            if path.endswith("/schema"):
                return [indexer_schema()]
            if method == "POST" and path.endswith("/test"):
                return []
            if method == "PUT":
                updates.append(copy.deepcopy(data))
                state[0] = copy.deepcopy(data)
                return state[0]
            if path == setup.INDEXER_API:
                return copy.deepcopy(state)
            raise AssertionError((path, method))

        with patch.object(setup, "api_key", return_value="prowlarr-key"), patch.object(
            setup, "request", side_effect=request
        ):
            setup.configure([desired_config])

        self.assertEqual(len(updates), 1)
        fields = {field["name"]: field["value"] for field in updates[0]["fields"]}
        self.assertEqual(fields["baseUrl"], "https://custom.example/")
        self.assertEqual(fields["apikey"], "private-value")
        self.assertFalse(updates[0]["enable"])

    def test_refuses_a_name_conflict_without_modifying_prowlarr(self):
        existing = [{
            "name": "Example",
            "definitionName": "different",
            "implementation": "Cardigann",
        }]

        with patch.object(setup, "api_key", return_value="prowlarr-key"), patch.object(
            setup, "request", return_value=existing
        ) as request:
            with self.assertRaisesRegex(RuntimeError, "different indexer"):
                setup.configure([config()])

        self.assertEqual(request.call_count, 2)

    def test_rejects_an_override_missing_from_current_schema(self):
        invalid = config()
        invalid["fields"] = {"missing": "value"}
        state = []

        def request(base, path, key, data=None, method="GET"):
            if path.endswith("/schema"):
                return [indexer_schema()]
            if path == setup.INDEXER_API:
                return state
            raise AssertionError((path, method))

        with patch.object(setup, "api_key", return_value="prowlarr-key"), patch.object(
            setup, "request", side_effect=request
        ):
            with self.assertRaisesRegex(RuntimeError, "no unique missing field"):
                setup.configure([invalid])


if __name__ == "__main__":
    unittest.main()
