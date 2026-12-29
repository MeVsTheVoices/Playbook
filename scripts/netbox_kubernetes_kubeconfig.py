#!/usr/bin/env python3
"""Create or renew the node-list-only kubeconfig for NetBox inventory sync."""

import argparse
import base64
import datetime
import json
import os
import subprocess
import sys
import tempfile
from pathlib import Path


def create_kubeconfig(output, duration):
    source = json.loads(subprocess.check_output(
        ["kubectl", "config", "view", "--raw", "--flatten", "--minify", "-o", "json"], text=True
    ))
    cluster = source["clusters"][0]["cluster"]
    if (not cluster.get("certificate-authority-data") or not cluster.get("server", "").startswith("https://")
            or cluster.get("insecure-skip-tls-verify")):
        raise ValueError("The current kubeconfig must use HTTPS and a verified embedded CA.")
    token = subprocess.check_output(
        ["kubectl", "-n", "kube-system", "create", "token", "netbox-inventory-reader", f"--duration={duration}"],
        text=True,
    ).strip()
    parts = token.split(".")
    if len(parts) != 3:
        raise ValueError("Kubernetes returned an invalid service account token.")
    claims = json.loads(base64.urlsafe_b64decode(parts[1] + "=" * (-len(parts[1]) % 4)))
    expires = datetime.datetime.fromtimestamp(claims["exp"], datetime.timezone.utc)
    if expires <= datetime.datetime.now(datetime.timezone.utc):
        raise ValueError("Kubernetes returned an expired service account token.")
    config = {
        "apiVersion": "v1", "kind": "Config",
        "clusters": [{"name": "inventory", "cluster": cluster}],
        "users": [{"name": "inventory", "user": {"token": token}}],
        "contexts": [{"name": "inventory", "context": {"cluster": "inventory", "user": "inventory"}}],
        "current-context": "inventory",
    }
    directory = Path(output).parent
    temporary = None
    try:
        with tempfile.NamedTemporaryFile(mode="w", encoding="utf-8", dir=directory, delete=False) as handle:
            temporary = handle.name
            os.fchmod(handle.fileno(), 0o600)
            json.dump(config, handle)
        os.replace(temporary, output)
    finally:
        if temporary and os.path.exists(temporary):
            os.unlink(temporary)
    return expires


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", required=True, help="Private kubeconfig path to create or replace")
    parser.add_argument("--duration", default="8760h", help="Requested token lifetime (default: 8760h)")
    args = parser.parse_args()
    try:
        expires = create_kubeconfig(args.output, args.duration)
    except (OSError, subprocess.SubprocessError, KeyError, IndexError, ValueError) as exc:
        print(f"ERROR: Cannot create restricted kubeconfig: {exc}", file=sys.stderr)
        return 1
    print(f"Restricted Kubernetes credential expires at {expires.isoformat()}.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
