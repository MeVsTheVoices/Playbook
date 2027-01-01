# Import cleaned Playbook nodes into NetBox as a named NetBox user. See docs/netbox.md.
# Run by scripts/netbox.sh import-nodes through `manage.py shell`. Inputs (environment):
#   NODES_JSON     output of scripts/netbox_clean_nodes.py (or NODES_FILE, a path to it;
#                  the netbox-sync service uses the file, which has no size limit)
#   NETBOX_OWNER   existing NetBox username; changes are logged as this user, and objects
#                  are assigned to the Owner of the same name
#   NETBOX_SITE    site for new nodes (default: the only existing site, else "Home");
#                  NETBOX_RACK_WIDTH (default 19)
#   DRY_RUN=1      roll everything back at the end
#   PRUNE_PLANNED=1  delete untouched planned devices that are no longer in the snapshot
#                  (netbox-sync sets this; a partial NODES_JSON must not prune)
# Inventory fields are fill-only, except that a planned device is promoted when it reports.
# The separate Playbook-managed local config context tracks successful module applies.
import ipaddress
import json
import os
import uuid
from datetime import datetime, timedelta

from django.contrib.contenttypes.models import ContentType
from django.core.exceptions import ValidationError
from django.db import transaction
from django.test import RequestFactory
from django.utils.text import slugify

from dcim.models import (
    Device, DeviceRole, DeviceType, FrontPort, FrontPortTemplate, Interface, InterfaceTemplate,
    InventoryItem, MACAddress, Manufacturer, Platform, Rack, Site,
)
from extras.models import Tag
from ipam.models import IPAddress, Prefix, Service
from netbox.context_managers import event_tracking
from users.models import Owner, User
from virtualization.models import VirtualMachine

ROLES = {
    "network_toolkit": ("Network toolkit", "ff9800"),
    "openwrt": ("Router", "4caf50"),
}
NODE_ROLE = ("Rack node", "2196f3")
TAILNET_RANGES = (ipaddress.ip_network("100.64.0.0/10"), ipaddress.ip_network("fd7a:115c:a1e0::/48"))
PLANNED_NOTE = "Planned in Playbook: flashed {date}, not reported yet."
counts = {"created": 0, "filled": 0, "promoted": 0, "removed": 0}
problems = []
config_problems = []


class Rollback(Exception):
    pass


def owned(model):
    return any(field.name == "owner" for field in model._meta.get_fields())


def save(obj, created):
    if owned(type(obj)) and obj.owner_id is None:
        obj.owner = owner
    obj.full_clean()
    obj.save()
    counts["created" if created else "filled"] += 1
    return obj


def upsert(cls, lookup, **values):
    """Create the object, or fill only its empty fields."""
    obj = cls.objects.filter(**lookup).first()
    if obj is None:
        return save(cls(**lookup, **values), True)
    empty = {k: v for k, v in values.items() if v not in (None, "") and getattr(obj, k) in (None, "")}
    if not empty and not (owned(cls) and obj.owner_id is None):
        return obj
    obj.snapshot()
    for key, value in empty.items():
        setattr(obj, key, value)
    return save(obj, False)


def named(cls, name, scope=None, field="name", **values):
    """upsert for objects whose name is unique: reuse one named by hand under any slug."""
    scope = scope or {}
    obj = cls.objects.filter(**scope, **{f"{field}__iexact": name}).first()
    lookup = {"pk": obj.pk} if obj else {**scope, "slug": slugify(name)}
    return upsert(cls, lookup, **{field: name}, **values)


def role_for(group):
    for prefix, role in ROLES.items():
        if group.startswith(prefix):
            return role
    return NODE_ROLE


def ip_labels(device, interface, host, dns_names):
    tailnet = any(ipaddress.ip_address(host) in t for t in TAILNET_RANGES)
    # A node has one MagicDNS name for all its tailnet addresses, including ones not in the snapshot.
    names = set(dns_names.values())
    dns_name = dns_names.get(host) or (names.pop() if tailnet and len(names) == 1 else "")
    return {"description": f"{device} {interface}" + (" (Tailscale)" if tailnet else ""), "dns_name": dns_name}


def pi_port_profile(node):
    profile = node.get("pi_port_profile")
    if profile is not None:
        return profile
    model = str(node.get("model") or "").casefold()
    group = str(node.get("group") or "").casefold()
    if "raspberry pi 5" in model or group.startswith("rpi5_"):
        board = "pi5"
    elif "raspberry pi 4" in model or group.startswith("rpi4_"):
        board = "pi4"
    elif "raspberry pi 3 model b plus" in model or group.startswith("rpi_3bplus_"):
        board = "pi3bplus"
    else:
        return None
    with open("/opt/playbook/netbox_pi_ports.json", encoding="utf-8") as handle:
        return json.load(handle)[board]


