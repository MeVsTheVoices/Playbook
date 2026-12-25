# External slow storage

This optional tier uses an existing NFSv4 server outside the cluster, preferably
on the tailnet, and the upstream [Kubernetes NFS CSI driver](https://github.com/kubernetes-csi/csi-driver-nfs).
It is for shared bulk data, not a replacement for NVMe-backed Longhorn replicas,
and does not automatically move existing data. The NAS is a separate failure
domain, not itself a backup: make independent backups and test restores.

## Network and identity

```mermaid
flowchart LR
    subgraph cluster["K3s cluster"]
        Pod["Workload pod"] -->|"PVC"| Class["NFS StorageClass"]
        Class --> CSI["NFS CSI driver<br/>controller and node"]
    end
    CSI -->|"NFSv4.1 on TCP 2049<br/>over Tailscale"| NAS["External NAS<br/>tag:external-storage"]
    Policy["Tailscale ACL planner"] -.->|"rack tags may reach<br/>the NAS on 2049"| NAS
```

1. In **Tailscale ACL**, opt in to external NFS storage and choose a dedicated
   tag (default `tag:external-storage`). Merge and save the generated policy.
   Apply that tag to the external NAS using an appropriately authorized key or
   the Tailscale admin console. The planner permits rack tags to reach the NAS
   on TCP 2049; it does not grant the NAS access to rack nodes or configure it.
2. Set up an NFSv4.1 export on the NAS, outside the cluster, and permit the
   actual client addresses of every node where the CSI controller or a consumer
   may run. Install NFS client utilities such as `nfs-common` on those nodes.
   Check host routing, firewalls, export access, UID/GID and root-squash
   behavior. The CSI controller also mounts the share to create directories.
3. Use the NAS Tailscale IP for the NFS server address. The tag is an access
   identity, **not** a DNS name or service discovery; it does not automatically
   select a device. All mounting nodes need their own working route and
   Tailscale access. A NAS without Tailscale needs an explicitly configured
   subnet route and policy instead; this tag alone does not secure that path.
   Test connectivity and a manual NFS mount from each eligible node before
   deploying workloads. NFS and Tailscale permissions are independent.

## Install the driver

In **Kubernetes > Helm**, select **NFS CSI driver (external storage)**, import
the upstream chart, set its namespace to `kube-system`, save, preview and
review the rendered resources before confirming deployment. The Playbook portal
snapshots the selected upstream Git commit; review the release directory and
its compatibility with your cluster. Do not select `charts/latest`, which
uses canary images. Install only one copy
of `nfs.csi.k8s.io`; check for an existing installation first. It deploys
privileged controller and node components with host mounts. The chart does not
create a StorageClass by default.

Alternatively, after checking compatibility, use the upstream pinned release:

```sh
helm repo add csi-driver-nfs https://raw.githubusercontent.com/kubernetes-csi/csi-driver-nfs/master/charts
helm repo update csi-driver-nfs
helm upgrade --install csi-driver-nfs csi-driver-nfs/csi-driver-nfs \
  --namespace kube-system --version 4.13.6
kubectl -n kube-system rollout status deployment/csi-nfs-controller
kubectl -n kube-system rollout status daemonset/csi-nfs-node
```

Check the driver pods on all eligible nodes and the `CSIDriver` named
`nfs.csi.k8s.io`. A running pod alone does not prove that the share is usable.

## Create and use the tier

Copy [external-storage-class.example.yaml](external-storage-class.example.yaml)
outside the repository, replace **both** placeholders with the NAS Tailscale IP
and its absolute export path, and review it before `kubectl apply -f PATH`.
The export must already exist and permit the controller to create directories.
This class is not the default and has `Retain` reclaim and `onDelete: retain`:
deleting a PVC does not automatically clean up its retained PV or directory.
Recover or delete those manually only after reviewing their contents.

Select it explicitly in a new workload's PVC:

```yaml
apiVersion: v1
kind: PersistentVolumeClaim
metadata:
  name: bulk-data
spec:
  accessModes: [ReadWriteMany]
  storageClassName: external-slow
  resources:
    requests:
      storage: 10Gi
```

NFS PVC sizes are Kubernetes requests, not necessarily enforced per-directory
NAS quotas. Configure quotas separately on the server. Validate provisioning,
mount, write, read and access from every eligible node with disposable data,
then verify a backup and restore. NFS availability, permissions and locking
semantics affect applications; do not assume it is suitable for databases.
An NFS outage can stall I/O. For existing PVCs, plan an explicit data migration
and downtime; changing a StorageClass does not migrate a bound volume.
