# Servarr deployment

The [upstream overlay](upstream/) renders the public
[Kubito Servarr chart](https://github.com/kubitodev/helm/tree/main/charts/servarr)
at chart version 1.5.2. Its rendered resources were verified against the
previous 1.3.0 deployment. The chart is fetched
from `https://charts.kubito.dev` by Helm; its downloaded cache is not committed.
The overlay defines all ten workloads, eight Tailscale ingresses, and ten
Longhorn PVCs; no existing PVCs are required. Local patches add qBittorrent's
Tailscale sidecar and VPN guard; Seerr keeps its non-root security context.
The Tailscale auth Secret payload remains separately managed. App config PVCs
request 800Mi; Jellyfin's config PVC requests 2Gi and shared media PVC requests
64Gi.
Radarr and Lidarr use `/ping` liveness checks; Cleanuparr uses a TCP liveness
check. Liveness failures restart containers; readiness failures alone do not.

The original Kustomize source was not found. If it is recovered, reconcile it
with this overlay before using it: another apply could overwrite these patches.
The project in this directory remains a qBittorrent-only fallback reconstructed
from the previous live Deployment.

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

## Dashboard deployment

In Kubernetes > Helm, import **Servarr (media suite)** and select **Load
existing Kubby preset**. Save, preview, and use **Compare live (kubectl)** to
review the differences before confirming deployment. The preset uses
`kubectl apply` without pruning, existing PVCs, and the VPN. It does not create
a Helm release or take ownership of existing resources; the dashboard refuses
to apply Helm-owned resources, PVCs or Secrets. This overlay renders ten PVCs,
so use its Kustomize/Helm deployment path; using the preset requires
pre-creating all claims and configuring `existingClaim` values. Never switch
deployment methods without planning ownership and backing up data. Deployment
submission does not wait for
rollouts: check all workloads and VPN egress afterward.

For new installations, Helm install/upgrade is available and the VPN is off by
default. Enabling it requires a separately created Secret, an exit node and
correct network settings. Turning it off can expose qBittorrent's direct
traffic; the dashboard asks for a separate confirmation. The firewall blocks
the configured unprivileged LinuxServer PUID, not arbitrary privileged or root
processes, and cluster DNS upstream may bypass the VPN.

Kubby dashboard configurations are managed separately from this repository and
may contain older chart snapshots. Review and refresh them independently before
deploying. Verify storage, ingress, security, egress and the complete diff.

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
Refresh the runner's setup ConfigMap after changing the script. Reconcile this
runner overlay with the separately managed live runner before applying it:
their architecture and setup scripts may differ. Existing qBittorrent
settings remain on its config PVC.

## Application connections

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
not automatically run by the deployment. Indexer accounts and Seerr's
first-run administrator are separate prerequisites and are not configured by
this command.
