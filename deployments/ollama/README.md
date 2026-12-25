# Ollama deployment

This independent overlay renders the community
[Ollama Helm chart](https://github.com/otwld/ollama-helm), pinned to chart
1.96.0 and Ollama 0.40.17. The chart is downloaded by Kustomize/Helm; its
cache is not committed. Rendering does not deploy or update the cluster.

On 2026-11-29, a temporary deployment on `jdizzle-nucboxg5` reached
readiness and returned a valid empty model list through the Tailscale HTTPS
endpoint. The image pull took about 7 minutes; no model or inference was
tested. The ingress, workload, namespace and test Longhorn volume were
removed afterward. The test used the shared `tag:k8s`; it did not verify
which tailnet identities are authorized.

The default is one CPU-only Ollama server in `ollama`, with no model downloads,
no automatic model deletion and no ingress. Ollama cloud features are disabled;
explicit model pulls still contact a model registry. The API is exposed only
as `ollama.ollama.svc.cluster.local:11434`, a ClusterIP service. A NetworkPolicy
selects the server and denies pod ingress by default; it does not restrict
egress. Verify that the cluster actually enforces NetworkPolicies before
relying on it. Policies are additive, and node-originated traffic and
administrative port-forward/exec access are separate considerations.

The API is not authenticated by this overlay. Anyone who can reach it can
send prompts and manage models, including downloading or deleting them.
ClusterIP is not an authentication boundary. Do not expose it through
Tailscale, an ingress or an untrusted proxy without a separate access design.
The deployment uses a non-root identity, no Kubernetes API token, a single
replica and `Recreate` updates.

Models persist on a 20Gi ReadWriteOnce `longhorn` PVC named `ollama`, not the
default local-path class. The inspected Longhorn StorageClass uses two replicas,
so a 20Gi volume needs approximately 40Gi of schedulable replica capacity.
Review Longhorn capacity, backups and model sizes before deploying or pulling.
Ollama also generates a private key in its data directory; protect PVC
backups and do not disclose the key.
Deleting the claim can delete its volume and model data; do not prune it.
The image supports amd64 and arm64.

The inspected K3s cluster advertises no GPUs. The pod requests 500m CPU and
3Gi RAM, capped at 2 CPUs and 4Gi RAM, with one loaded model and one parallel
request. These limits suit only small models and do not guarantee inference
will fit or perform well. Large context windows also consume memory. Check
node headroom and other workloads, not just Kubernetes requests, before
deployment. The required hostname affinity selects the two 8Gi Pi nodes
`jd-shorty-rack-charlie-06aa7736` and `jd-shorty-rack-delta-9a5d3922` and
the larger `jdizzle-nucboxg5`; it avoids the 4Gi nodes and does not tolerate
the dedicated WSL node. Update these names for node replacement or another
cluster. Review GPU device plugins, drivers and resource requests separately
before enabling acceleration.

```mermaid
flowchart LR
    subgraph ns["Namespace ollama"]
        Svc["ClusterIP<br/>ollama:11434"] --> Pod["Ollama, CPU only<br/>no auth"]
        Pod --> PVC[("20Gi Longhorn PVC<br/>models + key")]
    end
    InCluster["Allowed pods"] --> Svc
    Tailnet["Trusted tailnet clients"] -.->|"optional tailnet overlay:<br/>ingress proxy pods only"| Svc
    Pod -->|"explicit pulls"| Registry["Model registry"]
```

## Render and deploy

Install Helm and kubectl. From the repository root:

```sh
kubectl config current-context
kubectl kustomize deployments/ollama --enable-helm > deployments/ollama/rendered.yaml
python3 -m unittest discover -s deployments/ollama -p 'test_*.py' -v
# Review the manifest and verify the target context and node/storage assumptions.
kubectl apply -f deployments/ollama/namespace.yaml
if kubectl diff -f deployments/ollama/rendered.yaml; then
  echo "No changes"
else
  status=$?
  [ "$status" -eq 1 ] || exit "$status"
fi
# Review the full diff before applying the same rendered file.
kubectl apply -f deployments/ollama/rendered.yaml
kubectl rollout status -n ollama deployment/ollama --timeout=5m
kubectl get pvc,pods -n ollama -o wide
```

The test needs Helm, kubectl, chart repository access and a configured
Kubernetes API for kubectl resource discovery. The rendered file and chart
cache are ignored. Applying this overlay with kubectl does **not** create a
Helm release; don't install a release over the same resources. Plan ownership
and data backup before switching deployment methods or upgrading.

After rollout, a trusted administrator may inspect the local API with
`kubectl port-forward -n ollama svc/ollama 11434:11434` and
`curl -fsS http://127.0.0.1:11434/api/tags`. No models are preloaded. Choose
and review a small model's source, license, resource requirements and data
handling before explicitly pulling it with
`kubectl exec -n ollama deployment/ollama -- ollama pull MODEL:TAG`.
Model downloads require outbound access and consume persistent disk. Verify
the model with `ollama list` and an actual inference request; readiness alone
only confirms the server is responding.

## Optional Tailscale API access

The separately applied [tailnet overlay](tailnet/) exposes the API, not a
chat website. Before applying it, review the tailnet policy and ensure only
trusted clients can access this particular proxy. The installed operator
currently gives ingress proxies `tag:k8s`, which is shared by other services;
changing a grant for that tag can affect them too. Use a separately managed
proxy tag and appropriate tailnet grants if the default grants are too broad.
Do not assume the Tailscale HTTPS endpoint adds Ollama authentication.

The overlay adds an ingress and permits only its operator-created proxy pods
in the `tailscale` namespace through the baseline ingress NetworkPolicy.
Confirm the operator still supplies the expected proxy labels, and verify
NetworkPolicy enforcement and access from both authorized and unauthorized
clients. Policies are additive; other policies can also allow traffic.

```sh
kubectl diff -k deployments/ollama/tailnet
# Review the diff and tailnet grants before applying.
kubectl apply -k deployments/ollama/tailnet
kubectl get ingress -n ollama ollama-tailnet
kubectl get pods -n tailscale -l tailscale.com/parent-resource=ollama-tailnet,\
tailscale.com/parent-resource-ns=ollama,tailscale.com/parent-resource-type=ingress
```

From an authorized tailnet device, use the actual assigned HTTPS hostname
with `/api/tags`. In-cluster traffic from the proxy to Ollama is unencrypted.
For a browser chat interface, deploy and secure a separate client such as
[Open WebUI](https://openwebui.com/); it is not included in this overlay.

## Integrating clients later

The separately managed n8n overlay is not changed or connected. To allow it
later, first agree on model, workload, prompt/data privacy, access controls
and timeouts. Its current pod labels are `app.kubernetes.io/instance: n8n`,
`app.kubernetes.io/name: n8n`, and `app.kubernetes.io/type: master`. An
additional NetworkPolicy could allow TCP 11434 from only those pods in the
`n8n` namespace; explicitly review and apply such a policy after confirming
the labels and enforcement. Use
`http://ollama.ollama.svc.cluster.local:11434` as the in-cluster base URL,
not the Tailscale address or localhost. This does not provide API
authentication, restrict which API operations n8n may use, or encrypt traffic.
An authenticated, operation-restricted proxy and transport protection require
a separate design if the cluster network or clients are not fully trusted.
Verify both intended access and denial from an unrelated pod.

Alloy has no pipelines configured; this overlay does not add telemetry or
modify metrics-server, n8n, KubeView, Tailscale or other workloads. Design
any future telemetry and client permissions separately.
