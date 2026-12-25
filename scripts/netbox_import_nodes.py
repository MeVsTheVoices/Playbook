# Import cleaned Playbook nodes into NetBox as a named NetBox user. See docs/netbox.md.
# Run by scripts/netbox.sh import-nodes through `manage.py shell`. Inputs (environment):
#   NODES_JSON     output of scripts/netbox_clean_nodes.py (or NODES_FILE, a path to it;
#                  the netbox-sync service uses the file, which has no size limit)
#   NETBOX_OWNER   existing NetBox username; changes are logged as this user, and objects
#                  are assigned to the Owner of the same name
#   NETBOX_SITE    site for new nodes (default: the only existing site, else "Home");
#                  NETBOX_RACK_WIDTH (default 19)
#   DRY_RUN=1      roll everything back at the end
# Existing objects are never overwritten: the import only creates what is missing and fills
# empty fields, so edits made in NetBox win.
import ipaddress
import json
import os
import uuid

from django.contrib.contenttypes.models import ContentType
from django.core.exceptions import ValidationError
from django.db import transaction
from django.test import RequestFactory
from django.utils.text import slugify

from dcim.models import Device, DeviceRole, DeviceType, Interface, MACAddress, Manufacturer, Platform, Rack, Site
from extras.models import Tag
from ipam.models import IPAddress, Prefix
from netbox.context_managers import event_tracking
from users.models import Owner, User

ROLES = {
    "network_toolkit": ("Network toolkit", "ff9800"),
    "openwrt": ("Router", "4caf50"),
}
NODE_ROLE = ("Rack node", "2196f3")
TAILNET_RANGES = (ipaddress.ip_network("100.64.0.0/10"), ipaddress.ip_network("fd7a:115c:a1e0::/48"))
counts = {"created": 0, "filled": 0}
problems = []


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


def import_node(node, site, tag):
    name = node["name"]
    device = Device.objects.filter(name=name).first()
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
    # Rack placement is only set on creation, so moving a device out of a rack in NetBox sticks.
    device = upsert(Device, {"name": name}, site=site, rack=rack, role=role, device_type=device_type,
                    platform=platform, status=node.get("status") or "active", serial=node.get("serial") or "",
                    description=", ".join(d for d in details if d)[:200],
                    comments=f"Imported from Playbook Node Ops (group `{node.get('group')}`); "
                             f"last node report {(node.get('reported_at') or 'none')[:10]}.")
    if created:
        device.tags.add(tag)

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
    for node in load_nodes():
        try:
            with transaction.atomic():
                import_node(node, site, tag)
        except ValidationError as exc:
            problems.append(f"{node['name']}: not imported: {'; '.join(exc.messages)}")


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
      f"{counts['created']} created, {counts['filled']} filled in")
for problem in problems:
    print(f"IMPORT note: {problem}")
