"""Build UEFI autoinstall/Kickstart media and write it through the bounded helper."""

from __future__ import annotations

import base64
import fcntl
import hashlib
import json
import os
from pathlib import Path
import re
import shlex
import subprocess
import tempfile
from typing import Any

import yaml

from flash_helper.devices import verify
from services.image_download import download
from services.installer_config import SSH_KEY, validate
from services.sd_prepare import JOBS, JOBS_LOCK
from services.storage import IMAGE_CACHE_DIR
from desktop_options import packages as desktop_packages, setup_script as desktop_setup_script
from package_options import snap_specs

BOOTSTRAP_UNIT = """[Unit]
Description=Playbook installed-node bootstrap and callback
Wants=network-online.target
After=network-online.target
ConditionPathExists=!/var/lib/rack/uefi-ready
StartLimitIntervalSec=0

[Service]
Type=oneshot
ExecStart=/usr/local/sbin/rack-uefi-bootstrap
Restart=on-failure
RestartSec=30
TimeoutStartSec=30min
RemainAfterExit=yes

[Install]
WantedBy=multi-user.target
"""


def callback_script(form: dict[str, Any], installer_family: str) -> str:
    event = json.dumps({"hostname": form["hostname"], "profile": form["profile"],
                        "status": "ready", "workflow": "uefi-installer",
                        "installer_family": installer_family})
    payload = shlex.quote(event)
    prefix = ""
    if form["cloud_init_options"].get("tailscale_enable"):
        prefix = (
            'node_ip="$(tailscale ip -4)"\n'
            "payload=\"$(python3 -c "
            + shlex.quote('import json,sys; p=json.loads(sys.argv[1]); p["source_ip"]=sys.argv[2]; print(json.dumps(p))')
            + f' {shlex.quote(event)} "$node_ip")"\n'
        )
        payload = '"$payload"'
    return (
        "#!/bin/sh\nset -eu\n" + prefix +
        f"curl --fail --retry 8 --retry-delay 15 --connect-timeout 15 --max-time 120 "
        f"-H 'Content-Type: application/json' --data {payload} {shlex.quote(form['callback_url'])}\n"
    )


