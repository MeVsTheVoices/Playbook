"""Callback URL, local IP and source-IP resolution."""

from __future__ import annotations

import ipaddress
import json
import logging
import os
import re
import socket
import subprocess
import threading
import time
from typing import Any, Dict, List, Tuple
from urllib import parse as urlparse

from flask import request

logger = logging.getLogger(__name__)


def _validate_node_callback_url(value: str) -> None:
    if not value or any(char.isspace() or ord(char) < 32 or char in "'\"\\" for char in value):
        raise ValueError("Use an HTTP(S) callback URL reachable from the node.")
    parsed = urlparse.urlsplit(value)
    host = parsed.hostname or ""
    parsed.port
    if parsed.scheme not in {"http", "https"} or not host or parsed.username or parsed.password:
        raise ValueError("Use an HTTP(S) callback URL without embedded credentials.")
    if host.lower().rstrip(".") == "localhost" or host.lower().rstrip(".").endswith(".localhost"):
        raise ValueError("The callback host must be reachable from the node, not localhost.")
    try:
        address = ipaddress.ip_address(host)
    except ValueError:
        address = None
    if address and (address.is_loopback or address.is_unspecified or address.is_link_local or address.is_multicast):
        raise ValueError("Use a callback host address reachable from the node, not loopback or link-local.")
    if os.getenv("CALLBACK_RUNTIME", "").lower() == "container" and host == _detect_local_ip():
        raise ValueError("The callback URL points inside Docker. Use the Docker host's LAN or Tailscale address.")


def _normalize_callback_sites(value: str) -> List[str]:
    text = str(value or "")
    if len(text) > 8192:
        raise ValueError("Callback-site list must be no more than 8192 characters.")

    raw_sites = [line.strip() for line in text.splitlines() if line.strip()]
    if len(raw_sites) > 8:
        raise ValueError("Configure no more than 8 additional callback sites.")

    normalized: List[str] = []
    seen: set[str] = set()
    for raw in raw_sites:
        if any(char.isspace() or ord(char) < 32 for char in raw) or "?" in raw or "#" in raw:
            raise ValueError("Callback-site URLs cannot contain whitespace, query strings, or fragments.")
        try:
            parsed = urlparse.urlsplit(raw)
            port = parsed.port
        except ValueError as exc:
            raise ValueError("Callback-site URL has an invalid host or port.") from exc
        if port == 0:
            raise ValueError("Callback-site URL ports must be between 1 and 65535.")

        host = (parsed.hostname or "").rstrip(".").lower()
        if (
            parsed.scheme.lower() not in {"http", "https"}
            or not host
            or parsed.username
            or parsed.password
            or parsed.path not in {"", "/", "/api/cloud-init/callback"}
        ):
            raise ValueError(
                "Use an HTTP(S) callback-site origin or its /api/cloud-init/callback URL, without credentials."
            )
        if host == "localhost" or host.endswith(".localhost"):
            raise ValueError("Callback sites cannot use localhost.")

        try:
            address = ipaddress.ip_address(host)
        except ValueError:
            address = None
        if address is None and (
            len(host) > 253
            or not re.fullmatch(r"[a-z0-9.-]+", host)
            or any(
                not label or len(label) > 63 or label.startswith("-") or label.endswith("-")
                for label in host.split(".")
            )
        ):
            raise ValueError("Callback-site URL has an invalid hostname.")
        if address and (
            address.is_loopback or address.is_unspecified or address.is_link_local or address.is_multicast
        ):
            raise ValueError("Callback sites must use a node-reachable address, not loopback or link-local.")

        tailnet = host.endswith(".ts.net")
        if address:
            tailnet = (
                address in ipaddress.ip_network("100.64.0.0/10")
                if address.version == 4
                else address in ipaddress.ip_network("fd7a:115c:a1e0::/48")
            )
        if parsed.scheme.lower() == "http" and not tailnet:
            raise ValueError("Additional callback sites must use HTTPS or a Tailscale address/domain.")

        if (parsed.scheme.lower(), port) in {("http", 80), ("https", 443)}:
            port = None
        rendered_host = f"[{host}]" if ":" in host else host
        netloc = rendered_host + (f":{port}" if port is not None else "")
        site = f"{parsed.scheme.lower()}://{netloc}"
        if site not in seen:
            normalized.append(site)
            seen.add(site)

    return normalized


def _detect_local_ip() -> str:
    try:
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as sock:
            sock.connect(("1.1.1.1", 80))
            ip = sock.getsockname()[0]
            if ip and not ip.startswith("127."):
                return ip
    except OSError:
        pass
    return "127.0.0.1"


