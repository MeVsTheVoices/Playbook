#!/usr/bin/env python3
import json
import os
import sys
import urllib.error
import urllib.request


URL = "http://servarr-jellyfin:8096"
AUTHORIZATION = 'MediaBrowser Client="Servarr setup", Device="runner", DeviceId="servarr-runner", Version="1.0"'


def request(path, fields=None):
    headers = {"X-Emby-Authorization": AUTHORIZATION}
    data = None
    if fields is not None:
        headers["Content-Type"] = "application/json"
        data = json.dumps(fields).encode()
    req = urllib.request.Request(URL + path, data=data, headers=headers)
    with urllib.request.urlopen(req, timeout=15) as response:
        content = response.read()
        return json.loads(content) if content else None


def login(username, password):
    try:
        result = request("/Users/AuthenticateByName", {"Username": username, "Pw": password})
    except urllib.error.HTTPError as exc:
        if exc.code in (401, 403):
            exc.close()
            return False
        raise
    return bool(result and result.get("AccessToken") and result.get("User", {}).get("Name") == username)


def configure(username, password):
    if not username or not password:
        raise ValueError("Both application credentials must be nonempty")

    info = request("/System/Info/Public")
    completed = info.get("StartupWizardCompleted")
    if not isinstance(completed, bool):
        raise ValueError("Jellyfin did not report its startup status")

    if not completed:
        initial = request("/Startup/User")
        initial_name = initial.get("Name")
        if not isinstance(initial_name, str) or not initial_name:
            raise ValueError("Jellyfin did not report its initial user")
        if initial.get("Password"):
            if not login(username, password):
                raise ValueError("Jellyfin already has a different startup password; refusing to overwrite it")
        else:
            if not login(initial_name, ""):
                raise ValueError("Could not verify the initial Jellyfin user has no password; refusing to overwrite it")
            request("/Startup/User", {"Name": username, "Password": password})
            if not login(username, password):
                raise ValueError("Jellyfin did not accept the requested credentials")
        request("/Startup/Complete", {})

    if not login(username, password):
        raise ValueError("Jellyfin did not accept the requested credentials")
    info = request("/System/Info/Public")
    if info.get("StartupWizardCompleted") is not True:
        raise ValueError("Jellyfin startup did not complete")
    print("Jellyfin credentials and startup verified.")


if __name__ == "__main__":
    try:
        configure(os.environ["APP_USER"], os.environ["APP_PASSWORD"])
    except urllib.error.HTTPError as exc:
        print(f"Jellyfin API returned HTTP {exc.code}.", file=sys.stderr)
        sys.exit(1)
    except urllib.error.URLError:
        print("Jellyfin API is unreachable.", file=sys.stderr)
        sys.exit(1)
    except (KeyError, OSError, ValueError, json.JSONDecodeError) as exc:
        print(f"Jellyfin setup failed: {exc}", file=sys.stderr)
        sys.exit(1)
