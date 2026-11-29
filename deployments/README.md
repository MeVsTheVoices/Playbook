# Deployments

These are separate, opt-in Kubernetes deployments, not one all-at-once stack.
Keep them independent: they have different credentials, network exposure,
storage, and upgrade lifecycles. Each guide includes its prerequisites,
render checks, security notes, and reviewed deployment steps.

| Deployment | Purpose | Optional connection |
| --- | --- | --- |
| [Homarr](homarr/README.md) | Private service dashboard. | After both are ready, its integration command links Homarr to Servarr. |
| [Servarr](servarr/README.md) | Media applications and setup runner. | The runner can connect the suite's applications; Homarr is optional. |
| [RomM](romm/README.md) | Game library management. | Managed independently. |
| [n8n](n8n/README.md) | Workflow automation. | Metrics are not enabled by default. |
| [Grafana Alloy](alloy/README.md) | Local metrics collection and Prometheus. | Collection sources are configured explicitly. |
| [k8status](k8status/README.md) | Approximate service-status dashboard. | Uses separately managed, read-only cluster access. |
| [KubeView](kubeview/README.md) | Cluster visualization. | Sensitive, read-only access; follow its port-forward guidance. |
| [Ollama](ollama/README.md) | CPU-only local model server. | Optional Tailscale access is separate from the model deployment. |
| [Mullvad proxy](mullvad-proxy/README.md) | Regional Tailscale exit-node proxies. | Servarr's qBittorrent VPN sidecar is configured separately. |

The Servarr runner first connects its own applications; Homarr can then add a
private board and tested native integrations for selected Servarr services.
Neither deployment automatically installs or configures the other. The
other cross-deployment connections are also explicit: review each overlay's
NetworkPolicies and actual cluster reachability before enabling one.

Before applying anything, check the Kubernetes context, render and validate
the manifests, then review the complete diff. Persistent data and separately
managed credentials are not disposable: do not use pruning as a cleanup
shortcut, and back up state before changing storage or encryption keys.
Never commit credentials. Rendered manifests and chart caches are ignored;
Servarr's local `.secrets/` directory is ignored as well. The public n8n and
Servarr examples contain nonfunctional hostname and exit-node placeholders;
replace them before deployment.
