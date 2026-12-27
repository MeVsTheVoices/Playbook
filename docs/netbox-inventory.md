# Curating NetBox inventory

Use [the optional NetBox integration](netbox.md) to seed inventory, then refine
it in NetBox. The import is fill-only: these manual refinements are not a new
automatic discovery feature.

## Verify identity before placement

Hostnames and saved locations can outlive a move. Identify the physical machine
using live hardware facts and an operator's confirmation, not its name alone.
For example, a USB reader found on one mini PC does not belong to another
similarly named PC just because its saved location looks right.

- Use Node Ops Terminal inventory or existing, trusted SSH access to check the
  model, network controllers, disks and attached USB devices.
- On Linux, DMI `product_name` identifies the model; `lsusb`, `lsusb -t` and
  `/sys/bus/usb/devices/` identify USB vendor/product IDs and attachment paths.
  A bus/port path is not necessarily a labeled physical chassis socket.
- Distinguish Ethernet from Wi-Fi. Two network interfaces do not necessarily
  mean two RJ45 ports. Match manufacturer specifications to the exact model,
  then reconcile them with the installed hardware.
- Record manufacturer, model and serial only when observed or otherwise
  verified. Leave unavailable serials blank; do not use placeholders such as
  `Default string`. An offline node's disk model remains unconfirmed.
- Keep the Playbook hostname when changing placement: the integration uses it
  to match devices. Correct the NetBox location separately.

## Model installed hardware and connections

- Model independently managed computers, routers, switches and power
  distribution units as devices. Attach USB peripherals as inventory items on
  the host where they were actually observed.
- For installed, replaceable assemblies, use module types, module bays and
  active modules where NetBox supports them. A Pi's cooler, NVMe HAT and NVMe
  drive can be modeled as installed modules rather than only an inventory list.
  Where nested module bays are available, put the NVMe in its HAT's M.2 bay.
  Otherwise document the relationship explicitly rather than inventing a bay.
- Share module types for identical assemblies, but keep drive model and serial
  specific to each installed drive. Do not copy one node's serial to another.
- Model a network path through actual interfaces, patch-panel front/rear ports
  and cables back to the router. A diagram alone does not create connectivity.
  Verify each segment; label estimated endpoints and lengths as unverified.
- Record power ports, power outlets and their cables separately from data
  connections. A USB cable's SuperSpeed marking does not establish its power
  rating. Do not substitute a UPS for a separate PDU without confirmation.

## Descriptions, tags and photographs

Keep descriptions short: identify the model, purpose, placement when confirmed,
and important attached hardware. Put evidence, observation dates, source links
and unresolved details in comments or journal entries. Preserve existing tags;
add concise categories such as `Mini PC`, `USB` and `NFC Reader`. Use
`Unverified` for modeled assumptions, not to imply an observed device is faulty.

Product photographs belong in NetBox **image attachments**, not just URLs in
comments. Attach each computer's photo to that device; attach a peripheral's
photo to its host device and identify the corresponding inventory item in the
attachment description.

- Prefer exact-model manufacturer images and respect their usage terms.
  Label them as manufacturer reference images, not photographs of the deployed
  unit. If a connector variant is unconfirmed, say so.
- Decode the downloaded bytes rather than trusting the URL extension. An image
  URL ending in `.webp` or `.avif` may return JPEG. Convert to a supported format
  when needed, and check dimensions and size.
- Check for an existing attachment before adding another. Verify both the
  database record and the saved image, and keep NetBox's media directory on
  persistent storage. Include media alongside the database in backups.

## Document running services

For each reachable host, record a dated snapshot of running and failed systemd
services and container states in its NetBox journal. Include relevant operational
failures, distinguish stopped from restarting containers, and leave an offline
host unassessed. A snapshot is not continuous monitoring.

Create NetBox Service records for stable, observed endpoints, identifying their
TCP or UDP ports and whether they bind to loopback, a specific network or all
interfaces. Keep expected configuration separate from observed runtime state,
and preserve existing manually maintained records. Exclude transient client
ports. A listening socket alone does not establish firewall reachability,
authentication or public exposure.

For Docker, distinguish host-published ports from container-only ports. Check
Tailscale Serve and Funnel status separately: a configured proxy, including its
backend, is not proof that the backend is listening or that a route works.
When using Tailscale SSH, verify its access policy separately from OpenSSH
settings. Record observations and unresolved findings without changing services
or firewall rules during an inventory-only review.

## Ownership and private operational data

Make changes as the intended NetBox operator, preserving changelog attribution.
Assign that operator's Owner to objects that support ownership; not every
object type has an owner field. Preserve existing ownership and unrelated
fields when updating descriptions, tags or attachments.

Keep deployment-specific inventory in NetBox and Playbook's persistent app
data, not in this public repository. This includes credentials, SSH key
material, trusted-host records, device serials and private network details.
The public documentation should describe the workflow with generic examples,
not export a live rack.

Use Playbook's saved credentials and trusted host-key checks for discovery.
Do not automatically trust a network key scan. Router UCI reads should use
the existing read-only, secret-filtered Node Ops tools. Record a firmware
upgrade only after reading the running version. Temporary browser forwards
are operator tools: stop them after use and do not expose router administration
publicly.
