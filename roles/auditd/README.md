# Role: auditd

Installs the Linux Audit daemon, deploys a comprehensive set of hardening rules, and forwards audit events to syslog for remote collection. Unlike application-level logging (which a compromised application can suppress), auditd writes records in the kernel before control returns to userspace — an attacker with root cannot prevent the records from being generated, only from being read locally if they act fast enough.

## What it does

1. **Installs** `auditd` and the audisp plugins package (package names differ by distribution — see `vars/`).
2. **Deploys `auditd.conf`** — auditd rotates `audit.log` itself by size (about a year of history by default, see [Audit log rotation and retention](#audit-log-rotation-and-retention)), emails a warning when the disk runs low, and suspends logging (rather than halting the host) when it is nearly full.
3. **Deploys hardening audit rules** (`/etc/audit/rules.d/hardening.rules`) — loaded via `augenrules --load` for a live reload without a full daemon restart.
4. **Configures audisp-syslog** — forwards all audit events to syslog-ng (facility `LOG_LOCAL6`), which the `logging` role optionally forwards off-host over TLS.
5. **Enables and starts auditd** — using the systemd module (not service) because RHEL-family systemd has special auditd signal handling.

### What happens to an audit event

```mermaid
flowchart TD
    RULES["/etc/audit/rules.d/hardening.rules<br/>loaded by augenrules; -e 2 locks them<br/>until reboot (auditd_immutable_enabled)"] -.-> K
    K["Kernel audit subsystem<br/>a syscall or watched file matches a rule"] --> AD["auditd"]
    AD --> LOG[("/var/log/audit/audit.log<br/>rotated by auditd itself<br/>(default 75 files x 50 MiB)")]
    LOG --> INV["ausearch -k key / aureport<br/>local investigation"]
    AD -->|"free space below auditd_space_left_mb"| MAIL["warning email via sendmail<br/>(mail_relay)"]
    AD --> PLUG["dispatcher → audisp-syslog plugin<br/>facility local6, program audispd"]
    PLUG --> SNG["syslog-ng (logging role)"]
    SNG -->|"syslog_remote_host set"| REM["Remote collector over TLS<br/>(survives local deletion)"]
    SNG -->|"webhook role: identity, sudoers, pam,<br/>sshd-config, kernel-module, user* keys"| WH["Chat webhook"]
    SNG -->|"webhook role: privileged-commands<br/>first one per admin, then a digest"| WH
```

Each rule carries a key (`-k identity`, `-k sudoers`, …); search by key with `sudo ausearch -k <key> -i` . The record also holds the admin's audit UID (`auid`), which `pam_loginuid` sets at SSH login and `sudo` does not change, so `root` actions stay attributable to a person.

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
| Log tampering after compromise | `audisp-syslog` forwards events to syslog-ng in real time; once forwarded off-host via the `logging` role, local deletion cannot erase them |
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

## Variables

Every rule category below is enabled by default. Each variable is a
**visibility** toggle only — disabling one does not permit anything new to
happen on the host, it only removes the kernel-level record of that category
of activity. Disabling any of them logs a warning (🚨 DANGER or ⚠️  WARNING,
per the table) during the Ansible run so a disabled measure is never silent.

| Variable | Default | What disabling it does |
|---|---|---|
| `auditd_identity_file_monitoring_enabled` | `true` | 🚨 Stops recording writes to `/etc/passwd`, `/etc/shadow`, `/etc/group`, `/etc/gshadow` |
| `auditd_privilege_escalation_logging_enabled` | `true` | 🚨 Stops recording commands executed via sudo escalation (`auid>=1000` → `euid=0`) |
| `auditd_root_command_logging_enabled` | `true` | 🚨 Stops recording every `execve()` made as `euid=0` (the root command timeline) |
| `auditd_ssh_sudoers_monitoring_enabled` | `true` | 🚨 Stops recording writes to SSH config (`sshd_config`, `sshd_config.d/`, `/etc/ssh/`) and sudoers (`/etc/sudoers`, `/etc/sudoers.d/`) — covers both "SSH and sudoers file monitoring" and "authorized key injection detection" as one flag, since both watch the same paths |
| `auditd_cron_monitoring_enabled` | `true` | ⚠️  Stops recording changes to cron files and systemd timer units |
| `auditd_kernel_module_monitoring_enabled` | `true` | ⚠️  Stops recording kernel module load/unload (binary execution and `init_module`/`finit_module`/`delete_module` syscalls) |
| `auditd_file_deletion_monitoring_enabled` | `true` | ⚠️  Stops recording `unlink`/`unlinkat`/`rename`/`renameat` by interactive users and root |
| `auditd_container_runtime_monitoring_enabled` | `true` | ⚠️  Stops recording access to the container runtime socket/config/data for the host's `container_mode` |
| `auditd_immutable_enabled` | `true` | 🚨 Requests `-e 1` instead of `-e 2` — root can modify or clear the audit ruleset without a reboot. See [Audit rule immutability](#audit-rule-immutability--e-2) below for why this one is different from the rest and should essentially never be turned off in production |

Not every rule in `audit.rules.j2` has a toggle. Sections that are not one of
the 10 documented measures above (audit log self-monitoring, PAM config
watches, sudo/su binary execution, privileged binary access, network config
changes, time changes, MAC config, unauthorized access attempts, privileged
network operations, and crypto tool execution) remain unconditional — they
back other roles' guarantees or are considered baseline and not worth the
operational flexibility of a toggle.

## Per-distro variables (`vars/`)

| Variable | Purpose |
|---|---|
| `auditd_package` | Package name for auditd |
| `audisp_package` | Package name for the audisp plugins |
| `auditd_service` | Systemd service name |
| `auditd_conf_file` | Path to `auditd.conf` |
| `auditd_rules_file` | Path to the hardening rules file in `rules.d/` |
| `auditd_has_augenrules` | Whether `augenrules` is available (falls back to `auditctl -R`) |

## Audit log rotation and retention

auditd is the **only** rotator of `/var/log/audit/audit.log` (`max_log_file_action = ROTATE`). There is no logrotate stanza for it: two programs rotating one file race each other (logrotate renames `audit.log.1` while auditd renumbers its files), which loses or overwrites history, and auditd rotates safely between records. Earlier versions also had a logrotate stanza in `/etc/logrotate.d/security`; the role removes it on existing hosts. Old logrotate archives (`audit.log.N.gz`) are left in place as evidence (auditd ignores them), so delete them by hand once you no longer need them.

Rotation is by **size**, so retention in days depends on how many audit records the host produces:

| Variable | Default | Meaning |
|---|---|---|
| `auditd_max_log_file_mb` | `50` | Size of each file before auditd starts a new one |
| `auditd_num_logs` | `75` | Files kept, including the active `audit.log` (2–999); the oldest is deleted when a new one starts |
| `auditd_space_left_mb` | `1024` | Free space (MiB) on the filesystem holding `/var/log/audit` at which auditd emails a warning |
| `auditd_admin_space_left_mb` | `256` | Free space (MiB) at which auditd **suspends** logging so it cannot fill the disk (must be below `auditd_space_left_mb`) |
| `auditd_disk_full_action` | `ROTATE` | What auditd does if the disk is completely full anyway |

**Sizing assumption.** 50 MiB × 75 files ≈ 3.7 GiB, which is the playbook's 52-week retention target **if the host writes about 10 MiB of audit records per day**, a typical small server with these rules (every root command is recorded, so cron jobs, timers, the scanning roles and container health checks dominate). auditd does not compress its files, so reserve the whole total on `/var`. To size it for your host, let it run a normal week, then:

```bash
sudo ls -l --time-style=+%F /var/log/audit/   # file dates show how fast 50 MiB fills up
# MiB per day = 50 / days per file
# auditd_num_logs = MiB per day × 365 / auditd_max_log_file_mb   (round up, max 999)
```

Raising `auditd_num_logs` never deletes anything. Lowering it deletes the oldest files at the next rotation. If the disk cannot hold a year, keep a shorter local window and rely on the remote copy (`audisp-syslog` → [remote syslog](../logging/README.md#remote-syslog-over-tls)).

**Low-disk alerts.** `space_left_action = email` makes auditd pipe a message to `/usr/lib/sendmail`, which is Postfix's local `sendmail` program on every supported distribution. That is not an SMTP connection, so it works with the [mail_relay](../mail_relay/README.md) role's null client even though Postfix listens on no port: the message is queued on disk and relayed, and `root` is redirected to `alert_email`. auditd also writes each warning to syslog, which is forwarded off-host. At `auditd_admin_space_left_mb` auditd stops writing records (an audit gap) until space is freed and `sudo systemctl restart auditd` is run (or the host reboots). That is better than filling the disk to 100 % and breaking databases, updates and logins. The email at `auditd_space_left_mb` is there so you never reach this point.

## Remote log forwarding

`audisp-syslog` routes audit events to syslog-ng. When `syslog_remote_host` is configured (in `features.yml`) and the `logging` role has run, those events are forwarded off-host over TLS. An attacker who subsequently deletes `/var/log/audit/audit.log` cannot recover those already-forwarded events.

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

# Check audisp-syslog is forwarding (program "audispd", facility local6;
# the general log is /var/log/syslog on Debian/Ubuntu, /var/log/messages elsewhere)
sudo grep -h 'audispd' /var/log/syslog /var/log/messages 2>/dev/null | tail -5
```

## Security measures in detail

The measures are applied in the order listed. Expand each to read what it does and what threat it mitigates.

<details id="identity-file-monitoring">
<summary><strong>Identity file monitoring</strong></summary>

> **Records every write to /etc/passwd, /etc/shadow, /etc/group so unauthorized account changes are captured immediately.**
>
> Adding a new user, changing a password, or modifying group membership are all standard steps in establishing persistence after a system compromise. The audit subsystem watches these files with `-p wa` (write and attribute-change) rules. Any modification generates an audit event with the PID, UID, timestamp, and syscall that caused the change — even if the attacker tries to cover their tracks by deleting shell history afterward.
>
> **Toggle:** `auditd_identity_file_monitoring_enabled` (default `true`). Turning it off does not permit any new account changes — it only removes the record of them. A 🚨 DANGER warning is printed during the Ansible run if disabled.
>
> [Read more 🡽](https://github.com/linux-audit/audit-documentation/wiki)

</details>

<details id="privilege-escalation-logging">
<summary><strong>Privilege escalation logging</strong></summary>

> **Logs every sudo and su invocation, including failures, to provide a complete record of who accessed root and when.**
>
> Failed sudo attempts are as forensically useful as successes — they indicate someone tested their access or tried an unauthorized elevation. The audit rules watch the `sudo` and `su` binaries for execution (`-p x`) so every invocation is recorded at the kernel level, independent of syslog. Because auditd runs in the kernel and writes directly to `/var/log/audit/`, it cannot be silenced by a compromised syslog daemon.
>
> **Toggle:** `auditd_privilege_escalation_logging_enabled` (default `true`), gating the `execve()`-via-sudo (`privileged-commands`) syscall rule. Turning it off does not change who sudo permits to escalate — it only removes the record of what they ran afterward. A 🚨 DANGER warning is printed during the Ansible run if disabled.
>
> With the [webhook role](../webhook/README.md#privileged-commands-first-alert-then-a-digest) enabled, these records also reach chat: the first command an admin runs as root is posted at once, and everything that admin runs in the following minutes is summarised in one digest.
>
> [Read more 🡽](https://github.com/linux-audit/audit-documentation/wiki)

</details>

<details id="root-command-timeline">
<summary><strong>Root command timeline</strong></summary>

> **Logs every command executed as root at the syscall level, creating a forensic record that survives shell history deletion.**
>
> Shell history can be cleared with `history -c` or by setting `HISTSIZE=0`. Audit rules that log every `execve()` by `euid=0` cannot be cleared without a reboot (and then only if `auditd` was running). After a compromise, investigators can reconstruct exactly which commands the attacker ran as root, in what order, and with what arguments — even if every log file on disk was wiped.
>
> **Toggle:** `auditd_root_command_logging_enabled` (default `true`), gating the `root-commands` syscall rule. Root can already run any command regardless of this setting; disabling it only removes the forensic timeline. A 🚨 DANGER warning is printed during the Ansible run if disabled.
>
> [Read more 🡽](https://github.com/linux-audit/audit-documentation/wiki)

</details>

<details id="ssh-and-sudoers-file-monitoring">
<summary><strong>SSH and sudoers file monitoring</strong></summary>

> **Records modifications to SSH config and sudo rules, which are primary targets for establishing persistent backdoor access.**
>
> Attackers who gain temporary root access commonly add a backdoor by modifying `/etc/ssh/sshd_config` (enabling password auth or adding `AuthorizedKeysFile`), dropping a file in `/etc/sudoers.d/` (granting a service account sudo), or modifying `/etc/ssh/authorized_keys` globally. Audit watches on these paths mean any such modification is recorded with a kernel timestamp that cannot be altered after the fact.
>
> **Toggle:** `auditd_ssh_sudoers_monitoring_enabled` (default `true`) — shared with [authorized key injection detection](#authorized-key-injection-detection) below, since both watch the same SSH config and sudoers paths. Turning it off does not change who can edit these files, only whether the edit is recorded. A 🚨 DANGER warning is printed during the Ansible run if disabled.
>
> [Read more 🡽](https://github.com/linux-audit/audit-documentation/wiki)

</details>

<details id="authorized-key-injection-detection">
<summary><strong>Authorized key injection detection</strong></summary>

> **Watches all authorized_keys files for additions, which is the most common method of establishing persistent SSH access.**
>
> After gaining initial access, attackers almost universally add their own SSH public key to `~/.ssh/authorized_keys` to ensure they can return even if the initial exploit is patched. Audit watches on all users' `.ssh/` directories record any write to `authorized_keys`, including the process that performed the write and the UID it ran as. This often reveals the persistence attempt within seconds of it occurring.
>
> **Toggle:** shares `auditd_ssh_sudoers_monitoring_enabled` (default `true`) with [SSH and sudoers file monitoring](#ssh-and-sudoers-file-monitoring) above — there is no separate rule to gate independently, as both are the same underlying SSH config watch. A 🚨 DANGER warning is printed during the Ansible run if disabled.
>
> [Read more 🡽](https://github.com/linux-audit/audit-documentation/wiki)

</details>

<details id="cron-and-systemd-timer-monitoring">
<summary><strong>Cron and systemd timer monitoring</strong></summary>

> **Logs all changes to cron files and systemd timer units, which are the most common locations for attacker persistence.**
>
> A cron job or systemd timer that runs every minute can maintain attacker access even through reboots and user-level remediation. This is such a common persistence technique that it appears in virtually every post-exploitation framework. Audit rules watch `/etc/cron*`, `/var/spool/cron/`, `/etc/systemd/system/`, and related paths. A new file in any of these locations generates an audit event with the full path and creating process.
>
> **Toggle:** `auditd_cron_monitoring_enabled` (default `true`). Turning it off does not stop a cron job or timer from being installed — it only removes the record of the install. A ⚠️  WARNING is printed during the Ansible run if disabled.
>
> [Read more 🡽](https://github.com/linux-audit/audit-documentation/wiki)

</details>

<details id="kernel-module-loading-monitoring">
<summary><strong>Kernel module loading monitoring</strong></summary>

> **Records insmod, modprobe, and the underlying kernel syscalls so rootkit installation is captured at the lowest level.**
>
> A rootkit that loads as a kernel module can hide itself from all userspace tools — ps, ls, netstat, and even auditd itself. But the module loading syscalls (`init_module`, `finit_module`) happen before the rootkit can hide, and they are logged by auditd before any module code runs. These records, forwarded to a remote log server, capture rootkit installation even if the attacker subsequently hides the module from local inspection.
>
> **Toggle:** `auditd_kernel_module_monitoring_enabled` (default `true`). This does not control whether modules can be loaded (that's MAC policy and kernel lockdown mode) — it only controls whether the load is recorded. A ⚠️  WARNING is printed during the Ansible run if disabled.
>
> [Read more 🡽](https://github.com/linux-audit/audit-documentation/wiki)

</details>

<details id="file-deletion-monitoring-by-privileged-users">
<summary><strong>File deletion monitoring by privileged users</strong></summary>

> **Logs file deletions by admins and root, capturing attacker cleanup activity after a compromise.**
>
> After completing an attack, adversaries try to erase evidence by deleting downloaded tools, clearing logs, and removing modified files. Audit rules logging `unlink`, `unlinkat`, `rename`, and `renameat` syscalls by users with `auid>=1000` (interactive users) and `auid=0` (root) capture this cleanup activity. The record shows what was deleted and when — often the most useful signal in forensic investigations.
>
> **Toggle:** `auditd_file_deletion_monitoring_enabled` (default `true`). It does not stop anyone who could already delete a file from deleting it — it only removes the record of the deletion. A ⚠️  WARNING is printed during the Ansible run if disabled.
>
> [Read more 🡽](https://github.com/linux-audit/audit-documentation/wiki)

</details>

<details id="container-runtime-monitoring-mode-aware">
<summary><strong>Container runtime monitoring (mode-aware)</strong></summary>

> **On Compose hosts watches docker.sock and config; on K8s nodes watches containerd.sock, cluster PKI, and etcd data.**
>
> The privileged interface for each container mode is different. On a Compose host, `docker.sock` grants root-equivalent access to every container. On a Kubernetes node, `containerd.sock` is the equivalent, and `/etc/kubernetes/` holds the cluster's TLS certificates and kubeconfigs — modification of which is equivalent to full cluster takeover. The audit rules are rendered at deploy time to match the actual container mode, watching the right paths without generating noise from paths that don't exist.
>
> **Toggle:** `auditd_container_runtime_monitoring_enabled` (default `true`). It is independent of `container_mode` — that setting controls which rules are rendered (Kubernetes vs. Compose paths), this flag controls whether they are rendered at all. Disabling it does not change who has access to the runtime socket, only whether use of that access is recorded. A ⚠️  WARNING is printed during the Ansible run if disabled.
>
> [Read more 🡽](https://github.com/linux-audit/audit-documentation/wiki)

</details>

<details id="audit-rule-immutability--e-2">
<summary><strong>Audit rule immutability (-e 2)</strong></summary>

> **Locks the audit ruleset after loading so disabling auditing requires a reboot, which itself generates an audit record.**
>
> `auditctl -e 2` puts the audit system in immutable mode: the rules cannot be modified while the kernel is running, not even by root. An attacker who gains root cannot silence the audit trail without rebooting — and a reboot is itself a highly visible event. The immutability flag is the last line in the rules file so it only takes effect after all rules are loaded successfully.
>
> **Toggle:** `auditd_immutable_enabled` (default `true`). This one is different from the other nine: it is *not* primarily a visibility toggle, it's the mechanism that makes the other nine tamper-resistant. It exists as a variable — rather than staying permanently hardcoded — purely to formalize an operational escape hatch that already existed informally (the template's own comments have long told operators to comment out `-e 2` by hand during rule-debugging sessions). Turning an ad hoc manual edit of a "do not edit manually" file into a reviewable, git-diffable Ansible variable is a maintenance improvement, not a new weakness: anyone who can flip this variable already has write access to this repository/vault and the ability to re-run the playbook, which is a far more direct path to compromising the host than fighting an immutable ruleset. It also cannot be used to retroactively unlock a kernel that is already running with `-e 2` set — that requires a reboot regardless of this variable's value on a later run. The risk is entirely about **forgetting to turn it back on**: a 🚨 DANGER warning (the most severe level used in this role) is printed on every Ansible run where it is disabled, precisely so a temporary debugging setting doesn't quietly become the permanent production posture.
>
> [Read more 🡽](https://github.com/linux-audit/audit-documentation/wiki)

</details>
