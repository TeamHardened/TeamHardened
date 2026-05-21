#!/usr/bin/env bash
# =============================================================================
# check_suid.sh — record and diff SUID/SGID binaries
#
# SUID (Set User ID) and SGID (Set Group ID) binaries run with elevated
# privileges regardless of who executes them. When a process executes a SUID
# binary, it gains the file owner's privileges (often root) for the duration
# of that execution. A provisioning run that installs a new SUID binary beyond
# the known OS baseline is a potential privilege escalation risk — an attacker
# who can execute that binary gains elevated access they would not otherwise have.
#
# This script takes a snapshot before and after a provisioning run, then diffs
# the two. New binaries must be reviewed and either accepted (added to a
# known-good list) or removed.
#
# Usage:
#   check_suid.sh snapshot <outfile>        — record current SUID/SGID binaries
#   check_suid.sh diff <before> <after>     — compare two snapshots; exit 1 if
#                                             new binaries found
#
# Typical CI usage:
#   check_suid.sh snapshot /tmp/suid-before.txt    # before playbook run
#   # ... run the playbook ...
#   check_suid.sh snapshot /tmp/suid-after.txt     # after playbook run
#   check_suid.sh diff /tmp/suid-before.txt /tmp/suid-after.txt
# =============================================================================
set -euo pipefail

CMD="${1:-}"

case "${CMD}" in
  snapshot)
    OUTFILE="${2:?Usage: check_suid.sh snapshot <outfile>}"
    echo "==> Recording SUID/SGID binaries to ${OUTFILE}"

    # find / -xdev: search from the root filesystem but do not cross mount
    #   boundaries (-xdev). This avoids /proc (pseudo-filesystem with no real
    #   files), /sys (kernel sysfs), and NFS/tmpfs mounts that may have their
    #   own SUID files belonging to other systems.
    # -perm /6000: match any file with SUID (4000) OR SGID (2000) bit set.
    #   /6000 is the octal OR-mask notation — it matches if any of the listed
    #   permission bits are set.
    # -type f: files only (not directories, which can have SGID for group-sticky
    #   semantics — a different security consideration).
    # -printf '%#m %u:%g %p\n': print octal permissions, owner:group, path.
    #   %#m includes the leading 0 for clarity (e.g. 04755 not 4755).
    # 2>/dev/null: suppress "Permission denied" errors for paths like /proc/tty/driver
    #   that exist briefly during the find traversal.
    find / -xdev -perm /6000 -type f -printf '%#m %u:%g %p\n' 2>/dev/null | sort > "${OUTFILE}"

    count=$(wc -l < "${OUTFILE}")
    echo "==> Found ${count} SUID/SGID file(s)"
    echo "==> Snapshot written to ${OUTFILE}"
    ;;

  diff)
    BEFORE="${2:?Usage: check_suid.sh diff <before> <after>}"
    AFTER="${3:?Usage: check_suid.sh diff <before> <after>}"

    echo "==> Comparing SUID/SGID snapshots"
    echo "    Before: ${BEFORE}"
    echo "    After:  ${AFTER}"

    # comm -13: show lines only in AFTER (not in BEFORE) = newly added binaries.
    # comm requires both files to be sorted — the snapshot command above sorts
    # its output, so this is safe.
    # The `|| true` prevents set -e from triggering if comm produces no output
    # (exit code 1 when one of the sets is empty).
    NEW=$(comm -13 "${BEFORE}" "${AFTER}" || true)

    # comm -23: show lines only in BEFORE (not in AFTER) = removed binaries.
    # Removed SUID binaries are expected for hardening (the base role removes
    # SUID from several utilities). We report them at INFO level — not a problem.
    REMOVED=$(comm -23 "${BEFORE}" "${AFTER}" || true)

    if [[ -n "${NEW}" ]]; then
      echo ""
      echo "WARNING: New SUID/SGID binaries were added by the provisioning run:"
      echo "${NEW}" | sed 's/^/  /'
      echo ""
      echo "Review each new binary. If it was installed intentionally (e.g. sudo,"
      echo "ping, newgrp), add it to the known-good list in this script."
      echo "If it was not intentional, investigate before deploying to production."
      echo ""
      echo "To verify a specific binary:"
      echo "  ls -la <path>          # confirm permissions and ownership"
      echo "  dpkg -S <path>         # Debian: which package owns it"
      echo "  rpm -qf <path>         # RHEL: which package owns it"
      echo "  strings <path> | head  # what the binary does"
      exit 1
    fi

    if [[ -n "${REMOVED}" ]]; then
      echo ""
      echo "INFO: These SUID/SGID binaries were removed (expected for hardening):"
      echo "${REMOVED}" | sed 's/^/  /'
    fi

    echo ""
    echo "==> No unexpected SUID/SGID changes detected."
    ;;

  *)
    echo "Usage: check_suid.sh snapshot <outfile>"
    echo "       check_suid.sh diff <before> <after>"
    echo ""
    echo "Examples:"
    echo "  check_suid.sh snapshot /tmp/suid-before.txt"
    echo "  ansible-playbook playbook.yml ..."
    echo "  check_suid.sh snapshot /tmp/suid-after.txt"
    echo "  check_suid.sh diff /tmp/suid-before.txt /tmp/suid-after.txt"
    exit 1
    ;;
esac
