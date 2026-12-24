#!/usr/bin/env bash
# Optional NetBox stack helper. See docs/netbox.md.
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
DIR="$ROOT/.local/netbox"

usage() {
  cat <<'EOF'
Usage: scripts/netbox.sh init
       scripts/netbox.sh bootstrap [--write]

init       Create local NetBox secrets under .local/netbox/ (existing files are kept).
bootstrap  Create or update the "playbook" NetBox service account and its object
           permission, issue a fresh API token into .local/netbox/playbook.env,
           and recreate the portal (if running) so it picks the token up.
           Read-only by default; --write also grants add/change on inventory objects.

Run bootstrap with the same COMPOSE_FILE (or -f flags via COMPOSE_FILE) that runs the stack.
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
}

bootstrap() {
  local access=read
  case "${1:-}" in
    "") ;;
    --write) access=write ;;
    *) usage >&2; exit 2 ;;
  esac
  cd "$ROOT"
  umask 077
  mkdir -p "$DIR"
  local token
  token="$(docker compose exec -T -e PLAYBOOK_ACCESS="$access" netbox \
    /opt/netbox/venv/bin/python /opt/netbox/netbox/manage.py shell \
    <"$ROOT/scripts/netbox_bootstrap.py" | sed -n 's/^PLAYBOOK_TOKEN=//p' | tail -n 1)"
  [[ -n "$token" ]] || { echo "NetBox did not return a token; see the output above." >&2; exit 1; }
  printf 'NETBOX_API_TOKEN=%s\n' "$token" >"$DIR/playbook.env.tmp"
  mv "$DIR/playbook.env.tmp" "$DIR/playbook.env"
  echo "Wrote $DIR/playbook.env ($access access)."
  if [[ -n "$(docker compose ps --status running -q callback-site)" ]]; then
    docker compose up -d --no-build --no-deps callback-site
  else
    echo "callback-site is not running; it will read the token when it starts."
  fi
}

case "${1:-}" in
  init) init ;;
  bootstrap) shift; bootstrap "$@" ;;
  *) usage; [[ "${1:-}" == -h || "${1:-}" == --help ]] || exit 2 ;;
esac
