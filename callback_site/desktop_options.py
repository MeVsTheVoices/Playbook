"""Opt-in desktop setup shared by cloud images and unattended installers."""

from __future__ import annotations

import os
import sys
from typing import Any

import yaml

# Display-manager units refuse to start unless /etc/X11/default-display-manager
# names their exact Debian/Ubuntu binary path, which differs between managers.
DESKTOPS = {
    "none": ([], ""),
    "kde": (["kde-plasma-desktop", "sddm"], "/usr/bin/sddm"),
    "gnome": (["gnome-session", "gdm3"], "/usr/sbin/gdm3"),
    "xfce": (["xfce4", "lightdm"], "/usr/sbin/lightdm"),
}


def validate(options: dict[str, Any], *, supported: bool = True) -> None:
    desktop = options.get("desktop_environment", "none")
    if not isinstance(desktop, str) or desktop not in DESKTOPS:
        raise ValueError("Select no desktop change, KDE Plasma, GNOME or Xfce.")
    wobbly = options.get("kde_wobbly_windows", False)
    if not isinstance(wobbly, bool):
        raise ValueError("kde_wobbly_windows must be true or false.")
    if wobbly and desktop != "kde":
        raise ValueError("Wobbly windows require the KDE Plasma desktop.")
    if desktop != "none" and not supported:
        raise ValueError("Desktop selection requires a Debian/Ubuntu image, not the headless Network Toolkit or Rocky installer.")


def packages(options: dict[str, Any]) -> list[str]:
    validate(options)
    return list(DESKTOPS[options.get("desktop_environment", "none")][0])


def setup_script(options: dict[str, Any]) -> str:
    validate(options)
    desktop = options.get("desktop_environment", "none")
    binary = DESKTOPS[desktop][1]
    if not binary:
        return ""
    manager = binary.rsplit("/", 1)[-1]
    script = (
        "#!/bin/sh\nset -eu\n"
        f"printf '%s\\n' {binary} > /etc/X11/default-display-manager\n"
        f"systemctl enable --force {manager}.service\n"
        "systemctl set-default graphical.target\n"
    )
    if desktop == "kde":
        enabled = "true" if options.get("kde_wobbly_windows", False) else "false"
        script += (
            "install -d -m 0755 /etc/xdg\n"
            "if command -v kwriteconfig6 >/dev/null 2>&1; then writer=kwriteconfig6;\n"
            "elif command -v kwriteconfig5 >/dev/null 2>&1; then writer=kwriteconfig5;\n"
            'else echo "rack-desktop: KDE configuration tool is missing" >&2; exit 1; fi\n'
            f'"$writer" --file /etc/xdg/kwinrc --group Plugins --key wobblywindowsEnabled {enabled}\n'
        )
    return script


def main() -> None:
    options: dict[str, Any] = {
        "desktop_environment": os.environ.get("CLOUD_INIT_DESKTOP_ENVIRONMENT", "none"),
        "kde_wobbly_windows": os.environ.get("CLOUD_INIT_KDE_WOBBLY_WINDOWS", "false"),
    }
    if options["kde_wobbly_windows"] not in ("true", "false"):
        raise ValueError("CLOUD_INIT_KDE_WOBBLY_WINDOWS must be true or false.")
    options["kde_wobbly_windows"] = options["kde_wobbly_windows"] == "true"
    validate(options, supported=os.environ.get("PROFILE") != "network-toolkit")
    if sys.argv[1] == "packages":
        print(" ".join(packages(options)))
    elif sys.argv[1] == "files":
        script = setup_script(options)
        if script:
            print(yaml.safe_dump([{"path": "/usr/local/bin/rack-desktop-setup",
                                  "permissions": "0755", "content": script}], sort_keys=False).rstrip())
    else:
        raise ValueError("Unknown desktop renderer operation.")


if __name__ == "__main__":
    try:
        main()
    except ValueError as exc:
        sys.exit(f"Desktop configuration: {exc}")
