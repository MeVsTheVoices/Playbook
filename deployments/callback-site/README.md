# Secondary callback site

This deployment runs the node-callback listener only. It uses one Gunicorn
worker, a persistent local-path volume, and a loopback-only host port. The
dashboard listener is not started or exposed.

## Prerequisites

- Join `jd-shorty-rack-nucbox` to the cluster as a worker using the Node Ops
  Kubernetes profile, with **Keep general workloads off this node** enabled.
  The worker role applies `rack/dedicated=true:NoSchedule`.
- Label the joined Kubernetes node so this workload can target it:

  ```sh
  kubectl label node <joined-node-name> playbook.dedicated/callback-site=true
  ```

- Build the x86-64 image from the repository and load it into the worker's K3s
  containerd. The tag must match `deployment.yaml`:

  ```sh
  docker build --platform linux/amd64 \
    --build-arg KUBERNETES_TOOLS=false \
    -t playbook-callback-site:callback-fanout-v1 \
    -f callback_site/Dockerfile .
  docker save -o /tmp/playbook-callback-site.tar \
    playbook-callback-site:callback-fanout-v1
  scp /tmp/playbook-callback-site.tar \
    jd-shorty-rack-nucbox.tail00c2ce.ts.net:/tmp/playbook-callback-site.tar
  ssh jd-shorty-rack-nucbox.tail00c2ce.ts.net \
    'sudo k3s ctr images import /tmp/playbook-callback-site.tar'
  ```

  Remove the temporary archives after the import succeeds.

## Deploy and expose over the tailnet

Apply the manifests and wait for the pod to become ready:

```sh
kubectl apply -k deployments/callback-site
kubectl -n callback-secondary rollout status deployment/callback-secondary
```

The pod binds host port `18088` to `127.0.0.1` on the dedicated worker. On
that worker, configure Tailscale Serve to provide tailnet HTTPS:

```sh
sudo tailscale serve --bg 18088
sudo tailscale serve status
```

The callback-site URL is
`https://jd-shorty-rack-nucbox.tail00c2ce.ts.net`. Tailscale Serve is the only
external route; the Kubernetes pod has no Service, NodePort, or dashboard
listener. The persistent data is stored in the `callback-secondary-data` PVC
on the worker's `local-path` storage. Do not delete the PVC unless its data is
intentionally being discarded.

## Validation

Run the manifest rendering and placement checks with:

```sh
.venv/bin/python deployments/callback-site/test_render.py
```