def seed(form: dict[str, Any], family: str, root: Path) -> None:
    entry = validate(form)
    options = form["cloud_init_options"]
    user = options["username"]
    keys = form["ssh_public_key"].strip().splitlines() + options["extra_ssh_keys"]
    if not keys or any(not SSH_KEY.fullmatch(key) or any(ord(c) < 32 or ord(c) == 127 for c in key) for key in keys):
        raise ValueError("Invalid or unsupported SSH public key.")
    packages = list(dict.fromkeys(
        ["curl"] + (["nfs-common" if family == "ubuntu" else "nfs-utils"] if options["install_nfs_client"] else [])
        + (["tmux", "ripgrep", "fd-find", "fzf", "jq", "unzip", "bash-completion"]
           if options["install_cli_tools"] else [])
        + options["packages"]
        + options["rhel_packages"]
        + desktop_packages(options)
        + (["python3"] if options["tailscale_enable"] else [])
    ))
    password_hash = "!"
    if options["password"]:
        password_hash = subprocess.run(
            ["openssl", "passwd", "-6", "-stdin"], input=options["password"] + "\n",
            capture_output=True, text=True, check=True,
        ).stdout.strip()
        if not re.fullmatch(r"\$6\$[./A-Za-z0-9]+\$[./A-Za-z0-9]+", password_hash):
            raise ValueError("Failed to generate a valid local password hash.")
    usermod = ["usermod", "--shell", options["shell"]]
    if options["full_name"]:
        usermod.extend(["--comment", options["full_name"]])
    usermod.append(user)
    usermod_command = shlex.join(usermod)
    commands = ""
    if options["runcmd"]:
        script = "#!/bin/sh\nset -eu\n" + "\n".join(options["runcmd"]) + "\n"
        encoded = base64.b64encode(script.encode()).decode("ascii")
        commands = f"printf '%s' {shlex.quote(encoded)} | base64 -d | sh -e"
    selector = (Path(__file__).with_name("installer_target.py")).read_text()
    playbook = root / "playbook"
    playbook.mkdir()
    (playbook / "installer_target.py").write_text(selector)
    (playbook / "bootstrap.service").write_text(BOOTSTRAP_UNIT)
    bootstrap = "#!/bin/sh\nset -eu\n"
    payload_files = [
        ("bootstrap.sh", "/usr/local/sbin/rack-uefi-bootstrap", "0755"),
        ("bootstrap.service", "/etc/systemd/system/rack-uefi-bootstrap.service", "0644"),
    ]
    if options["tailscale_enable"]:
        scripts = Path(__file__).resolve().parents[1] / "scripts/lib"
        (playbook / "tailscale.sh").write_text((scripts / "tailscale_bootstrap.sh").read_text())
        env = {
            "CLOUD_INIT_TAILSCALE_HOSTNAME": options["tailscale_hostname"],
            "CLOUD_INIT_TAILSCALE_TAGS": ",".join(options["tailscale_advertise_tags"]),
            "CLOUD_INIT_TAILSCALE_SSH": str(options["tailscale_ssh"]).lower(),
            "CLOUD_INIT_TAILSCALE_REPORT_POSTURE": str(options["tailscale_report_posture"]).lower(),
        }
        (playbook / "tailscale.env").write_text("".join(f"{key}={shlex.quote(value)}\n" for key, value in env.items()))
        key_file = playbook / "tailscale-authkey"
        key_file.write_text(options["tailscale_auth_key"] + "\n")
        key_file.chmod(0o600)
        payload_files.extend([
            ("tailscale.sh", "/usr/local/sbin/rack-tailscale-bootstrap", "0755"),
            ("tailscale.env", "/etc/rack-uefi-tailscale.env", "0600"),
            ("tailscale-authkey", "/etc/rack-tailscale-authkey", "0600"),
        ])
        bootstrap += "RACK_NODE_ENV=/etc/rack-uefi-tailscale.env RACK_TS_REQUIRED=true /usr/local/sbin/rack-tailscale-bootstrap\n"
    bootstrap += callback_script(form, family) + "\ninstall -d -m 0755 /var/lib/rack\ntouch /var/lib/rack/uefi-ready\n"
    (playbook / "bootstrap.sh").write_text(bootstrap)
    desktop_script = desktop_setup_script(options)
    desktop_command = ""
    if desktop_script:
        encoded = base64.b64encode(desktop_script.encode()).decode("ascii")
        desktop_command = f"printf '%s' {encoded} | base64 -d | sh -e"
    if family == "ubuntu":
        config = {"autoinstall": {
            "version": 1, "interactive-sections": [], "refresh-installer": {"update": False},
            "locale": options["locale"], "timezone": options["timezone"],
            "keyboard": {"layout": "us"},
            "identity": {"hostname": form["hostname"], "username": user, "password": password_hash},
            "ssh": {"install-server": True, "allow-pw": False,
                    "authorized-keys": keys},
            "storage": {"layout": {"name": "direct", "match": {"serial": "PLAYBOOK-NO-DISK-UNTIL-PREFLIGHT"}}},
            "early-commands": ["python3 /cdrom/playbook/installer_target.py ubuntu"],
            "packages": packages,
            **({"snaps": snap_specs(options["snap_packages"])} if options["snap_packages"] else {}),
            "late-commands": [
                ["curtin", "in-target", "--", "sh", "-c",
                 f"printf '%s\\n' {shlex.quote(user + ' ALL=(ALL) NOPASSWD:ALL')} > /etc/sudoers.d/90-playbook; "
                 "chmod 440 /etc/sudoers.d/90-playbook"],
                ["curtin", "in-target", "--", "sh", "-c", usermod_command],
                *([["curtin", "in-target", "--", "sh", "-c", desktop_command]] if desktop_command else []),
                *([["curtin", "in-target", "--", "sh", "-c", commands]] if commands else []),
                *[["install", "-D", "-m", mode, "/cdrom/playbook/" + source, "/target" + target]
                  for source, target, mode in payload_files],
                ["curtin", "in-target", "--", "systemctl", "enable", "rack-uefi-bootstrap.service"],
            ],
            "shutdown": "poweroff",
        }}
        directory = root / "nocloud"
        directory.mkdir()
        (directory / "user-data").write_text("#cloud-config\n" + yaml.safe_dump(config, sort_keys=False))
        (directory / "meta-data").write_text(f"instance-id: playbook-{form['hostname']}\n")
    else:
        key_lines = []
        for key in keys:
            key_lines.append(f'sshkey --username={user} "{key}"')
        major = str(entry["release"]).split(".")[0]
        if major not in {"9", "10"}:
            raise ValueError("Unsupported Rocky installer release.")
        password_option = f"--iscrypted --password={password_hash}" if options["password"] else "--lock"
        copies = "".join(
            f"install -D -m {mode} /run/install/repo/playbook/{source} /mnt/sysroot{target}\n"
            for source, target, mode in payload_files
        )
        (root / "ks.cfg").write_text(
            "#version=RHEL9\n"
            "text\ncdrom\nfirstboot --disable\n"
            f"lang {options['locale']}\nkeyboard us\ntimezone {options['timezone']} --utc\n"
            f"network --bootproto=dhcp --device=link --activate --hostname={form['hostname']}\n"
            "rootpw --lock\n"
            f"user --name={user} --groups=wheel {password_option}\n"
            + "\n".join(key_lines) + "\n"
            "firewall --enabled --service=ssh\nselinux --enforcing\n"
            "services --enabled=sshd\n"
            "%pre --interpreter=/usr/bin/python3 --erroronfail\n"
            + selector.split('if __name__ == "__main__":', 1)[0] + "\nmain('rocky')\n%end\n"
            "%include /tmp/playbook-storage.ks\n"
            f"repo --name=playbook-baseos --baseurl=https://download.rockylinux.org/pub/rocky/{major}/BaseOS/x86_64/os/\n"
            f"repo --name=playbook-appstream --baseurl=https://download.rockylinux.org/pub/rocky/{major}/AppStream/x86_64/os/\n"
            "%packages\n@^minimal-environment\nopenssh-server\nsudo\n"
            + "\n".join(packages) + "\n%end\n"
            "%post --erroronfail\nset -eu\n"
            f"printf '%s\\n' {shlex.quote(user + ' ALL=(ALL) NOPASSWD:ALL')} > /etc/sudoers.d/90-playbook\n"
            "chmod 440 /etc/sudoers.d/90-playbook\n"
            "printf 'PasswordAuthentication no\\nPermitRootLogin no\\n' > /etc/ssh/sshd_config.d/90-playbook.conf\n"
            + usermod_command + "\n"
            + (commands + "\n" if commands else "")
            + "%end\n"
            "%post --nochroot --erroronfail\nset -eu\n" + copies
            + "chroot /mnt/sysroot systemctl enable rack-uefi-bootstrap.service\n%end\npoweroff\n"
        )


