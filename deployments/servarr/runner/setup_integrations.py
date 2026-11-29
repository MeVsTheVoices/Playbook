#!/usr/bin/env python3
"""Connect the Arr applications using their existing, locally retrieved keys."""

import argparse
import getpass
import json
import re
import subprocess
import sys


APPS = {
    "sonarr": ("http://servarr-sonarr:80", "v3", "/media/tv"),
    "radarr": ("http://servarr-radarr:7878", "v3", "/media/movies"),
    "lidarr": ("http://servarr-lidarr:8686", "v1", "/media/music"),
}
PROWLARR = "http://servarr-prowlarr:9696"
RUNNER_REQUEST = r"""
import http.cookiejar
import json
import sys
import urllib.error
import urllib.parse
import urllib.request

request = json.load(sys.stdin)
if request.get("operation") == "prepare_qbittorrent":
    base = "http://servarr-qbittorrent-web:8080"
    opener = urllib.request.build_opener(
        urllib.request.HTTPCookieProcessor(http.cookiejar.CookieJar()))
    headers = {"Origin": base, "Referer": base + "/"}
    try:
        login = urllib.parse.urlencode({
            "username": request["username"], "password": request["password"],
        }).encode()
        with opener.open(urllib.request.Request(base + "/api/v2/auth/login", login,
                                                headers), timeout=30) as response:
            if response.read() != b"Ok.":
                raise ValueError("qBittorrent did not accept the credentials")
        with opener.open(base + "/api/v2/app/preferences", timeout=30) as response:
            prefs = json.load(response)
        if prefs.get("current_network_interface") != "tailscale0":
            raise ValueError("qBittorrent is not bound to tailscale0")
        save_path = prefs.get("save_path")
        if not isinstance(save_path, str) or save_path.rstrip("/") not in (
                "/downloads", "/media/downloads"):
            raise ValueError("qBittorrent has a different downloads directory")
        if save_path.rstrip("/") != "/media/downloads":
            data = urllib.parse.urlencode({
                "json": json.dumps({"save_path": "/media/downloads/"}),
            }).encode()
            with opener.open(urllib.request.Request(
                    base + "/api/v2/app/setPreferences", data, headers),
                    timeout=30) as response:
                response.read()
        with opener.open(base + "/api/v2/app/preferences", timeout=30) as response:
            prefs = json.load(response)
        if prefs.get("save_path", "").rstrip("/") != "/media/downloads":
            raise ValueError("qBittorrent downloads directory could not be verified")
        print("{}")
    except urllib.error.HTTPError as error:
        print("Application API returned HTTP %d" % error.code, file=sys.stderr)
        sys.exit(1)
    except urllib.error.URLError:
        print("Application API is unreachable", file=sys.stderr)
        sys.exit(1)
    except ValueError as error:
        print(str(error), file=sys.stderr)
        sys.exit(1)
    sys.exit(0)
data = request.get("data")
headers = {"X-Api-Key": request["key"]}
if data is not None:
    if request.get("form"):
        data = urllib.parse.urlencode(data).encode()
        headers["Content-Type"] = "application/x-www-form-urlencoded"
    else:
        data = json.dumps(data).encode()
        headers["Content-Type"] = "application/json"
req = urllib.request.Request(request["url"], data=data, headers=headers,
                             method=request["method"])
try:
    with urllib.request.urlopen(req, timeout=30) as response:
        sys.stdout.buffer.write(response.read())
except urllib.error.HTTPError as error:
    print("Application API returned HTTP %d" % error.code, file=sys.stderr)
    sys.exit(1)
except urllib.error.URLError:
    print("Application API is unreachable", file=sys.stderr)
    sys.exit(1)
"""


def api_key(app):
    if app == "bazarr":
        extract = r"""awk '/^auth:/{a=1; next} /^[^ ]/{a=0} a && /^  apikey:/{sub(/^  apikey: */, ""); gsub(/\047/, ""); print; exit}' /config/config/config.yaml"""
    else:
        extract = r"sed -n 's:.*<ApiKey>\([^<]*\)</ApiKey>.*:\1:p' /config/config.xml"
    command = [
        "kubectl", "exec", "-n", "servarr", f"deployment/servarr-{app}",
        "-c", "servarr", "--", "sh", "-c", extract,
    ]
    result = subprocess.run(command, capture_output=True, check=False)
    key = result.stdout.strip()
    if result.returncode or not key or not key.isascii() or b"\n" in key:
        raise RuntimeError(f"Could not read the {app} API key")
    return key.decode("ascii")


