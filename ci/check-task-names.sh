#!/usr/bin/env bash
# =============================================================================
# check-task-names.sh — fail if a task's name uses the loop variable `item`
#
# WHY THIS EXISTS:
#   Ansible renders a task's name before it runs the loop, and also when the
#   loop is empty or the task is skipped. A name like
#     - name: "Prompt for the username of {{ item.uid }}"
#   then prints "[WARNING]: Encountered 1 template error. 'item' is
#   undefined" on runs where nothing is looped over, which looks like a
#   fault to whoever is running the playbook. Name the task for what it does
#   to all its items, and show the item with loop_control.label, which is
#   only rendered for an item that exists:
#     - name: Prompt for the username of each placeholder admin
#       loop: "{{ admins }}"
#       loop_control:
#         label: "{{ item.name }}"
#
# USAGE:
#   ci/check-task-names.sh          # run from the repository root
#   Exit 0 = clean, exit 1 = a task name uses item (file:line printed).
# =============================================================================
set -euo pipefail

# A task's own name (a list entry's "- name:"), with item inside {{ }}.
pattern='^[[:space:]]*-[[:space:]]+name:.*\{\{[^}]*\bitem\b'

if hits=$(grep -rnE --include='*.yml' --include='*.yaml' "$pattern" ./*.yml roles tests 2>/dev/null | sort -u); then
  echo "ERROR: a task name uses the loop variable item (Ansible warns when it is undefined):"
  echo "$hits"
  echo
  echo "Name the task for all its items and show the item with loop_control.label."
  echo "See the header of $0 for why."
  exit 1
fi

echo "OK: no task name uses item"
