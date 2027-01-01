# Runs inside NetBox via `manage.py shell`; invoked by scripts/netbox.sh label-templates.
# Adds Playbook's label templates for the NetBox Labels plugin. A template whose slug already
# exists is left untouched, so changes made in the visual designer win.
# Runs as NETBOX_OWNER: that person is in the change log for the templates it creates.
import os
import uuid

from core.models import ObjectType
from django.db import transaction
from django.test import RequestFactory
from netbox.context_managers import event_tracking
from netbox_labels.layout import layout_to_css, layout_to_html
from netbox_labels.models import QRTemplate
from users.models import User

# Blank unless the object is linked to a NetBox Inventory asset; this is the asset's record ID,
# not an assigned asset tag.
INVENTORY_RECORD = (
    '("INV #" ~ object.assigned_asset.pk) if object.assigned_asset is defined and object.assigned_asset else ""'
)

TEMPLATES = [
    {
        "name": "Asset label (50 x 25 mm)",
        "slug": "asset-label-50x25",
        "description": "QR link, name, asset tag or record ID, serial, and linked inventory record.",
        "width_mm": 50,
        "height_mm": 25,
        "object_types": None,
        "elements": [
            {"id": "qr", "type": "qr", "x_mm": 1, "y_mm": 2, "width_mm": 20, "height_mm": 20,
             "correct_level": "auto"},
            {"id": "name", "type": "text", "binding": "object", "x_mm": 22, "y_mm": 1.5,
             "width_mm": 27, "height_mm": 6, "font_size_mm": 2.8, "font_weight": "bold"},
            {"id": "asset-id", "type": "text", "binding": "custom",
             "expr": 'object_data.get("asset_tag") or (object_type.model ~ " #" ~ object.pk)',
             "x_mm": 22, "y_mm": 8, "width_mm": 27, "height_mm": 4, "font_size_mm": 2.3},
            {"id": "serial", "type": "text", "binding": "custom", "expr": 'object_data.get("serial") or ""',
             "x_mm": 22, "y_mm": 13, "width_mm": 27, "height_mm": 4, "font_size_mm": 2.1},
            {"id": "inventory-record", "type": "text", "binding": "custom", "expr": INVENTORY_RECORD,
             "x_mm": 22, "y_mm": 18, "width_mm": 27, "height_mm": 4, "font_size_mm": 2.1},
        ],
    },
    {
        "name": "Niimbot D110 Label (40x12mm)",
        "slug": "niimbot-d110-label",
        "description": "Compact 40 x 12 mm label: QR link, object type, name (model for modules) "
                       "and linked inventory record.",
        "width_mm": 40,
        "height_mm": 12,
        "object_types": [("dcim", "device"), ("dcim", "cable"), ("dcim", "module"), ("dcim", "inventoryitem")],
        "elements": [
            {"id": "qr-1", "type": "qr", "x_mm": 0.6, "y_mm": 0.6, "width_mm": 10.5, "height_mm": 10.5,
             "correct_level": "auto"},
            {"id": "text-1", "type": "text", "binding": "object_type", "x_mm": 12, "y_mm": 0.7,
             "width_mm": 27, "height_mm": 2.4, "color": "#333333", "text_align": "left",
             "font_weight": "normal", "font_size_mm": 2.1, "text_transform": "uppercase",
             "letter_spacing_mm": 0.1},
            {"id": "text-2", "type": "text", "binding": "custom",
             "expr": 'object.module_type.model if object_type.model == "module" else object',
             "x_mm": 12, "y_mm": 3.3, "width_mm": 27, "height_mm": 3.2, "color": "#000000",
             "text_align": "left", "font_weight": "bold", "font_size_mm": 1.5, "text_transform": "none",
             "letter_spacing_mm": 0},
            {"id": "inventory-record", "type": "text", "binding": "custom", "expr": INVENTORY_RECORD,
             "x_mm": 12, "y_mm": 7, "width_mm": 27, "height_mm": 3, "font_size_mm": 1.8},
        ],
    },
]

person = User.objects.get(username=os.environ["NETBOX_OWNER"])
if not person.is_active:
    raise ValueError("Run label-templates as an active NetBox user.")
request = RequestFactory().get("/")
request.user = person
request.id = uuid.uuid4()

with event_tracking(request), transaction.atomic():
    for spec in TEMPLATES:
        if QRTemplate.objects.filter(slug=spec["slug"]).exists():
            print(f"LABEL_TEMPLATE=Kept existing {spec['name']}")
            continue
        layout = {"elements": spec["elements"]}
        template = QRTemplate(
            name=spec["name"],
            slug=spec["slug"],
            description=spec["description"],
            applies_to_all=spec["object_types"] is None,
            width_mm=spec["width_mm"],
            height_mm=spec["height_mm"],
            qr_value="{{ object_url }}",
            layout=layout,
            html_code=layout_to_html(layout, spec["width_mm"], spec["height_mm"]),
            css_code=layout_to_css(layout, spec["width_mm"], spec["height_mm"]),
        )
        template.full_clean()
        template.save()
        if spec["object_types"]:
            template.object_types.set(
                ObjectType.objects.get(app_label=app, model=model) for app, model in spec["object_types"]
            )
        print(f"LABEL_TEMPLATE=Created {spec['name']}")
print(f"LABEL_TEMPLATE_OWNER={person.username}")