def provision_pi_ports(device, profile):
    if not profile:
        return
    device_type = device.device_type
    is_pi_type = device_type.manufacturer.name == "Raspberry Pi" and device_type.model.startswith("Raspberry Pi")
    if is_pi_type:
        for spec in profile["ports"]:
            values = {"type": spec["type"], "description": spec["description"], "positions": 1}
            upsert(FrontPortTemplate, {"device_type": device_type, "name": spec["name"]}, **values)
    for spec in profile["ports"]:
        upsert(FrontPort, {"device": device, "name": spec["name"]},
               type=spec["type"], description=spec["description"], positions=1)
    for spec in profile["interfaces"]:
        values = {"type": spec["type"], "description": spec["description"]}
        if is_pi_type:
            upsert(InterfaceTemplate, {"device_type": device_type, "name": spec["name"]}, **values)
        upsert(Interface, {"device": device, "name": spec["name"]}, **values)
    if InventoryItem.objects.filter(device=device, part_id="P33", manufacturer__name="GeeekPi").exists():
        upsert(FrontPort, {"device": device, "name": "M.2 M-Key (P33 HAT)"},
               type="other", description="NVMe SSD socket on the installed GeeekPi P33 PoE+ NVMe HAT", positions=1)


def provision_toolkit_services(device, node):
    if node.get("status") == "planned" or not (node.get("group") or "").startswith("network_toolkit_"):
        return
    parent_type = ContentType.objects.get_for_model(Device)
    services = (
        ("Toolkit SSH", "tcp/22", "Default SSH port; access restricted to Tailscale. Configuration may differ."),
        ("Toolkit terminal proxy", "tcp/7681", "Authenticated nginx proxy; loopback only. Public Funnel is optional."),
        ("Toolkit browser terminal", "tcp/7682", "Restricted ttyd terminal; loopback only, behind nginx."),
    )
    for name, mapping, description in services:
        upsert(Service, {"parent_object_type": parent_type, "parent_object_id": device.pk, "name": name},
               port_mappings=[mapping], description=description)


def provision_config_context(device, node):
    """Update only Playbook's own part of the device's local configuration context."""
    incoming = node.get("playbook_applied")
    if not incoming:
        return device
    device = Device.objects.select_for_update().get(pk=device.pk)
    context = device.local_context_data
    if context is None:
        context = {}
    if not isinstance(context, dict) or not isinstance(incoming, dict):
        raise ValidationError("Local configuration context or Playbook configuration is not an object.")
    context = dict(context)
    existing = context.get("playbook_applied")
    if existing is not None and (not isinstance(existing, dict) or existing.get("managed_by") != "Playbook"):
        raise ValidationError("The playbook_applied context is not managed by Playbook; it was left unchanged.")
    managed = dict(existing or {"managed_by": "Playbook"})
    modules = managed.get("modules", {})
    if not isinstance(modules, dict):
        raise ValidationError("The Playbook configuration modules are not an object.")
    modules = dict(modules)
    for profile, record in incoming.items():
        if not isinstance(record, dict) or not isinstance(record.get("inputs"), dict):
            raise ValidationError(f"Invalid applied configuration for {profile}.")
        try:
            stamp = datetime.fromisoformat(record["applied_at"])
            if stamp.utcoffset() is None:
                raise ValueError("Missing timezone")
            previous = modules.get(profile)
            if previous:
                prior_stamp = datetime.fromisoformat(previous["applied_at"])
                if prior_stamp.utcoffset() is None:
                    raise ValueError("Missing timezone")
                if stamp < prior_stamp:
                    continue
        except (KeyError, TypeError, ValueError):
            raise ValidationError(f"Invalid applied configuration timestamp for {profile}.")
        modules[profile] = record
    managed["modules"] = modules
    context["playbook_applied"] = managed
    if context != device.local_context_data:
        device.snapshot()
        device.local_context_data = context
        device.full_clean()
        device.save()
        counts["filled"] += 1
    return device


def existing_inventory_device(name):
    matches = list(Device.objects.filter(name__iexact=name).order_by("pk")[:2])
    if len(matches) > 1:
        raise ValidationError("Multiple devices share this name; resolve the ambiguity in NetBox.")
    if VirtualMachine.objects.filter(name__iexact=name).exists():
        raise ValidationError("A virtual machine already uses this name; the physical-device importer left it alone.")
    return matches[0] if matches else None


