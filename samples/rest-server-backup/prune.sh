#!/bin/sh
# Removes the snapshots outside the retention policy from every repository
# this REST server holds, once a day at PRUNE_AT. The backed-up hosts cannot
# (the server is append-only), so this runs here, on the stored files.
#
# Each repository is opened with the pruner's own key
# (/run/secrets/prune_password), which the host's backup role adds to it
# (backup_repository_append_only, vault_backup_prune_key_password). A
# repository without it is skipped, and says so in the log.
set -u

PASSWORD_FILE=/run/secrets/prune_password

log() { echo "pruner: $*"; }

seconds_until() {
  now=$(date +%s)
  at=$(date -d "$(date +%Y-%m-%d) $1" +%s) || return 1
  [ "$at" -le "$now" ] && at=$((at + 86400))
  echo $((at - now))
}

prune_all() {
  for config in /data/*/config; do
    [ -f "$config" ] || continue
    repo=${config%/config}
    name=${repo#/data/}
    if ! restic -r "$repo" --password-file "$PASSWORD_FILE" cat config > /dev/null 2>&1; then
      log "$name: skipped, the pruner's key is not in this repository yet (its host adds it: backup_repository_append_only)"
      continue
    fi
    log "$name: removing snapshots outside the retention policy"
    # shellcheck disable=SC2086 # PRUNE_KEEP is a list of options
    if restic -r "$repo" --password-file "$PASSWORD_FILE" --retry-lock 2h \
      forget --prune $PRUNE_KEEP; then
      log "$name: done"
    else
      log "$name: FAILED (exit $?)"
    fi
  done
}

[ -r "$PASSWORD_FILE" ] || { log "no key at $PASSWORD_FILE: nothing can be pruned"; exec sleep infinity; }
case ${PRUNE_AT:-} in
  [0-2][0-9]:[0-5][0-9]) ;;
  *) log "PRUNE_AT must be HH:MM (got '${PRUNE_AT:-}')"; exit 2 ;;
esac

while true; do
  wait=$(seconds_until "$PRUNE_AT") || { log "cannot work out when $PRUNE_AT is"; exit 2; }
  log "next prune at $PRUNE_AT, in $((wait / 60)) minutes"
  sleep "$wait"
  prune_all
done