def patch_grub(text: str, family: str) -> str:
    lines = []
    count = 0
    for line in text.splitlines():
        if re.match(r"\s*linux(?:efi)?\s", line):
            line = re.sub(r"\b(?:rd.live.check|mediacheck)\b", "", line)
            args = r" autoinstall ds=nocloud\;s=/cdrom/nocloud/" if family == "ubuntu" else " inst.ks=cdrom:/ks.cfg"
            line = line.replace(" ---", args + " ---") if " ---" in line else line + args
            count += 1
        if re.match(r"\s*set timeout=", line):
            line = "set timeout=3"
        if re.match(r"\s*set default=", line):
            line = "set default=0"
        lines.append(line)
    if not count:
        raise ValueError("Installer GRUB configuration has no supported kernel entry.")
    return "set default=0\nset timeout=3\n" + "\n".join(lines) + "\n"


def build_iso(source: Path, output: Path, root: Path, family: str) -> None:
    grub_paths = ("/boot/grub/grub.cfg", "/boot/grub/loopback.cfg") if family == "ubuntu" else ("/EFI/BOOT/grub.cfg",)
    maps = []
    for index, iso_path in enumerate(grub_paths):
        extracted = root.parent / f"grub-{index}.cfg"
        subprocess.run(["xorriso", "-osirrox", "on", "-indev", str(source), "-extract", iso_path, str(extracted)],
                       check=True, capture_output=True, text=True)
        extracted.chmod(0o600)
        extracted.write_text(patch_grub(extracted.read_text(), family))
        maps.extend(["-map", str(extracted), iso_path])
    for child in root.iterdir():
        maps.extend(["-map", str(child), "/" + child.name])
    subprocess.run(["xorriso", "-indev", str(source), "-outdev", str(output),
                    "-overwrite", "on", *maps, "-boot_image", "any", "replay",
                    "-commit", "-end"], check=True, capture_output=True, text=True)


