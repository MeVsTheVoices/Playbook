# Homarr

This optional, independently managed overlay renders the official Homarr chart
8.43.1 and Homarr v2.13.1. It does not configure or deploy Servarr, n8n,
Ollama, Alloy, or any other application. Kustomize uses Helm only for
rendering; `kubectl apply` does not create a Helm release.

It uses a single SQLite instance and a 2Gi Longhorn ReadWriteOnce claim, a
Recreate update strategy, and a private Tailscale ingress named `homarr`.
Change the example `Etc/UTC` timezone in [values.yaml](values.yaml) if needed.
The chart's Docker and Kubernetes integrations are disabled; no Docker socket
or Kubernetes API token is mounted. Check the actual Tailscale hostname and
tailnet grants. A fresh installation needs an administrator account: restrict
access and complete onboarding immediately. Homarr boards and integrations
can expose service data and credentials to users with permissions; do not make
the integration board public or grant untrusted users access.

The required `db-encryption` Secret is managed separately. Back up the Secret
and PVC together securely: losing or changing the encryption key makes stored
integration credentials unreadable. Never commit or disclose the key, API
keys, or credentials. Do not prune or delete the PVC. Review upgrades,
ownership and backups before applying changes.

## Render and deploy

Rendering requires kubectl and Helm with a cached chart or access to the
official GHCR OCI chart registry. The local tests use Python 3 with PyYAML.
Deployment requires the Longhorn StorageClass and the Tailscale ingress
operator. From the repository root:

```sh
kubectl config current-context
kubectl kustomize deployments/homarr --enable-helm > deployments/homarr/rendered.yaml
python3 -m unittest discover -s deployments/homarr -p 'test_*.py' -v
# Review the manifest and target cluster before creating the namespace.
kubectl apply -f deployments/homarr/namespace.yaml
```

For a **new** installation only, generate the encryption key in a protected
temporary file and create the Secret. Do not repeat this on an existing
installation or replace its key. Protect and back up the Secret separately.

```sh
(
  set -eu
  set -o pipefail
  umask 077
  keyfile=$(mktemp)
  trap 'rm -f "$keyfile"' EXIT
  openssl rand -hex 32 | tr -d '\n' > "$keyfile"
  kubectl create secret generic db-encryption -n homarr --from-file=db-encryption-key="$keyfile"
) || exit 1
kubectl diff -f deployments/homarr/rendered.yaml
```

`kubectl diff` exits 1 for changes; other nonzero statuses are errors. Review
the entire diff before applying the same file:

```sh
kubectl apply -f deployments/homarr/rendered.yaml
kubectl rollout status -n homarr deployment/homarr --timeout=5m
kubectl get pvc,ingress -n homarr
```

Confirm the assigned HTTPS hostname and finish onboarding. This repository
does not automatically deploy the overlay or perform integration.

## Explicit Servarr integration action

The Homarr deployment works without Servarr. Run this optional action only
with a separately deployed Servarr suite matching the example namespace,
service, deployment and ingress names in [integrate_servarr.py](integrate_servarr.py).
This repository does not include that suite. The action creates a **private**
`Playbook-Servarr` board, app tiles, and tested native
Homarr integrations for Sonarr, Radarr, Lidarr, Prowlarr, Bazarr,
qBittorrent, Jellyfin and Seerr. The five Arr/Bazarr API keys are read from
their existing containers. The action prompts
for the existing qBittorrent credentials and Jellyfin and Seerr API keys; it
does not configure those services or create their accounts. A failed
connection stops the action; fix the problem and rerun. Successful earlier
changes remain. Existing entries are reused only if their URLs and linked
apps match, and are tested; conflicts are not overwritten. Jellyfin also gets
an authenticated API check, because its native connection test is only a
public ping. Run only one integration action at a time; it detects existing
duplicate tiles but cannot prevent concurrent editors from creating them.
A private board can
still be shared with users or groups: review any existing board permissions
before rerunning the action.

Create a **writable administrator API key** in Homarr after onboarding. Keep
it private and revoke it after the action if no longer needed. On a trusted
machine with kubectl access, in one terminal:

```sh
kubectl port-forward -n homarr service/homarr 7575:7575
```

In another terminal:

```sh
python3 deployments/homarr/integrate_servarr.py
```

The action discovers assigned Tailscale hostnames from the Servarr ingresses;
it stops before changes if any ingress is missing or not ready. Review the
resulting links and tailnet grants. If a hostname later changes, update the
corresponding Homarr app before rerunning. The action uses local
port-forwarding for the Homarr API and in-cluster HTTP service URLs for integrations; credentials
travel unencrypted within the cluster. Run only on a trusted cluster and
workstation. Homarr must be able to reach the Servarr services; check network
policies, DNS and each application's availability. An integration test does
not validate browser access or widgets. Verify the resulting board, links and
permissions yourself.

The action does not configure n8n, Ollama, Alloy, KubeView, FlareSolverr or
Cleanuparr. Those require separate access and integration designs; notably,
Ollama and KubeView have restrictive NetworkPolicies. Additional Homarr
widgets and any access to them are an explicit administrative choice.
