"""rack_storage_disk: disk selection, fstab edits and by-id lookup, using the lsblk layout of a real Pi 5 with a blank NVMe."""

from __future__ import annotations

import importlib.util
import os
import tempfile
import unittest
from pathlib import Path

import yaml

REPO_ROOT = Path(__file__).resolve().parents[2]
_spec = importlib.util.spec_from_file_location("rack_storage_disk", REPO_ROOT / "library" / "rack_storage_disk.py")
disk = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(disk)

GIB = 1024 ** 3


def sd_card() -> dict:
    return {
        "name": "/dev/mmcblk0", "type": "disk", "size": 62 * GIB, "rm": False, "ro": False,
        "children": [
            {"name": "/dev/mmcblk0p1", "type": "part", "fstype": "vfat", "mountpoints": ["/boot/firmware"]},
            {"name": "/dev/mmcblk0p2", "type": "part", "fstype": "ext4", "mountpoints": ["/"]},
        ],
    }


def blank_nvme(name: str = "/dev/nvme0n1") -> dict:
    return {"name": name, "type": "disk", "size": 128 * GIB, "rm": False, "ro": False, "fstype": None, "mountpoints": [None]}


def prepared_nvme(mounted_at: str | None = None) -> dict:
    return {
        "name": "/dev/nvme0n1", "type": "disk", "size": 128 * GIB, "rm": False, "ro": False, "mountpoints": [None],
        "children": [{
            "name": "/dev/nvme0n1p1", "type": "part", "fstype": "ext4", "label": "longhorn",
            "uuid": "aaaa-bbbb", "mountpoints": [mounted_at],
        }],
    }


LOOP = {"name": "/dev/loop0", "type": "loop", "size": 40_000_000, "rm": False, "ro": True, "fstype": "squashfs", "mountpoints": ["/snap/snapd/1"]}
PATH = "/var/lib/longhorn"


