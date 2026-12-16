#!/bin/bash
# =============================================================================
# audit-replay.sh — write one audit record into the audit log, as auditd does
#
# auditd cannot run in a container (the kernel only accepts its netlink
# socket from the initial PID namespace), so the test plays auditd's part:
# it appends a record in auditd's log format (log_format = ENRICHED,
# name_format = HOSTNAME: "node=..." prefix, then the raw fields, a 0x1D
# separator and the interpreted fields) to /var/log/audit/audit.log, which
# syslog-ng reads as on a real host (source s_audit, logging role).
#
# usage: audit-replay.sh <key> <auid> <user> <exe> [comm] [age-seconds]
# age-seconds dates the record that far in the past (a record written
# before syslog-ng first read the log). Test-only.
# =============================================================================
set -eu
key=$1 auid=$2 user=$3 exe=$4 comm=${5:-$(basename "$4")} age=${6:-0}
printf 'node=%s type=SYSCALL msg=audit(%s.%03d:%d): arch=c000003e syscall=59 success=yes exit=0 a0=55d0 a1=55d1 a2=55d2 a3=8 items=2 ppid=%d pid=%d auid=%s uid=0 gid=0 euid=0 suid=0 fsuid=0 egid=0 sgid=0 fsgid=0 tty=pts0 ses=3 comm="%s" exe="%s" subj=unconfined key="%s"\x1dARCH=x86_64 SYSCALL=execve AUID="%s" UID="root" GID="root" EUID="root" SUID="root" FSUID="root" EGID="root" SGID="root" FSGID="root"\n' \
  "$(hostname)" "$(( $(date +%s) - age ))" $((RANDOM % 1000)) "$RANDOM" "$RANDOM" "$RANDOM" \
  "$auid" "$comm" "$exe" "$key" "$user" \
  >> /var/log/audit/audit.log
