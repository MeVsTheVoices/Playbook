# KubeView

This overlay prepares the upstream [KubeView](https://github.com/benc-uk/kubeview)
chart and image at version 2.2.1. It is not deployed. It complements, rather
than replaces, the existing Headlamp and Kubernetes dashboard installations.
Kustomize renders the Helm chart; applying the result with kubectl does not
create a Helm release.

## Sensitive access

**KubeView has no application authentication.** Its service account can
read cluster-wide resources, including full Secret values and ConfigMaps.
In version 2.2.1 its Secret informer must synchronize before startup; removing
Secret permissions causes startup to wait indefinitely. While the initial
resource fetch redacts data, the upstream event stream can send raw Secret
and ConfigMap objects to connected clients. Treat anyone who can access
KubeView as having access to cluster Secrets, and protect the service
account token. Never expose it publicly or assume tailnet membership alone
is sufficient authorization.

The overlay disables pod logs in both the application and its RBAC, replaces
the upstream wildcard non-resource permission with `get /version`, and
provides no ingress, NodePort or LoadBalancer. A NetworkPolicy denies ordinary
pod ingress to the ClusterIP-backed workload. **This protection depends on
the cluster enforcing NetworkPolicy:** verify enforcement and check for other
policies that allow ingress before deploying. NetworkPolicies are additive,
and node-origin traffic may be exempt. The policy does not prevent cluster
administrators or principals authorized for pod port-forwarding from reaching
the application. Do not rely on it as the sole boundary for untrusted nodes,
administrators or workloads.

Access is intended only through a trusted operator's localhost
`kubectl port-forward`. Do not add a Tailscale ingress or other exposure
without a separate authentication, authorization and network isolation
design. No credentials or existing dashboards are modified by this overlay.

## Render and review

Requires Helm, kubectl and access to the chart repository:

```sh
kubectl config current-context
kubectl kustomize deployments/kubeview --enable-helm > deployments/kubeview/rendered.yaml
python3 deployments/kubeview/test_render.py
```

Inspect the whole manifest, particularly the cluster-wide RBAC, pod
security and isolation. The chart cache and rendered file are ignored by Git.
Confirm the target cluster, NetworkPolicy enforcement and permissions before
creating the namespace. After approving that change:

```sh
kubectl apply -f deployments/kubeview/namespace.yaml
kubectl apply -f deployments/kubeview/network-policy.yaml
kubectl diff -f deployments/kubeview/rendered.yaml
```

`kubectl diff` exits 1 when changes are present; other nonzero statuses are
errors. Creating the policy first avoids an unisolated startup window. Review
the diff before applying the same rendered manifest:

```sh
kubectl apply -f deployments/kubeview/rendered.yaml
kubectl rollout status -n kubeview deployment/kubeview --timeout=5m
kubectl port-forward -n kubeview service/kubeview 8000:8000
```

Open `http://127.0.0.1:8000` on the trusted machine. Keep the port-forward
bound to localhost and close it when finished. Verify the policy blocks
untrusted pod access, and check readiness and the graph after deployment;
no live rollout or policy enforcement is validated by rendering. Do not use
`--prune`. Recheck the upstream RBAC patch and behavior on chart upgrades;
do not install a separate Helm release over these resources without planning
ownership.
