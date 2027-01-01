from __future__ import annotations

from typing import Any, Callable, Dict, List

from flask import Blueprint, current_app, jsonify, redirect, render_template, request, url_for

from k3s_lightweight import INGRESS_CHOICES as K3S_INGRESS_CHOICES
from k3s_lightweight import INGRESS_DEFAULT as K3S_INGRESS_DEFAULT
from k3s_lightweight import LIGHTWEIGHT_OPTIONS as K3S_LIGHTWEIGHT_OPTIONS
from k3s_lightweight import ROLE_PROFILES as K3S_ROLE_PROFILES
from k3s_lightweight import ROLE_TAINTS as K3S_ROLE_TAINTS
from k3s_lightweight import ui_defaults as k3s_role_ui_defaults
from services import flash_helper, integrations, netbox, netbox_sync, sd_flasher_client
from services.events import _read_events
from services.node_archive import active_nodes
from services.image_catalog import _image_state_summary
from services.images import _read_image_history
from services.k3s_config import _default_k3s_config, _local_k3s_version
from services.network import _default_callback_url
from services.sd_profiles import _load_sd_option_profiles
from services.sd_prepare import _redact_sd_secret_options
from services.racks import rack_registry
from services.settings import _tailscale_policy_defaults
from network_toolkit import BOOT_INPUT_SPECS as TOOLKIT_SPECS
from playbook_server import BOOT_INPUT_SPECS as SERVER_SPECS


def _activity_integrations() -> dict[str, str]:
    return {
        key: label for key, label, enabled in (
            ("sd-flasher", "SD Flasher", sd_flasher_client.enabled()),
            ("flash-helper", "UEFI Flash Helper", flash_helper.enabled()),
            ("netbox", "NetBox", netbox.enabled()),
        ) if enabled
    }


