"""Read-only NetBox inventory lookup for Node Ops."""

import json
import os
import re
from urllib.error import HTTPError, URLError
from urllib.parse import urlencode, urlsplit
from urllib.request import HTTPRedirectHandler, Request, build_opener

from services import integrations


class NetBoxError(RuntimeError):
    pass


class _NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


def _token() -> str:
    token = os.environ.get("NETBOX_API_TOKEN", "").strip()
    path = os.environ.get("NETBOX_API_TOKEN_FILE", "").strip()
    if token or not path:
        return token
    # Read on every call so a rotated token works without restarting the portal.
    try:
        with open(path, encoding="utf-8") as handle:
            return handle.read().strip()
    except OSError:
        return ""


def enabled() -> bool:
    return integrations.available()["netbox"] and integrations.current()["netbox"]


def configured() -> bool:
    return bool(enabled() and _token())


def _read_page(base: str, path: str, token: str, query: str) -> dict:
    scheme = "Bearer" if token.startswith("nbt_") else "Token"
    request = Request(f"{base}/api/{path}/?{query}", headers={
        "Accept": "application/json",
        "Authorization": f"{scheme} {token}",
    })
    try:
        with build_opener(_NoRedirect).open(request, timeout=5) as response:
            limit = 1024 * 1024
            body = response.read(limit + 1)
            if len(body) > limit:
                raise NetBoxError("The NetBox inventory response was too large.")
            data = json.loads(body)
    except HTTPError as exc:
        exc.close()
        raise NetBoxError(f"NetBox returned HTTP {exc.code}. Check the URL and read permissions.") from exc
    except (URLError, OSError) as exc:
        raise NetBoxError("Could not reach NetBox. Check connectivity and TLS.") from exc
    except ValueError as exc:
        raise NetBoxError("NetBox returned invalid JSON.") from exc
    if not isinstance(data, dict) or not isinstance(data.get("results"), list):
        raise NetBoxError("NetBox returned an unexpected inventory response.")
    return data


def _text(record: dict, key: str, field: str) -> str:
    section = record.get(key)
    value = section.get(field) if isinstance(section, dict) else None
    return value if isinstance(value, str) else ""


def _base_url(key: str, schemes: tuple[str, ...]) -> str:
    base = os.environ.get(key, "").strip().rstrip("/")
    try:
        url = urlsplit(base)
        valid_url = (
            url.scheme in schemes and url.hostname and url.port != 0
            and url.username is None and not url.query and not url.fragment
            and not re.search(r"[\s\\?#]", base)
        )
    except ValueError:
        valid_url = False
    if not valid_url:
        kind = "an HTTP(S)" if "http" in schemes else "an HTTPS"
        raise NetBoxError(f"{key} must be {kind} URL without credentials, a query, or a fragment.")
    return base


def _inventory_endpoint() -> tuple[str, tuple[str, ...]]:
    # Plain HTTP is only for the bundled NetBox on the private Compose network.
    allow_http = os.environ.get("NETBOX_ALLOW_HTTP", "").strip().lower() in {"1", "true", "yes", "on"}
    schemes = ("https", "http") if allow_http else ("https",)
    return _base_url("NETBOX_URL", schemes), schemes


def _inventory_token() -> str:
    token = _token()
    if not token:
        raise NetBoxError("Set NETBOX_API_TOKEN or provide a readable NETBOX_API_TOKEN_FILE.")
    if not re.fullmatch(r"[!-~]{1,512}", token):
        raise NetBoxError("NETBOX_API_TOKEN must contain only printable ASCII without spaces.")
    return token


def check_inventory() -> None:
    base, _ = _inventory_endpoint()
    _read_page(base, "dcim/devices", _inventory_token(), "limit=1")


def lookup(name: str) -> dict:
    base, schemes = _inventory_endpoint()
    # NETBOX_URL may be a Docker-internal name; links must open in the operator's browser.
    public = _base_url("NETBOX_PUBLIC_URL", schemes) if os.environ.get("NETBOX_PUBLIC_URL", "").strip() else base
    token = _inventory_token()

    matches = []
    truncated = False
    query = urlencode({"name__ie": name, "limit": 20})
    for path, kind in (("dcim/devices", "Device"), ("virtualization/virtual-machines", "VM")):
        page = _read_page(base, path, token, query)
        truncated = truncated or bool(page.get("next"))
        for record in page["results"]:
            if not isinstance(record, dict):
                raise NetBoxError("NetBox returned an invalid inventory record.")
            label = record.get("name")
            if not isinstance(label, str) or label.casefold() != name.casefold():
                continue
            pk = record.get("id")
            if type(pk) is not int or pk < 1:
                raise NetBoxError("NetBox returned a match without a valid ID.")
            match = {
                "name": label,
                "kind": kind,
                "url": f"{public}/{path}/{pk}/",
                "status": _text(record, "status", "label"),
                "site": _text(record, "site", "name"),
                "primary_ip": _text(record, "primary_ip", "address"),
                "rack": _text(record, "rack", "name"),
                "position": _units(record.get("position")),
                "face": _text(record, "face", "label"),
            }
            rack_id = record.get("rack", {}).get("id") if isinstance(record.get("rack"), dict) else None
            if type(rack_id) is int and rack_id > 0:
                match["reservations"] = _rack_reservations(base, token, rack_id)
            matches.append(match)
    return {"matches": matches, "truncated": truncated}


def _units(value) -> str:
    # NetBox positions are decimals (7.0 or "7.0"); half units exist for some devices.
    if isinstance(value, str):
        try:
            value = float(value)
        except ValueError:
            return ""
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return ""
    return f"U{value:g}"


def _unit_ranges(units) -> str:
    if not isinstance(units, list):
        return ""
    numbers = sorted({u for u in units if type(u) is int})
    ranges = []
    for unit in numbers:
        if ranges and unit == ranges[-1][1] + 1:
            ranges[-1][1] = unit
        else:
            ranges.append([unit, unit])
    return ", ".join(f"U{a}" if a == b else f"U{a}-{b}" for a, b in ranges)


def _rack_reservations(base: str, token: str, rack_id: int) -> dict:
    """Reserved units in the device's rack, read-only; reservations are managed in NetBox."""
    try:
        page = _read_page(base, "dcim/rack-reservations", token, urlencode({"rack_id": rack_id, "limit": 20}))
    except NetBoxError:
        return {"available": False, "items": []}
    items = []
    for record in page["results"]:
        if isinstance(record, dict):
            items.append({"units": _unit_ranges(record.get("units")),
                          "description": record.get("description") if isinstance(record.get("description"), str) else "",
                          "user": _text(record, "user", "username")})
    return {"available": True, "items": items, "truncated": bool(page.get("next"))}
