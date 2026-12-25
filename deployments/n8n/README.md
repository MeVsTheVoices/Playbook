# n8n deployment

This overlay renders the community [8gears n8n chart](https://github.com/8gears/n8n-helm-chart)
from its OCI registry, pinned to chart 2.1.1 and n8n 2.36.8. Kustomize uses
Helm to render resources; applying them
with kubectl does **not** create a Helm release. Do not mix deployment methods
without planning ownership and backing up data.

On 2026-11-29, the overlay was deployed to the inspected cluster; its
Longhorn claim bound and its Tailscale editor and readiness endpoint returned
HTTP 200. Check the current rollout and ingress status before relying on
this historical result; this overlay does not start the service automatically.

The configuration assumes the existing `longhorn` StorageClass and Tailscale
IngressClass. It creates a separate `n8n` namespace, a single n8n instance
using SQLite, a 2Gi Longhorn claim, and a private Tailscale ingress named
`n8n`. Before deploying, replace the nonfunctional `n8n.example.invalid`
placeholder in both editor and webhook URLs in [values.yaml](values.yaml)
with the actual Tailscale ingress hostname. The proxy configuration assumes
one trusted reverse proxy. Restrict direct access to the service from untrusted
cluster workloads.

Webhooks and OAuth callbacks at this address are reachable only by clients
allowed onto the tailnet; public SaaS callbacks need a separately designed
public endpoint. Review Tailscale grants before deploying. **The first person
who reaches a fresh instance can create its owner account**, so restrict
access and complete setup immediately. n8n workflows can access credentials,
execute code and reach networks available to the pod; do not grant untrusted
users or agents access. This overlay neither provisions credentials nor
integrates the Servarr runner or Alloy.

n8n generates an encryption key in `/home/node/.n8n` on first start; that
directory and SQLite database are on the claim. Back up the database and key
together before upgrades or recovery: losing the key makes stored credentials
unreadable. Never commit or disclose the key or application credentials.
Do not delete the PVC or use `--prune`. This single-instance SQLite setup
is not an HA or queue-mode deployment.

```mermaid
flowchart LR
    Tailnet["Tailnet clients<br/>editor, webhooks, OAuth"] -->|"HTTPS"| Ingress["Tailscale ingress n8n"]
    subgraph ns["Namespace n8n"]
        Ingress --> Svc["Service n8n"] --> Pod["n8n, single instance"]
        Pod --> PVC[("2Gi Longhorn PVC<br/>SQLite + encryption key")]
    end
    Public["Public SaaS callbacks"] -.-x|"not reachable"| Ingress
```

## Optional Assistant web search

Deploy [SearXNG](../searxng/README.md) first. For an existing n8n deployment,
apply the [search patch](assistant-searxng.patch.yaml) from the repository root.
It adds only `N8N_INSTANCE_AI_SEARXNG_URL` and rolls out n8n without changing its
model or sandbox settings:

```sh
kubectl patch deployment n8n -n n8n --type=strategic \
  --patch-file deployments/n8n/assistant-searxng.patch.yaml
kubectl rollout status -n n8n deployment/n8n --timeout=5m
```

For future declarative n8n deployments, add `- path: assistant-searxng.patch.yaml`
to the `patches` list in your copy of [kustomization.yaml](kustomization.yaml) so
the URL remains in the render. The base deployment does not set a search URL.
Remove the patch and unset the environment variable on the running deployment
to remove this server-managed search configuration:

```sh
kubectl set env -n n8n deployment/n8n N8N_INSTANCE_AI_SEARXNG_URL-
```

## Render, review, and deploy

Requires kubectl with Helm-enabled Kustomize and Helm 3.8 or newer with OCI
support. Run from the repository root:

```sh
kubectl kustomize deployments/n8n --enable-helm > deployments/n8n/rendered.yaml
python3 deployments/n8n/test_render.py
```

Inspect the entire rendered manifest, including storage, image, ingress and
security. The downloaded chart cache and rendered file are ignored by Git.
For a first installation, the namespace must exist before Kubernetes can diff
its namespaced objects. After approving creation of the namespace, run:

```sh
kubectl apply -f deployments/n8n/namespace.yaml
kubectl diff -f deployments/n8n/rendered.yaml
```

`kubectl diff` exits 1 when changes are present; other nonzero statuses are
errors. Review the diff before applying the same rendered file:

```sh
kubectl apply -f deployments/n8n/rendered.yaml
kubectl rollout status -n n8n deployment/n8n --timeout=5m
kubectl get pvc,ingress -n n8n
```

Confirm the ingress hostname and HTTPS access, then create the owner account.
For chart or n8n upgrades, review release notes, back up data and repeat the
render, test and diff steps. The Helm test hook is intentionally excluded
because kubectl would otherwise create it as an ordinary pod.
