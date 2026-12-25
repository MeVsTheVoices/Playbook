"""Rack registry and per-node rack assignment endpoints."""

from __future__ import annotations

import logging
from typing import Any

from flask import jsonify, request

from services.node_archive import validate_node_name
from services.racks import assign_node_rack, node_rack, rack_registry, save_racks

logger = logging.getLogger(__name__)


def register_rack_routes(app: Any) -> None:
    @app.get("/api/racks")
    def racks_get() -> Any:
        try:
            return jsonify(ok=True, **rack_registry())
        except RuntimeError as exc:
            logger.error("Rack registry unreadable: %s", exc)
            return jsonify(ok=False, error=str(exc)), 500

    @app.put("/api/racks")
    def racks_put() -> Any:
        payload = request.get_json(silent=True)
        if not isinstance(payload, dict):
            return jsonify(ok=False, error="invalid payload"), 400
        try:
            return jsonify(ok=True, **save_racks(payload.get("racks"), payload.get("default")))
        except ValueError as exc:
            logger.warning("Rack registry update rejected: %s", exc)
            return jsonify(ok=False, error=str(exc)), 400
        except RuntimeError as exc:
            logger.error("Rack registry update failed: %s", exc)
            return jsonify(ok=False, error=str(exc)), 500

    @app.put("/api/nodes/<name>/rack")
    def node_rack_put(name: str) -> Any:
        payload = request.get_json(silent=True)
        if not isinstance(payload, dict) or "rack" not in payload:
            return jsonify(ok=False, error="rack is required (a rack name, \"\" for not racked, or null)."), 400
        try:
            validate_node_name(name)
            assign_node_rack(name, payload["rack"])
            rack, source = node_rack(name)
            return jsonify(ok=True, node=name, rack=rack, rack_source=source)
        except ValueError as exc:
            logger.warning("Node rack assignment rejected: %s", exc)
            return jsonify(ok=False, error=str(exc)), 400
        except RuntimeError as exc:
            logger.error("Node rack assignment failed: %s", exc)
            return jsonify(ok=False, error=str(exc)), 500