def runner_request(payload, description):
    command = [
        "kubectl", "exec", "-i", "-n", "servarr",
        "deployment/servarr-actions-runner", "--",
        "python3", "-c", RUNNER_REQUEST,
    ]
    result = subprocess.run(command, input=json.dumps(payload).encode(),
                            capture_output=True, check=False)
    if result.returncode:
        status = re.search(rb"Application API returned HTTP (\d{3})", result.stderr)
        detail = f"HTTP {status.group(1).decode()}" if status else "unreachable"
        if b"qBittorrent did not accept the credentials" in result.stderr:
            detail = "credentials rejected"
        elif b"qBittorrent is not bound to tailscale0" in result.stderr:
            detail = "not bound to tailscale0"
        elif b"qBittorrent has a different downloads directory" in result.stderr:
            detail = "different downloads directory"
        elif b"qBittorrent downloads directory could not be verified" in result.stderr:
            detail = "downloads directory could not be verified"
        raise RuntimeError(f"{description} failed: {detail}")
    try:
        return json.loads(result.stdout) if result.stdout else None
    except json.JSONDecodeError as error:
        raise RuntimeError(f"Invalid response from {description}") from error


def request(base, path, key, data=None, method="GET", form=False):
    return runner_request({
        "url": base + path, "key": key, "data": data, "method": method, "form": form,
    }, f"Request to {base}{path}")


def root_folder(app, base, version, path, key):
    endpoint = f"/api/{version}/rootfolder"
    folders = request(base, endpoint, key)
    if not isinstance(folders, list):
        raise RuntimeError(f"{app} returned invalid root folders")
    for folder in folders:
        if folder.get("path", "").rstrip("/") == path:
            if folder.get("accessible") is False:
                raise RuntimeError(f"{app} root folder is inaccessible")
            return
    if folders:
        raise RuntimeError(f"{app} already has a different root folder; refusing to change it")
    data = {"path": path}
    if app == "lidarr":
        profiles = {}
        for kind, name in (("qualityprofile", "Any"), ("metadataprofile", "Standard")):
            options = request(base, f"/api/{version}/{kind}", key)
            matches = [item["id"] for item in options if item.get("name") == name]
            if len(matches) != 1:
                raise RuntimeError(f"Lidarr is missing its default {name} {kind}")
            profiles[kind] = matches[0]
        data.update(
            name="Music",
            defaultQualityProfileId=profiles["qualityprofile"],
            defaultMetadataProfileId=profiles["metadataprofile"],
            defaultMonitorOption="all",
            defaultNewItemMonitorOption="all",
            defaultTags=[],
        )
    request(base, endpoint, key, data, "POST")
    folders = request(base, endpoint, key)
    if not any(folder.get("path", "").rstrip("/") == path
               and folder.get("accessible") is not False for folder in folders):
        raise RuntimeError(f"{app} root folder could not be verified")


def connect_app(app, base, key, prowlarr_key):
    endpoint = "/api/v1/applications"
    implementation = app.capitalize()
    existing = request(PROWLARR, endpoint, prowlarr_key)
    if not isinstance(existing, list):
        raise RuntimeError("Prowlarr returned invalid applications")
    for item in existing:
        fields = {field.get("name"): field.get("value") for field in item.get("fields", [])}
        if item.get("implementation") == implementation and fields.get("baseUrl", "").rstrip("/") == base:
            result = request(PROWLARR, endpoint + "/test", prowlarr_key, item, "POST")
            if result not in (None, {}, []):
                raise RuntimeError(f"Prowlarr {app} connection test failed")
            return
        if item.get("name", "").lower() == app:
            raise RuntimeError(f"Prowlarr already has a different {app} application")
    schemas = request(PROWLARR, endpoint + "/schema", prowlarr_key)
    matches = [item for item in schemas if item.get("implementation") == implementation]
    if len(matches) != 1:
        raise RuntimeError(f"Prowlarr did not provide the expected {app} schema")
    settings = matches[0]
    settings["name"] = implementation
    values = {"prowlarrUrl": PROWLARR, "baseUrl": base, "apiKey": key}
    found = set()
    for field in settings.get("fields", []):
        name = field.get("name")
        if name in values:
            field["value"] = values[name]
            found.add(name)
    if found != set(values):
        raise RuntimeError(f"Prowlarr returned an incomplete {app} schema")
    result = request(PROWLARR, endpoint + "/test", prowlarr_key, settings, "POST")
    if result not in (None, {}, []):
        raise RuntimeError(f"Prowlarr {app} connection test failed")
    request(PROWLARR, endpoint, prowlarr_key, settings, "POST")
    existing = request(PROWLARR, endpoint, prowlarr_key)
    if not any(
        item.get("implementation") == implementation
        and any(field.get("name") == "baseUrl" and field.get("value", "").rstrip("/") == base
                for field in item.get("fields", []))
        for item in existing
    ):
        raise RuntimeError(f"Prowlarr {app} connection could not be verified")


