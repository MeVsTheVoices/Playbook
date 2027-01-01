"""Optional cluster dashboard, cleanup, Tailscale operator health and RBAC."""

from __future__ import annotations

import json
import logging
from typing import Any

from flask import Blueprint, abort, jsonify, render_template, request

from services import integrations, kubernetes_rbac, tailscale_operator
from services.kubernetes import (
    NODE_NAME_RE,
    _clear_stale_nodes,
    _clear_stale_pods,
    _kubernetes_local_summary,
    _kubectl_client,
    _kubectl_command,
)

logger = logging.getLogger(__name__)


NETBOX_OPERATOR_KINDS = (
    "prefixes.netbox.dev,ipaddresses.netbox.dev,ipranges.netbox.dev,"
    "prefixclaims.netbox.dev,ipaddressclaims.netbox.dev,iprangeclaims.netbox.dev"
)


def _netbox_resource(item: dict) -> dict[str, Any]:
    metadata = item["metadata"]
    spec = item["spec"]
    status = item.get("status") or {}
    if item["kind"].endswith("Claim"):
        value = status.get("prefix") or status.get("ipAddress") or status.get("ipRange") or "Not assigned"
    else:
        value = spec.get("prefix") or spec.get("ipAddress") or f"{spec['startAddress']} - {spec['endAddress']}"
    condition = next((c for c in status.get("conditions", []) if c.get("type") == "Ready"), {})
    stale = condition.get("observedGeneration", 0) < metadata.get("generation", 0)
    message = condition.get("message") or "Not reconciled yet"
    if condition and stale:
        message = "Waiting for the latest revision"
    return {
        "kind": item["kind"],
        "name": f"{metadata['namespace']}/{metadata['name']}",
        "value": value,
        "tenant": spec.get("tenant", ""),
        "id": status.get("id"),
        "ready": not stale and condition.get("status") == "True",
        "message": message,
    }


def _netbox_operator_status() -> dict[str, Any]:
    """Read Kubernetes status only. A claim may still be waiting for its child resource."""
    try:
        client = _kubectl_client()
        output = _kubectl_command(client, [
            "get", "deployment", "netbox-operator", "-n", "netbox-operator",
            "--ignore-not-found", "-o", "json",
        ], timeout=8)
        if not output.strip():
            return {"summary": "Not installed in the netbox-operator namespace.", "resources": []}
        deployment = json.loads(output)
        desired = deployment["spec"].get("replicas", 1)
        state = deployment.get("status", {})
        if desired == 0:
            summary = "Paused (zero desired replicas)."
        elif state.get("observedGeneration", 0) < deployment["metadata"]["generation"]:
            summary = "Waiting for Kubernetes to observe the latest deployment."
        else:
            summary = f"{state.get('readyReplicas', 0)}/{desired} replicas ready."
    except (RuntimeError, OSError, ValueError, KeyError) as exc:
        logger.warning("NetBox Operator deployment check failed: %s", exc)
        return {"summary": "Status unavailable. Check cluster connectivity and Deployment read permissions.", "resources": []}
    try:
        items = json.loads(_kubectl_command(client, ["get", NETBOX_OPERATOR_KINDS, "-A", "-o", "json"], timeout=8))["items"]
        resources = sorted((_netbox_resource(item) for item in items), key=lambda r: (r["kind"], r["name"]))
    except (RuntimeError, OSError, ValueError, KeyError) as exc:
        logger.warning("NetBox Operator resource check failed: %s", exc)
        return {"summary": f"{summary} Check the IPAM CRDs and cluster-wide list permissions.", "resources": []}
    pending = sum(not r["ready"] for r in resources)
    if not resources:
        summary += " No IPAM resources or claims found."
    elif pending:
        summary += f" Not ready: {pending} of {len(resources)} IPAM objects."
    else:
        summary += f" Kubernetes reports {len(resources)} of {len(resources)} IPAM objects ready."
    return {"summary": summary, "resources": resources}


def _clear_request_options() -> tuple[int, bool, Any]:
    """(min_minutes, dry_run, error response or None) for the cluster cleanup endpoints; dry run is the default."""
    payload = request.get_json(silent=True) or {}
    if not isinstance(payload, dict):
        return 0, True, (jsonify({"ok": False, "error": "invalid payload"}), 400)
    try:
        min_minutes = int(payload.get("min_minutes", 10))
    except (TypeError, ValueError):
        return 0, True, (jsonify({"ok": False, "error": "min_minutes must be an integer"}), 400)
    if min_minutes < 0 or min_minutes > 10080:
        return 0, True, (jsonify({"ok": False, "error": "min_minutes must be between 0 and 10080"}), 400)
    return min_minutes, payload.get("dry_run", True) is not False, None


