#!/usr/bin/env bash
# =============================================================================
# check-role-parity.sh — every role is documented, run, and listed
#
# WHY THIS EXISTS:
#   A role directory that playbook.yml never runs is dead code that still
#   looks maintained; a role without a README breaks this project's rule that
#   every security measure explains itself; a role missing from the top-level
#   README is invisible to someone deciding what the playbook does. Each of
#   these has happened after a role was added, renamed or removed.
#
# WHAT IT CHECKS, for every directory roles/<name>/ :
#   1. roles/<name>/README.md exists
#   2. playbook.yml runs it (a "- role: <name>" entry), or launch.yml
#      does (the launch role, which creates servers before playbook.yml
#      can run on them)
#   3. README.md links to it (roles/<name>/README.md or a [<name>](...) link)
#   and, the other way round, that every "- role:" in those playbooks has a
#   roles/<name>/ directory. A role with no tasks/main.yml (roles/common,
#   the defaults every role shares through its meta dependency) is never
#   run or listed itself: it only needs its README.
#
# USAGE:
#   bash ci/check-role-parity.sh            # run from the repository root
#   Exit 0 = consistent; exit 1 = problems (one line each).
# =============================================================================
set -euo pipefail

fail=0
PLAYBOOKS=(playbook.yml launch.yml)
problem() { echo "  $1"; fail=1; }

echo "Checking roles/ against README files, playbook.yml and README.md ..."

for dir in roles/*/; do
  role=$(basename "$dir")
  [[ -f "${dir}README.md" ]] || problem "roles/${role}: no README.md"
  # Defaults only (no tasks): pulled in by the roles that depend on it.
  [[ -f "${dir}tasks/main.yml" ]] || continue
  grep -Eq "^[[:space:]]*-[[:space:]]+role:[[:space:]]+[\"']?${role}[\"']?[[:space:]]*$" "${PLAYBOOKS[@]}" \
    || problem "roles/${role}: not run by playbook.yml or launch.yml (no '- role: ${role}')"
  grep -Fq "roles/${role}/README.md" README.md || grep -Fq "[${role}](" README.md \
    || problem "roles/${role}: not linked from README.md"
done

while read -r role; do
  [[ -d "roles/${role}" ]] || problem "a playbook runs '${role}', but roles/${role}/ does not exist"
done < <(sed -nE "s/^[[:space:]]*-[[:space:]]+role:[[:space:]]+[\"']?([A-Za-z0-9_]+)[\"']?[[:space:]]*$/\1/p" "${PLAYBOOKS[@]}")

if [[ $fail -ne 0 ]]; then
  echo "ERROR: role parity check failed (see above)."
  exit 1
fi
echo "OK: every role has a README, runs in playbook.yml or launch.yml and is linked from README.md"
