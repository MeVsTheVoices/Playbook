#!/usr/bin/env python3
import json
import os
import sys
import urllib.error
import urllib.request


URL = "http://servarr-cleanuparr:11011"


def request(path, fields=None):
    headers = {}
    data = None
    if fields is not None:
        headers["Content-Type"] = "application/json"
        data = json.dumps(fields).encode()
    req = urllib.request.Request(URL + path, data=data, headers=headers)
    with urllib.request.urlopen(req, timeout=15) as response:
        content = response.read()
        return json.loads(content) if content else None


def configure(username, password):
    if not 3 <= len(username) <= 50 or not 8 <= len(password) <= 128:
        raise ValueError("Cleanuparr requires a 3-50 character username and 8-128 character password")
    status = request("/api/auth/status")
    if not isinstance(status, dict) or not isinstance(status.get("setupCompleted"), bool):
        raise ValueError("Cleanuparr did not report its setup status")

    if not status["setupCompleted"]:
        try:
            request("/api/auth/setup/account", {"username": username, "password": password})
        except urllib.error.HTTPError as exc:
            if exc.code == 409:
                exc.close()
                raise ValueError("Cleanuparr has an incomplete existing account; refusing to complete it") from exc
            raise
        request("/api/auth/setup/complete", {})

    try:
        result = request("/api/auth/login", {"username": username, "password": password})
    except urllib.error.HTTPError as exc:
        if exc.code in (401, 403):
            exc.close()
            raise ValueError("Cleanuparr did not accept the requested credentials; refusing to change them") from exc
        raise
    if not isinstance(result, dict) or result.get("requiresTwoFactor") is not False:
        raise ValueError("Cleanuparr login requires additional verification")
    if not isinstance(result.get("tokens"), dict) or not result["tokens"].get("accessToken"):
        raise ValueError("Cleanuparr did not return a login token")
    if request("/api/auth/status").get("setupCompleted") is not True:
        raise ValueError("Cleanuparr setup did not complete")
    print("Cleanuparr credentials and setup verified.")


if __name__ == "__main__":
    try:
        configure(os.environ["APP_USER"], os.environ["APP_PASSWORD"])
    except urllib.error.HTTPError as exc:
        print(f"Cleanuparr API returned HTTP {exc.code}.", file=sys.stderr)
        sys.exit(1)
    except urllib.error.URLError:
        print("Cleanuparr API is unreachable.", file=sys.stderr)
        sys.exit(1)
    except (KeyError, OSError, ValueError, json.JSONDecodeError) as exc:
        print(f"Cleanuparr setup failed: {exc}", file=sys.stderr)
        sys.exit(1)
