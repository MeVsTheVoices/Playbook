#!/bin/bash
set -euo pipefail

repo=MeVsTheVoices/servarr-deployment
namespace=servarr
runner=deployment/servarr-actions-runner
path=/tmp/servarr-qbittorrent-bootstrap
directory="$(cd "$(dirname "$0")" && pwd)"
expected="$(python3 -c 'import hashlib,sys; print(hashlib.sha256(open(sys.argv[1], "rb").read()).hexdigest())' "$directory/setup_qbittorrent.py")"
actual="$(kubectl -n "$namespace" exec "$runner" -- sha256sum /opt/servarr/setup_qbittorrent.py | cut -d ' ' -f 1)"
if [ "$expected" != "$actual" ]; then
  echo "Runner setup script differs from the local deployment; run runner/bootstrap.sh first." >&2
  exit 1
fi

if ! kubectl -n "$namespace" exec "$runner" -- sh -ec \
  'umask 077; set -C; : > /tmp/servarr-qbittorrent-bootstrap'; then
  echo "Could not create the qBittorrent bootstrap file; inspect the runner before proceeding." >&2
  exit 1
fi
trap 'kubectl -n "$namespace" exec "$runner" -- rm -f "$path"' EXIT

kubectl -n "$namespace" logs deployment/servarr-qbittorrent -c servarr --tail=300 |
  python3 -c '
import sys
lines = [line for line in sys.stdin if "temporary" in line.lower() and "password" in line.lower()]
if len(lines) > 1:
    raise SystemExit("Multiple temporary password entries; inspect the qBittorrent logs.")
if lines:
    if ":" not in lines[0]:
        raise SystemExit("Unexpected temporary password format.")
    password = lines[0].rsplit(":", 1)[1].strip()
    if not password or len(password) >= 256:
        raise SystemExit("Invalid temporary password format.")
    sys.stdout.write(password)
' | kubectl -n "$namespace" exec -i "$runner" -- sh -ec \
  'cat > /tmp/servarr-qbittorrent-bootstrap'

url="$(gh workflow run qbittorrent-setup.yml -R "$repo" --ref main)"
echo "$url"
gh run watch "${url##*/}" -R "$repo" --exit-status --interval 5