def _default_callback_url() -> str:
    scheme = "http"
    full_url = os.getenv("CALLBACK_PUBLIC_URL", "").strip()
    if full_url:
        parsed = urlparse.urlparse(full_url)
        if parsed.scheme and parsed.netloc:
            return parsed._replace(path="/api/cloud-init/callback", params="", query="", fragment="").geturl()

    host = os.getenv("CALLBACK_PUBLIC_HOST", "").strip()
    if not host:
        if os.getenv("CALLBACK_RUNTIME", "").lower() == "container":
            logger.warning("Set CALLBACK_PUBLIC_URL or CALLBACK_PUBLIC_HOST to a node-reachable address; Docker's address cannot be advertised to nodes.")
            return ""
        host = _detect_local_ip()

    if "://" in host:
        parsed = urlparse.urlparse(host)
        if parsed.hostname:
            if parsed.scheme:
                scheme = parsed.scheme
            host = parsed.hostname or host
            supplied_port = parsed.port
            if supplied_port:
                port = str(supplied_port)
            else:
                port = os.getenv("CALLBACK_PUBLIC_PORT", "").strip() or os.getenv("PORT", "8088").strip() or "8088"
            if host and ":" in host and not host.startswith("["):
                host = f"[{host}]"
            return f"{scheme}://{host}:{port}/api/cloud-init/callback"

    port = (
        os.getenv("CALLBACK_PUBLIC_PORT", "").strip()
        or os.getenv("PORT", "8088").strip()
        or "8088"
    )
    if ":" in host and not host.startswith("["):
        host = f"[{host}]"
    return f"{scheme}://{host}:{port}/api/cloud-init/callback"


def _first_forwarded_ip(value: str) -> str:
    parts = [p.strip() for p in value.split(",") if p.strip()]
    return parts[0] if parts else ""


def _normalize_ip(value: str) -> str:
    raw = str(value or "").strip()
    if not raw:
        return ""
    try:
        return str(ipaddress.ip_address(raw))
    except ValueError:
        return ""


def _is_transit_hop_ip(ip: str) -> bool:
    parsed = _normalize_ip(ip)
    if not parsed:
        return False
    try:
        addr = ipaddress.ip_address(parsed)
    except ValueError:
        return False

    # Common non-LAN transit ranges observed behind VPN/proxy edges.
    return (
        addr in ipaddress.ip_network("10.255.0.0/16")
        or addr in ipaddress.ip_network("100.64.0.0/10")
    )


_TAILSCALE_NET = ipaddress.ip_network("100.64.0.0/10")


def _is_tailscale_ip(ip: str) -> bool:
    parsed = _normalize_ip(ip)
    return bool(parsed) and ipaddress.ip_address(parsed) in _TAILSCALE_NET


_TAILNET_CACHE: Dict[str, Any] = {"at": -1e9, "peers": {}, "fqdns": {}}


_TAILNET_LOCK = threading.Lock()


TAILNET_CACHE_SECONDS = 20


def _load_tailnet() -> Tuple[Dict[str, str], Dict[str, str]]:
    """Online tailnet peers from the local `tailscale status`: lowercase hostname -> IPv4 and -> MagicDNS FQDN."""
    with _TAILNET_LOCK:
        if time.monotonic() - float(_TAILNET_CACHE["at"]) < TAILNET_CACHE_SECONDS:
            return dict(_TAILNET_CACHE["peers"]), dict(_TAILNET_CACHE.get("fqdns", {}))
        try:
            proc = subprocess.run(["tailscale", "status", "--json"], capture_output=True, text=True, timeout=5, check=False)
            data = json.loads(proc.stdout or "{}")
        except (OSError, ValueError, subprocess.TimeoutExpired):
            data = {}
        peers: Dict[str, str] = {}
        fqdns: Dict[str, str] = {}
        for peer in (data.get("Peer") or {}).values():
            if not isinstance(peer, dict) or not peer.get("Online"):
                continue
            ipv4 = next((ip for ip in peer.get("TailscaleIPs") or [] if ":" not in str(ip) and _is_tailscale_ip(str(ip))), "")
            if not ipv4:
                continue
            fqdn = str(peer.get("DNSName", "")).strip().rstrip(".").lower()
            for name in (str(peer.get("HostName", "")), fqdn.split(".")[0]):
                if name.strip():
                    peers.setdefault(name.strip().lower(), ipv4)
                    if fqdn:
                        fqdns.setdefault(name.strip().lower(), fqdn)
        _TAILNET_CACHE.update({"at": time.monotonic(), "peers": peers, "fqdns": fqdns})
        return dict(peers), dict(fqdns)