def _single_removal_response(result: dict) -> Any:
    if not result.get("ok") and "removed" not in result:
        return jsonify(result), 502
    if result.get("removed"):
        return jsonify(result)
    if result.get("failed"):
        return jsonify(result), 502
    skipped = result.get("skipped") or [{}]
    reason = str(skipped[0].get("reason", "not eligible"))
    return jsonify({**result, "ok": False, "error": reason}), 404 if reason == "not found" else 409


def register_kubernetes_routes(app: Any) -> None:
    api = Blueprint("kubernetes", __name__)

    @api.before_request
    def require_module() -> None:
        if not integrations.current()["kubernetes"]:
            abort(404)

    @api.get("/kubernetes")
    def kubernetes_page() -> str:
        enabled = integrations.netbox_operator_enabled()
        status = None
        if enabled and request.args.get("netbox_operator") == "status":
            status = _netbox_operator_status()
        return render_template("kubernetes.html", netbox_operator_enabled=enabled, netbox_operator_status=status)

    @api.get("/api/kubernetes/summary")
    def kubernetes_summary() -> Any:
        return jsonify(_kubernetes_local_summary())

    @api.post("/api/kubernetes/nodes/clear")
    def kubernetes_clear_nodes() -> Any:
        min_minutes, dry_run, error = _clear_request_options()
        if error:
            return error
        result = _clear_stale_nodes(min_minutes=min_minutes, dry_run=dry_run)
        return jsonify(result), 200 if result.get("ok") or "removed" in result else 502

    @api.delete("/api/kubernetes/nodes/<name>")
    def kubernetes_remove_node(name: str) -> Any:
        if not NODE_NAME_RE.fullmatch(name) or len(name) > 253:
            return jsonify({"ok": False, "error": "invalid node name"}), 400
        return _single_removal_response(_clear_stale_nodes(min_minutes=0, dry_run=False, names=[name]))

    @api.post("/api/kubernetes/pods/clear")
    def kubernetes_clear_pods() -> Any:
        min_minutes, dry_run, error = _clear_request_options()
        if error:
            return error
        result = _clear_stale_pods(min_minutes=min_minutes, dry_run=dry_run)
        return jsonify(result), 200 if result.get("ok") or "removed" in result else 502

    @api.delete("/api/kubernetes/pods/<namespace>/<name>")
    def kubernetes_remove_pod(namespace: str, name: str) -> Any:
        for value in (namespace, name):
            if not NODE_NAME_RE.fullmatch(value) or len(value) > 253:
                return jsonify({"ok": False, "error": "invalid pod name"}), 400
        return _single_removal_response(_clear_stale_pods(min_minutes=0, dry_run=False, targets=[(namespace, name)]))

    @api.get("/api/kubernetes/tailscale-operator")
    def operator_status() -> Any:
        return jsonify(ok=True, status=tailscale_operator.operator_status())

    @api.get("/api/kubernetes/rbac/bindings")
    @api.put("/api/kubernetes/rbac/bindings/<name>")
    @api.delete("/api/kubernetes/rbac/bindings/<name>")
    def rbac_bindings(name: str = "") -> Any:
        try:
            if request.method == "GET":
                return jsonify(ok=True, **kubernetes_rbac.list_bindings())
            payload = request.get_json(silent=True)
            if not isinstance(payload, dict):
                raise ValueError("A JSON object is required.")
            if payload.get("confirm") is not True:
                raise ValueError("Changing cluster RBAC requires explicit confirmation.")
            if request.method == "DELETE":
                kubernetes_rbac.delete_binding(name)
                logger.warning("Deleted ClusterRoleBinding %s", name)
                return jsonify(ok=True)
            result = kubernetes_rbac.save_binding(name, payload)
            logger.warning("Saved ClusterRoleBinding %s -> %s", name, result["binding"]["role"])
            return jsonify(ok=True, **result)
        except ValueError as exc:
            return jsonify(ok=False, error=str(exc)), 400
        except PermissionError as exc:
            return jsonify(ok=False, error=str(exc)), 409
        except KeyError as exc:
            return jsonify(ok=False, error=str(exc.args[0] if exc.args else exc)), 404
        except (RuntimeError, OSError) as exc:
            logger.error("Kubernetes RBAC operation failed: %s", exc)
            return jsonify(ok=False, error=str(exc)), 502

    app.register_blueprint(api)
