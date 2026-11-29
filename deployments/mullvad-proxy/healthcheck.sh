#!/bin/sh
set -eu

mode=${1:?health check mode required}
route=$(ip -4 route get 1.1.1.1)
printf '%s\n' "$route" | grep -Eq '(^|[[:space:]])dev tailscale0([[:space:]]|$)'
tailscale status --json | grep -A 6 '"ExitNodeStatus"[[:space:]]*:[[:space:]]*{' | grep -Eq '"Online"[[:space:]]*:[[:space:]]*true'

case "$mode" in
  route) exit 0 ;;
  proxy)
    credentials=${2:?credential directory required}
    auth=$(printf '%s:%s' "$(cat "$credentials/username")" "$(cat "$credentials/password")" | base64 | tr -d '\n')
    printf 'CONNECT am.i.mullvad.net:443 HTTP/1.1\r\nHost: am.i.mullvad.net:443\r\nProxy-Authorization: Basic %s\r\n\r\n' "$auth" |
      timeout 8 nc -w 7 127.0.0.1 3128 |
      grep -Eq '^HTTP/1\.[01] 200([[:space:]]|$)'
    ;;
  *) echo "Unknown health check mode" >&2; exit 1 ;;
esac