def _tailscale_peers() -> Dict[str, str]:
    return _load_tailnet()[0]


def _tailscale_peer_ip(node_name: str) -> str:
    name = str(node_name or "").strip().lower()
    peers = _tailscale_peers()
    if peers or not name:
        return peers.get(name, "")
    return _magicdns_peer_ip(name)


_MAGICDNS_CACHE: Dict[str, Tuple[float, str]] = {}


def _configured_tailnet_suffix() -> str:
    from services.settings import _tailscale_policy_defaults

    try:
        suffix = str(_tailscale_policy_defaults().get("tailnet", "")).strip().strip(".").lower()
    except OSError:
        return ""
    return suffix if suffix.endswith(".ts.net") else ""


def _magicdns_peer_ip(node_name: str) -> str:
    """Tailnet IP from MagicDNS when no local tailscaled can list peers (e.g. Docker Desktop's VM)."""
    suffix = _configured_tailnet_suffix()
    if not suffix or not re.fullmatch(r"[a-z0-9]([a-z0-9-]*[a-z0-9])?", node_name):
        return ""
    fqdn = f"{node_name}.{suffix}"
    cached = _MAGICDNS_CACHE.get(fqdn)
    if cached and time.monotonic() - cached[0] < TAILNET_CACHE_SECONDS:
        return cached[1]
    found: List[str] = []

    def lookup() -> None:
        try:
            infos = socket.getaddrinfo(fqdn, None, socket.AF_INET)
        except OSError:
            return
        found.extend(str(info[4][0]) for info in infos if _is_tailscale_ip(str(info[4][0])))

    worker = threading.Thread(target=lookup, daemon=True)
    worker.start()
    worker.join(2.0)
    address = found[0] if found else ""
    _MAGICDNS_CACHE[fqdn] = (time.monotonic(), address)
    return address


_TAILNET_REVERSE_CACHE: Dict[str, Tuple[float, str]] = {}


def _tailscale_peer_fqdn(node_name: str, address: str = "") -> str:
    name = str(node_name or "").strip().rstrip(".").lower()
    if name.endswith(".ts.net"):
        return name
    known = _load_tailnet()[1].get(name, "")
    if known or not _is_tailscale_ip(address):
        return known
    cached = _TAILNET_REVERSE_CACHE.get(address)
    if cached and time.monotonic() - cached[0] < TAILNET_CACHE_SECONDS:
        return cached[1]
    names: List[str] = []

    def lookup() -> None:
        try:
            hostname, aliases, _ = socket.gethostbyaddr(address)
        except OSError as exc:
            logger.debug("Tailnet reverse DNS unavailable for %s: %s", address, exc)
            return
        names.extend(
            value.strip().rstrip(".").lower()
            for value in [hostname, *aliases]
            if value.strip().rstrip(".").lower().endswith(".ts.net")
        )

    worker = threading.Thread(target=lookup, daemon=True)
    worker.start()
    worker.join(2.0)
    if worker.is_alive():
        logger.warning("Tailnet reverse DNS timed out for %s", address)
    fqdn = names[0] if names else ""
    _TAILNET_REVERSE_CACHE[address] = (time.monotonic(), fqdn)
    return fqdn


def _is_usable_callback_ip(ip: str) -> bool:
    parsed = _normalize_ip(ip)
    if not parsed:
        return False
    if _is_tailscale_ip(parsed):
        return True
    try:
        addr = ipaddress.ip_address(parsed)
    except ValueError:
        return False
    return addr.is_private and not _is_transit_hop_ip(parsed) and not addr.is_loopback and not addr.is_link_local


def _preferred_connect_ip_from_history(current_ip: str, ip_history: List[str]) -> str:
    current_ip = str(current_ip or "").strip()
    if _is_usable_callback_ip(current_ip):
        return current_ip

    for raw in ip_history:
        candidate = str(raw or "").strip()
        if _is_usable_callback_ip(candidate):
            return candidate

    return current_ip


def _preferred_node_connect_target(node_name: str, inventory_address: str, callback_source_ip: str = "") -> tuple[str, str]:
    # The strategy (services/connection_profiles.py) sits above this module, so import it late.
    from services.connection_profiles import select_connection_target

    # Callback source addresses are unauthenticated telemetry, not trusted targets.
    return select_connection_target(node_name, inventory_address)


