#!/usr/bin/env python3
"""Verify the k8status deployment before applying it."""

import sys

import yaml


EXPECTED = {
    ("ServiceAccount", "k8status"), ("Service", "k8status"),
    ("Deployment", "k8status"), ("Ingress", "k8status"),
    ("NetworkPolicy", "k8status-deny-ingress"),
    ("NetworkPolicy", "k8status-allow-tailnet-proxy"),
}
LABELS = {"app.kubernetes.io/name": "k8status", "app.kubernetes.io/instance": "k8status"}


def verify(objects):
    resources = {}
    for obj in objects:
        if not isinstance(obj, dict) or not isinstance(obj.get("metadata"), dict):
            raise ValueError("invalid rendered resource")
        metadata = obj["metadata"]
        key = (obj.get("kind"), metadata.get("name"))
        if metadata.get("namespace") != "k8status" or key in resources:
            raise ValueError("unexpected namespace or duplicate resource")
        resources[key] = obj
    if set(resources) != EXPECTED:
        raise ValueError("unexpected rendered resources")

    pod = resources["Deployment", "k8status"]["spec"]["template"]["spec"]
    containers = pod["containers"]
    if (len(containers) != 1
            or containers[0].get("image") != "ghcr.io/stenic/k8status:0.17.0"
            or containers[0].get("args") != ["--prefix", "/", "--interval", "30", "--mode", "inclusive"]
            or pod.get("serviceAccountName") != "k8status"
            or pod.get("automountServiceAccountToken") is not True
            or pod.get("nodeSelector", {}).get("kubernetes.io/arch") != "arm64"):
        raise ValueError("k8status workload or discovery configuration changed")

    service = resources["Service", "k8status"]
    if (service["spec"].get("type") != "ClusterIP"
            or service["metadata"].get("annotations", {}).get("k8status.stenic.io/exclude") != "true"):
        raise ValueError("k8status service exposure changed")
    ingress = resources["Ingress", "k8status"]["spec"]
    rules = ingress.get("rules", [])
    if (ingress.get("ingressClassName") != "tailscale"
            or ingress.get("tls") != [{"hosts": ["k8status"], "secretName": "k8status-tls"}]
            or len(rules) != 1 or rules[0].get("host") != "k8status"):
        raise ValueError("k8status Tailscale ingress changed")
    paths = rules[0].get("http", {}).get("paths", [])
    if (len(paths) != 1 or paths[0].get("path") != "/"
            or paths[0].get("pathType") != "Prefix"
            or paths[0].get("backend", {}).get("service") != {"name": "k8status", "port": {"number": 80}}):
        raise ValueError("k8status ingress backend changed")

    deny = resources["NetworkPolicy", "k8status-deny-ingress"]["spec"]
    allow = resources["NetworkPolicy", "k8status-allow-tailnet-proxy"]["spec"]
    source = {
        "namespaceSelector": {"matchLabels": {"kubernetes.io/metadata.name": "tailscale"}},
        "podSelector": {"matchLabels": {
            "tailscale.com/parent-resource": "k8status",
            "tailscale.com/parent-resource-ns": "k8status",
            "tailscale.com/parent-resource-type": "ingress",
        }},
    }
    if (deny.get("podSelector") != {"matchLabels": LABELS}
            or deny.get("policyTypes") != ["Ingress"] or deny.get("ingress")
            or allow.get("podSelector") != {"matchLabels": LABELS}
            or allow.get("policyTypes") != ["Ingress"]
            or allow.get("ingress") != [{"from": [source], "ports": [{"protocol": "TCP", "port": 8080}]}]):
        raise ValueError("k8status network isolation changed")


if __name__ == "__main__":
    try:
        verify(yaml.safe_load_all(sys.stdin))
    except (ValueError, KeyError, TypeError, yaml.YAMLError) as exc:
        print(f"k8status render validation failed: {exc}", file=sys.stderr)
        sys.exit(1)
    print("k8status render validation passed", file=sys.stderr)
