#!/bin/sh
# /usr/local/sbin/ufw-block-validate <4|6> <rules file>
# Managed by Ansible (firewall role, tasks/owner_rules.yml) — do not edit manually.
#
# Loads a UFW block (projects role) into a
# THROWAWAY network namespace (empty tables, nothing on the host is
# touched) before it is written into
# /etc/ufw/before*.rules. A block UFW cannot load would make UFW fail at the
# next reload or boot — leaving the host without its firewall — so it is
# rejected here instead. `iptables-restore --test` is not enough: it only
# parses, and accepts a jump to a chain that does not exist.
#
# The block hooks into UFW's own chains, which UFW declares in its part of
# before.rules; they are declared here first so the block can be checked on
# its own.
set -eu
family="$1"
file="$2"
case "$family" in
4) restore=iptables-restore; ufw=ufw ;;
6) restore=ip6tables-restore; ufw=ufw6 ;;
*) echo "usage: $0 <4|6> <file>" >&2; exit 2 ;;
esac
exec unshare --net sh -c '
    printf "*filter\n:%s-before-input - [0:0]\n:%s-before-output - [0:0]\n:%s-before-forward - [0:0]\nCOMMIT\n" "$2" "$2" "$2" | "$1"
    "$1" --noflush "$3"
' validate "$restore" "$ufw" "$file"
