#!/bin/bash
# Import inventory fill-only and Playbook-managed configuration as NETBOX_SYNC_OWNER.
# The portal (callback_site/services/netbox_sync.py) writes /sync/nodes.json only when it changes.
set -uo pipefail

SNAPSHOT=${NETBOX_SYNC_FILE:-/sync/nodes.json}
POLL=${NETBOX_SYNC_POLL:-30}
RETRY=${NETBOX_SYNC_RETRY:-900}
CHOICES=${NETBOX_SYNC_CHOICES:-/integrations/choices.json}
MANAGE=(/opt/netbox/venv/bin/python /opt/netbox/netbox/manage.py shell)

log() { echo "$(date -u +%FT%TZ) $*"; }

if [[ -z "${NETBOX_SYNC_OWNER:-}" ]]; then
  log "NETBOX_SYNC_OWNER is not set; automatic import is off. Set it in .env and recreate netbox-sync."
  exec sleep infinity
fi

imported=""
failed=""
retry_at=0
log "Watching $SNAPSHOT; importing as $NETBOX_SYNC_OWNER${NETBOX_SYNC_DRY_RUN:+ (dry run)}."
while true; do
  if [[ -s "$SNAPSHOT" ]] && /opt/netbox/venv/bin/python /opt/playbook/sync_enabled.py "$CHOICES"; then
    hash=$(sha256sum "$SNAPSHOT" | cut -d' ' -f1)
    now=$(date +%s)
    if [[ "$hash" != "$imported" && ( "$hash" != "$failed" || $now -ge $retry_at ) ]]; then
      if output=$(NODES_FILE="$SNAPSHOT" NETBOX_OWNER="$NETBOX_SYNC_OWNER" DRY_RUN="${NETBOX_SYNC_DRY_RUN:+1}" \
          PRUNE_PLANNED=1 "${MANAGE[@]}" </opt/playbook/netbox_import_nodes.py 2>&1) && \
          grep -q '^IMPORT' <<<"$output" && ! grep -q '^IMPORT config error:' <<<"$output"; then
        grep '^IMPORT' <<<"$output" | while IFS= read -r line; do log "$line"; done
        imported=$hash
        failed=""
      else
        log "Import failed; retrying this snapshot in ${RETRY}s unless a newer one arrives:"
        echo "$output" | tail -n 20
        failed=$hash
        retry_at=$((now + RETRY))
      fi
    fi
  fi
  sleep "$POLL"
done
