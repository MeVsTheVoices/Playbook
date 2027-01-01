# Runs inside NetBox via `manage.py shell`; invoked by scripts/netbox.sh operator-bootstrap.
# Prepares NetBox for the community NetBox Operator: a tenant, the restoration custom field,
# and a dedicated account that can read IPAM but only write objects owned by that tenant.
# Runs as NETBOX_OWNER, like import-nodes: that person is in the change log and is the Owner.
import os
import uuid

from core.models import ObjectType
from django.db import transaction
from django.test import RequestFactory
from django.utils.text import slugify
from extras.choices import CustomFieldTypeChoices, CustomFieldUIEditableChoices, CustomFieldUIVisibleChoices
from extras.models import CustomField
from netbox.context_managers import event_tracking
from tenancy.models import Tenant
from users.models import ObjectPermission, Owner, Token, User

USERNAME = "netbox-operator"
TOKEN_DESCRIPTION = "NetBox Operator (Kubernetes)"
TENANT = os.environ.get("NETBOX_OPERATOR_TENANT") or "Kubernetes"
TENANT_DESCRIPTION = "Reserved for the NetBox Operator: IPAM records declared in Kubernetes."
TENANT_COMMENTS = """\
Reserved for the Kubernetes **NetBox Operator** (account `netbox-operator`).

That account may add, change and delete prefixes, IP addresses and IP ranges **only while they \
belong to this tenant**. That is the whole fence; there is no CIDR limit.

- Don't assign anything else to this tenant: it becomes writable by the operator.
- Change operator records through their Kubernetes objects. Each reconcile rewrites the value, \
description, comments, tenant and custom fields; owner and tags are left alone.
- Records marked *preserve in NetBox* stay here after their Kubernetes object is deleted.

Set up by Playbook `scripts/netbox.sh operator-bootstrap`; see `docs/netbox.md`."""
HASH_FIELD = "netboxOperatorRestorationHash"
MANAGED = [("ipam", "prefix"), ("ipam", "ipaddress"), ("ipam", "iprange")]
LOOKUPS = [("tenancy", "tenant"), ("dcim", "site"), ("extras", "customfield")]


def object_types(pairs):
    return [ObjectType.objects.get(app_label=app, model=model) for app, model in pairs]


def fill(obj, **values):
    """Set only empty fields, so values edited in NetBox win."""
    empty = {key: value for key, value in values.items() if getattr(obj, key) in (None, "")}
    if empty:
        obj.snapshot()
        for key, value in empty.items():
            setattr(obj, key, value)
        obj.full_clean()
        obj.save()


person = User.objects.get(username=os.environ["NETBOX_OWNER"])
if person.username == USERNAME or not person.is_active:
    raise ValueError("Run operator-bootstrap as an active person, not as the operator account.")
request = RequestFactory().get("/")
request.user = person
request.id = uuid.uuid4()

with transaction.atomic():
    owner, _ = Owner.objects.get_or_create(name=person.username)
    owner.users.add(person)

    # NetBox change-logs the tenant and custom field; it does not log accounts, permissions or tokens.
    with event_tracking(request):
        tenant, _ = Tenant.objects.get_or_create(slug=slugify(TENANT), defaults={
            "name": TENANT, "description": TENANT_DESCRIPTION, "comments": TENANT_COMMENTS, "owner": owner,
        })
        if tenant.name != TENANT:
            raise ValueError("Tenant slug is already in use. Specify the exact NetBox tenant name.")
        fill(tenant, description=TENANT_DESCRIPTION, comments=TENANT_COMMENTS, owner=owner)

        field, _ = CustomField.objects.get_or_create(name=HASH_FIELD, defaults={
            "type": CustomFieldTypeChoices.TYPE_TEXT,
            "label": "NetBox Operator restoration hash",
            "description": "Written by the NetBox Operator to restore claims; do not edit.",
            "group_name": "NetBox Operator",
            "ui_visible": CustomFieldUIVisibleChoices.IF_SET,
            "ui_editable": CustomFieldUIEditableChoices.NO,
            "owner": owner,
        })
        if field.type != CustomFieldTypeChoices.TYPE_TEXT:
            raise ValueError(f"{HASH_FIELD} already exists and is not a text field.")
        fill(field, owner=owner)
        field.object_types.add(*object_types(MANAGED))

        user, created = User.objects.get_or_create(username=USERNAME)
        if created:
            user.set_unusable_password()
            user.save()
        elif (not user.is_active or user.is_superuser or user.has_usable_password() or user.groups.exists()
              or set(user.object_permissions.values_list("name", flat=True))
              != {"NetBox Operator read", "NetBox Operator write"}):
            raise ValueError("Refusing to repurpose or reactivate an existing netbox-operator account.")

        for permission in ObjectPermission.objects.filter(name__in=["NetBox Operator read", "NetBox Operator write"]):
            if permission.groups.exists() or set(permission.users.values_list("pk", flat=True)) != {user.pk}:
                raise ValueError(f"Refusing to replace unrelated permission: {permission.name}")
            if permission.name == "NetBox Operator write" and permission.constraints != {"tenant_id": tenant.pk}:
                raise ValueError("Refusing to change the operator's existing tenant scope.")

        read, _ = ObjectPermission.objects.update_or_create(name="NetBox Operator read", defaults={
            "description": "Lets the NetBox Operator find parent pools, tenants, sites and its custom field.",
            "enabled": True,
            "actions": ["view"],
            "constraints": None,
        })
        read.object_types.set(object_types(MANAGED + LOOKUPS))
        read.users.set([user])

        write, _ = ObjectPermission.objects.update_or_create(name="NetBox Operator write", defaults={
            "description": f"Lets the NetBox Operator manage IPAM objects of tenant {tenant.name} only.",
            "enabled": True,
            "actions": ["add", "change", "delete"],
            "constraints": {"tenant_id": tenant.pk},
        })
        write.object_types.set(object_types(MANAGED))
        write.users.set([user])

    # Issued outside change tracking so no event rule or log ever handles the credential.
    # NetBox 4.7.8 recognizes nbt_ even with the operator's "Token" header.
    # Keep the previous credential valid until the operator has actually reconciled.
    previous = list(Token.objects.filter(user=user, description=TOKEN_DESCRIPTION, enabled=True)
                    .values_list("pk", flat=True))
    token = Token(user=user, version=2, description=TOKEN_DESCRIPTION, write_enabled=True)
    token.full_clean()
    token.save()

print(f"OPERATOR_TENANT={tenant.name}")
print(f"OPERATOR_OWNER={person.username}")
print(f"OPERATOR_TOKEN_ID={token.pk}")
if previous:
    print("OPERATOR_PREVIOUS=" + ", ".join(map(str, previous)))
print(f"OPERATOR_TOKEN=nbt_{token.key}.{token.token}")
