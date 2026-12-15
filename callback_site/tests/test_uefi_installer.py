"""Validate destructive destination policy and unattended installer generation."""

import copy
import base64
import json
import os
from pathlib import Path
import subprocess
import tempfile
import unittest
import shutil
from unittest.mock import patch
import sys

try:
    from . import test_support
except ImportError:
    import test_support

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import yaml
from domain_defaults import IMAGE_CATALOG
from flash_helper.installer import seed, patch_grub
from flash_helper.installer_target import choose_disks
from services.installer_config import validate
from services.sd_prepare import _sanitize_sd_prepare_payload


class UefiInstallerTests(unittest.TestCase):
    def form(self, family="ubuntu"):
        entry = next(entry for entry in IMAGE_CATALOG if entry.get("installer_family") == family)
        return {
            "workflow": "uefi-installer", "catalog_id": entry["id"], "profile": entry["profiles"][0],
            "install_authorized": True, "hostname": "rack-uefi", "distribution": "standard",
            "callback_url": "http://example.invalid/api/cloud-init/callback",
            "ssh_public_key": "ssh-ed25519 dGVzdA==", "cloud_init_options": {},
        }

    def test_pc_catalog_includes_supported_families_and_pinned_checksums(self):
        entries = [entry for entry in IMAGE_CATALOG if entry.get("workflow") == "uefi-installer"]
        for distro, release in (("Ubuntu", "22.04"), ("Ubuntu", "24.04"), ("Ubuntu", "26.04"),
                               ("Rocky Linux", "9"), ("Rocky Linux", "10")):
            selected = [entry for entry in entries if entry["distro"] == distro and entry["release"].startswith(release + ".")]
            self.assertEqual({entry["arch"] for entry in selected}, {"amd64"})
            for entry in selected:
                self.assertRegex(entry["image_sha256"], r"^[a-f0-9]{64}$")
                self.assertTrue(entry["image_url"].endswith(".iso"))
                self.assertTrue(all(profile.startswith("uefi-") for profile in entry["profiles"]))

    def test_explicit_authorization_and_catalog_workflow_match_are_required(self):
        for change in ({"install_authorized": False}, {"install_authorized": "true"}, {"workflow": "pi"},
                       {"profile": "pi5"}, {"image_url": "https://example.invalid/evil.iso"},
                       {"distribution": "k3s"}, {"cloud_init_options": {"install_telegraf": True}}):
            with self.subTest(change=change):
                with self.assertRaises(ValueError):
                    validate({**self.form(), **change})
        form = self.form()
        validate(form)
        cleaned = _sanitize_sd_prepare_payload(form)
        self.assertNotIn("config_errors", cleaned)
        self.assertEqual(cleaned["cloud_init_options"]["username"], "rackadmin")
        self.assertIn("image_sha256", cleaned)

    def test_helper_accepts_uefi_contract_and_pins_the_catalog_source(self):
        from flash_helper import server
        form = self.form()
        entry = validate(form)
        form.update(job_id="a" * 32, device="/dev/disk/by-id/usb-installer",
                    confirm_device="/dev/disk/by-id/usb-installer", device_identity="b" * 64)
        cleaned = server._validate(form)
        self.assertEqual(cleaned["workflow"], "uefi-installer")
        self.assertEqual(cleaned["image_sha256"], entry["image_sha256"])
        self.assertTrue(cleaned["install_authorized"])

    def test_portal_accepts_uefi_only_when_helper_and_both_authorizations_are_present(self):
        from services import flash_helper
        form = self.form()
        form.update(device="/dev/disk/by-id/usb-installer", confirm_device="/dev/disk/by-id/usb-installer",
                    device_identity="b" * 64)
        form["cloud_init_options"] = {"username": "operator", "packages": ["git"], "install_cli_tools": True}
        client = test_support.app.test_client()
        with patch.dict(os.environ, {"CALLBACK_FLASH_HELPER_URL": "http://helper:8090"}), \
             patch.object(flash_helper, "devices", return_value=[
                 {"path": form["device"], "identity": form["device_identity"]}]), \
             patch.object(flash_helper, "call", return_value={"devices": [
                 {"path": form["device"], "identity": form["device_identity"]}]}), \
             patch("routes.sd._auto_generate_sd_option_profile", return_value="test-uefi"), \
             patch("routes.sd._retain_sd_session_secrets"), patch("routes.sd.threading.Thread") as thread:
            response = client.post("/api/sd/prepare", json=form)
            self.assertEqual(response.status_code, 200, response.get_json())
            prepared = thread.call_args.kwargs["args"][1]
            self.assertEqual(prepared["workflow"], "uefi-installer")
            self.assertEqual(prepared["cloud_init_options"]["packages"], ["git"])
            self.assertTrue(prepared["cloud_init_options"]["install_cli_tools"])
            self.assertEqual(prepared["image_sha256"], next(e for e in IMAGE_CATALOG if e["id"] == form["catalog_id"])["image_sha256"])
            invalid = client.post("/api/sd/prepare", json={**form, "install_authorized": False})
            self.assertEqual(invalid.status_code, 400)
        with patch.dict(os.environ, {"CALLBACK_FLASH_HELPER_URL": ""}):
            response = client.post("/api/sd/prepare", json=form)
            self.assertEqual(response.status_code, 400)

    def snapshot(self):
        return {"blockdevices": [
            {"path": "/dev/sda", "type": "disk", "size": 8 * 1024**3, "tran": "usb", "rm": True,
             "children": [{"path": "/dev/sda1", "mountpoints": ["/cdrom"]}]},
            {"path": "/dev/nvme0n1", "type": "disk", "size": 128 * 1024**3, "tran": "nvme",
             "serial": "disk-one", "mountpoints": [], "children": [
                 {"path": "/dev/nvme0n1p1", "type": "part", "mountpoints": []}]},
        ]}

    def test_desktop_validation_and_generated_login_setup(self):
        for desktop, package, manager, binary in (("kde", "kde-plasma-desktop", "sddm", "/usr/bin/sddm"),
                                                  ("gnome", "gnome-session", "gdm3", "/usr/sbin/gdm3"),
                                                  ("xfce", "xfce4", "lightdm", "/usr/sbin/lightdm")):
            with self.subTest(desktop=desktop), tempfile.TemporaryDirectory() as tmp:
                form = self.form()
                password = "test-local-password"
                form["cloud_init_options"] = {
                    "desktop_environment": desktop, "password": password,
                    "kde_wobbly_windows": desktop == "kde",
                }
                root = Path(tmp)
                seed(form, "ubuntu", root)
                text = (root / "nocloud/user-data").read_text()
                config = yaml.safe_load(text)["autoinstall"]
                self.assertIn(package, config["packages"])
                self.assertIn(manager, config["packages"])
                self.assertTrue(config["identity"]["password"].startswith("$6$"))
                self.assertNotIn(password, text)
                self.assertFalse(config["ssh"]["allow-pw"])
                encoded = next(command[-1].split()[2] for command in config["late-commands"]
                               if command[-1].startswith("printf '%s'"))
                script = base64.b64decode(encoded).decode()
                self.assertIn(f"printf '%s\\n' {binary} > /etc/X11/default-display-manager", script)
                self.assertIn(f"systemctl enable --force {manager}.service", script)
                self.assertIn("systemctl set-default graphical.target", script)
                if desktop == "kde":
                    self.assertIn("--key wobblywindowsEnabled true", script)
        for family, options in (
            ("ubuntu", {"desktop_environment": "kde"}),
            ("ubuntu", {"desktop_environment": "invalid"}),
            ("ubuntu", {"kde_wobbly_windows": True}),
            ("ubuntu", {"password": "short"}),
            ("rocky", {"desktop_environment": "kde", "password": "test-local-password"}),
        ):
            with self.subTest(family=family, options=options), self.assertRaises(ValueError):
                validate({**self.form(family), "cloud_init_options": options})

    def test_unattended_tailscale_requires_an_auth_key_and_supported_options(self):
        for options in (
            {"tailscale_enable": True},
            {"tailscale_enable": "true"},
            {"tailscale_auth_key": "tskey-api-not-a-login-key"},
            {"tailscale_advertise_tags": ["admin"]},
            {"tailscale_hostname": "invalid hostname"},
            {"tailscale_advertise_routes": ["192.0.2.0/24"]},
        ):
            with self.subTest(options=options), self.assertRaises(ValueError):
                validate({**self.form(), "cloud_init_options": options})

    def test_tailnet_key_is_a_private_payload_and_callback_runs_after_installation(self):
        key = "tskey-auth-test-only"
        for family in ("ubuntu", "rocky"):
            with self.subTest(family=family), tempfile.TemporaryDirectory() as tmp:
                form = self.form(family)
                form["cloud_init_options"] = {"tailscale_enable": True, "tailscale_auth_key": key}
                root = Path(tmp)
                seed(form, family, root)
                playbook = root / "playbook"
                key_file = root / "playbook/tailscale-authkey"
                self.assertEqual(key_file.stat().st_mode & 0o777, 0o600)
                self.assertEqual(key_file.read_text().strip(), key)
                for path in root.rglob("*"):
                    if path.is_file() and path != key_file:
                        self.assertNotIn(key, path.read_text(), str(path))
                config = (root / ("nocloud/user-data" if family == "ubuntu" else "ks.cfg")).read_text()
                self.assertNotIn(form["callback_url"], config)
                self.assertIn("rack-uefi-bootstrap.service", config)
                self.assertIn(f'"installer_family": "{family}"', (playbook / "bootstrap.sh").read_text())
                self.assertLess(config.index("tailscale-authkey"), config.rindex("enable"))
                if family == "rocky":
                    self.assertIn("repo --name=playbook-appstream", config)
                    self.assertIn("/mnt/sysroot/etc/rack-tailscale-authkey", config)

    def test_first_boot_waits_for_tailnet_and_retries_callback_without_a_key(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            form = self.form()
            form["cloud_init_options"] = {"tailscale_enable": True, "tailscale_auth_key": "tskey-auth-test-only"}
            seed(form, "ubuntu", root)
            playbook = root / "playbook"
            bindir = root / "bin"
            bindir.mkdir()
            payload = root / "callback.json"
            for name, body in {
                "systemctl": "exit 0",
                "sleep": "exit 0",
                "tailscale": 'case "$1" in up) exit "$TS_UP_RC";; ip) echo 100.101.102.103;; esac',
                "curl": 'while [ "$#" -gt 0 ]; do if [ "$1" = --data ]; then shift; printf "%s" "$1" > "$PAYLOAD"; fi; shift; done\nexit "$CALLBACK_RC"',
            }.items():
                binary = bindir / name
                binary.write_text("#!/bin/sh\n" + body + "\n")
                binary.chmod(0o755)
            script = (playbook / "bootstrap.sh").read_text()
            for old, new in (
                ("/etc/rack-uefi-tailscale.env", str(playbook / "tailscale.env")),
                ("/usr/local/sbin/rack-tailscale-bootstrap", str(playbook / "tailscale.sh")),
                ("/var/lib/rack", str(root / "state")),
            ):
                script = script.replace(old, new)
            (playbook / "tailscale.sh").chmod(0o755)
            runner = root / "run.sh"
            runner.write_text(script)
            env = {**os.environ, "PATH": f"{bindir}:{os.environ['PATH']}", "PAYLOAD": str(payload),
                   "RACK_TS_KEY_FILE": str(playbook / "tailscale-authkey"),
                   "RACK_K3S_CONFIG_PATH": str(root / "no-k3s"), "TS_UP_RC": "1", "CALLBACK_RC": "0"}
            marker = root / "state/uefi-ready"
            result = subprocess.run(["sh", str(runner)], env=env, capture_output=True, timeout=10)
            self.assertNotEqual(result.returncode, 0)
            self.assertFalse(marker.exists())
            self.assertFalse(payload.exists())
            self.assertTrue((playbook / "tailscale-authkey").exists())
            env.update(TS_UP_RC="0", CALLBACK_RC="22")
            result = subprocess.run(["sh", str(runner)], env=env, capture_output=True, timeout=10)
            self.assertNotEqual(result.returncode, 0)
            self.assertFalse(marker.exists())
            self.assertFalse((playbook / "tailscale-authkey").exists())
            env.update(TS_UP_RC="99", CALLBACK_RC="0")
            result = subprocess.run(["sh", str(runner)], env=env, capture_output=True, timeout=10)
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertTrue(marker.exists())
            self.assertEqual(json.loads(payload.read_text())["source_ip"], "100.101.102.103")

    def test_destination_is_exactly_one_internal_disk_and_never_installer(self):
        snapshot = self.snapshot()
        self.assertEqual(choose_disks(snapshot)["path"], "/dev/nvme0n1")
        for mutation in ("two-disks", "no-disk", "no-media", "mounted", "no-identity", "readonly", "usb"):
            test = copy.deepcopy(snapshot)
            disk = test["blockdevices"][1]
            if mutation == "two-disks":
                test["blockdevices"].append({**disk, "path": "/dev/sdb", "serial": "disk-two"})
            elif mutation == "no-disk":
                test["blockdevices"].pop()
            elif mutation == "no-media":
                test["blockdevices"].pop(0)
            elif mutation == "mounted":
                disk["children"][0]["mountpoints"] = ["/home"]
            elif mutation == "no-identity":
                disk["serial"] = ""
            elif mutation == "readonly":
                disk["ro"] = True
            else:
                disk["tran"] = "usb"
            with self.subTest(mutation=mutation), self.assertRaises(ValueError):
                choose_disks(test)

    def test_ubuntu_seed_has_no_interaction_and_disk_preflight_precedes_storage(self):
        form = self.form()
        validate(form)
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            seed(form, "ubuntu", root)
            config = yaml.safe_load((root / "nocloud/user-data").read_text())["autoinstall"]
            self.assertEqual(config["interactive-sections"], [])
            self.assertEqual(config["shutdown"], "poweroff")
            self.assertIn("installer_target.py ubuntu", config["early-commands"][0])
            self.assertEqual(config["storage"]["layout"]["match"]["serial"], "PLAYBOOK-NO-DISK-UNTIL-PREFLIGHT")
            self.assertFalse(config["ssh"]["allow-pw"])
            self.assertEqual(config["ssh"]["authorized-keys"], ["ssh-ed25519 dGVzdA=="])

    def test_nfs_client_option_in_both_installer_families(self):
        for family, package in (("ubuntu", "nfs-common"), ("rocky", "nfs-utils")):
            for enabled in (True, False):
                with self.subTest(family=family, enabled=enabled), tempfile.TemporaryDirectory() as tmp:
                    form = self.form(family)
                    if not enabled:
                        form["cloud_init_options"]["install_nfs_client"] = False
                    validate(form)
                    seed(form, family, Path(tmp))
                    if family == "ubuntu":
                        packages = yaml.safe_load((Path(tmp) / "nocloud/user-data").read_text())["autoinstall"]["packages"]
                    else:
                        packages = (Path(tmp) / "ks.cfg").read_text().split("%packages\n")[1].split("%end")[0].splitlines()
                    self.assertEqual(package in packages, enabled)
        form = self.form()
        form["cloud_init_options"]["install_nfs_client"] = "false"
        with self.assertRaises(ValueError):
            validate(form)

    def test_shared_options_reach_both_installer_formats(self):
        for family in ("ubuntu", "rocky"):
            with self.subTest(family=family), tempfile.TemporaryDirectory() as tmp:
                form = self.form(family)
                packages = {"packages" if family == "ubuntu" else "rhel_packages": ["git", "htop", "git"]}
                form["cloud_init_options"] = {
                    "username": "operator", "full_name": "Rack Operator", "shell": "/bin/sh",
                    "timezone": "America/Los_Angeles", "locale": "en_US.UTF-8",
                    "extra_ssh_keys": ["ssh-ed25519 YWJj operator"], **packages,
                    "runcmd": ["echo configured > /etc/rack-test"], "install_cli_tools": family == "ubuntu",
                }
                validate(form)
                cleaned = _sanitize_sd_prepare_payload(form)
                self.assertNotIn("config_errors", cleaned)
                seed(form, family, Path(tmp))
                encoded = base64.b64encode(b"#!/bin/sh\nset -eu\necho configured > /etc/rack-test\n").decode()
                if family == "ubuntu":
                    config = yaml.safe_load((Path(tmp) / "nocloud/user-data").read_text())["autoinstall"]
                    self.assertEqual(config["identity"]["username"], "operator")
                    self.assertEqual(config["timezone"], "America/Los_Angeles")
                    self.assertEqual(config["ssh"]["authorized-keys"], ["ssh-ed25519 dGVzdA==", "ssh-ed25519 YWJj operator"])
                    self.assertEqual(config["packages"].count("git"), 1)
                    self.assertIn("ripgrep", config["packages"])
                    late = str(config["late-commands"])
                    self.assertIn("usermod --shell /bin/sh --comment", late)
                    self.assertIn(encoded, late)
                else:
                    kickstart = (Path(tmp) / "ks.cfg").read_text()
                    self.assertIn("timezone America/Los_Angeles --utc", kickstart)
                    self.assertIn('sshkey --username=operator "ssh-ed25519 YWJj operator"', kickstart)
                    self.assertIn("\ngit\nhtop\n", kickstart)
                    self.assertIn("usermod --shell /bin/sh --comment 'Rack Operator' operator", kickstart)
                    self.assertIn(encoded, kickstart)

    def test_shared_options_reject_invalid_values(self):
        for options in ({"shell": "/tmp/shell"}, {"full_name": "bad\nname"},
                        {"extra_ssh_keys": ['ssh-ed25519 abc" --bad']},
                        {"packages": ["git\n%end"]}, {"runcmd": "echo hi"},
                        {"runcmd": ["echo hi\n%end"]}, {"tailscale_enable": True}):
            with self.subTest(options=options), self.assertRaises(ValueError):
                validate({**self.form(), "cloud_init_options": options})

    def test_package_managers_are_scoped_to_installer_family(self):
        with tempfile.TemporaryDirectory() as tmp:
            form = self.form()
            form["cloud_init_options"] = {"snap_packages": "firefox, code:classic"}
            validate(form)
            seed(form, "ubuntu", Path(tmp))
            config = yaml.safe_load((Path(tmp) / "nocloud/user-data").read_text())["autoinstall"]
            self.assertEqual(config["snaps"], [{"name": "firefox", "classic": False}, {"name": "code", "classic": True}])
        for family, options in (("ubuntu", {"rhel_packages": ["git"]}), ("rocky", {"packages": ["git"]}),
                                ("rocky", {"snap_packages": ["firefox"]}), ("ubuntu", {"snap_packages": ["code:devmode"]}),
                                ("ubuntu", {"snap_packages": ["firefox", "firefox:classic"]})):
            with self.subTest(family=family, options=options), self.assertRaises(ValueError):
                validate({**self.form(family), "cloud_init_options": options})

    def test_rocky_kickstart_runs_preflight_without_main_argument_bug(self):
        form = self.form("rocky")
        validate(form)
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            seed(form, "rocky", root)
            kickstart = (root / "ks.cfg").read_text()
            self.assertIn("%pre --interpreter=/usr/bin/python3 --erroronfail", kickstart)
            self.assertIn("%include /tmp/playbook-storage.ks", kickstart)
            pre = kickstart.split("%pre --interpreter=/usr/bin/python3 --erroronfail\n")[1].split("%end")[0]
            compile(pre, "kickstart-pre", "exec")
            self.assertNotIn("sys.argv[1]", pre)
            self.assertTrue(kickstart.endswith("poweroff\n"))
            self.assertNotIn("reboot", kickstart)

    def test_grub_preserves_boot_arguments_but_removes_media_check(self):
        source = 'set default="1"\nset timeout=60\nlinuxefi /images/pxeboot/vmlinuz inst.stage2=hd:LABEL=Rocky rd.live.check quiet\n'
        patched = patch_grub(source, "rocky")
        self.assertIn("inst.ks=cdrom:/ks.cfg", patched)
        self.assertIn("inst.stage2=hd:LABEL=Rocky", patched)
        self.assertNotIn("rd.live.check", patched)
        self.assertNotIn('set default="1"', patched)
        self.assertIn("set default=0", patched)
        self.assertIn("set timeout=3", patched)
        ubuntu = patch_grub(" linux /casper/vmlinuz quiet ---\n", "ubuntu")
        self.assertIn(r"autoinstall ds=nocloud\;s=/cdrom/nocloud/ ---", ubuntu)
        with self.assertRaises(ValueError):
            patch_grub("unexpected layout", "ubuntu")

    def test_installer_preflight_handles_wrapped_and_unwrapped_ubuntu_configs(self):
        from flash_helper import installer_target
        snapshot = self.snapshot()
        cases = (
            ("ID_SERIAL=Samsung_SSD_970_EVO_disk-one\nID_SERIAL_SHORT=disk-one\n", {"serial": "Samsung_SSD_970_EVO_disk-one"}),
            ("ID_SERIAL=Odd*Disk?[1]\n", {"serial": "Odd[*]Disk[?][[]1]"}),
            ("ID_SERIAL_SHORT=disk-one\n", {"path": "/dev/nvme0n1"}),
        )
        for udev, expected in cases:
            for wrapped in (True, False):
                document = {"storage": {"layout": {"name": "direct", "match": {"serial": "BLOCKED"}}}}
                if wrapped:
                    document = {"autoinstall": document}
                target = unittest.mock.Mock()
                target.read_text.return_value = yaml.safe_dump(document)

                def run(command, udev=udev, **kwargs):
                    if command[0] == "udevadm":
                        self.assertEqual(command[-1], "--name=/dev/nvme0n1")
                        return unittest.mock.Mock(stdout=f"DEVNAME=/dev/nvme0n1\n{udev}")
                    return unittest.mock.Mock(stdout="{}")

                with self.subTest(udev=udev, wrapped=wrapped), \
                     patch.object(installer_target, "choose_disks", return_value=snapshot["blockdevices"][1]), \
                     patch.object(installer_target.subprocess, "run", side_effect=run), \
                     patch.object(installer_target, "Path", return_value=target):
                    installer_target.main("ubuntu")
                    output = yaml.safe_load(target.write_text.call_args.args[0])
                    storage = output.get("autoinstall", output)["storage"]
                    self.assertEqual(storage["layout"]["match"], expected)

    @unittest.skipUnless(shutil.which("xorriso"), "xorriso is required for actual ISO remaster validation")
    def test_iso_remaster_preserves_efi_boot_catalog_and_embeds_seeds(self):
        from flash_helper.installer import build_iso
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            for family in ("ubuntu", "rocky"):
                media = root / family
                grub = media / ("boot/grub" if family == "ubuntu" else "EFI/BOOT")
                grub.mkdir(parents=True)
                (grub / "grub.cfg").write_text("set timeout=60\nlinux /vmlinuz quiet ---\n")
                if family == "ubuntu":
                    (grub / "loopback.cfg").write_text("linux /vmlinuz quiet ---\n")
                (media / "efi.img").write_bytes(b"\x00" * 1024 * 1024)
                source, output = root / (family + ".iso"), root / (family + "-out.iso")
                subprocess.run(["xorriso", "-as", "mkisofs", "-R", "-o", str(source),
                                "-e", "efi.img", "-no-emul-boot", str(media)],
                               check=True, capture_output=True)
                config = root / (family + "-seed")
                config.mkdir()
                form = self.form(family)
                validate(form)
                seed(form, family, config)
                build_iso(source, output, config, family)
                report = subprocess.run(["xorriso", "-indev", str(output), "-report_el_torito", "plain"],
                                        check=True, capture_output=True, text=True)
                self.assertIn("UEFI", report.stdout + report.stderr)
                extracted = root / (family + "-grub.cfg")
                subprocess.run(["xorriso", "-osirrox", "on", "-indev", str(output), "-extract",
                                "/boot/grub/grub.cfg" if family == "ubuntu" else "/EFI/BOOT/grub.cfg",
                                str(extracted)], check=True, capture_output=True)
                self.assertIn("autoinstall" if family == "ubuntu" else "inst.ks=cdrom:/ks.cfg", extracted.read_text())
                extracted_seed = root / (family + "-extracted-seed")
                subprocess.run(["xorriso", "-osirrox", "on", "-indev", str(output), "-extract",
                                "/nocloud/user-data" if family == "ubuntu" else "/ks.cfg",
                                str(extracted_seed)], check=True, capture_output=True)
                self.assertIn("autoinstall:" if family == "ubuntu" else "--erroronfail", extracted_seed.read_text())


if __name__ == "__main__":
    unittest.main()
