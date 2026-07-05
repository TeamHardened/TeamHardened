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

## Security measures in detail

The measures are applied in the order listed. Expand each to read what it does and what threat it mitigates.

<details id="identity-file-monitoring">
<summary><strong>Identity file monitoring</strong></summary>

> **Records every write to /etc/passwd, /etc/shadow, /etc/group so unauthorized account changes are captured immediately.**
>
> Adding a new user, changing a password, or modifying group membership are all standard steps in establishing persistence after a system compromise. The audit subsystem watches these files with `-p wa` (write and attribute-change) rules. Any modification generates an audit event with the PID, UID, timestamp, and syscall that caused the change — even if the attacker tries to cover their tracks by deleting shell history afterward.
>
> [Read more ↗](https://github.com/linux-audit/audit-documentation/wiki)

</details>

<details id="privilege-escalation-logging">
<summary><strong>Privilege escalation logging</strong></summary>

> **Logs every sudo and su invocation, including failures, to provide a complete record of who accessed root and when.**
>
> Failed sudo attempts are as forensically useful as successes — they indicate someone tested their access or tried an unauthorized elevation. The audit rules watch the `sudo` and `su` binaries for execution (`-p x`) so every invocation is recorded at the kernel level, independent of syslog. Because auditd runs in the kernel and writes directly to `/var/log/audit/`, it cannot be silenced by a compromised syslog daemon.
>
> [Read more ↗](https://github.com/linux-audit/audit-documentation/wiki)

</details>

<details id="root-command-timeline">
<summary><strong>Root command timeline</strong></summary>

> **Logs every command executed as root at the syscall level, creating a forensic record that survives shell history deletion.**
>
> Shell history can be cleared with `history -c` or by setting `HISTSIZE=0`. Audit rules that log every `execve()` by `euid=0` cannot be cleared without a reboot (and then only if `auditd` was running). After a compromise, investigators can reconstruct exactly which commands the attacker ran as root, in what order, and with what arguments — even if every log file on disk was wiped.
>
> [Read more ↗](https://github.com/linux-audit/audit-documentation/wiki)

</details>

<details id="ssh-and-sudoers-file-monitoring">
<summary><strong>SSH and sudoers file monitoring</strong></summary>

> **Records modifications to SSH config and sudo rules, which are primary targets for establishing persistent backdoor access.**
>
> Attackers who gain temporary root access commonly add a backdoor by modifying `/etc/ssh/sshd_config` (enabling password auth or adding `AuthorizedKeysFile`), dropping a file in `/etc/sudoers.d/` (granting a service account sudo), or modifying `/etc/ssh/authorized_keys` globally. Audit watches on these paths mean any such modification is recorded with a kernel timestamp that cannot be altered after the fact.
>
> [Read more ↗](https://github.com/linux-audit/audit-documentation/wiki)

</details>

<details id="authorized-key-injection-detection">
<summary><strong>Authorized key injection detection</strong></summary>

> **Watches all authorized_keys files for additions, which is the most common method of establishing persistent SSH access.**
>
> After gaining initial access, attackers almost universally add their own SSH public key to `~/.ssh/authorized_keys` to ensure they can return even if the initial exploit is patched. Audit watches on all users' `.ssh/` directories record any write to `authorized_keys`, including the process that performed the write and the UID it ran as. This often reveals the persistence attempt within seconds of it occurring.
>
> [Read more ↗](https://github.com/linux-audit/audit-documentation/wiki)

</details>

<details id="cron-and-systemd-timer-monitoring">
<summary><strong>Cron and systemd timer monitoring</strong></summary>

> **Logs all changes to cron files and systemd timer units, which are the most common locations for attacker persistence.**
>
> A cron job or systemd timer that runs every minute can maintain attacker access even through reboots and user-level remediation. This is such a common persistence technique that it appears in virtually every post-exploitation framework. Audit rules watch `/etc/cron*`, `/var/spool/cron/`, `/etc/systemd/system/`, and related paths. A new file in any of these locations generates an audit event with the full path and creating process.
>
> [Read more ↗](https://github.com/linux-audit/audit-documentation/wiki)

</details>

<details id="kernel-module-loading-monitoring">
<summary><strong>Kernel module loading monitoring</strong></summary>

> **Records insmod, modprobe, and the underlying kernel syscalls so rootkit installation is captured at the lowest level.**
>
> A rootkit that loads as a kernel module can hide itself from all userspace tools — ps, ls, netstat, and even auditd itself. But the module loading syscalls (`init_module`, `finit_module`) happen before the rootkit can hide, and they are logged by auditd before any module code runs. These records, forwarded to a remote log server, capture rootkit installation even if the attacker subsequently hides the module from local inspection.
>
> [Read more ↗](https://github.com/linux-audit/audit-documentation/wiki)

</details>

<details id="file-deletion-monitoring-by-privileged-users">
<summary><strong>File deletion monitoring by privileged users</strong></summary>

> **Logs file deletions by admins and root, capturing attacker cleanup activity after a compromise.**
>
> After completing an attack, adversaries try to erase evidence by deleting downloaded tools, clearing logs, and removing modified files. Audit rules logging `unlink`, `unlinkat`, `rename`, and `renameat` syscalls by users with `auid>=1000` (interactive users) and `auid=0` (root) capture this cleanup activity. The record shows what was deleted and when — often the most useful signal in forensic investigations.
>
> [Read more ↗](https://github.com/linux-audit/audit-documentation/wiki)

</details>

<details id="container-runtime-monitoring-mode-aware">
<summary><strong>Container runtime monitoring (mode-aware)</strong></summary>

> **On Compose hosts watches docker.sock and config; on K8s nodes watches containerd.sock, cluster PKI, and etcd data.**
>
> The privileged interface for each container mode is different. On a Compose host, `docker.sock` grants root-equivalent access to every container. On a Kubernetes node, `containerd.sock` is the equivalent, and `/etc/kubernetes/` holds the cluster's TLS certificates and kubeconfigs — modification of which is equivalent to full cluster takeover. The audit rules are rendered at deploy time to match the actual container mode, watching the right paths without generating noise from paths that don't exist.
>
> [Read more ↗](https://github.com/linux-audit/audit-documentation/wiki)

</details>

<details id="audit-rule-immutability--e-2">
<summary><strong>Audit rule immutability (-e 2)</strong></summary>

> **Locks the audit ruleset after loading so disabling auditing requires a reboot, which itself generates an audit record.**
>
> `auditctl -e 2` puts the audit system in immutable mode: the rules cannot be modified while the kernel is running, not even by root. An attacker who gains root cannot silence the audit trail without rebooting — and a reboot is itself a highly visible event. The immutability flag is the last line in the rules file so it only takes effect after all rules are loaded successfully.
>
> [Read more ↗](https://github.com/linux-audit/audit-documentation/wiki)

</details>
