#!/usr/bin/env bash
# ansible-knock.sh — knock then run ansible-playbook
#
# When port_knocking_enabled: true, the SSH port is closed to the public
# internet. This script sends the knock sequence to open SSH for this machine's
# IP, then opens one TOTP-authenticated SSH connection per host
# (scripts/ansible-connect.py, which asks for each host's code), before
# handing off to ansible-playbook. All arguments are forwarded as-is. Close
# the connections afterwards with scripts/ansible-connect.py --close .
#
# Usage:
#   scripts/ansible-knock.sh playbook.yml --ask-vault-pass
#   scripts/ansible-knock.sh playbook.yml --tags firewall,knockd --ask-vault-pass
#
# Requires: knock (client)
#   Debian/Ubuntu:        apt install knockd
#   RHEL/Rocky/AlmaLinux: dnf install knock
#   macOS:                brew install knock
#
# The knock sequence and server hostname are read from group_vars/all/*.yml.
# Override them by setting KNOCK_HOST or KNOCK_SEQUENCE in the environment:
#   KNOCK_HOST=203.0.113.5 scripts/ansible-knock.sh playbook.yml --ask-vault-pass

set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
REPO_ROOT="$(dirname "$SCRIPT_DIR")"

# ---------------------------------------------------------------------------
# Read configuration from group_vars
# ---------------------------------------------------------------------------

# Extract server_hostname from group_vars (used as knock target if not overridden).
# Falls back to ansible_host in inventory if group_vars parsing is unavailable.
if [[ -z "${KNOCK_HOST:-}" ]]; then
    KNOCK_HOST=$(grep -r '^\s*server_hostname:' "$REPO_ROOT/group_vars" 2>/dev/null \
        | grep -v 'server\.example\.com' \
        | head -1 \
        | sed 's/.*server_hostname:\s*"\?\([^"#]*\)"\?.*/\1/' \
        | tr -d ' ')
    if [[ -z "$KNOCK_HOST" ]]; then
        echo "ERROR: Could not determine server_hostname from group_vars/all/quickstart.yml." >&2
        echo "       Set server_hostname in quickstart.yml, or set KNOCK_HOST in the environment:" >&2
        echo "       KNOCK_HOST=your-server.example.com $0 $*" >&2
        exit 1
    fi
fi

# Extract port_knocking_sequence from group_vars as space-separated port numbers.
if [[ -z "${KNOCK_SEQUENCE:-}" ]]; then
    # Parse the YAML list (handles both inline and block list formats).
    KNOCK_SEQUENCE=$(python3 -c "
import yaml, glob, os, sys
files = glob.glob('$REPO_ROOT/group_vars/all/*.yml')
cfg = {}
for f in files:
    cfg.update(yaml.safe_load(open(f)) or {})
seq = cfg.get('port_knocking_sequence', [])
if not seq:
    sys.exit(1)
print(' '.join(str(p) for p in seq))
" 2>/dev/null) || {
        echo "ERROR: Could not read port_knocking_sequence from group_vars/all/features.yml." >&2
        echo "       Set port_knocking_sequence there, or set KNOCK_SEQUENCE in the environment:" >&2
        echo "       KNOCK_SEQUENCE='7000 8000 9000' $0 $*" >&2
        exit 1
    }
fi

# ---------------------------------------------------------------------------
# Check for knock client
# ---------------------------------------------------------------------------

if ! command -v knock &>/dev/null; then
    echo "ERROR: 'knock' client not found. Install it:" >&2
    echo "  Debian/Ubuntu:        apt install knockd" >&2
    echo "  RHEL/Rocky/AlmaLinux: dnf install knock" >&2
    echo "  macOS:                brew install knock" >&2
    exit 1
fi

# ---------------------------------------------------------------------------
# Send the knock sequence
# ---------------------------------------------------------------------------

echo "Knocking ${KNOCK_HOST} with sequence: ${KNOCK_SEQUENCE}"
# shellcheck disable=SC2086
knock "$KNOCK_HOST" $KNOCK_SEQUENCE

# Brief pause to allow the UFW rule to take effect before Ansible's SSH client
# attempts to connect. knockd typically fires within milliseconds, but the
# `ufw allow` command adds a small delay while iptables is updated.
sleep 1

# ---------------------------------------------------------------------------
# Log in to each host once with its TOTP code (ansible-playbook cannot type
# it), while the knock still holds the port open; Ansible reuses these
# connections. The playbook's own -i/--inventory and -l/--limit apply.
# ---------------------------------------------------------------------------

connect_args=()
args=("$@")
for ((i = 0; i < ${#args[@]}; i++)); do
    case "${args[i]}" in
        -i|--inventory|-l|--limit) connect_args+=("${args[i]}" "${args[i+1]:-}") ;;
        --inventory=*|--limit=*)   connect_args+=("${args[i]}") ;;
    esac
done
"$REPO_ROOT/scripts/ansible-connect.py" "${connect_args[@]}" || exit 1

# ---------------------------------------------------------------------------
# Run ansible-playbook with all forwarded arguments
# ---------------------------------------------------------------------------

echo "Running: ansible-playbook $*"
exec ansible-playbook "$@"
