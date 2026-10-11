#!/bin/bash
# =============================================================================
# audit-replay.sh — feed one audit record through the real audisp-syslog plugin
#
# auditd cannot run in a container (the kernel only accepts its netlink
# socket from the initial PID namespace), so the test plays auditd's part:
# it writes a record in the format auditd's dispatcher hands to its plugins
# (log_format = ENRICHED, name_format = HOSTNAME: "node=..." prefix, then
# the raw fields, a 0x1D separator and the interpreted fields) to the stdin
# of /sbin/audisp-syslog, started with the same arguments as the auditd
# role's plugins.d/syslog.conf. The plugin logs it to /dev/log exactly as on
# a real host (program "audispd", facility local6).
#
# usage: audit-replay.sh <key> <auid> <user> <exe> [comm]
# Test-only.
# =============================================================================
set -eu
key=$1 auid=$2 user=$3 exe=$4 comm=${5:-$(basename "$4")}
printf 'node=%s type=SYSCALL msg=audit(%s.%03d:%d): arch=c000003e syscall=59 success=yes exit=0 a0=55d0 a1=55d1 a2=55d2 a3=8 items=2 ppid=%d pid=%d auid=%s uid=0 gid=0 euid=0 suid=0 fsuid=0 egid=0 sgid=0 fsgid=0 tty=pts0 ses=3 comm="%s" exe="%s" subj=unconfined key="%s"\x1dARCH=x86_64 SYSCALL=execve AUID="%s" UID="root" GID="root" EUID="root" SUID="root" FSUID="root" EGID="root" SGID="root" FSGID="root"\n' \
  "$(hostname)" "$(date +%s)" $((RANDOM % 1000)) "$RANDOM" "$RANDOM" "$RANDOM" \
  "$auid" "$comm" "$exe" "$key" "$user" \
  | /sbin/audisp-syslog LOG_INFO LOG_LOCAL6
