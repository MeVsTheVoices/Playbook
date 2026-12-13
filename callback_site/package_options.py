"""Package-name validation shared by imaging profiles and Node Ops."""

from __future__ import annotations

import re
from typing import Any


def package_names(raw: Any, label: str = "Extra packages", *, debian_only: bool = True) -> list[str]:
    kind = "Debian package names" if debian_only else "Linux package names"
    pattern = r"[a-z0-9][a-z0-9+.-]+" if debian_only else r"[A-Za-z0-9][A-Za-z0-9+_.:-]*"
    if isinstance(raw, str):
        items = re.split(r"[,\s]+", raw.strip()) if raw.strip() else []
    elif isinstance(raw, list):
        items = raw
    else:
        raise ValueError(f"{label} must be a list of {kind}.")
    packages = []
    for item in items:
        if not isinstance(item, str) or not re.fullmatch(pattern, item.strip()):
            raise ValueError(f"{label} must contain only {kind} (no versions, URLs or command options).")
        package = item.strip()
        if debian_only and package == "nvim":
            raise ValueError(f"{label}: use 'neovim', the Debian/Ubuntu package name, not 'nvim'.")
        if package not in packages:
            packages.append(package)
    return packages


SNAP_NAME = r"(?=[a-z0-9-]*[a-z])[a-z0-9](?:[a-z0-9-]{0,38}[a-z0-9])?"


def snap_names(raw: Any, label: str = "Snap packages") -> list[str]:
    """Validate snap names; a ``:classic`` suffix requests classic confinement."""
    if isinstance(raw, str):
        items = re.split(r"[,\s]+", raw.strip()) if raw.strip() else []
    elif isinstance(raw, list):
        items = raw
    else:
        raise ValueError(f"{label} must be a list of snap names.")
    snaps: list[str] = []
    seen: set[str] = set()
    for item in items:
        if not isinstance(item, str) or not re.fullmatch(rf"{SNAP_NAME}(?::classic)?", item.strip()):
            raise ValueError(f"{label} must contain only snap names, optionally suffixed with :classic "
                             "(no channels, versions, URLs or command options).")
        snap = item.strip()
        name = snap.split(":", 1)[0]
        if name in seen:
            raise ValueError(f"{label}: list {name} only once.")
        seen.add(name)
        snaps.append(snap)
    return snaps


def snap_specs(snaps: list[str]) -> list[dict[str, Any]]:
    return [{"name": snap.split(":", 1)[0], "classic": snap.endswith(":classic")} for snap in snaps]