class PlanTests(unittest.TestCase):
    def test_auto_picks_the_single_blank_disk_and_skips_the_sd_card(self) -> None:
        plan = disk.make_plan([LOOP, sd_card(), blank_nvme()], "auto", PATH, "longhorn")
        self.assertEqual(plan["action"], "format")
        self.assertEqual(plan["disk"]["name"], "/dev/nvme0n1")

    def test_auto_fails_when_no_disk_is_blank(self) -> None:
        with self.assertRaisesRegex(disk.PlanError, "no blank disk"):
            disk.make_plan([LOOP, sd_card()], "auto", PATH, "longhorn")

    def test_auto_refuses_to_guess_between_two_blank_disks(self) -> None:
        with self.assertRaisesRegex(disk.PlanError, "more than one blank disk"):
            disk.make_plan([sd_card(), blank_nvme(), blank_nvme("/dev/sda")], "auto", PATH, "longhorn")

    def test_removable_disks_are_not_auto_picked(self) -> None:
        stick = {**blank_nvme("/dev/sda"), "rm": "1"}
        with self.assertRaisesRegex(disk.PlanError, "no blank disk"):
            disk.make_plan([sd_card(), stick], "auto", PATH, "longhorn")

    def test_a_disk_prepared_earlier_is_mounted_not_reformatted(self) -> None:
        plan = disk.make_plan([sd_card(), prepared_nvme()], "auto", PATH, "longhorn")
        self.assertEqual(plan["action"], "mount")
        self.assertEqual(plan["node"]["uuid"], "aaaa-bbbb")

    def test_refuses_to_hide_existing_data_before_format_or_mount(self) -> None:
        for devices, selected in (([sd_card(), blank_nvme()], "auto"),
                                  ([sd_card(), prepared_nvme()], "auto"),
                                  ([sd_card(), blank_nvme()], "/dev/nvme0n1")):
            with self.subTest(selected=selected, devices=devices):
                with self.assertRaisesRegex(disk.PlanError, "contains data"):
                    disk.make_plan(devices, selected, PATH, "longhorn", nvme_only=True,
                                   root_fallback=True, path_has_data=True)

    def test_an_existing_mount_is_reported_as_present(self) -> None:
        plan = disk.make_plan([sd_card(), prepared_nvme(PATH)], "auto", PATH, "longhorn")
        self.assertEqual(plan["action"], "present")

    def test_a_mount_from_another_disk_than_the_requested_one_is_an_error(self) -> None:
        with self.assertRaisesRegex(disk.PlanError, "already mounted"):
            disk.make_plan([sd_card(), prepared_nvme(PATH), blank_nvme("/dev/sda")], "/dev/sda", PATH, "longhorn")

    def test_a_named_disk_with_data_is_refused(self) -> None:
        with self.assertRaisesRegex(disk.PlanError, "refusing to touch"):
            disk.make_plan([sd_card(), blank_nvme()], "/dev/mmcblk0", PATH, "longhorn")

    def test_a_named_disk_that_does_not_exist_is_an_error(self) -> None:
        with self.assertRaisesRegex(disk.PlanError, "not a block device"):
            disk.make_plan([sd_card()], "/dev/nope", PATH, "longhorn")

    def test_a_disk_with_a_filesystem_under_another_label_is_refused(self) -> None:
        other = prepared_nvme()
        other["children"][0]["label"] = "photos"
        with self.assertRaisesRegex(disk.PlanError, "refusing to touch"):
            disk.make_plan([sd_card(), other], "/dev/nvme0n1", PATH, "longhorn")

    def test_nvme_only_skips_a_blank_usb_disk(self) -> None:
        usb = blank_nvme("/dev/sda")
        plan = disk.make_plan([sd_card(), usb, blank_nvme()], "auto", PATH, "longhorn", nvme_only=True)
        self.assertEqual(plan["disk"]["name"], "/dev/nvme0n1")
        with self.assertRaisesRegex(disk.PlanError, "no blank NVMe disk"):
            disk.make_plan([sd_card(), usb], "auto", PATH, "longhorn", nvme_only=True)

    def test_nvme_only_refuses_a_named_or_mounted_non_nvme_disk(self) -> None:
        with self.assertRaisesRegex(disk.PlanError, "not an NVMe disk"):
            disk.make_plan([sd_card(), blank_nvme("/dev/sda")], "/dev/sda", PATH, "longhorn", nvme_only=True)
        on_sda = prepared_nvme(PATH)
        on_sda["name"] = "/dev/sda"
        on_sda["children"][0]["name"] = "/dev/sda1"
        with self.assertRaisesRegex(disk.PlanError, "not an NVMe disk"):
            disk.make_plan([sd_card(), on_sda], "auto", PATH, "longhorn", nvme_only=True)

    def test_nvme_boot_disk_is_a_directory_fallback_never_the_sd_card(self) -> None:
        boot_nvme = {
            "name": "/dev/nvme0n1", "type": "disk", "size": 256 * GIB, "rm": False, "ro": False,
            "children": [
                {"name": "/dev/nvme0n1p1", "type": "part", "fstype": "vfat", "mountpoints": ["/boot/firmware"]},
                {"name": "/dev/nvme0n1p2", "type": "part", "fstype": "ext4", "uuid": "root-uuid", "mountpoints": ["/"]},
            ],
        }
        plan = disk.make_plan([boot_nvme], "auto", PATH, "longhorn", nvme_only=True, root_fallback=True)
        self.assertEqual((plan["action"], plan["node"]["name"]), ("root", "/dev/nvme0n1p2"))
        self.assertEqual(disk.make_plan([boot_nvme, blank_nvme("/dev/nvme1n1")], "auto", PATH, "longhorn", nvme_only=True, root_fallback=True)["action"], "format")
        kept = disk.make_plan([boot_nvme, blank_nvme("/dev/nvme1n1")], "auto", PATH, "longhorn", nvme_only=True, root_fallback=True, path_has_data=True)
        self.assertEqual(kept["action"], "root", "a new disk must not be mounted over existing data")
        with self.assertRaisesRegex(disk.PlanError, "no blank NVMe disk"):
            disk.make_plan([boot_nvme], "auto", PATH, "longhorn", nvme_only=True)
        with self.assertRaisesRegex(disk.PlanError, "no blank NVMe disk"):
            disk.make_plan([sd_card()], "auto", PATH, "longhorn", nvme_only=True, root_fallback=True)
        on_usb = {**boot_nvme, "name": "/dev/sda"}
        with self.assertRaisesRegex(disk.PlanError, "no blank NVMe disk"):
            disk.make_plan([on_usb], "auto", PATH, "longhorn", nvme_only=True, root_fallback=True)
        row = disk.disk_report([boot_nvme], PATH, "longhorn", nvme_only=True, root_fallback=True)[0]
        self.assertEqual((row["status"], row["usable"]), ("os-disk", True))

    def test_report_explains_every_real_disk_against_the_nvme_only_rules(self) -> None:
        usb = {**blank_nvme("/dev/sda"), "tran": "usb"}
        rows = {r["name"]: r for r in disk.disk_report([LOOP, sd_card(), usb, prepared_nvme()], PATH, "longhorn", nvme_only=True)}
        self.assertEqual(set(rows), {"/dev/mmcblk0", "/dev/sda", "/dev/nvme0n1"})
        self.assertFalse(rows["/dev/mmcblk0"]["usable"])
        self.assertIn("SD card", rows["/dev/mmcblk0"]["reason"])
        self.assertEqual((rows["/dev/sda"]["usable"], rows["/dev/sda"]["reason"]), (False, "not an NVMe disk"))
        self.assertEqual(rows["/dev/nvme0n1"]["status"], "prepared")
        self.assertTrue(rows["/dev/nvme0n1"]["usable"])
        mounted = {r["name"]: r for r in disk.disk_report([sd_card(), prepared_nvme(PATH)], PATH, "longhorn", nvme_only=True)}
        self.assertEqual(mounted["/dev/nvme0n1"]["status"], "in-use")
        self.assertEqual(mounted["/dev/nvme0n1"]["mounts"], [PATH])

    def test_old_lsblk_single_mountpoint_key_is_understood(self) -> None:
        self.assertEqual(disk.mounts_of({"mountpoint": "/boot"}), ["/boot"])
        self.assertEqual(disk.mounts_of({"mountpoint": None}), [])


