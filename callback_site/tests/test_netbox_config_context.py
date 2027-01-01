"""Playbook's isolated, attributed section of a NetBox device's local context."""

import ast
import unittest
from datetime import datetime
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock


class ConfigContextTests(unittest.TestCase):
    def setUp(self):
        source = Path(__file__).resolve().parents[2] / "scripts" / "netbox_import_nodes.py"
        tree = ast.parse(source.read_text())
        function = next(node for node in tree.body
                        if isinstance(node, ast.FunctionDef) and node.name == "provision_config_context")
        self.device = SimpleNamespace(pk=1, local_context_data={"manual": {"keep": True}})
        self.device.snapshot = lambda: None
        self.device.full_clean = lambda: None
        self.saved = 0

        def save():
            self.saved += 1

        self.device.save = save
        manager = SimpleNamespace(select_for_update=lambda: SimpleNamespace(get=lambda **kwargs: self.device))
        namespace = {"Device": SimpleNamespace(objects=manager), "datetime": datetime,
                     "ValidationError": ValueError, "counts": {"filled": 0}}
        exec(compile(ast.Module(body=[function], type_ignores=[]), str(source), "exec"), namespace)
        self.apply = namespace["provision_config_context"]

    def test_merges_and_is_idempotent_without_touching_manual_context(self):
        record = {"applied_at": "2026-01-01T00:00:00+00:00", "inputs": {"timezone": "Etc/UTC"}}
        node = {"playbook_applied": {"baseline": record}}
        self.apply(self.device, node)
        self.apply(self.device, node)
        self.assertEqual(self.saved, 1)
        self.assertEqual(self.device.local_context_data["manual"], {"keep": True})
        self.assertEqual(self.device.local_context_data["playbook_applied"]["modules"]["baseline"], record)

    def test_refuses_unmanaged_namespace_and_stale_updates(self):
        self.device.local_context_data["playbook_applied"] = {"manual": "do not replace"}
        node = {"playbook_applied": {"baseline": {"applied_at": "2026-01-01T00:00:00+00:00", "inputs": {}}}}
        with self.assertRaises(ValueError):
            self.apply(self.device, node)
        self.assertEqual(self.device.local_context_data["playbook_applied"], {"manual": "do not replace"})
        self.device.local_context_data["playbook_applied"] = {
            "managed_by": "Playbook", "modules": {
                "baseline": {"applied_at": "2027-01-01T00:00:00+00:00", "inputs": {"timezone": "UTC"}},
            },
        }
        self.apply(self.device, node)
        self.assertEqual(self.saved, 0)
        self.assertEqual(self.device.local_context_data["playbook_applied"]["modules"]["baseline"]["inputs"],
                         {"timezone": "UTC"})


class InventoryIdentityTests(unittest.TestCase):
    def setUp(self):
        source = Path(__file__).resolve().parents[2] / "scripts" / "netbox_import_nodes.py"
        function = next(node for node in ast.parse(source.read_text()).body
                        if isinstance(node, ast.FunctionDef) and node.name == "existing_inventory_device")
        self.devices = Mock()
        self.vms = Mock()
        self.vms.filter.return_value.exists.return_value = False
        namespace = {"Device": SimpleNamespace(objects=self.devices), "VirtualMachine": SimpleNamespace(objects=self.vms),
                     "ValidationError": ValueError}
        exec(compile(ast.Module(body=[function], type_ignores=[]), str(source), "exec"), namespace)
        self.find = namespace["existing_inventory_device"]

    def test_selects_unique_device_by_case_insensitive_name(self):
        device = SimpleNamespace(pk=4, name="Node-A")
        self.devices.filter.return_value.order_by.return_value = [device]
        self.assertIs(self.find("node-a"), device)
        self.devices.filter.assert_called_once_with(name__iexact="node-a")

    def test_refuses_ambiguous_devices_and_existing_vms(self):
        self.devices.filter.return_value.order_by.return_value = [SimpleNamespace(pk=1), SimpleNamespace(pk=2)]
        with self.assertRaisesRegex(ValueError, "Multiple devices"):
            self.find("node-a")
        self.devices.filter.return_value.order_by.return_value = []
        self.vms.filter.return_value.exists.return_value = True
        with self.assertRaisesRegex(ValueError, "virtual machine"):
            self.find("node-a")


if __name__ == "__main__":
    unittest.main()
