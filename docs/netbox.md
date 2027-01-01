# Optional NetBox stack

Playbook can run alongside a self-hosted [NetBox](https://netboxlabs.com/docs/netbox/)
for network and hardware inventory. Playbook continues to track its own
nodes for provisioning. NetBox is optional, and disabling the integration
does not remove either application's data.

For verified hardware, cabling, modules and device photographs, see
[Curating NetBox inventory](netbox-inventory.md).

What you get when it is enabled:

- **Node Ops → NetBox inventory** looks up the selected node among NetBox
  devices and virtual machines and links straight to them.
- A **`playbook` service account** with read-only inventory access by default.
  The bundled importer uses a separate, named operator identity.
- **Change notifications**: an event rule notifies the *Playbook operators*
  notification group whenever a device, VM, or IP address is created, updated,
  or deleted, including changes Playbook makes.
- **Optional, fill-only inventory sync** (with a named owner): facts
  that nodes report and that Terminal tasks collect flow into NetBox on their
  own, as you. See [Automatic sync](#automatic-sync).
- **Optional Kubernetes integrations:** [link existing devices to a cluster](#optional-kubernetes-cluster-links)
  or [declare IPAM records with the NetBox Operator](#netbox-operator-experimental).
  These jobs are independent of each other and of inventory sync.
- **LDAP or SSO sign-in** for people (NetBox's built-in LDAP backend or
  python-social-auth, for example OIDC through Authentik or Keycloak).

```mermaid
flowchart LR
    subgraph playbook["Playbook portal"]
        NodeOps["Node Ops"]
        Snapshot["netbox-sync/nodes.json<br/>cleaned inventory"]
    end
    subgraph netbox["Optional NetBox stack"]
        NB["NetBox"]
        Sync["netbox-sync<br/>importer"]
        Events["Event rule"]
    end
    People["People"] -->|"LDAP or SSO"| NB
    NodeOps -->|"lookup as playbook<br/>service account"| NB
    Reports["Node reports and<br/>Terminal facts"] --> Snapshot
    Snapshot -->|"read-only mount"| Sync
    Sync -->|"fill-only, as you"| NB
    NB --> Events -->|"device, VM, IP changes"| Ops["Playbook operators<br/>notification group"]
```

## Documenting changes

NetBox's changelog records object edits, and journal entries can explain their
context. They are useful companions to Git, not a replacement for commits or
pull requests: Git remains the record for repository changes, while NetBox
documents the affected infrastructure and inventory.

Only create a NetBox change note when the user explicitly asks for one or
authorizes that workflow. An available NetBox connection, token, or automatic
inventory sync is not permission to write an extra note. When authorized, use
a journal entry on the existing affected object rather than changing inventory
fields just to create a history record. Include the date, what changed and why,
scope, and a commit or pull request reference when available. Mark work as
planned or applied and verified; include validation and rollback notes when
useful. Preserve the intended operator's attribution and existing manual
fields, and keep secrets out of the entry.

If there is no suitable object or the available NetBox access is read-only,
report that the note could not be recorded instead of pretending otherwise.
The rack has a memory; it does not need a fictional asset to pin a sticky note
to.

## What it costs

Measured on this repository's Docker Desktop host (4 CPUs, 2.6 GiB VM):

| Service | Steady state | Limit (`.env` override) |
| --- | --- | --- |
| `netbox` (web, 1 worker) | ~310–360 MiB; first-boot migrations peak ~1.05 GiB | 1280 MiB (`NETBOX_WEB_MEMORY`) |
| `netbox-worker` (background jobs, event rules) | ~180–265 MiB | 384 MiB (`NETBOX_WORKER_MEMORY`) |
| `netbox-postgres` | ~65–120 MiB | 256 MiB (`NETBOX_POSTGRES_MEMORY`) |
| `netbox-valkey` (queue and cache) | ~16–20 MiB | 96 MiB (`NETBOX_VALKEY_MEMORY`) |
| `netbox-sync` (automatic import) | a few MiB idle; ~150–250 MiB for the seconds an import runs | 384 MiB (`NETBOX_SYNC_MEMORY`) |

Budget roughly **600–800 MiB** steady and **1.5 GiB** for the first start. The first
start applies every database migration and took about 17 minutes on this host; later
starts take about a minute. If the web container is starved of memory during
that first migration it does not crash, it just thrashes (a 768 MiB cap stalled
for over 20 minutes), so keep `NETBOX_WEB_MEMORY` at 1280m or more.

NetBox Labs' Kubernetes discovery (Diode and NetBox Assurance) is out of scope:
it needs a much larger host (NetBox Labs lists 16 GB for non-production).

## Optional Kubernetes cluster links

The optional [`netbox_kubernetes_sync.py`](../scripts/netbox_kubernetes_sync.py)
job reads Kubernetes node names and links explicitly mapped nodes to **existing
NetBox devices**. It creates a Kubernetes cluster type and cluster if they do
not exist. It does not create devices, map VMs, discover workloads or addresses,
or write to Kubernetes during synchronization. This job is separate from the
Node Ops importer and is disabled until you set it up.

Existing device fields and ownership are preserved. A device already assigned
to another cluster, an ambiguous cluster name, a mismatched device ID/name, or
a missing conditional-update ETag stops the run before writes. An absent
mapped node or an unmapped Kubernetes node is reported; existing links are
never removed. Device updates use `If-Match` to reject concurrent changes.
NetBox 4.7.8 or later is required. Runs are not atomic across objects: if a
later write fails, earlier changes remain; resolve the error and rerun.
Run only one sync job for a given cluster and avoid concurrent manual cluster
creation: NetBox can allow duplicate cluster names, and lookup and creation are
separate requests.

### Setup

Run on a Linux host with Python 3, `kubectl`, and network access to the
Kubernetes and NetBox APIs. Select the exact Kubernetes node names and existing
NetBox device IDs and names. Do not map a VM as a device or guess at a match.
Confirm that the chosen cluster name is unique in NetBox, including objects
the service account cannot see.

1. Use an administrator kubeconfig only to create a node-list-only identity and
   issue its credential:

   ```sh
   D="$HOME/.config/playbook/netbox-kubernetes"
   install -d -m 700 "$D"
   kubectl apply -f deployments/netbox/kubernetes-reader.yaml
   python3 scripts/netbox_kubernetes_kubeconfig.py --output "$D/kubeconfig"
   kubectl --kubeconfig "$D/kubeconfig" auth can-i list nodes
   kubectl --kubeconfig "$D/kubeconfig" auth can-i get secrets -n kube-system
   ```

   The last two answers should be `yes` and `no`. The helper requires a
   verified HTTPS Kubernetes connection and prints the credential's actual
   expiry. Renew it before expiry by rerunning the helper using an
   administrator kubeconfig; the API server may shorten the requested
   lifetime. The scheduled job never falls back to administrator credentials.

2. In NetBox, create a dedicated active service account with no superuser or
   staff privileges and a write-enabled API token. Grant it these object
   permissions, substituting the chosen cluster name and device IDs:

   | Object type | Actions | Constraint |
   | --- | --- | --- |
   | Cluster type | View, add | `{"slug": "kubernetes"}` |
   | Cluster | View, add | `{"name": "My K3s"}` |
   | Device | View, change | `{"id__in": [11, 12]}` |

   Ensure other user, group, and default permissions do not broaden access.
   Device change permission technically permits changing other fields on
   those devices; the job only sends the `cluster` field. The account appears
   in NetBox's changelog. Store the token in `$D/netbox-token` with mode
   `0600`; do not commit it or put it in a shell command or history.

3. Create `$D/config.json`, mode `0600`, with your values and absolute paths:

   ```json
   {
     "netbox_url": "https://netbox.example.com",
     "token_file": "/home/user/.config/playbook/netbox-kubernetes/netbox-token",
     "kubeconfig": "/home/user/.config/playbook/netbox-kubernetes/kubeconfig",
     "cluster_name": "My K3s",
     "owner_id": 3,
     "nodes": {
       "node-a-12345678": {"id": 11, "name": "node-a"},
       "node-b-12345678": {"id": 12, "name": "node-b"}
     }
   }
   ```

   `owner_id` is the NetBox Owner ID applied to newly created cluster records;
   omit it to create those records without an owner. HTTPS uses the host's
   trusted CA certificates. To allow an unencrypted connection on a trusted
   network only, explicitly set `"allow_http": true`; HTTP exposes the token
   in transit. Update the device permission and mapping together when adding
   nodes. Cluster renames do not migrate existing links.

4. Preview and review every proposed change:

   ```sh
   python3 scripts/netbox_kubernetes_sync.py --config "$D/config.json" --dry-run
   ```

   The preview makes no NetBox writes. It checks the objects visible to the
   service account, but cannot prove that later writes are authorized or that
   state will not change before the apply.

5. After reviewing the preview, install the job and user timer:

   ```sh
   install -d -m 700 "$HOME/.local/lib/playbook/netbox-kubernetes" "$HOME/.config/systemd/user"
   install -m 755 scripts/netbox_kubernetes_sync.py "$HOME/.local/lib/playbook/netbox-kubernetes/sync.py"
   install -m 644 deployments/netbox/playbook-netbox-kubernetes.{service,timer} "$HOME/.config/systemd/user/"
   systemctl --user daemon-reload
   systemctl --user start playbook-netbox-kubernetes.service
   systemctl --user enable --now playbook-netbox-kubernetes.timer
   ```

   The timer runs every 15 minutes. Enable user lingering if the job must run
   when you are logged out. Check `systemctl --user list-timers
   playbook-netbox-kubernetes.timer` and `journalctl --user -u
   playbook-netbox-kubernetes.service`. Reinstall the script after updating
   the checkout.

To stop, run `systemctl --user disable --now
playbook-netbox-kubernetes.timer` and stop any running service. Disable the
dedicated NetBox token and remove the Kubernetes identity if no longer
needed. This does not undo inventory changes: review and remove any unwanted
cluster links or newly created cluster records manually in NetBox.

### NetBox Operator (experimental)

The [community NetBox Operator](https://github.com/netbox-community/netbox-operator)
turns Kubernetes resources into NetBox IPAM records: a `Prefix`, `IpAddress`
or `IpRange` declares a specific value, and a claim (`PrefixClaim`,
`IpAddressClaim`, `IpRangeClaim`) asks NetBox for the next free one in a
parent prefix. It reserves addresses; it does not configure networking or
discover devices, so keep the inventory sync and cluster-link job. Each
object the operator writes belongs to one tenant (**Kubernetes** by default)
and says it is operator-managed in its description and comments. Change
those records through Kubernetes: every reconcile rewrites their value,
description, comments, tenant and custom fields. The operator never sends
owner or tags, so values set in NetBox survive.

The setup guide offers the **NetBox Operator** panel only with Kubernetes
and NetBox lookup enabled. The switch does not install or stop the writer.
The panel needs `get` on the Deployment and `list` across namespaces on the
six IPAM kinds above. It shows claims separately from the records they
produce. **Ready is the last Kubernetes observation, not a fresh NetBox
read.** Scheduled reconciliation is off by default. Check the NetBox ID,
tenant, value and change log independently, especially after a restart.

**Install.** Needs `kubectl` and `helm` for the cluster, and the bundled
NetBox stack (run from the checkout that runs Compose):

1. Check `kubectl config current-context` and the Compose project first.
   Bootstrap creates the **Kubernetes** tenant, the operator's restoration
   custom field and a `netbox-operator`
   account. It can read all prefixes, addresses, ranges, tenants, sites and
   custom fields, but add/change/delete only prefixes, addresses and ranges
   assigned to that tenant. **This is not a restriction to particular CIDRs.**
   Reserve this tenant for the operator. Limit who can submit CRs anywhere
   in the cluster. Kubernetes RBAC for the additional controllers does not
   grant the account NetBox access to VLANs, ASNs or L2VPNs.

   ```sh
   scripts/netbox.sh operator-bootstrap --owner <your NetBox username>
   ```

   As with `import-nodes`, setup runs as that user. The tenant and custom field
   appear in the change log under that name and belong to the Owner of the same
   name. Values already set in NetBox are kept. The tenant's comments state the
   rule above. NetBox does not change-log accounts, permissions or tokens.

   The helper sends a new v2 token to `netbox-operator-auth` (`api_token`),
   not to Helm or the portal. The bundled NetBox 4.7.8 recognizes the `nbt_`
   prefix even with operator 0.3.2's `Token` header. Verify compatibility on
   other versions. Do not use shell tracing. On rerun the helper restarts the
   Deployment and reports token IDs, not values. Verify a fresh successful
   API request **using the new token** and a reconciliation, then revoke
   previous IDs in NetBox. If delivery fails, revoke the undelivered ID.
   Do not leave two active tokens indefinitely.

2. Use an HTTPS hostname that resolves inside the pod and matches the
   certificate. For a tailnet-only instance see [Tailscale cutover](#tailscale-cutover).
   Replace this example with the actual host, without a scheme or `/api`.

   ```sh
   NETBOX_HOST=netbox.example.ts.net
   ```

3. Install the **matching CRDs first**. Chart `1.2.233` only includes six
   older schemas; operator `0.3.2` watches twelve. Review any field conflicts
   rather than forcing ownership. Use the external deployment workflow:

   ```sh
   helm repo add netbox https://netbox-community.github.io/netbox-chart/
   kubectl apply --server-side \
     -k 'https://github.com/netbox-community/netbox-operator/config/crd?ref=v0.3.2'
   kubectl apply -f deployments/netbox-operator/rbac-v0.3.2.yaml
   helm upgrade --install netbox-operator netbox/netbox-operator --version 1.2.233 \
     -n netbox-operator -f deployments/netbox-operator/values.yaml \
     --set-string host="$NETBOX_HOST" --skip-crds --wait
   ```

   Add `--set-string 'nodeSelector.kubernetes\.io/arch=arm64'` (or similar)
   to keep it off busy nodes; it requests 500m CPU and 512 MiB.

4. Declare the cluster's own address plan. [prefixes.yaml](../deployments/netbox-operator/prefixes.yaml)
   records the K3s pod (`10.42.0.0/16`) and service (`10.43.0.0/16`)
   networks. Verify Flannel's `FLANNEL_NETWORK` and `kubectl get servicecidrs`
   first. Check for existing records before declaring either prefix. These
   are **inventory only**: K3s still allocates both networks. Zero utilization
   in NetBox does not mean a network is unused.

   ```sh
   kubectl apply -f deployments/netbox-operator/prefixes.yaml
   kubectl -n netbox-operator wait --for=condition=Ready --timeout=2m \
     prefixes.netbox.dev/k3s-pods prefixes.netbox.dev/k3s-services
   kubectl -n netbox-operator get prefixes.netbox.dev
   ```

   Both should show `READY True`. Match the IDs to the actual NetBox
   prefixes. A direct `Prefix` does not need a claim restoration hash.

5. Record it in NetBox. The operator cannot assign an owner, so its records
   have none; if you use ownership, set it on them in NetBox (reconciles keep
   it, checked with NetBox 4.7.8 and operator 0.3.2). Add a journal entry to
   the cluster record (from the cluster-link job, if any) with the version,
   namespace, tenant, transport and rollback. If NetBox is reached through a
   host-side forward, journal that on the host as well so nobody mistakes it
   for debris. Tokens never go in a journal.

**Using claims.** Create a dedicated parent prefix in NetBox, assigned to
the **Kubernetes** tenant, and claim from it with `tenant: Kubernetes` and
`preserveInNetbox: true`. Do not claim from the tailnet, pod, service, DHCP
or ServiceLB ranges, and do not mix `/32` address claims with prefix claims
in one parent. A claim does not configure a load balancer. K3s ServiceLB
uses node addresses; do not replace a shared ingress just to test a claim.

**Pause or remove.** Scale to zero to pause; verify no replicas remain.
For removal, first review all namespaces and preservation flags. Delete
only the intended claims and declarations **while the controller is running**
so it can clear finalizers. Records without `preserveInNetbox: true` may be
deleted from NetBox. Verify preserved records, then uninstall the release,
remove the supplemental RBAC, revoke its tokens and remove its Secret.
Leave shared CRDs, DNS and unrelated services alone.

#### Tailscale cutover

**Proposed, not automatic.** Prefer the existing HTTPS Tailscale Service
(`svc:netbox`) over a TCP forward to one machine. The old
`http://netbox:8443` bridge depends on that machine's address and grants
to the **host**. WireGuard protects the tailnet hop, but HTTP does not
authenticate NetBox to the pod. A host grant can also admit clients not
included in the service grant. Keep the current route until verification.

1. **Tailnet policy.** Merge just these entries into the existing tag-owner
   map and grants list. Do not replace the policy or add duplicate sections.
   The Kubernetes operator owns the tag; only the dedicated egress proxies
   should carry it. Do not grant all cluster nodes or `tag:k8s` access.

   ```json
   {
     "tagOwners": {"tag:netbox-operator": ["tag:k8s-operator"]},
     "grants": [
       {"src": ["tag:netbox-operator"], "dst": ["svc:netbox"], "ip": ["tcp:443"]}
     ]
   }
   ```

   Validate in the Tailscale policy editor. Check the effective permissions:
   the new identity should reach only NetBox HTTPS, not other services or
   the host forward. Preserve existing human access and service advertisers.
   Restrict who may request proxy tags and create workloads in these namespaces.

2. **Dedicated route.** In the private deployment configuration, adapt
   [the egress example](../deployments/netbox-operator/tailscale-egress.example.yaml)
   to the service's actual MagicDNS name and namespaces. This uses a
   [ProxyGroup and ExternalName Service](https://tailscale.com/docs/kubernetes-operator/egress/access-tailnet-service).
   Set the tag before creation; it is immutable on existing proxy devices.
   Spread replicas across nodes if possible. The proxy translates ports,
   so the ingress policy selects the operator pods, not a fixed backend
   port 443. Confirm the installed proxy labels match the selector, that
   NetworkPolicy is enforced, and that other policies do not widen access.
   Keep this proxy group exclusive to NetBox.

   ```sh
   kubectl -n netbox-operator wait svc/netbox-https \
     --for=condition=TailscaleEgressSvcReady=true --timeout=5m
   kubectl -n tailscale get pods -l tailscale.com/parent-resource=netbox-egress -o wide
   ```

3. **DNS and TLS.** The operator must use the full MagicDNS name, not
   `netbox-https` or a numeric VIP. Reuse the singleton
   [DNSConfig](https://tailscale.com/docs/kubernetes-operator/egress/enable-magicdns-resolution)
   or create it with a pinned nameserver version matching the Tailscale
   operator. Example for Tailscale operator `v1.104.7` if none exists:

   ```yaml
   apiVersion: tailscale.com/v1alpha1
   kind: DNSConfig
   metadata:
     name: ts-dns
   spec:
     nameserver:
       image:
         repo: tailscale/k8s-nameserver
         tag: v1.104.7
   ```

   Read the nameserver address from `kubectl get dnsconfig -o yaml`
   (`status.nameserver.ip`). On K3s, merge the following
   `netbox.server` key into `kube-system/coredns-custom` **data**, replacing
   both placeholders. Leave the managed Corefile and other DNS zones alone.

   ```yaml
   netbox.server: |
     netbox.example.ts.net:53 {
       errors
       cache 30
       forward . <nameserver-cluster-ip>
     }
   ```

   After DNS reload, check from an approved test pod with the operator's
   namespace and labels: the name should resolve to the generated egress
   ClusterIP, not the tailnet VIP. Check TLS without `-k` (set `NETBOX_HOST`
   in the test pod). A 401/403 only proves transport. Verify an unrelated pod
   cannot use the proxy. Do not mount the operator Secret for these tests.

   ```sh
   curl -sS --max-time 10 -o /dev/null -w '%{http_code}\n' "https://$NETBOX_HOST/api/status/"
   ```

4. **Switch and prove.** Save the current Helm revision. In the existing
   release change only `host` to the service FQDN and `https` to `true`;
   keep placement, Secret and other overrides. Check rollout, then trigger
   a reviewed, reversible description change to one operator-owned prefix.
   Verify a new observed generation, the same ID and tenant, and the change
   in NetBox under the operator identity. Restore the description and verify
   again. Check existing ingress and human access. A green pod alone is not
   proof. Two proxies do not make the NetBox backend redundant.

5. **Retire or roll back.** On failure, revert the release to its saved
   revision while the old route is available. Revert only newly added DNS,
   egress and policy entries. On success, confirm no other consumers, then
   remove the legacy `netbox` Service and `netbox-1` EndpointSlice in
   `netbox-operator` and run `tailscale serve --tcp=8443 off` on the host.
   Keep `svc:netbox` on 443; never reset all Serve rules. Verify once more
   with the old route gone. Rotate the old write token separately, after
   transport is stable.

### Other discovery options

[NetBox Herald](https://github.com/fabiomatavelli/netbox-herald)
discovers cluster state, but its documented NetBox compatibility ends at 4.6,
it manages its own objects rather than adopting existing devices, and disabling
a resource deletes managed objects by default. Before replacing this bridge
with any operator, verify version support, existing-device matching, field
ownership, disable and deletion behavior, and migration. Do not run competing
writers against the same fields.

## Enable

1. Generate local secrets. They land in `.local/netbox/` (gitignored, mode
   `0600`); existing files are never overwritten. This also creates `.local/netbox/portal/`, the
   token directory the portal mounts, so run it before the first `up`.

   ```sh
   scripts/netbox.sh init
   ```

2. Add the overlay to `COMPOSE_FILE` in `.env`, keeping any overlays you
   already use:

   ```sh
   COMPOSE_FILE=compose.yaml:compose.kubernetes.yaml:compose.netbox.yaml
   ```

3. Start NetBox and wait for it to become healthy. The first start migrates
   the database (about 17 minutes on this host); the portal keeps running and
   stays usable the whole time.

   ```sh
   docker compose up -d --wait --wait-timeout 1800 netbox netbox-worker
   ```

4. Create your own administrator:

   ```sh
   docker compose exec netbox /opt/netbox/netbox/manage.py createsuperuser
   ```

5. Create the Playbook service account, its permission, the notification rule,
   and an API token. The token goes into `.local/netbox/portal/api-token`, which
   the portal reads on each lookup; if the running portal cannot see the new
   file, the helper recreates it:

   ```sh
   scripts/netbox.sh bootstrap
   ```

6. Add yourself to the **Playbook operators** notification group (NetBox
   **Admin → Notification Groups**) if you want change notifications.

Open NetBox at `NETBOX_PUBLIC_URL` (below). Node Ops now shows **Look up
selected node** under **NetBox inventory**; until step 5 it says *Not
configured*.

The portal talks to NetBox over the private Compose network
(`http://netbox:8080`, allowed by `NETBOX_ALLOW_HTTP=true`) and builds browser
links from `NETBOX_PUBLIC_URL`. Playbook does not depend on NetBox to start: if
NetBox is down, only the lookup reports that it cannot reach it. A
`NETBOX_API_TOKEN` set in `.env` overrides the bootstrapped token file.

The bundled NetBox image includes **Topology Views** 5.0.3 (Plugins → Topology),
**NetBox Inventory** 2.7.2 for hardware asset tracking, **NetBox Labels**
0.5.2 for single and bulk label printing, and **NetBox Device View** 0.8.0 for
device port diagrams, all pinned for NetBox 4.7.8.
Topology Views displays connections modeled with cables in NetBox. Its static images,
JavaScript and styles are included in the image. In Topology's individual
options, enable **Show Cables** and select **Device Name** under node labels
to make the connections and device names visible.

### Device port diagrams

[NetBox Device View](https://github.com/peterbaumert/netbox-device-view) adds
a **Device View** tab to device detail pages. To populate it, add an SVG YAML
layout under **Plugins → Device Views** for the device type, using that type's
port keys. All devices of the type share the layout, while port and cable
states come from each device. Installing the plugin does not create layouts.
Use the [Raspberry Pi interface layout](../deployments/netbox/device-views/raspberry-pi-interfaces.yaml)
for each Raspberry Pi device type; it shows the onboard `eth0` and `wlan0`
interfaces. For the Shorty rack's GeeekPi patch panel, use the
[12-port CAT6 layout](../deployments/netbox/device-views/geeekpi-12-port-cat6.yaml).

### Hardware inventory

[NetBox Inventory](https://github.com/ArnesSI/netbox-inventory) adds an
**Inventory** menu for assets, purchases, storage locations and audits.
Assets are separate from NetBox devices and inventory items: installing the
plugin does not create, import or link any. Create assets after reviewing
their identities and link them to the matching hardware when known. Linking
or unlinking an asset may change its status.

Copying asset serial numbers and asset tags onto linked hardware is turned
off in `deployments/netbox/plugins.py`, so linking an asset never overwrites
identifiers already on the device. Enable it only after reviewing the
plugin's documented overwrite and unlink behavior.

### Labels

The [NetBox Labels](https://github.com/N34AY/netbox-labels) plugin prints from
supported object pages and, with the list-page **Bulk print labels** button,
onto sheets or supported label printers. It includes a visual template editor.
Its QR and printer libraries run locally. Direct USB or Bluetooth printing
needs a compatible printer and a Chromium-based browser; browser printing uses
the printer of the computer running the browser. Template authors can supply
HTML and JavaScript, so grant template editing only to trusted administrators.
The print buttons do not cover Inventory assets yet; device, cable, module and
inventory item labels work.

Add Playbook's two templates once, as your NetBox user (existing templates with
the same slug are left alone, so designer edits win):

```sh
scripts/netbox.sh label-templates --owner <your NetBox username>
```

- **Asset label (50 x 25 mm)**, for every object type: a QR link to the
  record, the name, the asset tag (or the object type and record ID when there
  is none; it never assigns tags), the serial, and `INV #` with the linked
  Inventory asset's record ID.
- **Niimbot D110 Label (40x12mm)**, for devices, cables, modules and inventory
  items: a QR link, the object type, the name (the model for modules, with
  `INV #` telling identical units apart) and the linked `INV #`. Names are
  1.5 mm high to fit; very small text may be hard to read on some stock.

`INV #` is a record ID, not an asset tag, and stays blank for unlinked objects.
Scanning a QR code opens the record, so the phone needs to reach
`NETBOX_PUBLIC_URL` and sign in. Test the printer, label stock, scaling and QR
readability with one label before printing in bulk.

### Where NetBox listens

NetBox follows the portal's exposure. It binds to `CALLBACK_ADMIN_BIND`
(default `127.0.0.1`) on port `8000`, and derives its browser URL and allowed
host names from that address. With `CALLBACK_ADMIN_BIND=100.64.0.10` it is
reachable at `http://100.64.0.10:8000/` from the tailnet with no extra
settings. Override any piece in `.env`:

```sh
NETBOX_BIND=127.0.0.1                     # listen somewhere other than the portal
NETBOX_PORT=8000
NETBOX_PUBLIC_URL=https://netbox.example.ts.net   # e.g. behind tailscale serve
NETBOX_ALLOWED_HOSTS=netbox localhost netbox.example.ts.net
```

If the portal binds `0.0.0.0`, set `NETBOX_BIND`, `NETBOX_PUBLIC_URL`, and
`NETBOX_ALLOWED_HOSTS` explicitly; `0.0.0.0` is not a usable browser address,
and NetBox rejects requests for host names it was not told about. Keep it off
the LAN and never port-forward it.

### Running from a separate deploy checkout

When the Compose files come from a different checkout than the one holding
`.env` and `.local/`, pass the project directory and absolute file paths
to both Compose and the helper.
Compose resolves `.local/...` and build contexts against the project
directory, so build the portal and `netbox-sync` images in the deploy
checkout first:

```sh
D="$HOME/Playbook-deploy" P="$HOME/Playbook"
export COMPOSE_FILE=$D/compose.yaml:$D/compose.kubernetes.yaml:$D/compose.netbox.yaml
export PLAYBOOK_PROJECT_DIR=$P
export NETBOX_BUILD_CONTEXT=$D
(cd "$D" && docker compose -f compose.yaml build callback-site)
docker build -f "$D/deployments/netbox/sync.Dockerfile" -t playbook-netbox-sync "$D"
docker compose --project-directory "$P" build netbox netbox-worker
"$D/scripts/netbox.sh" init
docker compose --project-directory "$P" up -d --no-build --wait --wait-timeout 1800
docker compose --project-directory "$P" exec netbox /opt/netbox/netbox/manage.py createsuperuser
"$D/scripts/netbox.sh" bootstrap
```

Keep that `COMPOSE_FILE` for later portal redeploys too, or the next `up`
without the overlay will remove NetBox's containers (its volumes stay).

> [!WARNING]
> Never run `docker compose --project-directory "$P" up --build` here. The
> build context `.` resolves to the project directory, so it builds the portal
> from whatever that checkout holds (an older branch, uncommitted edits) and
> silently deploys it instead of `main`. Always build in the deploy checkout
> and start with `--no-build`.

To redeploy the portal after a pull request merges, with the same exports:

```sh
git -C "$D" fetch origin && git -C "$D" checkout --detach origin/main
(cd "$D" && docker compose -f compose.yaml build callback-site)
docker build -f "$D/deployments/netbox/sync.Dockerfile" -t playbook-netbox-sync "$D"
docker compose --project-directory "$P" up -d --no-build --wait callback-site netbox-sync
docker compose --project-directory "$P" exec callback-site \
  ls /app/callback_site/services   # spot-check that new modules are present
```

The `netbox-sync` image carries the importer, so rebuild it whenever
`scripts/netbox_import_nodes.py` changes; rebuilding it every time is cheap.
Only the portal and `netbox-sync` are recreated; NetBox keeps running. Portal data
lives in the `callback-site-data` volume and survives the rebuild.

To rehearse next to a live portal, use another `COMPOSE_PROJECT_NAME`, other
`CALLBACK_PORT`/`CALLBACK_ADMIN_PORT` values, and an extra override file that
renames the portal's data volume. `compose.yaml` pins it to
`playbook_callback-site-data`, so without that both portals share live state:

```yaml
volumes:
  callback-site-data:
    name: playbook-rehearsal_callback-site-data
```

### Upgrades

The bundled web/worker image is built from `NETBOX_BASE_IMAGE` (default
`netboxcommunity/netbox:v4.7.8-5.1.2`) with plugin versions pinned in
`deployments/netbox/topology.Dockerfile`; update those together to versions
compatible with the NetBox release. `netbox-sync` uses the same base image
to match the database schema. To upgrade, take a backup (below), build `netbox`,
`netbox-worker` and `netbox-sync` from the deploy checkout as above, then recreate
them with `docker compose up -d --no-build --wait netbox netbox-worker netbox-sync` from the project
directory with the NetBox overlay in `COMPOSE_FILE`.
NetBox applies migrations on start. Follow NetBox's release notes and do not
skip major versions.
The Inventory, Labels, and Device View plugins add their own tables. Back up
before adding or upgrading plugins: going back to an older image disables a
plugin but leaves its tables behind. Images built before the Labels plugin
carried `netbox-qrcode` as `playbook-netbox-topology`; build `netbox` and
`netbox-worker` once to switch to `playbook-netbox-inventory`.

## Disable or remove

- **Pause:** `docker compose stop netbox-sync netbox netbox-worker netbox-postgres netbox-valkey`.
- **Stop automatic imports only:** turn off inventory sync in the setup guide. To
  disable the worker at the deployment level, clear `NETBOX_SYNC_OWNER` and
  recreate the services (see [Automatic sync](#automatic-sync)).
- **Disable:** remove `compose.netbox.yaml` from `COMPOSE_FILE` and run
  `docker compose up -d --remove-orphans`. NetBox's volumes are kept, so
  re-enabling later brings your data back.
- **Delete data:** with the overlay still enabled, run
  `docker compose rm -sf netbox-sync netbox netbox-worker netbox-postgres netbox-valkey`,
  then remove the volumes listed by `docker volume ls | grep netbox`. This is
  irreversible; back up first (below).

## Use an existing NetBox instead

Leave `compose.netbox.yaml` out and set `NETBOX_URL` (HTTPS) and
`NETBOX_API_TOKEN` in `.env`, as described in
[Node Ops: NetBox inventory](../callback_site/README.md#node-ops-netbox-inventory).
Create the token for a dedicated user with the permissions described next.

## The Playbook service account

`scripts/netbox.sh bootstrap` is safe to rerun. Each run:

- ensures a `playbook` user exists, active, non-superuser, with no usable
  password (it can only authenticate by token);
- sets the **Playbook inventory** object permission for that user on devices,
  VMs, sites, locations, racks, rack reservations, roles, types, manufacturers, platforms,
  interfaces, MAC and IP addresses, prefixes, VLANs, services, clusters, tags,
  and tenants;
- revokes the previous Playbook token and writes a new one into
  `.local/netbox/portal/api-token`, then checks that the running portal sees
  it (recreating the portal if not).

By default the permission and token are **view-only**. When Playbook starts
pushing changes into NetBox, rerun with:

```sh
scripts/netbox.sh bootstrap --write
```

That grants `add` and `change` and enables writes on the token. Delete is
deliberately not granted: retiring an object should be a human decision in
NetBox. Running `bootstrap` again without `--write` takes write access away.
To broaden or narrow scope, edit the permission in NetBox under
**Admin → Permissions**; the next `bootstrap` run resets it to the list above.

## Notifications and subscriptions

NetBox notifies people in two ways, and both work here:

- **Subscriptions:** anyone can open an object and choose **Subscribe**, and
  then gets a notification whenever that object changes.
- **Event rules:** `bootstrap` creates **Playbook inventory changes**, which
  sends a notification to the **Playbook operators** group for every create,
  update, or delete of a device, VM, or IP address. Add people, or an
  LDAP-mirrored group, to that group under **Admin → Notification Groups**.
  The group starts empty, so nobody is notified until you add someone.

Notifications appear under the bell icon in NetBox. The same event rule can
also call a webhook or run a script, for example to post to chat or to call
back into Playbook later.

## LDAP and SSO

Copy [deployments/netbox/auth.env.example](../deployments/netbox/auth.env.example)
to `.local/netbox/auth.env`, keep one of its two blocks, fill it in, and
recreate NetBox:

```sh
install -m 600 deployments/netbox/auth.env.example .local/netbox/auth.env
"${EDITOR:-vi}" .local/netbox/auth.env
docker compose up -d netbox netbox-worker
```

- **LDAP:** NetBox binds as `AUTH_LDAP_BIND_DN`, finds the user under
  `AUTH_LDAP_USER_SEARCH_BASEDN`, then checks their password. Membership of
  `AUTH_LDAP_REQUIRE_GROUP_DN` is required to sign in; the admin DN grants staff
  and superuser. With `AUTH_LDAP_MIRROR_GROUPS=true`, LDAP groups become NetBox
  groups, which you can grant object permissions or add to notification groups.
  Prefer `ldaps://`, or set `AUTH_LDAP_START_TLS=true` with `ldap://`.
- **OIDC:** register NetBox with your identity provider using the callback URL
  `<NETBOX_PUBLIC_URL>/oauth/complete/oidc/`, then fill in the OIDC block.
  python-social-auth also supports GitHub, GitLab, Google, Entra ID, Okta, and
  Keycloak; see NetBox's
  [authentication docs](https://netboxlabs.com/docs/netbox/features/authentication-permissions/).

Local NetBox accounts, including the administrator you created, keep working.
Playbook's own portal login is separate and unchanged.

## Backups

NetBox's data lives in the Compose project's `netbox-postgres` and
`netbox-media` volumes. A database dump is enough for most restores:

```sh
docker compose exec -T netbox-postgres pg_dump -U netbox -Fc netbox > netbox-$(date +%F).dump
```

Keep `.local/netbox/netbox.env` with the dump: its `API_TOKEN_PEPPER_1` is
needed for existing API tokens to keep working after a restore.

## Speaking NetBox

This is how Playbook describes its inventory in NetBox:

| Playbook | NetBox |
| --- | --- |
| Node (Pi, x64 host) | Device (`dcim.device`); a VM is a Virtual Machine |
| Board (`pi5`, `pi4`, `x64`, ...) | Device type, with a manufacturer |
| Node purpose (K3s server, agent, toolkit) | Device role |
| Rack / location | Site, location, rack |
| Node address, tailnet IP | IP address; the main one is the device's primary IP |
| Network interface, MAC | Interface, MAC address |
| OS image | Platform |
| K3s cluster | Cluster (`virtualization.cluster`) |
| Labels and module flags | Tags |
| Ad hoc notes | Journal entries |

## Migrating in over time

Nothing has to move at once. Playbook keeps its own inventory, and NetBox only
adds to it until you decide otherwise.

1. **Run alongside (read-only).** Enable the stack and bootstrap without
   `--write`. Playbook behaves as before; Node Ops gains the lookup.
2. **Model the basics in NetBox.** Create a site, the manufacturers and device
   types for your boards, and roles for node purposes, following the table
   above.
3. **Add nodes as you touch them.** Use the node's Playbook name as the NetBox
   device name; the lookup matches names exactly (ignoring case), and that is
   how the two are tied together. One node at a time through the UI is fine.
   For a batch, use **Devices → Import** with CSV:

   ```csv
   name,role,manufacturer,device_type,site,status
   pi5-01,Rack node,Raspberry Pi,Pi 5,Lab,active
   pi5-02,Rack node,Raspberry Pi,Pi 5,Lab,active
   ```

   Then add primary IPs, interfaces, and tags. Node Ops confirms each node as
   it lands. To seed everything Node Ops already knows in one go, use
   [`import-nodes`](#importing-playbook-nodes).
4. **Opt in to continuous import if wanted.** Keep the lookup credential
   read-only and use the [bundled automatic importer](#automatic-sync) for
   inventory and the Playbook-managed applied configuration.

Each step can be reversed: disabling the overlay returns Playbook to exactly
how it runs today, and NetBox's data stays in its volumes.

## Importing Playbook nodes

`import-nodes` copies what Node Ops knows about each node into NetBox: device,
type, role, platform, rack, interfaces, MAC and IP addresses, and the primary
IPv4. Preview it first; a dry run rolls everything back:

```bash
scripts/netbox.sh import-nodes --owner <your NetBox username> --dry-run
scripts/netbox.sh import-nodes --owner <your NetBox username>
```

- **Raspberry Pi ports by default.** Pi 3B+, Pi 4, and Pi 5 devices get
  templates and actual NetBox components for their known USB, display, power,
  GPIO, camera/display, storage, and board-specific expansion connectors.
  Onboard Ethernet and Wi-Fi interfaces are also created when missing, including
  for a reported Pi with no interface data. The installed P33 HAT's M.2 socket
  is listed when that HAT is recorded as an inventory item. Planned,
  not-yet-reported nodes wait until they are active so their generated
  components are not mistaken for manual edits. Existing port names and
  settings are preserved. The automatic sync uses the same board profile even
  before the portal image is rebuilt.
- **Yours, not Playbook's.** The import runs as `--owner`. The changelog
  shows that user, and every object is assigned to the Owner of the same
  name. The `playbook` service account is not used, so read-only bootstrap is
  enough.
- **Cleaned first.** The Node Ops export is cleaned before import, and every
  decision is printed so you can review it:
  - Model and OS names are normalized.
  - Missing MACs are derived from EUI-64 IPv6 addresses.
  - Names that report the same hardware collapse to the newest one.
  - Tailscale addresses and online status come from `tailscale status` on
    the host.
  - The primary IP is only ever an address actually seen on the node.
  - Tailscale addresses are host addresses, as on `tailscale0` (/32 and
    /128). The tailnet's ranges, 100.64.0.0/10 and fd7a:115c:a1e0::/48, are
    recorded as prefixes. A node known only by address takes the mask of a
    network seen on another node.
  - Tailnet addresses get their MagicDNS name: from `tailscale status`, or,
    where that is unavailable (the portal's automatic sync), from a lookup of
    the node name in the tailnet set in Settings. The node name may also be
    tried without its leading site segments. A name counts only if it
    resolves to that node's own tailnet address.

  The result is kept in `.local/netbox/nodes.json`, which is gitignored.
- **Fill-only.** Existing objects are matched by name, including
  manufacturers, device types, roles and platforms you created by hand under
  a different slug. Only missing objects
  are created and only empty fields are filled, so edits made in NetBox win,
  and rerunning reports `0 created, 0 filled in`. An IP address that already
  exists elsewhere is left alone and reported. An existing device keeps its
  type, role, platform and rack, so nothing new is created just to look
  them up. The one exception is the import's own `Unknown` device type
  (from a node with no model yet, such as a planned device), which counts
  as empty and is replaced once the model is known.
- **Unambiguous names only.** A device name is matched case-insensitively.
  Multiple matching devices or a matching virtual machine are reported and
  skipped rather than updating or creating a potentially wrong device.
- **Labeled addresses.** Every IP address on an imported device gets a
  description naming its device and interface, such as `node-a eth0`, with
  `(Tailscale)` on tailnet addresses, plus a MagicDNS name when one was
  found. This also covers addresses entered by hand or by earlier imports.
  Fill-only applies: an existing description or DNS name is kept.
- **Hand-modeled ports win.** An interface whose address is already on
  another port of the device is that port under your name: a router's
  `eth1` fills the MAC of your `wan` port instead of adding `eth1`. A port
  with no address that shares its MAC with an addressed bridge (a switch
  port behind `br-lan`) is skipped.
- **Placement.** New nodes go into your only site, or `Home` when there is
  none (`--site NAME` to choose).
  A node goes into the NetBox rack named like its Playbook rack (Settings >
  Racks), created 19 inches wide unless you pass `--rack-width 10`; name the
  Playbook rack exactly as the NetBox rack to reuse it (see [Racks](racks.md)).
  A device is only placed in a rack when it is first created, so you can move
  or unrack it in NetBox.

Imported devices are tagged `Playbook`. The import adds to NetBox only;
Playbook's own inventory is unchanged.

For reported Network Toolkit nodes, the importer also records the profile's
default SSH service (TCP 22) and its loopback-only authenticated nginx proxy
(TCP 7681) and ttyd terminal (TCP 7682). These describe expected configuration,
not observed runtime state; SSH ports can be customized. Public Funnel HTTPS
(TCP 443) is optional and is not assumed to be enabled. Planned devices get
no services until reported. Existing NetBox service settings are preserved.

### Planned devices

A node exists in NetBox from the moment its card is written, before it has
booted:

```mermaid
stateDiagram-v2
    [*] --> Planned: card or USB written
    Planned --> Active: first callback or report
    Planned --> Offline: tailnet knows it, offline
    Planned --> [*]: hostname archived, untouched in NetBox
```

- **Flashing records it.** Every successful flash (local, remote SD flasher,
  or UEFI flash helper) records the hostname and profile in
  `planned_nodes.json` in the app data directory. A failed flash records
  nothing. The next export adds it with `"planned": true`, its Playbook rack,
  and the Node Ops group its profile would give it.
- **NetBox shows it as planned.** The device is created with status
  **Planned**, in its rack (without a position, so you choose the units), and
  the comment `Planned in Playbook: flashed <date>, not reported yet.`
- **The first report promotes it.** Once the node appears in Node Ops, it
  leaves the planned list for good and is exported like any other node. The
  import changes a still-planned device to active (or offline, from
  `tailscale status`) and removes the comment if it is unchanged. Other
  statuses are never touched. Re-flashing a hostname Node Ops already lists
  does not make it planned again.
- **Abandoned plans are pruned.** Archiving the hostname (Settings >
  Archived Nodes) drops it from the export. The automatic sync then deletes
  its NetBox device, but only while it is still **Planned**, tagged
  `Playbook`, carries the Playbook comment, has no rack position or
  interfaces, and has not been edited since it was created. Anything else is
  kept and reported, so work you did in NetBox is never deleted. Pruning runs
  only in the automatic sync (`PRUNE_PLANNED=1`, set by
  `deployments/netbox/sync.sh`) and never for an empty snapshot; manual
  `import-nodes` never deletes.

### Facts collected from Terminal

Node reports go stale (a node that switched from Ethernet to Wi-Fi still lists
the old interface), and some never had what NetBox asks for. Terminal tasks
fill the gaps as you use them. When one of these tasks completes, its output is
parsed and the facts are stored for the node, field by field, with the time each
was seen. They are kept in `terminal_facts.json` in the app data directory:

| Terminal task | Facts | NetBox field |
| --- | --- | --- |
| Remote inventory | model | device type |
| Remote inventory | vendor | manufacturer |
| Remote inventory | serial | serial number |
| Remote inventory | OS (`PRETTY_NAME`) | platform |
| Remote inventory, Identity | architecture | device description |
| Remote inventory | memory (`MemTotal`) | device description |
| Remote inventory, Block devices | NVMe model and size | device description |
| Remote inventory, Service baseline | interfaces, MACs, IPs | interfaces, MAC and IP addresses |

Hostname, kernel and the full disk list are also stored and shown in Node Ops,
but they are not exported. The hostname is only used to choose the node.

- **Which node.** The facts go to the node whose name the machine reports,
  otherwise to the node you targeted by name, otherwise to the only node with
  that address in Node Ops, otherwise to the only node that earlier reported
  it on an interface (so a tailnet IP works once Remote inventory has run).
  A host that matches no node, or more than one, stores nothing.
- **What is skipped.** Loopback, Kubernetes, CNI, Docker and veth interfaces,
  link-local and temporary (privacy) IPv6 addresses, which rotate daily,
  iSCSI volumes, and placeholder serials such as
  `Default string` are skipped. The K3s join token is redacted before the
  output reaches the browser and is never stored.
- **Where to see them.** Node Ops > NetBox inventory > **Collected for
  NetBox** shows what is stored for the selected node. The Terminal job status
  shows which node the facts were saved to.
- **How they reach NetBox.** The export uses a fact when the node report
  lacks that field or when the fact is newer than the report. Older facts
  only fill blanks, such as missing MACs. With [automatic sync](#automatic-sync)
  on, a completed task queues a sync and the Terminal job status says
  *queued for NetBox*; otherwise rerun `import-nodes`. Values already set in
  NetBox are never overwritten.

### Automatic sync

Inventory writes are optional and supported by the bundled NetBox stack. For
an existing external NetBox, the portal supports read-only lookup. Two parts
share the bundled sync work:

```mermaid
flowchart LR
    Reports["Node reports and<br/>hardware callbacks"] --> Portal
    Terminal["Terminal inventory tasks"] -->|"facts, then sync<br/>about 5 s later"| Portal
    Portal["Portal<br/>export and clean"] -->|"only when changed;<br/>start and every 600 s"| File["netbox-sync/nodes.json"]
    File -->|"checked every 30 s"| Sync["netbox-sync"]
    Sync -->|"import as<br/>NETBOX_SYNC_OWNER"| NB["NetBox"]
```

- **The portal publishes.** With inventory sync enabled, the portal writes the
  same cleaned inventory that `import-nodes` builds to `netbox-sync/nodes.json`
  in its data volume. It does this on start, every `NETBOX_SYNC_INTERVAL`
  seconds (default 600, minimum 60), and shortly after enabling sync, a successful
  flash, an Apply result, or a Terminal task that saves facts. The file is only rewritten when its content changes, and
  the portal never writes to NetBox itself.
- **`netbox-sync` imports.** This small service runs the NetBox image with
  the importer added (`deployments/netbox/sync.Dockerfile`). It mounts the snapshot
  and integration-choice directories read-only, checks every 30 seconds, and imports each new
  version as `NETBOX_SYNC_OWNER`. Inventory is fill-only; Playbook-managed
  configuration is updated separately. It sleeps while the owner is unset.

Set the import identity in `.env`, then recreate both services:

```sh
NETBOX_SYNC_OWNER=<your NetBox username>
# NETBOX_SYNC_DRY_RUN=1    # optional: import and roll back, to watch first
# NETBOX_SYNC_SITE=Lab     # optional: place new devices in this site
# NETBOX_SYNC_RACK_WIDTH=10 # optional: width for newly created racks (default 19)
```

```sh
docker compose up -d callback-site netbox-sync
docker compose logs -f netbox-sync
```

In the welcome guide (or **Settings > Setup guide & integrations**), enable
NetBox lookup and automatic inventory sync, then save. Environment settings
are the defaults on installations that have never saved choices; setting
`NETBOX_SYNC_OWNER` on such an installation is itself an opt-in. The lookup
token remains read-only. Rebuild both the portal and `netbox-sync` when
upgrading from a version that did not have these controls.

Each import logs a line such as
`IMPORT done as <user>: 0 created, 2 filled in, 0 promoted from planned, 0 planned removed`,
followed by any notes. Node
Ops > NetBox inventory > **Collected for NetBox** shows whether sync is on,
who it imports as, and when the last snapshot was published.

- **Same rules as the manual import.** Ownership, fill-only, hand-modeled
  ports and placement all work as described above. Applied configuration is
  updated separately in Playbook's own context section (below). The import runs as you, so
  the changelog and notifications show you, and the `playbook` service
  account still needs no write permission.
- **Failures.** A failed import is logged with its last lines and retried
  after 15 minutes, or sooner when a newer snapshot arrives. Playbook keeps
  working either way.
- **Tailscale data.** The portal container has no Tailscale CLI, so automatic
  snapshots keep the Tailscale addresses that nodes report, drop a
  `tailscale0` that has no address (the node never joined), and mark every
  node active except [planned](#planned-devices) ones. Those addresses are stable for a node's registration. Run
  `import-nodes` from the host when you want `tailscale status` to correct
  them; both write the same way.
- **Pause or disable writes.** Uncheck automatic sync in the setup guide and
  save. This stops publishing and prevents new automatic imports; an import
  already running can finish. Existing NetBox records are not undone, and
  lookup and manual `import-nodes` continue to work. Clearing
  `NETBOX_SYNC_OWNER` and recreating the services disables the importer at the
  deployment level. The Kubernetes-to-NetBox timer is a separately configured
  integration and is not controlled by this switch.

### Applied node configuration

When automatic sync is enabled, successful Node Ops **Apply** runs also queue
the applied module settings for the matching NetBox device's **Local Config
Context**, under `playbook_applied`. Playbook owns only that section; other
local context is left alone. If that section already exists without Playbook's
ownership marker, sync leaves it unchanged and reports an error instead.

The context records the module and time of the successful Ansible run, plus a
conservative selection of validated, non-secret inputs. Passwords, keys,
tokens, arbitrary configuration blobs and most free-form fields are excluded.
This is a record of what Playbook sent, not a complete or independently verified
live configuration. Checks, plans and failed applies are not recorded. Recent
successful apply results still retained by Node Ops are included; older results
that have been replaced cannot be reconstructed.

Each successful module is saved separately, even if a later module fails.
Updates are published and retried using the same snapshot worker described
above. A failure to save the record is shown in the provisioning output;
NetBox validation or ownership conflicts appear in `netbox-sync` logs and are
retried. Removing a module in Playbook does not delete its last recorded
configuration from NetBox.
