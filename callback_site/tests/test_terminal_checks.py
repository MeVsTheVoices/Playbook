"""Test-terminal page, targets and named checks."""

from __future__ import annotations

from unittest.mock import patch
import subprocess
import sys
import shlex

try:
    from .test_support import BaseCallbackSiteTest, patch_in
except ImportError:
    from test_support import BaseCallbackSiteTest, patch_in

import services.storage
import services.terminal_checks


class TerminalCheckTests(BaseCallbackSiteTest):
    def test_terminal_start_rejects_malformed_json_and_ports(self) -> None:
        for payload in ([], "host", None, {"host": "node", "port": "abc"}, {"host": "node", "port": 22.5}, {"host": "node", "port": True}, {"host": "node", "port": 0}):
            with self.subTest(payload=payload):
                response = self.client.post("/api/test-terminal/start", json=payload)
                self.assertEqual(response.status_code, 400)
                self.assertFalse(response.json["ok"])

    def test_terminal_job_output_is_bounded_even_without_newlines(self) -> None:
        module = services.terminal_checks
        job_id = "bounded-terminal-test"
        module.TEST_TERMINAL_JOBS[job_id] = {"status": "running"}
        self.addCleanup(module.TEST_TERMINAL_JOBS.pop, job_id, None)
        module._run_test_terminal_job(job_id, [sys.executable, "-c", "import sys; sys.stdout.write('x' * 100000 + 'end')"])
        job = module.TEST_TERMINAL_JOBS[job_id]
        self.assertEqual(job["status"], "completed")
        self.assertEqual(len(job["stdout"]), module.TERMINAL_OUTPUT_LIMIT)
        self.assertTrue(job["stdout"].endswith("end"))

    def test_terminal_job_times_out_and_finishes_as_failed(self) -> None:
        module = services.terminal_checks
        job_id = "timeout-terminal-test"
        module.TEST_TERMINAL_JOBS[job_id] = {"status": "running"}
        self.addCleanup(module.TEST_TERMINAL_JOBS.pop, job_id, None)
        with patch.object(module, "TERMINAL_TIMEOUT_SECONDS", 0.1):
            module._run_test_terminal_job(job_id, [sys.executable, "-c", "import time; time.sleep(30)"])
        job = module.TEST_TERMINAL_JOBS[job_id]
        self.assertEqual(job["status"], "failed")
        self.assertIn("exceeded", job["stderr"])
        self.assertTrue(job["finished_at"])

    def test_verifier_terminal_page_uses_sidebar_navigation(self) -> None:
        response = self.client.get("/test-terminal")
        self.assertEqual(response.status_code, 200)
        text = response.get_data(as_text=True)
        self.assertIn('class="sidebar"', text)
        self.assertIn('href="/test-terminal"', text)
        self.assertIn('id="sidebar-toggle"', text)
        self.assertIn('/static/test_terminal.css', text)
        self.assertIn('/static/test_terminal.js', text)

    def test_test_terminal_checks_catalog(self) -> None:
        response = self.client.get("/api/test-terminal/checks")
        self.assertEqual(response.status_code, 200)
        payload = response.get_json()
        self.assertTrue(payload["ok"])
        checks = payload.get("checks") or []
        check_ids = [c.get("id") for c in checks]
        self.assertIn("identity", check_ids)
        self.assertIn("cloud_init", check_ids)
        self.assertIn("remote_inventory", check_ids)
        self.assertIn("boot_log", check_ids)
        self.assertIn("block_devices", check_ids)
        for check in checks:
            self.assertTrue(check["category"] in ("System", "Boot & logs", "Inventory") or check["category"].startswith("Kubernetes · "))
            self.assertEqual(check["command"], services.terminal_checks.TERMINAL_CHECKS[check["id"]]["command"])

    def test_kubernetes_commands_scope_and_quote_parameters(self) -> None:
        build = services.terminal_checks.terminal_command
        args = shlex.split(build("kube_pods", {
            "runner": "sudo -n k3s kubectl", "context": "rack",
            "namespace": "longhorn-system", "selector": "app in (manager,engine)",
            "output": "wide",
        }))
        self.assertEqual(args[:6], ["sudo", "-n", "k3s", "kubectl", "--request-timeout=20s", "get"])
        self.assertIn("--namespace=longhorn-system", args)
        self.assertIn("--context=rack", args)
        self.assertIn("--selector=app in (manager,engine)", args)
        self.assertIn("--output=wide", args)
        all_args = shlex.split(build("kube_pods", {"namespace": "default", "all_namespaces": True}))
        self.assertIn("--all-namespaces", all_args)
        self.assertNotIn("--namespace=default", all_args)
        quoted = shlex.split(build("kube_pods", {"selector": "app=test; $(printf ignored)"}))
        self.assertIn("--selector=app=test; $(printf ignored)", quoted)

    def test_kubernetes_logs_and_rollouts_require_named_resources(self) -> None:
        build = services.terminal_checks.terminal_command
        args = shlex.split(build("kube_logs", {
            "pod": "app-123", "namespace": "apps", "container": "web", "tail": "50", "previous": True,
        }))
        for expected in ("app-123", "--namespace=apps", "--container=web", "--tail=50", "--previous"):
            self.assertIn(expected, args)
        self.assertIn("--tail=200", shlex.split(build("kube_logs", {"pod": "app-123"})))
        self.assertIn("deployment/my-app", shlex.split(build("kube_rollout_status", {"resource": "deployment/my-app"})))
        for check, parameters in (
            ("kube_logs", {}), ("kube_logs", {"pod": "--all-pods"}),
            ("kube_logs", {"pod": "app", "tail": "2001"}),
            ("kube_logs", {"pod": "app", "tail": "0"}),
            ("kube_pods", {"runner": "sh -c"}), ("kube_pods", {"output": "jsonpath={.data}"}),
            ("kube_pods", {"all_namespaces": "true"}), ("kube_pods", {"context": "x\nwhoami"}),
            ("kube_nodes", {"namespace": "apps"}), ("kube_describe", {"resource": "pod/foo;whoami"}),
        ):
            with self.subTest(check=check, parameters=parameters), self.assertRaises(ValueError):
                build(check, parameters)

    def test_kubernetes_preview_and_execution_use_the_same_validated_command(self) -> None:
        parameters = {"runner": "sudo -n k3s kubectl", "namespace": "tailscale", "output": "wide"}
        preview = self.client.post("/api/test-terminal/preview", json={"check_id": "kube_pods", "parameters": parameters})
        self.assertEqual(preview.status_code, 200)
        self.client.post("/api/ssh/generate", json={"key_name": "rack-bootstrap-ed25519", "mode": "generate"})
        with patch("threading.Thread"), patch_in("_seed_known_host"), \
             patch("routes.test_terminal._ssh_private_key_preflight", return_value=""):
            response = self.client.post("/api/test-terminal/start", json={
                "host": "192.0.2.10", "check_id": "kube_pods", "parameters": parameters,
            })
        self.assertEqual(response.status_code, 200)
        job_id = response.json["job_id"]
        self.addCleanup(services.terminal_checks.TEST_TERMINAL_JOBS.pop, job_id, None)
        self.assertEqual(services.terminal_checks.TEST_TERMINAL_JOBS[job_id]["command"][-1], preview.json["command"])

    def test_invalid_kubernetes_options_are_rejected_before_ssh(self) -> None:
        with patch("threading.Thread") as thread, patch("routes.test_terminal._seed_known_host") as seed:
            for parameters in ([], {"pod": "--help"}, {"pod": "app", "follow": True}):
                response = self.client.post("/api/test-terminal/start", json={
                    "host": "192.0.2.10", "check_id": "kube_logs", "parameters": parameters,
                })
                self.assertEqual(response.status_code, 400)
            for payload in ([], {"check_id": "kube_logs"}, {"check_id": [], "parameters": {}}):
                self.assertEqual(self.client.post("/api/test-terminal/preview", json=payload).status_code, 400)
        thread.assert_not_called()
        seed.assert_not_called()

    def test_terminal_page_has_task_browser_and_route_preview(self) -> None:
        html = self.client.get("/test-terminal").get_data(as_text=True)
        for control in ("task-search", "task-categories", "task-cards", "check-command", "terminal-route", "terminal-routes"):
            self.assertIn(f'id="{control}"', html)
        self.assertIn('/static/connection_routes.js', html)
        nodes = self.client.get("/nodes").get_data(as_text=True)
        self.assertIn('/static/connection_routes.js', nodes)
        with self.client.get("/static/nodes/node_table.js") as response:
            script = response.get_data(as_text=True)
        self.assertIn('data-action="routes"', script)

    def test_terminal_host_select_groups_hosts_and_syncs_identity_controls(self) -> None:
        html = self.client.get("/test-terminal").get_data(as_text=True)
        script = self.client.get("/static/test_terminal.js").get_data(as_text=True)
        css = self.client.get("/static/test_terminal.css").get_data(as_text=True)
        self.assertIn('id="use-selected-host"', html)
        self.assertIn('id="refresh-targets"', html)
        self.assertIn('id="refresh-keys"', html)
        self.assertIn('createElement("optgroup")', script)
        self.assertIn('savedGroup.label = "Saved hosts"', script)
        self.assertIn("discoveredGroups", script)
        self.assertIn("syncHostIdentity", script)
        self.assertIn("display: flex", css)
        self.assertIn("gap:", css)

    def test_route_preview_resolves_the_same_host_as_terminal_start(self) -> None:
        route = {"interface": "eth0", "gateway": "172.18.0.1", "source_ip": "172.18.0.2", "family": "IPv4", "error": ""}
        with patch("routes.test_terminal._resolve_terminal_host", return_value="192.168.1.20") as resolve, \
             patch("routes.test_terminal.describe_route", return_value=route) as describe:
            response = self.client.get("/api/test-terminal/route?host=rack-node")
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json["resolved_host"], "192.168.1.20")
        self.assertEqual(response.json["route"], route)
        resolve.assert_called_once_with("rack-node")
        describe.assert_called_once_with("192.168.1.20")
        self.assertEqual(self.client.get("/api/test-terminal/route").status_code, 400)

    def test_terminal_preserves_manual_ssh_overrides_on_refresh(self) -> None:
        self.browser_probe("/test-terminal", ["test_terminal.js"], """
const NodeRoutes = {summary: () => "Mock route"};
const target = {host: "test-node", hostname: "test-node", source: "inventory",
  node_username: "inventory", port: 2222, certificate: "inventory-key"};
window.fetch = async url => ({ok: true, json: async () => {
  if (url === "/api/ssh/keys") return {ok: true, keys: [
    {key_name: "rack-bootstrap-ed25519"}, {key_name: "inventory-key"}, {key_name: "alternate-key"}]};
  if (url.endsWith("/targets")) return {ok: true, targets: [target]};
  if (url.endsWith("/checks")) return {ok: true, checks: []};
  return {ok: true, resolved_host: "test-node", route: {}};
}});
""", """
await tick();
hostSelectEl.value = "test-node";
hostSelectEl.dispatchEvent(new Event("change"));
check(usernameEl.value === "inventory" && portEl.value === "2222"
  && keyNameEl.value === "inventory-key", "choosing a host uses inventory defaults");
usernameEl.value = "operator";
usernameEl.dispatchEvent(new Event("change"));
portEl.value = "2200";
portEl.dispatchEvent(new Event("change"));
keyNameEl.value = "alternate-key";
refreshKeysBtn.click();
refreshTargetsBtn.click();
await tick();
check(usernameEl.value === "operator" && portEl.value === "2200"
  && keyNameEl.value === "alternate-key", "connection overrides survive route and inventory refresh");
check(routeEl.textContent.includes("operator@test-node:2200"), "route label matches the edited identity");
""")

    def test_terminal_page_reads_host_from_query_and_dashboard_links_it(self) -> None:
        script = self.client.get("/static/test_terminal.js").get_data(as_text=True)
        self.assertIn("applyHostFromQuery", script)
        self.assertIn('get("host")', script)
        dashboard = self.client.get("/").get_data(as_text=True)
        self.assertIn('id="open-terminal-link"', dashboard)
        events_js = self.client.get("/static/home/events.js").get_data(as_text=True)
        self.assertIn("/test-terminal?host=", events_js)

    def test_remote_inventory_check_command_covers_remote_attributes(self) -> None:
        check = services.terminal_checks.TERMINAL_CHECKS.get("remote_inventory")
        self.assertIsNotNone(check)
        command = str(check.get("command", ""))
        self.assertIn("hostnamectl", command)
        self.assertIn("cloud-init status --long", command)
        self.assertIn("ip -brief address", command)
        self.assertIn("lsblk -o NAME,SIZE,TYPE,FSTYPE,MOUNTPOINT,MODEL", command)
        self.assertIn("systemctl is-active ssh", command)
        self.assertIn("sudo -n cat /etc/rancher/k3s/config.yaml", command)
        for section in ("=== memory ===", "=== disks ===", "ip -brief link", "/proc/device-tree/model"):
            self.assertIn(section, command)

    def test_remote_inventory_redacts_the_k3s_join_token(self) -> None:
        command = services.terminal_checks.TERMINAL_CHECKS["remote_inventory"]["command"]
        redact = command[command.rindex("| sed "):]
        config = "node-name: node-a\ntoken: placeholder-one\n  agent-token: placeholder-two\nserver: https://192.0.2.1:6443\n"
        result = subprocess.run(["bash", "-c", f"printf '%s' {shlex.quote(config)} {redact}"], capture_output=True, text=True, check=True)
        self.assertNotIn("placeholder", result.stdout)
        self.assertIn("token: <redacted>", result.stdout)
        self.assertIn("agent-token: <redacted>", result.stdout)
        self.assertIn("node-name: node-a", result.stdout)

    def test_block_devices_check_details_all_block_devices(self) -> None:
        check = services.terminal_checks.TERMINAL_CHECKS.get("block_devices")
        self.assertIsNotNone(check)
        self.assertEqual(check["category"], "Inventory")
        command = str(check.get("command", ""))
        self.assertIn("lsblk -o NAME,KNAME,SIZE,TYPE,FSTYPE,LABEL,UUID,MOUNTPOINT,MODEL,SERIAL,TRAN,ROTA,RM", command)
        self.assertIn("blkid", command)
        self.assertIn("/proc/partitions", command)
        self.assertIn("df -h", command)

    def test_test_terminal_targets_exclude_unverified_callback_hosts(self) -> None:
        self.client.post(
            "/api/cloud-init/events/clear",
            json={},
        )
        self.client.post(
            "/api/cloud-init/callback",
            json={
                "hostname": "rpi5-target-01",
                "fqdn": "rpi5-target-01.lab.local",
                "profile": "pi5",
                "stage": "phone_home",
            },
            headers={
                "X-Forwarded-For": "198.51.100.78",
            },
        )

        response = self.client.get("/api/test-terminal/targets")
        self.assertEqual(response.status_code, 200)
        payload = response.get_json()
        self.assertTrue(payload["ok"])
        targets = payload.get("targets") or []
        hosts = [t.get("host") for t in targets]
        self.assertNotIn("rpi5-target-01", hosts)
        self.assertNotIn("rpi5-target-01.lab.local", hosts)
        self.assertNotIn("198.51.100.78", hosts)

    def test_test_terminal_targets_hostname_alias_points_to_connect_host(self) -> None:
        self.client.post(
            "/api/cloud-init/events/clear",
            json={},
        )
        self.client.post(
            "/api/nodes/manual-nodes",
            json={
                "name": "he-test-node-1-aug-7",
                "group": "manual",
                "address": "10.255.45.84",
                "username": "jdizzle",
                "certificate": "rack-bootstrap-ed25519",
            },
        )
        self.client.post(
            "/api/cloud-init/callback",
            json={
                "hostname": "he-test-node-1-aug-7",
                "instance_id": "iid-he-aug-7",
                "source_ip": "192.168.174.199",
                "stage": "phone_home",
            },
        )

        response = self.client.get("/api/test-terminal/targets")
        self.assertEqual(response.status_code, 200)
        payload = response.get_json()
        self.assertTrue(payload["ok"])

        targets = payload.get("targets") or []
        alias_target = next((t for t in targets if t.get("host") == "he-test-node-1-aug-7"), None)
        self.assertIsNotNone(alias_target)
        self.assertEqual(alias_target.get("connect_host"), "10.255.45.84")

        self.assertFalse(any(t.get("host") == "192.168.174.199" for t in targets))

    def test_test_terminal_targets_include_manual_nodes_from_node_ops_inventory(self) -> None:
        self.client.post(
            "/api/nodes/manual-nodes",
            json={
                "name": "manual-terminal-01",
                "group": "manual",
                "address": "192.168.174.238",
                "username": "jdizzle",
                "certificate": "rack-bootstrap-ed25519",
            },
        )

        response = self.client.get("/api/test-terminal/targets")
        self.assertEqual(response.status_code, 200)
        payload = response.get_json()
        self.assertTrue(payload["ok"])

        targets = payload.get("targets") or []
        manual_target = next((t for t in targets if t.get("host") == "192.168.174.238"), None)
        self.assertIsNotNone(manual_target)
        self.assertEqual(manual_target.get("connect_host"), "192.168.174.238")

    def test_test_terminal_targets_include_tailscale_profiles(self) -> None:
        from services.connection_profiles import ConnectionProfile

        node = {
            "name": "rack-tailnet-01",
            "address": "",
            "address_source": "inventory",
        }
        profiles = [
            ConnectionProfile("tailnet", "tailnet", "100.101.2.3", "tailscale", tailnet=True),
            ConnectionProfile("tailnet_fqdn", "tailnet_fqdn", "rack-tailnet-01.example.ts.net", "tailscale_fqdn", tailnet=True),
        ]
        with patch_in("_node_ops_inventory_view", ["services.terminal_checks"], return_value=[node]), \
             patch_in("_read_events", ["services.terminal_checks"], return_value=[]), \
             patch_in("gather_profiles", ["services.terminal_checks"], return_value=profiles):
            targets = self.client.get("/api/test-terminal/targets").json["targets"]

        target_details = {(item["host"], item["hostname"], item["source"]) for item in targets}
        self.assertIn(("100.101.2.3", "rack-tailnet-01", "tailscale"), target_details)
        self.assertIn(("rack-tailnet-01.example.ts.net", "rack-tailnet-01", "tailscale_fqdn"), target_details)

    def test_terminal_task_browser_groups_kubernetes_and_defaults_to_other_tasks(self) -> None:
        checks = self.browser_probe("/test-terminal", ["test_terminal.js"], """
window.fetch = async (url) => {
  const payloads = {
    "/api/ssh/keys": {ok: true, keys: []},
    "/api/test-terminal/targets": {ok: true, targets: [
      {host: "100.101.2.3", connect_host: "100.101.2.3", hostname: "rack-tailnet-01", source: "tailscale"},
      {host: "rack-tailnet-01.example.ts.net", connect_host: "rack-tailnet-01.example.ts.net",
        hostname: "rack-tailnet-01", source: "tailscale_fqdn"},
    ]},
    "/api/test-terminal/checks": {ok: true, checks: [
      {id: "identity", label: "Identity", category: "System", description: "System task", command: "hostname"},
      {id: "inventory", label: "Inventory", category: "Inventory", description: "Inventory task", command: "lsblk"},
      {id: "kube_nodes", label: "Kubernetes nodes", category: "Kubernetes · Cluster", description: "Cluster task", command: "kubectl get nodes"},
      {id: "kube_pods", label: "Kubernetes pods", category: "Kubernetes · Workloads", description: "Workload task", command: "kubectl get pods"},
    ]},
  };
  return {ok: true, json: async () => payloads[url] || {ok: true}};
};
""", """
await tick();
const visibleIds = () => [...taskCardsEl.querySelectorAll("[data-task-id]")].map(card => card.dataset.taskId);
const activeFilter = () => [...taskCategoriesEl.children]
  .find(button => button.getAttribute("aria-pressed") === "true")?.textContent;
check(activeFilter() === "Non-Kubernetes", "non-Kubernetes filter is selected by default");
check(visibleIds().join(",") === "identity,inventory", "default view omits Kubernetes tasks");
const targetOptions = [...hostSelectEl.querySelectorAll("option")];
check(targetOptions.some(option => option.value === "100.101.2.3")
  && targetOptions.some(option => option.value === "rack-tailnet-01.example.ts.net"),
  "node host picker lists both Tailscale IP and FQDN endpoints");
const buttons = [...taskCategoriesEl.children];
check(buttons.filter(button => button.textContent === "Kubernetes").length === 1
  && !buttons.some(button => button.textContent.startsWith("Kubernetes · ")), "Kubernetes categories are consolidated");
buttons.find(button => button.textContent === "Kubernetes").click();
check(visibleIds().join(",") === "kube_nodes,kube_pods", "Kubernetes filter includes each Kubernetes category");
check([...taskCardsEl.children].every(card => card.querySelector(".eyebrow").textContent === "Kubernetes"),
  "Kubernetes tasks share one visible category label");
check([...checkIdEl.querySelectorAll("optgroup")].filter(group => group.label === "Kubernetes").length === 1,
  "selected-task dropdown also groups Kubernetes tasks");
""");
        self.assertEqual(len(checks), 7)

    def test_test_terminal_start_rejects_invalid_check_id(self) -> None:
        response = self.client.post(
            "/api/test-terminal/start",
            json={
                "host": "10.0.0.10",
                "username": "ops",
                "key_name": "rack-bootstrap-ed25519",
                "check_id": "run-anything",
            },
        )
        self.assertEqual(response.status_code, 400)
        payload = response.get_json()
        self.assertFalse(payload["ok"])
        self.assertIn("invalid check_id", payload.get("error", ""))

    def test_test_terminal_start_uses_named_check_command(self) -> None:
        create_key = self.client.post(
            "/api/ssh/generate",
            json={"key_name": "rack-bootstrap-ed25519", "comment": "test", "mode": "generate"},
        )
        self.assertIn(create_key.status_code, (200, 409))

        with patch("threading.Thread") as thread_cls, patch_in("_seed_known_host"):
            response = self.client.post(
                "/api/test-terminal/start",
                json={
                    "host": "10.0.0.10",
                    "username": "ops",
                    "key_name": "rack-bootstrap-ed25519",
                    "check_id": "identity",
                    "port": 22,
                },
            )

        self.assertEqual(response.status_code, 200)
        payload = response.get_json()
        self.assertTrue(payload["ok"])
        job_id = payload.get("job_id")
        self.assertTrue(job_id)

        with services.terminal_checks.TEST_TERMINAL_LOCK:
            job = services.terminal_checks.TEST_TERMINAL_JOBS.get(job_id)
            self.assertIsNotNone(job)
            command = list(job.get("command") or []) if job else []
            self.assertTrue(command)
            self.assertEqual(job.get("check_id"), "identity")
            self.assertIn("hostname && whoami && uname -a", command)
            self.assertIn("StrictHostKeyChecking=yes", command)
            self.assertIn(f"UserKnownHostsFile={services.storage.KNOWN_HOSTS_FILE}", command)
            self.assertEqual(command[command.index("--") + 1], "ops@10.0.0.10")

        thread_cls.assert_called_once()
        _, kwargs = thread_cls.call_args
        self.assertTrue(kwargs.get("daemon"))

        with services.terminal_checks.TEST_TERMINAL_LOCK:
            services.terminal_checks.TEST_TERMINAL_JOBS.pop(job_id, None)

    def test_test_terminal_start_rejects_option_like_username_and_host(self) -> None:
        create_key = self.client.post(
            "/api/ssh/generate",
            json={"key_name": "rack-bootstrap-ed25519", "comment": "test", "mode": "generate"},
        )
        self.assertIn(create_key.status_code, (200, 409))

        cases = (
            {"host": "10.0.0.10", "username": "-oProxyCommand=touch /tmp/pwned"},
            {"host": "10.0.0.10", "username": "ops@evil"},
            {"host": "-oProxyCommand=touch /tmp/pwned", "username": "ops"},
            {"host": "node one", "username": "ops"},
        )
        with patch("threading.Thread") as thread_cls, patch("subprocess.run") as run_mock:
            for case in cases:
                with self.subTest(case=case):
                    response = self.client.post(
                        "/api/test-terminal/start",
                        json={**case, "key_name": "rack-bootstrap-ed25519", "check_id": "identity", "port": 22},
                    )
                    self.assertEqual(response.status_code, 400)
                    self.assertFalse(response.get_json()["ok"])
        thread_cls.assert_not_called()
        ssh_calls = [c for c in run_mock.call_args_list if c.args and str(c.args[0][0]).startswith("ssh")]
        self.assertEqual(ssh_calls, [])

    def test_test_terminal_start_does_not_replace_configured_target_with_callback_ip(self) -> None:
        create_key = self.client.post(
            "/api/ssh/generate",
            json={"key_name": "rack-bootstrap-ed25519", "comment": "test", "mode": "generate"},
        )
        self.assertIn(create_key.status_code, (200, 409))

        self.client.post(
            "/api/nodes/manual-nodes",
            json={
                "name": "he-test-node-1-aug-7",
                "group": "manual",
                "address": "10.255.45.243",
                "username": "jdizzle",
                "certificate": "rack-bootstrap-ed25519",
            },
        )
        self.client.post(
            "/api/cloud-init/callback",
            json={
                "hostname": "he-test-node-1-aug-7",
                "instance_id": "iid-he-test-node-1",
                "source_ip": "192.168.174.199",
                "stage": "phone_home",
            },
        )

        with patch("threading.Thread"):
            response = self.client.post(
                "/api/test-terminal/start",
                json={
                    "host": "he-test-node-1-aug-7",
                    "username": "jdizzle",
                    "key_name": "rack-bootstrap-ed25519",
                    "check_id": "identity",
                    "port": 22,
                },
            )

        self.assertEqual(response.status_code, 200)
        payload = response.get_json()
        self.assertTrue(payload["ok"])
        job_id = payload.get("job_id")
        self.assertTrue(job_id)

        with services.terminal_checks.TEST_TERMINAL_LOCK:
            job = services.terminal_checks.TEST_TERMINAL_JOBS.get(job_id)
            self.assertIsNotNone(job)
            command = list(job.get("command") or []) if job else []
            self.assertTrue(command)
            self.assertIn("jdizzle@10.255.45.243", command)
            self.assertNotIn("jdizzle@192.168.174.199", command)
            self.assertEqual(job.get("requested_host"), "he-test-node-1-aug-7")
            self.assertEqual(job.get("resolved_host"), "10.255.45.243")

        with services.terminal_checks.TEST_TERMINAL_LOCK:
            services.terminal_checks.TEST_TERMINAL_JOBS.pop(job_id, None)

    def test_test_terminal_start_keeps_user_supplied_fqdn_for_callback_only_node(self) -> None:
        create_key = self.client.post(
            "/api/ssh/generate",
            json={"key_name": "rack-bootstrap-ed25519", "comment": "test", "mode": "generate"},
        )
        self.assertIn(create_key.status_code, (200, 409))

        self.client.post(
            "/api/cloud-init/callback",
            json={
                "hostname": "he-test-node-2",
                "fqdn": "he-test-node-2.lab.local",
                "instance_id": "iid-he-test-node-2",
                "source_ip": "192.168.174.210",
                "stage": "phone_home",
            },
        )

        with patch("threading.Thread"):
            response = self.client.post(
                "/api/test-terminal/start",
                json={
                    "host": "he-test-node-2.lab.local",
                    "username": "jdizzle",
                    "key_name": "rack-bootstrap-ed25519",
                    "check_id": "identity",
                    "port": 22,
                },
            )

        self.assertEqual(response.status_code, 200)
        payload = response.get_json()
        self.assertTrue(payload["ok"])
        job_id = payload.get("job_id")
        self.assertTrue(job_id)

        with services.terminal_checks.TEST_TERMINAL_LOCK:
            job = services.terminal_checks.TEST_TERMINAL_JOBS.get(job_id)
            self.assertIsNotNone(job)
            command = list(job.get("command") or []) if job else []
            self.assertIn("jdizzle@he-test-node-2.lab.local", command)
            self.assertNotIn("jdizzle@192.168.174.210", command)
            self.assertEqual(job.get("requested_host"), "he-test-node-2.lab.local")
            self.assertEqual(job.get("resolved_host"), "he-test-node-2.lab.local")
            services.terminal_checks.TEST_TERMINAL_JOBS.pop(job_id, None)

    def test_test_terminal_start_prefers_inventory_when_callback_ip_not_usable(self) -> None:
        create_key = self.client.post(
            "/api/ssh/generate",
            json={"key_name": "rack-bootstrap-ed25519", "comment": "test", "mode": "generate"},
        )
        self.assertIn(create_key.status_code, (200, 409))

        self.client.post(
            "/api/nodes/manual-nodes",
            json={
                "name": "he-test-node-transit",
                "group": "manual",
                "address": "192.168.174.240",
                "username": "jdizzle",
                "certificate": "rack-bootstrap-ed25519",
            },
        )
        self.client.post(
            "/api/cloud-init/callback",
            json={
                "hostname": "he-test-node-transit",
                "instance_id": "iid-he-test-node-transit",
                "source_ip": "10.255.45.84",
                "stage": "phone_home",
            },
        )

        with patch("threading.Thread"):
            response = self.client.post(
                "/api/test-terminal/start",
                json={
                    "host": "he-test-node-transit",
                    "username": "jdizzle",
                    "key_name": "rack-bootstrap-ed25519",
                    "check_id": "identity",
                    "port": 22,
                },
            )

        self.assertEqual(response.status_code, 200)
        payload = response.get_json()
        self.assertTrue(payload["ok"])
        job_id = payload.get("job_id")
        self.assertTrue(job_id)

        with services.terminal_checks.TEST_TERMINAL_LOCK:
            job = services.terminal_checks.TEST_TERMINAL_JOBS.get(job_id)
            self.assertIsNotNone(job)
            command = list(job.get("command") or []) if job else []
            self.assertIn("jdizzle@192.168.174.240", command)
            self.assertEqual(job.get("resolved_host"), "192.168.174.240")
            services.terminal_checks.TEST_TERMINAL_JOBS.pop(job_id, None)

    def test_test_terminal_start_falls_back_to_raw_host_when_unmapped(self) -> None:
        create_key = self.client.post(
            "/api/ssh/generate",
            json={"key_name": "rack-bootstrap-ed25519", "comment": "test", "mode": "generate"},
        )
        self.assertIn(create_key.status_code, (200, 409))

        with patch("threading.Thread"):
            response = self.client.post(
                "/api/test-terminal/start",
                json={
                    "host": "custom-lab-host",
                    "username": "jdizzle",
                    "key_name": "rack-bootstrap-ed25519",
                    "check_id": "identity",
                    "port": 22,
                },
            )

        self.assertEqual(response.status_code, 200)
        payload = response.get_json()
        self.assertTrue(payload["ok"])
        job_id = payload.get("job_id")
        self.assertTrue(job_id)

        with services.terminal_checks.TEST_TERMINAL_LOCK:
            job = services.terminal_checks.TEST_TERMINAL_JOBS.get(job_id)
            self.assertIsNotNone(job)
            command = list(job.get("command") or []) if job else []
            self.assertIn("jdizzle@custom-lab-host", command)
            self.assertEqual(job.get("requested_host"), "custom-lab-host")
            self.assertEqual(job.get("resolved_host"), "custom-lab-host")
            services.terminal_checks.TEST_TERMINAL_JOBS.pop(job_id, None)

    def test_test_terminal_start_defaults_to_ops_username(self) -> None:
        create_key = self.client.post(
            "/api/ssh/generate",
            json={"key_name": "rack-bootstrap-ed25519", "comment": "test", "mode": "generate"},
        )
        self.assertIn(create_key.status_code, (200, 409))

        with patch("threading.Thread"):
            response = self.client.post(
                "/api/test-terminal/start",
                json={
                    "host": "10.0.0.10",
                    "key_name": "rack-bootstrap-ed25519",
                    "check_id": "identity",
                    "port": 22,
                },
            )

        self.assertEqual(response.status_code, 200)
        payload = response.get_json()
        self.assertTrue(payload["ok"])
        job_id = payload.get("job_id")
        self.assertTrue(job_id)

        with services.terminal_checks.TEST_TERMINAL_LOCK:
            job = services.terminal_checks.TEST_TERMINAL_JOBS.get(job_id)
            self.assertIsNotNone(job)
            command = list(job.get("command") or []) if job else []
            self.assertIn("ops@10.0.0.10", command)
            services.terminal_checks.TEST_TERMINAL_JOBS.pop(job_id, None)

    def test_test_terminal_start_returns_400_when_private_key_is_unreadable(self) -> None:
        create_key = self.client.post(
            "/api/ssh/generate",
            json={"key_name": "rack-bootstrap-ed25519", "comment": "test", "mode": "generate"},
        )
        self.assertIn(create_key.status_code, (200, 409))

        with patch_in("_ssh_private_key_preflight", return_value="SSH private key is not readable"):
            response = self.client.post(
                "/api/test-terminal/start",
                json={
                    "host": "10.0.0.10",
                    "username": "jdizzle",
                    "key_name": "rack-bootstrap-ed25519",
                    "check_id": "identity",
                    "port": 22,
                },
            )

        self.assertEqual(response.status_code, 400)
        payload = response.get_json()
        self.assertFalse(payload["ok"])
        self.assertIn("not readable", payload.get("error", ""))

    def test_test_terminal_targets_include_labeled_source_ips(self) -> None:
        self.client.post(
            "/api/cloud-init/events/clear",
            json={},
        )
        self.client.post(
            "/api/cloud-init/callback",
            json={
                "hostname": "testlab-3",
                "instance_id": "iid-lan-3",
            },
            environ_overrides={"REMOTE_ADDR": "10.255.45.243"},
        )
        self.client.post(
            "/api/cloud-init/callback",
            json={
                "hostname": "testlab-3",
                "instance_id": "iid-lan-3",
                "source_ip": "192.168.174.199",
            },
        )

        response = self.client.get("/api/test-terminal/targets")
        self.assertEqual(response.status_code, 200)
        payload = response.get_json()
        self.assertTrue(payload["ok"])
        targets = payload.get("targets", [])
        hosts = [item.get("host") for item in targets]
        self.assertNotIn("192.168.174.199", hosts)
