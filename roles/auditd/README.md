# Role: auditd

Installs the Linux Audit daemon, deploys a comprehensive set of hardening rules, and forwards audit events to syslog for remote collection. Unlike application-level logging (which a compromised application can suppress), auditd writes records in the kernel before control returns to userspace — an attacker with root cannot prevent the records from being generated, only from being read locally if they act fast enough.

## What it does

1. **Installs** `auditd` and the audisp plugins package (package names differ by distribution — see `vars/`).
2. **Deploys `auditd.conf`** — configures log rotation, maximum log file size, and what to do when disk space is exhausted (`SUSPEND` action keeps the system running rather than halting, while still alerting).
3. **Deploys hardening audit rules** (`/etc/audit/rules.d/hardening.rules`) — loaded via `augenrules --load` for a live reload without a full daemon restart.
4. **Configures audisp-syslog** — forwards all audit events to rsyslog (facility `LOG_LOCAL6`), which the `logging` role optionally forwards off-host over TLS.
5. **Enables and starts auditd** — using the systemd module (not service) because RHEL-family systemd has special auditd signal handling.

## Security threats addressed

| Threat | Mitigation |
|---|---|
| Unauthorized account changes (new users, password changes) | `-p wa` watches on `/etc/passwd`, `/etc/shadow`, `/etc/group`, `/etc/gshadow` |
| Privilege escalation | Execution watches on `sudo` and `su` binaries |
| Root command execution (shell history can be cleared) | `execve` syscall logging for `euid=0` — kernel-level, cannot be cleared without reboot |
| SSH backdoor installation | `-p wa` watches on `/etc/ssh/sshd_config` and `~/.ssh/authorized_keys` |
| Persistence via cron or systemd timers | Watches on `/etc/cron*`, `/var/spool/cron/`, `/etc/systemd/system/` |
| Rootkit / kernel module installation | `init_module` and `finit_module` syscall logging |
| Attacker covering tracks by deleting files | `unlink`, `unlinkat`, `rename`, `renameat` syscall logging for interactive users and root |
| Log tampering after compromise | `audisp-syslog` forwards events to rsyslog in real time; once forwarded off-host via the `logging` role, local deletion cannot erase them |
| Audit rules being disabled by root | `-e 2` immutability flag — ruleset is locked until reboot once loaded |

## Audit rule categories

The `audit.rules.j2` template deploys rules in the following groups:

| Category | What is watched |
|---|---|
| Identity files | `/etc/passwd`, `/etc/shadow`, `/etc/group`, `/etc/gshadow` |
| Sudo/su | Binary execution + `/etc/sudoers`, `/etc/sudoers.d/` |
| Root commands | All `execve` calls by `euid=0` |
| SSH config | `sshd_config`, `authorized_keys` (all users) |
| PAM (Pluggable Authentication Modules) configuration | `/etc/pam.d/` — changes affect what authentication requires |
| Network configuration | `/etc/hosts`, `/etc/resolv.conf`, `/etc/sysconfig/network*` |
| Cron and timers | All cron directories and systemd timer paths |
| Kernel modules | `init_module`, `finit_module`, `delete_module` syscalls |
| File deletion | `unlink*`, `rename*` by users with `auid >= 1000` and root |
| Container runtime | `docker.sock` (Compose hosts) or `containerd.sock` + K8s PKI (Kubernetes nodes) |
| Immutability | `-e 2` last in file — locks ruleset until reboot |

## Per-distro variables (`vars/`)

| Variable | Purpose |
|---|---|
| `auditd_package` | Package name for auditd |
| `audisp_package` | Package name for the audisp plugins |
| `auditd_service` | Systemd service name |
| `auditd_conf_file` | Path to `auditd.conf` |
| `auditd_rules_file` | Path to the hardening rules file in `rules.d/` |
| `auditd_has_augenrules` | Whether `augenrules` is available (falls back to `auditctl -R`) |

## Remote log forwarding

`audisp-syslog` routes audit events to rsyslog. When `syslog_remote_host` is configured (in `quickstart.yml`) and the `logging` role has run, those events are forwarded off-host over TLS. An attacker who subsequently deletes `/var/log/audit/audit.log` cannot recover those already-forwarded events.

## Verification

```bash
# Show loaded rules
sudo auditctl -l

# Confirm immutability is set
sudo auditctl -s | grep enabled    # should show 'enabled 2'

# Watch audit events in real time
sudo ausearch -i -ts recent

# Test an identity file watch (should generate an audit record)
sudo grep '' /etc/shadow
sudo ausearch -k identity -ts recent

# Check audisp-syslog is forwarding
grep -i 'audit' /var/log/syslog | tail -5
```
