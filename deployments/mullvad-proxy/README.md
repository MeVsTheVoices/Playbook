# Mullvad proxy pool

This is an independent, cluster-internal HTTP CONNECT and SOCKS5 TCP proxy.
It uses the [3proxy container image](https://github.com/tarampampam/3proxy)
and one Tailscale sidecar per exit node. Check that project's license and the
licenses of its dependencies before redistributing it.

The Service `mullvad-proxy.mullvad-proxy.svc.cluster.local` listens on TCP
3128 (HTTP) and 1080 (SOCKS). Both require the credentials in the
`mullvad-proxy-auth` Secret. Kubernetes chooses a backend per TCP connection;
it does not guarantee round-robin distribution, and a long-lived connection
stays on the same backend. Clients must explicitly use the proxy; this is not
a transparent gateway. SOCKS UDP and IPv6 destinations are not supported.

Proxy connections to private, loopback, link-local, and Tailscale/CGNAT IPv4
addresses are blocked. Proxy DNS uses 1.1.1.1 and 1.0.0.1 over the selected
exit node, rather than cluster DNS. The Tailscale bootstrap itself uses
cluster DNS and can use the underlying network. The guard routes replies
to the pod CIDR locally. The proxy process can only
connect outward through `tailscale0`; its IPv6 traffic is blocked. Readiness
requires an online exit, an IPv4 default route through Tailscale, and an
authenticated HTTP CONNECT to `am.i.mullvad.net:443` through the local proxy.
If the check fails, the pod is removed from the Service. A persistent missing
route or offline exit eventually restarts the sidecar; transient failures of
the external endpoint affect readiness but do not restart it. Tailscale state
is retained across sidecar restarts within the same pod, but not pod replacement.
Replacement pods register new ephemeral devices and may take time to receive
Mullvad exit nodes or may be blocked by the subscription's device limit.

```mermaid
flowchart LR
    Client["Cluster client<br/>with credentials"] -->|"HTTP 3128<br/>SOCKS 1080"| Svc["Service mullvad-proxy"]
    subgraph pool["Namespace mullvad-proxy"]
        Svc -->|"one backend per<br/>TCP connection"| P1["Pod: 3proxy +<br/>Tailscale sidecar"]
        Svc --> P2["Pod: 3proxy +<br/>Tailscale sidecar"]
    end
    P1 -->|"tailscale0 only"| Exit1["Mullvad exit node"]
    P2 -->|"tailscale0 only"| Exit2["Mullvad exit node"]
    Exit1 --> Internet["Internet"]
    Exit2 --> Internet
    P1 -.-x Private["Private, loopback and<br/>Tailscale addresses"]
```

## Deployment and credentials

Make a local copy. Replace the documentation-only `192.0.2.10` and
`192.0.2.20` in the [exit overlays](overlays/) with your own Mullvad exit
node addresses and check the advertised tag. In [network-guard.sh](network-guard.sh),
check the pod CIDR and cluster DNS address, shown with typical K3s defaults
(`10.42.0.0/16` and `10.43.0.10`); update both DNS firewall rules and the
DNS routing rule if the address differs. Render locally from the repository
root with `kubectl kustomize deployments/mullvad-proxy` after customization.
These example overlay names create different Deployments than a prior
location-named setup. Preserve your existing names for in-place updates or
plan their retirement explicitly before using these names.

The namespace-local Secrets are managed separately from the workload.
Do not delete or recreate them when removing the proxies. Initial credential
provisioning or rotation remains an administrator operation:

Proxy credentials must be nonempty and contain only letters, digits, dot,
underscore, or hyphen, without trailing newlines. Create them from protected
local files with `kubectl create secret generic mullvad-proxy-auth -n mullvad-proxy
--from-file=username=PATH --from-file=password=PATH`; do not commit them.
Generate a reusable, ephemeral, preauthorized Tailscale auth key tagged
`tag:needs-exit`, and create the `mullvad-proxy-tailscale` Secret in the
same namespace with `--from-file=authkey=PATH`.
The tailnet policy must grant that tag access to Mullvad exit nodes and
internet traffic. Each active proxy consumes a Mullvad device slot. Initial
registration may take several minutes.
If a new device remains unready and has no Mullvad exit nodes, check the
[Mullvad license allocation](https://tailscale.com/docs/features/exit-nodes/mullvad-exit-nodes#mullvad-licensing)
and review stale proxy devices in the Tailscale admin console. Do not remove
active devices to make room.

Auth keys expire: replace the namespace Secret before its expiration, and
restart the Deployments one at a time to use the replacement. When rotating
proxy credentials, update the Secret and restart both Deployments; clients
must use the new credentials. Use protected files and avoid exposing secrets
in command history, process arguments, or logs. Kubernetes Secret access is
sensitive; restrict RBAC and enable encryption at rest as appropriate.

The proxy uses its own scoped auth key.

## Client example

From a pod with the proxy credentials available as `PROXY_USER` and
`PROXY_PASSWORD`, an HTTP client can verify its exit without placing the
password in curl's arguments:

```sh
printf 'proxy = "http://mullvad-proxy.mullvad-proxy.svc.cluster.local:3128"\nproxy-user = "%s:%s"\n' \
  "$PROXY_USER" "$PROXY_PASSWORD" |
  curl --config - --fail --silent --show-error https://am.i.mullvad.net/json
```

On a trusted administrator machine with access to the namespace, retrieve
these values into shell variables without printing them:

```sh
set +x
PROXY_USER=$(kubectl get secret -n mullvad-proxy mullvad-proxy-auth -o jsonpath='{.data.username}' | base64 -d)
PROXY_PASSWORD=$(kubectl get secret -n mullvad-proxy mullvad-proxy-auth -o jsonpath='{.data.password}' | base64 -d)
```

Provide those variables securely to the client pod; the Service DNS name is
only reachable from within the cluster.

For SOCKS5 with proxy-side DNS, use the same command with the proxy URL
`socks5h://mullvad-proxy.mullvad-proxy.svc.cluster.local:1080`. The response
should report `"mullvad_exit_ip": true`. The HTTP and SOCKS protocols provide
authentication, not transport encryption between client and proxy; use only
on a trusted cluster network, and use HTTPS for the destination.

Inspect ready endpoints and Tailscale status with:

```sh
kubectl get endpointslices -n mullvad-proxy -l kubernetes.io/service-name=mullvad-proxy
kubectl exec -n mullvad-proxy deployment/mullvad-proxy-exit-a -c tailscale -- tailscale status
kubectl exec -n mullvad-proxy deployment/mullvad-proxy-exit-b -c tailscale -- tailscale status
```
