#!/usr/bin/env python3
"""Apply the repository-managed Prowlarr indexer configuration."""

import argparse
import copy
import json
import sys
from pathlib import Path

from setup_integrations import PROWLARR, api_key, request


CONFIG_PATH = Path(__file__).with_name("indexers.json")
INDEXER_API = "/api/v1/indexer"


def load_config(path=CONFIG_PATH):
    try:
        document = json.loads(path.read_text())
    except OSError as error:
        raise RuntimeError(f"Could not read indexer configuration: {path}") from error
    except json.JSONDecodeError as error:
        raise RuntimeError(f"Invalid JSON in indexer configuration: {path}") from error
    if not isinstance(document, dict) or not isinstance(document.get("indexers"), list):
        raise RuntimeError("Indexer configuration must contain an indexers list")
    return validate_config(document["indexers"])


def validate_config(indexers):
    names = set()
    definitions = set()
    validated = []
    for indexer in indexers:
        if not isinstance(indexer, dict):
            raise RuntimeError("Each indexer configuration must be an object")
        for key in ("name", "definitionName", "implementation"):
            if not isinstance(indexer.get(key), str) or not indexer[key].strip():
                raise RuntimeError(f"Indexer configuration requires a nonempty {key}")
        name = indexer["name"]
        definition = indexer["definitionName"]
        if name in names or definition in definitions:
            raise RuntimeError("Indexer names and definitions must be unique")
        names.add(name)
        definitions.add(definition)
        if not isinstance(indexer.get("enabled"), bool):
            raise RuntimeError(f"{name} must set enabled to true or false")
        priority = indexer.get("priority")
        if isinstance(priority, bool) or not isinstance(priority, int):
            raise RuntimeError(f"{name} must set an integer priority")
        fields = indexer.get("fields")
        if not isinstance(fields, dict) or any(
            not isinstance(field_name, str) or not field_name
            for field_name in fields
        ):
            raise RuntimeError(f"{name} fields must be an object with named fields")
        validated.append(indexer)
    return validated


def apply_fields(indexer, overrides, name):
    fields = indexer.get("fields")
    if not isinstance(fields, list):
        raise RuntimeError(f"Prowlarr returned invalid fields for {name}")
    for field_name, value in overrides.items():
        matches = [field for field in fields if field.get("name") == field_name]
        if len(matches) != 1:
            raise RuntimeError(
                f"Prowlarr schema for {name} has no unique {field_name} field"
            )
        matches[0]["value"] = value


def managed_values_match(existing, config):
    fields = {
        field.get("name"): field.get("value")
        for field in existing.get("fields", [])
        if isinstance(field, dict)
    }
    return (
        existing.get("enable") is config["enabled"]
        and existing.get("priority") == config["priority"]
        and all(fields.get(name) == value for name, value in config["fields"].items())
    )


def find_unique(items, predicate, description):
    matches = [item for item in items if predicate(item)]
    if len(matches) > 1:
        raise RuntimeError(f"Prowlarr returned multiple {description} indexers")
    return matches[0] if matches else None


def test_indexer(indexer, key, name):
    result = request(PROWLARR, INDEXER_API + "/test", key, indexer, "POST")
    if result not in (None, {}, []):
        raise RuntimeError(f"Prowlarr indexer test failed for {name}")


def verify_indexer(config, key):
    items = request(PROWLARR, INDEXER_API, key)
    if not isinstance(items, list):
        raise RuntimeError("Prowlarr returned invalid indexers")
    item = find_unique(
        items,
        lambda candidate: candidate.get("name") == config["name"],
        config["name"],
    )
    if (
        item is None
        or item.get("definitionName") != config["definitionName"]
        or item.get("implementation") != config["implementation"]
        or not managed_values_match(item, config)
    ):
        raise RuntimeError(f"Prowlarr configuration could not be verified for {config['name']}")


def configure(indexers=None):
    indexers = validate_config(indexers) if indexers is not None else load_config()
    key = api_key("prowlarr")
    existing = request(PROWLARR, INDEXER_API, key)
    schemas = request(PROWLARR, INDEXER_API + "/schema", key)
    if not isinstance(existing, list) or not isinstance(schemas, list):
        raise RuntimeError("Prowlarr returned invalid indexer data")

    for config in indexers:
        same_name = find_unique(
            existing,
            lambda item: item.get("name") == config["name"],
            config["name"],
        )
        same_definition = [
            item for item in existing
            if item.get("definitionName") == config["definitionName"]
        ]
        if same_name is not None:
            if (
                same_name.get("definitionName") != config["definitionName"]
                or same_name.get("implementation") != config["implementation"]
            ):
                raise RuntimeError(
                    f"Prowlarr already has a different indexer named {config['name']}"
                )
            if any(item.get("name") != config["name"] for item in same_definition):
                raise RuntimeError(
                    f"Prowlarr has {config['definitionName']} under another name"
                )
            if managed_values_match(same_name, config):
                print(f"{config['name']} already matches the repository configuration.")
                continue
            desired = copy.deepcopy(same_name)
            desired["enable"] = config["enabled"]
            desired["priority"] = config["priority"]
            apply_fields(desired, config["fields"], config["name"])
            indexer_id = desired.get("id")
            if isinstance(indexer_id, bool) or not isinstance(indexer_id, int):
                raise RuntimeError(f"Prowlarr returned an invalid ID for {config['name']}")
            test_indexer(desired, key, config["name"])
            request(PROWLARR, f"{INDEXER_API}/{indexer_id}", key, desired, "PUT")
            verify_indexer(config, key)
            print(f"Updated {config['name']} from the repository configuration.")
            existing = request(PROWLARR, INDEXER_API, key)
            continue

        if same_definition:
            raise RuntimeError(
                f"Prowlarr already has {config['definitionName']} under another name"
            )
        matches = [
            schema for schema in schemas
            if schema.get("definitionName") == config["definitionName"]
            and schema.get("implementation") == config["implementation"]
        ]
        if len(matches) != 1:
            raise RuntimeError(
                f"Prowlarr did not provide a unique schema for {config['name']}"
            )
        desired = copy.deepcopy(matches[0])
        desired["name"] = config["name"]
        desired["enable"] = config["enabled"]
        desired["priority"] = config["priority"]
        apply_fields(desired, config["fields"], config["name"])
        test_indexer(desired, key, config["name"])
        request(PROWLARR, INDEXER_API, key, desired, "POST")
        verify_indexer(config, key)
        print(f"Added {config['name']} from the repository configuration.")
        existing = request(PROWLARR, INDEXER_API, key)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.parse_args()
    try:
        configure()
    except (OSError, RuntimeError) as error:
        print(f"Indexer setup failed: {error}", file=sys.stderr)
        sys.exit(1)
