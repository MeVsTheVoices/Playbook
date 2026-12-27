# Cluster security guide

[Project home](../README.md) · [Repository safety](../SECURITY.md) ·
[Operator guide](../callback_site/README.md#security-model)

This is the hardening order we recommend for a Playbook rack: a K3s cluster of
small nodes, joined over Tailscale and run from a portal on a control desk. It
is ordered by **risk removed per hour of effort**, not by how interesting each
control is. Work top to bottom, and check the cluster against each item after
any node is rebuilt.

<a id="threat-model"></a>
## 🎯 Threat model

Be honest about what the rack defends against:

| Threat | Likely? | What stops it |
| --- | --- | --- |
| A compromised tailnet device (laptop, phone) reaching admin surfaces | **High** | Tailscale grants, app auth, no wildcard admin |
| A vulnerable or malicious container image moving sideways | **Medium** | Pod Security, NetworkPolicies, pinned images, no cluster-admin tokens in pods |
| Losing a node or the control desk | **High** (it happens) | Off-node etcd and volume backups that have been restored at least once |
| Something on the LAN or Wi-Fi reaching node ports | **Medium** | Host firewall, services bound to the tailnet, key-only SSH |
| A targeted remote attacker on the internet | Low | Nothing listens publicly; keep it that way |

The main pattern: **the tailnet is the perimeter, so anything on the tailnet can
reach everything.** Most of the items below narrow that.

<a id="priority-1"></a>
## 🔴 Priority 1: do these first

1. **Back up off the cluster, and test a restore.** Scheduled K3s etcd
   snapshots kept only on the server nodes are lost when those nodes are lost.
   Send them to S3 or NFS ([etcd snapshots](../callback_site/README.md#etcd-snapshots),
   [backup target](../callback_site/README.md#backup-target)), set a Longhorn
   backup target with recurring jobs for the volumes you care about
   ([Longhorn backups](../callback_site/README.md#longhorn-backups-to-an-nfs-nas)),
   then do a restore drill. A backup that has never been restored isn't a backup yet.
2. **Make SSH key-only everywhere.** Set `PasswordAuthentication no` and
   `KbdInteractiveAuthentication no` on every host, including the control desk.
   Use `PermitRootLogin no` unless automation needs root. Where Tailscale SSH is
   used, make the SSH grants name specific users and tags, with `check` mode for
   humans. Tailscale SSH handles tailnet port 22 separately from OpenSSH, so
   an OpenSSH key-only or forwarding setting does not establish Tailscale SSH
   behavior. Verify both paths separately before relying on either restriction.
3. **Replace wildcard tailnet access with grants.** An `autogroup:admin → *:*`
   rule makes every admin device a key to every port. Grant by purpose instead:
   - the K3s API (`6443`) only to operator devices,
   - the portal admin port only to operator devices,
   - application ingresses to the people who use them,
   - node-to-node K3s/Flannel/etcd ports only between `tag:k3s-*` nodes.

   Keep the policy builder's tests green, and add `deny` tests for the paths
   that should be closed.
4. **Close anything the host listens on publicly.** Only the tailnet, the rack
   LAN, and loopback should reach the control desk. Remote-desktop tools, mDNS,
   and dev servers often open firewall rules to `Anywhere`. Audit with
   `sudo ss -tulpn` and `sudo ufw status numbered`, and keep the K3s ports
   (`6443`, `2379-2380`, `8472/udp`, `10250`) scoped to the node networks.
   For new nodes using Playbook's optional UFW baseline with Tailscale enabled,
   K3s ports are permitted through `tailscale0` rather than opened on every
   interface; LAN-only clients need an explicit, source-restricted rule. Without
   Tailscale, the existing broadly accessible K3s rules remain and should be
   narrowed to trusted node networks. These settings do not update existing
   hosts and do not describe the separate firewalld baseline.

<a id="priority-2"></a>
## 🟠 Priority 2: shrink the blast radius inside Kubernetes

5. **Audit cluster-admin.** List every binding:
   `kubectl get clusterrolebindings -o wide | grep cluster-admin`.
   Service-account tokens with cluster-admin (dashboards and helper charts) are
   the cluster's master keys. Bind dashboards to `view` and use a separate
   short-lived token when you need to write. Keep tailnet group bindings, such
   as `tag:homelab-controller`, to the smallest set of devices.
6. **Apply Pod Security Admission labels.** Start every namespace on
   `warn`/`audit` at `restricted` to see what would break, then enforce
   `baseline` everywhere and `restricted` where workloads allow it. Only
   infrastructure namespaces (Longhorn, flash/USB helpers, CNI, GPU) should run
   `privileged`, and they should be listed explicitly:

   ```bash
   kubectl label ns example-app pod-security.kubernetes.io/enforce=baseline \
     pod-security.kubernetes.io/warn=restricted --overwrite
   ```
7. **Default-deny NetworkPolicies per app namespace.** Add a namespace-wide
   deny, then allow only ingress from Traefik or the Tailscale proxy, DNS egress,
   and the specific upstreams each app needs. Media and download stacks (the
   VPN-routed ones) benefit most. Flannel on K3s enforces NetworkPolicy through
   kube-router's policy controller, which is on by default.
8. **Put auth in front of every ingress.** Read-only dashboards (status pages,
   topology viewers) still reveal names, images and secrets metadata. LLM
   endpoints run arbitrary prompts on your hardware. Expose them through
   Tailscale ingress with grants, or add forward-auth in Traefik. Don't rely on
   "it's only on the tailnet".
9. **Pin images by digest.** `:latest` and untagged images change under you, and
   a compromised upstream tag lands on the next restart. Pin to
   `image@sha256:…` with a version comment, and let Renovate or Dependabot
   propose bumps.

<a id="priority-3"></a>
## 🟡 Priority 3: defence in depth

10. **Encrypt Secrets at rest.** K3s supports `secrets-encryption: true`. On a
    running HA cluster, enable it on one server at a time, restart, then run
    `k3s secrets-encrypt prepare|rotate|reencrypt` and verify with
    `k3s secrets-encrypt status`. Take an off-node etcd snapshot first. This
    protects snapshots and disks, not a live API compromise.
11. **Turn on API audit logging** with a small policy (metadata for most
    resources, request bodies for RBAC and Secrets writes) and keep it rotated.
    Without audit logs you can't tell what a leaked token did.
12. **Keep nodes patched and uniform.** Enable unattended security upgrades
    (`node_baseline` has the switch) and keep kernel and OS releases in step
    across workers. A worker that is months behind is the easiest node to
    compromise.
13. **Clean up stale nodes and credentials.** Delete nodes that will never come
    back. Rotate the K3s join token after a node is lost or decommissioned, and
    remove its Tailscale device and tags.
14. **Treat hardware-access charts as root.** Anything that mounts `/dev` or
    runs privileged (SD flashing, USB passthrough) owns its node. Schedule it only
    to labelled nodes, scale it to zero when idle, and keep it out of shared
    namespaces.

<a id="portal"></a>
## 🛡️ The Playbook portal itself

The portal holds SSH keys, connection profiles and tailnet credentials, so treat
it like a bastion. What it already does is listed in the
[operator guide's security model](../callback_site/README.md#security-model).
What you should add:

- Keep the admin listener on loopback or the tailnet only (the Compose file
  binds it to `127.0.0.1`). Expose only the node callback listener to the rack
  network.
- Back up the `/data` volume encrypted, and restrict who can run Docker on the
  control desk: Docker access is root access to that volume.
- Use a long passphrase for the single admin account, and sign out on shared
  machines.

<a id="checklist"></a>
## ✅ Quick audit commands

```bash
# Public listeners and firewall scope on a host
sudo ss -tulpn; sudo ufw status numbered
sudo sshd -T | grep -Ei 'passwordauthentication|permitrootlogin|kbdinteractive'

# Kubernetes blast radius
kubectl get clusterrolebindings -o wide | grep cluster-admin
kubectl get ns -L pod-security.kubernetes.io/enforce
kubectl get networkpolicies -A
kubectl get pods -A -o jsonpath='{range .items[*]}{.spec.containers[*].image}{"\n"}{end}' | sort -u | grep -v '@sha256'

# Recovery readiness
sudo k3s etcd-snapshot ls
sudo k3s secrets-encrypt status
kubectl -n longhorn-system get backuptargets.longhorn.io
```
