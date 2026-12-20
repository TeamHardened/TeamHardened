#!/bin/bash
# /usr/local/sbin/package-set-state
# Tells the baseline refresh hooks (aide-post-update.sh,
# rkhunter-post-update.sh, samhain-post-update.sh) whether the set of
# installed packages changed since their baseline was last built. Shared by
# all three, so they can never disagree about what "packages changed" means.
# Managed by Ansible (base role) — do not edit manually.
#
# Usage: package-set-state check|commit|record STATE_FILE
#   check   Exit 0 if the installed packages differ from the set recorded
#           in STATE_FILE, 1 if they are the same, 2 if nothing is recorded
#           yet. On 0, the current fingerprint is kept in STATE_FILE.pending
#           for `commit`.
#   commit  After a successful rebuild: record the fingerprint `check` took
#           (before the rebuild) as the set the new baseline describes.
#   record  Record the current package set now (a first baseline, or one
#           built before this helper existed).
# Each tool keeps its own STATE_FILE, next to its own baseline.
#
# Why a fingerprint and not a file timestamp: the updater units run daily
# whether or not they install anything, and rebuilding a baseline accepts
# every file change made since the last one as known-good. "Is the package
# database newer than the baseline?" is nearly always yes — rpm's SQLite
# database files (rpmdb.sqlite-shm) change on a plain read such as `rpm -q`,
# and dpkg rewrites its status file after packages' own install scripts ran
# — so a timestamp test would re-baseline every day and quietly accept an
# attacker's changes. The fingerprint is a hash of each installed package's
# name, version and state (on rpm also its install time, so a reinstall of
# the same version counts as a change) and only differs when packages did.

set -euo pipefail

usage() { echo "usage: ${0##*/} check|commit|record STATE_FILE" >&2; exit 64; }

[[ $# -eq 2 ]] || usage
STATE=$2

fingerprint() {
    if command -v dpkg-query >/dev/null; then
        dpkg-query -W -f '${Package} ${Version} ${Status}\n'
    else
        rpm -qa --qf '%{NEVRA} %{INSTALLTIME}\n'
    fi | LC_ALL=C sort | sha256sum | cut -d' ' -f1
}

# The state file sits in the tool's root-only directory; 0600 anyway, since
# the package list is of use to an attacker planning a local exploit.
write_state() { ( umask 077; printf '%s\n' "$2" > "$1.tmp" ) && mv -f "$1.tmp" "$1"; }

case $1 in
    check)
        [[ -e "$STATE" ]] || exit 2
        now=$(fingerprint)
        [[ "$now" != "$(cat "$STATE")" ]] || exit 1
        write_state "$STATE.pending" "$now"
        ;;
    commit)
        mv -f "$STATE.pending" "$STATE"
        ;;
    record)
        write_state "$STATE" "$(fingerprint)"
        rm -f "$STATE.pending"
        ;;
    *)
        usage
        ;;
esac
