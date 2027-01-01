"""Tailscale Kubernetes operator with its API server proxy (in-process, single replica).

The operator joins the tailnet as ``tag:k8s-operator`` and proxies kubectl traffic on
tcp 443 to the kube-apiserver. In auth mode it impersonates the caller's Tailscale
identity, so access is decided by Kubernetes RBAC (see tailscale_policy.py for the grant).

The operator is installed outside Playbook; this service only inspects its health.
"""

from __future__ import annotations

import base64
import ipaddress
import json
from datetime import datetime, timezone
from typing import Any, Dict

from services.kubernetes import _kubectl_client, _kubectl_command
from services.settings import _load_app_settings

NAMESPACE = "tailscale"
DEFAULT_HOSTNAME = "tailscale-operator"
READERS_BINDING = "tailnet-readers-view"


def _tailnet() -> str:
    return str(_load_app_settings().get("tailscale_tailnet", "") or "").strip()


def _kubeconfig_command(hostname: str) -> str:
    return f"tailscale configure kubeconfig {hostname}"


def _json_or_none(client: list[str], args: list[str]) -> Dict[str, Any] | None:
    try:
        data = json.loads(_kubectl_command(client, args))
    except (RuntimeError, json.JSONDecodeError):
        return None
    return data if isinstance(data, dict) else None


def operator_status() -> Dict[str, Any]:
    """What is installed, never the OAuth values."""
    tailnet = _tailnet()
    status: Dict[str, Any] = {
        "installed": False, "namespace": NAMESPACE, "tailnet": tailnet,
        "image": "", "proxy_mode": "", "hostname": "",
        "ready_replicas": 0, "replicas": 0, "readers_binding": False, "proxy_url": "", "kubeconfig_command": "",
        "error": "",
    }
    try:
        connection = _kubectl_client()
        output = _kubectl_command(connection, ["get", "deployment", "operator", "-n", NAMESPACE, "--ignore-not-found", "-o", "json"])
        deployment = json.loads(output) if output.strip() else {}
        if not isinstance(deployment, dict):
            raise RuntimeError("Unexpected deployment response from Kubernetes.")
    except (RuntimeError, json.JSONDecodeError) as exc:
        status["error"] = str(exc)
        return status
    if deployment:
        spec, state = deployment.get("spec") or {}, deployment.get("status") or {}
        containers = (spec.get("template") or {}).get("spec", {}).get("containers") or []
        operator = next((item for item in containers if item.get("name") == "operator"), {})
        env = {item["name"]: item.get("value", "") for item in operator.get("env") or []
               if item.get("name") in {"APISERVER_PROXY", "OPERATOR_HOSTNAME"}}
        status.update(
            installed=True, image=operator.get("image", ""),
            proxy_mode={"true": "auth", "noauth": "noauth", "false": "off"}.get(env.get("APISERVER_PROXY"), "unknown"),
            hostname=env.get("OPERATOR_HOSTNAME") or DEFAULT_HOSTNAME,
            replicas=spec.get("replicas", 0), ready_replicas=state.get("readyReplicas", 0),
        )
        if status["proxy_mode"] in {"auth", "noauth"}:
            status["kubeconfig_command"] = _kubeconfig_command(status["hostname"])
            if tailnet:
                status["proxy_url"] = f"https://{status['hostname']}.{tailnet}"
    binding = _json_or_none(connection, ["get", "clusterrolebinding", READERS_BINDING, "-o", "json"])
    status["readers_binding"] = bool(binding)
    if deployment:
        status["live"] = live_checks(connection)
        _use_tailnet_hostname(status, tailnet)
    return status


def _use_tailnet_hostname(status: Dict[str, Any], tailnet: str) -> None:
    """Several clusters can share a tailnet, each with its own operator. If another device already had the
    requested hostname, the tailnet gave this one a suffix (tailscale-operator-1), so connect by the real name."""
    dns_name = str(((status.get("live") or {}).get("tailnet") or {}).get("name", "")).strip().lower().rstrip(".")
    actual, _, observed_suffix = dns_name.partition(".")
    status["tailnet_hostname"] = actual
    status["hostname_taken"] = bool(actual) and actual != status["hostname"]
    if actual and status["proxy_mode"] in {"auth", "noauth"}:
        status["kubeconfig_command"] = _kubeconfig_command(actual)
        if observed_suffix.endswith(".ts.net"):
            status["proxy_url"] = f"https://{dns_name}"
        elif tailnet:
            status["proxy_url"] = f"https://{actual}.{tailnet}"


def _text_or_empty(client: list[str], args: list[str]) -> str:
    try:
        return _kubectl_command(client, args)
    except RuntimeError:
        return ""


