# Playbook

![A small rack of Raspberry Pis under a mini-PC, linked over a private mesh to a router, a laptop and another rack](docs/images/rack-banner.webp)

### Distributed compute, operated with repeatable workflows.

**Raspberry Pis · Mini PCs · Routers · K3s · Tailscale · one control plane**

Playbook is an infrastructure control plane for **bootstrapping, configuring,
and operating small distributed compute environments**. It combines a web
portal, Ansible provisioning, Kubernetes tooling, and documented operational
boundaries.

The big version is a **distributed mesh of distributed compute clusters**:
racks of small machines in different places, each its own K3s cluster, all
stitched together over Tailscale and reachable from wherever you are. You can
reference them as one fabric, or keep them as separate islands.

But it doesn't have to be big. The same approach works for:

- 🧱 **One of a type**: a single Pi that calls home and runs your stuff.
- 📦 **Many of a type**: flash five identical cards and get five identical
  nodes.
- 🗄️ **A rack of minis**: a 10-inch rack of Pi 5s, plus a NUC as the brain and
  a travel router as the front door.
- 🍿 **A home media server**: one box, a few containers, done.

You pick the shape. Playbook handles the boring parts: imaging, first boot,
joining the tailnet, joining the cluster, and telling you when something
didn't.

---

## How it fits together

```mermaid
flowchart LR
    You["You, anywhere"] -->|Tailscale| Desk["Control desk<br/>(NUC / mini-PC)<br/>Playbook portal"]
    Desk -->|flash + cloud-init| Node["New node<br/>Pi 5 · Pi 4 · Pi 3B+"]
    Node -->|"callback: I'm alive"| Desk
    Desk -->|Ansible modules| Node
    Desk -->|K3s over Tailscale| Cluster["Cluster<br/>(one node or many)"]
    Cluster -.->|same pattern, another site| Cluster2["Another cluster"]
    Router["OpenWrt router"] --- Node
    Desk -->|SSH + UCI| Router
```

**The loop is simple:**

1. **Provision** from the portal. Flash a Pi or Network Toolkit SD card, build
   a Playbook Server USB, or create a generic x86_64 UEFI installer. Pick the
   matching profile and the modules it supports: baseline, Tailscale, Telegraf,
   Docker, K3s, and so on.
2. **Boot** it. Cloud-init joins your tailnet, and the node **calls back** so
   you know it's alive, where it is, and what hardware it has.
3. **Shape** it. Apply modules with Ansible from the Nodes page. K3s nodes join
   over Tailscale, including pod networking, so a Pi behind someone's NAT still
   works.
4. **Use** it. Deploy Helm charts, and reach the Kubernetes API from any of
   your tailnet devices through the Tailscale operator. Watch the dashboards.

Doing it once teaches you the pattern. After that, every new node is just
another card.

## What's in the box

| Area | What you get |
| --- | --- |
| 🚀 **Bootstrap** | Pi and Network Toolkit SD images, Playbook Server USB images, and generic x86_64 UEFI installers. First-boot callbacks and optional Tailscale join. |
| 🩺 **Operate** | Callback history, Hardware Monitor, Node Ops, SSH diagnostics, boot logs. |
| 🧩 **Configure** | Reusable node modules backed by Ansible roles. Profile-specific options show up only where they apply. |
| 📡 **Routers** | OpenWrt SSH onboarding, key push, and an organized UCI readout: LAN, WAN, DHCP, Wi-Fi. |
| ☸️ **Kubernetes** *(optional module)* | Cluster page, Helm workflows, and the Tailscale operator's API proxy, with live health checks. Optional Pi 5 Longhorn storage is NVMe-only and protected from destructive disk or directory writes. K3s provisioning itself is always available in Node Ops. |
| 🔐 **Access** | A Tailscale policy builder for tags, grants and operator access, so the ACL file isn't hand-written. |

<a id="modules"></a>
### 🧩 Modules

The portal's core (imaging, callbacks, Node Ops, routers, Tailscale policy) is
always on. Everything else is opt-in, so a single Pi or a media box doesn't
carry a cluster dashboard it will never use.

| Module | Turn it on with | What it adds |
| --- | --- | --- |
| `kubernetes` | `compose.kubernetes.yaml` overlay, or `PLAYBOOK_MODULES=kubernetes` | `/kubernetes`: cluster status, node/pod cleanup, Helm configurations, Tailscale operator and RBAC. Needs a kubeconfig or in-cluster credentials. |
| Flash helper | [charts/flash-helper](charts/flash-helper/) (`flashHelper.enabled` in the portal chart) | A cluster-run SD/USB writer on the machine with the reader. |
| NetBox | `compose.netbox.yaml` overlay | A lean, self-hosted NetBox as inventory source of truth: Node Ops lookup, a scoped Playbook service account, change notifications, and LDAP/SSO sign-in. See the [NetBox guide](docs/netbox.md). |

