#!/bin/bash
set -uo pipefail

ENV_FILE="${RACK_NODE_ENV:-/etc/rack-node.env}"
KEY_FILE="${RACK_TS_KEY_FILE:-/etc/rack-tailscale-authkey}"
K3S_CONFIG="${RACK_K3S_CONFIG_PATH:-/etc/rancher/k3s/config.yaml}"

log() { echo "rack-tailscale: $*" >&2; }
fail() {
  log "$*"
  if [[ "${RACK_TS_REQUIRED:-false}" == "true" ]]; then exit 1; fi
  exit 0
}

# shellcheck disable=SC1090
. "$ENV_FILE" || fail "cannot read node configuration"

if ! command -v tailscale >/dev/null 2>&1; then
  installed=false
  installer="$(mktemp)" || fail "cannot create installer download"
  for attempt in 1 2 3 4 5; do
    if curl --fail --location --connect-timeout 15 --max-time 120 https://tailscale.com/install.sh -o "$installer" && sh "$installer"; then
      installed=true
      break
    fi
    log "install attempt ${attempt} failed"
    sleep 20
  done
  rm -f "$installer"
  [[ "$installed" == true ]] || fail "install failed; no Tailscale connection"
fi
systemctl enable --now tailscaled || fail "cannot start tailscaled"

if [[ -f "$KEY_FILE" ]]; then
  tr -d '[:space:]' < "$KEY_FILE" > "${KEY_FILE}.clean" && mv "${KEY_FILE}.clean" "$KEY_FILE" \
    || fail "cannot prepare auth key"
  chmod 0600 "$KEY_FILE" || fail "cannot protect auth key"
  up_args=("--auth-key=file:${KEY_FILE}" "--hostname=${CLOUD_INIT_TAILSCALE_HOSTNAME}")
  if [[ -n "${CLOUD_INIT_TAILSCALE_TAGS:-}" ]]; then up_args+=("--advertise-tags=${CLOUD_INIT_TAILSCALE_TAGS}"); fi
  if [[ "${CLOUD_INIT_TAILSCALE_SSH:-false}" == "true" ]]; then up_args+=(--ssh); fi
  if [[ "${CLOUD_INIT_TAILSCALE_REPORT_POSTURE:-false}" == "true" ]]; then up_args+=(--report-posture=true); fi
  if [[ -n "${CLOUD_INIT_TAILSCALE_ROUTES:-}" ]]; then up_args+=("--advertise-routes=${CLOUD_INIT_TAILSCALE_ROUTES}"); fi
  if [[ -n "${CLOUD_INIT_TAILSCALE_EXIT_NODE:-}" ]]; then up_args+=("--exit-node=${CLOUD_INIT_TAILSCALE_EXIT_NODE}"); fi
  joined=false
  for attempt in 1 2 3; do
    if tailscale up --timeout=60s "${up_args[@]}"; then
      joined=true
      break
    fi
    log "tailscale up failed (attempt ${attempt})"
    sleep 5
  done
  if [[ "$joined" != true ]]; then
    if [[ "${RACK_TS_REQUIRED:-false}" != "true" ]]; then rm -f "$KEY_FILE"; fi
    fail "could not join the tailnet"
  fi
  rm -f "$KEY_FILE" || fail "cannot remove consumed auth key"
fi

ts_ip=""
for _ in $(seq 1 30); do
  ts_ip="$(tailscale ip -4 2>/dev/null | head -n1)"
  if [[ -n "$ts_ip" ]]; then break; fi
  sleep 2
done
[[ -n "$ts_ip" ]] || fail "no Tailscale IPv4; cannot advertise the node"

if [[ -f "$K3S_CONFIG" ]]; then
  sed -i -E '/^(node-ip|advertise-address|flannel-iface)[[:space:]]*:/d' "$K3S_CONFIG" || fail "cannot update K3s configuration"
  if [[ -n "$(tail -c1 "$K3S_CONFIG")" ]]; then echo >> "$K3S_CONFIG"; fi
  printf 'node-ip: %s\n' "$ts_ip" >> "$K3S_CONFIG"
  printf 'flannel-iface: tailscale0\n' >> "$K3S_CONFIG"
  if [[ "${RACK_K3S_MODE:-}" == "server" ]]; then printf 'advertise-address: %s\n' "$ts_ip" >> "$K3S_CONFIG"; fi
  log "set K3s node-ip to ${ts_ip}"
fi
