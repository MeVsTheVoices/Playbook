"""Shared validation for explicitly authorized unattended UEFI installer media."""

from __future__ import annotations

import re
from typing import Any

from domain_defaults import IMAGE_CATALOG
from package_options import package_names

UEFI_PROFILES = ("uefi-x86_64", "uefi-arm64")
SSH_KEY = re.compile(r"(?:ssh-ed25519|ssh-rsa|ecdsa-sha2-nistp(?:256|384|521)) [A-Za-z0-9+/=]+(?: [^\r\n\"]*)?")


def is_installer(payload: dict[str, Any]) -> bool:
    return payload.get("workflow") == "uefi-installer" or payload.get("profile") in UEFI_PROFILES


def validate(payload: dict[str, Any]) -> dict[str, Any]:
    if payload.get("workflow") != "uefi-installer":
        raise ValueError("UEFI profiles require workflow=uefi-installer.")
    if payload.get("install_authorized") is not True:
        raise ValueError("Explicit authorization to erase the target machine's sole eligible disk is required at USB creation.")
    entry = next((entry for entry in IMAGE_CATALOG if entry["id"] == payload.get("catalog_id")), None)
    if not entry or entry.get("workflow") != "uefi-installer" or payload.get("profile") not in entry["profiles"]:
        raise ValueError("Select an architecture-compatible unattended installer catalog entry.")
    if payload.get("distribution", "standard") != "standard":
        raise ValueError("UEFI installation currently provisions a baseline OS, not the Pi/K3s workflow.")
    if payload.get("image_file") or payload.get("workspace"):
        raise ValueError("UEFI mode accepts the pinned catalog ISO, not local image or workspace overrides.")
    for field in ("image_url", "image_sha256"):
        if payload.get(field) and payload[field] != entry[field]:
            raise ValueError("UEFI media requires the pinned catalog URL and checksum.")
    options = payload.get("cloud_init_options") or {}
    if not isinstance(options, dict):
        raise ValueError("cloud_init_options must be an object.")
    supported = {"username", "full_name", "shell", "timezone", "locale", "install_nfs_client",
                 "extra_ssh_keys", "packages", "runcmd", "install_cli_tools"}
    unsupported = [key for key, value in options.items()
                   if key not in supported and value not in (False, None, "", [], {})]
    if unsupported:
        raise ValueError("UEFI baseline does not support Pi-specific options: " + ", ".join(sorted(unsupported)))
    install_nfs_client = options.get("install_nfs_client", True)
    if not isinstance(install_nfs_client, bool):
        raise ValueError("install_nfs_client must be true or false.")
    install_cli_tools = options.get("install_cli_tools", False)
    if not isinstance(install_cli_tools, bool):
        raise ValueError("install_cli_tools must be true or false.")
    if install_cli_tools and entry["installer_family"] != "ubuntu":
        raise ValueError("Everyday CLI tools are currently supported only for Ubuntu UEFI installers.")
    username = options.get("username") or "rackadmin"
    if not isinstance(username, str) or not re.fullmatch(r"[a-z_][a-z0-9_-]{0,30}", username) or username in {"root", "nobody"}:
        raise ValueError("Select a non-root administrative username.")
    timezone = options.get("timezone") or "UTC"
    if not isinstance(timezone, str) or not re.fullmatch(r"[A-Za-z0-9_+/-]+", timezone) or ".." in timezone:
        raise ValueError("Invalid timezone.")
    locale = options.get("locale") or "en_US.UTF-8"
    if not isinstance(locale, str) or not re.fullmatch(r"[A-Za-z0-9_.@-]+", locale):
        raise ValueError("Invalid locale.")
    full_name = options.get("full_name") or ""
    if not isinstance(full_name, str) or len(full_name) > 128 or any(ord(c) < 32 or ord(c) == 127 or c == ":" for c in full_name):
        raise ValueError("Invalid full name.")
    shell = options.get("shell") or "/bin/bash"
    if shell not in ("/bin/bash", "/bin/sh"):
        raise ValueError("UEFI installers support /bin/bash or /bin/sh as the login shell.")
    keys = options.get("extra_ssh_keys", [])
    if not isinstance(keys, list) or any(
        not isinstance(key, str) or not SSH_KEY.fullmatch(key) or any(ord(c) < 32 or ord(c) == 127 for c in key)
        for key in keys
    ):
        raise ValueError("Additional SSH keys must be valid single-line public keys.")
    packages = package_names(options.get("packages", []), debian_only=entry["installer_family"] == "ubuntu")
    if any(not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9+_.-]*", package) for package in packages):
        raise ValueError("Extra packages must be package names without versions or repository selectors.")
    commands = options.get("runcmd", [])
    if not isinstance(commands, list) or any(
        not isinstance(command, str) or not command.strip() or "\x00" in command or "\n" in command or "\r" in command
        for command in commands
    ):
        raise ValueError("First-boot commands must be a list of non-empty single-line commands.")
    payload.update(image_url=entry["image_url"], image_sha256=entry["image_sha256"],
                   cloud_init_options={"username": username, "timezone": timezone, "locale": locale,
                                       "install_nfs_client": install_nfs_client, "full_name": full_name,
                                       "shell": shell, "extra_ssh_keys": keys, "packages": packages,
                                       "runcmd": commands, "install_cli_tools": install_cli_tools})
    return entry
