#!/usr/bin/env python3
import http.cookiejar
import json
import os
import re
import sys
import urllib.error
import urllib.parse
import urllib.request


URL = "http://servarr-bazarr:6767"


def opener():
    return urllib.request.build_opener(urllib.request.HTTPCookieProcessor(http.cookiejar.CookieJar()))


def request(client, path, *, fields=None, api_key=None):
    headers = {}
    data = None
    if fields is not None:
        headers["Content-Type"] = "application/x-www-form-urlencoded"
        data = urllib.parse.urlencode(fields).encode()
    if api_key:
        headers["X-API-KEY"] = api_key
    req = urllib.request.Request(URL + path, data=data, headers=headers)
    with client.open(req, timeout=15) as response:
        return response.read()


def bootstrap(client):
    html = request(client, "/").decode("utf-8")
    match = re.search(r"window\.Bazarr\s*=\s*JSON\.parse\(`(.*?)`\)", html, re.DOTALL)
    if not match:
        raise ValueError("Bazarr did not return its expected application bootstrap")
    value = json.loads(match.group(1))
    if not isinstance(value, dict):
        raise ValueError("Bazarr returned an invalid application bootstrap")
    return value


def login(client, username, password):
    try:
        request(client, "/api/system/account", fields={
            "action": "login", "username": username, "password": password,
        })
    except urllib.error.HTTPError as exc:
        if exc.code == 403:
            exc.close()
            return False
        raise
    return bool(bootstrap(client).get("apiKey"))


def configure(username, password):
    if not username or not password:
        raise ValueError("Both application credentials must be nonempty")
    if username in {"None", "null", "undefined", "true", "false"} or password in {
        "None", "null", "undefined", "true", "false",
    }:
        raise ValueError("Bazarr cannot safely save these credential values")
    try:
        int(username)
    except ValueError:
        pass
    else:
        raise ValueError("Bazarr cannot safely save a numeric username")

    client = opener()
    api_key = bootstrap(client).get("apiKey")
    if not api_key:
        if not login(client, username, password):
            raise ValueError("Bazarr did not accept the requested credentials; refusing to overwrite them")
    else:
        settings = json.loads(request(client, "/api/system/settings", api_key=api_key))
        auth = settings.get("auth")
        if not isinstance(auth, dict):
            raise ValueError("Bazarr did not report its authentication settings")
        if auth.get("type") is None and not auth.get("username") and not auth.get("password"):
            request(client, "/api/system/settings", api_key=api_key, fields={
                "settings-auth-username": username,
                "settings-auth-password": password,
                "settings-auth-type": "form",
            })
        elif auth.get("type") != "form":
            raise ValueError("Bazarr has existing authentication settings; refusing to overwrite them")
        if not login(client, username, password):
            raise ValueError("Bazarr did not accept the requested credentials; refusing to overwrite them")

    authenticated_key = bootstrap(client).get("apiKey")
    settings = json.loads(request(client, "/api/system/settings", api_key=authenticated_key))
    auth = settings.get("auth", {})
    if auth.get("type") != "form" or auth.get("username") != username:
        raise ValueError("Bazarr authentication settings could not be verified")
    if bootstrap(opener()).get("apiKey"):
        raise ValueError("Bazarr still exposes its API key without authentication")
    print("Bazarr credentials and form authentication verified.")


if __name__ == "__main__":
    try:
        configure(os.environ["APP_USER"], os.environ["APP_PASSWORD"])
    except urllib.error.HTTPError as exc:
        print(f"Bazarr API returned HTTP {exc.code}.", file=sys.stderr)
        sys.exit(1)
    except urllib.error.URLError:
        print("Bazarr API is unreachable.", file=sys.stderr)
        sys.exit(1)
    except (KeyError, OSError, ValueError, json.JSONDecodeError) as exc:
        print(f"Bazarr setup failed: {exc}", file=sys.stderr)
        sys.exit(1)
