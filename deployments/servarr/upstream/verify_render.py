#!/usr/bin/env python3
"""Fail closed when a rendered Servarr chart loses required local settings."""

import re
import sys
from pathlib import Path

import yaml


HERE = Path(__file__).resolve().parent
APPS = {
    "bazarr", "cleanuparr", "flaresolverr", "jellyfin", "lidarr",
    "prowlarr", "qbittorrent", "radarr", "seerr", "sonarr",
}
ALLOWED_KINDS = {"PersistentVolumeClaim", "ServiceAccount", "Service", "Deployment", "Ingress"}
PVC_SIZES = {
    "servarr-bazarr": "800Mi",
    "servarr-cleanuparr": "800Mi",
    "servarr-jellyfin-config": "2Gi",
    "servarr-jellyfin-media": "64Gi",
    "servarr-lidarr": "800Mi",
    "servarr-prowlarr": "800Mi",
    "servarr-qbittorrent": "800Mi",
    "servarr-radarr": "800Mi",
    "servarr-seerr": "800Mi",
    "servarr-sonarr": "800Mi",
}
PVC_ACCESS_MODES = {
    name: ["ReadWriteMany"] if name == "servarr-jellyfin-media" else ["ReadWriteOnce"]
    for name in PVC_SIZES
}


def verify(objects):
    objects = list(objects)
    if not objects or any(not isinstance(obj, dict) for obj in objects):
        raise ValueError("rendered resources must be nonempty Kubernetes objects")
    for obj in objects:
        kind = obj.get("kind")
        metadata = obj.get("metadata", {})
        theme_config = (
            kind == "ConfigMap"
            and re.fullmatch(r"servarr-arr-themepark-init-[a-z0-9]{10}", metadata.get("name", ""))
            and set(obj.get("data", {})) == {"themepark-init.sh"}
        )
        if (kind not in ALLOWED_KINDS and not theme_config) or metadata.get("namespace") != "servarr":
            raise ValueError("unexpected resource kind or namespace; review the chart update")

    deployments = [obj for obj in objects if obj["kind"] == "Deployment"]
    names = [obj["metadata"]["name"] for obj in deployments]
    if len(names) != len(APPS) or set(names) != {f"servarr-{app}" for app in APPS}:
        raise ValueError("rendered deployments do not match the existing suite")
    ingress_names = {obj["metadata"]["name"] for obj in objects if obj["kind"] == "Ingress"}
    if ingress_names != {f"servarr-{app}" for app in ("jellyfin", "sonarr", "radarr", "prowlarr", "qbittorrent", "bazarr", "seerr", "lidarr", "cleanuparr")}:
        raise ValueError("rendered ingress resources do not match the existing suite")
    for app, port in (("bazarr", 6767), ("lidarr", 8686), ("cleanuparr", 11011)):
        ingress = next(obj for obj in objects if obj["kind"] == "Ingress" and obj["metadata"]["name"] == f"servarr-{app}")
        spec = ingress.get("spec", {})
        rules = spec.get("rules") or []
        paths = rules[0].get("http", {}).get("paths", []) if len(rules) == 1 else []
        if (
            spec.get("ingressClassName") != "tailscale"
            or len(rules) != 1
            or rules[0].get("host") != app
            or spec.get("tls") != [{"hosts": [app], "secretName": f"{app}-tls"}]
            or len(paths) != 1
            or paths[0].get("path") != "/"
            or paths[0].get("pathType") != "Prefix"
            or paths[0].get("backend", {}).get("service", {}).get("name") != f"servarr-{app}"
            or paths[0].get("backend", {}).get("service", {}).get("port") != {"number": port}
        ):
            raise ValueError(f"{app} Tailscale ingress is missing or changed")
    pvcs = {
        obj["metadata"]["name"]: obj
        for obj in objects
        if obj["kind"] == "PersistentVolumeClaim"
    }
    if set(pvcs) != set(PVC_SIZES):
        raise ValueError("rendered PVCs do not match the configured apps")
    for name, size in PVC_SIZES.items():
        spec = pvcs[name]["spec"]
        if spec.get("storageClassName") != "longhorn":
            raise ValueError(f"{name} must use the longhorn storage class")
        requested = spec.get("resources", {}).get("requests", {}).get("storage")
        if requested != size:
            raise ValueError(f"{name} storage request does not match the configured size")
        if spec.get("accessModes") != PVC_ACCESS_MODES[name]:
            raise ValueError(f"{name} access mode does not match the configured storage")

    claims = {
        "bazarr": {"servarr-bazarr", "servarr-jellyfin-media"},
        "cleanuparr": {"servarr-cleanuparr", "servarr-jellyfin-media"},
        "jellyfin": {"servarr-jellyfin-config", "servarr-jellyfin-media"},
        "lidarr": {"servarr-lidarr", "servarr-jellyfin-media"},
        "prowlarr": {"servarr-prowlarr"},
        "qbittorrent": {"servarr-qbittorrent", "servarr-jellyfin-media"},
        "radarr": {"servarr-radarr", "servarr-jellyfin-media"},
        "seerr": {"servarr-seerr"},
        "sonarr": {"servarr-sonarr", "servarr-jellyfin-media"},
    }
    for obj in deployments:
        app = obj["metadata"]["name"].removeprefix("servarr-")
        pod_spec = obj["spec"]["template"]["spec"]
        actual_claims = {
            volume["persistentVolumeClaim"]["claimName"]
            for volume in pod_spec.get("volumes", [])
            if "persistentVolumeClaim" in volume
        }
        if actual_claims != claims.get(app, set()):
            raise ValueError(f"{app} PVC bindings do not match the existing deployment")

    for app in ("jellyfin", "radarr", "sonarr", "prowlarr", "qbittorrent"):
        deployment = next(obj for obj in deployments if obj["metadata"]["name"] == f"servarr-{app}")
        if deployment["spec"]["template"]["spec"].get("nodeSelector", {}).get("kubernetes.io/arch") != "arm64":
            raise ValueError(f"{app} must avoid the affected x86 node")
        if deployment["spec"].get("strategy", {}).get("type") != "Recreate":
            raise ValueError(f"{app} must retain its Recreate strategy for its writable config volume")

    probe_expectations = {
        "radarr": {
            "livenessProbe": {
                "httpGet": {"path": "/ping", "port": "http"},
                "initialDelaySeconds": 60,
                "periodSeconds": 30,
                "timeoutSeconds": 5,
                "failureThreshold": 3,
            },
        },
        "lidarr": {
            "livenessProbe": {
                "httpGet": {"path": "/ping", "port": "http"},
                "initialDelaySeconds": 60,
                "periodSeconds": 30,
                "timeoutSeconds": 5,
                "failureThreshold": 3,
            },
            "readinessProbe": {
                "httpGet": {"path": "/ping", "port": "http"},
                "periodSeconds": 15,
                "timeoutSeconds": 3,
            },
        },
        "cleanuparr": {
            "livenessProbe": {
                "tcpSocket": {"port": "http"},
                "initialDelaySeconds": 60,
                "periodSeconds": 30,
                "timeoutSeconds": 5,
                "failureThreshold": 3,
            },
            "readinessProbe": {
                "tcpSocket": {"port": "http"},
                "periodSeconds": 15,
                "timeoutSeconds": 3,
            },
        },
    }
    for app, probes in probe_expectations.items():
        deployment = next(obj for obj in deployments if obj["metadata"]["name"] == f"servarr-{app}")
        container = next(
            (item for item in deployment["spec"]["template"]["spec"].get("containers", []) if item["name"] == "servarr"),
            {},
        )
        for probe_name, expected in probes.items():
            if container.get(probe_name) != expected:
                raise ValueError(f"{app} {probe_name} is missing or changed")

    for app in ("lidarr", "cleanuparr"):
        deployment = next(obj for obj in deployments if obj["metadata"]["name"] == f"servarr-{app}")
        container = next(
            (item for item in deployment["spec"]["template"]["spec"].get("containers", []) if item["name"] == "servarr"),
            {},
        )
        env = {item["name"]: item for item in container.get("env", [])}
        if env.get("TZ", {}).get("value") != "America/Los_Angeles":
            raise ValueError(f"{app} timezone is missing or changed")

    seerr = next(obj for obj in deployments if obj["metadata"]["name"] == "servarr-seerr")
    seerr_pod = seerr["spec"]["template"]["spec"]
    security = seerr_pod.get("securityContext", {})
    if security.get("runAsUser") != 1000 or security.get("fsGroup") != 1000 or security.get("runAsNonRoot") is not True:
        raise ValueError("Seerr must retain its non-root writable-volume security context")
    seerr_container = next((item for item in seerr_pod.get("containers", []) if item["name"] == "servarr"), {})
    if "ALL" not in seerr_container.get("securityContext", {}).get("capabilities", {}).get("drop", []):
        raise ValueError("Seerr must drop all container capabilities")

    qb = next(obj for obj in deployments if obj["metadata"]["name"] == "servarr-qbittorrent")
    pod = qb["spec"]["template"]["spec"]
    containers = {container["name"]: container for container in pod["containers"]}
    if len(pod["containers"]) != 3 or set(containers) != {"tailscale", "servarr", "mullvad-check"}:
        raise ValueError("qBittorrent must have the application, VPN and connectivity checker")
    env = {item["name"]: item for item in containers["servarr"].get("env", [])}
    if env.get("PUID", {}).get("value") != "1000":
        raise ValueError("qBittorrent PUID must match the VPN guard")
    volumes = {volume["name"]: volume for volume in pod.get("volumes", [])}
    for name, claim in (("config", "servarr-qbittorrent"), ("media", "servarr-jellyfin-media")):
        if volumes.get(name, {}).get("persistentVolumeClaim", {}).get("claimName") != claim:
            raise ValueError(f"qBittorrent {name} PVC does not match the existing deployment")

    guard = yaml.safe_load((HERE / "qbittorrent-vpn.patch.yaml").read_text())
    guard_pod = guard["spec"]["template"]["spec"]
    init = {item["name"]: item for item in pod.get("initContainers", [])}
    expected_guard = guard_pod["initContainers"][0]
    if init.get(expected_guard["name"]) != expected_guard:
        raise ValueError("qBittorrent VPN network guard is missing or changed")
    expected_tail = guard_pod["containers"][0]
    for key in ("lifecycle", "readinessProbe"):
        if containers["tailscale"].get(key) != expected_tail[key]:
            raise ValueError(f"Tailscale {key} is missing or changed")
    expected_check = guard_pod["containers"][1]
    if containers["mullvad-check"] != expected_check:
        raise ValueError("Mullvad connectivity checker is missing or changed")

    sidecar = yaml.safe_load((HERE / "qbittorrent-sidecar.yaml").read_text())
    expected_sidecar = sidecar["spec"]["template"]["spec"]["containers"][0]
    for key in ("image", "securityContext"):
        if containers["tailscale"].get(key) != expected_sidecar[key]:
            raise ValueError(f"Tailscale {key} is missing or changed")
    actual_env = {item["name"]: item for item in containers["tailscale"].get("env", [])}
    if actual_env != {item["name"]: item for item in expected_sidecar["env"]}:
        raise ValueError("Tailscale exit-node or credential configuration changed")


def main():
    try:
        verify(yaml.safe_load_all(sys.stdin))
    except (ValueError, KeyError, TypeError, yaml.YAMLError) as exc:
        print(f"Servarr render validation failed: {exc}", file=sys.stderr)
        return 1
    print("Servarr render validation passed", file=sys.stderr)
    return 0


if __name__ == "__main__":
    sys.exit(main())
