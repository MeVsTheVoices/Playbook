#!/usr/bin/env python3
"""Include current namespaces and exclude selectorless services from k8status."""

import argparse
import json
import subprocess


INCLUDE = "k8status.stenic.io/include"
EXCLUDE = "k8status.stenic.io/exclude"


def changes(namespaces, services):
    result = []
    for service in services:
        metadata = service["metadata"]
        if not service.get("spec", {}).get("selector") and (metadata.get("annotations") or {}).get(EXCLUDE) != "true":
            result.append(("-n", metadata["namespace"], "service", metadata["name"], f"{EXCLUDE}=true"))
    for namespace in namespaces:
        metadata = namespace["metadata"]
        if (metadata.get("annotations") or {}).get(INCLUDE) != "true":
            result.append(("namespace", metadata["name"], f"{INCLUDE}=true"))
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--apply", action="store_true", help="Apply annotations instead of a server-side dry run")
    args = parser.parse_args()
    namespaces = json.loads(subprocess.check_output(["kubectl", "get", "namespaces", "-o", "json"]))["items"]
    services = json.loads(subprocess.check_output(["kubectl", "get", "services", "--all-namespaces", "-o", "json"]))["items"]
    for change in changes(namespaces, services):
        command = ["kubectl", "annotate", "--overwrite", *change]
        if not args.apply:
            command.append("--dry-run=server")
        subprocess.run(command, check=True)
    if not args.apply:
        print("Preview only; pass --apply to write annotations.")


if __name__ == "__main__":
    main()
