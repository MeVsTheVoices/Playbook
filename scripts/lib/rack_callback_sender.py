#!/usr/bin/env python3
"""Durable per-destination delivery for rack node callbacks and boot logs."""

from __future__ import annotations

import argparse
import contextlib
import fcntl
import ipaddress
import json
import logging
import os
import re
import shlex
import sqlite3
import sys
import time
import uuid
from pathlib import Path
from typing import Any
from urllib import error, parse, request

CONFIG_FILE = Path("/etc/rack-node-callbacks.json")
OUTBOX_FILE = Path("/var/lib/rack-callback/outbox.sqlite3")
MAX_SITES = 8
MAX_PAYLOAD_BYTES = 8 * 1024 * 1024 - 1024
MAX_PENDING_DELIVERIES = 1000
MAX_OUTBOX_BYTES = 128 * 1024 * 1024
MAX_FLUSH_BATCH = 50
REQUEST_TIMEOUT_SECONDS = 30
DELIVERED_RETENTION_SECONDS = 30 * 24 * 60 * 60
CALLBACK_PATH = "/api/cloud-init/callback"
BOOT_LOG_PATH = "/api/cloud-init/boot-log"
TAILSCALE_IPV4 = ipaddress.ip_network("100.64.0.0/10")
TAILSCALE_IPV6 = ipaddress.ip_network("fd7a:115c:a1e0::/48")

logging.basicConfig(level=logging.INFO, format="rack-callback-send: %(message)s")
logger = logging.getLogger("rack-callback-send")


def normalize_site_url(value: str, *, require_secure: bool) -> str:
    """Return a callback-site origin, rejecting URL features unsafe for node delivery."""
    text = str(value or "").strip()
    if not text or any(char.isspace() or ord(char) < 32 or char in "'\"\\" for char in text):
        raise ValueError("Enter one HTTP(S) callback-site URL per line.")
    if "?" in text or "#" in text:
        raise ValueError("Callback-site URLs cannot contain query strings or fragments.")

    try:
        parsed = parse.urlsplit(text)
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
        or parsed.path not in {"", "/", CALLBACK_PATH}
    ):
        raise ValueError("Use an HTTP(S) callback-site origin or its /api/cloud-init/callback URL, without credentials.")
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
        address.is_loopback
        or address.is_unspecified
        or address.is_link_local
        or address.is_multicast
    ):
        raise ValueError("Callback sites must use a node-reachable address, not loopback or link-local.")

    is_tailnet = host.endswith(".ts.net")
    if address:
        is_tailnet = address in (TAILSCALE_IPV4 if address.version == 4 else TAILSCALE_IPV6)
    if parsed.scheme.lower() == "http" and require_secure and not is_tailnet:
        raise ValueError("Additional callback sites must use HTTPS or a Tailscale address/domain.")

    if (parsed.scheme.lower(), port) in {("http", 80), ("https", 443)}:
        port = None
    rendered_host = f"[{host}]" if ":" in host else host
    netloc = rendered_host + (f":{port}" if port is not None else "")
    return f"{parsed.scheme.lower()}://{netloc}"


def normalize_sites(values: Any) -> list[str]:
    if not isinstance(values, list):
        raise ValueError("Callback-site configuration must contain a list of sites.")
    if len(values) > MAX_SITES:
        raise ValueError(f"Configure no more than {MAX_SITES} additional callback sites.")

    sites: list[str] = []
    seen: set[str] = set()
    for value in values:
        site = normalize_site_url(str(value), require_secure=True)
        if site not in seen:
            sites.append(site)
            seen.add(site)
    return sites


def _callback_origin(value: str) -> str:
    return normalize_site_url(value, require_secure=False)


def _target_urls(kind: str, primary_url: str, extra_sites: list[str]) -> list[str]:
    if kind not in {"callback", "boot-log"}:
        raise ValueError("Report kind must be callback or boot-log.")
    primary = _callback_origin(primary_url)
    path = CALLBACK_PATH if kind == "callback" else BOOT_LOG_PATH
    return list(dict.fromkeys([f"{primary}{path}", *(f"{site}{path}" for site in extra_sites)]))


def _database(path: Path) -> sqlite3.Connection:
    path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    os.chmod(path.parent, 0o700)
    if path.is_symlink():
        raise OSError(f"Refusing to use a symlink for callback outbox: {path}")
    if not path.exists():
        descriptor = os.open(path, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600)
        os.close(descriptor)
    os.chmod(path, 0o600)
    connection = sqlite3.connect(path, timeout=30)
    connection.execute("PRAGMA synchronous = FULL")
    connection.execute(
        """
        CREATE TABLE IF NOT EXISTS deliveries (
            delivery_id TEXT NOT NULL,
            endpoint TEXT NOT NULL,
            payload TEXT NOT NULL,
            created_at REAL NOT NULL,
            next_attempt_at REAL NOT NULL,
            attempts INTEGER NOT NULL DEFAULT 0,
            delivered_at REAL,
            last_error TEXT NOT NULL DEFAULT '',
            PRIMARY KEY (delivery_id, endpoint)
        )
        """
    )
    connection.execute(
        "CREATE INDEX IF NOT EXISTS deliveries_due ON deliveries(delivered_at, next_attempt_at)"
    )
    return connection


