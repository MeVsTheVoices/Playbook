#!/usr/bin/env python3
import http.cookiejar
import json
import os
import sys
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path


URL = "http://servarr-qbittorrent-web:8080"
BOOTSTRAP_PASSWORD = Path("/tmp/servarr-qbittorrent-bootstrap")


def client():
    return urllib.request.build_opener(
        urllib.request.HTTPCookieProcessor(http.cookiejar.CookieJar())
    )


def request(opener, path, fields=None):
    data = None if fields is None else urllib.parse.urlencode(fields).encode()
    req = urllib.request.Request(
        URL + path,
        data=data,
        headers={"Origin": URL, "Referer": URL + "/"},
    )
    with opener.open(req, timeout=15) as response:
        return response.read()


def login(opener, username, password):
    return request(opener, "/api/v2/auth/login", {
        "username": username,
        "password": password,
    }) == b"Ok."


def configure(username, password):
    if not username or not password:
        raise ValueError("Both application credentials must be nonempty")

    opener = client()
    already_configured = login(opener, username, password)
    if not already_configured:
        temporary_password = BOOTSTRAP_PASSWORD.read_text().strip()
        if not login(opener, "admin", temporary_password):
            raise ValueError("qBittorrent bootstrap authentication failed")

    current = json.loads(request(opener, "/api/v2/app/preferences"))
    save_path = current.get("save_path")
    if not isinstance(save_path, str) or save_path.rstrip("/") not in {
        "/downloads", "/media/downloads",
    }:
        raise ValueError("qBittorrent has a different downloads directory; refusing to overwrite it")
    preferences = {
        "current_network_interface": "tailscale0",
        "save_path": "/media/downloads/",
    }
    if not already_configured:
        preferences.update({"web_ui_username": username, "web_ui_password": password})
    request(opener, "/api/v2/app/setPreferences", {"json": json.dumps(preferences)})

    verifier = client()
    if not login(verifier, username, password):
        raise ValueError("qBittorrent did not accept the requested credentials")
    current = json.loads(request(verifier, "/api/v2/app/preferences"))
    if current.get("current_network_interface") != "tailscale0":
        raise ValueError("qBittorrent did not bind to tailscale0")
    if current.get("save_path", "").rstrip("/") != "/media/downloads":
        raise ValueError("qBittorrent did not use the shared downloads directory")
    print("qBittorrent credentials, VPN binding and downloads directory verified.")


if __name__ == "__main__":
    try:
        configure(os.environ["APP_USER"], os.environ["APP_PASSWORD"])
    except urllib.error.HTTPError as exc:
        print(f"qBittorrent API returned HTTP {exc.code}.", file=sys.stderr)
        sys.exit(1)
    except urllib.error.URLError:
        print("qBittorrent API is unreachable.", file=sys.stderr)
        sys.exit(1)
    except (KeyError, OSError, ValueError) as exc:
        print(f"qBittorrent setup failed: {exc}", file=sys.stderr)
        sys.exit(1)
