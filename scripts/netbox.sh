#!/usr/bin/env bash
# Optional NetBox stack helper. See docs/netbox.md.
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
# Where .env and .local/ live; set it when the Compose files come from another checkout.
PROJECT_DIR="$(cd "${PLAYBOOK_PROJECT_DIR:-$ROOT}" && pwd)"
DIR="$PROJECT_DIR/.local/netbox"

compose() { docker compose --project-directory "$PROJECT_DIR" "$@"; }

usage() {
  cat <<'EOF'
Usage: scripts/netbox.sh init
       scripts/netbox.sh bootstrap [--write]
       scripts/netbox.sh import-nodes --owner USER [--dry-run] [--site NAME] [--rack-width INCHES]
       scripts/netbox.sh operator-bootstrap --owner USER
       scripts/netbox.sh label-templates --owner USER
init       Create local NetBox secrets under .local/netbox/ (existing files are kept).
bootstrap  Create or update the "playbook" NetBox service account and its object
           permission and issue a fresh API token into .local/netbox/portal/api-token,
           which the portal reads on its next lookup.
           Read-only by default; --write also grants add/change on inventory objects.
import-nodes
           Export Node Ops inventory, clean it (decisions are printed; the result is kept
           in .local/netbox/nodes.json), and import it as NetBox user USER, who also
           becomes the objects' Owner. Only creates missing objects and fills empty fields.
operator-bootstrap
           Prepare NetBox for the experimental NetBox Operator (tenant, restoration custom
           field, "netbox-operator" account limited to that tenant's IPAM objects) and write
           a fresh v2 token straight into the netbox-operator-auth Kubernetes Secret.
           Setup changes are logged as USER, who owns the tenant and field; existing values win.
           Revoke previous tokens in NetBox after verifying reconciliation.
           Set NETBOX_OPERATOR_TENANT (default Kubernetes) or NETBOX_OPERATOR_NAMESPACE.
label-templates
           Add Playbook's NetBox Labels templates (50 x 25 mm asset label, Niimbot D110
           40 x 12 mm) as USER. Templates that already exist are left unchanged.

Secrets live in $PLAYBOOK_PROJECT_DIR/.local/netbox (default: this checkout). Run bootstrap
with the same COMPOSE_FILE that runs the stack; use absolute paths when the files come
from more than one checkout.
EOF
}

secret() { od -An -N"$1" -tx1 /dev/urandom | tr -d ' \n'; }

write_new() {
  local path="$1"
  shift
  if [[ -e "$path" ]]; then
    echo "Keeping existing $path"
    return
  fi
  printf '%s\n' "$@" >"$path"
  echo "Created $path"
}

init() {
  umask 077
  mkdir -p "$DIR"
  local db redis
  # Reuse the passwords already given to PostgreSQL and Valkey so their volumes keep working.
  if [[ -e "$DIR/postgres.env" ]]; then
    db="$(sed -n 's/^POSTGRES_PASSWORD=//p' "$DIR/postgres.env")"
  else
    db="$(secret 24)"
  fi
  if [[ -e "$DIR/valkey.env" ]]; then
    redis="$(sed -n 's/^REDIS_PASSWORD=//p' "$DIR/valkey.env")"
  else
    redis="$(secret 24)"
  fi
  [[ -n "$db" && -n "$redis" ]] || { echo "Existing postgres.env or valkey.env lacks its password." >&2; exit 1; }
  write_new "$DIR/postgres.env" "POSTGRES_PASSWORD=$db"
  write_new "$DIR/valkey.env" "REDIS_PASSWORD=$redis"
  write_new "$DIR/netbox.env" \
    "SECRET_KEY=$(secret 32)" \
    "API_TOKEN_PEPPER_1=$(secret 32)" \
    "DB_PASSWORD=$db" \
    "REDIS_PASSWORD=$redis"
  # The portal bind-mounts this directory, so it must exist before the stack starts.
  mkdir -p "$DIR/portal"
  [[ -e "$DIR/portal/api-token" ]] || : >"$DIR/portal/api-token"
}

bootstrap() {
  local access=read
  case "${1:-}" in
    "") ;;
    --write) access=write ;;
    *) usage >&2; exit 2 ;;
  esac
  umask 077
  mkdir -p "$DIR"
  local token
  token="$(compose exec -T -e PLAYBOOK_ACCESS="$access" netbox \
    /opt/netbox/venv/bin/python /opt/netbox/netbox/manage.py shell \
    <"$ROOT/scripts/netbox_bootstrap.py" | sed -n 's/^PLAYBOOK_TOKEN=//p' | tail -n 1)"
  [[ -n "$token" ]] || { echo "NetBox did not return a token; see the output above." >&2; exit 1; }
  mkdir -p "$DIR/portal"
  # Rewrite in place: Docker Desktop does not pass a renamed-over file through a bind mount.
  printf '%s\n' "$token" >"$DIR/portal/api-token"
  echo "Wrote $DIR/portal/api-token ($access access)."
  if [[ -n "$(compose ps --status running -q callback-site)" ]]; then
    local seen
    seen="$(compose exec -T callback-site cat /run/netbox/api-token 2>/dev/null || true)"
    if [[ "$seen" == "$token" ]]; then
      echo "The running portal already sees the new token."
    else
      echo "The running portal does not see the new token; recreating it."
      compose up -d --no-build --no-deps --force-recreate callback-site
    fi
  fi
}

