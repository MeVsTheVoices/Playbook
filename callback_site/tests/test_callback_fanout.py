"""Authenticated callback destinations and durable node-side fanout."""

from __future__ import annotations

import json
import re
import sqlite3
import tempfile
from pathlib import Path
from unittest import TestCase
from unittest.mock import patch
from urllib.error import URLError

import yaml

try:
    from .test_support import BaseCallbackSiteTest, patch_in
    from . import test_sd_cloud_init_render
    from . import test_network_toolkit
except ImportError:
    from test_support import BaseCallbackSiteTest, patch_in
    import test_sd_cloud_init_render
    import test_network_toolkit

from scripts.lib import rack_callback_sender
from services.network import _normalize_callback_sites


class CallbackFanoutUnitTests(TestCase):
    def test_callback_sites_require_https_or_tailscale_and_normalize_to_origins(self) -> None:
        normalized = _normalize_callback_sites(
            "https://callbacks.example.test/api/cloud-init/callback\n"
            "https://callbacks.example.test:443\n"
            "http://100.65.24.99:8088\n"
            "http://node.tailnet.ts.net/"
        )
        expected = [
            "https://callbacks.example.test",
            "http://100.65.24.99:8088",
            "http://node.tailnet.ts.net",
        ]
        self.assertEqual(normalized, expected)
        self.assertEqual(rack_callback_sender.normalize_sites(normalized), expected)
        for value in (
            "http://callbacks.example.test",
            "http://192.168.1.5:8088",
            "https://user:password@callbacks.example.test",
            "https://callbacks.example.test/api/admin",
            "https://callbacks.example.test?token=secret",
            "http://127.0.0.1:8088",
            "https://[fe80::1]:8088",
            "https://callbacks.example.test:0",
        ):
            with self.subTest(value=value), self.assertRaises(ValueError):
                _normalize_callback_sites(value)
            with self.subTest(sender_value=value), self.assertRaises(ValueError):
                rack_callback_sender.normalize_sites([value])

    def test_ansible_callback_migrations_match_rendered_node_scripts(self) -> None:
        repository_root = Path(__file__).resolve().parents[2]
        tasks = yaml.safe_load(
            (repository_root / "roles/rack_callback_fanout/tasks/main.yml").read_text(encoding="utf-8")
        )
        migrations = {
            "Route hardware checks through the durable callback sender":
                "/usr/local/bin/rack-hardware-check",
            "Route power-restore reports through the durable callback sender":
                "/usr/local/bin/rack-power-restored-callback",
            "Route pushed boot logs through the durable callback sender":
                "/usr/local/bin/rack-boot-log",
        }
        for profile_id in ("pi5", "network-toolkit", "linux-x64"):
            renderer = test_sd_cloud_init_render.SdCloudInitRenderTests()
            options = {}
            if profile_id == "network-toolkit":
                test_network_toolkit._map_cloud_init_options_to_env(
                    options,
                    "standard",
                    test_network_toolkit.OPTIONS,
                )
            options.update(
                CLOUD_INIT_TAILSCALE_ENABLE="true",
                CLOUD_INIT_TAILSCALE_AUTH_KEY=test_sd_cloud_init_render.AUTH_KEY,
            )
            code, data, error = renderer.render(
                R_PROFILE=profile_id,
                R_DIST="standard",
                **options,
            )
            self.assertEqual(code, 0, error)
            files = renderer.files(data)
            for task_name, path in migrations.items():
                task = next(item for item in tasks if item.get("name") == task_name)
                source = files[path]["content"]
                migrated, count = re.subn(
                    task["ansible.builtin.replace"]["regexp"],
                    task["ansible.builtin.replace"]["replace"],
                    source,
                    flags=re.MULTILINE,
                )
                with self.subTest(profile=profile_id, path=path):
                    self.assertEqual(count, 1)
                    self.assertIn("/usr/local/bin/rack-callback-send", migrated)

    def test_boot_log_script_is_optional_for_callback_fanout(self) -> None:
        repository_root = Path(__file__).resolve().parents[2]
        tasks = yaml.safe_load(
            (repository_root / "roles/rack_callback_fanout/tasks/main.yml").read_text(encoding="utf-8")
        )
        boot_log_task = next(
            task for task in tasks
            if task.get("name") == "Route pushed boot logs through the durable callback sender"
        )
        required_scripts_task = next(
            task for task in tasks
            if task.get("name") == "Require hardware and power callback scripts"
        )
        self.assertIn("rack-boot-log", str(boot_log_task.get("when", "")))
        required_scripts = required_scripts_task["ansible.builtin.assert"]["that"]
        self.assertTrue(any("rack-hardware-check" in condition for condition in required_scripts))
        self.assertTrue(any("rack-power-restored-callback" in condition for condition in required_scripts))

    def test_enqueued_reports_reach_distinct_sites_with_stable_delivery_id(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            config = root / "callback-sites.json"
            outbox = root / "state" / "outbox.sqlite3"
            config.write_text(json.dumps({
                "version": 1,
                "sites": [
                    "https://primary.example.test",
                    "https://secondary.example.test/api/cloud-init/callback",
                ],
            }))
            sent = []

            class Response:
                status = 200

                def __enter__(self):
                    return self

                def __exit__(self, *_args):
                    return False

                def read(self, _limit):
                    return b'{"ok":true}'

            def deliver(outgoing, timeout):
                sent.append((outgoing, timeout))
                if "secondary.example.test" in outgoing.full_url:
                    raise URLError("secondary site offline")
                return Response()

            with patch.object(rack_callback_sender.request, "urlopen", side_effect=deliver):
                result = rack_callback_sender.enqueue(
                    "callback",
                    b'{"hostname":"node-a","stage":"hardware-check"}',
                    primary_url="https://primary.example.test/api/cloud-init/callback",
                    config_path=config,
                    outbox_path=outbox,
                )

            self.assertEqual(result, 0)
            self.assertEqual(
                [outgoing.full_url for outgoing, _ in sent],
                [
                    "https://primary.example.test/api/cloud-init/callback",
                    "https://secondary.example.test/api/cloud-init/callback",
                ],
            )
            delivery_ids = []
            for outgoing, timeout in sent:
                self.assertEqual(timeout, rack_callback_sender.REQUEST_TIMEOUT_SECONDS)
                payload = json.loads(outgoing.data)
                delivery_ids.append(payload["delivery_id"])
                self.assertEqual(
                    outgoing.get_header("X-callback-delivery-id"),
                    payload["delivery_id"],
                )
            self.assertEqual(len(set(delivery_ids)), 1)

            with sqlite3.connect(outbox) as database:
                rows = database.execute(
                    "SELECT endpoint, delivered_at, attempts FROM deliveries ORDER BY endpoint"
                ).fetchall()
            self.assertEqual(len(rows), 2)
            self.assertIsNotNone(rows[0][1])
            self.assertEqual(rows[0][2], 0)
            self.assertIsNone(rows[1][1])
            self.assertEqual(rows[1][2], 1)

    def test_failed_delivery_stays_durable_and_is_retried(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            config = root / "callback-sites.json"
            outbox = root / "state" / "outbox.sqlite3"
            config.write_text(json.dumps({"version": 1, "sites": []}))

            with patch.object(
                rack_callback_sender.request,
                "urlopen",
                side_effect=URLError("site offline"),
            ):
                self.assertEqual(
                    rack_callback_sender.enqueue(
                        "boot-log",
                        b'{"hostname":"node-a","log":"boot"}',
                        primary_url="https://primary.example.test",
                        config_path=config,
                        outbox_path=outbox,
                    ),
                    0,
                )

            with sqlite3.connect(outbox) as database:
                delivery_id, endpoint, payload, attempts = database.execute(
                    "SELECT delivery_id, endpoint, payload, attempts FROM deliveries"
                ).fetchone()
            self.assertEqual(attempts, 1)
            self.assertEqual(endpoint, "https://primary.example.test/api/cloud-init/boot-log")
            self.assertEqual(json.loads(payload)["delivery_id"], delivery_id)

            with patch.object(rack_callback_sender.request, "urlopen") as not_due:
                self.assertEqual(rack_callback_sender.flush(outbox_path=outbox), 0)
                not_due.assert_not_called()

            with sqlite3.connect(outbox) as database:
                database.execute("UPDATE deliveries SET next_attempt_at = 0")

            class Response:
                status = 200

                def __enter__(self):
                    return self

                def __exit__(self, *_args):
                    return False

                def read(self, _limit):
                    return b'{"ok":true}'

            with patch.object(rack_callback_sender.request, "urlopen", return_value=Response()):
                self.assertEqual(rack_callback_sender.flush(outbox_path=outbox), 0)

            with sqlite3.connect(outbox) as database:
                delivered_at, attempts_after_retry = database.execute(
                    "SELECT delivered_at, attempts FROM deliveries"
                ).fetchone()
            self.assertIsNotNone(delivered_at)
            self.assertEqual(attempts_after_retry, 1)


class CallbackFanoutApiTests(BaseCallbackSiteTest):
    def test_authenticated_node_input_saves_only_validated_callback_sites(self) -> None:
        node = {"name": "fanout-node", "group": "rpi5_active"}
        state = {"node_configs": {"fanout-node": ["callback-sites"]}, "node_inputs": {}}
        with patch_in("_node_ops_inventory_view", ["routes.nodes"], return_value=[node]), \
             patch_in("_load_node_provisioning", ["routes.nodes"], return_value=state), \
             patch_in("_save_node_provisioning", ["routes.nodes"]) as save_state, \
             patch_in("_record_save", ["routes.nodes"]):
            response = self.client.post(
                "/api/nodes/node-inputs",
                json={
                    "node": "fanout-node",
                    "profile_inputs": {
                        "callback-sites": {
                            "sites": "https://callbacks.example.test/api/cloud-init/callback\n"
                            "http://100.65.24.99:8088",
                        }
                    },
                },
            )
            self.assertEqual(response.status_code, 200, response.get_json())
            self.assertEqual(
                state["node_inputs"]["fanout-node"]["callback-sites"]["sites"],
                "https://callbacks.example.test\nhttp://100.65.24.99:8088",
            )

            rejected = self.client.post(
                "/api/nodes/node-inputs",
                json={
                    "node": "fanout-node",
                    "profile_inputs": {
                        "callback-sites": {"sites": "http://untrusted.example.test"},
                    },
                },
            )
            self.assertEqual(rejected.status_code, 400)
            self.assertIn("HTTPS or a Tailscale", rejected.get_json()["error"])
            save_state.assert_called_once()
