"""Node Ops pages, module inputs, provisioning runs and hardware checks."""

from __future__ import annotations

import json
import shutil
import subprocess
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

try:
    from .test_support import BaseCallbackSiteTest, patch_in
except ImportError:
    from test_support import BaseCallbackSiteTest, patch_in

import services.node_runs
import services.node_state
import services.storage



def _ansible_run_recording_inventory(seen: dict):
    """A subprocess.run stand-in that keeps the temporary inventory, which is deleted once the run returns."""
    def fake_run(cmd, **_kwargs):
        seen["path"] = Path(cmd[cmd.index("-i") + 1])
        seen["text"] = seen["path"].read_text(encoding="utf-8")
        vars_arg = cmd[cmd.index("--extra-vars") + 1]
        seen["vars_path"] = Path(vars_arg[1:])
        seen["vars_text"] = seen["vars_path"].read_text(encoding="utf-8")
        seen["vars_mode"] = seen["vars_path"].stat().st_mode & 0o777
        return SimpleNamespace(returncode=0, stdout="ok\n", stderr="")
    return fake_run

class NodeProvisioningTests(BaseCallbackSiteTest):
    def test_tailscale_settings_can_run_without_saved_auth_credentials(self) -> None:
        state = {"node_inputs": {"node": {"tailscale": {"hostname": "rack-node"}}}}
        self.assertEqual(services.node_state._missing_required_inputs("node", ["tailscale"], state), [])

    def test_empty_module_selection_does_not_restore_group_defaults(self) -> None:
        node = {"name": "node", "group": "rpi5_active"}
        self.assertEqual(services.node_state._effective_node_profiles(node, {"node_configs": {"node": []}}), [])
        self.assertEqual(services.node_state._profiles_to_run(node, {"node_configs": {"node": []}}, None), [])
        self.assertEqual(
            services.node_state._effective_node_profiles(node, {"node_configs": {}}),
            ["baseline", "tailscale", "telegraf", "docker"],
        )

    def test_package_manager_applies_to_any_group_without_changing_node_defaults(self) -> None:
        state = {"node_configs": {"node": ["tailscale"]}}
        for group in ("rpi5_active", "manual", "ubuntu", "fedora", "openwrt"):
            node = {"name": "node", "group": group}
            self.assertEqual(services.node_state._profiles_to_run(node, state, ["package-manager"]), ["package-manager"])
            expected = ["tailscale"] if group in {"rpi5_active", "manual"} else []
            self.assertEqual(services.node_state._profiles_to_run(node, state, None), expected)

    def test_unraid_rejects_linux_provisioning_even_with_saved_or_explicit_profiles(self) -> None:
        node = {"name": "nas", "group": "unraid"}
        state = {"node_configs": {"nas": ["package-manager", "baseline"]}}
        self.assertEqual(services.node_state._effective_node_profiles(node, state), [])
        self.assertEqual(services.node_state._profiles_to_run(node, state, ["package-manager"]), [])
        with patch("routes.nodes._node_ops_inventory_view", return_value=[node]), \
             patch("routes.nodes._start_node_provision_job") as start:
            response = self.client.post("/api/nodes/provision", json={
                "node": "nas", "mode": "apply", "profile_ids": ["package-manager"],
            })
            self.assertEqual(response.status_code, 400)
            self.assertIn("Unraid", response.get_json()["error"])
            start.assert_not_called()
        with patch("services.node_runs._load_node_provisioning", return_value=state), \
             patch("services.node_runs._node_ops_inventory_view", return_value=[node]), \
             patch("services.node_runs._run_node_profile") as run:
            with self.assertRaisesRegex(ValueError, "Unraid"):
                services.node_runs._apply_node_provisioning("nas", ["package-manager"], "apply", True)
            run.assert_not_called()

    def test_bulk_provision_skips_unraid(self) -> None:
        nodes = [{"name": "nas", "group": "unraid"}, {"name": "linux", "group": "manual"}]
        with patch("routes.nodes._node_ops_inventory_view", return_value=nodes), \
             patch("routes.nodes._load_node_provisioning", return_value={}), \
             patch("routes.nodes._start_node_provision_job", return_value="job") as start:
            response = self.client.post("/api/nodes/provision", json={"mode": "check"})
            self.assertEqual(response.status_code, 202, response.get_json())
            self.assertEqual(start.call_args.args[0], ["linux"])

    def test_module_picker_only_lists_profiles_supported_by_the_selected_group(self) -> None:
        from domain_defaults import NODE_PROVISION_PROFILES
        self.browser_probe("/nodes", ["nodes/state.js", "nodes/module_config.js"], """
function renderModulePresets() {}
""", """
nodes = [
  {name: "toolkit", group: "network_toolkit_active", selected_profiles: ["network-toolkit"]},
  {name: "manual", group: "manual", selected_profiles: []},
  {name: "rocky", group: "manual", callback_profile: "uefi-x86_64", callback_installer_family: "rocky", selected_profiles: []},
  {name: "pi3", group: "rpi_3bplus_active", selected_profiles: []},
  {name: "nas", group: "unraid", selected_profiles: []},
];
profiles = PROFILE_LIST;
renderNodeSelector();
const visibleIds = (name) => {
  provisionNode.value = name;
  selectedModuleId = "";
  renderModuleSection();
  return [...document.querySelectorAll("tr[data-module-id]")].map((row) => row.dataset.moduleId);
};
const toolkit = visibleIds("toolkit");
check(toolkit.includes("network-toolkit") && toolkit.includes("tailscale") && toolkit.includes("baseline"), "toolkit modules are shown");
check(toolkit.includes("callback-sites"), "callback sites can be configured on toolkit nodes");
check(!toolkit.includes("docker") && !toolkit.includes("kubernetes") && !toolkit.includes("telegraf"), "unsupported modules are hidden for toolkit");
check(toolkit.includes("cgroups") && toolkit.includes("systemd"), "shared Linux maintenance modules are available for toolkit");
const manual = visibleIds("manual");
check(manual.includes("package-manager") && manual.includes("baseline") && manual.includes("tailscale") && manual.includes("kubernetes"), "manual Linux nodes show registered compatible modules");
check(!manual.includes("network-toolkit") && !manual.includes("cgroups"), "manual nodes do not get appliance- or Pi-only modules");
const rocky = visibleIds("rocky");
check(rocky.length === 3 && rocky.includes("package-manager") && rocky.includes("tcp-congestion") && rocky.includes("network-facts"), "Rocky UEFI nodes only get compatible modules and read-only facts");
const pi3 = visibleIds("pi3");
check(pi3.includes("kubernetes") && pi3.includes("telegraf") && !pi3.includes("network-toolkit") && !pi3.includes("docker"), "Pi 3B+ modules follow its profile");
check(pi3.includes("callback-sites"), "callback sites are available on supported Pi nodes");
const nas = visibleIds("nas");
check(!nas.includes("package-manager") && !nas.includes("tcp-congestion") && !nas.includes("baseline"), "Linux modules are hidden for Unraid");
""".replace("PROFILE_LIST", json.dumps(NODE_PROVISION_PROFILES)))

    def test_unrecognized_node_groups_have_no_implicit_profiles(self) -> None:
        self.assertEqual(services.node_state._default_profiles_for_group("provisioned"), [])
        self.assertEqual(
            services.node_state._effective_node_profiles(
                {"name": "node", "group": "provisioned"},
                {"node_configs": {"node": ["baseline", "package-manager"]}},
            ),
            ["package-manager"],
        )
        self.assertIn("baseline", services.node_state._default_profiles_for_group("manual"))
        rocky_node = {
            "name": "rocky",
            "group": "manual",
            "callback_profile": "uefi-x86_64",
            "callback_installer_family": "rocky",
        }
        self.assertEqual(
            services.node_state._effective_node_profiles(
                rocky_node,
                {"node_configs": {"rocky": ["baseline", "package-manager"]}},
            ),
            ["package-manager"],
        )
        self.assertEqual(
            services.node_state._profiles_to_run(
                rocky_node,
                {"node_configs": {"rocky": ["baseline", "systemd", "package-manager"]}},
                ["baseline", "systemd", "package-manager"],
            ),
            ["package-manager"],
        )
        self.assertEqual(services.node_state._profiles_to_run(rocky_node, {}, ["tcp-congestion"]), ["tcp-congestion"])

    def test_package_update_requires_explicit_single_node_reboot_confirmation(self) -> None:
        base = {"node": "node", "mode": "apply", "profile_ids": ["package-manager"], "package_update": True, "confirm_reboot": True}
        with patch("routes.nodes._node_ops_inventory_view", return_value=[{"name": "node", "group": "manual"}]), \
             patch("routes.nodes._load_node_provisioning", return_value={}), \
             patch("routes.nodes._save_node_provisioning") as save, \
             patch("routes.nodes._start_node_provision_job", return_value="package-job") as start:
            for override in (
                {"confirm_reboot": False}, {"node": ""}, {"mode": "check"},
                {"profile_ids": ["package-manager", "baseline"]}, {"package_update": "true"},
            ):
                response = self.client.post("/api/nodes/provision", json={**base, **override})
                self.assertEqual(response.status_code, 400, response.get_json())
            start.assert_not_called()
            response = self.client.post("/api/nodes/provision", json=base)
            self.assertEqual(response.status_code, 202, response.get_json())
            start.assert_called_once_with(["node"], "apply", True, ["package-manager"], package_update=True)
            save.assert_not_called()

    def test_package_reboot_action_is_transient_even_if_stored_inputs_contain_it(self) -> None:
        state = {"node_inputs": {"node": {"package-manager": {"packages": "curl", "action": "update-reboot"}}}}
        with patch("services.node_runs._load_node_provisioning", return_value=state), \
             patch("services.node_runs._save_node_provisioning"), \
             patch("services.node_runs._node_ops_inventory_view", return_value=[{"name": "node", "group": "manual"}]), \
             patch("services.node_runs._preferred_node_connect_target", return_value=("", "")), \
             patch("services.node_runs._run_node_profile", return_value={"status": "ok"}) as run:
            services.node_runs._apply_node_provisioning("node", ["package-manager"], "apply", True, package_update=True)
            self.assertEqual(run.call_args.kwargs["profile_inputs"]["action"], "update-reboot")
            services.node_runs._apply_node_provisioning("node", ["package-manager"], "apply", True)
            self.assertEqual(run.call_args.kwargs["profile_inputs"]["action"], "install")
            self.assertEqual(state["node_inputs"]["node"]["package-manager"]["action"], "update-reboot")
            with self.assertRaises(ValueError):
                services.node_runs._apply_node_provisioning("node", ["baseline"], "apply", True, package_update=True)

    def test_package_input_rejects_options_versions_and_wildcards(self) -> None:
        with patch("routes.nodes._node_ops_inventory_view", return_value=[{"name": "node"}]), \
             patch("routes.nodes._load_node_provisioning", return_value={"node_configs": {"node": ["package-manager"]}}), \
             patch("routes.nodes._save_node_provisioning") as save:
            for packages in ("--allow-unauthenticated", "*", "curl=1.0", "https://example.invalid/pkg", "curl;reboot"):
                response = self.client.post("/api/nodes/node-inputs", json={
                    "node": "node", "profile_inputs": {"package-manager": {"packages": packages}},
                })
                self.assertEqual(response.status_code, 400, response.get_json())
            save.assert_not_called()

    def test_package_manager_browser_uses_cloud_init_and_confirms_a_separate_update(self) -> None:
        from domain_defaults import NODE_PROVISION_PROFILES
        profile = next(p for p in NODE_PROVISION_PROFILES if p["id"] == "package-manager")
        self.browser_probe("/nodes", ["nodes/state.js", "nodes/module_config.js", "nodes/provisioning.js"], """
let requests = [];
let allowReboot = false;
let confirmations = [];
window.confirm = (text) => { confirmations.push(text); return allowReboot; };
function renderModulePresets() {}
async function loadSummary() {}
window.fetch = async (url, options = {}) => {
  requests.push({url, options});
  if (url === "/api/nodes/provision") return {ok: true, json: async () => ({ok: true, job_id: "job"})};
  if (url.includes("/provision/jobs/")) return {ok: true, json: async () => ({ok: true, job: {status: "completed", results: []}})};
  return {ok: true, json: async () => ({ok: true, readable: [], fields: {}})};
};
""", """
nodes = [{name: "linux-node", group: "custom-linux", selected_profiles: []}];
profiles = [PROFILE];
renderNodeSelector();
selectedModuleId = "package-manager";
renderModuleSection();
check(document.querySelector("#module-status-body").textContent.includes("Package Manager"), "shared module is available for arbitrary Linux group");
check(document.querySelector("#profile-module-body").children.length === 0, "wildcard module is not profile-specific");
check(document.getElementById("module-apply").textContent === "Install packages", "installation is separate from system updates");
applyLiveConfig({readable: ["packages"], fields: {packages: "git, curl"}});
const field = document.getElementById("module-field-packages");
check(field.value === "git, curl", "package names are populated from cloud-init");
field.value = "htop";
field.dispatchEvent(new Event("input"));
applyLiveConfig({readable: ["packages"], fields: {packages: "git, curl"}});
check(field.value === "htop", "late reads preserve edits");
const update = document.getElementById("package-update-reboot");
runAnsible.checked = true;
update.click();
await tick();
check(!requests.length, "declining reboot sends no request");
runAnsible.checked = false;
allowReboot = true;
update.click();
await tick();
check(!requests.length, "disabled Ansible cannot reboot");
runAnsible.checked = true;
update.click();
await tick();
const request = requests.find(item => item.url === "/api/nodes/provision");
const body = JSON.parse(request.options.body);
check(body.node === "linux-node" && body.package_update === true && body.confirm_reboot === true, "confirmed update targets exactly one node");
check(JSON.stringify(body.profile_ids) === '["package-manager"]', "update cannot run other modules");
check(confirmations[0].includes("ALL system packages") && confirmations[0].includes("reboot"), "confirmation explains full update and reboot");
check(!("action" in collectModuleInputs()), "reboot action cannot be saved as module input");
""".replace("PROFILE", json.dumps(profile)))

    def test_nodes_page_exposes_profile_segment_and_galaxy_controls(self) -> None:
        response = self.client.get("/nodes")
        self.assertEqual(response.status_code, 200)
        text = response.get_data(as_text=True)
        self.assertIn("User-defined profile segments", text)
        self.assertIn("Ansible Galaxy requirements", text)

    def test_profile_segments_api_round_trips(self) -> None:
        response = self.client.post(
            "/api/nodes/profile-segments",
            json={
                "profile_id": "docker",
                "segment_name": "docker-override",
                "config_block": "version: '3.8'\nservices:\n  app:\n    image: example",
                "defaults_json": '{"image":"example:latest"}',
                "galaxy_requirements": ["community.general", "ansible.posix"],
            },
        )
        self.assertEqual(response.status_code, 200)
        payload = response.get_json()
        self.assertTrue(payload["ok"])
        self.assertEqual(payload["profile_id"], "docker")

        loaded = self.client.get("/api/nodes/profile-segments")
        self.assertEqual(loaded.status_code, 200)
        loaded_payload = loaded.get_json()
        self.assertTrue(loaded_payload["ok"])
        self.assertIn("docker", loaded_payload["segments"])
        self.assertEqual(loaded_payload["segments"]["docker"][0]["name"], "docker-override")

    def test_node_ops_page_exposes_manual_node_selector(self) -> None:
        response = self.client.get("/nodes")
        self.assertEqual(response.status_code, 200)
        text = self.page_text(response)
        self.assertIn('id="manual-node-selector"', text)
        self.assertIn("Add / Update Manual Node", text)
        self.assertNotIn('id="prune-stale-nodes"', text)
        self.assertIn('id="boot-log-panel"', text)
        self.assertIn('/api/state/source-of-truth', text)

    def test_node_ops_page_guides_manual_node_edit_flow(self) -> None:
        response = self.client.get("/nodes")
        self.assertEqual(response.status_code, 200)
        text = response.get_data(as_text=True)
        self.assertIn("Choose a discovered or saved node", text)
        self.assertIn("Create new node", text)

    def test_node_ops_page_uses_compact_profile_dropdown(self) -> None:
        response = self.client.get("/nodes")
        self.assertEqual(response.status_code, 200)
        text = response.get_data(as_text=True)
        self.assertNotIn('id="profile-select"', text)
        self.assertIn('id="module-status-body"', text)
        self.assertIn("Active On Node", text)

    def test_node_ops_page_exposes_module_configuration_section(self) -> None:
        response = self.client.get("/nodes")
        self.assertEqual(response.status_code, 200)
        text = self.page_text(response)
        self.assertIn('id="module-configuration"', text)
        self.assertIn('id="module-status-body"', text)
        self.assertIn('id="module-detail"', text)
        self.assertIn('id="module-save-inputs"', text)
        self.assertIn('id="module-check"', text)
        self.assertIn('id="module-apply"', text)
        self.assertIn('id="provision-node"', text)
        self.assertIn('id="run-ansible"', text)
        self.assertIn("renderModuleSection", text)
        self.assertIn("data-module-field", text)
        self.assertIn("data-module-type", text)
        self.assertIn('spec.input_type || "text"', text)
        self.assertIn('"light-worker" : "worker"', text)
        self.assertIn("Rack layout:", text)
        self.assertIn("appendModuleFieldTooltip(spec, label)", text)

    def test_node_ops_page_exposes_longhorn_storage_guidance(self) -> None:
        response = self.client.get("/nodes")
        self.assertEqual(response.status_code, 200)
        text = self.page_text(response)
        self.assertIn("Longhorn data lives only on NVMe", text)
        self.assertIn("default replica count at 2", text)
        self.assertIn("On Pi workers this module only prepares the node", text)
        self.assertIn("install the chart separately using a Helm configuration", text)

    def test_longhorn_install_guidance_is_visible_when_configuring_a_worker(self) -> None:
        from domain_defaults import NODE_PROVISION_PROFILES
        profile = next(p for p in NODE_PROVISION_PROFILES if p["id"] == "longhorn")
        self.browser_probe("/nodes", ["nodes/state.js", "nodes/module_config.js"], """
function renderModulePresets() {}
""", """
nodes = [{name: "worker", group: "rpi5_active", selected_profiles: ["longhorn"]}];
profiles = [PROFILE];
renderNodeSelector();
selectedModuleId = "longhorn";
renderModuleSection();
const detail = document.getElementById("module-detail").textContent;
check(detail.includes("On Pi workers this module only prepares the node"), "worker limitation is visible");
check(detail.includes("install the chart separately using a Helm configuration"), "separate installation is visible");
""".replace("PROFILE", json.dumps(profile)))

    def test_live_read_marks_unselected_module_present_without_rebuilding_form(self) -> None:
        self.browser_probe("/nodes", ["nodes/state.js", "nodes/module_config.js"], """
function renderModulePresets() {}
""", """
nodes = [{name: "nuc", group: "x64_active", selected_profiles: []}];
profiles = [
  {id: "docker", label: "Docker", groups: ["*"], input_specs: [{id: "docker_data_root", label: "Data root"}]},
  {id: "baseline", label: "Baseline", groups: ["*"], input_specs: []},
];
renderNodeSelector();
selectedModuleId = "docker";
renderModuleSection();
const chip = (id) => document.querySelector(`tr[data-module-id='${id}'] .status-chip`);
check(chip("docker").textContent === "inactive", "unread module starts inactive");
const field = document.querySelector("[data-module-field]");
liveConfigCache[liveKey("nuc", "docker")] = {ok: true, fields: {docker_data_root: "/var/lib/docker"}, readable: ["docker_data_root"]};
liveConfigCache[liveKey("nuc", "baseline")] = {ok: true, fields: {enable_fail2ban: "false"}, readable: ["enable_fail2ban"]};
updateModuleChips();
check(chip("docker").textContent === "present" && chip("docker").classList.contains("present"), "found settings mark the module present");
check(chip("baseline").textContent === "inactive", "only false or blank values stay inactive");
check(document.querySelector("[data-module-field]") === field, "the form being edited is not rebuilt");
nodes[0].selected_profiles = ["docker"];
updateModuleChips();
check(chip("docker").textContent === "active", "a saved selection still reads active");
""")

    def test_settings_reset_node_ops(self) -> None:
        summary = self.client.get("/api/nodes/summary")
        self.assertEqual(summary.status_code, 200)
        nodes = summary.get_json().get("nodes") or []
        if not nodes:
            self.skipTest("No active nodes in inventory for settings reset test")

        node_name = nodes[0]["name"]

        set_profiles = self.client.post(
            "/api/nodes/node-configs",
            json={"node": node_name, "profile_ids": ["telegraf"]},
        )
        self.assertEqual(set_profiles.status_code, 200)

        set_inputs = self.client.post(
            "/api/nodes/node-inputs",
            json={
                "node": node_name,
                "profile_inputs": {
                    "telegraf": {
                        "influx_endpoint": "https://influx.example:8086",
                        "influx_bucket": "telegraf",
                        "influx_org": "homelab",
                        "influx_access_key": "access",
                        "influx_secret_key": "secret",
                    }
                },
            },
        )
        self.assertEqual(set_inputs.status_code, 200)

        reset = self.client.post("/api/settings/reset", json={"scope": "node_ops"})
        self.assertEqual(reset.status_code, 200)
        reset_payload = reset.get_json()
        self.assertTrue(reset_payload["ok"])
        self.assertEqual(reset_payload["scope"], "node_ops")

        after_profiles = self.client.get("/api/nodes/profiles")
        self.assertEqual(after_profiles.status_code, 200)
        after_payload = after_profiles.get_json()
        self.assertEqual(after_payload.get("node_configs"), {})
        self.assertEqual(after_payload.get("node_inputs"), {})

    def test_settings_reset_node_ops_deletes_ssh_material(self) -> None:
        create_key = self.client.post(
            "/api/ssh/generate",
            json={"key_name": "reset-me-key", "comment": "test", "mode": "generate"},
        )
        self.assertEqual(create_key.status_code, 200)

        before = self.client.get("/api/ssh/keys")
        self.assertEqual(before.status_code, 200)
        before_keys = before.get_json().get("keys") or []
        self.assertTrue(any(k.get("key_name") == "reset-me-key" for k in before_keys))

        reset = self.client.post("/api/settings/reset", json={"scope": "node_ops"})
        self.assertEqual(reset.status_code, 200)
        reset_payload = reset.get_json()
        self.assertTrue(reset_payload["ok"])
        self.assertGreaterEqual(int(reset_payload.get("reset", {}).get("deleted_ssh_files", 0)), 1)

        after = self.client.get("/api/ssh/keys")
        self.assertEqual(after.status_code, 200)
        after_keys = after.get_json().get("keys") or []
        self.assertFalse(any(k.get("key_name") == "reset-me-key" for k in after_keys))

    def test_node_profile_assignment_and_check(self) -> None:
        summary = self.client.get("/api/nodes/summary")
        self.assertEqual(summary.status_code, 200)
        summary_payload = summary.get_json()
        self.assertTrue(summary_payload["ok"])

        nodes = summary_payload.get("nodes") or []
        if not nodes:
            self.skipTest("No active nodes in inventory for node provisioning test")

        node_name = nodes[0]["name"]

        set_profiles = self.client.post(
            "/api/nodes/node-configs",
            json={"node": node_name, "profile_ids": ["baseline", "tailscale"]},
        )
        self.assertEqual(set_profiles.status_code, 200)
        set_payload = set_profiles.get_json()
        self.assertTrue(set_payload["ok"])
        self.assertEqual(set_payload["profile_ids"], ["baseline", "tailscale"])

        save_inputs = self.client.post(
            "/api/nodes/node-inputs",
            json={
                "node": node_name,
                "profile_inputs": {
                    "tailscale": {
                        "auth_key": "tskey-auth-test",
                        "tailnet": "tail00c2ce.ts.net",
                    },
                    "baseline": {
                        "timezone": "UTC",
                    },
                },
            },
        )
        self.assertEqual(save_inputs.status_code, 200)
        self.assertTrue(save_inputs.get_json()["ok"])

        run_check = self.client.post(
            "/api/nodes/provision",
            json={"node": node_name, "mode": "check", "run_ansible": False},
        )
        self.assertEqual(run_check.status_code, 200)
        run_payload = run_check.get_json()
        self.assertTrue(run_payload["ok"])
        self.assertEqual(run_payload["mode"], "check")
        self.assertEqual(len(run_payload["results"]), 1)

        node_result = run_payload["results"][0]
        self.assertEqual(node_result["node"], node_name)
        self.assertGreaterEqual(len(node_result["results"]), 1)
        self.assertTrue(all(item["status"] == "planned" for item in node_result["results"]))

        summary_after = self.client.get("/api/nodes/summary")
        self.assertEqual(summary_after.status_code, 200)
        payload_after = summary_after.get_json()
        match = [n for n in payload_after.get("nodes", []) if n.get("name") == node_name]
        self.assertTrue(match)
        self.assertEqual(match[0].get("selected_profiles"), ["baseline", "tailscale"])
        latest_check = match[0].get("latest_check", {})
        self.assertEqual(latest_check.get("status"), "planned")
        self.assertEqual(latest_check.get("mode"), "check")

    def test_nodes_profiles_exposes_longhorn_profile_inputs(self) -> None:
        response = self.client.get("/api/nodes/profiles")
        self.assertEqual(response.status_code, 200)
        payload = response.get_json()
        self.assertTrue(payload.get("ok"))

        profiles = payload.get("profiles", [])
        match = next((p for p in profiles if str(p.get("id", "")) == "longhorn"), None)
        self.assertIsNotNone(match)
        self.assertEqual(match.get("groups"), ["rpi5_active"])

        specs = match.get("input_specs", []) if isinstance(match, dict) else []
        spec_ids = {str(spec.get("id", "")) for spec in specs if isinstance(spec, dict)}
        self.assertIn("storage_path", spec_ids)
        self.assertIn("default_replica_count", spec_ids)
        self.assertIn("set_default_storage_class", spec_ids)
        self.assertIn("install_chart", spec_ids)

    def test_nodes_profiles_expose_typed_module_fields(self) -> None:
        response = self.client.get("/api/nodes/profiles")
        self.assertEqual(response.status_code, 200)
        profiles = {p.get("id"): p for p in response.get_json().get("profiles", [])}

        tailscale_specs = {s["id"]: s for s in profiles["tailscale"]["input_specs"]}
        self.assertIn("hostname", tailscale_specs)
        self.assertEqual(tailscale_specs["advertise_tags"].get("input_type"), "csv")
        self.assertEqual(tailscale_specs["advertise_exit_node"].get("input_type"), "checkbox")
        self.assertEqual(tailscale_specs["enable_ssh"].get("input_type"), "checkbox")

        kubernetes_specs = {s["id"]: s for s in profiles["kubernetes"]["input_specs"]}
        self.assertEqual(kubernetes_specs["k3s_config"].get("input_type"), "textarea")
        self.assertEqual(kubernetes_specs["k3s_security_baseline"].get("input_type"), "checkbox")
        self.assertNotIn("cluster_name", kubernetes_specs)
        self.assertNotIn("pod_cidr", kubernetes_specs)
        self.assertNotIn("service_cidr", kubernetes_specs)

        baseline_specs = {s["id"]: s for s in profiles["baseline"]["input_specs"]}
        self.assertEqual(baseline_specs["packages"].get("input_type"), "csv")
        self.assertTrue(baseline_specs["enable_hardware_checks"].get("default"))

        tcp_specs = {s["id"]: s for s in profiles["tcp-congestion"]["input_specs"]}
        self.assertTrue(tcp_specs["algorithm"]["required"])
        self.assertEqual(tcp_specs["action"]["options"], ["load-only", "set-default"])
        self.assertEqual(tcp_specs["action"]["default"], "load-only")

        telegraf_ids = {s["id"] for s in profiles["telegraf"]["input_specs"]}
        self.assertIn("telegraf_config_url", telegraf_ids)

        longhorn_specs = {s["id"]: s for s in profiles["longhorn"]["input_specs"]}
        self.assertEqual(longhorn_specs["install_chart"].get("input_type"), "checkbox")
        self.assertTrue(longhorn_specs["install_chart"].get("default"))
        self.assertEqual(longhorn_specs["storage_disk"].get("default"), "auto")

        kubernetes_specs = {s["id"]: s for s in profiles["kubernetes"]["input_specs"]}
        self.assertTrue(kubernetes_specs["server_token"].get("sensitive"))
        self.assertEqual(kubernetes_specs["node_role"].get("input_type"), "select")
        self.assertEqual(kubernetes_specs["node_role"].get("options"), ["worker"])
        self.assertEqual(
            kubernetes_specs["node_role"].get("options_by_group"),
            {
                "rpi5_active": ["worker", "control-plane", "utility"],
                "rpi4_active": ["worker", "control-plane", "utility"],
                "rpi_3bplus_active": ["light-worker", "utility", "control-plane"],
                "linux_x64_active": ["worker", "control-plane", "utility"],
            },
        )

    def test_node_module_input_saves_merge_and_redact_secrets(self) -> None:
        summary = self.client.get("/api/nodes/summary")
        self.assertEqual(summary.status_code, 200)
        nodes = summary.get_json().get("nodes") or []
        if not nodes:
            self.skipTest("No active nodes for module input merge test")
        node_name = nodes[0]["name"]

        set_profiles = self.client.post(
            "/api/nodes/node-configs",
            json={"node": node_name, "profile_ids": ["tailscale", "kubernetes"]},
        )
        self.assertEqual(set_profiles.status_code, 200)

        first_save = self.client.post(
            "/api/nodes/node-inputs",
            json={
                "node": node_name,
                "profile_inputs": {
                    "tailscale": {"auth_key": "test-tail-key-secret", "tailnet": "tail00c2ce.ts.net"},
                    "kubernetes": {
                        "node_role": "control-plane",
                        "server_endpoint": "https://100.65.24.76:6443",
                        "server_token": "test-k3s-token-secret",
                        "node_ip": "100.103.181.86",
                    },
                },
            },
        )
        self.assertEqual(first_save.status_code, 200)

        second_save = self.client.post(
            "/api/nodes/node-inputs",
            json={"node": node_name, "profile_inputs": {"kubernetes": {"node_ip": "100.103.181.86"}}},
        )
        self.assertEqual(second_save.status_code, 200)

        profiles_response = self.client.get("/api/nodes/profiles")
        saved = profiles_response.get_json()["node_inputs"][node_name]
        self.assertEqual(saved["tailscale"]["tailnet"], "tail00c2ce.ts.net")
        self.assertEqual(saved["tailscale"]["auth_key"], "__CONFIGURED__")
        self.assertEqual(saved["kubernetes"]["server_token"], "__CONFIGURED__")
        self.assertEqual(saved["kubernetes"]["node_ip"], "100.103.181.86")
        self.assertNotIn("test-tail-key-secret", json.dumps(profiles_response.get_json()))
        self.assertNotIn("test-k3s-token-secret", json.dumps(profiles_response.get_json()))

        summary_response = self.client.get("/api/nodes/summary")
        self.assertNotIn("test-k3s-token-secret", json.dumps(summary_response.get_json()))

    def test_node_provision_check_mode_uses_background_job_when_ansible_enabled(self) -> None:
        summary = self.client.get("/api/nodes/summary")
        self.assertEqual(summary.status_code, 200)
        payload = summary.get_json()
        nodes = payload.get("nodes") or []
        if not nodes:
            self.skipTest("No active nodes in inventory for async provision job test")

        node_name = nodes[0]["name"]
        with patch("services.provision_jobs.threading.Thread") as thread:
            response = self.client.post(
                "/api/nodes/provision",
                json={"node": node_name, "mode": "check", "run_ansible": True},
            )
            thread.return_value.start.assert_called_once()
        self.assertEqual(response.status_code, 202)
        payload = response.get_json()
        self.assertTrue(payload["ok"])
        self.assertIn("job_id", payload)
        self.assertEqual(payload["mode"], "check")

        status_response = self.client.get(f"/api/nodes/provision/jobs/{payload['job_id']}")
        self.assertEqual(status_response.status_code, 200)
        job = status_response.get_json()["job"]
        self.assertIn(job["status"], {"queued", "running", "completed", "failed"})

    def test_node_provision_apply_mode_persists_plan_only_results(self) -> None:
        summary = self.client.get("/api/nodes/summary")
        self.assertEqual(summary.status_code, 200)
        payload = summary.get_json()
        nodes = payload.get("nodes") or []
        if not nodes:
            self.skipTest("No active nodes in inventory for apply-mode provisioning test")

        node_name = nodes[0]["name"]

        set_profiles = self.client.post(
            "/api/nodes/node-configs",
            json={"node": node_name, "profile_ids": ["baseline", "docker"]},
        )
        self.assertEqual(set_profiles.status_code, 200)
        self.assertTrue(set_profiles.get_json()["ok"])

        apply_result = self.client.post(
            "/api/nodes/provision",
            json={"node": node_name, "mode": "apply", "run_ansible": False},
        )
        self.assertEqual(apply_result.status_code, 200)
        apply_payload = apply_result.get_json()
        self.assertTrue(apply_payload["ok"])
        self.assertEqual(apply_payload["mode"], "apply")
        self.assertEqual(apply_payload["results"][0]["node"], node_name)

        state = services.node_state._load_node_provisioning()
        node_results = state.get("results", {}).get(node_name, {})
        self.assertTrue(node_results)
        self.assertTrue(all(item["status"] == "planned" for item in node_results.values()))

    def test_node_provision_supports_profile_filter_for_single_module(self) -> None:
        summary = self.client.get("/api/nodes/summary")
        self.assertEqual(summary.status_code, 200)
        nodes = summary.get_json().get("nodes") or []
        if not nodes:
            self.skipTest("No active nodes in inventory for module filter test")

        node_name = nodes[0]["name"]
        set_profiles = self.client.post(
            "/api/nodes/node-configs",
            json={"node": node_name, "profile_ids": ["baseline", "tailscale"]},
        )
        self.assertEqual(set_profiles.status_code, 200)

        response = self.client.post(
            "/api/nodes/provision",
            json={"node": node_name, "mode": "check", "run_ansible": False, "profile_ids": ["baseline"]},
        )
        self.assertEqual(response.status_code, 200)
        payload = response.get_json()
        self.assertTrue(payload["ok"])
        node_results = payload["results"][0]["results"]
        self.assertEqual([item["profile_id"] for item in node_results], ["baseline"])

    def test_a_module_named_by_the_user_runs_even_when_not_selected_for_the_node(self) -> None:
        name = "named-module-node"
        added = self.client.post("/api/nodes/manual-nodes", json={"name": name, "group": "rpi5_active", "certificate": "test-cert"})
        self.assertEqual(added.status_code, 200)
        self.addCleanup(self.client.delete, f"/api/nodes/manual-nodes/{name}")
        self.client.post("/api/nodes/node-configs", json={"node": name, "profile_ids": ["baseline"]})

        checked = self.client.post("/api/nodes/provision", json={"node": name, "mode": "check", "run_ansible": False, "profile_ids": ["longhorn"]})
        self.assertEqual(checked.status_code, 200)
        self.assertEqual([r["profile_id"] for r in checked.get_json()["results"][0]["results"]], ["longhorn"])
        self.assertEqual(services.node_state._load_node_provisioning()["node_configs"][name], ["baseline"], "a check does not change the selection")

        applied = self.client.post("/api/nodes/provision", json={"node": name, "mode": "apply", "run_ansible": False, "profile_ids": ["longhorn"]})
        self.assertEqual(applied.status_code, 200)
        self.assertEqual([r["profile_id"] for r in applied.get_json()["results"][0]["results"]], ["longhorn"])
        self.assertEqual(services.node_state._load_node_provisioning()["node_configs"][name], ["baseline", "longhorn"])

    def test_a_module_that_does_not_apply_to_the_nodes_group_is_refused_with_a_reason(self) -> None:
        name = "wrong-group-node"
        added = self.client.post("/api/nodes/manual-nodes", json={"name": name, "group": "manual", "certificate": "test-cert"})
        self.assertEqual(added.status_code, 200)
        self.addCleanup(self.client.delete, f"/api/nodes/manual-nodes/{name}")
        response = self.client.post("/api/nodes/provision", json={"node": name, "mode": "apply", "run_ansible": False, "profile_ids": ["longhorn"]})
        self.assertEqual(response.status_code, 400)
        error = response.get_json()["error"]
        self.assertIn("Longhorn", error)
        self.assertIn("group manual", error)

    def test_long_run_output_keeps_its_end_and_says_the_start_was_dropped(self) -> None:
        clip = services.node_runs._clip_output
        self.assertEqual(clip("short"), "short")
        tail = "PLAY RECAP\nnode : ok=9"
        clipped = clip("x" * 500 + tail, limit=100)
        self.assertTrue(clipped.startswith("[earlier output truncated]"))
        self.assertTrue(clipped.endswith(tail))
        self.assertGreater(services.node_runs.OUTPUT_LIMIT, 12000)

    def test_provision_log_shows_each_modules_output_in_full(self) -> None:
        script = self.client.get("/static/nodes/provisioning.js").get_data(as_text=True)
        self.assertNotIn("slice(0, 500)", script)
        self.assertNotIn("shortOutput", script)

    def test_node_provision_rejects_non_array_profile_filter(self) -> None:
        response = self.client.post(
            "/api/nodes/provision",
            json={"node": "", "mode": "check", "run_ansible": False, "profile_ids": "baseline"},
        )
        self.assertEqual(response.status_code, 400)
        self.assertIn("profile_ids must be an array", response.get_json().get("error", ""))

    def test_run_node_profile_uses_address_based_temp_inventory(self) -> None:
        seen: dict = {}
        with patch.object(services.node_runs.logger, "info"), patch.object(shutil, "which", return_value="/tmp/fake-ansible"), patch.object(
            subprocess, "run", side_effect=_ansible_run_recording_inventory(seen),
        ) as run_mock, patch_in("_ssh_private_key_preflight",
            return_value="",
        ):
            result = services.node_runs._run_node_profile(
                "he-test-node-1-aug-7",
                {"id": "docker", "tags": ["docker"]},
                mode="apply",
                run_ansible=True,
                profile_inputs={"password": "provisioning-secret-proof"},
                node_group="rpi5_active",
                node_address="192.0.2.10",
            )

        self.assertEqual(result["status"], "ok")
        cmd = run_mock.call_args.args[0]
        self.assertIn("-i", cmd)
        inventory_index = cmd.index("-i") + 1
        inventory_path = cmd[inventory_index]
        self.assertNotEqual(inventory_path, str(services.storage.INVENTORY_FILE))
        self.assertEqual(seen["path"], Path(inventory_path))
        self.assertFalse(Path(inventory_path).exists(), "temporary inventory is removed after the run")
        self.assertFalse(seen["vars_path"].exists(), "temporary secret vars file is removed after the run")
        self.assertEqual(seen["vars_mode"], 0o600)
        self.assertEqual(json.loads(seen["vars_text"])["provision_inputs"]["password"], "provisioning-secret-proof")
        self.assertNotIn("provisioning-secret-proof", " ".join(cmd))
        self.assertNotIn("provisioning-secret-proof", " ".join(result["command"]))
        inventory_text = seen["text"]
        self.assertIn("192.0.2.10", inventory_text)
        self.assertIn("he-test-node-1-aug-7", inventory_text)
        self.assertIn("ansible_user: jdizzle", inventory_text)
        self.assertIn("ansible_ssh_private_key_file", inventory_text)
        self.assertIn("rack-bootstrap-ed25519", inventory_text)
        self.assertIn("PreferredAuthentications=publickey", inventory_text)
        self.assertEqual(run_mock.call_args.kwargs["timeout"], 420)

    def test_kubernetes_profile_uses_extended_timeout(self) -> None:
        with patch.object(services.node_runs.logger, "info"), patch.object(
            shutil, "which", return_value="/tmp/fake-ansible"
        ), patch.object(
            subprocess,
            "run",
            return_value=SimpleNamespace(returncode=0, stdout="ok\n", stderr=""),
        ) as run_mock, patch_in("_ssh_private_key_preflight", return_value=""):
            result = services.node_runs._run_node_profile(
                "node-01",
                {"id": "kubernetes", "tags": ["kubernetes"]},
                mode="apply",
                run_ansible=True,
                profile_inputs={},
                node_group="linux_x64_active",
                node_address="192.0.2.10",
            )

        self.assertEqual(result["status"], "ok")
        self.assertEqual(run_mock.call_args.kwargs["timeout"], 1200)

    def test_run_node_profile_retains_partial_output_on_timeout(self) -> None:
        timeout = subprocess.TimeoutExpired(
            "ansible-playbook",
            1200,
            output=b"TASK [Wait for the system clock to synchronise]\n",
            stderr=b"connection closed",
        )
        with patch.object(services.node_runs.logger, "info"), patch.object(
            shutil, "which", return_value="/tmp/fake-ansible"
        ), patch.object(subprocess, "run", side_effect=timeout), patch_in(
            "_seed_known_host"
        ), patch_in("_ssh_private_key_preflight", return_value=""):
            result = services.node_runs._run_node_profile(
                "node-01",
                {"id": "kubernetes", "tags": ["kubernetes"]},
                mode="apply",
                run_ansible=True,
                profile_inputs={},
                node_group="linux_x64_active",
                node_address="192.0.2.10",
            )

        self.assertEqual(result["status"], "timeout")
        self.assertIn("Wait for the system clock to synchronise", result["output"])
        self.assertIn("connection closed", result["output"])

    def test_run_node_profile_nests_active_group_under_family_group(self) -> None:
        seen: dict = {}
        with patch.object(services.node_runs.logger, "info"), patch.object(shutil, "which", return_value="/tmp/fake-ansible"), patch.object(
            subprocess, "run", side_effect=_ansible_run_recording_inventory(seen),
        ), patch_in("_ssh_private_key_preflight",
            return_value="",
        ):
            services.node_runs._run_node_profile(
                "node-3b-01",
                {"id": "tailscale", "tags": ["tailscale"]},
                mode="apply",
                run_ansible=True,
                profile_inputs={},
                node_group="rpi_3bplus_active",
                node_address="192.0.2.20",
            )

        inventory_text = seen["text"]
        self.assertFalse(seen["path"].exists(), "temporary inventory is removed after the run")
        self.assertIn("rpi_3bplus:", inventory_text)
        self.assertIn("rpi_3bplus_active:", inventory_text)
        self.assertIn("node-3b-01", inventory_text)

    def test_run_node_profile_uses_appdata_backed_ssh_key_path(self) -> None:
        seen: dict = {}
        with patch.object(services.node_runs.logger, "info"), patch.object(shutil, "which", return_value="/tmp/fake-ansible"), patch.object(
            subprocess, "run", side_effect=_ansible_run_recording_inventory(seen),
        ), patch_in("_ssh_private_key_preflight",
            return_value="",
        ):
            services.node_runs._run_node_profile(
                "node-01",
                {"id": "docker", "tags": ["docker"]},
                mode="apply",
                run_ansible=True,
                profile_inputs={},
                node_group="rpi5_active",
                node_address="192.0.2.10",
            )

        inventory_text = seen["text"]
        expected_key_path = str(services.storage.KEYS_DIR / "rack-bootstrap-ed25519")
        self.assertIn(expected_key_path, inventory_text)
        self.assertNotIn("/home/jdizzle/Playbook/callback_site/data/ssh_keys/rack-bootstrap-ed25519", inventory_text)

    def test_run_node_profile_logs_start_and_completion(self) -> None:
        with patch.object(services.node_runs.logger, "info") as log_info, patch.object(shutil, "which", return_value="/tmp/fake-ansible"), patch.object(
            subprocess,
            "run",
            return_value=SimpleNamespace(returncode=0, stdout="ok\n", stderr=""),
        ) as run_mock, patch_in("_ssh_private_key_preflight",
            return_value="",
        ):
            result = services.node_runs._run_node_profile(
                "node-01",
                {"id": "docker", "tags": ["docker"]},
                mode="apply",
                run_ansible=True,
                profile_inputs={},
                node_address="192.0.2.10",
            )

        self.assertEqual(result["status"], "ok")
        self.assertEqual(run_mock.call_args.kwargs["stdin"], subprocess.DEVNULL)
        self.assertTrue(any("Starting provisioning" in str(call.args[0]) for call in log_info.call_args_list))
        self.assertTrue(any("Completed provisioning" in str(call.args[0]) for call in log_info.call_args_list))

    def test_run_node_profile_refuses_unverified_default_inventory_target(self) -> None:
        with patch.object(shutil, "which", return_value="/tmp/fake-ansible"), patch.object(
            subprocess,
            "run",
        ) as run_mock:
            result = services.node_runs._run_node_profile(
                "callback-only-node",
                {"id": "docker", "tags": ["docker"]},
                mode="apply",
                run_ansible=True,
                profile_inputs={},
            )

        self.assertEqual(result["status"], "failed")
        self.assertIn("No verified node address", result["output"])
        run_mock.assert_not_called()

    def test_node_inputs_ignore_unselected_profiles(self) -> None:
        summary = self.client.get("/api/nodes/summary")
        self.assertEqual(summary.status_code, 200)
        payload = summary.get_json()
        nodes = payload.get("nodes") or []
        if not nodes:
            self.skipTest("No active nodes in inventory for profile input scope test")

        node_name = nodes[0]["name"]

        set_profiles = self.client.post(
            "/api/nodes/node-configs",
            json={"node": node_name, "profile_ids": ["tailscale"]},
        )
        self.assertEqual(set_profiles.status_code, 200)

        save_inputs = self.client.post(
            "/api/nodes/node-inputs",
            json={
                "node": node_name,
                "profile_inputs": {
                    "tailscale": {
                        "auth_key": "tskey-auth-test",
                        "tailnet": "tail00c2ce.ts.net",
                    },
                    "telegraf": {
                        "influx_endpoint": "https://influx.example:8086",
                        "influx_bucket": "telegraf",
                        "influx_org": "homelab",
                        "influx_access_key": "access",
                        "influx_secret_key": "secret",
                    },
                },
            },
        )
        self.assertEqual(save_inputs.status_code, 200)

        profiles_state = self.client.get("/api/nodes/profiles")
        self.assertEqual(profiles_state.status_code, 200)
        node_inputs = profiles_state.get_json().get("node_inputs", {}).get(node_name, {})
        self.assertIn("tailscale", node_inputs)
        self.assertNotIn("telegraf", node_inputs)

    def test_node_provision_check_mode_does_not_require_profile_inputs(self) -> None:
        summary = self.client.get("/api/nodes/summary")
        self.assertEqual(summary.status_code, 200)
        payload = summary.get_json()
        nodes = payload.get("nodes") or []
        if not nodes:
            self.skipTest("No active nodes in inventory for input requirement test")

        node_name = nodes[0]["name"]

        set_profiles = self.client.post(
            "/api/nodes/node-configs",
            json={"node": node_name, "profile_ids": ["telegraf"]},
        )
        self.assertEqual(set_profiles.status_code, 200)

        check_missing = self.client.post(
            "/api/nodes/provision",
            json={"node": node_name, "mode": "check", "run_ansible": False},
        )
        self.assertEqual(check_missing.status_code, 200)
        missing_payload = check_missing.get_json()
        self.assertTrue(missing_payload["ok"])
        self.assertEqual(missing_payload["mode"], "check")
        self.assertEqual(missing_payload["results"][0]["mode"], "check")

    def test_apply_node_provisioning_includes_hardware_trigger_in_check_mode(self) -> None:
        fake_state = {"results": {}}
        with patch_in("_profile_map", return_value={"baseline": {"id": "baseline", "tags": ["baseline"]}}), patch_in("_load_node_provisioning",
            return_value=fake_state,
        ), patch_in("_node_profile_inputs", return_value={}), patch_in("_node_ops_inventory_view",
            return_value=[{"name": "node-01", "group": "rpi5_active", "address": "192.0.2.10"}],
        ), patch_in("_run_node_profile",
            return_value={
                "profile_id": "baseline",
                "status": "ok",
                "mode": "check",
                "checked_at": "2026-01-01T00:00:00+00:00",
                "output": "ok",
            },
        ), patch_in("_run_hardware_check_callback",
            return_value={
                "profile_id": "hardware_check_trigger",
                "status": "ok",
                "mode": "check",
                "checked_at": "2026-01-01T00:00:01+00:00",
                "output": "triggered",
            },
        ) as trigger_mock, patch_in("_save_node_provisioning"):
            result = services.node_runs._apply_node_provisioning("node-01", ["baseline"], mode="check", run_ansible=True)

        self.assertEqual(result["node"], "node-01")
        self.assertEqual(result["mode"], "check")
        self.assertTrue(any(item.get("profile_id") == "hardware_check_trigger" for item in result["results"]))
        trigger_mock.assert_called_once()

    def test_apply_stops_modules_after_failure_but_check_continues(self) -> None:
        profiles = {pid: {"id": pid} for pid in ("baseline", "kubernetes")}
        for mode, status in (
            ("apply", "failed"), ("apply", "timeout"), ("apply", "unavailable"), ("check", "failed"),
        ):
            with self.subTest(mode=mode, status=status):
                first = {"profile_id": "baseline", "status": status, "output": "prerequisite failed"}
                second = {"profile_id": "kubernetes", "status": "ok"}
                with patch_in("_profile_map", return_value=profiles), \
                     patch_in("_load_node_provisioning", return_value={"results": {}}), \
                     patch_in("_node_profile_inputs", return_value={}), \
                     patch_in("_node_ops_inventory_view", return_value=[{"name": "node-01", "group": "rpi5_active"}]), \
                     patch_in("_run_node_profile", side_effect=[first, second]) as run, \
                     patch_in("_run_hardware_check_callback", return_value={"profile_id": "hardware_check_trigger", "status": "ok"}), \
                     patch_in("_save_node_provisioning"):
                    result = services.node_runs._apply_node_provisioning(
                        "node-01", ["baseline", "kubernetes"], mode=mode, run_ansible=True,
                    )
                self.assertEqual(run.call_count, 1 if mode == "apply" else 2)
                self.assertEqual(result["results"][0], first)
                if mode == "apply":
                    self.assertEqual(result["results"], [first])

    def test_netbox_records_only_successful_real_applies(self) -> None:
        for mode, run_ansible, status in (
            ("apply", True, "ok"), ("apply", True, "failed"),
            ("apply", False, "planned"), ("check", True, "ok"),
        ):
            with self.subTest(mode=mode, run_ansible=run_ansible, status=status), \
                 patch_in("_profile_map", return_value={"baseline": {"id": "baseline"}}), \
                 patch_in("_load_node_provisioning", return_value={"results": {}}), \
                 patch_in("_node_profile_inputs", return_value={"baseline": {"timezone": "Etc/UTC"}}), \
                 patch_in("_node_ops_inventory_view", return_value=[{"name": "node-a", "address": "192.0.2.1"}]), \
                 patch_in("_preferred_node_connect_target", return_value=("192.0.2.1", "inventory")), \
                 patch_in("_run_node_profile", return_value={"profile_id": "baseline", "status": status}), \
                 patch_in("_run_hardware_check_callback", return_value={"status": "ok"}), \
                 patch_in("_save_node_provisioning"), \
                 patch("services.node_runs.netbox_sync.record_apply") as record:
                services.node_runs._apply_node_provisioning("node-a", ["baseline"], mode, run_ansible)
                self.assertEqual(record.call_count, int(mode == "apply" and run_ansible and status == "ok"))
                if record.called:
                    record.assert_called_once_with("node-a", "baseline", {"timezone": "Etc/UTC"})

    def test_netbox_record_failure_is_reported_without_claiming_apply_failed(self) -> None:
        with patch_in("_profile_map", return_value={"baseline": {"id": "baseline"}}), \
             patch_in("_load_node_provisioning", return_value={"results": {}}), \
             patch_in("_node_profile_inputs", return_value={}), \
             patch_in("_node_ops_inventory_view", return_value=[{"name": "node-a", "address": "192.0.2.1"}]), \
             patch_in("_preferred_node_connect_target", return_value=("192.0.2.1", "inventory")), \
             patch_in("_run_node_profile", return_value={"profile_id": "baseline", "status": "ok", "output": ""}), \
             patch_in("_save_node_provisioning"), \
             patch("services.node_runs.netbox_sync.record_apply", side_effect=OSError("disk full")), \
             self.assertLogs("services.node_runs", "ERROR"):
            result = services.node_runs._apply_node_provisioning("node-a", ["baseline"], "apply", True)
        item = result["results"][0]
        self.assertEqual(item["status"], "ok")
        self.assertEqual(item["netbox_sync_error"], "disk full")
        self.assertIn("NetBox configuration sync could not be queued", item["output"])

    def test_netbox_retains_success_before_a_later_module_fails(self) -> None:
        profiles = {pid: {"id": pid} for pid in ("baseline", "docker")}
        with patch_in("_profile_map", return_value=profiles), \
             patch_in("_load_node_provisioning", return_value={"results": {}}), \
             patch_in("_node_profile_inputs", return_value={"baseline": {"timezone": "UTC"}}), \
             patch_in("_node_ops_inventory_view", return_value=[{"name": "node-a", "address": "192.0.2.1"}]), \
             patch_in("_preferred_node_connect_target", return_value=("192.0.2.1", "inventory")), \
             patch_in("_run_node_profile", side_effect=[
                 {"profile_id": "baseline", "status": "ok"}, {"profile_id": "docker", "status": "failed"},
             ]), patch_in("_save_node_provisioning"), \
             patch("services.node_runs.netbox_sync.record_apply") as record:
            services.node_runs._apply_node_provisioning("node-a", ["baseline", "docker"], "apply", True)
        record.assert_called_once_with("node-a", "baseline", {"timezone": "UTC"})

    def test_long_run_does_not_overwrite_results_saved_for_other_nodes_meanwhile(self) -> None:
        services.node_state._save_node_provisioning({"node_configs": {}, "results": {}, "node_inputs": {}, "manual_nodes": {}})
        self.addCleanup(services.node_state._save_node_provisioning, {"node_configs": {}, "results": {}, "node_inputs": {}, "manual_nodes": {}})

        def slow_run(node_name, profile, **kwargs):
            # Another node finishes and saves while this one is still running.
            state = services.node_state._load_node_provisioning()
            state["results"]["node-b"] = {"baseline": {"status": "ok", "checked_at": "2026-01-01T00:00:00+00:00"}}
            services.node_state._save_node_provisioning(state)
            return {"profile_id": "baseline", "status": "ok", "mode": "check", "checked_at": "2026-01-01T00:00:05+00:00", "output": ""}

        with patch_in("_profile_map", return_value={"baseline": {"id": "baseline", "tags": ["baseline"]}}), patch_in(
            "_node_ops_inventory_view", return_value=[{"name": "node-a", "group": "rpi5_active", "address": "192.0.2.10"}]
        ), patch_in("_run_node_profile", side_effect=slow_run):
            services.node_runs._apply_node_provisioning("node-a", ["baseline"], mode="apply", run_ansible=True)

        results = services.node_state._load_node_provisioning()["results"]
        self.assertIn("node-b", results)
        self.assertIn("node-a", results)

    def test_run_hardware_check_callback_fails_fast_when_private_key_unreadable(self) -> None:
        with patch_in("_node_ops_inventory_view",
            return_value=[
                {
                    "name": "node-01",
                    "group": "rpi5_active",
                    "address": "192.0.2.10",
                    "node_username": "jdizzle",
                    "certificate": "rack-bootstrap-ed25519",
                }
            ],
        ), patch_in("_ssh_private_key_preflight", return_value="SSH private key is not readable"):
            result = services.node_runs._run_hardware_check_callback("node-01", node_group="rpi5_active", node_address="192.0.2.10")

        self.assertEqual(result.get("profile_id"), "hardware_check_trigger")
        self.assertEqual(result.get("status"), "failed")
        self.assertIn("not readable", str(result.get("output", "")))

    def test_run_hardware_check_callback_uses_ansible_setup_facts(self) -> None:
        with patch_in("_node_ops_inventory_view",
            return_value=[
                {
                    "name": "node-01",
                    "group": "rpi5_active",
                    "address": "192.0.2.10",
                    "node_username": "jdizzle",
                    "certificate": "rack-bootstrap-ed25519",
                }
            ],
        ), patch_in("_ssh_private_key_preflight", return_value=""), patch_in("_seed_known_host",
        ), patch_in("_default_callback_url",
            return_value="http://127.0.0.1:9/api/cloud-init/callback",  # closed port: never the live site
        ), patch.object(
            subprocess,
            "run",
            return_value=SimpleNamespace(returncode=0, stdout='{"ansible_facts": {"ansible_memtotal_mb": 2048, "ansible_product_name": "RPi 5", "ansible_architecture": "aarch64"}}', stderr=""),
        ) as run_mock, patch("services.node_runs.urlrequest.urlopen") as callback_mock:
            callback_mock.return_value.__enter__.return_value.read.return_value = b'{"ok":true}'
            result = services.node_runs._run_hardware_check_callback("node-01", node_group="rpi5_active", node_address="192.0.2.10")

        self.assertEqual(result.get("status"), "ok")
        payload = json.loads(callback_mock.call_args.args[0].data)
        self.assertEqual(payload["hardware"]["architecture"], "aarch64")
        command_texts = [" ".join(str(part) for part in call.args[0]) for call in run_mock.call_args_list]
        setup_cmd = next((text for text in command_texts if "ansible.builtin.setup" in text), "")
        self.assertTrue(setup_cmd, f"Expected ansible setup command in calls: {command_texts}")
        self.assertNotIn("ansible.builtin.shell", setup_cmd)
        self.assertNotIn("python3 - <<'PY'", setup_cmd)

    def test_hardware_check_endpoint_queues_only_known_node(self) -> None:
        with patch("routes.nodes._node_ops_inventory_view", return_value=[{"name": "node-01"}]), \
             patch("routes.nodes._start_node_provision_job", return_value="job-01") as start:
            response = self.client.post("/api/nodes/hardware-check", json={"node": "node-01"})
            self.assertEqual(response.status_code, 202)
            self.assertEqual(response.get_json()["job_id"], "job-01")
            start.assert_called_once_with(["node-01"], "hardware", True)
            self.assertEqual(self.client.post("/api/nodes/hardware-check", json={"node": "missing"}).status_code, 404)
            self.assertEqual(self.client.post("/api/nodes/hardware-check", json={}).status_code, 400)

    def test_node_row_hardware_action_uses_hardware_only_job(self) -> None:
        self.browser_probe("/nodes", ["nodes/state.js", "nodes/node_table.js", "nodes/provisioning.js"], """
let requests = [];
function profileById() { return null; }
function escapeHtml(value) { return String(value); }
async function loadSummary() {}
window.fetch = async (url, options = {}) => {
  requests.push({url, options});
  if (url === "/api/nodes/hardware-check") {
    return {ok: true, json: async () => ({ok: true, job_id: "job"})};
  }
  return {ok: true, json: async () => ({ok: true, job: {status: "completed", results: []}})};
};
""", """
nodes = [{name: "node-01", group: "rpi5_active"}];
runAnsible.checked = false;
renderRows();
document.querySelector('[data-node="node-01"][data-action="check"]').click();
await tick();
const request = requests.find(item => item.url === "/api/nodes/hardware-check");
check(request && JSON.parse(request.options.body).node === "node-01", "hardware row action requests the selected node");
check(!requests.some(item => item.url === "/api/nodes/provision"), "hardware row action does not check modules");
check(document.getElementById("provision-status").textContent.includes("finished successfully"), "reports hardware success");
""")

    def test_hardware_check_reports_callback_delivery_errors(self) -> None:
        with patch_in("_node_ops_inventory_view", return_value=[{"name": "node-01", "group": "rpi5_active"}]), \
             patch_in("_ssh_private_key_preflight", return_value=""), patch_in("_seed_known_host"), \
             patch.object(subprocess, "run", return_value=SimpleNamespace(
                 returncode=0, stdout='{"ansible_facts":{"ansible_product_name":"RPi 5"}}', stderr="",
             )), patch("services.node_runs.urlrequest.urlopen", side_effect=OSError("connection refused")):
            result = services.node_runs._run_hardware_check_callback("node-01", "rpi5_active", "192.0.2.10")
        self.assertEqual(result["status"], "failed")
        self.assertIn("callback delivery failed", result["output"])
        self.assertIn("connection refused", result["output"])

    def test_hardware_check_rejects_empty_facts(self) -> None:
        with patch_in("_node_ops_inventory_view", return_value=[{"name": "node-01"}]), \
             patch_in("_ssh_private_key_preflight", return_value=""), patch_in("_seed_known_host"), \
             patch.object(subprocess, "run", return_value=SimpleNamespace(returncode=0, stdout="not json", stderr="")), \
             patch("services.node_runs.urlrequest.urlopen") as callback:
            result = services.node_runs._run_hardware_check_callback("node-01", "rpi5_active", "192.0.2.10")
        self.assertEqual(result["status"], "failed")
        callback.assert_not_called()

    def test_run_hardware_check_callback_failed_output_includes_target_source_and_auth_hint(self) -> None:
        failure_output = "".join(
            [
                "Pseudo-terminal will not be allocated because stdin is not a terminal.\n",
                "Warning: Connection is not using a post-quantum key exchange algorithm.\n",
                'node-01 | UNREACHABLE! => {"changed": false, "msg": "Failed to connect to the host via ssh: Permission denied (publickey,password)", "unreachable": true}',
            ]
        )
        with patch_in("_node_ops_inventory_view",
            return_value=[
                {
                    "name": "node-01",
                    "group": "rpi5_active",
                    "address": "10.255.45.243",
                    "callback_source_ip": "192.168.2.20",
                    "node_username": "jdizzle",
                    "certificate": "rack-bootstrap-ed25519",
                }
            ],
        ), patch_in("_ssh_private_key_preflight", return_value=""), patch_in("_seed_known_host",
        ), patch_in("_preferred_node_connect_target", ["services.node_runs"], return_value=("10.255.45.243", "inventory"),
        ), patch.object(
            subprocess,
            "run",
            return_value=SimpleNamespace(returncode=4, stdout="", stderr=failure_output),
        ):
            result = services.node_runs._run_hardware_check_callback("node-01", node_group="rpi5_active", node_address="10.255.45.243")

        self.assertEqual(result.get("status"), "failed")
        text = str(result.get("output", ""))
        self.assertIn("SSH authentication failed", text)
        self.assertIn("post-quantum warning is informational", text)
        self.assertIn("Connect target source: inventory", text)
        self.assertNotIn("Connect target source: callback", text)

    def test_nodes_telegraf_test_uses_current_profile_inputs(self) -> None:
        summary = self.client.get("/api/nodes/summary")
        self.assertEqual(summary.status_code, 200)
        nodes = summary.get_json().get("nodes") or []
        if not nodes:
            self.skipTest("No active nodes in inventory for telegraf test endpoint")

        node_name = nodes[0]["name"]

        with patch_in("_telegraf_influx_dummy_check",
            return_value={"ok": True, "checks": [{"name": "health", "ok": True}]},
        ) as check_fn:
            response = self.client.post(
                "/api/nodes/telegraf/test",
                json={
                    "node": node_name,
                    "profile_inputs": {
                        "telegraf": {
                            "influx_endpoint": "https://influx.example:8086",
                            "influx_bucket": "telegraf",
                            "influx_org": "homelab",
                            "influx_access_key": "access",
                            "influx_secret_key": "secret",
                        }
                    },
                },
            )

        self.assertEqual(response.status_code, 200)
        payload = response.get_json()
        self.assertTrue(payload["ok"])
        check_fn.assert_called_once()
        called_inputs = check_fn.call_args.args[0]
        self.assertEqual(called_inputs.get("influx_endpoint"), "https://influx.example:8086")
        self.assertEqual(called_inputs.get("influx_bucket"), "telegraf")

    def test_nodes_telegraf_test_reports_missing_inputs(self) -> None:
        summary = self.client.get("/api/nodes/summary")
        self.assertEqual(summary.status_code, 200)
        nodes = summary.get_json().get("nodes") or []
        if not nodes:
            self.skipTest("No active nodes in inventory for telegraf validation test")

        node_name = nodes[0]["name"]
        response = self.client.post(
            "/api/nodes/telegraf/test",
            json={
                "node": node_name,
                "profile_inputs": {
                    "telegraf": {
                        "influx_endpoint": "",
                        "influx_bucket": "",
                        "influx_org": "",
                        "influx_access_key": "",
                        "influx_secret_key": "",
                    }
                },
            },
        )
        self.assertEqual(response.status_code, 400)
        payload = response.get_json()
        self.assertFalse(payload["ok"])
        result = payload.get("result", {})
        self.assertEqual(result.get("error"), "missing required telegraf inputs")
        self.assertTrue(result.get("missing"))

        save_inputs = self.client.post(
            "/api/nodes/node-inputs",
            json={
                "node": node_name,
                "profile_inputs": {
                    "telegraf": {
                        "influx_endpoint": "https://influx.example:8086",
                        "influx_bucket": "telegraf",
                        "influx_org": "homelab",
                        "influx_access_key": "access",
                        "influx_secret_key": "secret",
                    }
                },
            },
        )
        self.assertEqual(save_inputs.status_code, 200)
        self.assertTrue(save_inputs.get_json()["ok"])

        check_ok = self.client.post(
            "/api/nodes/provision",
            json={"node": node_name, "mode": "check", "run_ansible": False},
        )
        self.assertEqual(check_ok.status_code, 200)
        check_payload = check_ok.get_json()
        self.assertTrue(check_payload["ok"])
