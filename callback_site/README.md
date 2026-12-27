# Callback Site Operator Portal

### The cockpit: flash it, boot it, hear from it, shape it.

[Project home](../README.md) · [SOHO rack vision](../docs/soho-rack-vision.md) ·

Callback Site is the control plane for the rack workflow: cloud-init bootstrap, SD-card flashing, callback tracking, image catalog management, post-boot node provisioning, and the shared monitoring views that tie those steps together.

### Shared interface styles

Styles are authored in `styles/` using Dart Sass modules, not edited in the
generated `static/*.css` files:

- `styles/*.scss`: small entrypoints, one per static stylesheet, including the
  shared node connection-route dialog.
- `styles/shared/`: design tokens, shell/navigation, typography, controls,
  layouts, tables, logs, status, disclosures and responsive/accessibility rules.
- `styles/pages/<feature>/`: feature-owned modules (for example, Imager
  options, SSH keys, flashing and callbacks; Settings activity; Node Ops editor, live
  actions, access picker and operations).
- `styles/abstracts/`: the design hierarchy. Nothing here emits CSS until it is
  used, and none of it changes selector specificity. Use `@use`, not legacy
  `@import` or selector-expanding `@extend`.
  - `_palette.scss`: the single source of colors. Brand names (`$ink`, `$accent`,
    `$navy`…), surfaces, terminal colors and Tailwind-style scales (`$slate-700`,
    `$green-300`…). Pages write `palette.$name` (or `rgba(palette.$name, 0.12)`),
    never a raw hex.
  - `_tokens.scss`: the `$states` map (success/error/warning → background, ink,
    border) built from the palette, plus radius tokens (`$radius-tag` 6px,
    `-chip` 8px, `-control` 10px, `-card` 12px, `-panel` 16px, `-pill`, `-round`).
  - `_mixins.scss`: declaration-only helpers: `action-row`, `auto-grid`,
    `state($name, $border: false)`, `state-border($name)`, `outlined($radius)`
    (1px `--line` border + radius), `inline-center($gap)` and `eyebrow()`.
- `styles/shared/_tokens.scss` turns the palette and tokens into the `:root`
  custom properties (`--ink`, `--line`, `--radius`…) used at runtime.

Every page still loads `static/common.css` after its feature stylesheet. It owns the
palette, typography, sidebar, content width, cards, controls, tables, disclosure
panels, log surfaces, focus indicators and responsive shell. Feature stylesheets
retain only their specialized layouts and state indicators; declarations already
owned by shared rules have been removed. Keep this load order: shared control and
responsive policies intentionally take precedence over feature decoration.
Navigation is rendered from `templates/_sidebar.html`
so labels, active-page states and mobile navigation stay consistent. The compact
sidebar header has an icon-only toggle with state-specific accessible labels.
Decorated cards such as `.panel.acl-hero` use scoped selectors so their contrast
survives the later shared `.panel` background rule. Phone layouts
use a two-column navigation grid, fit controls to available width and preserve
local scrolling for wide tables. Reduced-motion preferences disable decoration
and transition animations without changing operational state.

Build from the repository root (Python 3.10+):

```bash
.venv/bin/python -m pip install -r callback_site/requirements-styles.txt
.venv/bin/python callback_site/build_styles.py
.venv/bin/python callback_site/build_styles.py --check
```

The pinned build-only package bundles Dart Sass; Node.js and npm are not required.
Include regenerated CSS alongside Sass changes so Flask and deployed nodes need
neither a compiler nor a build step at startup. Build on a supported workstation
when the deployment platform has no compiler wheel. `--check` compiles to a
temporary directory and fails for missing/stale assets without modifying them.
Compilation errors stop the build before any assets are published, and unchanged
assets are not rewritten. Source maps are not published.
The `Portal styles` GitHub Actions workflow checks reproducibility and build
failure behavior whenever stylesheet sources, assets or build tooling change.

Keep source modules below 300 lines and group by responsibility rather than
splitting arbitrarily. Before introducing new shared rules, check for existing
owners/mixins; avoid page-specific copies of the shell or controls.

## At A Glance

- Imager setup follows Target Settings, Image Source and Integrity, then SSH
  Access. Target Settings starts open; opening another step closes the previous
  one without clearing inputs. Cloud-Init Settings expands independently.

- **Racks.** Nodes are no longer assumed to share one rack. Define racks under
  **Settings > Racks**: each has a name and an optional hostname prefix, and one
  can be the default. Creating a node (the SD/USB form, or **Add / Edit Node
  Manually** in Node Ops) asks which rack it goes in, preselecting the default,
  and choosing a rack swaps in its hostname prefix. Node Ops shows each node's
  rack under its name. A node without an assigned rack is placed in the rack
  whose prefix its name starts with. `PUT /api/nodes/<name>/rack` with
  `{"rack": "<name>"}`, `""` (not racked) or `null` (match by prefix) changes
  one later. Assignments live in `racks.json` in the data directory; the first
  rack is seeded from the old single rack name. See [Racks](../docs/racks.md).

- Settings groups Racks, Lab Identity, Image Catalog Health and Logging into compact,
  independently expandable controls. Under Node State & Maintenance, destructive
  maintenance can clear cached images or only partial downloads after confirmation.
  Active image jobs block cleanup; catalog definitions and image history remain.
- **Settings > Operator Activity Dock** refreshes image job, callback, and
  removable-device status every five seconds while Settings is visible. Its imaging cards
  link back to the corresponding sections in Imager.