import_nodes() {
  local owner="" dry=0 site="" width=""
  while [[ $# -gt 0 ]]; do
    case "$1" in
      --owner) owner="${2:-}"; shift 2 ;;
      --dry-run) dry=1; shift ;;
      --site) site="${2:-}"; shift 2 ;;
      --rack-width) width="${2:-}"; shift 2 ;;
      *) usage >&2; exit 2 ;;
    esac
  done
  [[ -n "$owner" ]] || { echo "import-nodes needs --owner <NetBox username>." >&2; exit 2; }
  umask 077
  mkdir -p "$DIR"
  compose exec -T -e NETBOX_PI_PORT_PROFILES_JSON="$(cat "$ROOT/scripts/netbox_pi_ports.json")" \
    callback-site python - <"$ROOT/scripts/netbox_export_nodes.py" \
    | python3 "$ROOT/scripts/netbox_clean_nodes.py" >"$DIR/nodes.json.tmp"
  mv "$DIR/nodes.json.tmp" "$DIR/nodes.json"
  echo "Cleaned inventory: $DIR/nodes.json"
  local output
  if ! output="$(compose exec -T -e NODES_JSON="$(cat "$DIR/nodes.json")" -e NETBOX_OWNER="$owner" \
      -e DRY_RUN="$dry" -e NETBOX_SITE="$site" -e NETBOX_RACK_WIDTH="$width" netbox \
      /opt/netbox/venv/bin/python /opt/netbox/netbox/manage.py shell \
      <"$ROOT/scripts/netbox_import_nodes.py" 2>&1)" || ! grep '^IMPORT' <<<"$output"; then
    echo "$output" >&2
    exit 1
  fi
}

operator_bootstrap() {
  local owner=""
  while [[ $# -gt 0 ]]; do
    case "$1" in
      --owner) owner="${2:-}"; shift 2 ;;
      *) usage >&2; exit 2 ;;
    esac
  done
  [[ -n "$owner" ]] || { echo "operator-bootstrap needs --owner <NetBox username>." >&2; exit 2; }
  local ns="${NETBOX_OPERATOR_NAMESPACE:-netbox-operator}" output token
  local namespace deployment
  namespace="$(kubectl get namespace "$ns" --ignore-not-found -o name)"
  [[ -n "$namespace" ]] || kubectl create namespace "$ns"
  deployment="$(kubectl -n "$ns" get deployment netbox-operator --ignore-not-found -o name)"
  output="$(compose exec -T -e NETBOX_OPERATOR_TENANT="${NETBOX_OPERATOR_TENANT:-}" -e NETBOX_OWNER="$owner" netbox \
    /opt/netbox/venv/bin/python /opt/netbox/netbox/manage.py shell \
    <"$ROOT/scripts/netbox_operator_bootstrap.py")"
  token="$(sed -n 's/^OPERATOR_TOKEN=//p' <<<"$output" | tail -n 1)"
  [[ -n "$token" ]] || { echo "NetBox did not return a token." >&2; exit 1; }
  sed -n -e 's/^OPERATOR_TENANT=/NetBox tenant: /p' \
    -e 's/^OPERATOR_OWNER=/Changes logged as and owned by: /p' \
    -e 's/^OPERATOR_TOKEN_ID=/New NetBox token ID (revoke if delivery fails): /p' \
    -e 's/^OPERATOR_PREVIOUS=/After verifying reconciliation, revoke previous NetBox token IDs: /p' <<<"$output"
  kubectl -n "$ns" create secret generic netbox-operator-auth \
    --from-file=api_token=<(printf '%s' "$token") --dry-run=client -o yaml | kubectl apply --server-side -f -
  # A Secret first created by client-side apply keeps a copy of its data in this
  # annotation, which server-side apply keeps current and `kubectl describe` prints.
  kubectl -n "$ns" annotate secret netbox-operator-auth kubectl.kubernetes.io/last-applied-configuration- >/dev/null
  if [[ -n "$deployment" ]]; then
    kubectl -n "$ns" rollout restart "$deployment"
    kubectl -n "$ns" rollout status "$deployment" --timeout=3m
  fi
}

label_templates() {
  local owner=""
  while [[ $# -gt 0 ]]; do
    case "$1" in
      --owner) owner="${2:-}"; shift 2 ;;
      *) usage >&2; exit 2 ;;
    esac
  done
  [[ -n "$owner" ]] || { echo "label-templates needs --owner <NetBox username>." >&2; exit 2; }
  local output
  output="$(compose exec -T -e NETBOX_OWNER="$owner" netbox \
    /opt/netbox/venv/bin/python /opt/netbox/netbox/manage.py shell \
    <"$ROOT/scripts/netbox_label_templates.py")"
  sed -n -e 's/^LABEL_TEMPLATE=//p' -e 's/^LABEL_TEMPLATE_OWNER=/Changes logged as: /p' <<<"$output"
}

case "${1:-}" in
  init) init ;;
  operator-bootstrap) shift; operator_bootstrap "$@" ;;
  label-templates) shift; label_templates "$@" ;;
  import-nodes) shift; import_nodes "$@" ;;
  bootstrap) shift; bootstrap "$@" ;;
  *) usage; [[ "${1:-}" == -h || "${1:-}" == --help ]] || exit 2 ;;
esac