def connect_bazarr(app, key, bazarr_key):
    base = "http://servarr-bazarr:6767"
    endpoint = "/api/system/settings"
    host = f"servarr-{app}"
    port = 80 if app == "sonarr" else 7878
    settings = request(base, endpoint, bazarr_key)
    current = settings.get(app, {})
    general = settings.get("general", {})
    if current.get("apikey") and (
        current.get("apikey") != key or current.get("ip") != host
        or current.get("port") != port or current.get("base_url") not in ("", "/")
        or current.get("ssl") is not False
    ):
        raise RuntimeError(f"Bazarr already has a different {app} connection")
    if general.get(f"use_{app}") and not current.get("apikey"):
        raise RuntimeError(f"Bazarr has an incomplete {app} connection")
    if (current.get("apikey") == key and current.get("ip") == host
            and current.get("port") == port and current.get("base_url") in ("", "/")
            and current.get("ssl") is False and general.get(f"use_{app}") is True):
        return
    fields = {
        f"settings-{app}-ip": host,
        f"settings-{app}-port": str(port),
        f"settings-{app}-base_url": "/",
        f"settings-{app}-ssl": "false",
        f"settings-{app}-apikey": key,
        f"settings-general-use_{app}": "true",
    }
    request(base, endpoint, bazarr_key, fields, "POST", form=True)
    settings = request(base, endpoint, bazarr_key)
    current = settings.get(app, {})
    if not (current.get("apikey") == key and current.get("ip") == host
            and current.get("port") == port and current.get("base_url") in ("", "/")
            and current.get("ssl") is False
            and settings.get("general", {}).get(f"use_{app}") is True):
        raise RuntimeError(f"Bazarr {app} connection could not be verified")


def connect_download_client(app, base, version, key, username, password):
    endpoint = f"/api/{version}/downloadclient"
    existing = request(base, endpoint, key)
    if not isinstance(existing, list):
        raise RuntimeError(f"{app} returned invalid download clients")
    for item in existing:
        fields = {field.get("name"): field.get("value") for field in item.get("fields", [])}
        if (item.get("implementation") == "QBittorrent"
                and fields.get("host") == "servarr-qbittorrent-web"
                and fields.get("port") == 8080):
            result = request(base, endpoint + "/test", key, item, "POST")
            if result not in (None, {}, []):
                raise RuntimeError(f"{app} qBittorrent connection test failed")
            return
        if item.get("name", "").lower() == "qbittorrent":
            raise RuntimeError(f"{app} already has a different qBittorrent connection")
    schemas = request(base, endpoint + "/schema", key)
    matches = [item for item in schemas if item.get("implementation") == "QBittorrent"]
    if len(matches) != 1:
        raise RuntimeError(f"{app} did not provide the expected qBittorrent schema")
    settings = matches[0]
    settings["name"] = "qBittorrent"
    values = {
        "host": "servarr-qbittorrent-web", "port": 8080,
        "username": username, "password": password,
    }
    found = set()
    for field in settings.get("fields", []):
        name = field.get("name")
        if name in values:
            field["value"] = values[name]
            found.add(name)
    if found != set(values):
        raise RuntimeError(f"{app} returned an incomplete qBittorrent schema")
    result = request(base, endpoint + "/test", key, settings, "POST")
    if result not in (None, {}, []):
        raise RuntimeError(f"{app} qBittorrent connection test failed")
    request(base, endpoint, key, settings, "POST")
    existing = request(base, endpoint, key)
    if not any(item.get("name") == "qBittorrent" and item.get("implementation") == "QBittorrent"
               for item in existing):
        raise RuntimeError(f"{app} qBittorrent connection could not be verified")


def configure(download_credentials=None):
    keys = {app: api_key(app) for app in (*APPS, "prowlarr", "bazarr")}
    if download_credentials:
        runner_request({
            "operation": "prepare_qbittorrent",
            "username": download_credentials[0],
            "password": download_credentials[1],
        }, "qBittorrent preparation")
    for app, (base, version, path) in APPS.items():
        root_folder(app, base, version, path, keys[app])
        connect_app(app, base, keys[app], keys["prowlarr"])
        print(f"{app.capitalize()} root folder and Prowlarr connection verified.")
        if download_credentials:
            connect_download_client(app, base, version, keys[app], *download_credentials)
            print(f"{app.capitalize()} qBittorrent connection verified.")
    for app in ("sonarr", "radarr"):
        connect_bazarr(app, keys[app], keys["bazarr"])
        print(f"Bazarr {app} connection verified.")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--qbittorrent", action="store_true",
                        help="also configure qBittorrent using its current WebUI credentials")
    args = parser.parse_args()
    try:
        credentials = None
        if args.qbittorrent:
            if not sys.stdin.isatty():
                raise RuntimeError("qBittorrent credentials require an interactive terminal")
            username = input("qBittorrent username: ").strip()
            password = getpass.getpass("qBittorrent password: ")
            if not username or not password:
                raise RuntimeError("Both qBittorrent credentials are required")
            credentials = username, password
        configure(credentials)
    except (OSError, RuntimeError) as error:
        print(f"Integration setup failed: {error}", file=sys.stderr)
        sys.exit(1)
