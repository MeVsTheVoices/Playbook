# Deployments

Each directory contains a separately managed deployment and its own render,
security and deployment instructions:

- [Servarr](servarr/README.md): media applications and setup runner.
- [RomM](romm/README.md): game library management.
- [n8n](n8n/README.md): workflow automation.
- [SearXNG](searxng/README.md): private web search for the n8n Assistant.
- [Grafana Alloy](alloy/README.md): self-metrics and local Prometheus.
- [k8status](k8status/README.md): an approximate service-status dashboard.
- [KubeView](kubeview/README.md): cluster visualization with sensitive
  read-only access.
- [Ollama](ollama/README.md): a CPU-only local model server.
- [Homarr](homarr/README.md): an optional dashboard with an explicit Servarr integration action.
- [Secondary callback site](callback-site/README.md): a dedicated, tailnet-only node callback receiver.
- [NetBox](../docs/netbox.md): optional Compose overlay; this directory holds its LDAP/SSO example.

Rendered manifests, Helm chart caches and the Servarr local `.secrets/`
directory are ignored. Never commit credentials; check ignore rules for any
other local secret files. Review each overlay's prerequisites and complete
diff before applying it. Cluster resources, credentials and GitHub workflows
may also be managed separately; these directories do not automatically
synchronize them. The public n8n and Servarr examples contain nonfunctional
hostname and exit-node placeholders; configure them before deployment.
