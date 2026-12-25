# Grafana Alloy

This independent overlay renders the upstream
[Grafana Alloy Helm chart](https://github.com/grafana/alloy/tree/main/operations/helm/charts/alloy)
version 1.16.0 (Alloy v1.22.0). The chart is downloaded by Kustomize/Helm;
the cache is not committed. Alloy is a collector, not Grafana or a storage
backend. This overlay also prepares a small local Prometheus backend.

An administrator must first create the namespace and apply the
[Prometheus network policies](prometheus-network-policy.yaml) before starting
the workloads. Deployment permissions permit modifying workloads in that
namespace; treat the deployer identity as privileged.

Alloy scrapes **its own metrics** every 30 seconds and remote-writes them to
the local Prometheus service. It does not collect application or node metrics,
logs or traces and does not send telemetry to an external backend. One Alloy
Deployment and one Prometheus Deployment run in `observability`, with no host
mounts, ingress, CRDs, cluster RBAC or service-account tokens. Anonymous
reporting is disabled. The Alloy HTTP UI
still listens on the pod network for readiness; restrict pod-network access as
appropriate. The non-root container has bounded memory and a writable
`emptyDir` for Alloy state. State survives a container restart but is lost when
the pod is replaced; its remote-write buffer is not durable.

Prometheus keeps data on a 2Gi Longhorn PVC with seven-day and 1GB TSDB
retention limits. WAL and other files also consume space, so monitor the
volume; Longhorn's inspected two-replica configuration needs approximately
4Gi of schedulable replica capacity. Do not delete the claim without accepting
the loss of stored metrics. Prometheus requests 50m CPU and 128Mi RAM, with a
512Mi memory limit. Its unauthenticated ClusterIP API accepts remote writes.
The supplied policies deny ingress except from pods matching Alloy's labels in
this namespace; verify NetworkPolicy enforcement and other additive policies.
Label spoofing, node-origin traffic and privileged port-forward access are not
prevented. Traffic inside the cluster is unencrypted.

The currently inspected K3s cluster already has metrics-server and the
Kubernetes dashboard metrics scraper, but no Prometheus or Loki release.
This overlay does not replace or reconfigure either. The cluster mixes Linux
arm64 and amd64 nodes; the pinned image publishes both architectures.
The `rack/dedicated=true:NoSchedule` node is intentionally not tolerated.
Check the target context and existing observability installations again before
deployment; another cluster may have different constraints.

Rendering and local pipeline tests do not verify image pulls, scheduling,
NetworkPolicy enforcement, admission policies or startup in the cluster.
Confirm both rollouts and query the stored metrics after applying.

```mermaid
flowchart LR
    subgraph ns["Namespace observability"]
        Alloy["Alloy<br/>own metrics every 30 s"] -->|"remote write"| Prom["Prometheus<br/>ClusterIP"]
        Prom --> PVC[("2Gi Longhorn PVC<br/>7 days or 1GB")]
    end
    Other["Other pods"] -.-x|"NetworkPolicy:<br/>only Alloy labels"| Prom
```

## Render and deploy

Install Helm and kubectl. From the repository root:

```sh
kubectl config current-context
kubectl kustomize deployments/alloy --enable-helm > deployments/alloy/rendered.yaml
# Review namespace creation and ensure this is the intended cluster.
kubectl apply -f deployments/alloy/namespace.yaml
kubectl apply -f deployments/alloy/prometheus-network-policy.yaml
if kubectl diff -f deployments/alloy/rendered.yaml; then
  echo "No changes"
else
  status=$?
  [ "$status" -eq 1 ] || exit "$status"
fi
# Review the complete diff before applying.
kubectl apply -f deployments/alloy/rendered.yaml
kubectl rollout status -n observability deployment/alloy --timeout=5m
kubectl rollout status -n observability deployment/alloy-prometheus --timeout=5m
```

Run the baseline render checks with
`python3 -m unittest discover -s deployments/alloy -p 'test_*.py' -v`.
They require Helm, kubectl, chart repository access and a configured Kubernetes
API for kubectl's resource discovery.

The rendered file is ignored and can be removed after review. Do not use
`--prune`. `kubectl apply` does **not** create a Helm release even though
Helm renders the chart. Do not install a second Helm release over these
resources; plan ownership and removal before switching deployment methods.
The Playbook dashboard's existing Alloy example imports the upstream chart
independently: it does not automatically use these values, and saved chart
snapshots do not update when this overlay changes.

For local Alloy inspection on a trusted machine, use
`kubectl port-forward -n observability deployment/alloy 12345:12345` and open
`http://127.0.0.1:12345`. The UI can expose configuration and operational
details; do not expose it publicly.

To verify stored metrics, on a trusted machine run:

```sh
kubectl port-forward -n observability svc/alloy-prometheus 9090:9090
```

In another terminal, run:

```sh
curl -fsSG http://127.0.0.1:9090/api/v1/query \
  --data-urlencode 'query=process_resident_memory_bytes'
```

Allow time for a scrape and remote write. A successful HTTP response alone is
not enough: the result must contain samples. Close the port-forward afterward.

## Expanding telemetry later

Choose additional data sources, retention and credentials before extending
pipelines in `alloy.configMap.content`. See the upstream
[Alloy component reference](https://grafana.com/docs/alloy/latest/reference/components/)
for Prometheus remote write, Loki, OTLP and authentication options. Store
credentials in separately managed Kubernetes Secrets, not in values,
ConfigMaps, chart snapshots, Git, command arguments or rendered manifests.
Mount Secret files or use Secret-backed environment variables and refer to
them from Alloy configuration. Use TLS and restrict backend access.

The separately managed n8n deployment leaves its metrics disabled. Do not
enable or scrape n8n telemetry without coordinating its endpoint, access and
the desired collection with that deployment.

For Kubernetes discovery or log collection, explicitly enable the service
account token and grant only the RBAC required by the chosen components and
namespaces. The upstream chart's default RBAC includes Secret access and
cluster-wide permissions; review and replace its rules rather than enabling
them unchanged. API-based pod log collection avoids host mounts, but increases
API server and kubelet traffic. Review logs for credentials and personal data,
and scope sources and retention accordingly.

Keep the singleton and `Recreate` rollout for cluster-wide collection unless
the pipelines are explicitly sharded; multiple replicas or a DaemonSet can
otherwise collect the same targets repeatedly. Node-local logs or metrics
need a separately designed per-node configuration, permissions, tolerations and
storage policy. Avoid scraping or forwarding sources already collected by
another agent. Scaling, persistent write-ahead logs, network policies and
resource limits must be reassessed for the selected workload. With
`configReloader` disabled, change the Helm values and re-render/redeploy;
the chart's configuration checksum rolls the pod.

After adding pipelines, validate the Alloy configuration, review the complete
rendered diff and verify target health, authentication, delivery, duplicate
samples and backend visibility. Neither a ready pod nor a successful apply
proves that data is being collected or delivered.