def _resolve_lan_ip_from_names(*names: str) -> tuple[str, str]:
    seen: set[str] = set()
    for name in names:
        target = str(name or "").strip()
        if not target or target in seen:
            continue
        seen.add(target)
        try:
            infos = socket.getaddrinfo(target, None, socket.AF_INET, socket.SOCK_STREAM)
        except OSError:
            continue

        for info in infos:
            sockaddr = info[4] if len(info) > 4 else ()
            candidate = sockaddr[0] if isinstance(sockaddr, tuple) and sockaddr else ""
            normalized = _normalize_ip(candidate)
            if not normalized:
                continue
            try:
                addr = ipaddress.ip_address(normalized)
            except ValueError:
                continue
            if addr.is_private and not addr.is_loopback and not addr.is_link_local:
                return normalized, f"dns:{target}"
    return "", ""


def _resolve_source_ip(payload: Dict[str, Any], hostname: str = "", fqdn: str = "") -> tuple[str, str]:
    forwarded_for = request.headers.get("X-Forwarded-For", "").strip()
    if forwarded_for:
        ip = _normalize_ip(_first_forwarded_ip(forwarded_for))
        if ip:
            return ip, "x-forwarded-for"

    for header in ("X-Real-IP", "CF-Connecting-IP", "True-Client-IP"):
        value = _normalize_ip(request.headers.get(header, ""))
        if value:
            return value, header.lower()

    for key in ("source_ip", "client_ip", "ip", "remote_addr"):
        value = _normalize_ip(str(payload.get(key, "")).strip())
        if value:
            return value, f"payload:{key}"

    remote = _normalize_ip(request.remote_addr or "")
    if remote and _is_transit_hop_ip(remote):
        return remote, "remote_addr_transit"

    return remote, "remote_addr"


def _header_or_payload(payload: Dict[str, Any], *keys: str) -> str:
    def candidate_names(name: str) -> List[str]:
        raw = str(name or "").strip()
        if not raw:
            return []
        pool: List[str] = []
        seen: set[str] = set()
        for value in (raw, raw.lower(), raw.upper(), raw.replace("-", "_"), raw.replace("_", "-")):
            for item in (value, value.upper(), value.lower()):
                if item and item not in seen:
                    seen.add(item)
                    pool.append(item)
        if raw.startswith("X-"):
            short = raw[2:]
            short_candidates = candidate_names(short)
            for candidate in short_candidates:
                if candidate not in seen:
                    seen.add(candidate)
                    pool.append(candidate)
        if raw.startswith("X_"):
            short = raw[2:]
            for candidate in candidate_names(short):
                if candidate not in seen:
                    seen.add(candidate)
                    pool.append(candidate)
        if raw.startswith("X-SSL-Client-"):
            suffix = raw[len("X-SSL-Client-"):]
            env_name = f"SSL_CLIENT_{suffix.upper().replace('-', '_')}"
            if env_name not in seen:
                seen.add(env_name)
                pool.append(env_name)
        if raw.startswith("X-Client-Cert-"):
            suffix = raw[len("X-Client-Cert-"):]
            env_name = f"SSL_CLIENT_{suffix.upper().replace('-', '_')}"
            if env_name not in seen:
                seen.add(env_name)
                pool.append(env_name)
        if raw.startswith("X-SSL-Client") and raw not in {"X-SSL-Client-Cert", "X-SSL-Client-Subject", "X-SSL-Client-Issuer", "X-SSL-Client-Fingerprint"}:
            env_name = f"SSL_CLIENT_{raw[len('X-SSL-Client-'):].upper().replace('-', '_')}"
            if env_name not in seen:
                seen.add(env_name)
                pool.append(env_name)
        return pool

    for key in keys:
        for candidate in candidate_names(key):
            if candidate in request.headers:
                value = request.headers.get(candidate)
                if value:
                    return str(value).strip()
            if candidate in payload and payload.get(candidate) not in (None, ""):
                return str(payload.get(candidate)).strip()
            env_value = request.environ.get(candidate)
            if env_value not in (None, ""):
                return str(env_value).strip()
            env_value = os.environ.get(candidate)
            if env_value not in (None, ""):
                return str(env_value).strip()
            http_name = f"HTTP_{candidate.replace('-', '_').replace('.', '_')}"
            env_value = request.environ.get(http_name)
            if env_value not in (None, ""):
                return str(env_value).strip()
            env_value = os.environ.get(http_name)
            if env_value not in (None, ""):
                return str(env_value).strip()
    return ""
