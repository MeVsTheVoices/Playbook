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

SERVICES = (
    ("Sonarr", "sonarr", "servarr-sonarr", 80, "sonarr"),
    ("Radarr", "radarr", "servarr-radarr", 7878, "radarr"),
    ("Lidarr", "lidarr", "servarr-lidarr", 8686, "lidarr"),
    ("Prowlarr", "prowlarr", "servarr-prowlarr", 9696, "prowlarr"),
    ("Bazarr", "bazarr", "servarr-bazarr", 6767, "bazarr"),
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


def api_key(app):
    if app == "bazarr":
        extract = r"""awk '/^auth:/{a=1; next} /^[^ ]/{a=0} a && /^  apikey:/{sub(/^  apikey: */, ""); gsub(/\047/, ""); print; exit}' /config/config/config.yaml"""
    else:
        extract = r"sed -n 's:.*<ApiKey>\([^<]*\)</ApiKey>.*:\1:p' /config/config/config.xml"
    command = [
        "kubectl", "exec", "-n", "servarr", f"deployment/servarr-{app}",
        "-c", "servarr", "--", "sh", "-c", extract,
    ]
    result = subprocess.run(command, capture_output=True, check=False)
    key = result.stdout.strip()
    if result.returncode or not key or not key.isascii() or b"\n" in key:
        raise RuntimeError(f"Could not read the {app} API key")
    return key.decode("ascii")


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


def ingress_urls():
    result = subprocess.run(
        ["kubectl", "get", "ingress", "-n", "servarr", "-o", "json"],
        capture_output=True, check=False,
    )
    if result.returncode:
        raise RuntimeError("Could not read Servarr ingresses with kubectl")
    try:
        entries = json.loads(result.stdout)["items"]
        ingresses = {entry["metadata"]["name"]: entry for entry in entries}
        urls = {}
        for name, _, _, _, ingress in SERVICES:
            entry = ingresses.get(f"servarr-{ingress}")
            if not entry or entry["spec"].get("ingressClassName") != "tailscale":
                raise RuntimeError(f"{name} Tailscale ingress is missing")
            hosts = entry.get("status", {}).get("loadBalancer", {}).get("ingress", [])
            if len(hosts) != 1:
                raise RuntimeError(f"{name} Tailscale ingress does not have one assigned hostname")
            hostname = hosts[0].get("hostname", "").lower()
            labels = hostname.split(".")
            if (len(labels) < 3 or labels[-2:] != ["ts", "net"]
                    or not all(label and len(label) <= 63
                               and label[0].isalnum() and label[-1].isalnum()
                               and label.isascii()
                               and all(c.isalnum() or c == "-" for c in label)
                               for label in labels)):
                raise RuntimeError(f"{name} Tailscale ingress has an invalid hostname")
            urls[name] = f"https://{hostname}"
        return urls
    except (ValueError, KeyError, TypeError, AttributeError) as error:
        raise RuntimeError("kubectl returned invalid Servarr ingress data") from error


def configure(client, urls):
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
        href = urls[name]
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
                    or not detail.get("app") or detail["app"]["id"] != app_id
                    or detail.get("externalUrl") not in (None, "", href)):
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
        if kind == "jellyfin":
            result = client.request("/api/integrations/request", {
                "integrationId": integration_id, "method": "GET", "path": "/System/Endpoint",
            }, "POST")
            if not isinstance(result, dict) or result.get("ok") is not True or result.get("status") != 200:
                raise RuntimeError("Homarr Jellyfin authentication failed")

        board = client.query("board.getBoardByName", {"name": BOARD})
        if board["id"] != board_id or board.get("isPublic") is not False:
            raise RuntimeError("Servarr board changed or is no longer private")
        matching = [item for item in board["items"]
                    if item["kind"] == "app" and item["options"].get("appId") == app_id]
        if len(matching) > 1:
            raise RuntimeError(f"{name} has duplicate board tiles")
        if not matching:
            client.request("/api/boards/items", {
                "boardId": board_id, "kind": "app",
                "options": {
                    "appId": app_id, "openIn": "newTab", "showTitle": True,
                    "descriptionDisplayMode": "hidden", "layout": "column", "pingEnabled": False,
                },
            }, "POST")
            board = client.query("board.getBoardByName", {"name": BOARD})
            matching = [item for item in board["items"]
                        if item["kind"] == "app" and item["options"].get("appId") == app_id]
            if len(matching) != 1:
                raise RuntimeError(f"{name} tile could not be verified uniquely")
        print(f"{name}: connection and board tile verified.")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--url", default="http://127.0.0.1:7575")
    args = parser.parse_args()
    if not sys.stdin.isatty():
        parser.error("an interactive terminal is required for credentials")
    try:
        urls = ingress_urls()
        key = getpass.getpass("Writable Homarr administrator API key: ").strip()
        if not key:
            raise RuntimeError("Homarr API key is required")
        configure(Homarr(args.url, key), urls)
    except (OSError, RuntimeError, ValueError, KeyError, TypeError, subprocess.SubprocessError) as error:
        print(f"Homarr integration failed: {error}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
