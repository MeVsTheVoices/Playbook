"""Operator feature choices, separate from deployment-provided credentials."""

import json
import os

from modules import enabled_modules
from services.storage import APPDATA_DIR, _atomic_write_text

PREFERENCES_DIR = APPDATA_DIR / "integrations"
LEGACY_KEYS = ("kubernetes", "netbox", "netbox_sync")
KEYS = (*LEGACY_KEYS, "netbox_operator")


def prepare_directory() -> None:
    PREFERENCES_DIR.mkdir(exist_ok=True)
    # The importer uses a different UID and mounts only this subdirectory.
    PREFERENCES_DIR.chmod(0o755)


def available() -> dict[str, bool]:
    return {
        "kubernetes": True,
        "netbox": bool(os.getenv("NETBOX_URL", "").strip()),
        "netbox_sync": bool(os.getenv("NETBOX_SYNC_DIR", "").strip() and os.getenv("NETBOX_SYNC_OWNER", "").strip()),
    }


def current() -> dict[str, bool]:
    try:
        settings = json.loads((PREFERENCES_DIR / "choices.json").read_text(encoding="utf-8"))
    except FileNotFoundError:
        supported = available()
        return {
            "kubernetes": "kubernetes" in enabled_modules(),
            "netbox": supported["netbox"],
            "netbox_sync": supported["netbox_sync"],
            "netbox_operator": False,
        }
    if isinstance(settings, dict) and set(settings) == set(LEGACY_KEYS):
        settings["netbox_operator"] = False
    if not isinstance(settings, dict) or set(settings) != set(KEYS) or any(type(v) is not bool for v in settings.values()):
        raise ValueError("Invalid saved integration choices.")
    if settings["netbox_sync"] and not settings["netbox"]:
        raise ValueError("Saved inventory sync requires NetBox lookup.")
    if settings["netbox_operator"] and not (settings["kubernetes"] and settings["netbox"]):
        raise ValueError("Saved NetBox Operator integration requires Kubernetes and NetBox lookup.")
    return settings


def netbox_operator_enabled() -> bool:
    return available()["netbox"] and current()["netbox_operator"]


def save(choices: dict[str, bool]) -> None:
    supported = available()
    if choices["netbox"] and not supported["netbox"]:
        raise ValueError("Set NETBOX_URL in the deployment before enabling NetBox lookup.")
    if choices["netbox_sync"] and (not choices["netbox"] or not supported["netbox_sync"]):
        raise ValueError("Inventory sync requires NetBox lookup and a configured bundled importer.")
    if choices["netbox_operator"] and not (choices["kubernetes"] and choices["netbox"]):
        raise ValueError("NetBox Operator integration requires Kubernetes and NetBox lookup.")
    # The bundled importer mounts only this directory, read-only. This file contains no credentials.
    _atomic_write_text(PREFERENCES_DIR / "choices.json", json.dumps(choices, sort_keys=True) + "\n", mode=0o644)
