#!/bin/sh
# =============================================================================
# check-network-rules.sh — do the auditd role's priv-network rules record
# what they should, and only that?
#
# Run by audit-rules.yml (this directory) on a throwaway test VM, as root:
#   check-network-rules.sh <rules file>   (rendered as with samhain installed)
#   check-network-rules.sh --loaded       the rules augenrules loaded, the
#                                         distribution's own files included
#
# The rules skip samhain's port check (a bind() of every port, every few
# minutes) and routine setsockopt() calls, which together flooded the audit
# log and filled the disk. This loads the rules, makes one small network call
# of each kind as root from Python, and asks ausearch which were recorded:
#
#   recorded:     bind and connect by an ordinary program (IPv4, IPv6), a
#                 raw socket, a packet socket
#   not recorded: bind by /usr/sbin/samhain (a copy of Python here),
#                 setsockopt, a netlink socket, connect and bind to a Unix
#                 socket (the journal, D-Bus: all the time, from every daemon)
#
# Like load-audit-rules.sh it never loads `-e 2` and clears the rules at the
# end. Exit 0: as expected. 1: a call was (not) recorded against the rules'
# intent (listed). 2: cannot test.
# =============================================================================
set -u
rules=${1:?usage: check-network-rules.sh <rules file>}
[ "$(id -u)" -eq 0 ] || { echo "check-network-rules: run as root" >&2; exit 2; }
command -v ausearch > /dev/null || { echo "check-network-rules: ausearch is not installed" >&2; exit 2; }
if auditctl -s | grep -q '^enabled 2'; then
  echo "check-network-rules: the audit rules are locked (enabled 2); reboot first" >&2
  exit 2
fi
py=$(readlink -f "$(command -v python3)")
fake=/usr/sbin/samhain
[ -e "$fake" ] && { echo "check-network-rules: $fake exists; run on a VM without samhain" >&2; exit 2; }

tmp=$(mktemp -d)
trap 'auditctl -D > /dev/null 2>&1; rm -f "$fake"; rm -rf "$tmp"' EXIT
# The stand-in exists before the rules load, as samhain does on a real host.
cp "$py" "$fake"
# auditd writes the records ausearch reads. Started before the rules load:
# starting it loads the distribution's own rules over any loaded ones
# (augenrules; from audit 4.1 in audit-rules.service, which runs after it).
systemctl start auditd 2> /dev/null || service auditd start > /dev/null 2>&1
systemctl start audit-rules.service > /dev/null 2>&1
systemctl is-active --quiet auditd || { echo "check-network-rules: auditd is not running" >&2; exit 2; }
if [ "$rules" = --loaded ]; then
  # As the auditd role loads them: every file in rules.d, merged.
  augenrules --load > /dev/null 2>&1 || { echo "check-network-rules: augenrules --load failed"; exit 1; }
else
  grep -v -E '^-e[[:space:]]+2([[:space:]]|$)' "$rules" > "$tmp/rules"
  auditctl -D > /dev/null
  auditctl -R "$tmp/rules" > /dev/null 2>&1 || { echo "check-network-rules: the rules do not load (load-audit-rules.sh says why)"; exit 1; }
fi
loaded=$(auditctl -l | wc -l)

fails=0
recorded=0
# probe <expect: yes|no> <description> <program> <python code>
probe() {
  "$3" -c "import socket
$4" &
  pid=$!
  wait "$pid"
  sleep 1
  # --input-logs: without a terminal, ausearch reads records from stdin.
  if ausearch --input-logs -k priv-network -p "$pid" > /dev/null 2>&1; then got=yes; else got=no; fi
  [ "$got" = yes ] && recorded=$((recorded + 1))
  if [ "$got" = "$1" ]; then
    echo "ok    $2 (recorded: $got)"
  else
    echo "WRONG $2 (recorded: $got, expected: $1)"
    fails=$((fails + 1))
  fi
}
probe yes "bind by an ordinary program"       "$py"   's = socket.socket(); s.bind(("127.0.0.1", 0))'
probe yes "connect by an ordinary program"    "$py"   's = socket.socket(socket.AF_INET, socket.SOCK_DGRAM); s.connect(("127.0.0.1", 9))'
probe no  "bind by /usr/sbin/samhain"         "$fake" 's = socket.socket(); s.bind(("127.0.0.1", 0))'
probe no  "connect by /usr/sbin/samhain"      "$fake" 's = socket.socket(socket.AF_INET, socket.SOCK_DGRAM); s.connect(("127.0.0.1", 9))'
probe yes "connect over IPv6"                 "$py"   's = socket.socket(socket.AF_INET6, socket.SOCK_DGRAM); s.connect(("::1", 9))'
probe no  "connect to a Unix socket"          "$py"   's = socket.socket(socket.AF_UNIX, socket.SOCK_DGRAM)
try: s.connect("/dev/log")
except OSError: pass'
probe no  "bind to a Unix socket"             "$py"   's = socket.socket(socket.AF_UNIX, socket.SOCK_DGRAM); s.bind("\0teamhardened-audit-check")'
probe no  "setsockopt"                        "$py"   's = socket.socket(socket.AF_INET, socket.SOCK_DGRAM); s.setsockopt(socket.SOL_SOCKET, socket.SO_RCVBUF, 65536)'
probe yes "raw socket (SOCK_RAW|SOCK_CLOEXEC)" "$py"  's = socket.socket(socket.AF_INET, socket.SOCK_RAW | socket.SOCK_CLOEXEC, socket.IPPROTO_ICMP)'
probe yes "packet socket (AF_PACKET)"         "$py"   's = socket.socket(socket.AF_PACKET, socket.SOCK_DGRAM, 0)'
probe no  "netlink socket"                    "$py"   's = socket.socket(socket.AF_NETLINK, socket.SOCK_RAW, 0)'
if [ "$recorded" -eq 0 ]; then
  echo "check-network-rules: auditd wrote no records at all; is it suspended (low disk space)? journalctl -u auditd" >&2
  exit 2
fi
if [ "$(auditctl -l | wc -l)" -ne "$loaded" ]; then
  echo "check-network-rules: something replaced the rules during the check; the results do not count" >&2
  exit 2
fi
[ "$fails" -eq 0 ] && echo "OK: the priv-network rules record what they should ($(uname -r))"
[ "$fails" -eq 0 ]
