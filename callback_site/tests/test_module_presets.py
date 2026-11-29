"""Saved module configurations: history, names, reuse across nodes, and settings drawn from SD profiles."""

from __future__ import annotations

import json

try:
    from .test_support import BaseCallbackSiteTest
except ImportError:
    from test_support import BaseCallbackSiteTest

import services.module_presets
import services.node_state
import services.sd_profiles

NODE_A = "preset-test-a"
NODE_B = "preset-test-b"
SECRET = "tskey-auth-SECRETVALUE"


class ModulePresetTests(BaseCallbackSiteTest):
    def test_inline_named_save_preserves_context_and_drafts_in_browser(self) -> None:
        self.browser_probe("/nodes", ["nodes/state.js", "nodes/module_config.js", "nodes/module_presets.js"], """
const posts = [];
let failed = false, releaseActivation, holdActivation = false, releaseListing, holdListing = false;
window.fetch = async (url, options = {}) => {
  if (!options.method) {
    if (holdListing) {
      holdListing = false;
      await new Promise(resolve => { releaseListing = resolve; });
    }
    return {ok: true, json: async () => ({ok: true, presets: [], sources: []})};
  }
  posts.push({url, body: JSON.parse(options.body)});
  if (url.endsWith("node-configs") && holdActivation) {
    holdActivation = false;
    await new Promise(resolve => { releaseActivation = resolve; });
  }
  if (failed) throw new Error("network interrupted");
  return {ok: true, json: async () => ({ok: true, name: "Lab"})};
};
async function loadSummary() { await renderModulePresets(); }
""", """
check(moduleNameToggle.disabled && getComputedStyle(moduleNameForm).display === "none",
  "editor collapsed and disabled without selection");
check(document.querySelector("#module-named-save").previousElementSibling.id === "module-save-inputs",
  "inline editor beside Save Module Inputs");
provisionNode.innerHTML = '<option value="node-a">A</option><option value="node-b">B</option>';
nodes = [{name: "node-a", selected_profiles: []}, {name: "node-b", selected_profiles: []}];
selectedModuleId = "baseline";
moduleDetailEl.innerHTML = '<input data-module-field="timezone" data-module-type="text" value="UTC">';
await renderModulePresets();
check(!moduleNameToggle.disabled && !modulePresetsEl.textContent.includes("Saved configurations"),
  "ready editor without verbose empty saved section");
moduleNameToggle.click();
check(document.activeElement === moduleNameInput && moduleNameToggle.hidden && !moduleNameForm.hidden,
  "opening replaces button and focuses input");
moduleNameInput.value = "draft";
await renderModulePresets();
check(moduleNameInput.value === "draft" && !moduleNameForm.hidden, "refresh preserves draft");
moduleNameCancel.click();
check(moduleNameForm.hidden && !moduleNameInput.value && document.activeElement === moduleNameToggle,
  "cancel resets and restores focus");
moduleNameToggle.click();
moduleNameInput.dispatchEvent(new KeyboardEvent("keydown", {key: "Escape", bubbles: true}));
check(moduleNameForm.hidden && posts.length === 0, "Escape cancels without saving");
moduleNameToggle.click();
moduleNameInput.value = "  Lab  ";
moduleNameForm.requestSubmit();
moduleNameForm.requestSubmit();
check([...moduleNameForm.elements].every(control => control.disabled)
  && moduleNameForm.getAttribute("aria-busy") === "true", "pending editor disabled");
await tick();
check(posts.length === 3 && posts[2].body.name === "Lab" && posts[2].body.module === "baseline",
  "one trimmed named save");
check(moduleNameForm.hidden && !moduleNameInput.value && document.activeElement === moduleNameToggle,
  "successful save resets and focuses toggle");
failed = true;
moduleNameToggle.click();
moduleNameInput.value = "keep me";
moduleNameForm.requestSubmit();
await tick();
check(!moduleNameForm.hidden && moduleNameInput.value === "keep me"
  && moduleStatusEl.textContent.includes("network interrupted") && !moduleNameInput.disabled,
  "failure keeps draft and shows retryable error");
failed = false;
moduleNameInput.value = "";
moduleNameForm.requestSubmit();
await tick();
check(posts.at(-1).body.name === "" && moduleNameForm.hidden, "blank uses suggested name");
moduleNameToggle.click();
moduleNameInput.value = "old context";
holdActivation = true;
const start = posts.length;
moduleNameForm.requestSubmit();
provisionNode.value = "node-b";
selectedModuleId = "tailscale";
moduleDetailEl.innerHTML = '<input data-module-field="tailnet" data-module-type="text" value="new">';
await renderModulePresets();
check(moduleNameForm.hidden && !moduleNameInput.value && moduleNameToggle.disabled,
  "selection change resets pending editor");
releaseActivation();
await tick();
check(posts[start + 1].body.node === "node-a"
  && posts[start + 1].body.profile_inputs.baseline.timezone === "UTC"
  && posts[start + 2].body.node === "node-a" && posts[start + 2].body.module === "baseline",
  "async save retains original node module and inputs");
holdListing = true;
const listing = renderModulePresets();
selectedModuleId = "";
await renderModulePresets();
releaseListing();
await listing;
check(moduleNameToggle.disabled && !modulePresetsEl.textContent, "clearing selection invalidates pending listing");
check(posts.every(p => !p.url.includes("provision")), "named save never applies");
""")

    def setUp(self) -> None:
        super().setUp()
        services.module_presets._save_presets([])
        original_profiles = services.sd_profiles._load_sd_option_profiles()
        self.addCleanup(services.sd_profiles._save_sd_option_profiles, original_profiles)
        for name in (NODE_A, NODE_B):
            response = self.client.post("/api/nodes/manual-nodes", json={"name": name, "certificate": "test-cert"})
            self.assertEqual(response.status_code, 200)
            self.addCleanup(self.client.delete, f"/api/nodes/manual-nodes/{name}")

    def save_tailscale(self, node: str, **values: str) -> None:
        response = self.client.post("/api/nodes/node-inputs", json={"node": node, "profile_inputs": {"tailscale": values}})
        self.assertEqual(response.status_code, 200, response.get_data(as_text=True))

    def listing(self, module: str, node: str) -> dict:
        response = self.client.get(f"/api/nodes/module-presets?module={module}&node={node}")
        self.assertEqual(response.status_code, 200)
        return response.get_json()

    def test_every_save_is_remembered_once_and_secrets_stay_hidden(self) -> None:
        self.save_tailscale(NODE_A, tailnet="a.ts.net", auth_key=SECRET)
        self.save_tailscale(NODE_A, tailnet="a.ts.net", auth_key=SECRET)
        self.assertEqual(len(self.listing("tailscale", NODE_A)["presets"]), 1, "an identical re-save must not add a row")

        self.save_tailscale(NODE_A, tailnet="b.ts.net")
        raw = self.client.get(f"/api/nodes/module-presets?module=tailscale&node={NODE_A}").get_data(as_text=True)
        presets = json.loads(raw)["presets"]
        self.assertEqual(len(presets), 2)
        self.assertNotIn(SECRET, raw)
        newest = presets[0]
        self.assertEqual(newest["name"], "")
        self.assertTrue(any(f["id"] == "auth_key" and f["sensitive"] for f in newest["fields"]))
        self.assertTrue(any(f["id"] == "tailnet" and f["value"] == "b.ts.net" for f in newest["fields"]))
        stored = services.module_presets._load_presets()
        self.assertTrue(any(p["inputs"].get("auth_key") == SECRET for p in stored), "the real secret is kept for reapplying")

    def test_name_one_and_load_it_on_another_node(self) -> None:
        self.save_tailscale(NODE_A, tailnet="lab.ts.net", auth_key=SECRET)
        named = self.client.post("/api/nodes/module-presets", json={"node": NODE_A, "module": "tailscale", "name": "lab"})
        self.assertEqual(named.status_code, 200)
        preset_id = named.get_json()["id"]

        self.save_tailscale(NODE_A, tailnet="other.ts.net")
        self.client.post("/api/nodes/module-presets", json={"node": NODE_A, "module": "tailscale", "name": "lab"})
        presets = self.listing("tailscale", NODE_A)["presets"]
        self.assertEqual([p["name"] for p in presets if p["name"]], ["lab"], "a name is unique per module")
        self.assertNotEqual(presets[0]["id"], preset_id)

        loaded = self.client.post(
            "/api/nodes/module-presets/load",
            json={"node": NODE_B, "module": "tailscale", "source": f"preset:{presets[0]['id']}"},
        )
        self.assertEqual(loaded.status_code, 200, loaded.get_data(as_text=True))
        self.assertNotIn(SECRET, loaded.get_data(as_text=True))
        saved = services.node_state._load_node_provisioning()["node_inputs"][NODE_B]["tailscale"]
        self.assertEqual(saved["tailnet"], "other.ts.net")
        self.assertEqual(saved["auth_key"], SECRET)

    def test_other_nodes_are_offered_but_not_the_current_one(self) -> None:
        self.save_tailscale(NODE_A, tailnet="a.ts.net")
        for_b = [s["source"] for s in self.listing("tailscale", NODE_B)["sources"]]
        self.assertIn(f"node:{NODE_A}", for_b)
        for_a = [s["source"] for s in self.listing("tailscale", NODE_A)["sources"]]
        self.assertNotIn(f"node:{NODE_A}", for_a)

    def test_sd_profile_settings_are_offered_and_loadable(self) -> None:
        services.sd_profiles._save_sd_option_profiles({
            "test-sd-control": {
                "name": "test-sd-control",
                "description": "",
                "distribution": "k3s",
                "pi_only": True,
                "updated_at": "2026-11-03T20:00:00+00:00",
                "options": {
                    "k3s_role": "control-plane",
                    "k3s_allow_sd_etcd": True,
                    "k3s_config": 'server: "https://100.65.24.76:6443"\ntoken: "K10abc::server:tokensecret"\n',
                    "tailscale_enable": True,
                    "tailscale_ssh": True,
                    "tailscale_report_posture": True,
                    "tailscale_auth_key": SECRET,
                    "tailscale_hostname": "sd-node",
                    "tailscale_advertise_tags": ["tag:rpi5", "tag:homelab"],
                },
            }
        })
        listed = self.client.get(f"/api/nodes/module-presets?module=kubernetes&node={NODE_A}")
        text = listed.get_data(as_text=True)
        self.assertNotIn("tokensecret", text)
        source = next(s for s in listed.get_json()["sources"] if s["source"] == "sd:test-sd-control")
        self.assertEqual(source["origin"], "provisioning-dashboard")
        by_id = {f["id"]: f for f in source["fields"]}
        self.assertEqual(by_id["node_role"]["value"], "control-plane")
        self.assertEqual(by_id["server_endpoint"]["value"], "https://100.65.24.76:6443")
        self.assertTrue(by_id["server_token"]["sensitive"])
        self.assertEqual(by_id["k3s_allow_sd_etcd"]["value"], "true")

        tailscale = next(s for s in self.listing("tailscale", NODE_A)["sources"] if s["source"] == "sd:test-sd-control")
        tailscale_fields = {f["id"]: f["value"] for f in tailscale["fields"]}
        self.assertEqual(set(tailscale_fields), {"auth_key", "enable_ssh", "report_posture", "hostname", "advertise_tags"})
        self.assertEqual(tailscale_fields["report_posture"], "true")
        self.assertEqual(tailscale_fields["hostname"], "sd-node")
        self.assertEqual(tailscale_fields["advertise_tags"], "tag:rpi5, tag:homelab")
        loaded_tailscale = self.client.post(
            "/api/nodes/module-presets/load",
            json={"node": NODE_B, "module": "tailscale", "source": "sd:test-sd-control"},
        )
        self.assertEqual(loaded_tailscale.status_code, 200, loaded_tailscale.get_data(as_text=True))
        tailscale_inputs = services.node_state._load_node_provisioning()["node_inputs"][NODE_B]["tailscale"]
        self.assertEqual(tailscale_inputs["hostname"], "sd-node")
        self.assertEqual(tailscale_inputs["advertise_tags"], "tag:rpi5, tag:homelab")

        loaded = self.client.post(
            "/api/nodes/module-presets/load",
            json={"node": NODE_B, "module": "kubernetes", "source": "sd:test-sd-control"},
        )
        self.assertEqual(loaded.status_code, 200, loaded.get_data(as_text=True))
        state = services.node_state._load_node_provisioning()
        self.assertEqual(state["node_inputs"][NODE_B]["kubernetes"]["server_token"], "K10abc::server:tokensecret")
        self.assertIn("kubernetes", state["node_configs"][NODE_B], "loading activates the module on the node")

    def test_toolkit_sd_profile_enables_tailscale_implicitly(self) -> None:
        profile = {
            "profile": "network-toolkit",
            "options": {"tailscale_hostname": "toolkit", "tailscale_ssh": True},
        }
        self.assertEqual(
            services.module_presets._sd_profile_inputs("tailscale", profile),
            {"hostname": "toolkit", "enable_ssh": "true"},
        )
        self.assertEqual(services.module_presets._sd_profile_inputs("tailscale", {"options": profile["options"]}), {})

    def test_legacy_tailscale_tags_fallback_to_canonical_tags(self) -> None:
        options = {"tailscale_enable": True, "tailscale_tags": ["tag:legacy"]}
        self.assertEqual(services.module_presets._sd_profile_inputs("tailscale", {"options": options})["advertise_tags"], "tag:legacy")
        options["tailscale_advertise_tags"] = ["tag:current"]
        self.assertEqual(services.module_presets._sd_profile_inputs("tailscale", {"options": options})["advertise_tags"], "tag:current")

    def test_sd_telegraf_settings_map_onto_the_telegraf_module(self) -> None:
        services.sd_profiles._save_sd_option_profiles({
            "test-sd-telegraf": {
                "name": "test-sd-telegraf",
                "description": "",
                "distribution": "standard",
                "pi_only": True,
                "updated_at": "2026-11-03T20:00:00+00:00",
                "options": {
                    "install_telegraf": True,
                    "telegraf_influx_url": "https://influx.example:8086",
                    "telegraf_influx_token": "influx-token-secret",
                    "telegraf_influx_org": "homelab",
                    "telegraf_influx_bucket": "telegraf",
                },
            },
            "test-sd-no-telegraf": {
                "name": "test-sd-no-telegraf",
                "description": "",
                "distribution": "standard",
                "pi_only": True,
                "updated_at": "2026-11-03T20:00:00+00:00",
                "options": {"telegraf_influx_url": "https://ignored.example"},
            },
        })
        listed = self.client.get(f"/api/nodes/module-presets?module=telegraf&node={NODE_A}")
        self.assertNotIn("influx-token-secret", listed.get_data(as_text=True))
        sources = {s["source"]: s for s in listed.get_json()["sources"]}
        self.assertNotIn("sd:test-sd-no-telegraf", sources, "Telegraf options only count when the agent was enabled")
        fields = {f["id"]: f for f in sources["sd:test-sd-telegraf"]["fields"]}
        self.assertEqual(set(fields), {"influx_endpoint", "influx_access_key", "influx_org", "influx_bucket"})
        self.assertTrue(fields["influx_access_key"]["sensitive"])

        loaded = self.client.post("/api/nodes/module-presets/load", json={"node": NODE_B, "module": "telegraf", "source": "sd:test-sd-telegraf"})
        self.assertEqual(loaded.status_code, 200, loaded.get_data(as_text=True))
        saved = services.node_state._load_node_provisioning()["node_inputs"][NODE_B]["telegraf"]
        self.assertEqual(saved["influx_access_key"], "influx-token-secret")

    def test_delete_and_error_paths(self) -> None:
        self.save_tailscale(NODE_A, tailnet="a.ts.net")
        preset_id = self.listing("tailscale", NODE_A)["presets"][0]["id"]
        self.assertEqual(self.client.delete(f"/api/nodes/module-presets/{preset_id}").status_code, 200)
        self.assertEqual(self.client.delete(f"/api/nodes/module-presets/{preset_id}").status_code, 404)
        self.assertEqual(self.client.get("/api/nodes/module-presets?module=nope").status_code, 400)
        missing_node = self.client.post("/api/nodes/module-presets/load", json={"node": "ghost", "module": "tailscale", "source": "node:x"})
        self.assertEqual(missing_node.status_code, 404)
        gone = self.client.post("/api/nodes/module-presets/load", json={"node": NODE_A, "module": "tailscale", "source": "preset:missing"})
        self.assertEqual(gone.status_code, 404)

    def test_every_save_gets_a_readable_suggested_name_and_never_leaks_a_secret(self) -> None:
        self.save_tailscale(NODE_A, tailnet="a.ts.net", hostname="rack-a", auth_key=SECRET)
        self.save_tailscale(NODE_A, tailnet="b.ts.net", hostname="rack-a", auth_key=SECRET)
        self.save_tailscale(NODE_B, tailnet="a.ts.net")
        mine = [p for p in self.listing("tailscale", NODE_A)["presets"] if p["node"] == NODE_A]
        names = [p["auto_name"] for p in mine]
        self.assertEqual(sorted(names), [f"tailnet as rack-a on {NODE_A}", f"tailnet as rack-a on {NODE_A} (2)"])
        theirs = next(p for p in self.listing("tailscale", NODE_A)["presets"] if p["node"] == NODE_B)
        self.assertEqual(theirs["auto_name"], f"Tailscale on {NODE_B}")
        self.assertNotIn(SECRET, " ".join(names))
        self.assertTrue(all(p["name"] == "" for p in mine), "a suggestion is not a user name")

    def test_suggested_names_read_well_for_other_modules(self) -> None:
        suggest = services.module_presets._suggest_name
        self.assertEqual(suggest("kubernetes", "alpha", {"node_role": "worker"}, set()), "worker on alpha")
        self.assertEqual(suggest("longhorn", "alpha", {"storage_path": "/var/lib/longhorn"}, set()), "storage /var/lib/longhorn on alpha")
        self.assertEqual(suggest("telegraf", "alpha", {"influx_bucket": "homelab"}, set()), "homelab bucket on alpha")
        self.assertLessEqual(len(suggest("docker", "n" * 80, {"docker_data_root": "/mnt/" + "x" * 60}, set())), services.module_presets.NAME_MAX)

    def test_a_blank_name_keeps_the_configuration_under_its_suggested_name(self) -> None:
        self.save_tailscale(NODE_A, tailnet="a.ts.net", hostname="rack-a")
        suggested = self.listing("tailscale", NODE_A)["presets"][0]["auto_name"]
        kept = self.client.post("/api/nodes/module-presets", json={"node": NODE_A, "module": "tailscale", "name": ""})
        self.assertEqual(kept.status_code, 200)
        self.assertEqual(kept.get_json()["name"], suggested)
        self.assertEqual(self.listing("tailscale", NODE_A)["presets"][0]["name"], suggested)

        self.save_tailscale(NODE_A, tailnet="b.ts.net", hostname="rack-a")
        own = self.client.post("/api/nodes/module-presets", json={"node": NODE_A, "module": "tailscale", "name": "my lab"})
        self.assertEqual(own.get_json()["name"], "my lab")
        nothing = self.client.post("/api/nodes/module-presets", json={"node": NODE_B, "module": "tailscale", "name": ""})
        self.assertEqual(nothing.status_code, 400, "nothing saved on that node yet")

    def test_node_ops_reset_clears_saved_configurations(self) -> None:
        self.save_tailscale(NODE_A, tailnet="a.ts.net", auth_key=SECRET)
        self.assertTrue(services.module_presets._load_presets())
        self.assertEqual(self.client.post("/api/settings/reset", json={"scope": "node_ops"}).status_code, 200)
        self.assertEqual(services.module_presets._load_presets(), [])

    def test_nodes_page_ships_the_saved_configuration_panel(self) -> None:
        text = self.page_text(self.client.get("/nodes"))
        self.assertIn('id="module-presets"', text)
        self.assertIn("Save as named configuration", text)
        self.assertIn("Draw from existing settings", text)
        self.assertIn("suggested name", text)
        self.assertIn(".module-actions", text)
