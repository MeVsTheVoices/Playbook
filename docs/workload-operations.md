# Workload ownership and operations

Playbook provisions hosts and provides Kubernetes tooling. Deployment
definitions are versioned in this repository under `deployments/`. Selected
workloads' live deployment Actions are managed separately in a private
deployment repository; these sources do not automatically synchronize. For
the workloads listed below, use that repository's GitHub Actions rather than
ad-hoc cluster commands.

## Deployment controls

The private repository's dispatch Actions are owner-only and preview by
default. Changes are reviewed, rendered, and validated before application, then
recorded in the repository's workflow history. Removal requires explicit
confirmation and preserves persistent data and credentials.

These controls do not imply that every Action is authorized to run. The live
workload status below was observed on December 7, 2026; it can change
independently of the Actions:

| Workload or action | Current state | Boundary |
| --- | --- | --- |
| Servarr | Workloads and volumes are running. | Manifests remain under `deployments/servarr`; repository files do not automatically synchronize with the live cluster. |
| k8status | Running; a removal Action with scoped permissions exists and its GitHub preview passed. | Removal has not been run; the workload remains running. |
| RomM | Running; a removal Action with scoped permissions exists and its GitHub preview passed. | Removal has not been run; the workload remains running. |
| Mullvad proxies | Both proxies remain running; deploy and remove Actions exist. | The workload role can indirectly access namespace Secrets. Administrator review and application of the role are pending. Administrator-only local previews passed; GitHub previews were blocked by the unapplied role. |
| Headlamp | The existing Helm release remains running; deploy and remove Actions target that release. | Its Helm role can read and modify every Secret in `playbook-helm`. Administrator review and application of the role are pending. Administrator-only local previews passed; GitHub previews were blocked by the unapplied role. |
| Tailscale MCP | Running. | Its Action still needs dedicated Actions secrets; the live workload does not establish that the Action is ready. |

Until the pending roles are approved and applied, do not treat the Mullvad or
Headlamp Actions as deploy or removal mechanisms. Their Actions have not
changed the running workloads. Headlamp remains managed as its existing Helm
release; do not create a second release. The other Actions use rendered
Kubernetes manifests.

## Control-plane overlay recovery

On December 7, 2026, a Tailscale service restart recreated the NucBox
`flannel.1` interface with a different MAC from its Kubernetes Flannel
annotation and without the existing peer routes. Restoring the advertised
MAC and active peer routes recovered pod connectivity without restarting
K3s. This repair was runtime state, not a durable fix for interface
recreation. After a Tailscale or K3s restart, verify the interface MAC
against the node annotation, peer routes, and cross-node pod connectivity;
investigate a durable fix in a maintenance window.

## NucBox restart checklist

The NucBox is an etcd voter and runs Longhorn components and workloads.
Restarting it can interrupt applications, including the shared Servarr media
volume; do not assume uninterrupted service. On December 7, 2026, all four
etcd voters were healthy, so the other three could maintain the required
quorum of three, but there would be no additional fault tolerance until the
NucBox returns. Recheck health immediately before maintenance.

1. Verify the other control-plane nodes and etcd endpoints are healthy and
   Longhorn volumes are healthy. Verify independent backups, including
   persistent volume data. A local etcd snapshot is not an independent backup
   and does not contain Longhorn volume contents.
2. Plan for workload interruptions and check Longhorn's disruption budgets and
   volume attachments before draining. Instance-manager disruption budgets
   allowed zero evictions during this incident; a normal drain may block. Do
   not force evictions, remove budgets, or force-detach volumes to bypass
   this. If the node was cordoned, uncordon it after recovery.
3. Restart only during the chosen maintenance window. After login, check
   `systemctl status tailscaled k3s`, `kubectl get --raw='/readyz?verbose'`,
   `kubectl get nodes`, `kubectl -n longhorn-system get volumes.longhorn.io`,
   and `kubectl get deployments -A`. Confirm volumes are healthy, the active
   cluster nodes are Ready, and deployments have their desired available
   replicas. The separate WSL node was already NotReady during this incident.
4. Compare the NucBox `flannel.1` MAC from `ip -br link show flannel.1`
   with `VtepMAC` in the node's `flannel.alpha.coreos.com/backend-data`
   annotation. Check `ip route show dev flannel.1`, peer FDB entries, and
   cross-node pod connectivity. The earlier overlay repair is not persistent.
5. On Foxtrot, confirm `/var/lib/longhorn/nvme` remains mounted from NVMe and
   its explicit Longhorn disk is Ready and schedulable. Do not enable the
   SD-backed default disk.
6. Docker Desktop is an enabled user service, but user lingering was disabled
   during this incident; login may be required before it starts. Check
   `systemctl --user status docker-desktop` and `docker ps` for the healthy
   callback container, then test the callback and workload health endpoints.
   Investigate failures before further maintenance.

## Credentials and persistent data

Credentials are managed separately from workload removal. Do not delete,
recreate, or rotate retained credentials as a side effect of a workload
removal. Review Secret access as part of role approval: workload access can
indirectly expose namespace Secrets, and the Headlamp Helm role has the
broader `playbook-helm` Secret access described above.

Retaining data and credentials is an intentional removal safety property, not
a backup. Maintain and verify independent backups for persistent data.

Update this status when an Action, role, or live workload changes.
