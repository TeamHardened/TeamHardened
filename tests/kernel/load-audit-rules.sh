#!/bin/sh
# =============================================================================
# load-audit-rules.sh — load an audit rules file into the running kernel, and
# say which lines it refuses
#
# Run by audit-rules.yml (this directory) on a throwaway test VM, as root:
#   load-audit-rules.sh <rules file>
#
# auditctl stops at the first line it refuses and loads nothing after it, so
# one bad line silently drops every rule below it. This loads the whole file
# (as augenrules does), then compares the rules the kernel holds with the
# rules in the file; on any difference it loads the file again line by line
# and prints each refused line with auditctl's reason. It never loads `-e 2`
# (which locks the rules until reboot), and clears the rules at the end, so
# the VM can be tested again.
#
# Exit 0: every rule loaded. 1: some were refused (listed). 2: cannot test
# (not root, no auditctl, or the kernel's rules are already locked).
# =============================================================================
set -u
rules=${1:?usage: load-audit-rules.sh <rules file>}
[ "$(id -u)" -eq 0 ] || { echo "load-audit-rules: run as root" >&2; exit 2; }
command -v auditctl > /dev/null || { echo "load-audit-rules: auditctl is not installed" >&2; exit 2; }
if auditctl -s | grep -q '^enabled 2'; then
  echo "load-audit-rules: the audit rules are locked (enabled 2); reboot first" >&2
  exit 2
fi

tmp=$(mktemp -d)
trap 'auditctl -D > /dev/null 2>&1; rm -rf "$tmp"' EXIT
grep -v -E '^-e[[:space:]]+2([[:space:]]|$)' "$rules" > "$tmp/rules"

# The rules the file asks for: watches (-w) and syscall rules (-a, -A).
expected=$(grep -c -E '^-(w|a|A)[[:space:]]' "$tmp/rules")

auditctl -D > /dev/null
auditctl -R "$tmp/rules" > "$tmp/out" 2>&1
rc=$?
loaded=$(auditctl -l | grep -c -v '^No rules')
if [ "$rc" -eq 0 ] && [ "$loaded" -eq "$expected" ]; then
  echo "OK: all $expected rules loaded ($(uname -r), auditctl $(auditctl -v | awk '{print $NF}'))"
  exit 0
fi

echo "FAIL: $loaded of $expected rules loaded (auditctl -R exit $rc). Refused lines:"
auditctl -D > /dev/null
n=0
while IFS= read -r line; do
  n=$((n + 1))
  case "$line" in -*) ;; *) continue ;; esac
  # The rule's words are auditctl's arguments, as augenrules passes them.
  # shellcheck disable=SC2086
  if ! out=$(auditctl $line 2>&1); then
    printf '  line %s: %s\n    %s\n' "$n" "$line" "$(printf '%s' "$out" | grep -v -i 'old style watch' | head -n 1)"
  fi
done < "$tmp/rules"
exit 1