@contextlib.contextmanager
def _sender_lock(outbox_path: Path):
    outbox_path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    os.chmod(outbox_path.parent, 0o700)
    lock_path = outbox_path.with_suffix(outbox_path.suffix + ".lock")
    descriptor = os.open(lock_path, os.O_CREAT | os.O_RDWR, 0o600)
    try:
        os.chmod(lock_path, 0o600)
        fcntl.flock(descriptor, fcntl.LOCK_EX)
        yield
    finally:
        fcntl.flock(descriptor, fcntl.LOCK_UN)
        os.close(descriptor)


def _validate_endpoint(value: str) -> str:
    parsed = parse.urlsplit(value)
    if parsed.path not in {CALLBACK_PATH, BOOT_LOG_PATH} or parsed.query or parsed.fragment:
        raise ValueError("Callback outbox contains an invalid destination.")
    origin = normalize_site_url(
        parse.urlunsplit((parsed.scheme, parsed.netloc, "", "", "")),
        require_secure=False,
    )
    endpoint = f"{origin}{parsed.path}"
    if endpoint != value:
        raise ValueError("Callback outbox contains a non-canonical destination.")
    return endpoint


def _load_extra_sites(config_path: Path) -> list[str]:
    try:
        config = json.loads(config_path.read_text(encoding="utf-8"))
    except FileNotFoundError as exc:
        raise OSError(f"Callback-site configuration is missing: {config_path}") from exc
    except (OSError, ValueError) as exc:
        raise OSError(f"Callback-site configuration cannot be read: {config_path}") from exc
    if not isinstance(config, dict) or config.get("version") != 1:
        raise ValueError("Callback-site configuration has an unsupported format.")
    return normalize_sites(config.get("sites"))


def _primary_callback_url() -> str:
    environment_url = os.getenv("CALLBACK_URL", "").strip()
    if environment_url:
        return environment_url
    try:
        lines = Path("/etc/rack-node.env").read_text(encoding="utf-8").splitlines()
    except OSError as exc:
        raise OSError("CALLBACK_URL is not set and /etc/rack-node.env cannot be read.") from exc
    for line in lines:
        if not line.startswith("CALLBACK_URL="):
            continue
        try:
            fields = shlex.split(line, comments=False, posix=True)
        except ValueError as exc:
            raise ValueError("CALLBACK_URL in /etc/rack-node.env is malformed.") from exc
        _, separator, value = fields[0].partition("=") if fields else ("", "", "")
        if separator and value:
            return value
    raise ValueError("CALLBACK_URL is not configured in the environment or /etc/rack-node.env.")


def _response_is_acknowledged(response: Any) -> bool:
    status = int(getattr(response, "status", 0))
    if status < 200 or status >= 300:
        return False
    try:
        body = response.read(65536)
        result = json.loads(body.decode("utf-8"))
    except (AttributeError, UnicodeDecodeError, ValueError):
        return False
    return isinstance(result, dict) and result.get("ok") is True


def _deliver(endpoint: str, payload: str, delivery_id: str) -> tuple[bool, str]:
    outgoing = request.Request(
        endpoint,
        data=payload.encode("utf-8"),
        headers={
            "Content-Type": "application/json",
            "X-Callback-Delivery-ID": delivery_id,
        },
        method="POST",
    )
    try:
        with request.urlopen(outgoing, timeout=REQUEST_TIMEOUT_SECONDS) as response:
            if _response_is_acknowledged(response):
                return True, ""
            return False, f"site returned an invalid acknowledgement (HTTP {response.status})"
    except error.HTTPError as exc:
        return False, f"HTTP {exc.code}"
    except (error.URLError, TimeoutError, OSError) as exc:
        reason = getattr(exc, "reason", exc)
        return False, str(reason)[:500]


