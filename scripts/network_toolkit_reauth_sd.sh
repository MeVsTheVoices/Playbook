#!/usr/bin/env bash
set -euo pipefail

DEVICE="${1:-/dev/sdd2}"
EXPECTED_HOST=jd-network-toolkit-delta
UNIT=rack-toolkit-tailscale-reauth.service
KEY=/var/lib/tailscale/reauth.key

[[ $EUID -eq 0 ]] || { echo "Run with sudo." >&2; exit 1; }
[[ -b "$DEVICE" ]] || { echo "Block device not found: $DEVICE" >&2; exit 1; }
if findmnt -rn -S "$DEVICE" >/dev/null; then
    echo "$DEVICE is mounted; unmount it first." >&2
    exit 1
fi

mnt=$(mktemp -d /tmp/delta-reauth.XXXXXX)
key_tmp=
cleanup() {
    if mountpoint -q "$mnt"; then
        if [[ -n "$key_tmp" ]]; then
            rm -f -- "$key_tmp"
        fi
        umount "$mnt"
    fi
    rmdir "$mnt"
}
trap cleanup EXIT
mount -t ext4 -o ro,noload,nodev,nosuid,noexec "$DEVICE" "$mnt"

host=$(cat "$mnt/etc/hostname")
[[ "$host" == "$EXPECTED_HOST" ]] || {
    echo "Card hostname is '$host', expected '$EXPECTED_HOST'; nothing written." >&2
    exit 1
}
[[ -d "$mnt/var/lib/tailscale" ]] || {
    echo "No /var/lib/tailscale on card; nothing written." >&2
    exit 1
}

if ! IFS= read -rsp "New non-ephemeral tag:network-toolkit auth key (hidden): " authkey; then
    printf '\nNo auth key read; nothing written.\n' >&2
    exit 1
fi
printf '\n' >&2
[[ "$authkey" =~ ^tskey-auth-[A-Za-z0-9_-]+$ ]] || {
    echo "That doesn't look like a tskey-auth-... key; nothing written." >&2
    exit 1
}

umount "$mnt"
e2fsck -fp "$DEVICE" || [[ $? -le 1 ]]
mount -t ext4 -o rw,nodev,nosuid,noexec "$DEVICE" "$mnt"

install -d "$mnt/etc/systemd/system"
cat > "$mnt/etc/systemd/system/$UNIT" <<EOF
[Unit]
Description=One-time Tailscale re-authentication for the Network Toolkit
Wants=network-online.target
After=network-online.target tailscaled.service
Requires=tailscaled.service
ConditionPathExists=$KEY

[Service]
Type=oneshot
ExecStart=/usr/bin/tailscale up --timeout=90s --force-reauth --auth-key=file:$KEY --hostname=network-toolkit-delta --advertise-tags=tag:network-toolkit --ssh --report-posture=true
ExecStartPost=/bin/rm -f $KEY
ExecStartPost=/bin/systemctl restart --no-block rack-toolkit-funnel.service
Restart=on-failure
RestartSec=30

[Install]
WantedBy=multi-user.target
EOF
chmod 0644 "$mnt/etc/systemd/system/$UNIT"
install -d "$mnt/etc/systemd/system/multi-user.target.wants"
ln -sfn "/etc/systemd/system/$UNIT" "$mnt/etc/systemd/system/multi-user.target.wants/$UNIT"

key_tmp=$(umask 077; mktemp "$mnt$KEY.XXXXXX")
printf '%s\n' "$authkey" > "$key_tmp"
unset authkey
mv -fT -- "$key_tmp" "$mnt$KEY"
key_tmp=
umount "$mnt"

echo "Staged re-authentication for the next boot. The key is mode 0600 and deleted after a successful join."