def run(job_id: str, form: dict[str, Any]) -> None:
    entry = validate(form)
    def log(message: str) -> None:
        with JOBS_LOCK:
            JOBS[job_id]["stdout"] = (JOBS[job_id].get("stdout", "") + message + "\n")[-50000:]
    with JOBS_LOCK:
        JOBS[job_id].update(status="running")
    IMAGE_CACHE_DIR.mkdir(parents=True, exist_ok=True)
    image = IMAGE_CACHE_DIR / (hashlib.sha256(entry["image_url"].encode()).hexdigest() + ".iso")
    with Path(str(image) + ".lock").open("a") as cache_lock:
        fcntl.flock(cache_lock, fcntl.LOCK_EX)
        if image.exists():
            log("Checking cached installer ISO checksum.")
            with image.open("rb") as source:
                checksum = hashlib.file_digest(source, "sha256").hexdigest()
            if checksum != entry["image_sha256"]:
                raise ValueError("Cached installer checksum mismatch; remove the invalid cache through maintenance.")
        else:
            log("Downloading checksum-pinned installer ISO.")
            fd, name = tempfile.mkstemp(dir=IMAGE_CACHE_DIR, suffix=".part")
            os.close(fd)
            partial = Path(name)
            try:
                checksum = download(entry["image_url"], partial)
                if checksum != entry["image_sha256"]:
                    raise ValueError("Installer download checksum mismatch.")
                partial.replace(image)
                Path(str(image) + ".sha256").write_text(checksum + "\n")
            finally:
                partial.unlink(missing_ok=True)
        with tempfile.TemporaryDirectory(prefix="uefi-", dir=os.environ.get("FLASH_WORK_DIR")) as tmp:
            workspace = Path(tmp)
            config = workspace / "seed"
            config.mkdir()
            seed(form, entry["installer_family"], config)
            output = workspace / "installer.iso"
            log("Embedding authorized unattended installer and preserving UEFI boot images.")
            build_iso(image, output, config, entry["installer_family"])
            verify(form["device"], form["device_identity"])
            log("Writing and verifying unattended USB. Booting it authorizes erasing the sole eligible internal disk.")
            script = Path(__file__).resolve().parents[1] / "scripts/lib/flash.sh"
            # Share the existing lock, capacity, system-disk, unmount and descriptor-bound write checks.
            command = (
                'set -euo pipefail; DEVICE="$1"; IMG_TO_WRITE="$2"; SCRIPT_DIR="$3"; TMP_DIR="$4"; '
                'AUTO_CONFIRM=true; FLASH_MEDIA_ONLY=true; exec 8<"$DEVICE"; flock -n 8; '
                'source "$SCRIPT_DIR/lib/flash.sh"'
            )
            result = subprocess.run(["bash", "-c", command, "uefi", form["device"], str(output),
                                     str(script.parent.parent), tmp],
                                    env={**os.environ, "FLASH_EXPECTED_IDENTITY": form["device_identity"]},
                                    capture_output=True, text=True)
            log(result.stdout)
            if result.returncode:
                raise RuntimeError("Installer USB write/verification failed: " + result.stderr[-4000:])
            log("Verified unattended USB is ready. Remove it after the installer powers off.")
    with JOBS_LOCK:
        JOBS[job_id].update(status="completed", exit_code=0)
