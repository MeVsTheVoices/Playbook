# Headlamp: Kubernetes web UI

This is upstream Headlamp, not Playbook's Kubernetes page. The
[example values](values.example.yaml) keep it private and do not grant its pod
cluster-admin. Use them with your separate chart deployment workflow.

Install one release per cluster; if Headlamp is already installed, update that
release instead of adding a second one.

For access to the running release:

1. Keep ingress disabled for local access. On a trusted machine
   with kubectl connected to that cluster, run:

   ```sh
   kubectl -n headlamp port-forward svc/RELEASE_NAME 8080:80
   ```

   Replace `RELEASE_NAME` with the Headlamp Service name.
   Open `http://127.0.0.1:8080` on the same machine. Port-forward binds to loopback
   by default; do not bind it to public interfaces.
2. Sign in with a short-lived token for a dedicated ServiceAccount that your
   administrator has bound to the required roles. For read-only cluster
   inspection, an administrator can run:

   ```sh
   kubectl -n headlamp create serviceaccount headlamp-viewer
   kubectl create clusterrolebinding headlamp-viewer --clusterrole=view --serviceaccount=headlamp:headlamp-viewer
   kubectl -n headlamp create token headlamp-viewer --duration=1h
   ```

   These are explicit, optional access changes, not chart defaults. The view
   role cannot read Secrets or manage workloads and may not list all cluster
   resources. Use deliberately scoped roles for additional access, not an
   automatic cluster-admin binding. Tokens are credentials: do not put them
   in values files or the repository. Renew expired tokens using
   kubectl. The chart does not create login tokens or privileged user bindings.
3. Keep tailnet exposure disabled until you need it. When you enable it, keep
   Headlamp authentication enabled because tailnet access does not replace
   Kubernetes RBAC.

The example has no persistent storage, public ingress, NodePort,
LoadBalancer or login bypass enabled by default. The pod's ServiceAccount has
no cluster-admin binding. Use nodeSelector/tolerations if you need to constrain
placement.

See the upstream [installation guide](https://headlamp.dev/docs/latest/installation/)
and [in-cluster setup](https://headlamp.dev/docs/latest/installation/in-cluster/).

To remove the optional read-only account later:

```sh
kubectl delete clusterrolebinding headlamp-viewer
kubectl -n headlamp delete serviceaccount headlamp-viewer
```

These access resources are created manually and are not removed by uninstalling
the Helm release.
