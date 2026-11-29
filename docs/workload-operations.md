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

These controls do not imply that every Action is authorized to run. The current
state is:

| Workload or action | Current state | Boundary |
| --- | --- | --- |
| Servarr | Workloads and volumes have been removed. | The namespace and separately managed credentials were retained. Manifests remain under `deployments/servarr`; repository files do not indicate live cluster state. |
| k8status | Running; a removal Action with scoped permissions exists and its GitHub preview passed. | Removal has not been run; the workload remains running. |
| RomM | Running; a removal Action with scoped permissions exists and its GitHub preview passed. | Removal has not been run; the workload remains running. |
| Mullvad proxies | Both proxies remain running; deploy and remove Actions exist. | The workload role can indirectly access namespace Secrets. Administrator review and application of the role are pending. Administrator-only local previews passed; GitHub previews were blocked by the unapplied role. |
| Headlamp | The existing Helm release remains running; deploy and remove Actions target that release. | Its Helm role can read and modify every Secret in `playbook-helm`. Administrator review and application of the role are pending. Administrator-only local previews passed; GitHub previews were blocked by the unapplied role. |
| Tailscale MCP | Not deployed. | Its Action still needs dedicated Actions secrets. |

Until the pending roles are approved and applied, do not treat the Mullvad or
Headlamp Actions as deploy or removal mechanisms. Their Actions have not
changed the running workloads. Headlamp remains managed as its existing Helm
release; do not create a second release. The other Actions use rendered
Kubernetes manifests.

## Credentials and persistent data

Credentials are managed separately from workload removal. Do not delete,
recreate, or rotate retained credentials as a side effect of a workload
removal. Review Secret access as part of role approval: workload access can
indirectly expose namespace Secrets, and the Headlamp Helm role has the
broader `playbook-helm` Secret access described above.

Retaining data and credentials is an intentional removal safety property, not
a backup. Maintain and verify independent backups for persistent data.

Update this status when an Action, role, or live workload changes.