def _flush(connection: sqlite3.Connection, *, now: float | None = None) -> tuple[int, int, int]:
    current_time = time.time() if now is None else now
    rows = connection.execute(
        """
        SELECT delivery_id, endpoint, payload, attempts
        FROM deliveries
        WHERE delivered_at IS NULL AND next_attempt_at <= ?
        ORDER BY created_at, endpoint
        LIMIT ?
        """,
        (current_time, MAX_FLUSH_BATCH),
    ).fetchall()
    connection.commit()
    delivered = 0
    for delivery_id, endpoint, payload, attempts in rows:
        endpoint = _validate_endpoint(str(endpoint))
        ok, message = _deliver(str(endpoint), str(payload), str(delivery_id))
        if ok:
            connection.execute(
                "UPDATE deliveries SET delivered_at = ?, last_error = '' WHERE delivery_id = ? AND endpoint = ?",
                (current_time, delivery_id, endpoint),
            )
            delivered += 1
            continue

        updated_attempts = int(attempts) + 1
        delay = min(6 * 60 * 60, 30 * (2 ** min(updated_attempts - 1, 10)))
        connection.execute(
            """
            UPDATE deliveries
            SET attempts = ?, next_attempt_at = ?, last_error = ?
            WHERE delivery_id = ? AND endpoint = ?
            """,
            (updated_attempts, current_time + delay, message, delivery_id, endpoint),
        )
        logger.warning("delivery %s to %s is pending: %s", delivery_id, endpoint, message)
    connection.commit()
    pending = int(
        connection.execute(
            "SELECT COUNT(*) FROM deliveries WHERE delivered_at IS NULL"
        ).fetchone()[0]
    )
    due = int(
        connection.execute(
            "SELECT COUNT(*) FROM deliveries WHERE delivered_at IS NULL AND next_attempt_at <= ?",
            (current_time,),
        ).fetchone()[0]
    )
    return delivered, pending, due


def enqueue(
    kind: str,
    body: bytes,
    *,
    primary_url: str,
    config_path: Path = CONFIG_FILE,
    outbox_path: Path = OUTBOX_FILE,
) -> int:
    if len(body) > MAX_PAYLOAD_BYTES:
        raise ValueError(f"Callback payload exceeds {MAX_PAYLOAD_BYTES} bytes.")
    try:
        payload_object = json.loads(body)
    except (UnicodeDecodeError, ValueError) as exc:
        raise ValueError("Callback payload must be valid JSON.") from exc
    if not isinstance(payload_object, dict):
        raise ValueError("Callback payload must be a JSON object.")

    extra_sites = _load_extra_sites(config_path)
    endpoints = _target_urls(kind, primary_url, extra_sites)
    delivery_id = uuid.uuid4().hex
    payload_object["delivery_id"] = delivery_id
    payload = json.dumps(payload_object, separators=(",", ":"), ensure_ascii=False)
    if len(payload.encode("utf-8")) > MAX_PAYLOAD_BYTES:
        raise ValueError(f"Callback payload exceeds {MAX_PAYLOAD_BYTES} bytes.")

    current_time = time.time()
    connection = _database(outbox_path)
    try:
        connection.execute("BEGIN IMMEDIATE")
        connection.execute(
            "DELETE FROM deliveries WHERE delivered_at IS NOT NULL AND delivered_at < ?",
            (current_time - DELIVERED_RETENTION_SECONDS,),
        )
        pending_count, pending_bytes = connection.execute(
            """
            SELECT COUNT(*), COALESCE(SUM(length(CAST(payload AS BLOB))), 0)
            FROM deliveries WHERE delivered_at IS NULL
            """
        ).fetchone()
        if int(pending_count) + len(endpoints) > MAX_PENDING_DELIVERIES:
            raise OSError("Callback outbox is full; pending reports were not discarded.")
        if int(pending_bytes) + len(payload.encode("utf-8")) * len(endpoints) > MAX_OUTBOX_BYTES:
            raise OSError("Callback outbox storage limit reached; pending reports were not discarded.")
        connection.executemany(
            """
            INSERT INTO deliveries (delivery_id, endpoint, payload, created_at, next_attempt_at)
            VALUES (?, ?, ?, ?, ?)
            """,
            [(delivery_id, endpoint, payload, current_time, current_time) for endpoint in endpoints],
        )
        connection.commit()
    except Exception:
        connection.rollback()
        raise
    finally:
        connection.close()

    with _sender_lock(outbox_path):
        connection = _database(outbox_path)
        try:
            _, pending, _ = _flush(connection)
        finally:
            connection.close()
    logger.info(
        "queued %s delivery to %s site(s); %s delivery(s) pending",
        delivery_id,
        len(endpoints),
        pending,
    )
    return 0


def flush(*, outbox_path: Path = OUTBOX_FILE) -> int:
    with _sender_lock(outbox_path):
        connection = _database(outbox_path)
        try:
            _, _, due = _flush(connection)
        finally:
            connection.close()
    return 1 if due else 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    group = parser.add_mutually_exclusive_group(required=True)
    group.add_argument("kind", nargs="?", choices=("callback", "boot-log"))
    group.add_argument("--flush", action="store_true", help="retry pending deliveries")
    args = parser.parse_args(argv)
    try:
        if args.flush:
            return flush(outbox_path=Path(os.getenv("RACK_CALLBACK_OUTBOX", str(OUTBOX_FILE))))
        return enqueue(
            args.kind,
            sys.stdin.buffer.read(MAX_PAYLOAD_BYTES + 1),
            primary_url=_primary_callback_url(),
            config_path=Path(os.getenv("RACK_CALLBACK_CONFIG", str(CONFIG_FILE))),
            outbox_path=Path(os.getenv("RACK_CALLBACK_OUTBOX", str(OUTBOX_FILE))),
        )
    except (OSError, ValueError, sqlite3.Error) as exc:
        logger.error("%s", exc)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
