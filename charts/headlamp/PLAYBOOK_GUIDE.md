# Headlamp: Kubernetes web UI

This is upstream Headlamp, not Playbook's Kubernetes page. Kubernetes does not
include a web UI by default. Headlamp is the maintained replacement recommended
by Kubernetes for the archived Kubernetes Dashboard.

The existing release is managed by deploy/remove Actions in the private
deployment repository; do not install a second release from Playbook's Helm
page or with ad-hoc Helm commands. The Actions target the existing Helm release
but are not yet authorized to run: administrator review and application of
their role are pending. Administrator-only local previews passed; GitHub
previews were blocked by the unapplied role. The Helm role can read and modify
every Secret in `playbook-helm`. See the
[workload operations guide](../../docs/workload-operations.md) before making
deployment changes.

For access to the running release:

1. Keep Tailscale workload exposure Off for local access. On a trusted machine
   with kubectl connected to that cluster, run:

   kubectl -n headlamp port-forward svc/RELEASE_NAME 8080:80

   Replace RELEASE_NAME with your saved release name (normally headlamp-xxxxxx).
   Open http://127.0.0.1:8080 on the same machine. Port-forward binds to loopback
   by default; do not bind it to public interfaces.
2. Sign in with a short-lived token for a dedicated ServiceAccount that your
   administrator has bound to the required roles. For read-only cluster
   inspection, an administrator can run:

   kubectl -n headlamp create serviceaccount headlamp-viewer
   kubectl create clusterrolebinding headlamp-viewer --clusterrole=view --serviceaccount=headlamp:headlamp-viewer
   kubectl -n headlamp create token headlamp-viewer --duration=1h

   These are explicit, optional access changes, not chart defaults. The view
   role cannot read Secrets or manage workloads and may not list all cluster
   resources. Use deliberately scoped roles for additional access, not an
   automatic cluster-admin binding. Tokens are credentials: never paste them
   into Playbook's values or configuration names. Renew expired tokens using
   kubectl. The chart does not create login tokens or privileged user bindings.
3. Keep tailnet exposure disabled until the Headlamp Action's role is approved
   and its GitHub preview succeeds. Do not change the managed release through
   Playbook's Helm page or ad-hoc commands. After authorization, make exposure
   changes only through the private deployment repository's reviewed Action;
   keep Headlamp authentication enabled because tailnet access does not replace
   Kubernetes RBAC.

The existing release has no persistent storage, public ingress, NodePort,
LoadBalancer or login bypass enabled by default. The pod's ServiceAccount has
no cluster-admin binding. Use nodeSelector/tolerations if you need to constrain
placement.

Upstream installation and authentication documentation:
https://headlamp.dev/docs/latest/installation/in-cluster/
https://headlamp.dev/docs/latest/installation/

To remove the optional read-only account later:

kubectl delete clusterrolebinding headlamp-viewer
kubectl -n headlamp delete serviceaccount headlamp-viewer

These access resources are created manually and are not removed by uninstalling
the Helm release.
