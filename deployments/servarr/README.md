# Servarr deployment

## Jellyfin and BBR

The current Jellyfin Tailscale ingress uses Tailscale Serve in an operator-managed
userspace proxy. Its tailnet-facing TCP connection is terminated by Tailscale's
gVisor netstack, not the Linux TCP stack; changing the host or pod sysctl does
not select BBR for that stream. The observed `tailscale/tailscale:v1.104.7`
proxy uses CUBIC in its
[netstack source](https://github.com/tailscale/tailscale/blob/v1.104.7/wgengine/netstack/netstack.go).
The proxy-to-Jellyfin connection is a separate leg. Verify the deployed proxy
mode and version again before acting; this observation is not a permanent
guarantee about later releases.

One possible design for a kernel-controlled sender is a separate TLS-capable
reverse proxy exposed through the operator's
[layer-3 ingress](https://tailscale.com/docs/kubernetes-operator/ingress),
which forwards rather than terminating that TCP connection. The reverse
proxy's pod network namespace would then be the sender to test. This is a
design to evaluate, not a deployed or validated replacement: it needs separate
TLS certificate lifecycle, tailnet access policy, network-policy and routing
review, an explicit rollback plan, and a canary. Preserve the existing
ingress until those are verified.

For such a kernel TCP pod, all eligible nodes need the `tcp_bbr` module and
the kubelet must explicitly allow the unsafe
`net.ipv4.tcp_congestion_control` sysctl. Set it in the sender pod's security
context; otherwise the pod may fail to start. Schedule only on prepared nodes.
First compare new CUBIC and BBR connections on the same client path using
`ss -tni`, delivery rates, retransmissions and playback, and check whether
Tailscale uses a direct path or a relay. Do not infer a benefit from the
[article's measurements](https://www.paolomainardi.com/posts/improve-tcp-streaming-jellyfin-tailscale-bbr/)
on a different network. BBR can increase retransmissions and affect competing
flows. No configuration in this repository enables BBR for Jellyfin.

The [upstream overlay](upstream/) renders the public
[Kubito Servarr chart](https://github.com/kubitodev/helm/tree/main/charts/servarr)
at chart version 1.5.2. Its rendered resources were verified against the
previous 1.3.0 deployment. The chart is fetched
from `https://charts.kubito.dev` by Helm; its downloaded cache is not committed.
The overlay defines all ten workloads, nine Tailscale ingresses, and ten
Longhorn PVCs; no existing PVCs are required. Local patches add qBittorrent's
Tailscale sidecar and VPN guard; Seerr keeps its non-root security context.
The Tailscale auth Secret payload remains separately managed. App config PVCs
request 800Mi; Jellyfin's config PVC requests 2Gi and shared media PVC requests
64Gi.
Radarr and Lidarr use `/ping` liveness checks; Cleanuparr uses a TCP liveness
check. Liveness failures restart containers; readiness failures alone do not.
Jellyfin, Radarr, Sonarr, Prowlarr and qBittorrent use ARM64 nodes and Recreate
rollouts to avoid the affected x86 host's AppArmor signal-denial regression.

The original Kustomize source was not found. If it is recovered, reconcile it
with this overlay before using it: another apply could overwrite these patches.
The project in this directory remains a qBittorrent-only fallback reconstructed
from the previous live Deployment.

Before using either overlay, replace `REPLACE_WITH_MULLVAD_EXIT_NODE` with the
intended Mullvad exit node in [the upstream sidecar](upstream/qbittorrent-sidecar.yaml)
and, if using the fallback, [its base](qbittorrent-base.yaml). The placeholder
does not identify an exit node; the startup guard will prevent normal startup.

The guard assumes Kubby's pod CIDR `10.42.0.0/16`, service CIDR
`10.43.0.0/16`, cluster DNS `10.43.0.10`, and qBittorrent `PUID=1000`.
Pod and service traffic bypasses the exit node for cluster connectivity.
Adjust these together with the cluster configuration if they change.
Tailscale's marked transport and its
root-owned HTTPS authentication may use the underlying network; qBittorrent's
unprivileged process may not. The guard is installed before either container
starts and remains in the pod network namespace if the sidecar restarts.

The sidecar waits up to five minutes for an online exit node before initial
startup completes, and readiness reflects exit-node availability. Initial
Mullvad registration can take several minutes. Application DNS queries use
cluster DNS, whose upstream may not use Mullvad.

The qBittorrent pod also checks Mullvad's HTTPS verification endpoint through
`tailscale0` every 12 hours from the same UID and pod network namespace as
qBittorrent. Failures are logged and retried every five minutes; they do not
raise an automatic alert or replace the VPN firewall. Inspect recent results:

```sh
kubectl logs -n servarr deployment/servarr-qbittorrent -c mullvad-check --tail=20
```

The check confirms pod and UID connectivity, not qBittorrent's application-level
interface setting or all torrent traffic. DNS or endpoint outages may also
produce failures.

The sidecar reads `client_secret` from the `tailscale-mullvad-oauth` Secret
in the `servarr` namespace. Its OAuth credential requires Auth Keys write
access and the `tag:needs-exit` tag. The Secret also stores `client_id`.
Local credential files can be kept in the ignored `upstream/.secrets/`
directory; they are not automatically loaded into Kubernetes or the chart.
For GitHub Actions, store the OAuth values as repository secrets named
`TAILSCALE_CLIENT_ID` and `TAILSCALE_CLIENT_SECRET`. A deployment workflow
must explicitly use them to populate the Kubernetes Secret; this overlay does
not include such a workflow. Never commit the secret values.
Keep both values out of Git and command arguments. To create or replace the
Secret using protected files without trailing newlines:

```sh
kubectl create secret generic tailscale-mullvad-oauth -n servarr \
  --from-file=client_id=PATH --from-file=client_secret=PATH \
  --dry-run=client -o yaml | kubectl apply -f -
```

Restart qBittorrent after rotating the credential so the sidecar loads it;
revoke the old credential in Tailscale. Restarting briefly interrupts service.

## Deployment methods

The Playbook dashboard's old Servarr preset was retired. Use the reviewed
upstream overlay below rather than an older dashboard snapshot, which may omit
VPN protection or later changes. The firewall blocks the configured
unprivileged LinuxServer PUID, not arbitrary privileged or root processes.

### Theme Park

The overlay adds Theme Park to both the login and main UI for Radarr, Sonarr,
Lidarr, and Prowlarr. The browser loads CSS from the separately managed
`themepark.tail00c2ce.ts.net` service. Keep the injected `href` attributes
single-quoted: the apps' HTML mapper tries to hash double-quoted CSS URLs as
local files, which can make `/login` return HTTP 500 even when `/ping` is healthy.
After theme changes, verify `/login` and the stylesheet requests on each app.

## Render and deploy the upstream chart

Install Helm and kubectl, and create a Python virtual environment outside this
repository with PyYAML. Run the following from the repository root. Render and
validate before inspecting the Kubernetes diff. The chart version is pinned in
[upstream/kustomization.yaml](upstream/kustomization.yaml);
to adopt a newer upstream release, change that version and repeat this
procedure. The validator rejects missing VPN protection, unexpected workloads,
namespace changes, unexpected PVCs or storage sizes, missing ingresses, and
loss of Seerr's security context; it does not replace reviewing the entire diff.

```sh
set -eu
python3 -m venv "$HOME/.venvs/servarr"
"$HOME/.venvs/servarr/bin/pip" install PyYAML
manifest=$(mktemp)
trap 'rm -f "$manifest"' EXIT
kubectl kustomize deployments/servarr/upstream --enable-helm > "$manifest"
"$HOME/.venvs/servarr/bin/python" deployments/servarr/upstream/verify_render.py < "$manifest"
if kubectl diff -n servarr -f "$manifest"; then
  echo "No changes"
else
  status=$?
  [ "$status" -eq 1 ] || exit "$status"
fi
# Review the diff, including image, ingress, security and storage changes.
read -r -p "Type apply to deploy the reviewed manifest: " answer
[ "$answer" = apply ] || exit 1
kubectl apply -n servarr -f "$manifest"
kubectl rollout status -n servarr deployment/servarr-qbittorrent --timeout=5m
```

Never use `--prune` here: PVCs contain persistent data and should only be
removed deliberately. Check all suite rollouts after changes and verify
qBittorrent's actual egress:

```sh
kubectl get deployments -n servarr
kubectl exec -n servarr deployment/servarr-qbittorrent -c servarr -- \
  su -s /bin/sh abc -c 'curl -fsS --max-time 20 https://am.i.mullvad.net/json'
```

The qBittorrent-only fallback is applied with `kubectl apply -k deployments/servarr`.

## GitHub Actions runner

The separately managed [runner](runner/) lets manually dispatched workflows in
the private repository use Actions secrets and reach the Servarr services.
With an authenticated `gh` CLI and cluster access, run
`bash deployments/servarr/runner/bootstrap.sh`. The registration token is
short-lived and its Kubernetes Secret is deleted after registration. The
runner's registration credentials persist on its dedicated Longhorn PVC.
The runner uses ARM64 nodes to avoid the affected x86 host.

The runner has no Kubernetes service account token. Its NetworkPolicy allows
DNS, the Servarr service ports, and public HTTPS, and denies ingress and other
private-network access. Verify that the cluster enforces NetworkPolicies before
using it. Repository workflows can execute code on this runner and access the
permitted services and any secrets explicitly passed to them; restrict
repository write access and review workflow changes. This persistent runner is
not suitable for untrusted pull requests. The runner is installed separately
from the application overlay and is not removed by deploying that overlay.

To configure qBittorrent with the repository's Actions `USER` and `PASSWORD`
secrets, bind torrent traffic to `tailscale0`, and use the shared downloads
directory, run
`bash deployments/servarr/runner/bootstrap_qbittorrent.sh`. It temporarily
copies qBittorrent's first-run WebUI credential into the runner pod, removes it
afterward, and verifies the requested login and interface through the API.
Refresh the runner's setup ConfigMap after changing the script. Existing
qBittorrent settings remain on its config PVC.

## Application connections

```mermaid
flowchart LR
    Prowlarr["Prowlarr<br/>indexers"] --> Sonarr["Sonarr"]
    Prowlarr --> Radarr["Radarr"]
    Prowlarr --> Lidarr["Lidarr"]
    Sonarr --> QB["qBittorrent<br/>bound to tailscale0"]
    Radarr --> QB
    Lidarr --> QB
    Bazarr["Bazarr<br/>subtitles"] --> Sonarr
    Bazarr --> Radarr
    QB --> Media[("Shared media volume<br/>/media/downloads")]
```

After the applications and runner are ready, run:

```sh
python3 deployments/servarr/runner/setup_integrations.py --qbittorrent
```

The command prompts once for the existing qBittorrent WebUI credentials,
retrieves the Arr and Bazarr API keys directly from their running containers,
and does not save separate key copies. It sets up the default media root
folders, links Prowlarr to Sonarr, Radarr and Lidarr, connects those three
applications to qBittorrent, and links Bazarr to Sonarr and Radarr. It tests
the connections and refuses to replace conflicting existing settings. Omit
`--qbittorrent` to configure the other links without prompting.
For qBittorrent, it requires the existing `tailscale0` binding and changes the
default `/downloads` location to the shared `/media/downloads` directory; it
does not replace a custom downloads location.

The command requires local `kubectl` access and the in-cluster runner; it is
not automatically run by the deployment. Indexer credentials and Seerr's
first-run administrator are separate prerequisites and are not configured by
this command.

The current Prowlarr indexer selection is tracked in
[runner/indexers.json](runner/indexers.json). After Prowlarr and the runner are
ready, apply that configuration with:

```sh
python3 deployments/servarr/runner/setup_indexers.py
```

The script builds new indexers from the schemas exposed by the running
Prowlarr, tests them before saving, and updates only the enabled state,
priority, and explicitly listed field overrides on existing matching entries.
Other settings, including credentials, are preserved and are not stored in the
repository. It does not remove indexers absent from the manifest. Run it again
after changing the manifest; the persistent Prowlarr configuration PVC is not
automatically reconciled by Helm.
