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
# The knock sequence and the server's address are read from the deployment
# (the inventory given with -i, else inventories/production): its
# group_vars/all/prompted.yml and settings.yml (settings.yml wins), and for
# the address, server_hostname there or the first host's ansible_host in
# hosts.yml. Override them by setting KNOCK_HOST or KNOCK_SEQUENCE in the
# environment:
#   KNOCK_HOST=203.0.113.5 scripts/ansible-knock.sh playbook.yml --ask-vault-pass

set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
REPO_ROOT="$(dirname "$SCRIPT_DIR")"

# ---------------------------------------------------------------------------
# Read configuration from the deployment
# ---------------------------------------------------------------------------

# The deployment: the inventory passed with -i/--inventory, as ansible-playbook
# will use it, else ansible.cfg's default.
DEPLOYMENT="$REPO_ROOT/inventories/production"
args=("$@")
for ((i = 0; i < ${#args[@]}; i++)); do
    case "${args[$i]}" in
        -i|--inventory) DEPLOYMENT="${args[$((i + 1))]:-$DEPLOYMENT}" ;;
        -i*) DEPLOYMENT="${args[$i]#-i}" ;;
        --inventory=*) DEPLOYMENT="${args[$i]#--inventory=}" ;;
    esac
done
[[ -f "$DEPLOYMENT" ]] && DEPLOYMENT="$(dirname "$DEPLOYMENT")"

# One value from the deployment's settings, or from its hosts.yml.
deployment_value() {
    python3 -I - "$DEPLOYMENT" "$1" <<'PY' 2>/dev/null
import os, sys, yaml
deployment, want = sys.argv[1], sys.argv[2]
cfg = {}
for name in ("prompted.yml", "settings.yml"):
    path = os.path.join(deployment, "group_vars", "all", name)
    if os.path.exists(path):
        cfg.update(yaml.safe_load(open(path)) or {})
if want == "port_knocking_sequence":
    seq = cfg.get(want) or []
    if not seq:
        sys.exit(1)
    print(" ".join(str(p) for p in seq))
elif want == "host":
    name = cfg.get("server_hostname", "")
    if not name:
        hosts = (yaml.safe_load(open(os.path.join(deployment, "hosts.yml"))) or {})
        first = next(iter((hosts.get("all", {}).get("hosts") or {}).values()), {}) or {}
        name = first.get("ansible_host", "")
    if not name:
        sys.exit(1)
    print(name)
PY
}

if [[ -z "${KNOCK_HOST:-}" ]]; then
    KNOCK_HOST=$(deployment_value host) || {
        echo "ERROR: Could not determine the server's address from $DEPLOYMENT ." >&2
        echo "       Set server_hostname in its settings.yml, ansible_host in its hosts.yml," >&2
        echo "       or KNOCK_HOST in the environment:" >&2
        echo "       KNOCK_HOST=your-server.example.com $0 $*" >&2
        exit 1
    }
fi

if [[ -z "${KNOCK_SEQUENCE:-}" ]]; then
    KNOCK_SEQUENCE=$(deployment_value port_knocking_sequence) || {
        echo "ERROR: Could not read port_knocking_sequence from $DEPLOYMENT/group_vars/all/settings.yml ." >&2
        echo "       Set it there, or set KNOCK_SEQUENCE in the environment:" >&2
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