The portal itself runs from Docker Compose (below) or, once you have a cluster,
from the [Playbook Helm chart](charts/playbook/).

**Operational scope:** Playbook automates documented host and cluster
workflows; it is not a turnkey router installer or a production HA platform.
Workload changes use the ownership and review controls documented in the
[workload operations guide](docs/workload-operations.md).

## Start the portal

You need Docker and Compose. That's it.

From the repository root:

```bash
docker compose up --build -d
docker compose ps
```

Open **[http://127.0.0.1:8091/](http://127.0.0.1:8091/)** on the host for
first-time account setup and the dashboard. Port `8088` is reserved for node
callbacks and other node-only endpoints. This starts the portal only; it does
not configure the router or provision nodes.

> **Keep management private.** Base Compose binds the dashboard to localhost by
> default. Setting `CALLBACK_ADMIN_BIND=0.0.0.0` exposes it on host interfaces;
> only do so on a trusted network, and never port-forward it to the internet.
> Persistent data lives in the `callback-site-data` volume; it survives rebuilds
> but is not a backup.

For host setup, Kubernetes connectivity, credentials, and device-access limits,
follow the [operator deployment guide](callback_site/README.md#deployment-notes).
For a Pi deployment preflight and callback troubleshooting, see the
[callback checklist](callback_site/README.md#pi-deployment-and-callback-checklist).
For workload ownership, deployment controls, and current authorization status,
see the [workload operations guide](docs/workload-operations.md).
For the generic x86_64 host baseline and its separately authorized UEFI USB
installer workflow, see the [Generic Linux x86_64 profile](docs/generic-linux-x64.md).
For the Linux K3s cluster connection, see
[Linux K3s and the Kubernetes dashboard](callback_site/README.md#linux-k3s-and-the-kubernetes-dashboard).

Before committing deployment changes, install the
[secret checks and follow the credential-handling guide](SECURITY.md).

## Where to next

| I want to... | Read |
| --- | --- |
| **Understand the purpose and intended architecture** | [SOHO rack vision](docs/soho-rack-vision.md) |
| **Understand workload ownership and deployment controls** | [Workload operations](docs/workload-operations.md) |
| **Run the portal with Docker Desktop** | [Docker Compose setup](callback_site/README.md#docker-compose) |
| **Connect the local Kubernetes cluster** | [Linux K3s](callback_site/README.md#linux-k3s-and-the-kubernetes-dashboard) · [Docker Desktop Kubernetes and Helm](callback_site/README.md#docker-desktop-kubernetes-and-helm) |
| **Track which rack each node is in** | [Racks](docs/racks.md) |
| **Use a dedicated network toolkit device** | [Network Toolkit setup](callback_site/README.md#network-toolkit-pi-3b) |
| **Provision NVMe-backed Longhorn storage** | [Longhorn notes](callback_site/README.md#longhorn-notes) |
| **Use external slow storage** | [NFS CSI and tailnet setup](docs/external-storage.md) |
| **Harden the cluster and the portal** | [Cluster security guide](docs/cluster-security.md) · [Repository safety](SECURITY.md) |
| **Review standalone application deployments** | [Deployment index](deployments/README.md) |
| **Understand or develop the portal** | [Operator guide](callback_site/README.md) · [Functional contracts](docs/callback_site-functional-prototypes.md) |

## Repository map

| Location | What belongs here |
| --- | --- |
| [callback_site/](callback_site/) | Web portal, services, templates, and tests. |
| [docs/](docs/) | Architecture, workload operations, rack operations, and functional reference. |
| [deployments/](deployments/) | Version-controlled Kubernetes manifests and workload-specific operating notes. |
| [scripts/](scripts/) | Bootstrap, SD preparation, validation, and local Kubernetes connection helpers. |
| [roles/](roles/) | Ansible provisioning: one `rack_node` role for every Pi board and x86_64 host, the generic x86_64 baseline, OpenWrt and the network toolkit. |
| [inventory.yml](inventory.yml) · [site.yml](site.yml) | Device inventory and the main provisioning playbook. |
| [compose.yaml](compose.yaml) · [compose.kubernetes.yaml](compose.kubernetes.yaml) | Portal runtime, plus the optional Kubernetes module and its kubeconfig mount. |
| [charts/](charts/) | Helm charts: the portal itself, the flash helper, and bundled workloads (Dockerbot, Headlamp). |
| [tower-2-compose/](tower-2-compose/README.md) | Recovered, credential-free legacy Compose projects; separate from the portal. |

---

**Working principle:** get one box right, then make more of them. Local
control first, private remote access second, then automate one device at a
time, until "a device" turns into "a rack" and "a rack" turns into "a few
racks".
