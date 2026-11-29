#!/usr/bin/env python3
"""Add the Servarr services to a private Homarr board, on explicit request."""

import argparse
import getpass
import json
import subprocess
import sys
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "servarr" / "runner"))
from setup_integrations import api_key


SERVICES = (
    ("Sonarr", "sonarr", "servarr-sonarr", 80, "sonarr"),
    ("Radarr", "radarr", "servarr-radarr", 7878, "radarr"),
    ("Lidarr", "lidarr", "servarr-lidarr", 8686, "lidarr"),
    ("Prowlarr", "prowlarr", "servarr-prowlarr", 9696, "prowlarr"),
    ("Bazarr", "bazarr", "servarr-bazarr", 6767, None),
    ("qBittorrent", "qBittorrent", "servarr-qbittorrent-web", 8080, "qbittorrent"),
    ("Jellyfin", "jellyfin", "servarr-jellyfin", 8096, "jellyfin"),
    ("Seerr", "seerr", "servarr-seerr", 5055, "seerr"),
)
BOARD = "Playbook-Servarr"


class NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


class Homarr:
    def __init__(self, base, key):
        parsed = urllib.parse.urlsplit(base)
        if (parsed.scheme != "http" or parsed.hostname not in ("127.0.0.1", "localhost")
                or parsed.username or parsed.password or parsed.path not in ("", "/")
                or parsed.query or parsed.fragment):
            raise ValueError("Homarr must be accessed through a localhost HTTP port-forward")
        self.base = base.rstrip("/")
        self.key = key
        self.opener = urllib.request.build_opener(urllib.request.ProxyHandler({}), NoRedirect())

    def request(self, path, data=None, method="GET"):
        headers = {"ApiKey": self.key}
        body = None
        if data is not None:
            headers["Content-Type"] = "application/json"
            body = json.dumps(data).encode()
        request = urllib.request.Request(self.base + path, data=body, headers=headers, method=method)
        try:
            with self.opener.open(request, timeout=30) as response:
                return json.load(response)
        except urllib.error.HTTPError as error:
            error.close()
            raise RuntimeError(f"Homarr {path.split('?')[0]} returned HTTP {error.code}") from error
        except (urllib.error.URLError, TimeoutError, json.JSONDecodeError) as error:
            raise RuntimeError(f"Homarr {path.split('?')[0]} failed or returned invalid JSON") from error

    def query(self, procedure, data=None):
        suffix = "" if data is None else "?" + urllib.parse.urlencode({
            "input": json.dumps({"json": data}),
        })
        result = self.request("/api/trpc/" + procedure + suffix)
        try:
            return result["result"]["data"]["json"]
        except (KeyError, TypeError) as error:
            raise RuntimeError(f"Invalid response from Homarr {procedure}") from error

    def mutate(self, procedure, data):
        result = self.request("/api/trpc/" + procedure, {"json": data}, "POST")
        try:
            return result["result"]["data"]["json"]
        except (KeyError, TypeError) as error:
            raise RuntimeError(f"Invalid response from Homarr {procedure}") from error


def credentials(kind):
    if kind in ("sonarr", "radarr", "lidarr", "prowlarr", "bazarr"):
        return [{"kind": "apiKey", "value": api_key(kind)}]
    if kind == "qBittorrent":
        username = input("qBittorrent username: ").strip()
        password = getpass.getpass("qBittorrent password: ")
        if not username or not password:
            raise RuntimeError("qBittorrent username and password are required")
        return [{"kind": "username", "value": username}, {"kind": "password", "value": password}]
    key = getpass.getpass(f"{kind.capitalize()} API key: ").strip()
    if not key:
        raise RuntimeError(f"{kind.capitalize()} API key is required")
    return [{"kind": "apiKey", "value": key}]


