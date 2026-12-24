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

init       Create local NetBox secrets under .local/netbox/ (existing files are kept).
bootstrap  Create or update the "playbook" NetBox service account and its object
           permission and issue a fresh API token into .local/netbox/portal/api-token,
           which the portal reads on its next lookup.
           Read-only by default; --write also grants add/change on inventory objects.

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

case "${1:-}" in
  init) init ;;
  bootstrap) shift; bootstrap "$@" ;;
  *) usage; [[ "${1:-}" == -h || "${1:-}" == --help ]] || exit 2 ;;
esac
