#!/usr/bin/env bash
# =============================================================================
# check-no-end-host.sh — fail if a role uses `meta: end_host` or `meta: end_play`
#
# WHY THIS EXISTS:
#   `ansible.builtin.meta: end_host` looks like "skip the rest of this role",
#   but it ends the ENTIRE PLAY for that host. In playbook.yml every role after
#   it, and post_tasks, are silently skipped: no error, no failed host, just a
#   green run that never configured fail2ban, AIDE, backups, SBOM scanning...
#   This bug shipped in several roles before (e.g. falco and wazuh_agent on
#   openSUSE, logging when logging_enabled: false). `meta: end_play` is worse:
#   it ends the play for EVERY host.
#
#   Inside a role, use one of these instead:
#     - a play-level `when:` on the role in playbook.yml (feature flags)
#     - a `block:` with `when:` around the role's tasks (runtime conditions)
#     - `ansible.builtin.meta: end_role` (ansible-core >= 2.18), which really
#       stops only the current role
#
#   Playbooks outside roles/ (e.g. molecule verify plays) may still use
#   end_host deliberately, because there it ends only that small play.
#
# USAGE:
#   ci/check-no-end-host.sh          # run from the repository root
#   Exit 0 = clean, exit 1 = forbidden meta task found (file:line printed).
# =============================================================================
set -euo pipefail

roles_dir="${1:-roles}"

# Match the task form only (`meta: end_host`, `ansible.builtin.meta: end_host`,
# `- meta: "end_host"`, or the long form `free_form: end_host`). Lines that are
# YAML comments are excluded, so comments warning ABOUT end_host are allowed.
pattern='^[[:space:]]*(-[[:space:]]+)?((ansible\.(builtin|legacy)\.)?meta|free_form):[[:space:]]*["'"'"']?end_(host|play)\b'

if hits=$(grep -rnE --include='*.yml' --include='*.yaml' "$pattern" "$roles_dir"); then
  echo "ERROR: forbidden meta task in a role (ends the whole play, not the role):"
  echo "$hits"
  echo
  echo "Use a play-level 'when:' in playbook.yml, a 'block:' with 'when:', or"
  echo "'ansible.builtin.meta: end_role'. See the header of $0 for why."
  exit 1
fi

echo "OK: no meta end_host / end_play under ${roles_dir}/"
