#!/usr/bin/env python3
"""Link explicitly mapped Kubernetes nodes to existing NetBox devices."""

import argparse
import json
import re
import subprocess
import sys
from pathlib import Path
from urllib.error import HTTPError, URLError
from urllib.parse import urlencode, urlsplit
from urllib.request import HTTPRedirectHandler, Request, build_opener


class SyncError(Exception):
    pass


class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


def load_config(path):
    try:
        config = json.loads(Path(path).read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        raise SyncError(f"Cannot read configuration: {exc}") from exc
    if not isinstance(config, dict):
        raise SyncError("Configuration must be a JSON object.")
    for key in ("netbox_url", "token_file", "kubeconfig", "cluster_name"):
        if not isinstance(config.get(key), str) or not config[key].strip():
            raise SyncError(f"{key} must be a non-empty string.")
    if not Path(config["token_file"]).is_absolute() or not Path(config["kubeconfig"]).is_absolute():
        raise SyncError("token_file and kubeconfig must be absolute paths.")
    try:
        url = urlsplit(config["netbox_url"])
        valid = (url.hostname and url.scheme in ("https", "http") and url.username is None
                 and not url.query and not url.fragment and url.path in ("", "/") and url.port != 0)
    except ValueError:
        valid = False
    if not valid or (url.scheme == "http" and config.get("allow_http") is not True):
        raise SyncError("netbox_url must be an HTTPS origin (or explicitly allow HTTP).")
    owner = config.get("owner_id")
    if owner is not None and (type(owner) is not int or owner < 1):
        raise SyncError("owner_id must be a positive integer.")
    mapping = config.get("nodes")
    if not isinstance(mapping, dict) or not mapping:
        raise SyncError("nodes must be a non-empty mapping of node names to devices.")
    seen = set()
    for node, device in mapping.items():
        if (not isinstance(node, str) or not node.strip() or not isinstance(device, dict)
                or type(device.get("id")) is not int or device["id"] < 1
                or not isinstance(device.get("name"), str) or not device["name"].strip()):
            raise SyncError("Each node needs an exact name and a device with a positive id and name.")
        if device["id"] in seen:
            raise SyncError("Each mapped node must have a different NetBox device.")
        seen.add(device["id"])
    return config


def kubernetes_nodes(kubeconfig):
    try:
        result = subprocess.run(
            ["kubectl", "--kubeconfig", kubeconfig, "--request-timeout=10s", "get", "nodes", "-o", "name"],
            check=True, capture_output=True, text=True, timeout=20,
        )
    except (OSError, subprocess.SubprocessError) as exc:
        raise SyncError(f"Cannot list Kubernetes nodes: {exc}") from exc
    nodes = set()
    for line in result.stdout.splitlines():
        if not line.startswith("node/") or not line[5:]:
            raise SyncError("Kubernetes returned an unexpected node list.")
        nodes.add(line[5:])
    if not nodes:
        raise SyncError("Kubernetes returned no nodes; refusing to sync.")
    return nodes


class NetBox:
    def __init__(self, base, token_file):
        self.base = base.rstrip("/")
        try:
            token = Path(token_file).read_text(encoding="utf-8").strip()
        except OSError as exc:
            raise SyncError(f"Cannot read NetBox token: {exc}") from exc
        if not re.fullmatch(r"[!-~]{1,512}", token):
            raise SyncError("NetBox token is empty or invalid.")
        self.authorization = f"{'Bearer' if token.startswith('nbt_') else 'Token'} {token}"
        self.opener = build_opener(NoRedirect)

    def request(self, method, path, data=None, etag=None):
        headers = {"Accept": "application/json", "Authorization": self.authorization}
        body = None
        if data is not None:
            headers["Content-Type"] = "application/json"
            body = json.dumps(data).encode()
        if etag:
            headers["If-Match"] = etag
        request = Request(f"{self.base}/api/{path}", data=body, headers=headers, method=method)
        try:
            with self.opener.open(request, timeout=10) as response:
                body = response.read(1024 * 1024 + 1)
                if len(body) > 1024 * 1024:
                    raise SyncError("NetBox response exceeded 1 MiB.")
                payload = json.loads(body)
                return payload, response.headers.get("ETag")
        except HTTPError as exc:
            exc.close()
            raise SyncError(f"NetBox {method} {path.split('?')[0]} returned HTTP {exc.code}.") from exc
        except (URLError, OSError, ValueError) as exc:
            raise SyncError(f"NetBox {method} {path.split('?')[0]} failed: {exc}") from exc

    def check_version(self):
        status, _ = self.request("GET", "status/")
        version = status.get("netbox-version") if isinstance(status, dict) else None
        match = re.fullmatch(r"(\d+)\.(\d+)\.(\d+)", version) if isinstance(version, str) else None
        if not match or tuple(map(int, match.groups())) < (4, 7, 8):
            raise SyncError("NetBox 4.7.8 or later is required for conditional device updates.")

    def unique(self, path, **query):
        payload, _ = self.request("GET", f"{path}/?{urlencode({**query, 'limit': 100})}")
        if (not isinstance(payload, dict) or not isinstance(payload.get("results"), list)
                or any(not isinstance(item, dict) for item in payload["results"])
                or "next" not in payload or payload["next"] is not None):
            raise SyncError(f"Unexpected or paginated NetBox response for {path}.")
        return payload["results"]


def record_id(record):
    if not isinstance(record, dict) or type(record.get("id")) is not int or record["id"] < 1:
        raise SyncError("NetBox returned a record without a valid id.")
    return record["id"]


def sync(config, client, nodes, dry_run=False):
    mapping = config["nodes"]
    for name in sorted(nodes - mapping.keys()):
        print(f"UNMAPPED Kubernetes node: {name}")
    for name in sorted(mapping.keys() - nodes):
        print(f"ABSENT mapped Kubernetes node: {name}; leaving device unchanged")
    active = sorted(nodes & mapping.keys())
    if not active:
        raise SyncError("No explicitly mapped nodes are present; refusing to sync.")

    types = client.unique("virtualization/cluster-types", slug="kubernetes")
    if len(types) > 1:
        raise SyncError("Multiple Kubernetes cluster types found.")
    cluster_type = types[0] if types else None
    if cluster_type and cluster_type.get("slug") != "kubernetes":
        raise SyncError("NetBox returned an unexpected cluster type.")

    clusters = client.unique("virtualization/clusters", name=config["cluster_name"])
    clusters = [c for c in clusters if c.get("name") == config["cluster_name"]]
    if len(clusters) > 1:
        raise SyncError("Multiple NetBox clusters have this name; refusing to guess.")
    cluster = clusters[0] if clusters else None
    cluster_id = record_id(cluster) if cluster else None
    if cluster:
        cluster_type_id = record_id(cluster.get("type"))
        if not cluster_type or cluster_type_id != record_id(cluster_type):
            raise SyncError("Existing cluster does not have the Kubernetes cluster type.")

    pending = []
    for name in active:
        expected = mapping[name]
        device, etag = client.request("GET", f"dcim/devices/{expected['id']}/")
        if record_id(device) != expected["id"] or device.get("name") != expected["name"]:
            raise SyncError(f"Mapped device does not match expected id and name for {name}.")
        if "cluster" not in device:
            raise SyncError(f"NetBox did not return the cluster field for {expected['name']}.")
        existing = device.get("cluster")
        if existing is not None and record_id(existing) != cluster_id:
            raise SyncError(f"Device {expected['name']} already belongs to another cluster.")
        if existing is None:
            if not isinstance(etag, str) or not re.fullmatch(r'(?:W/)?"[^",]+"', etag):
                raise SyncError(f"NetBox did not provide a usable ETag for {expected['name']}; refusing an unsafe update.")
            pending.append((expected, etag))

    owner = {"owner": config["owner_id"]} if config.get("owner_id") else {}
    if not cluster_type:
        print("CREATE Kubernetes cluster type" + (" (dry run)" if dry_run else ""))
        if not dry_run:
            cluster_type, _ = client.request("POST", "virtualization/cluster-types/",
                                             {"name": "Kubernetes", "slug": "kubernetes", **owner})
            record_id(cluster_type)
            if cluster_type.get("slug") != "kubernetes":
                raise SyncError("NetBox did not confirm the Kubernetes cluster type.")
    if not cluster:
        print(f"CREATE cluster {config['cluster_name']}" + (" (dry run)" if dry_run else ""))
        if not dry_run:
            cluster, _ = client.request("POST", "virtualization/clusters/",
                                        {"name": config["cluster_name"], "type": record_id(cluster_type), **owner})
            cluster_id = record_id(cluster)
            if cluster.get("name") != config["cluster_name"] or record_id(cluster.get("type")) != record_id(cluster_type):
                raise SyncError("NetBox did not confirm the expected cluster.")
    for device, etag in pending:
        print(f"LINK {device['name']}" + (" (dry run)" if dry_run else ""))
        if not dry_run:
            updated, _ = client.request("PATCH", f"dcim/devices/{device['id']}/", {"cluster": cluster_id}, etag)
            if not isinstance(updated, dict) or record_id(updated.get("cluster")) != cluster_id:
                raise SyncError(f"NetBox did not confirm the cluster assignment for {device['name']}.")
    print(f"OK: {len(active)} mapped nodes present, {len(pending)} device(s) "
          f"{'would be linked' if dry_run else 'linked'}.")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--config", required=True, help="Path to the JSON configuration")
    parser.add_argument("--dry-run", action="store_true", help="Report changes without writing to NetBox")
    args = parser.parse_args()
    try:
        config = load_config(args.config)
        nodes = kubernetes_nodes(config["kubeconfig"])
        client = NetBox(config["netbox_url"], config["token_file"])
        client.check_version()
        sync(config, client, nodes, args.dry_run)
    except SyncError as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