def register_page_routes(app: Any, *, catalog_entries_for_ui: Callable[[], List[Dict[str, Any]]]) -> None:
    pages = Blueprint("pages", __name__)

    @pages.route("/welcome", methods=["GET", "POST"])
    def welcome() -> Any:
        choices = integrations.current()
        supported = integrations.available()
        error = ""
        status = 200
        if request.method == "POST":
            choices = {key: key in request.form for key in integrations.KEYS}
            try:
                integrations.save(choices)
            except ValueError as exc:
                error, status = str(exc), 400
            except OSError:
                current_app.logger.exception("Could not save integration choices")
                error, status = "Could not save integration choices. Check the portal data directory.", 503
            else:
                netbox_sync.request()
                return redirect(url_for("pages.index") if request.form.get("finish") else url_for("pages.settings_page"), code=303)
        return render_template("welcome.html", choices=choices, supported=supported, error=error,
                               first_run=request.values.get("first_run") == "1", sync=netbox_sync.status()), status

    @pages.get("/")
    def index() -> str:
        events = active_nodes(_read_events(limit=200))
        try:
            racks = rack_registry()
        except RuntimeError as exc:
            current_app.logger.error("Rack registry unreadable: %s", exc)
            racks = {"racks": [], "default": ""}
        default_rack = next((rack for rack in racks["racks"] if rack["name"] == racks["default"]), None)
        option_profiles = _load_sd_option_profiles()
        option_profiles = {name: {**profile, "options": _redact_sd_secret_options(profile.get("options"))} for name, profile in option_profiles.items()}
        image_catalog = catalog_entries_for_ui()
        return render_template(
            "index.html",
            events=events,
            image_history=_read_image_history(limit=150),
            image_summary=_image_state_summary(),
            hostname_prefix=default_rack["hostname_prefix"] if default_rack else "",
            racks=racks["racks"],
            default_rack=racks["default"],
            sd_option_profiles=option_profiles,
            devices=[],
            callback_url_default=_default_callback_url(),
            k3s_config_default=_default_k3s_config(),
            k3s_version_default=_local_k3s_version(),
            k3s_lightweight_options=K3S_LIGHTWEIGHT_OPTIONS,
            k3s_ingress_choices=K3S_INGRESS_CHOICES,
            k3s_ingress_default=K3S_INGRESS_DEFAULT,
            k3s_lightweight_profiles=" ".join(K3S_ROLE_PROFILES),
            k3s_role_defaults=k3s_role_ui_defaults(),
            k3s_role_taints=K3S_ROLE_TAINTS,
            image_catalog=image_catalog,
            toolkit_specs=TOOLKIT_SPECS,
            server_specs=SERVER_SPECS,
        )

    @pages.get("/api/activity/integrations/<integration>")
    def activity_integration(integration: str) -> Any:
        if integration not in _activity_integrations():
            return jsonify(ok=False, error="Integration is not enabled."), 404

        if integration == "sd-flasher":
            available = not sd_flasher_client.prereq_errors()
            detail = ("The host SD flasher passed its readiness check." if available
                      else "Check the host SD flasher and its configuration.")
            state = "Ready"
        elif integration == "flash-helper":
            state = "Reachable"
            try:
                flash_helper.call("/health", timeout=3)
            except flash_helper.HelperError:
                available = False
                detail = "Check the helper configuration. An on-demand helper can be stopped while idle."
            else:
                available = True
                detail = "The UEFI flash helper is responding."
        else:
            state = "Connected"
            try:
                netbox.check_inventory()
            except netbox.NetBoxError as exc:
                available = False
                detail = str(exc)
            else:
                available = True
                sync = netbox_sync.status()
                detail = "Authenticated inventory lookup works."
                if sync["enabled"]:
                    detail += (" Snapshot publishing failed; check the setup guide or portal logs." if sync["error"]
                               else " Inventory sync is enabled; check importer logs to confirm writes.")

        response = jsonify(available=available, state=state if available else "Unavailable", detail=detail)
        response.headers["Cache-Control"] = "no-store"
        return response

    @pages.get("/tailscale-acl")
    def tailscale_acl() -> str:
        return render_template("tailscale_acl.html")

    @pages.get("/openwrt")
    def openwrt_page() -> Any:
        return redirect("/nodes#module-configuration")

    @pages.get("/fragments/tailscale-acl/overview")
    def tailscale_acl_overview_fragment() -> str:
        return render_template("fragments/tailscale_acl_overview.html")

    @pages.get("/fragments/tailscale-acl/inputs")
    def tailscale_acl_inputs_fragment() -> str:
        return render_template("fragments/tailscale_acl_inputs.html", defaults=_tailscale_policy_defaults())

    @pages.get("/fragments/tailscale-acl/output")
    def tailscale_acl_output_fragment() -> str:
        return render_template("fragments/tailscale_acl_output.html")

    @pages.get("/fragments/tailscale-acl/apply-guide")
    def tailscale_acl_apply_guide_fragment() -> str:
        return render_template("fragments/tailscale_acl_apply_guide.html")

    @pages.get("/nodes")
    def nodes_page() -> str:
        return render_template("nodes.html", netbox_configured=netbox.configured())

    @pages.get("/monitor")
    def monitor_page() -> str:
        return render_template("monitor.html")

    @pages.get("/test-terminal")
    def test_terminal_page() -> str:
        return render_template("test_terminal.html")

    @pages.get("/images")
    def images_page() -> str:
        image_history = _read_image_history(limit=500)
        image_catalog = catalog_entries_for_ui()
        return render_template("images.html", image_catalog=image_catalog, image_history=image_history, image_records=image_history)

    @pages.get("/settings")
    def settings_page() -> str:
        return render_template("settings.html", activity_integrations=_activity_integrations())

    @pages.get("/fragments/cloud-init/event-rows")
    def cloud_init_event_rows() -> str:
        return render_template("fragments/callback_rows.html", events=active_nodes(_read_events(limit=200)))

    @pages.get("/fragments/sd/image-catalog-rows")
    def sd_image_catalog_rows() -> str:
        return render_template("fragments/missing_catalog_rows.html", image_catalog=catalog_entries_for_ui())

    @pages.get("/fragments/sd/images-rows")
    def sd_images_rows() -> str:
        return render_template("fragments/managed_image_rows.html", image_records=_read_image_history(limit=500))

    app.register_blueprint(pages)