class FstabTests(unittest.TestCase):
    OPTIONS = "defaults,noatime,nofail"
    LINE = f"UUID=aaaa-bbbb {PATH} ext4 {OPTIONS} 0 2"

    def test_adds_one_entry_by_uuid(self) -> None:
        text, changed = disk.update_fstab("LABEL=writable / ext4 defaults 0 1\n", "aaaa-bbbb", PATH, "ext4", self.OPTIONS)
        self.assertTrue(changed)
        self.assertEqual(text.splitlines(), ["LABEL=writable / ext4 defaults 0 1", self.LINE])

    def test_a_second_run_changes_nothing(self) -> None:
        first, _ = disk.update_fstab("", "aaaa-bbbb", PATH, "ext4", self.OPTIONS)
        second, changed = disk.update_fstab(first, "aaaa-bbbb", PATH, "ext4", self.OPTIONS)
        self.assertFalse(changed)
        self.assertEqual(first, second)

    def test_replaces_a_stale_entry_for_the_same_mount_point(self) -> None:
        text, changed = disk.update_fstab(f"UUID=old {PATH} ext4 defaults 0 2\n# keep me\n", "aaaa-bbbb", PATH, "ext4", self.OPTIONS)
        self.assertTrue(changed)
        self.assertEqual(text.splitlines(), ["# keep me", self.LINE])

    def test_missing_trailing_newline_is_not_a_change(self) -> None:
        _, changed = disk.update_fstab(self.LINE, "aaaa-bbbb", PATH, "ext4", self.OPTIONS)
        self.assertFalse(changed)


class ByIdTests(unittest.TestCase):
    def test_prefers_a_named_link_over_the_eui_one(self) -> None:
        with tempfile.TemporaryDirectory() as root:
            target = Path(root) / "nvme0n1p1"
            target.touch()
            by_id = Path(root) / "by-id"
            by_id.mkdir()
            for name in ("nvme-eui.0000000000000000541d610000000000-part1", "nvme-FIKWOT_FX520_128GB_2605-part1"):
                os.symlink(target, by_id / name)
            found = disk.find_by_id(os.path.realpath(target), str(by_id))
            self.assertEqual(Path(found).name, "nvme-FIKWOT_FX520_128GB_2605-part1")

    def test_returns_none_without_a_link(self) -> None:
        with tempfile.TemporaryDirectory() as root:
            self.assertIsNone(disk.find_by_id("/dev/vda1", root))


class RoleUsageTests(unittest.TestCase):
    def test_the_pi_role_only_passes_parameters_the_module_accepts(self) -> None:
        tasks = yaml.safe_load((REPO_ROOT / "roles" / "rack_node" / "tasks" / "main.yml").read_text(encoding="utf-8"))
        task = next(t for t in tasks if t.get("name") == "Prepare the Longhorn storage disk")
        documented = set(yaml.safe_load(disk.DOCUMENTATION)["options"])
        self.assertLessEqual(set(task["rack_storage_disk"]), documented)

    def test_the_node_is_labelled_for_longhorn_only_after_its_nvme_is_prepared(self) -> None:
        tasks = yaml.safe_load((REPO_ROOT / "roles" / "rack_node" / "tasks" / "main.yml").read_text(encoding="utf-8"))
        names = [t.get("name") for t in tasks]
        prepare = names.index("Prepare the Longhorn storage disk")
        label = names.index("Label this node for a Longhorn default disk")
        self.assertLess(names.index("Refuse Longhorn data on the OS disk"), prepare)
        self.assertLess(prepare, label)
        self.assertIn("rack_node_longhorn_disk is not skipped", tasks[label]["when"])
        self.assertTrue(tasks[prepare]["rack_storage_disk"]["nvme_only"])


if __name__ == "__main__":
    unittest.main()