def import_node(node, site, tag):
    name = node["name"]
    device = existing_inventory_device(name)
    created = device is None
    # An existing device keeps its type, role, rack and platform, so only look those up
    # (and create them) when the device needs them.
    if created:
        manufacturer = named(Manufacturer, node.get("vendor") or "Unknown")
        device_type = named(DeviceType, node.get("model") or "Unknown", {"manufacturer": manufacturer}, field="model")
        role_name, color = role_for(node.get("group") or "")
        role = named(DeviceRole, role_name, color=color)
    else:
        device_type, role = device.device_type, device.role
    placeholder = device_type.model == "Unknown" and device_type.manufacturer.name == "Unknown"
    if not created and placeholder and node.get("model"):
        # The import's own "Unknown" type (a planned or modelless node) counts as an empty field.
        manufacturer = named(Manufacturer, node.get("vendor") or "Unknown")
        device_type = named(DeviceType, node["model"], {"manufacturer": manufacturer}, field="model")
        device.snapshot()
        device.device_type = device_type
        device.full_clean()
        device.save()
        counts["filled"] += 1
    platform = None
    if node.get("os") and (created or device.platform_id is None):
        platform = named(Platform, node["os"])
    rack = None
    if node.get("rack") and created:
        rack = upsert(Rack, {"site": site, "name": node["rack"]},
                      width=int(os.environ.get("NETBOX_RACK_WIDTH") or 19), status="active")
    details = [node.get("architecture") or ""]
    if node.get("memory_gib"):
        details.append(f"{node['memory_gib']} GiB RAM")
    if node.get("nvme"):
        details.append(f"NVMe {node['nvme']}")
    status = node.get("status") or "active"
    comments = (f"Imported from Playbook Node Ops (group `{node.get('group')}`); "
                f"last node report {(node.get('reported_at') or 'none')[:10]}.")
    if status == "planned":
        comments = PLANNED_NOTE.format(date=(node.get("flashed_at") or "")[:10] or "recently")
    # Rack placement is only set on creation, so moving a device out of a rack in NetBox sticks.
    lookup = {"name": name} if created else {"pk": device.pk}
    device = upsert(Device, lookup, site=site, rack=rack, role=role, device_type=device_type,
                    platform=platform, status=status, serial=node.get("serial") or "",
                    description=", ".join(d for d in details if d)[:200], comments=comments)
    if created:
        device.tags.add(tag)
    elif device.status == "planned" and status != "planned":
        device.snapshot()
        device.status = status
        if device.comments.startswith(PLANNED_NOTE.split("{")[0]):
            device.comments = comments
        device.full_clean()
        device.save()
        counts["promoted"] += 1

    if status != "planned":
        provision_pi_ports(device, pi_port_profile(node))
    provision_toolkit_services(device, node)
    try:
        with transaction.atomic():
            device = provision_config_context(device, node)
    except ValidationError as exc:
        config_problems.append(f"{name}: {'; '.join(exc.messages)}")

    primary = None
    dns_names = node.get("dns_names") or {}
    interface_type = ContentType.objects.get_for_model(Interface)
    for spec in node.get("interfaces") or []:
        iname = spec["name"]
        hosts = [str(ipaddress.ip_interface(a).ip) for a in spec.get("addresses") or []]
        on_device = [IPAddress.objects.filter(address__net_host=h, interface__device=device).first() for h in hosts]
        if spec.get("virtual") and hosts and all(on_device):
            # A placeholder for a node without a report, already modeled on a real interface.
            if node.get("primary") in spec["addresses"]:
                primary = on_device[spec["addresses"].index(node["primary"])]
            continue
        kind = "virtual" if spec.get("virtual") or iname.startswith("tailscale") else \
            "other-wireless" if iname.startswith(("wlan", "wl")) else "1000base-t"
        iface = Interface.objects.filter(device=device, name=iname).first()
        if iface is None:
            # Ports modeled by hand under other names (a router's eth1 as "wan") keep those names.
            iface = next((ip.assigned_object for ip in on_device if ip), None)
        iface = upsert(Interface, {"pk": iface.pk} if iface else {"device": device, "name": iname}, type=kind)
        if spec.get("mac"):
            mac = MACAddress.objects.filter(mac_address=spec["mac"], assigned_object_type=interface_type,
                                            assigned_object_id=iface.pk).first()
            if mac is None:
                mac = save(MACAddress(mac_address=spec["mac"], assigned_object=iface), True)
            if iface.primary_mac_address_id is None:
                iface.snapshot()
                iface.primary_mac_address = mac
                save(iface, False)
        for address in spec.get("addresses") or []:
            host = str(ipaddress.ip_interface(address).ip)
            existing = IPAddress.objects.filter(address__net_host=host, vrf=None).first()
            if existing and (existing.assigned_object_type_id, existing.assigned_object_id) != (interface_type.pk, iface.pk):
                if getattr(existing.assigned_object, "device_id", None) != device.pk:
                    problems.append(f"{name}: {address} already exists elsewhere in NetBox; left as is")
                    continue
            ip = existing or save(IPAddress(address=address, assigned_object=iface, status="active",
                                            **ip_labels(name, iface.name, host, dns_names)), True)
            if address == node.get("primary"):
                primary = ip
            network = ipaddress.ip_interface(address).network
            if network.prefixlen < network.max_prefixlen:
                upsert(Prefix, {"prefix": str(network), "vrf": None}, status="active",
                       description="Seen on Playbook nodes")
            # Tailscale addresses are host routes (/32, /128); record the tailnet range they come from.
            tailnet = next((t for t in TAILNET_RANGES if ipaddress.ip_interface(address).ip in t), None)
            if iname.startswith("tailscale") and tailnet:
                upsert(Prefix, {"prefix": str(tailnet), "vrf": None}, status="active", description="Tailscale tailnet")
    # Label every address on the device, including ones entered by hand or by earlier imports.
    for ip in IPAddress.objects.filter(interface__device=device):
        upsert(IPAddress, {"pk": ip.pk}, **ip_labels(name, ip.assigned_object.name, str(ip.address.ip), dns_names))
    if primary and primary.address.version == 4 and device.primary_ip4_id is None:
        device.snapshot()
        device.primary_ip4 = primary
        save(device, False)


