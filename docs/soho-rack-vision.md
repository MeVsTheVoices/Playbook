# Small-Rack Infrastructure Operations

### A documented control plane for small distributed environments.

Playbook provides a graphical management desk for bootstrapping machines,
monitoring their state, applying configuration, and operating Kubernetes when
one computer is not enough. Cloud-init and Ansible handle repeatable host
configuration; the portal makes those workflows observable and accessible.

The deployment can be one Pi or a rack of computers, each assigned a role and
connected over Tailscale. Kubernetes is optional.

[Project home](../README.md) · [Operator guide](../callback_site/README.md)

> **Scope:** Playbook manages the workflows implemented here. It does not
> configure every router, flash every card, or replace network operations,
> backups, access control, and review.

## The control desk

A mini PC runs the portal. Open a browser to prepare boot media, watch new
nodes call home, inspect hardware, apply configuration, and troubleshoot.
Cloud-init gets a node started; Ansible helps it settle into a job.

Docker Compose supports a simple service. Docker Desktop Kubernetes is a
local workbench. K3s supports workloads spread across the rack. Choose the
orchestration model appropriate to the environment.

## Kubernetes, with a way back in

The desk can manage the rack, and the rack can run Kubernetes. For private
access to the Kubernetes API, the Tailscale Kubernetes operator can provide a
tailnet-connected proxy. No public API port, no forwarding a router port to the
internet, and no pretending the cluster is a single very confident Pi.

```mermaid
flowchart TD
    You["You and your browser"] -->|Tailscale| Tailnet["Private tailnet"]
    Tailnet --> Desk["Mini-PC control desk<br/>Playbook portal"]
    Desk -->|bootstrap and Ansible| Nodes["Rack nodes"]
    Nodes --> Cluster["Rack K3s cluster"]
    Cluster --> Operator["Tailscale operator"]
    Tailnet -->|private API access| Operator
    Operator --> K8sAPI["Kubernetes API"]
    Desk -->|private admin path| Router["SOHO router"]
    Router --> Switch["Switch / PoE"]
    Switch --> Nodes
```

The operator is a workload in the cluster; it is not installed by drawing an
arrow on this diagram. Configure Tailscale access deliberately. Nodes that
cannot join the tailnet need a reachable LAN path or an explicitly approved
subnet route. A route advertisement is not a permission slip.

## The network, briefly

Use Tailscale for private remote access. Keep the router's admin page and the
portal off the public internet. Back up the router before changing it, and
keep a local recovery path before making remote changes.

Playbook has OpenWrt SSH onboarding, but it does not automatically configure
your router, switch, firewall, or remote desktop. Tailscale also does not
replace authentication, access rules, or backups.

## Bring-up journey

1. **Start the control plane.** Run the portal and verify persistent data.
2. **Establish connectivity.** Provide a path between the control plane and
   nodes, with private access and recovery paths.
3. **Bootstrap a node.** Prepare its image, power it on, and verify its callback.
4. **Apply a role.** Confirm hardware and access, then apply the intended
   configuration.
5. **Add Kubernetes where needed.** Use a local cluster or the rack K3s
   cluster according to workload requirements.
6. **Protect recovery.** Back up router configuration and persistent data off-host.

SD-card access depends on the host setup. Docker cannot read a card reader it
was never given.

## What exists today

- **Portal:** Docker Compose, persistent data, node callbacks, monitoring, and
  Node Ops.
- **Nodes:** Pi imaging and cloud-init workflows, configuration through
  Ansible, and boot logs.
- **Kubernetes:** local Docker Desktop helpers, rack K3s roles, Helm, and a
  Tailscale operator workflow.
- **Storage:** optional Pi 5 Longhorn provisioning keeps replica data on NVMe,
  refuses non-NVMe and nonempty targets, and does not overwrite disks that
  already contain data.
- **Network:** Tailscale-related node setup and OpenWrt SSH onboarding.

The operator remains responsible for host preparation, network design, access
rules, and backups. For separately managed workloads, the approved deployment
path and current authorization boundaries are in the
[workload operations guide](./workload-operations.md).

---

**Next:** [Run the portal](../callback_site/README.md#docker-compose),
[set up Kubernetes](../callback_site/README.md#linux-k3s-and-the-kubernetes-dashboard),
or [return to the project overview](../README.md).