def _pod_check(connection: list[str]) -> Dict[str, Any]:
    pods = _json_or_none(connection, ["get", "pods", "-n", NAMESPACE, "-l", "app=operator", "-o", "json"]) or {}
    items = [item for item in pods.get("items") or [] if isinstance(item, dict)]
    if not items:
        return {"found": False}
    pod = max(items, key=lambda item: str((item.get("metadata") or {}).get("creationTimestamp", "")))
    state = pod.get("status") or {}
    containers = [c for c in state.get("containerStatuses") or [] if isinstance(c, dict)]
    return {
        "found": True,
        "name": str((pod.get("metadata") or {}).get("name", "")),
        "node": str((pod.get("spec") or {}).get("nodeName", "")),
        "phase": str(state.get("phase", "")),
        "ready": bool(containers) and all(c.get("ready") for c in containers),
        "restarts": sum(int(c.get("restartCount", 0) or 0) for c in containers),
        "started_at": str(state.get("startTime", "")),
    }


def _tailnet_check(connection: list[str]) -> Dict[str, Any]:
    """Read only the login name and node ID from the operator's tsnet state; keys stay in the cluster."""
    secret = _json_or_none(connection, ["get", "secret", "operator", "-n", NAMESPACE, "-o", "json"]) or {}
    data = secret.get("data") if isinstance(secret.get("data"), dict) else {}
    result: Dict[str, Any] = {"logged_in": False, "name": "", "node_id": "", "certificate": False}
    try:
        current = base64.b64decode(data.get("_current-profile", "")).decode().strip()
        profiles = json.loads(base64.b64decode(data.get("_profiles", "")) or b"{}")
    except (ValueError, UnicodeDecodeError):
        return result
    # _current-profile names the state key ("profile-8215"); _profiles is keyed by the bare ID.
    profile = (profiles.get(current) or profiles.get(current.removeprefix("profile-"))) if isinstance(profiles, dict) else None
    if isinstance(profile, dict) and profile.get("NodeID"):
        result.update(logged_in=True, name=str(profile.get("Name", "")), node_id=str(profile.get("NodeID", "")))
    result["certificate"] = any(key.endswith(".crt") for key in data)
    return result


def _log_check(connection: list[str]) -> Dict[str, Any]:
    base = ["logs", "deployment/operator", "-n", NAMESPACE]
    early = _text_or_empty(connection, [*base, "--limit-bytes=1048576"])
    recent = _text_or_empty(connection, [*base, "--tail=300"])
    errors: list[str] = []
    for line in recent.splitlines():
        try:
            entry = json.loads(line)
        except json.JSONDecodeError:
            continue
        if isinstance(entry, dict) and entry.get("level") == "error":
            errors.append(str(entry.get("msg") or entry.get("error") or "")[:240])
    return {
        "startup_complete": "Startup complete" in early,
        "proxy_listening": "API server proxy" in early and "listening" in early,
        "dns_timeouts": recent.count("i/o timeout"),
        "recent_errors": len(errors),
        "last_error": errors[-1] if errors else "",
    }


def _network_check(connection: list[str]) -> Dict[str, Any]:
    nodes = _json_or_none(connection, ["get", "nodes", "-o", "json"]) or {}
    rows = []
    for node in nodes.get("items") or []:
        meta = (node.get("metadata") if isinstance(node, dict) else None) or {}
        address = str((meta.get("annotations") or {}).get("flannel.alpha.coreos.com/public-ip", ""))
        rows.append({"node": str(meta.get("name", "")), "address": address, "tailscale": _is_tailscale(address)})
    return {"nodes": rows, "ok": bool(rows) and all(row["tailscale"] for row in rows)}


def _is_tailscale(address: str) -> bool:
    try:
        return ipaddress.ip_address(address) in ipaddress.ip_network("100.64.0.0/10")
    except ValueError:
        return False


def live_checks(connection: list[str]) -> Dict[str, Any]:
    """Runtime health: pod, tailnet login, logs and pod network, plus a one-line verdict."""
    pod = _pod_check(connection)
    tailnet = _tailnet_check(connection)
    logs = _log_check(connection)
    network = _network_check(connection)
    if not pod.get("found"):
        verdict, healthy = "No operator pod found.", False
    elif not pod.get("ready"):
        verdict, healthy = f"Operator pod is {pod.get('phase') or 'not ready'}.", False
    elif not tailnet["logged_in"]:
        verdict, healthy = "The operator has not joined the tailnet. Check the OAuth client and the tag:k8s-operator policy.", False
    elif not logs["startup_complete"]:
        verdict, healthy = "The operator is still starting.", False
    elif logs["dns_timeouts"]:
        verdict, healthy = "The operator is logging DNS/API timeouts.", False
    elif not logs["proxy_listening"]:
        verdict, healthy = "The operator is running, but its API proxy listener was not seen in the logs.", False
    else:
        verdict, healthy = "Working: the operator is on the tailnet and the API proxy is listening.", True
    return {
        "healthy": healthy, "verdict": verdict, "pod": pod, "tailnet": tailnet, "logs": logs, "network": network,
        "checked_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
    }