- SD-card imaging for `pi5`, `pi4` and `pi3bplus` profiles.
- Cloud-init authoring with reusable optional-setting templates and multiple automatic Wi-Fi networks.
- Distribution-aware imaging for `standard` and `k3s` flows.
- Catalog management with cache checks and bulk pulls (select several presets, or pull everything missing).
- Callback, hardware-monitor, and Node Ops views backed by one shared source-of-truth payload.
- Boot log exchange: nodes flashed from this site send their own boot logs (journal, cloud-init, dmesg) to `/api/cloud-init/boot-log` after the final callback and on every power restore, which works behind NAT. The site never initiates SSH from callback data; an operator can request a pull from Node Ops using a configured address and a pinned SSH host key. The last 10 per node are kept.
- Node Ops **Callback Sites** adds trusted secondary destinations without replacing the node's primary callback URL. Save one HTTPS or Tailscale destination per line, then apply the module to that node; the authenticated Node Ops API validates and persists the setting before Ansible installs it. Hardware-check and power-restore callback scripts must already be installed; boot-log fanout is enabled when the optional `rack-boot-log` script is present. Each node commits deliveries to a root-only SQLite outbox before sending, retries failures with backoff from a systemd timer, and includes a delivery ID so a receiver can deduplicate retries. Inspect retry errors on the node with `journalctl -u rack-callback-outbox.service`. The timer does not restart workloads or reboot the node. Choose secondary sites carefully: they receive the same callback reports and boot-log data as the primary site. The initial cloud-init bootstrap callback remains primary-only.
- Retire a node with **Archive node** on its newest callback. This hides it from active callbacks, Hardware Monitor, Node Ops and Terminal targets without deleting history, configuration, inventory or Kubernetes resources. New callbacks do not restore it or schedule automatic checks/SSH log collection. Restore it under **Settings > Archived Nodes**. Boot logs live below provisioning output in **Node Ops**, including read-only logs for archived nodes. Selecting an active node collects fresh logs over its preferred connection route; choosing another route attempts that route with its SSH user, key and port. Selecting a stored log only displays history. Collection can take up to 90 seconds and reports failures without erasing stored logs. The payload inspector is collapsed at the bottom of the Imager callback feed and opens when a callback is selected.
- Callback source IPs and forwarded headers are unverified telemetry only; they never replace inventory addresses, create connection routes, or trigger SSH/provisioning. Node Ops connects using configured inventory addresses, an online peer reported by the local Tailscale client, or a Ready Kubernetes node's InternalIP. Add or verify a node's address in inventory/Node Ops before connecting. SSH host keys must be pinned in the app-data `known_hosts` file through a trusted out-of-band channel; the site does not trust `ssh-keyscan` results.
- Node Ops **Tailscale** asks the selected active node for a fresh, read-only `tailscale status --json` over the existing SSH connection. The dialog shows its own identity, daemon state, health, visible peers, direct endpoints, relay regions and exit-node status; **Ask node again** refreshes it. Filtered JSON includes routes, traffic counters and handshake timestamps when reported, but excludes login URLs, user records and keys. No Tailscale API key is required. SSH access and the Tailscale CLI on the node are required; failures are shown explicitly. This is the node's network-map view, not the portal host's view, a historical callback, or an active reachability test.
- Applying the Tailscale module updates explicitly supplied hostname, SSH, exit-node and advertised-tag settings on connected nodes. New connections still require an auth key or configured OAuth; OAuth uses the supplied tailnet or its group default. A connected-node apply conservatively reports a change even if the requested settings already match.
- Track an existing Unraid server in Node Ops by adding it manually with group `unraid`, its name and address. An SSH key is optional for this group. Linux provisioning modules are unavailable for Unraid; configure its disks and activate its license in Unraid itself. This does not yet prepare Unraid boot media or integrate the Unraid API. Use the [official Unraid USB Creator](https://docs.unraid.net/unraid-os/getting-started/set-up-unraid/create-your-bootable-media/) to prepare boot media.
- Node Ops **Baseline** applies the supplied timezone, extra packages and systemd-timesyncd NTP servers on Pi nodes. Checked unattended-upgrades and fail2ban options install and enable them; unchecked options leave existing protections unchanged. Hardware detection runs the SD-provisioned `/usr/local/bin/rack-hardware-check` and fails if it is unavailable. NTP settings require systemd-timesyncd.
- Node Ops **Pi cgroups** enables cpuset and memory boot flags on Pi groups, including the Network Toolkit; reboot manually after applying. **Systemd Service** sets one existing service's runtime and boot-enabled state on supported Linux groups.
- Connection profiles (in active development): each node keeps verified inventory, Kubernetes InternalIP, tailnet IP, tailnet FQDN, and configured hostname routes in `data/connection_profiles.json`; callback IPs are not routes. A replaceable strategy picks a usable route (`prefer_tailnet` default, `prefer_fqdn`, `lan_first`; set `CALLBACK_CONNECTION_STRATEGY` or `register_strategy`). The FQDN profile is only chosen when this host can resolve the MagicDNS name, and every tailnet profile carries the node's `fqdn` for later HTTPS with Tailscale certificates. MagicDNS names come from local Tailscale peer status, an explicit `.ts.net` node/inventory name, or a cached, two-second-bounded reverse-DNS lookup of a known Tailscale IP. This fallback works without a local Tailscale daemon when the portal's DNS supports tailnet reverse lookups; names are not guessed. `GET /api/nodes/<node>/connection-profiles` merges duplicate destinations with the same SSH port/user/key into one candidate with a `sources` list, retaining the selected profile ID. The IP and FQDN remain distinct destinations, even when they resolve to the same IP. The Routes dialog labels the FQDN and certificate hostname, including unresolved candidates, and explains when discovery is unavailable. It does not issue or install certificates. Pinned profiles, per-profile user/key/port, failover and HTTPS via `tailscale cert` are planned next.
- Terminal: browse predefined SSH diagnostics under System, Boot & logs, and Inventory, filter by search, and preview the exact command before running. The host field is the task target; editing it overrides the discovered-host selection. The route preview uses the same hostname resolution as the task runner. Node Ops **Routes** and Terminal **All node routes** open a compact connection-path modal showing type, preferred strategy, and local interface/gateway when known. These are known candidates, not proof of live SSH reachability. Route lookups use Linux `iproute2` (included in Docker); in Docker the interface belongs to the container, not the Windows host or remote node. Hostname-only routes are resolved by SSH at connection time. Add `?routes=1` to the connection-profile API for these optional route details; `/api/test-terminal/route?host=<host>` previews the terminal target without connecting.
- Callback receipt does not queue a hardware check or SSH log pull. Start checks and log collection explicitly from Node Ops after verifying the node's configured address and pinned SSH host key.
- Terminal tasks retain the last 20,000 characters of output and stop the local SSH process after 120 seconds, recording a failed job with an explicit timeout. Disconnecting SSH is not a guarantee that every remote child process has stopped.
- Terminal output is colorized locally by the structured-output bundle: plain command output uses the `terminal` grammar (sections, failures in red, healthy states in green, transient states in amber, addresses, units and paths), shell previews use `bash`, and kubectl `-o json`/`-o yaml` output uses JSON/YAML. The same coloring is applied to Node Ops provisioning and boot logs, Hardware Monitor check output, Tailscale status and the payload inspector. Copying keeps the original text. Remote inventory redacts the K3s join token before the output leaves the node. When Identity, Service baseline, Block devices or Remote inventory completes, the facts it found (model, serial, OS, memory, interfaces, MACs, disks) are saved for that node and shown in Node Ops > NetBox inventory > **Collected for NetBox**. `GET /api/nodes/facts?node=<name>` returns them. The NetBox export uses them to fill gaps; see [docs/netbox.md](../docs/netbox.md#facts-collected-from-terminal). With the NetBox overlay and `NETBOX_SYNC_OWNER` set, a completed task also queues an automatic, fill-only import ([Automatic sync](../docs/netbox.md#automatic-sync)).
- Terminal also has read-only Kubernetes tasks for cluster readiness and versions, nodes, workloads, events, logs, rollout status/history, networking, storage, configuration and metrics. Each task offers only its supported parameters: namespace (or all namespaces), context, label selector, output format, resource/pod and container names, log line count and previous-container logs. The command preview and execution use the same server-side validated builder. Choose `kubectl`, `sudo -n kubectl`, or `sudo -n k3s kubectl` on the selected SSH host; its kubeconfig determines the cluster and permissions. A worker does not automatically have a server's admin kubeconfig. Metrics tasks require metrics-server, logs are bounded rather than streamed, and these presets never change cluster resources.
- Module Configuration in `/nodes` splits modules: the top table lists modules shared across profiles (groups), and a persistent **Profile-specific** block below it lists modules that target only the selected node's group, plus profile tools.
- OpenWrt routers as Node Ops hosts (group `openwrt`). Selecting a router shows router tools in the Profile-specific block: SSH probe, key push, and a read-only UCI summary organized into System, LAN, WAN, DHCP (with the computed address pool), and one card per Wi-Fi radio with its SSIDs. The summary uses the saved key, a fixed script, and an allowlist; wireless keys and passwords are never returned.
- Optional Pi 5 Longhorn provisioning for k3s nodes, with a configurable storage path so a later SD-boot to NVMe-boot/storage move can be handled by changing the path value instead of rewriting the workflow.
- New SD/cloud-image and UEFI deployments install NFS client support by default (`nfs-common` on Debian/Ubuntu, `nfs-utils` on Rocky). Disable **Cloud-Init Settings > NFS Client** when preparing media, or set `CLOUD_INIT_INSTALL_NFS_CLIENT=false` when using the SD preparation script. Disabling it does not uninstall an existing package; the separate Longhorn profile still installs its required `nfs-common`.
- The Tailscale bootstrap and Node Ops Tailscale module can opt a device into identity reporting for posture integrations. This may send device identifiers such as serial numbers to Tailscale and does not create access restrictions. Enable Device Identity Collection in the Tailscale admin console as well; existing clients may need a later reconnect before collection starts. Node Ops changes only the requested preference and never reconnects automatically. See [Tailscale's identity collection documentation](https://tailscale.com/docs/features/access-control/device-management/how-to/manage-identity).
- A device can be opted in yet return no serial. Tailscale 1.104.7 reads Linux serials from SMBIOS; Raspberry Pis without SMBIOS may have a device-tree serial but return none to Tailscale. Check the collection status in the Tailscale admin console; do not assume the preference alone confirms collection. See [Tailscale's Linux serial collection implementation](https://github.com/tailscale/tailscale/blob/v1.104.7/posture/serialnumber_notmacos.go).

### Node Ops: Linux Package Manager

**Package Manager (Linux)** is available for Linux Node Ops groups, including
manually added nodes; it is not available for Unraid. Ansible checks that the target really is Linux before
changing packages. It uses the node's native package manager over the existing
SSH connection, with sudo privileges.
The target needs Python and a package backend supported by Ansible.

- Select the module to read **Added software** from the node's merged cloud-init
  `packages` list (`/var/lib/cloud/instance/cloud-config.txt`). This is the
  cloud-init request, not proof installation succeeded or a full OS inventory.
  Version-pinned entries contribute their names only. A node without that file
  can still use the module by entering package names manually.
- Edit package names, **Save Module Inputs**, then **Check Module** for a dry run
  or **Install packages** to ensure those packages are present. Removing a name
  does not uninstall software. These actions never reboot the node.
- On distributions that provide them under these names, add `lvm2` and `mdadm`
  to install the LVM and software RAID tools. This does not create, inspect, or
  manage storage volumes or arrays in Node Ops.
- **Update all + reboot** is a separate confirmation for the selected node.
  It updates **all system packages**, then always reboots after success, even
  when no updates were available, and waits up to 10 minutes for SSH to return.
  A failed update stops before reboot. The action is never saved in module
  inputs, so ordinary Apply runs cannot repeat it accidentally.

Full updates support apt, dnf/dnf5, yum, zypper, pacman and apk. The latter
backends use `community.general`, included in the Galaxy requirements; local
Ansible installations should run
`ansible-galaxy collection install -r collections/requirements.yml -p collections`.
Other native Ansible package backends can install named packages, but full
updates fail explicitly if unsupported. Package jobs have an 80-minute limit.
On Arch, installing named packages uses the existing package index to avoid a
partial system upgrade; use **Update all + reboot** to refresh and upgrade it.
Drain Kubernetes workloads before rebooting a cluster node. Updating/rebooting
the machine hosting the portal can interrupt its job tracking; use a portal
on another host for an observed reboot.

### Node Ops: NetBox inventory

**Settings > Operator Activity Dock** shows status cards for the configured
SD flasher, UEFI flash helper, and NetBox integrations. It refreshes each
status roughly every 30 seconds. The helper check does not wake an on-demand
helper, and the NetBox card checks authenticated inventory access, not automatic
sync progress.

Select a node under **Module Configuration**, expand **NetBox inventory**,
and choose **Look up selected node**. The portal looks for exact,
case-insensitive name matches among NetBox devices and virtual machines and
links each result with its status, site, and primary IP when available.
A racked device also shows its rack, units and face (for example
`Lab rack U7 front`), or `no position set`, plus the rack's reservations
(`U9-10 Switch`). Reservations are read-only here; create them in NetBox
under the rack. Installs bootstrapped before rack reservations were added
to the service account's permission show *not readable* until
`scripts/netbox.sh bootstrap` is rerun. Flashed nodes appear in NetBox as
[planned devices](../docs/netbox.md#planned-devices) before they first report.
The lookup itself never writes to NetBox; the bundled stack's opt-in
[automatic sync](../docs/netbox.md#automatic-sync) imports nodes as you. To run NetBox next to the
portal instead of pointing at an existing one, use the optional
`compose.netbox.yaml` overlay described in the [NetBox guide](../docs/netbox.md);
it configures the URL and token below for you.

In the portal's local `.env` for Docker Compose (or the process environment
for other runtimes), set `NETBOX_URL` to the canonical HTTPS base URL reachable
from the portal, without `/api`, and `NETBOX_API_TOKEN` to a read-only token
with permission to view devices and virtual machines. Both NetBox v2 and legacy
v1 tokens are accepted. Use a certificate trusted by the portal; redirects
are not followed. Recreate the portal container after changing `.env`.
The token stays server-side; do not commit it.

### Node Ops: TCP congestion control

**TCP congestion control (Linux)** is opt-in. Choose an algorithm such as
`bbr`, `cubic`, or `reno`; the running kernel must provide it. **load-only**
loads its `tcp_<algorithm>` module when needed and arranges to load that module
at boot without changing the host's default. **set-default** also sets and
persists `net.ipv4.tcp_congestion_control` in the host network namespace.
Check mode validates the installed module without loading it. The module does
not install kernel packages, change the queue discipline, restart services, or
reboot. Unsupported algorithms fail rather than falling back.

For direct Ansible use, substitute an inventory host and remove `--check` only
after reviewing the result:

```sh
ansible-playbook -i inventory.yml site.yml --limit INVENTORY_HOST --tags tcp-congestion \
  --extra-vars '{"provision_profile":"tcp-congestion","provision_inputs":{"algorithm":"bbr","action":"load-only"}}' --check
```

The host setting is not a setting for existing Kubernetes pod namespaces.
For a kernel TCP sender in a pod, use the pod's `securityContext.sysctls`,
ensure every eligible node has the algorithm, and explicitly allow this unsafe
sysctl on those kubelets. Pods cannot start on nodes where it is disallowed.
See [Kubernetes sysctls](https://kubernetes.io/docs/tasks/administer-cluster/sysctl-cluster/).
Userspace TCP stacks do not use the kernel's congestion-control setting.

Verify the host after applying and after a reboot with
`sysctl net.ipv4.tcp_available_congestion_control net.ipv4.tcp_congestion_control`;
other sysctl files may override the persisted value. Check the actual sender's
network namespace and newly established sockets when testing; long-running
listeners may need a planned restart to use a changed default. The managed
module-load files are retained if another algorithm is selected. To roll back
the host default, select `cubic` and **set-default**, or choose the node's
previous algorithm. Remove an unneeded managed module-load file manually only
after confirming no workloads need it.

## Runtime Contract

Image URL downloads during flashing now populate the persistent `image_cache/`
catalog cache and are reused on subsequent runs. Flashing and catalog pulls share
per-image locks, so concurrent requests for the same URL download only once.
Complete downloads are published atomically after any supplied/discovered SHA256
check; failed downloads are not reusable. Without a publisher checksum, a saved
digest checks local integrity on reuse, not publisher authenticity. Explicit local
image files still work, and existing catalog caches remain usable. Imager
shows when the latest available image was cached, formatted in the browser's local
date/time. CLI imaging uses the same cache by default; `IMAGE_CACHE_DIR` overrides
its location. These changes do not require interrupting an already-running flash.

Before overwriting a card, the flasher unmounts all mounted target filesystems
and checks again. An unmount or inspection failure aborts before the write;
close file managers or terminals using the card and retry rather than forcing it.
After the image is flushed, `partprobe` refreshes its partition table before the
boot partition is mounted for cloud-init injection.
Cloud-init rendering and schema validation now happen **before** any unmount/write.
The target must be a whole disk large enough for the image; system filesystems
and swap are refused. A device lock refuses overlapping preparations on the same
device. After flushing the device buffers, the entire written image
is compared byte-for-byte with the source. The injected user-data, meta-data and
any network-config are also compared after unmounting and reopening the boot
partition read-only. Any mismatch fails the job rather than reporting the card ready.
This adds a full-card-image read to each flash and detects write-path failures;
it does not guarantee stable power or reliable storage on the Pi during first boot.
Legacy Pi OS Bookworm/Bullseye catalog images remain downloadable but are excluded
from SD provisioning because they lack cloud-init. Preset changes replace the
previous image path, URL and checksum together, including clearing stale checksums.

### Wi-Fi during imaging

In **Node Ops**, select a Linux node and open **Network configuration
(read-only)** to fetch its current Ansible interface, address, default gateway,
and DNS facts. This does not change Wi-Fi settings or retrieve passwords; missing
facts depend on the node's Ansible and networking tools.

In **Cloud-Init Settings**, enter a primary WPA/WPA2 SSID and password, then use
**Add Wi-Fi network** for other networks. Each SSID must be unique; the device
chooses among available networks without an ordered priority. Network Toolkit
requires its primary uplink and keeps its Ethernet port dedicated to local
device configuration. General Pi and Playbook Server profiles retain DHCP on
Ethernet. Enter the two-letter uppercase Wi-Fi country and, for general images,
the target's actual interface name (`wlan0` by default; PCs often use `wlp...`).

Imager supports Wi-Fi configuration for the Ubuntu 22.04/24.04 Pi,
Raspberry Pi OS Trixie, and Playbook Server catalog images. It rejects custom
or other images when Wi-Fi is requested rather than guessing their renderer.
The stock Playbook Server cloud image lacks `wpasupplicant`: connect it to
internet-enabled Ethernet on its first boot so cloud-init can install it and
activate Wi-Fi. Ethernet is optional on subsequent boots. An unavailable wired
connection or failed package install prevents that initial Wi-Fi setup.

CLI imaging uses `CLOUD_INIT_WIFI_SSID`, `CLOUD_INIT_WIFI_PSK`,
`CLOUD_INIT_WIFI_COUNTRY`, and optionally `CLOUD_INIT_WIFI_INTERFACE`.
`CLOUD_INIT_WIFI_NETWORKS` is a JSON string containing objects with `ssid` and
`password` fields. When supplying an explicit image, also set
`CLOUD_INIT_WIFI_RENDERER` to `networkd` or `NetworkManager` only after verifying
that image has compatible cloud-init, Netplan and Wi-Fi software. Network Toolkit
uses its existing `CLOUD_INIT_TOOLKIT_WIFI_*` variables plus the additional
networks variable.

Passwords and the additional-network list are stored privately for the current
browser session, not in public templates or job records. Restored credentials
are masked; replace or remove the entire saved additional list and save to
change it. Older templates may still have a generic Wi-Fi password in the
on-disk profile file or backups: it is no longer returned and must be re-entered;
saving a template rewrites the current file without these legacy credentials.
The generated seed and any flashed media or server image contain Wi-Fi
credentials. Protect those files, devices and backups accordingly; boot
partitions may not enforce Unix permissions.

Everything that should survive restarts or container recreation lives under `CALLBACK_APPDATA_DIR`.

- Default path: `callback_site/data/`
- Override path with `CALLBACK_APPDATA_DIR`
- The app can re-exec through `sudo` only when `CALLBACK_SITE_REQUIRE_ROOT=1` is set.
- The app stays normal-user friendly by default; elevated startup is opt-in.

## Quick Start

From the repo root:

```bash
cd /home/jdizzle/Playbook
.venv/bin/python3 callback_site/app.py
```

For SD flashing or other root-required paths:

```bash
sudo -E /home/jdizzle/Playbook/.venv/bin/python3 callback_site/app.py
```

Open:

- http://127.0.0.1:8088/
- http://127.0.0.1:8088/images
- http://127.0.0.1:8088/nodes
- http://127.0.0.1:8088/monitor

## Pages

- `/` — SD image prep, SSH keys, optional cloud-init settings, and saved templates.
- Image Library's download-catalog preview shows at most five named missing presets, with the full catalog and pull controls in the Image Source Panel. Select presets in the missing and downloaded groups to pull one group or both; the skip-cached setting applies to all pulls. Group expansion and selections survive availability refreshes. Settings combines catalog health and its source details into one panel.
  On mobile, SSH key controls stack and callback tables scroll within their panel so Imager stays within the viewport.
  The newest callback per host stays visible; expand its history and a callback
  type to reveal compact older rows, or use Expand history to open everything.
  Select a callback for its payload, or expand its row for full table details.
- `/images` — cached and downloadable image catalog with bulk pull jobs.
- `/monitor` — callback event feed, hardware snapshots (including a dedicated Architecture column), and certificate pull helpers. Reachability checks try ICMP and fall back to TCP on the selected SSH port when ICMP is blocked. Architecture comes from hardware-check callbacks (`uname -m` on boot or `ansible_architecture` from Node Ops); run Get Hardware Profile to populate it for older reports. This action gathers hardware facts only; it does not check or apply provisioning modules.
- `/nodes` — node inventory, saved inputs, per-module configuration with remembered/named configurations, and provisioning check/apply.
  Kubernetes provisioning jobs have a 20-minute server-side deadline for first-time
  worker joins. The browser stops polling after two minutes, but the job continues;
  jobs are process-local and do not survive a callback-site restart.
  Beside **Save Module Inputs**, **Save as named configuration** opens an inline
  name field. Save with a name (blank keeps the suggested name), or close it with
  **Cancel** or Escape. Saving does not apply the module.
  The fleet table keeps its action controls inside their column and scrolls
  horizontally within the panel at narrow widths. The sidebar uses a compact
  icon toggle; collapsed navigation retains labeled icons and hover titles.
- `/kubernetes` — *(kubernetes module)* cluster status, Kubernetes API over
  Tailscale, and Helm configurations. Shown in the sidebar only when the module
  is enabled; see [Optional modules](#optional-modules).
- `/settings` — restore archived nodes without deleting callbacks, saved inputs,
  or historical boot logs. Age-based pruning is retired; archive active nodes
  explicitly from the Imager callback feed.
  **Node State & Maintenance** groups archive/restore controls with a collapsed
  **Destructive maintenance** section. Node Ops reset and callback-backlog
  clearing keep separate confirmations and status messages; clearing callbacks
  also deletes archived nodes' callback events, but does not restore those nodes.
  Reset also deletes saved named configurations, connection history and boot
  logs; neither maintenance action clears the archive registry.
- `/openwrt` — redirects to `/nodes#module-configuration`; select an `openwrt` node to see router tools.
- Fleet, latest-check and Kubernetes tables have a filter box (press `/` to
  jump to it) and sortable column headers; node addresses have a copy button.
- `/tailscale-acl` — rack tailnet policy builder (grants, K3s ports, SSH, routes, tests, and an opt-in external NFS storage tag).

For slow, off-cluster bulk storage, see the [external NFS CSI guide](../docs/external-storage.md).
This is a separate, opt-in StorageClass; it does not change Longhorn or migrate existing volumes.

## Longhorn Notes

- Longhorn is intentionally wired as an optional Pi 5 profile for now. Longhorn data lives only on NVMe, whether the node boots from an SD card or from NVMe.
- A Pi flashed with **This is an NVMe boot disk** has a partition labelled `longhorn` on the boot NVMe, which `auto` mounts. One flashed without it (see [Booting a Pi 5 from NVMe](#nvme-boot)) has no spare disk, so `auto` keeps the storage path as a plain directory on that boot NVMe and still labels the node for Longhorn. An SD card or USB root is never used. If a second NVMe is fitted later, it is formatted only while the directory is still empty; a directory already holding replicas is kept.
- The Storage Disk input defaults to `auto`: the `rack_storage_disk` Ansible module (`library/`) partitions, formats and mounts the single blank NVMe disk at the storage path (`/var/lib/longhorn`) by UUID, or reuses one already labelled `longhorn`. Disks that already hold data are never touched. With `rack_node_longhorn_nvme_only` (default `true`) a non-NVMe disk or `none` fails the run instead of putting data on the SD card.
- The disk module refuses to mount over a nonempty directory. Foxtrot already had Longhorn engine files on its SD-backed default path when provisioned, so its NVMe is mounted separately at `/var/lib/longhorn/nvme` and registered as an explicit Longhorn disk; do not add the default-disk label or mount over the active directory. This exceptional registration is not automated by the standard profile. Check the NVMe mount and Longhorn disk status after reboot.
- Longhorn must run with `defaultSettings.createDefaultDiskLabeledNodes: true`, so only nodes labelled `node.longhorn.io/create-default-disk=true` get a disk. The profile adds that label from the node itself, through its kubelet credentials, only after the NVMe is mounted. Never label a node by hand before its NVMe is mounted, or Longhorn creates the disk on the SD card. Nodes without NVMe (for example an x86 control-plane node) still run Longhorn components but store no replicas.
- The chart is written only on a K3s server node, so on a worker the module prepares the node (iSCSI, storage path) and skips the chart.
- The Longhorn profile installs `open-iscsi`, `nfs-common`, `cryptsetup`, and `dmsetup`, and loads `dm_crypt` now and at boot. To prepare prerequisites without touching disks or deploying the chart, run the `longhorn-prerequisites` Ansible tag with `provision_profile=longhorn`; it also supports Debian/Ubuntu x86 nodes. The full Longhorn profile remains Pi 5 only.
- If the K3s server is not a Pi 5, install Longhorn separately through a saved Helm configuration on the Kubernetes page; applying the Pi worker profile alone does not install it. Set `defaultSettings.createDefaultDiskLabeledNodes: true` in its values. Verify the [Longhorn node prerequisites](https://longhorn.io/docs/latest/deploy/install/) on every node running Longhorn workloads, including the control plane.
- Before applying the Longhorn profile, confirm the K3s API server and every kubelet are on compatible versions; a kubelet must not be newer than the API server. Then select the Longhorn profile for the Pi 5 nodes in Node Ops and apply it. Longhorn is not installed by `site.yml` unless the profile is explicitly selected.
- The Kubernetes page reports Longhorn pod readiness, excluding successfully completed pods. This is not a check of Longhorn node, disk, or volume health.

### Longhorn backups to an NFS NAS

1. Prepare a dedicated NFSv4 export on a separate NAS and grant the Longhorn
   nodes the access and write permissions it needs. Each node that may run
   backup work needs an NFS client; the Longhorn prerequisites install one.
2. In Longhorn **Backup and Restore > Backup Targets**, configure the default
   target as `nfs://NAS-IP:/export/longhorn`. A direct Tailscale NAS address
   can be used instead of the LAN address: allow TCP 2049 from the nodes in
   the tailnet policy, and verify routing, the NAS firewall and the actual
   source addresses used by the export. For a subnet-routed NAS, also verify
   route advertisement and acceptance. Use an IP unless DNS resolution works
   from Longhorn backup workloads; host MagicDNS alone is not proof.
3. Confirm the target is available, make a test backup, and restore it into a
   separate volume. Configure and assign a recurring **backup** job with a
   reviewed schedule and retention. Longhorn manages backup retention; do not
   delete backupstore files with a NAS retention policy.

Longhorn backups are separate from K3s etcd snapshots. NFS and Tailscale do
not replace an independent backup and tested restore. No target or schedule is
created automatically. See [Longhorn backup targets](https://longhorn.io/docs/1.13.0/snapshots-and-backups/backup-and-restore/set-backup-target/).

## Architecture

- `callback_site/app.py` is the Flask entrypoint: logging, the app object and route registration.
- `callback_site/routes/` holds the HTTP endpoints, one module per area (pages, openwrt, settings, callbacks, sd, images, ssh, test_terminal, monitor, nodes). Each exposes a `register_*_routes(app)` function.
- `callback_site/services/` holds the domain logic, layered so imports only point downward:
  - `storage`, `settings`, `sd_profiles`, `ssh_keys`, `openwrt`, `network`: paths, settings, keys and addressing.
  - `events`, `images`, `image_catalog`, `reports`, `boot_logs`: callback events, the image library, catalog pulls and node boot logs.
  - `node_state`, `node_inventory`, `node_runs`, `node_views`: Node Ops state, inventory, Ansible runs and read models.
  - `live_config`: read-only SSH reads of a module's current settings from a node (same layer as `node_runs`).
  - `sd_prepare`, `k3s_config`, `sd_devices`, `kubernetes`, `terminal_checks`, `terminal_facts`, `provision_jobs`: SD preparation, config checks, devices, cluster summary, background jobs and the inventory facts Terminal tasks collect.
- `callback_site/k3s_lightweight.py` (board and role registry) and `callback_site/tailscale_policy.py` (policy builder) are shared by the services, routes and templates.
- `callback_site/network_toolkit.py` defines the Pi 3B+ appliance class; it renders the same runtime assets that `roles/network_toolkit` installs with Ansible.
- Page CSS and JavaScript live in `callback_site/static/` (`home/`, `nodes/` and `monitor/` split the large scripts by area; templates only carry markup and a small data bootstrap).

<a id="security-model"></a>
## 🛡️ Security model

The portal has two listeners. Node callbacks must work without credentials,
while everything else sits behind the admin sign-in.

```mermaid
flowchart LR
    Nodes["Nodes<br/>no credentials"] -->|"callback and<br/>cloud-init paths"| Node["Node port 8088"]
    Node -.->|"anything else: 404"| Nodes
    Admin["You"] -->|"sign-in + CSRF token"| Dash["Admin port<br/>loopback by default"]
    subgraph portal["Portal container"]
        Node
        Dash
        Data[("App data")]
    end
    Node --> Data
    Dash --> Data
```

- **Split listeners.** The node port (`8088`) serves only the callback and
  cloud-init paths and returns 404 for everything else. The portal, its APIs
  and `/static` are served on the admin port, which Compose binds to loopback.
- **One admin account.** Created on first run with a hashed password. After five
  failed sign-ins, further attempts wait an increasing delay (up to five
  minutes).
- **CSRF on every write.** Signed-in `POST`/`PUT`/`PATCH`/`DELETE` requests
  must carry the session's token, either as the `X-CSRF-Token` header or as a
  `csrf_token` form field. `static/csrf.js` adds the header to same-origin
  `fetch` and htmx requests, so page scripts don't handle it. Sign-out is a
  token-checked `POST`. A missing or stale token returns 403 ("The page
  expired").
- **Security headers on every response:** `nosniff`, `X-Frame-Options: DENY`,
  `Referrer-Policy: same-origin`, `Cross-Origin-Opener-Policy: same-origin`,
  and a CSP that forbids framing, plugins, `<base>` rewriting, and form posts
  to other origins.
- **Untrusted callback input is bounded.** Node request bodies are capped at
  8 MiB (413 above that). Hostnames and instance IDs that don't look like names
  are dropped at intake. The callback history keeps the newest 5,000 events.
- **Escaping in the browser.** Portal scripts escape every server value
  before building HTML, including attributes; prefer `textContent` or the
  page's `escapeHtml` helper in new code.
- **No third-party scripts.** htmx 1.9.12 is vendored at `static/htmx.min.js`
  (licence alongside). Only the web fonts load from Google.

For hardening the cluster around the portal, see the
[cluster security guide](../docs/cluster-security.md).

## SD and Cloud-Init Flow

### Callback addressing and delivery

```mermaid
flowchart LR
    Portal["Portal"] -->|"flash image +<br/>cloud-init seed"| Media["SD / USB / NVMe"]
    Media --> Pi["Node first boot"]
    Pi -->|"callback service<br/>retries every 30 s"| URL["CALLBACK_PUBLIC_URL<br/>LAN or Tailscale IP, port 8088"]
    URL --> Portal
    Pi -->|"hardware and<br/>final callbacks"| URL
```

For Docker, set `CALLBACK_PUBLIC_URL` in the Compose `.env` to
`http://<server-LAN-or-Tailscale-IP>:<published-callback-port>/api/cloud-init/callback`
before starting the portal. Compose also accepts `CALLBACK_PUBLIC_HOST` and
`CALLBACK_PUBLIC_PORT`. Do not use a container bridge address, localhost, or a
portal-only port. A Tailscale endpoint requires a valid first-boot Tailscale
join configuration on the Pi; a LAN endpoint must be routable from its boot
network. Without an explicit public host, a container leaves the required
callback URL field empty rather than advertising its private Docker address.
Invalid local-only callback targets are rejected before a flash starts.
General Pi profiles use the Ubuntu ARM64 catalog entry, including its expected
checksum and shared image-cache location, when no image override is supplied.

Generated user-data starts the callback service asynchronously before optional
installers. Failed delivery is visible in the service journal and retried every
30 seconds after each bounded curl attempt, independently of cloud-init.
The power-restore option controls whether that service also starts on later
boots; first-boot delivery is always attempted. Hardware and final callbacks
still report the subsequent bootstrap state.

#### Pi deployment and callback checklist

1. On the portal host, set `CALLBACK_PUBLIC_URL` in the ignored `.env` to a
   host address reachable from the Pi's first-boot network and the published
   callback port. Restart or recreate the Compose service after changing it.
   The callback port defaults to `8088`; the localhost portal at `8091` and
   the container's Docker bridge address are not callback destinations.
2. Verify the portal and listener from the host, then test reachability from the
   Pi's network (including firewall and router rules):

   ```bash
   docker compose ps
   curl -fsS http://127.0.0.1:8088/health
   # From the Pi, replace the address and port with the configured host endpoint:
   curl -fsS http://<portal-host>:8088/health
   ```

   A healthy listener confirms network access, not successful delivery of a
   node callback. Do not send a fabricated callback to test a live inventory.
3. Check `scripts/run_sd_flasher.sh status` if using the host flasher. In
   Imager, confirm the callback URL and select the intended device, SSH key,
   network, and K3s role before writing the card. A Pi 5 defaults to a K3s
   worker; choose control-plane explicitly only when that is intended.
4. After boot, check the callback feed and the node's boot logs. If a callback
   is missing, use a terminal on the Pi:

   ```bash
   cloud-init status --long
   sudo systemctl status rack-power-restored-callback.service --no-pager
   sudo journalctl -u rack-power-restored-callback.service -b --no-pager
   sudo tail -n 100 /var/log/cloud-init-output.log
   ```

   Check for DNS, routing, firewall or timeout errors and verify the configured
   callback URL on the node. Changing the portal's `.env` does not rewrite
   user-data already written to a card or an existing node's configuration.
   Avoid sharing unredacted cloud-init logs or configuration: they may contain
   credentials. A callback can succeed even if a later package install or K3s
   join fails, so inspect cloud-init and node health separately.

A successful explicit SD preparation restores that hostname from the archive
without deleting its previous callback history. Failed flashes leave archived
nodes archived, and unsolicited callbacks alone still do not restore them.
If restoring the archive fails after writing a card, the job reports that
partial outcome rather than claiming the entire deployment is ready.

- The imaging script is `scripts/prepare_sd_cloud_init.sh`.
- Required inputs: `profile`, `hostname`, `device`, `ssh_public_key`, `callback_url`.
- Optional metadata is passed via `cloud_init_options` and saved template profiles.
- Cloud-init remembers the last saved/loaded template and loaded website SSH key
  using a browser-session cookie shared by tabs, not a global preferred default.
  On reload, non-secret fields are populated and retained credential inputs show
  masked `__CONFIGURED__` values. Replace a masked value to update it; clear it
  and save to remove it. Save As copies retained credentials within that session.
  Reset clears the session's template selection, not the saved template.
  SD devices, remote actions and private SSH-key contents are never restored.
- Tailscale auth keys, toolkit Wi-Fi passwords/browser hashes, login passwords
  and Influx tokens are stored separately in `sd_profile_sessions/` on the data
  volume (directory `0700`, files `0600` on Linux). Template APIs/page HTML and
  job records do not return their real values. They are resolved server-side
  for an explicit preparation request. Treat this plaintext private store and
  its backups as credentials; protect the Docker volume.
- The session cookie is HttpOnly, SameSite Strict and has no persistent expiry.
  A different browser session does not inherit selection or retained credentials;
  browser session-restoration settings may retain session cookies across restarts.
  Old credential records remain on the volume after a cookie is lost, but are not
  exposed to a new session. Deleting a template clears its current-session record.
  Previously discarded keys cannot be recovered; enter them once and save.
  Expired or single-use Tailscale keys still need replacement.
- Cloud-init sections follow a per-profile matrix in `static/home/cloud_init_options.js`.
  K3s settings appear only for the K3s distribution; Pi-specific boot controls
  appear only for Pi 5 templates, the only board with such controls.
  Profile-hidden fields retain their values when switching profiles but are disabled
  and excluded from submissions and saved templates.
- `reboot_after_bootstrap` uses cloud-init's `power_state` module rather than rebooting inside `runcmd`, so the power-restore callback service is enabled and the final cloud-init modules can finish before shutdown. This applies to newly generated SD user-data; already-flashed nodes need updated user-data before repeating bootstrap. Old cloud-init log errors remain in the log history.
- The optional settings panel includes an integrated security starter action (`Apply Security Starter Defaults`) that disables SSH password auth, disables root SSH login, enables fail2ban, and enables unattended upgrades.
- Additional SSH hardening options are supported through cloud-init options, including `ssh_port`, `ssh_allow_groups`, and extra authorized keys.
- `distribution` supports `standard` and `k3s`.
- When `distribution` is `k3s`, the UI opens a K3s config section and populates a default block using a pragma header:

```yaml
# pragma: k3s-config-v1
server: https://<local-machine-ip>:6443
```

That config is carried forward in the cloud-init payload and used by the post-boot K3s bootstrap path.

### Generic UEFI installer options

The generic x86_64 installer offers five pinned PC ISOs: Ubuntu Server 22.04.5,
24.04.5 (recommended), 26.04.1, and headless Rocky Linux 9.9/10.3 Minimal.
Rocky 10 requires an x86-64-v3 CPU. Pi disk images and unpinned/manual installer
URLs are not interchangeable with these ISOs. See the helper's
[installer catalog and safety contract](../flash_helper/README.md#uefi-catalog).

Common settings include identity, local password, SSH public keys, NFS, packages
and installation-time root commands. Ubuntu also offers the everyday CLI bundle
and desktop choices below. K3s is still a later Node Ops action on Ubuntu x86_64,
not part of USB installation; the generic x64 baseline does not support Rocky.
New Rocky UEFI callbacks are placed in the generic manual Node Ops group, where
only the cross-distribution Package Manager module is available. Older callback
records without installer-family metadata need a fresh callback to be classified
this way.

Every profile exposes Tailscale settings. UEFI can optionally join using an
authorized auth key, hostname, tags, Tailscale SSH and identity reporting.
The installed machine joins on its first boot **after removing the USB**, then
sends the ready callback with its tailnet IPv4. A failed join or callback retries
without marking the node ready. Internet access is required; for off-subnet
provisioning, supply a callback URL reachable over the tailnet and a grant for
that node to reach the callback listener, not the portal-only port.
No local controller address or tailnet grant is embedded in repository defaults.

The auth key is carried on the USB and copied to a private installed-system file,
then removed from that system after a successful join. **It remains on the USB**:
physically control and erase the media after installation. Prefer short-lived,
preauthorized keys with only the tags and permissions needed. Troubleshoot with
`systemctl status rack-uefi-bootstrap.service` and
`journalctl -u rack-uefi-bootstrap.service -b`; do not share unredacted credentials.

### Optional node desktops

**Cloud-Init Settings > Desktop** offers KDE Plasma, GNOME or Xfce on supported
Debian/Ubuntu-family catalog images, including Ubuntu UEFI installers. This
changes newly provisioned nodes only, never the controller's current desktop.
Unknown/custom images are not accepted for automatic desktop setup through the
portal. Network Toolkit and Rocky remain headless.

**No desktop change** preserves the image's existing desktop/headless state.
Selecting one installs its distribution packages, selects its display manager
and enables graphical login at the next boot. It does not remove other desktops
or enable autologin. Set a local login password (at least 12 characters for UEFI);
desktop setup keeps SSH password login disabled. Allow substantial download,
memory and disk capacity, especially on older Pis.

For KDE, **Wobbly Windows** sets the system KWin effect default. Hardware
acceleration/compositor support is needed; existing per-user preferences can
override it. This is provisioning-time selection, not a live desktop switch.
Script users can set `CLOUD_INIT_DESKTOP_ENVIRONMENT=kde` (or `gnome`/`xfce`)
and `CLOUD_INIT_KDE_WOBBLY_WINDOWS=true`, together with
`CLOUD_INIT_USER_PASSWORD`. Both desktop settings default to no change/off.

### Website-hosted SSH public keys

`GET /api/ssh/public/<key_name>` serves a saved public key as plain text without
serving its private key. Generate or load a website key in **SSH Access** to enable
automatic first-boot retrieval. The endpoint URL uses the callback URL's host and
port, which must be reachable from the new node (not `localhost` or loopback).
Uploaded or manually edited keys remain embedded-only.

Cloud-init fetches the key with bounded retries and verifies its SHA-256 digest
against the selected key before adding it to the administrative user's
`authorized_keys`, preserving other keys. The selected key is also embedded so
an unavailable endpoint does not lock out bootstrap SSH; fetching failures are
reported as cloud-init errors. Retain the matching private key for future login.
This is a first-boot install, not automatic key rotation or a fix for sudo
permissions. Use HTTPS where possible; a changed endpoint key is rejected until
you deliberately select it for a new image.

### Default Pi administrative access

All Pi imaging profiles (Pi 5, Pi 4, Pi 3B+ and Network Toolkit) grant the
configured administrative user passwordless sudo by default. Cloud-init sets
the user grant and, before the other first-boot commands, installs and validates
`/etc/sudoers.d/010_<username>-nopasswd`, matching the Raspberry Pi OS
raspi-config **Admin Password disabled** setting. A non-interactive sudo check
reports a boot error if the grant is ineffective. Other users' grants are left
alone; the toolkit's `network-console` user does not receive unrestricted sudo.
The example and legacy Pi cloud-init configs also default to passwordless sudo.
SSH password authentication and root SSH access remain separate settings.
Protect administrative private keys: anyone holding one has root-level access.

### Misc conveniences and extra packages

For Pi 5, Pi 4 and Pi 3B+ images, **Misc** offers two opt-in conveniences:

- **Neovim with sensible defaults** installs the distribution's `neovim` package
  and a plugin-free `~/.config/nvim/init.vim` for the configured administrative
  user. It enables syntax/filetype support, line numbers, four-space indentation,
  smart-case searching, convenient splits and private persistent undo storage.
  Existing `init.vim` or `init.lua` (including symlinks) is preserved. No plugin
  downloads, editor alternatives or shell defaults are changed.
- **Everyday CLI tools** installs `tmux`, `ripgrep`, `fd-find`, `fzf`, `jq`,
  `unzip` and `bash-completion`. Debian/Ubuntu names the fd executable `fdfind`.

Both choices default off and are reusable through saved SD option templates.
They apply to newly provisioned images, not automatically to already-running
nodes. Network Toolkit keeps its separate diagnostic-package controls and does
not expose or apply these general conveniences.

**Packages and First-Boot Commands > Package List** now adds packages to the
rendered cloud-init package list alongside the profile defaults; duplicate names
are removed. Use Debian package names only, without versions, URLs or command
options. Package installation uses the existing NTP-aware APT hook; unavailable
packages are reported as cloud-init errors. This fixes the previously
metadata-only Package List control.

**Snap Packages** (Ubuntu UEFI installers and Playbook Server USBs only) installs
snaps by name; append `:classic` for snaps that need classic confinement, such
as `code:classic`. Channels, versions and command options are rejected.
Installers emit autoinstall `snaps:`; Playbook Server images use cloud-init's
`snap` module (`CLOUD_INIT_SNAP_PACKAGES` on the command line) and add `snapd`.
Pi and Network Toolkit images do not offer snaps.

Rocky UEFI installers take **RHEL/Rocky Packages** instead of the apt Package
List; names go straight into Kickstart `%packages` without translation, so use
the RPM names (for example `nfs-utils`, `python3-devel`).

### Network Toolkit (Pi 3B+)

Select **Network Toolkit (Pi 3B+)** in the SD Profile selector. This is a separate
`network-toolkit` class, not a K3s role. It uses the pinned, checksum-verified
Raspberry Pi OS **Trixie Lite 64-bit** image (which supports cloud-init), forces
Standard distribution, and installs no desktop, Docker, K3s or Telegraf.
The ARM64 browser terminal (`ttyd` 1.7.7) is installed from its pinned upstream
release with SHA-256 verification because the Pi OS Trixie repositories do not
provide the package. Imaging and Node Ops use the same URL and checksum.
Do not substitute legacy Bookworm images, which lack this first-boot workflow.

Its cloud-init panel shows only Toolkit, Extra Network Diagnostic Tools, Identity and Locale, administrative
Access, Tailscale, and Boot Reporting and Updates. Generic Wi-Fi, K3s, package
bootstrap and hardening sections are omitted. Redundant SSH/firewall, routing,
MOTD and Telegraf controls are hidden; the appliance enforces its own defaults.
The Tailscale join key is explicitly required, even with Funnel turned off.

**Extra Network Diagnostic Tools** accepts optional comma-separated Debian package
names, such as `iperf3, iputils-tracepath, whois, strace`. These are added to the
standard toolkit packages on first boot and can be saved in SD templates.
Leave blank to preserve the base package set. Only use packages available in the
image's configured repositories; unavailable packages fail cloud-init installation.
This does not grant the browser terminal any additional sudo permissions.
For command-line imaging, set `CLOUD_INIT_TOOLKIT_EXTRA_PACKAGES` to a
space- or comma-separated package list.

The profile-specific form requires:

- Wi-Fi SSID, password and country code for the `wlan0` uplink.
- A long, unique, randomly generated password for the `operator` browser login.
  The SD form hashes it with SHA-512 crypt before saving or preparing media;
  only the hash is retained in the browser session's private server-side storage.
  Use the portal over HTTPS or a trusted local connection when entering credentials.
  For CLI imaging or Node Ops, still supply a hash from `openssl passwd -6 -stdin`.
- A preauthorized Tailscale auth key in the Tailscale section, authorized for
  **`tag:network-toolkit`**. This class uses only that tag, not the rack tags.
- A non-root administrative user and SSH public key for private management.

**Optional Pi 3B+ case display (SD imaging only).** Select one OLED option
and keep the configured `operator` password as usual. Both logins use
the same restricted terminal and shared session limit.
Funnel remains a separate opt-in. Use only in a physically controlled location:
anyone who can see the panel can read the current web login.

Disconnect power and remove UPS cells before wiring. For the **four-pin
Hosyond B09T6SJBV5**, select I2C (`CLOUD_INIT_TOOLKIT_OLED_I2C=true` for CLI).
Wire by label: VCC to 3V3 (pin 1), GND to pin 6, SDA to BCM2 (3), SCL to
BCM3 (5). The image enables I2C1 and loads i2c-dev. Confirm the 128x64 SSD1306
uses address `0x3C` and the UPS does not use that address. The service does
not scan the bus. If display initialization fails, `operator` still works.

For the **seven-pin SPI** option (`CLOUD_INIT_TOOLKIT_OLED=true` for CLI),
connect VCC to 3V3 (pin 1), GND to pin 6, DIN to BCM10 (19), CLK to
BCM11 (23), CS to BCM8 (24), DC to BCM25 (22), RES to BCM24 (18). Check the
UPS header, pin conflicts and module voltage before connecting. The SD writer
enables SPI0. SPI has no presence detection: check the display locally.

`rack-toolkit-oled.service` starts alongside the toolkit, generates a new
20-character password on every service start (including reboot), and keeps
only the SHA-512 crypt login file in `/run/rack-toolkit-oled/display`.
No generated password is sent back to Playbook. The panel continuously shows `display`,
the password, wlan0 IPv4/status, ttyd child count (open terminal shells) and
configured HTTPS Funnel hostname (long names page every four seconds). This is
not an external reachability test. `off` means no matching Funnel rule;
`unavailable` means a status query failed. Use private SSH to inspect
`systemctl status rack-toolkit-oled` or restart it to rotate the password.
Stopping the service removes the temporary hash and blocks new `display`
logins without affecting `operator`; existing terminal
connections are not revoked. This is not a Linux user password.

If Delta loses Tailscale registration and cannot be reached over SSH, attach
its SD card to a Linux host. From the repository root, run
`sudo bash scripts/network_toolkit_reauth_sd.sh /dev/sdd2`, replacing `/dev/sdd2`
with the card's unmounted ext4 root partition. Enter a new preauthorized,
non-ephemeral `tag:network-toolkit` key at the hidden prompt. Return the card
to Delta and boot it. The helper removes the stored key after a successful join.

Before booting a Pi 3B+, use a reliable 5 V / 2.5 A supply (more USB equipment may
need a powered hub). The Wi-Fi form supports personal WPA/WPA2 PSK networks,
not enterprise EAP credentials or captive-portal login. Verify that the callback
URL is reachable from the Pi's Wi-Fi or tailnet, not a loopback address on the
imaging machine. Ethernet is for equipment, not the internet uplink; keep its
device subnet separate from Wi-Fi. Use a USB serial adapter with the electrical
standard your equipment requires.

Check power with `sudo vcgencmd get_throttled`: bit 0 indicates active
undervoltage and bit 16 records earlier undervoltage. Correct the supply/cable
and peripheral load before provisioning; software cannot remedy voltage drops.
Pi package updates wait for NTP through an APT pre-update hook; HTTPS installers
also wait for synchronization. No network/time wait runs in `bootcmd`: Raspberry
Pi OS runs that stage before sysinit, D-Bus and NetworkManager, so waiting there
blocks the services needed for synchronization. A timeout is reported explicitly.
Toolkit setup corrects the image's Netplan file permissions and removes the
`netplan_nm_patch` cloud-init entry only when that module is absent. The next boot
then avoids the missing-module warning. Persistent journals are capped at 16 MiB
so failures survive a restart without unbounded SD-card logging.

If a reset leaves zero-byte rack scripts/configuration while the boot partition's
user-data still contains their full content, inspect `/var/lib/cloud/instance/sem/`:
once-per-instance markers can survive while the installed data does not. Cloud-init
then skips those modules on subsequent boots; repeatedly booting the same damaged
card will not repair it. Preserve the logs, correct power/card/reader faults, and
reimage through the verified flash path. Missing journals or an absent final-stage
callback alone do not identify the reset trigger. In particular, the earlier
`0x50005` power report means both current and historical undervoltage/throttling,
not merely insufficient power for USB peripherals.

The **Publish authenticated terminal** checkbox is off by default. Before enabling
it, enable MagicDNS and HTTPS in the tailnet, use the Tailscale ACL planner's
**Network Toolkit Funnel permission** checkbox, and apply its generated policy.
Funnel exposes HTTPS 443 to the authenticated loopback nginx proxy on 7681;
ttyd itself listens only on loopback 7682. The browser terminal runs as
`network-console`, with serial access but no general-purpose sudo. Only
the dedicated Ethernet configuration and bounded packet-capture helpers are allowed.

Each browser tab opens its own shell. **Concurrent browser terminal sessions**
(`toolkit_max_clients`, CLI `CLOUD_INIT_TOOLKIT_MAX_CLIENTS`) defaults to 5 and
accepts 1-10; ttyd refuses extra connections, which show "Press ⏎ to Reconnect",
without dropping existing sessions. Node Ops and the role restart the terminal
when this changes, which closes open sessions. Each session starts with a
coloured banner (`rack-toolkit-shell`) showing the node, addresses, sessions in
use and serial adapters; set `NO_COLOR` to disable colour.
OpenSSH password and root logins and forwarding are disabled; the firewall allows
inbound SSH only over Tailscale. If Tailscale SSH is enabled, it handles port 22
on the tailnet separately from OpenSSH: its authentication and forwarding behavior
are governed by Tailscale, not `sshd_config`. Verify the tailnet SSH policy and
forwarding behavior independently. No router port-forward is needed.
Funnel is public, not tailnet-authenticated: anyone on the internet can reach
the login prompt. Follow your organization's policy before publishing it.

Node Ops also accepts an explicit `tag:shared` override in the Tailscale module
when the auth key and existing tailnet policy use that tag. Imaging still defaults
to `tag:network-toolkit`; the ACL planner's toolkit Funnel rules target that default
tag. A shared-tag node needs its existing policy to permit SSH and, if enabled,
Funnel. Routing and exit nodes remain disabled.

`eth0` is dedicated to equipment, uses link-local addressing initially, and never
provides a default route. USB serial adapters appear under `/dev/serial/by-id/`
(or `/dev/ttyUSB*` and `/dev/ttyACM*`). The browser terminal has `dialout`
access, so run `screen` or `picocom` without sudo. Passwordless sudo permits
only the toolkit's network and capture helpers and the exact serial directory
listing shown below; it does not grant general root access.

```bash
ls -l /dev/serial/by-id/
sudo /usr/bin/ls -l -- /dev/serial/by-id/
screen /dev/ttyUSB0 9600
picocom --baud 9600 --flow n /dev/ttyUSB0
sudo rack-device-network show
sudo rack-device-network static 192.168.1.2/24
ping 192.168.1.1
ssh admin@192.168.1.1
sudo rack-device-capture
```

Choose a device subnet that does **not** overlap your Wi-Fi uplink or Tailscale;
the helper rejects Tailscale-range overlap and prefixes wider than /8.
Serial baud/flow settings depend on the equipment. Use the appropriate
USB serial adapter (RS-232 versus TTL); GPIO UART is not enabled by this class.
Telnet and TFTP clients are included for legacy equipment, but transmit data
without encryption: use them only on an authorized, isolated device connection.
Packet capture is restricted to `eth0`, 60 seconds or 1000 packets.

Callbacks retain `profile: network-toolkit` and discover nodes in
`network_toolkit_active`. Node Ops defaults to Baseline, Tailscale and Network
Toolkit only. The Network Toolkit module reuses the same credential hash and
Funnel toggle; Wi-Fi is boot-only and can be changed privately with `nmcli`.
Saved SD templates retain the class and non-secret settings. Wi-Fi passwords,
browser hashes and join keys are retained privately for the saving browser session
and restored as masked inputs; other browser sessions must supply their own.
Treat the flashed card's boot files as sensitive; Wi-Fi and join credentials
are necessarily present there during first boot.

To manage an existing appliance, add it under `network_toolkit_active` in inventory
with its Tailscale address and non-root administrative user. Check then apply the
Network Toolkit module after entering its hash. The role deliberately changes
Ethernet and enforces private SSH; do not use it on a general-purpose Pi or an
existing cluster member. Reimage a former cluster node only after safely removing
it from the cluster.

Inspect `systemctl status rack-toolkit-terminal rack-toolkit-funnel` and
`tailscale funnel status` over private SSH. The public URL is the node's
`https://<hostname>.<tailnet>.ts.net/`. Disable publication with
`sudo systemctl disable --now rack-toolkit-funnel.service` (or clear the toggle
and apply the module). The proxy/terminal remain local. Failed Funnel policy
authorization or terminal setup is reported by systemd/cloud-init; publication
is not replaced with an unauthenticated fallback.

## Source of Truth

- Hardware Monitor reads the shared source-of-truth payload and surfaces callback hardware, certificate, and monitor state.
- Node Ops reads the same source-of-truth payload and renders callback/hardware/cert context alongside provisioning state.
- The shared payload is exposed at `GET /api/state/source-of-truth`.

## Key APIs

- `GET /health`
- `POST /api/sd/prepare`
- `GET /api/sd/jobs/<job_id>`
- `GET /api/cloud-init/events`
- `POST /api/cloud-init/callback`
- `GET /api/state/source-of-truth`
- `GET /api/sd/options-profiles`
- `POST /api/sd/options-profiles`
- `POST /api/sd/options-profiles/session` — remember `name` and/or `ssh_key_name` in the current browser session. GET templates returns that session's `selected_profile`, `ssh_key_name` and masked credential indicators.
- `DELETE /api/sd/options-profiles/<name>`
- `GET /api/nodes/summary`
- `GET /api/nodes/archive` — archived nodes and timestamps
- `PUT /api/nodes/<name>/archive` — `{"archived": true}` hides a known node; `false` restores it
- `POST /api/nodes/stale/prune` — retired, returns HTTP 410 without deleting data
- `GET /api/nodes/boot-log-hosts` — active nodes and retained-log hosts, with archive status
- `POST /api/nodes/<name>/boot-logs/fetch` — optional `{"route_id": "callback"}` selects a current connection-profile ID, not an arbitrary client-supplied address. No payload keeps the existing automatic strategy. Archived nodes reject collection.
- `POST /api/nodes/provision`
- `POST /api/openwrt/uci` — `{"node": "<openwrt node>", "port": 22}` returns allowlisted, read-only UCI `facts` and display-ready `sections` over key-based SSH
- `GET /api/nodes/live-config?node=<name>&module=<id>` — reads that module's current settings off the node over SSH (never secrets); a failed read is `ok: false` with the reason, not an HTTP error. With optional NetBox sync, successful applies also record a limited, non-secret subset of submitted inputs in the device's local config context; see [NetBox sync](../docs/netbox.md#applied-node-configuration).
- `POST /api/nodes/module-presets` — name a saved configuration (`id`, `name`) or save a node's current inputs under a name (`node`, `module`, `name`)
- `POST /api/nodes/module-presets/load` — fill a node's module inputs from a source (`preset:<id>`, `node:<name>`, `sd:<profile>`)
- `DELETE /api/nodes/module-presets/<id>`
- `POST /api/ssh/generate`
- `GET /api/ssh/keys`
- `GET /api/ssh/public/<key_name>` — plain-text public key for verified first-boot SSH setup
- `/api/kubernetes/*` and `/api/helm/*` exist only with the kubernetes module:
- `GET /api/kubernetes/summary` — nodes, pods and Longhorn readiness
- `GET /api/kubernetes/tailscale-operator` — Tailscale operator release, readiness, API proxy mode/URL and the `tailscale configure kubeconfig` command (never OAuth values)
- `POST /api/kubernetes/tailscale-operator` — `{"confirm": true, "hostname", "proxy_mode": "auth"|"noauth", "client_id", "client_secret", "readers_binding"}` installs or upgrades the operator; credentials are optional on upgrade
- `GET /api/helm/configurations` — saved Helm configurations and the included example
- `POST /api/helm/configurations/import` — import a public GitHub chart and its default values
- `PUT /api/helm/configurations/<id>` — save edited values, release, namespace and configuration name
- `POST /api/helm/configurations/<id>/preview` — render saved values without changing the cluster
- `POST /api/helm/configurations/<id>/deploy` — explicitly install or upgrade the saved configuration

## Data Files

- `callback_site/data/callbacks.jsonl` — callback event log
- `callback_site/data/image_cache/` — local image cache
- `callback_site/catalogs/image_catalog.yml` — source image catalog
- `callback_site/data/node_provisioning.json` — node profiles and saved inputs
- `callback_site/data/module_presets.json` — remembered and named module configurations (contains secrets; git-ignored)
- `callback_site/data/sd_option_profiles.json` — reusable cloud-init option templates
- `callback_site/data/sd_profile_sessions/` — private browser-session selection and credential records; protect this directory and backups
- `callback_site/data/ssh_keys/` — generated SSH key material
- `callback_site/data/node_reports/` — stored hardware-report payloads
- `callback_site/data/boot_logs/` — boot logs pulled from nodes, one folder per node
- `callback_site/data/archived_nodes.json` — reversible archive registry; all other records remain in place
- `callback_site/data/helm_configurations.json` — Helm configurations and last submitted inputs (may contain secrets; git-ignored)

## Testing

Run the project test suite from the repo root.
Install `callback_site/requirements-styles.txt` above first; the suite verifies
that checked-in CSS matches its Sass sources.

```bash
cd /home/jdizzle/Playbook
.venv/bin/python -m unittest discover -s callback_site/tests -t callback_site/tests
```

For a broader validation pass, use:

```bash
./scripts/validate_callback_site.sh
```

## Deployment Notes

### Docker Compose

Docker Compose is the standard application runtime on Linux and Windows.
Keep the Python virtual environment for development/tests, not a second live
server. From the repository root, build and start the callback site:

```powershell
docker compose up --build -d
docker compose ps
```

The container uses Gunicorn with one worker because background job status is
process-local; threads handle concurrent requests within that worker.
Open http://127.0.0.1:8091/ for first-time account setup and Imager.
The host binds this portal port to localhost by default; set
`CALLBACK_ADMIN_BIND=0.0.0.0` in `.env` to expose it to a trusted LAN.
Port `8088` remains available to nodes for callbacks and other node-only
endpoints. Container port `8089` is published as the portal's host port
`8091`; it is separate from the host flasher's own port `8089`. View the app log with
`docker compose logs -f callback-site`; stop it with `docker compose down`.
To use a different host port, set `CALLBACK_PORT` before starting Compose
(for example, `$env:CALLBACK_PORT=9821` in PowerShell).
The `callback-site-data` Docker volume keeps catalog pulls, callbacks, node
reports, SSH keys, and operator edits across image rebuilds and container
recreation. Compose explicitly uses `playbook_callback-site-data`, preserving
the existing deployment's volume. `docker compose down` leaves that volume intact; do not add `-v`
if you want to keep its data.

**Existing host deployments:** stop the host Python server before publishing
the same port. Back up `callback_site/data/` and copy its contents into the
Compose data volume before the first start, preserving private key/session
permissions and assigning ownership to container UID/GID `10001:10001`.
Rewrite saved absolute paths under the old data directory to `/data` (for
example image-history `download_path` and SSH archive `archive_path`); copying
files alone does not make host paths usable inside the container. Keep the
original host data until the migrated UI and a container recreation are verified.
Never bake data, logs or keys into the image.

On Linux with Docker Desktop, start it with
`systemctl --user start docker-desktop` and use the `desktop-linux` Docker
context. Enable its user service if it should start at login. With Docker
Engine, use its system service and default context instead; do not run both
engines for this application.

For nodes to call back to this site, configure their callback URL with the
Windows host's LAN IP and port, not `127.0.0.1`. Docker Desktop publishes the
web port; Windows Firewall may also need to allow inbound connections on that
port. The default deployment does not pass physical USB/SD-card devices into
the container; hardware access needs an explicit setup (below). The host's
Tailscale daemon is not passed in either; tailnet addresses come from resolving
nodes' MagicDNS names when the host's DNS answers them. Keep the site on a trusted network; it is not intended for direct
public-internet exposure.

<a id="nvme-boot"></a>
### 🚀 Booting a Pi 5 from NVMe

The same cloud-init image boots from NVMe. Nothing in the provisioning assumes
an SD card.

1. **Flash the NVMe.** Put it in a USB enclosure and flash it like an SD card:
   the host flasher lists USB-attached disks. On the SD form (Pi 5), tick
   **This is an NVMe boot disk**. Also tick the PCIe options when the adapter is
   not a HAT+ (`dtparam=pciex1`), and optionally `pciex1_gen=3`.
   With the NVMe option, the flasher partitions the disk for Longhorn ahead of time:

   ```text
   [1 boot][3 longhorn ....................][2 root, NVMe root size (64 GiB)]
   ```

   Pi OS grows root to the end of the disk on first boot, so root is moved
   there; the resize then has nothing to do. Root keeps partition number 2, so
   `root=PARTUUID=…-02` still matches. Partition 3 is formatted ext4 and labelled
   `longhorn`. A disk too small for root plus 16 GiB keeps the standard layout.
   Leave the option off for SD cards; the flasher refuses `mmcblk` targets.
2. **Let the firmware find it.** Run this once per Pi, from a booted OS:
   `sudo rpi-eeprom-update -a`, then `sudo rpi-eeprom-config --edit`. Set
   `BOOT_ORDER=0xf416` to try NVMe first, then SD, then USB; recent firmware's
   default `0xf461` tries SD first and still falls back to NVMe. A non-HAT+
   adapter also needs `PCIE_PROBE=1`. Reboot to apply.
3. **Remove the SD card** (or leave it blank) so the old SD install does not boot first.
4. **Boot.** The node calls home and is provisioned like any other. The etcd
   SD-card guard passes because `/var/lib` is on NVMe. With the NVMe option,
   Longhorn's `auto` mounts the `longhorn` partition. Without it, Longhorn uses a
   directory on the boot NVMe (see [Longhorn Notes](#longhorn-notes)).

> 🧭 A Pi 4 can only boot "NVMe" through a USB adapter, where it shows up as
> `/dev/sda`. Longhorn refuses it as not NVMe.

### SD/USB flashing from Docker (host flasher)

Select the intended removable device and confirm the overwrite. Imager
checks its identity again before submission; the flasher rechecks it immediately
before writing, using Linux's disk sequence to detect replugging. System and
swap disks are excluded. If discovery fails or the device changes, select and
confirm it again. The host must provide `/sys/class/block/*/diskseq`; existing
host-flasher installations must be restarted after updating.

The container cannot see host SD cards or USB drives; under Docker Desktop it
runs inside a VM. SD preparation is therefore delegated to a small host agent,
`callback_site/sd_flasher.py`. It is standard library only, runs as root, and
serves a token-authenticated JSON API on `127.0.0.1:8089`. Imager keeps
all validation, templates and secrets. The agent lists only removable disks
and only runs `scripts/prepare_sd_cloud_init.sh` against a disk it currently
lists, with `CLOUD_INIT_*` options only. It never accepts commands, arbitrary
paths or host environment overrides.

```bash
scripts/run_sd_flasher.sh install   # systemd service, survives reboots
docker compose up -d --force-recreate callback-site   # first time only, loads the token
```

`scripts/run_sd_flasher.sh` (no argument) runs the agent in the foreground
instead; `status` and `uninstall` manage the service. The first run creates
`.local/sd-flasher.env` (mode 0600, gitignored). Compose loads it into the
portal and points `SD_FLASHER_URL` at `http://host.docker.internal:8089`;
set `SD_FLASHER_URL=` to disable delegation. When the agent is unreachable, the
Imager shows the reason next to the device picker instead of an empty list.

The agent uses its own image cache, `callback_site/data/image_cache` (the
native deployment's cache; override with `SD_FLASHER_IMAGE_CACHE_DIR`). Catalog
images missing there are downloaded and verified by the script; custom library
files must be copied there by name. It decompresses into
`/var/tmp/playbook-sd-flasher` (`SD_FLASHER_WORK_DIR`), so leave room for a full
image. Because it runs on the host, the K3s server default is the host's LAN
IP, not the container's. Anyone who can edit this checkout can change code
that runs as root, so keep the checkout owned by a trusted admin.

With native Docker Engine, `host.docker.internal` maps to the bridge gateway, so start the
agent with `--bind` set to that gateway address (for example `172.17.0.1`), not
loopback; the token still guards every request.

`compose.sd-flasher.yaml` sketches a privileged containerised flasher for
unrestricted native Engine hosts, the step towards a Kubernetes one-shot Job.
It is **unsupported and unvalidated**. It cannot work under Docker Desktop, the
image lacks `parted`, `udev` and `xz`, and it mounts the host's `/dev`. Use it
only for experiments on a dedicated machine.

### USB devices, WSL and Docker

Boot-log routes are **network SSH routes**, not USB transports. Passing through a
USB serial adapter or card reader does not create a node connection profile.
Base Compose intentionally remains non-root, unprivileged and device-free.
No USB attachment or host configuration is performed automatically.

**Windows / Docker Desktop:** a Windows drive letter, COM port or USB device is
not a Linux `/dev` device. First follow Microsoft's
[WSL USB guide](https://learn.microsoft.com/en-us/windows/wsl/connect-usb).
Install `usbipd-win`, keep a WSL 2 shell open, identify the intended device with
`usbipd list`, then share only its bus ID using an elevated PowerShell:

```powershell
usbipd bind --busid <BUSID>
```

Attach from ordinary PowerShell with `usbipd attach --wsl --busid <BUSID>`.
Verify the device inside WSL using `lsusb` and, for storage, `lsblk`; device
drivers must exist in that Linux kernel. While attached, Windows cannot use
the device. Detach using `usbipd detach --busid <BUSID>` before returning it to
Windows. Restrict the USB/IP firewall rule to trusted hosts.

WSL visibility alone does **not** prove visibility to the Docker daemon.
Docker Desktop has its own Linux environment: follow Docker's
[USB/IP instructions](https://docs.docker.com/desktop/features/usbip/) and verify
the device there before adding a container device mapping. That procedure uses
a separate privileged attachment helper which must stay running; do not give
the portal those privileges. Docker does not guarantee support for every
USB device. No physical Windows USB/card-reader setup has been validated here.

**Native Linux Docker:** once the intended device exists on the daemon host,
an operator-managed Compose override can expose only that device. For a serial
adapter, resolve its stable `/dev/serial/by-id/...` symlink to the current device
and use its numeric device-group ID:

```yaml
services:
  callback-site:
    devices:
      - "${USB_DEVICE:?Set the verified Linux device path}:/dev/ttyUSB0:rw"
    group_add:
      - "${USB_DEVICE_GID:?Set the numeric device group ID}"
```

Combine that override with base Compose (and the Kubernetes override if used).
Recheck identity after unplug/replug; `/dev/ttyUSB0` and `/dev/sdX` names can be
reassigned. Device mappings grant access but do not install a serial console
or add a USB transport to this app.

For an SD reader, exposing the whole verified block device is only one
prerequisite: the existing flashing workflow also needs privileged mount/write
operations and access to partition devices. The default non-root image is
**not a validated SD flasher**, and `--device` alone does not fix that. Use the
host flasher above rather than making the web app
privileged. Unmount the intended card on the host, verify size/model/serial,
and never expose a system disk or mount the host's entire `/dev` into the app.

<a id="optional-modules"></a>
### 🧩 Optional modules

`PLAYBOOK_MODULES` (comma separated) turns on optional parts of the portal;
an unknown name stops startup rather than being ignored. Today there is one:

| Module | Adds | Needs |
| --- | --- | --- |
| `kubernetes` | `/kubernetes`, `/api/kubernetes/*`, `/api/helm/*` | A kubeconfig (`KUBECONFIG`, `~/.kube/config`, the local K3s file) or in-cluster ServiceAccount credentials. |

With Compose, `compose.kubernetes.yaml` enables it together with the kubeconfig
mount; `scripts/connect_k3s_kubeconfig.sh` records that overlay in `.env`.
K3s provisioning (SD prep, Node Ops roles, join tokens) is core and works
without the module.

`K3S_API_ENDPOINT` sets the join address written into new nodes' K3s configs.
In a multi-server cluster any server works; pick one that new nodes can reach
over Tailscale, or a [fixed address in front of every server](#api-high-availability).
Nodes can still override it per profile.

<a id="helm-chart"></a>
### ⎈ Running the portal on Kubernetes

Once a cluster exists, the portal can run in it from [charts/playbook](../charts/playbook/):

```bash
docker compose build                       # or push the image to a registry
docker save playbook-callback-site | sudo k3s ctr images import -   # on the node that will run it
helm dependency build charts/playbook
helm upgrade --install playbook charts/playbook -n playbook --create-namespace \
  --set callbackPublicUrl=http://<node-ip>:<nodePort>/api/cloud-init/callback \
  --set modules={kubernetes}               # omit for a core-only install
kubectl -n playbook port-forward svc/playbook-admin 8091:8089
```

The chart runs one replica (state lives on one ReadWriteOnce volume, kept on
uninstall), exposes node callbacks through a NodePort and keeps the portal
on ClusterIP. With the kubernetes module it binds the portal's ServiceAccount to
`cluster-admin` (it deletes nodes and installs charts); set
`rbac.clusterAdmin=false` to bind your own role. Without the module, no token
is mounted. `flashHelper.enabled=true` adds the [flash helper](../charts/flash-helper/).
Build `KUBERNETES_TOOLS=false` (`docker compose build --build-arg KUBERNETES_TOOLS=false`)
for a smaller core-only image without kubectl and Helm.

The chart does not copy existing Compose data; move `/data` from the
`playbook_callback-site-data` volume yourself, as for a host migration.

<a id="linux-k3s-and-the-kubernetes-dashboard"></a>
### Linux K3s and the Kubernetes page

The sidebar's **Kubernetes** page uses the kubeconfig mounted into the portal;
it does not automatically connect to the host's K3s or make physical Pis part
of Docker Desktop's cluster. On a Linux host running the K3s server, the
following helper exports its kubeconfig, rewrites the API endpoint to a
container-reachable host address, records the Compose overlay in `.env`,
recreates the portal, and checks the connection:

```bash
scripts/connect_k3s_kubeconfig.sh
```

The helper uses `sudo` to read `/etc/rancher/k3s/k3s.yaml`; set `K3S_API_HOST`
if the detected host address is not suitable. The chosen address must be in the
K3s API certificate's SANs and reachable from the container. The generated
`.local/kubeconfig` grants cluster access: it is ignored by Git and mounted
read-only, but still needs to be readable by the container's non-root user.
The helper uses a private `.local` directory with a readable kubeconfig file;
protect the file and any copies as credentials.

For manual starts or rebuilds, keep the overlay and check from inside the
container:

```bash
docker compose -f compose.yaml -f compose.kubernetes.yaml up --build -d
docker compose -f compose.yaml -f compose.kubernetes.yaml exec -T callback-site \
  kubectl --request-timeout=10s get nodes -o wide
```

`Ready` workers do not become control-plane or etcd nodes merely by appearing
in the cluster. See the [Linux K3s setup](#linux-k3s-and-the-kubernetes-dashboard)
before changing a node's role.

<a id="etcd-snapshots"></a>
#### 💾 etcd snapshots

K3s snapshots etcd on every server (every 12 hours, keeping 5) into
`/var/lib/rancher/k3s/server/db/snapshots`, on the same disk as etcd itself.
The Kubernetes module's control-plane inputs set the schedule, the retention and
an optional S3-compatible target that is not part of the cluster (AWS S3,
Backblaze B2, Cloudflare R2, or the [S3 backup target](#backup-target) module),
so a lost node or SD card does not take the backups with it. Use the same
settings on every server. The S3 secret key is redacted in run records. Restore
with `k3s server --cluster-reset --cluster-reset-restore-path=<snapshot>` on one
server (add the `--etcd-s3-*` flags to restore from S3), then rejoin the others.

Existing K3s clusters can enable encryption of Kubernetes Secrets at rest with
the version-specific [K3s HA secrets-encryption procedure](https://docs.k3s.io/cli/secrets-encrypt).
This is a cluster-wide migration, not a per-node checkbox: first verify quorum,
DNS and backups, preserve the encryption configuration securely with restore
material, and restart servers one at a time as directed by K3s. Verify matching
encryption hashes and completion of reencryption. Encryption does not protect
Secrets from authorized API clients or replace RBAC and backups. Do not enable
Imager's first-boot security baseline on a single server in an
unencrypted cluster.

<a id="backup-target"></a>
#### 🗄️ S3 backup target (small office)

The **S3 Backup Target (Garage)** Node Ops module turns a Pi 5, Pi 4 or x86_64
node into a single-node [Garage](https://garagehq.deuxfleurs.fr/) S3 store under
Docker (`garage.service`, data in `/srv/garage` by default). Put it on a node
that is not a K3s server (a worker such as delta, or a NAS-like box), ideally
on its own disk. It listens on the node's Tailscale IP, port 3900, over plain
HTTP; WireGuard encrypts the traffic.

1. Make keys: `echo GK$(openssl rand -hex 16)` (access key ID) and
   `openssl rand -hex 32` (secret). Garage will not start if the secret of an
   existing key changes, so the role refuses to swap keys; keep them safe.
2. Apply the module to the backup node. It creates the bucket
   (`k3s-etcd-snapshots` by default).
3. On every K3s server, set the Kubernetes module's etcd inputs: endpoint
   `<backup-node-tailscale-ip>:3900`, the bucket, region `garage`, **Plain HTTP
   endpoint** ticked, and the two keys. Apply servers one at a time: each one
   restarts K3s.
4. Check with `sudo k3s etcd-snapshot save` then `sudo k3s etcd-snapshot ls` on a
   server; the S3 copy is listed with its `s3://` location.

<a id="api-high-availability"></a>
#### 🔗 One API address for every server

Nodes join through `K3S_API_ENDPOINT` and the portal talks to the server in its
kubeconfig. With several servers, either one is a single point of failure for
new joins and for the portal, even though the cluster keeps running (agents
balance across every server once joined). `compose.k3s-api.yaml` adds a
`k3s-api` HAProxy TCP load balancer in front of every server:

```bash
K3S_API_SERVERS=auto scripts/connect_k3s_kubeconfig.sh
```

`auto` lists the control-plane nodes' addresses (or give
`host:port,host:port,...`). The helper points the portal's kubeconfig at
`https://k3s-api:6443` with `tls-server-name: kubernetes.default`, a name every
K3s serving certificate already carries, and records `K3S_API_SERVERS` and the
overlay in `.env`. The balancer is published on `127.0.0.1:7443`
(`K3S_API_BIND`, `K3S_API_PORT`).

To join new nodes through it too, publish it on this host's Tailscale IP
(`K3S_API_BIND=100.x.y.z`), add that address to every server's **Extra API
addresses (tls-san)** in the Kubernetes module (each server restarts K3s), then
set `K3S_API_ENDPOINT=https://100.x.y.z:7443`. The balancer lives with the
portal, so it removes the dependency on any one K3s server, not on this host.
Running the portal in the cluster ([chart](#helm-chart)) avoids the kubeconfig
entirely: it uses the in-cluster `kubernetes` Service.

### Helm configurations and Tailscale workloads

The Helm selector stays visible while the editor is collapsed. Selecting a
saved configuration or an included example opens the editor. Examples include
the Grafana Alloy collector and the community n8n chart; import, edit, save and
preview before explicitly deploying. Alloy is not an LGTM backend: configure
its pipelines and destinations in the chart values. Configure n8n's external
URL and webhook settings for its chosen HTTPS address. Charts with external
dependencies need a committed `Chart.lock`; vendored dependencies are supported.
New imports snapshot the chart and its resolved dependencies together, so
preview and redeployment reuse the same bytes. Existing configurations retain
their original behavior until refreshed. **Refresh chart source** explicitly
fetches the latest GitHub default-branch commit or the current bundled chart
and its locked dependencies while preserving values, release and namespace.
It does not deploy. Preview and review changes before deploying; the previous
snapshot is retained, but rollback is not automated. **Check release** reads
the current Helm status rather than relying on the last submission record.
Image tags may still be mutable, and refreshed chart versions can change
resources or storage; back up data and review carefully.

Bundled charts are distributed with Playbook and imported as
content-verified snapshots, so saved configurations remain reproducible across
Playbook upgrades. Imported charts show `PLAYBOOK_GUIDE.md` or, if absent,
their `README.md` as untrusted plain text; charts without either show a notice.
Reimport an older configuration to pick up a guide.

The bundled **Headlamp (Kubernetes web UI)** option installs upstream Headlamp
only when explicitly deployed after the cluster is ready. Its wrapper pins the
upstream Helm dependency with a `Chart.lock`; import/refresh downloads and
snapshots that dependency. It defaults to a private ClusterIP Service, no ingress or storage,
and no cluster-admin binding or login bypass. The included guide covers local
port-forwarding, an optional read-only login account, and private Tailscale HTTPS
access. Headlamp settings are nested under `headlamp:` in the values editor.
Login tokens must not be stored in Helm values. This is separate from Playbook's
Kubernetes page and replaces the archived upstream Kubernetes Dashboard.

Servarr and Dockerbot are no longer managed here. Existing saved Servarr or
Dockerbot configurations remain visible but cannot be edited or deployed;
removing these integrations does not change cluster resources or data.

An optional **Tailscale workload exposure** section uses an installed, ready
operator. Save and preview with exposure Off to find a rendered Service name,
then enter that name and a Tailscale hostname. Charts without a Service cannot
use this exposure. HTTPS creates a Helm-managed Tailscale Ingress using the
Service's TCP port; service mode exposes its TCP/UDP ports. Preview shows the resulting resources, and
deployment is still explicitly confirmed. The operator and tailnet policy
control actual reachability; API server RBAC does not protect application
traffic. Enable tailnet HTTPS certificates for HTTPS ingress.

Existing ProxyClasses, standalone proxy tags, and existing ingress ProxyGroups
can be selected. ProxyGroup tags and ProxyClass belong on the group itself;
ensure it has the required Tailscale permissions and auto-approval. ProxyGroup
service exposure changes the Service to a Tailscale LoadBalancer, which may
require recreating an existing Service. The operator tag must own custom tags.
The portal does not create ProxyClasses or ProxyGroups. Tailnet policy must
grant the intended users access to the application proxy.

### Kubernetes API over Tailscale

> **kubectl from your laptop, anywhere, with no port 6443 open to the world.**

```mermaid
flowchart LR
    Laptop["kubectl on your laptop"] -->|"https://hostname.tailnet"| Tailnet["Tailnet"]
    Tailnet --> Proxy["Tailscale operator<br/>API server proxy"]
    subgraph cluster["Cluster, namespace tailscale"]
        Proxy --> API["Kubernetes API"]
    end
    Portal["Portal /kubernetes card"] -.->|"installs the operator<br/>with Helm"| Proxy
```

The **Kubernetes API over Tailscale** card on `/kubernetes` installs the
[Tailscale Kubernetes operator](https://tailscale.com/docs/kubernetes-operator/api-server-access)
(`tailscale-operator` from `https://pkgs.tailscale.com/helmcharts`, namespace
`tailscale`) with its in-process API server proxy. It joins your tailnet as one
more device, and kubectl talks to `https://<hostname>.<tailnet>`.

#### 🛠️ One-time setup

| Step | Where | What |
| --- | --- | --- |
| 1 | `/tailscale-acl` | Tick **Tailscale Kubernetes operator**, pick the admin's access, and save the policy. This adds `tag:k8s-operator`, `tag:k8s`, and a tcp 443 grant whose `tailscale.com/cap/kubernetes` capability makes you `system:masters` (full access) or `tailnet-readers` (read-only). |
| 2 | Tailscale admin → DNS | Turn on **HTTPS certificates**. |
| 3 | Tailscale admin → Trust credentials | Create an **OAuth client** with *Devices Core*, *Auth Keys* and *Services* write scopes, tagged `tag:k8s-operator`. |
| 4 | `/kubernetes` | Paste the client ID and secret and choose **Install operator**. Upgrades can leave both blank. |
| 5 | Your laptop | `tailscale configure kubeconfig <hostname>`, then `kubectl get nodes`. The first call is slow while the proxy fetches its certificate. |

For private HTTPS apps such as Headlamp, the ACL planner also offers an opt-in
admin grant to all default `tag:k8s` proxies on tcp 443. Merge it into the
existing policy, not over it; custom proxy tags and other ports need separate
grants. Application authentication remains necessary.

> 🔐 **The secret never sticks around.** It goes into a 0600 values file for
> that one Helm run and is never saved by the portal. The chart keeps its
> own copy in a Kubernetes Secret.

#### 📊 Is it working?

The card has two panels, and only one is open at a time:

- **Live checks** opens when there's a running operator to report on.
- **Install operator** opens when there isn't. Once the operator is installed,
  this panel is titled **Reconfigure / upgrade operator**.

Open the other panel whenever you like. The 30-second refresh won't snap it
back unless the operator's state actually changes.

Live checks lead with a one-line verdict, then:

| Check | Tells you |
| --- | --- |
| **Pod** | which node it's on, uptime, restarts |
| **Tailnet** | joined or not, plus its tailnet name and node ID (read from its state Secret; keys never leave the cluster) |
| **TLS certificate** | issued yet? It stays at *Wait* until the first kubectl request. |
| **Operator logs** | startup complete, proxy listening on :443, recent errors, DNS timeouts |
| **Pod network** | whether flannel uses a Tailscale (100.x) address on every node |

The portal host can't resolve MagicDNS names, so the final proof is always
kubectl from one of your own devices.

#### 🪪 Tailnet RBAC bindings

The **Tailnet RBAC bindings** card on `/kubernetes` creates, lists, edits, and
deletes `ClusterRoleBinding`s for Tailscale identities. In auth mode, these
bindings decide what callers can do through the API proxy. Use one subject per line:
`Group tag:homelab-controller` for tagged machines or tailnet groups, and
`User alice@example.com` for a login. Only the built-in `view`, `edit`,
`admin`, and `cluster-admin` ClusterRoles can be chosen.

For example, binding **cluster-admin** to `Group tag:homelab-controller` gives
every machine with that tag full control of the cluster. It is equivalent to the
`tailscale-homelab-controller-admin` binding you'd otherwise apply by hand.

Bindings created here carry `app.kubernetes.io/managed-by=playbook`. Only those
bindings are listed or changed; system and hand-made bindings are left alone.
Kubernetes can't change a binding's role in place, so changing the role deletes
and recreates the binding.

The tag also needs a tailnet grant to `tag:k8s-operator:443` before its
requests reach the proxy.

#### 🧩 More than one cluster

Run one operator per cluster. All of them can share the same OAuth client and
the same `tag:k8s-operator` / `tag:k8s` grants, because the policy is tag-based.
Give each operator a unique **Hostname**. If a name is already taken on the
tailnet, Tailscale adds a suffix (`rack-operator-1`). The card then shows a
⚠️ row and uses the real name in its `tailscale configure kubeconfig` hint.
Exposed Services and Ingresses join as devices too, so their names must be
unique across clusters as well.

#### 🧯 When it isn't working

- **"Forbidden" or no route from the portal host.** Tagged machines (like a
  server node) don't match the `group:admins` grant. Run kubectl from an untagged device
  that belongs to the admin.
- **Pod is Running but the operator never shows up on the tailnet.** Check
  **Pod network**. If any node isn't on a 100.x address, set
  `flannel-iface: tailscale0` everywhere (see the
  [Linux K3s setup](#linux-k3s-and-the-kubernetes-dashboard)).
  Without it, a pod on a Pi can't reach CoreDNS on another node, so it can't
  log in.

**Modes:** `auth` (the default) impersonates your Tailscale identity, so
Kubernetes RBAC decides what you can do. `noauth` forwards requests as-is, for
clusters that authenticate another way. The in-process proxy is a single
replica tied to the operator; a high-availability `ProxyGroup` isn't managed
here.

### Docker Desktop Kubernetes and Helm

Enable Kubernetes in Docker Desktop and wait for its node to be Ready. From
PowerShell at the repository root, run:

```powershell
powershell.exe -NoProfile -ExecutionPolicy Bypass -File .\scripts\connect_docker_kubernetes.ps1
```

This process-only execution policy setting does not change Windows policy.
The script exports only the `docker-desktop` context to `.local/kubeconfig`
(git-ignored and excluded from the image), preserves its certificate validation,
and mounts it read-only into the callback container. These credentials have
administrative access to your local test cluster; protect the file and keep the
portal on a trusted network. No anonymous access or TLS bypass is used.
Docker Desktop may change the API port when recreating its cluster; rerun the
script to refresh the connection.

For subsequent starts and rebuilds, keep the Kubernetes override:

```powershell
docker compose -f compose.yaml -f compose.kubernetes.yaml up --build -d
```

The image includes `site.yml`, its roles, and the required Ansible collection
for Node Ops checks and applies. Validate the packaged playbook without contacting
nodes with `docker compose run --rm --no-deps callback-site ansible-playbook --syntax-check site.yml`.
Shell scripts are checked out with LF endings via `.gitattributes`, including
on Windows, so scripts copied into Linux containers remain runnable by Bash.

At `/kubernetes`, select **Hello World (NGINX)** under **Included examples**
and press **Import defaults**. The example is the official
[`helm/examples`](https://github.com/helm/examples) chart at `charts/hello-world`.
Other public GitHub repositories work the same way; if there are several charts,
enter the relative chart directory. Private repositories and automatic chart
dependency downloads are not supported in this first version.
For a native Linux deployment, install Git and Helm plus kubectl (or K3s);
the Docker image already includes the clients.

Import saves the default values and pins the repository commit. Name the
configuration, edit the release/namespace or values YAML, and **Save configuration**.
Use **Preview manifests** before **Deploy / upgrade**, which asks for confirmation.
Import, save and preview do not change the cluster. Deployment uses the mounted
context (or the local K3s kubeconfig on a Linux host), waits up to two minutes for
readiness, and retains the cluster, release, Git commit and exact submitted values.
Reopen the configuration under **Saved configurations** to customize and upgrade
the same release. Later edits do not overwrite the last submitted values.
Failed submissions are recorded as failed and may leave resources in the cluster;
they are not automatically rolled back or uninstalled.

Saved configurations persist in the existing `/data` volume, not the image.
Back up that volume separately when moving to another host; Git cannot recover
runtime configurations or credentials that were never committed.

## Release / Recreate

The repo is intended to recreate from source plus an empty appdata directory. Runtime state and generated artifacts stay out of version control, including callback events, node provisioning state, SD option profile state, node reports, SSH archives, and SSH known-host caches. The app-data directory is restricted to mode `0700`; node provisioning state is migrated to `0600` and atomic state writes default to `0600`. Manual-node passwords remain stored in that protected state. Ansible provisioning inputs are passed through a short-lived `0600` vars file that is deleted after the run, rather than placed in the process argument list.

Minimal recreate steps:

```bash
cd /home/jdizzle/Playbook
python -m venv .venv
.venv/bin/pip install -r callback_site/requirements.txt
CALLBACK_APPDATA_DIR=/home/jdizzle/Playbook/callback_site/data .venv/bin/python callback_site/app.py
```

If a deployment needs elevated startup only in specific contexts, set `CALLBACK_SITE_REQUIRE_ROOT=1`. Otherwise run normally as the unprivileged user.

## Notes

- SD writes are destructive; only target the intended device.
- The app expects a working local environment and is meant to be run on a trusted machine.
- The repository-root venv and the app-local venv are not interchangeable; prefer the repo-root venv for tests and the callback-site app run if that’s the environment you configured.
