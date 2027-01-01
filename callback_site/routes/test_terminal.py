"""Test-terminal endpoints (named remote checks)."""

from __future__ import annotations

import logging
import threading
import uuid
from datetime import datetime, timezone
from typing import Any

from flask import jsonify, request

from domain_defaults import DEFAULT_NODE_USERNAME
from services.ssh_keys import _is_safe_key_name, _seed_known_host, _ssh_destination, _ssh_private_key_preflight
from services.storage import KEYS_DIR, KNOWN_HOSTS_FILE
from services.connection_profiles import describe_route
from services.terminal_checks import (
    TERMINAL_CHECKS,
    TEST_TERMINAL_JOBS,
    TEST_TERMINAL_LOCK,
    _resolve_terminal_host,
    _run_test_terminal_job,
    _test_terminal_targets,
    terminal_command,
)

logger = logging.getLogger(__name__)


def register_test_terminal_routes(app: Any) -> None:
    @app.get("/api/test-terminal/checks")
    def test_terminal_checks() -> Any:
        checks = []
        for check_id, item in TERMINAL_CHECKS.items():
            checks.append(
                {
                    "id": check_id,
                    "label": item["label"],
                    "description": item["description"],
                    "category": item["category"],
                    "command": item["command"],
                    "parameters": item.get("parameters", []),
                }
            )
        return jsonify({"ok": True, "checks": checks})

    @app.post("/api/test-terminal/preview")
    def test_terminal_preview() -> Any:
        payload = request.get_json(silent=True)
        try:
            if not isinstance(payload, dict) or not isinstance(payload.get("check_id"), str) or payload["check_id"] not in TERMINAL_CHECKS:
                raise ValueError("Select a valid task")
            command = terminal_command(payload["check_id"], payload.get("parameters"))
        except ValueError as exc:
            logger.warning("Terminal preview rejected: %s", exc)
            return jsonify(ok=False, error=str(exc)), 400
        return jsonify(ok=True, command=command)

    @app.get("/api/test-terminal/targets")
    def test_terminal_targets() -> Any:
        return jsonify({"ok": True, "targets": _test_terminal_targets(limit=2000)})

    @app.get("/api/test-terminal/route")
    def test_terminal_route() -> Any:
        host = str(request.args.get("host") or "").strip()
        if not host:
            logger.warning("Terminal route request rejected: host is required")
            return jsonify(ok=False, error="host is required"), 400
        resolved = _resolve_terminal_host(host)
        return jsonify(ok=True, requested_host=host, resolved_host=resolved, route=describe_route(resolved))

    @app.post("/api/test-terminal/start")
    def test_terminal_start() -> Any:
        payload = request.get_json(silent=True)
        if not isinstance(payload, dict):
            logger.warning("Terminal request rejected: a JSON object is required")
            return jsonify(ok=False, error="A JSON object is required"), 400
        host = str(payload.get("host", payload.get("hostname", ""))).strip()
        resolved_host = _resolve_terminal_host(host)
        username = str(payload.get("username") or "").strip() or DEFAULT_NODE_USERNAME
        key_name = str(payload.get("key_name", "rack-bootstrap-ed25519")).strip() or "rack-bootstrap-ed25519"
        check_id = str(payload.get("check_id", "identity")).strip() or "identity"
        raw_port = payload.get("port", 22)
        try:
            if isinstance(raw_port, bool) or not str(raw_port).isdigit():
                raise ValueError("SSH port must be an integer")
            port = int(raw_port)
        except (ValueError, TypeError, OverflowError):
            logger.warning("Terminal request rejected: invalid SSH port")
            return jsonify(ok=False, error="invalid port"), 400

        if not host:
            return jsonify({"ok": False, "error": "host is required"}), 400
        try:
            destination = _ssh_destination(username, resolved_host)
        except ValueError as exc:
            logger.warning("Terminal request rejected: %s", exc)
            return jsonify({"ok": False, "error": str(exc)}), 400
        if not _is_safe_key_name(key_name):
            return jsonify({"ok": False, "error": "invalid key_name"}), 400
        if port < 1 or port > 65535:
            return jsonify({"ok": False, "error": "invalid port"}), 400
        if check_id not in TERMINAL_CHECKS:
            return jsonify({"ok": False, "error": "invalid check_id"}), 400

        try:
            remote_command = terminal_command(check_id, payload.get("parameters"))
        except ValueError as exc:
            logger.warning("Terminal task parameters rejected: %s", exc)
            return jsonify(ok=False, error=str(exc)), 400

        key_path = KEYS_DIR / key_name
        if not key_path.exists():
            return jsonify({"ok": False, "error": f"key not found: {key_name}"}), 404

        _seed_known_host(resolved_host, port)

        key_preflight_error = _ssh_private_key_preflight(str(key_path))
        if key_preflight_error:
            return jsonify({"ok": False, "error": key_preflight_error}), 400

        selected_check = TERMINAL_CHECKS[check_id]

        cmd = [
            "ssh",
            "-o",
            "BatchMode=yes",
            "-o",
            "StrictHostKeyChecking=yes",
            "-o",
            f"UserKnownHostsFile={KNOWN_HOSTS_FILE}",
            "-o",
            "ConnectTimeout=8",
            "-i",
            str(key_path),
            "-p",
            str(port),
            "--",
            destination,
            remote_command,
        ]

        job_id = uuid.uuid4().hex
        with TEST_TERMINAL_LOCK:
            TEST_TERMINAL_JOBS[job_id] = {
                "id": job_id,
                "status": "running",
                "created_at": datetime.now(timezone.utc).isoformat(),
                "started_at": datetime.now(timezone.utc).isoformat(),
                "command": cmd,
                "requested_host": host,
                "resolved_host": resolved_host,
                "check_id": check_id,
                "check_label": selected_check["label"],
                "stdout": "",
                "stderr": "",
                "exit_code": None,
            }

        thread = threading.Thread(target=_run_test_terminal_job, args=(job_id, cmd), daemon=True)
        thread.start()
        logger.info(
            "Started terminal job: id=%s, host=%s, resolved_host=%s, user=%s, check_id=%s",
            job_id,
            host,
            resolved_host,
            username,
            check_id,
        )
        return jsonify({"ok": True, "job_id": job_id})

    @app.get("/api/test-terminal/jobs/<job_id>")
    def test_terminal_job_status(job_id: str) -> Any:
        with TEST_TERMINAL_LOCK:
            job = TEST_TERMINAL_JOBS.get(job_id)
            if not job:
                return jsonify({"ok": False, "error": "job not found"}), 404
            return jsonify({"ok": True, "job": job})