def configure(client, tailnet):
    apps = client.request("/api/apps")
    integrations = client.query("integration.all")
    boards = client.request("/api/boards")
    if not all(isinstance(value, list) for value in (apps, integrations, boards)):
        raise RuntimeError("Homarr returned an invalid list")
    matches = [board for board in boards if board["name"].lower() == BOARD.lower()]
    if len(matches) > 1:
        raise RuntimeError("Multiple matching boards found")
    if matches:
        if matches[0]["isPublic"]:
            raise RuntimeError("The existing Servarr board is public; refusing to expose integrations")
        board_id = matches[0]["id"]
    else:
        board_id = client.request("/api/boards", {
            "name": BOARD, "columnCount": 12, "isPublic": False,
        }, "POST")["boardId"]

    for name, kind, host, port, ingress in SERVICES:
        url = f"http://{host}.servarr.svc.cluster.local:{port}"
        href = f"https://{ingress}.{tailnet}" if ingress else None
        found_apps = [app for app in apps if app["name"].lower() == name.lower()]
        if len(found_apps) > 1 or (found_apps and found_apps[0]["href"] != href):
            raise RuntimeError(f"{name} has a conflicting Homarr app")
        if found_apps:
            app_id = found_apps[0]["id"]
        else:
            app_id = client.request("/api/apps", {
                "name": name, "description": None,
                "iconUrl": f"https://cdn.jsdelivr.net/gh/homarr-labs/dashboard-icons@master/svg/{name.lower()}.svg",
                "href": href, "pingUrl": None,
            }, "POST")["id"]

        found = [item for item in integrations if item["name"].lower() == name.lower()]
        if len(found) > 1:
            raise RuntimeError(f"Multiple {name} integrations exist")
        if found:
            item = found[0]
            detail = client.query("integration.byId", {"id": item["id"]})
            if (item["kind"] != kind or item["url"].rstrip("/") != url
                    or not detail.get("app") or detail["app"]["id"] != app_id):
                raise RuntimeError(f"{name} has a conflicting Homarr integration")
            integration_id = item["id"]
        else:
            result = client.mutate("integration.create", {
                "name": name, "url": url, "kind": kind, "secrets": credentials(kind),
                "attemptSearchEngineCreation": False, "app": {"id": app_id},
            })
            if not isinstance(result, dict) or not isinstance(result.get("integration"), dict):
                raise RuntimeError(f"Homarr could not connect to {name}; check its credentials and network access")
            integration_id = result["integration"]["id"]
        test = client.request(
            "/api/integrations/" + urllib.parse.quote(integration_id, safe="") + "/test-connection"
        )
        if not isinstance(test, dict) or test.get("success") is not True:
            raise RuntimeError(f"Homarr connection to {name} failed its test")

        board = client.query("board.getBoardByName", {"name": BOARD})
        if board["id"] != board_id or board.get("isPublic") is not False:
            raise RuntimeError("Servarr board changed or is no longer private")
        if not any(item["kind"] == "app" and item["options"].get("appId") == app_id
                   for item in board["items"]):
            client.request("/api/boards/items", {
                "boardId": board_id, "kind": "app",
                "options": {
                    "appId": app_id, "openIn": "newTab", "showTitle": True,
                    "descriptionDisplayMode": "hidden", "layout": "column", "pingEnabled": False,
                },
            }, "POST")
            board = client.query("board.getBoardByName", {"name": BOARD})
            if not any(item["kind"] == "app" and item["options"].get("appId") == app_id
                       for item in board["items"]):
                raise RuntimeError(f"{name} tile could not be verified")
        print(f"{name}: connection and board tile verified.")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--url", default="http://127.0.0.1:7575")
    parser.add_argument("--tailnet", required=True, help="actual tailnet DNS suffix, e.g. example.ts.net")
    args = parser.parse_args()
    if not sys.stdin.isatty():
        parser.error("an interactive terminal is required for credentials")
    if not all(part and part.replace("-", "").isalnum() and part.isascii()
               for part in args.tailnet.split(".")):
        parser.error("tailnet must be a DNS suffix")
    try:
        key = getpass.getpass("Writable Homarr administrator API key: ").strip()
        if not key:
            raise RuntimeError("Homarr API key is required")
        configure(Homarr(args.url, key), args.tailnet)
    except (OSError, RuntimeError, ValueError, KeyError, TypeError, subprocess.SubprocessError) as error:
        print(f"Homarr integration failed: {error}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
