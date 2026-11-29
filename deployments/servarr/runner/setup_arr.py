#!/usr/bin/env python3
import http.cookiejar
import json
import os
import sys
import urllib.error
import urllib.parse
import urllib.request


APPS = {
    "sonarr": ("http://servarr-sonarr:80", "/api/v3"),
    "radarr": ("http://servarr-radarr:7878", "/api/v3"),
    "lidarr": ("http://servarr-lidarr:8686", "/api/v1"),
    "prowlarr": ("http://servarr-prowlarr:9696", "/api/v1"),
}


def new_client():
    cookies = http.cookiejar.CookieJar()
    return urllib.request.build_opener(urllib.request.HTTPCookieProcessor(cookies)), cookies


def initialize(client, base):
    try:
        with client.open(base + "/initialize.json", timeout=15) as response:
            if urllib.parse.urlparse(response.geturl()).path.rstrip("/") == "/login":
                return None
            return json.load(response)
    except urllib.error.HTTPError as exc:
        if exc.code in (401, 403):
            exc.close()
            return None
        raise


def login(client, cookies, base, username, password):
    data = urllib.parse.urlencode({"username": username, "password": password}).encode()
    req = urllib.request.Request(base + "/login", data=data)
    with client.open(req, timeout=15) as response:
        path = urllib.parse.urlparse(response.geturl()).path.rstrip("/")
        response.read()
    if path == "/login" or not cookies:
        return False
    info = initialize(client, base)
    return isinstance(info, dict) and bool(info.get("apiKey"))


def get_config(client, base, info, expected_root):
    if not isinstance(info, dict) or info.get("apiRoot") != expected_root or not info.get("apiKey"):
        raise ValueError("Application did not provide the expected authenticated API")
    req = urllib.request.Request(base + expected_root + "/config/host",
                                 headers={"X-Api-Key": info["apiKey"]})
    with client.open(req, timeout=15) as response:
        config = json.load(response)
    if not isinstance(config, dict) or config.get("id") != 1:
        raise ValueError("Application returned unexpected host configuration")
    return config


def configure(app, username, password):
    if app not in APPS:
        raise ValueError("Unsupported application")
    if not username or not password:
        raise ValueError("Both application credentials must be nonempty")
    base, root = APPS[app]
    client, cookies = new_client()
    info = initialize(client, base)
    if info is None:
        if not login(client, cookies, base, username, password):
            raise ValueError("Application did not accept the requested credentials; refusing to overwrite them")
        info = initialize(client, base)

    config = get_config(client, base, info, root)
    method = config.get("authenticationMethod")
    if method == "none" and not config.get("username") and not config.get("password"):
        if config.get("authenticationRequired") != "enabled":
            raise ValueError("Application has a nonstandard authentication requirement; refusing to change it")
        config.update(authenticationMethod="forms", username=username,
                      password=password, passwordConfirmation=password)
        req = urllib.request.Request(
            base + root + "/config/host/1",
            data=json.dumps(config).encode(),
            headers={"X-Api-Key": info["apiKey"], "Content-Type": "application/json"},
            method="PUT",
        )
        with client.open(req, timeout=15) as response:
            response.read()
    elif method != "forms":
        raise ValueError("Application has existing authentication settings; refusing to overwrite them")

    client, cookies = new_client()
    if not login(client, cookies, base, username, password):
        raise ValueError("Application did not accept the requested credentials; refusing to overwrite them")
    config = get_config(client, base, initialize(client, base), root)
    if config.get("authenticationMethod") != "forms" or config.get("username") != username:
        raise ValueError("Application authentication settings could not be verified")
    anonymous, _ = new_client()
    if initialize(anonymous, base) is not None:
        raise ValueError("Application still exposes its initialization API without authentication")
    print(f"{app.capitalize()} credentials and form authentication verified.")


if __name__ == "__main__":
    try:
        configure(os.environ["APP_NAME"], os.environ["APP_USER"], os.environ["APP_PASSWORD"])
    except urllib.error.HTTPError as exc:
        print(f"Application API returned HTTP {exc.code}.", file=sys.stderr)
        sys.exit(1)
    except urllib.error.URLError:
        print("Application API is unreachable.", file=sys.stderr)
        sys.exit(1)
    except (KeyError, OSError, ValueError, json.JSONDecodeError) as exc:
        print(f"Application setup failed: {exc}", file=sys.stderr)
        sys.exit(1)
