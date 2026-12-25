# Runs inside NetBox via `manage.py shell`; invoked by scripts/netbox.sh bootstrap.
import os

from core.events import OBJECT_CREATED, OBJECT_DELETED, OBJECT_UPDATED
from core.models import ObjectType
from django.contrib.contenttypes.models import ContentType
from django.db import transaction
from extras.choices import EventRuleActionChoices
from extras.models import EventRule, NotificationGroup
from users.models import ObjectPermission, Token, User

USERNAME = "playbook"
INVENTORY = [
    ("dcim", "device"), ("dcim", "site"), ("dcim", "location"), ("dcim", "rack"), ("dcim", "rackreservation"),
    ("dcim", "devicerole"), ("dcim", "devicetype"), ("dcim", "manufacturer"), ("dcim", "platform"),
    ("dcim", "interface"), ("dcim", "macaddress"), ("ipam", "ipaddress"), ("ipam", "prefix"),
    ("ipam", "vlan"), ("ipam", "service"), ("virtualization", "cluster"),
    ("virtualization", "virtualmachine"), ("virtualization", "vminterface"),
    ("extras", "tag"), ("tenancy", "tenant"),
]
WATCHED = [("dcim", "device"), ("virtualization", "virtualmachine"), ("ipam", "ipaddress")]
write = os.environ.get("PLAYBOOK_ACCESS") == "write"


def object_types(pairs):
    return [ObjectType.objects.get(app_label=app, model=model) for app, model in pairs]


with transaction.atomic():
    user, _ = User.objects.get_or_create(username=USERNAME)
    user.is_active = True
    user.is_superuser = False
    user.set_unusable_password()
    user.save()

    permission, _ = ObjectPermission.objects.update_or_create(name="Playbook inventory", defaults={
        "description": "Service account used by the Playbook portal.",
        "enabled": True,
        "actions": ["view", "add", "change"] if write else ["view"],
        "constraints": None,
    })
    permission.object_types.set(object_types(INVENTORY))
    permission.users.set([user])

    # Change notifications: members of this group are notified about inventory edits,
    # including ones Playbook makes. Add people or (LDAP-mirrored) groups in the UI.
    group, _ = NotificationGroup.objects.get_or_create(name="Playbook operators")
    if not group.description:
        group.description = "Notified when Playbook-tracked inventory changes."
        group.save()
    rule, _ = EventRule.objects.update_or_create(name="Playbook inventory changes", defaults={
        "enabled": True,
        "event_types": [OBJECT_CREATED, OBJECT_UPDATED, OBJECT_DELETED],
        "action_type": EventRuleActionChoices.NOTIFICATION,
        "action_object_type": ContentType.objects.get_for_model(NotificationGroup),
        "action_object_id": group.pk,
    })
    rule.object_types.set(object_types(WATCHED))

    # Rotate: one live token per bootstrap run.
    Token.objects.filter(user=user, description="Playbook portal").delete()
    token = Token(user=user, description="Playbook portal", write_enabled=write)
    token.full_clean()
    token.save()
    print(f"PLAYBOOK_TOKEN=nbt_{token.key}.{token.token}")
