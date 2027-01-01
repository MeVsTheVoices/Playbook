# Deployments

These are standalone deployment examples, not portal deployment sources.
They are reviewed and applied independently. Private Helm charts and n8n
workflow definitions are managed separately and are not included here.

- [RomM](romm/README.md): game library management.
- [n8n](n8n/README.md): workflow automation.
- [SearXNG](searxng/README.md): internal metasearch with an optional n8n Assistant integration.
- [Grafana Alloy](alloy/README.md): self-metrics and local Prometheus.
- [k8status](k8status/README.md): an approximate service-status dashboard.
  Its [cluster reader RBAC](access/k8status-reader.yaml) is applied separately.
- [KubeView](kubeview/README.md): cluster visualization with sensitive
  read-only access.
- [Ollama](ollama/README.md): a CPU-only local model server.
- [Homarr](homarr/README.md): an optional dashboard with an explicit Servarr integration action.
- [Mullvad proxy](mullvad-proxy/README.md): an internal proxy pool with configurable exit nodes.
- [Headlamp](headlamp/README.md): private Kubernetes UI reference values.

Other deployment references:

- [Secondary callback site](callback-site/README.md): a dedicated, tailnet-only node callback receiver.
- [NetBox](../docs/netbox.md): optional Compose overlay; this directory holds its LDAP/SSO example.
- [NetBox Operator](../docs/netbox.md#netbox-operator-experimental): HTTPS values,
  K3s address-plan prefixes and an optional [Tailscale cutover](../docs/netbox.md#tailscale-cutover).

Rendered manifests, Helm chart caches and local `.secrets/` directories are
ignored. Never commit credentials; check ignore rules for any other local
secret files. Review each overlay's prerequisites and complete diff before
applying it. Cluster resources, credentials and GitHub workflows may also be
managed separately; these directories do not automatically synchronize them.
Replace example hostnames, exit nodes and scheduling constraints with settings
for your cluster before applying.
