# k8status

This overlay renders the upstream k8status chart and application at 0.17.0.
It lists services in annotated namespaces, polls their selected pods every
30 seconds, and presents the results in a dashboard and `/status` JSON API.
It is pinned to ARM64 nodes to avoid the known x86 AppArmor regression.
It does not probe application endpoints or verify data, integrations or
external availability. In particular, upstream counts ready **containers**,
not ready pods; services with sidecars may be reported as healthy even when
their pod is not Ready. Treat it as an approximate inventory, not an alerting
or security boundary. `/status` returns HTTP 503 when any listed service is
down, with the JSON report still in the response.

The dashboard has no application authentication. Its Tailscale ingress exposes
service and namespace names to clients permitted by tailnet access controls;
review those controls before use. If the Tailscale operator shares a tag across
ingress proxies, changes to that tag's grants can affect other services.
Ingress NetworkPolicies restrict normal pod traffic to the operator proxy for
this ingress, but their effect depends on cluster enforcement; other policies
are additive, node-origin traffic can be exempt and port-forwarding bypasses
this boundary. In-cluster proxy traffic is unencrypted.

The service account can list namespaces, Services and Pods cluster-wide, not
Secrets or exec. Pod specifications can nevertheless contain sensitive data.
Anyone able to modify workloads in the `k8status` namespace can use that
service account; the namespace-scoped deployer is therefore indirectly
privileged. The cluster reader RBAC is managed separately from the workload.

## Install or restore

Review the target cluster, RBAC, network policies and tailnet grants first.
The deployment uses no persistent data. An administrator must create the
namespace and install its reader permissions and baseline policies.

```sh
kubectl apply -f deployments/k8status/namespace.yaml
kubectl apply -f deployments/access/k8status-reader.yaml
kubectl apply -f deployments/k8status/network-policy.yaml
python3 scripts/k8status_annotate.py
# Review the server-side annotation preview before writing changes.
python3 scripts/k8status_annotate.py --apply
kubectl kustomize deployments/k8status --enable-helm > deployments/k8status/rendered.yaml
python3 deployments/k8status/verify_render.py < deployments/k8status/rendered.yaml
kubectl diff -f deployments/k8status/rendered.yaml
# Review the complete diff; exit 1 means changes, other nonzero codes are errors.
kubectl apply -f deployments/k8status/rendered.yaml
kubectl rollout status -n k8status deployment/k8status --timeout=5m
kubectl get ingress -n k8status k8status
```

The annotation script proposes including all namespaces present when it runs
and excluding selectorless Services, which upstream otherwise incorrectly matches against
every pod in their namespace. It previews by default. It leaves service
name/description annotations and existing exclusions intact. Re-run it for
new namespaces or selectorless Services. Removing the inclusion annotation
from a namespace opts it out until the script is run again. Services with
selectors are included automatically; the chart excludes k8status's own
Service. Future namespaces managed by this repository carry the inclusion
annotation in their namespace manifests.

Preview and review before applying; do not use `--prune`. Kustomize uses Helm
to render the chart but does not create a Helm release.

Run `python3 -m unittest discover -s deployments/k8status -p test_verify_render.py`
and `python3 -m unittest discover -s scripts -p test_k8status_annotate.py`
to check the render and annotation selection.