def prune_planned(names, tag):
    """Delete planned devices Playbook created that left the snapshot, unless edited in NetBox."""
    keep = {name.casefold() for name in names}
    for device in Device.objects.filter(status="planned", tags=tag):
        if device.name.casefold() in keep or not device.comments.startswith(PLANNED_NOTE.split("{")[0]):
            continue
        # A position, an interface or any later edit (last_updated moves) means someone took it over.
        if device.position is not None or device.interfaces.exists() \
                or device.last_updated - device.created > timedelta(minutes=1):
            problems.append(f"{device.name}: planned device kept; it was edited in NetBox")
            continue
        device.snapshot()
        device.delete()
        counts["removed"] += 1


def load_nodes():
    if os.environ.get("NODES_JSON"):
        return json.loads(os.environ["NODES_JSON"])
    with open(os.environ["NODES_FILE"], encoding="utf-8") as handle:
        return json.load(handle)


def run():
    site_name = os.environ.get("NETBOX_SITE")
    sites = list(Site.objects.all()[:2])
    if not site_name and len(sites) == 1:
        site = sites[0]
    else:
        site_name = site_name or "Home"
        site = Site.objects.filter(name=site_name).first() or upsert(
            Site, {"slug": slugify(site_name)}, name=site_name, status="active")
    tag = upsert(Tag, {"slug": "playbook"}, name="Playbook", color="607d8b",
                 description="Imported from Playbook Node Ops")
    nodes = load_nodes()
    for node in nodes:
        try:
            with transaction.atomic():
                import_node(node, site, tag)
        except ValidationError as exc:
            problems.append(f"{node['name']}: not imported: {'; '.join(exc.messages)}")
    # An empty snapshot means the export failed, not that every node went away.
    if os.environ.get("PRUNE_PLANNED") == "1" and nodes:
        prune_planned([node["name"] for node in nodes], tag)


user = User.objects.get(username=os.environ["NETBOX_OWNER"])
dry_run = os.environ.get("DRY_RUN") == "1"
with transaction.atomic():
    owner, _ = Owner.objects.get_or_create(name=user.username)
    owner.users.add(user)
    try:
        if dry_run:
            # Without a request, nothing is change-logged or sent to event rules.
            with transaction.atomic():
                run()
                raise Rollback
        request = RequestFactory().get("/")
        request.user = user
        request.id = uuid.uuid4()
        with event_tracking(request):
            run()
    except Rollback:
        transaction.set_rollback(True)

print(f"IMPORT {'dry run (rolled back)' if dry_run else 'done'} as {user.username}: "
      f"{counts['created']} created, {counts['filled']} filled in, {counts['promoted']} promoted from planned, "
      f"{counts['removed']} planned removed")
for problem in problems:
    print(f"IMPORT note: {problem}")
for problem in config_problems:
    print(f"IMPORT config error: {problem}")
