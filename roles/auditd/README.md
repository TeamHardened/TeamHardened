# Role: auditd

![Layer: detection](../../docs/diagrams/layer-detection.svg)

## In one sentence

The audit log records security-relevant actions as the kernel sees them, so that after an incident you can tell who changed what, even if the intruder had root and cleared the shell history.

**Assumes:** [audit trails](../../README.md#monitoring-audit-trails-and-accountability). **Builds on:** the [ssh](../ssh/README.md) role (which records who logged in), the [logging](../logging/README.md) role (which copies the records off the server) and the [mail_relay](../mail_relay/README.md) role (which delivers the low-disk warning).

## Concepts

### Records the program cannot suppress

A program's own log says what the program chose to write. The Linux audit system works one level lower: the kernel checks each system call against a set of rules (*was a file in `/etc/ssh` opened for writing? did someone run a command as root?*) and hands a record to the audit daemon, `auditd`, before the call returns to the program. An attacker with root can stop new records from being written, but not take back the ones already made. With remote logging, those are already off the server.

### Who did it: the audit UID

When an admin logs in over SSH, their user ID is stamped on the session as the *audit UID* (`auid`). It survives `sudo` and `su`, so a command run as root still says which admin ran it. Each rule also carries a *key* (`identity`, `sudoers`, `modules`, …), so `sudo ausearch -k identity -i` lists every change to the account files, translated into names.

### What happens to an audit event

<details>
<summary>What happens to an audit event</summary>

The hardening rules are loaded into the kernel and locked until reboot with -e 2. When a system call or a watched file matches a rule, the kernel hands the event to auditd, which writes the record with the rule's key and the audit UID of the admin who logged in. auditd writes it into audit.log, which it rotates itself and ausearch -k searches, and emails a warning when free space runs low. syslog-ng reads each record from audit.log as it is written, under facility local6: a copy goes to a remote collector over TLS, where deleting the local log cannot erase it, and key events go to the chat webhook.

</details>

![What happens to an audit event](diagrams/event-path.svg)

The rules are written to `/etc/audit/rules.d`, where `augenrules` merges them with the distribution's own files. openSUSE's switches syscall auditing off for every process (`-a task,never`), which would leave all of this role's syscall rules silent, so the role removes that one rule, and every run checks that no such rule is loaded.

Locked with `-e 2`, the rules cannot be changed or removed, not even by root, until the server reboots, so an intruder cannot quietly switch off the recording.

### Keeping a year of history

`auditd` rotates its own log by size, keeping about a year of history on a typical small server, and less on a small disk (see [Sizing the log](#sizing-the-log)). It emails a warning when free space runs low, and stops writing records rather than fill the disk completely: a gap in the record is bad, a full disk that stops databases, updates and logins is worse.

## How this project hardens it

### Security threats addressed

| Threat | Mitigation in the code |
|---|---|
| Accounts or passwords changed | [identity files watched](templates/audit.rules.j2#L94 "§doc auditd.rules-identity") |
| Privilege escalation, and root commands with the history cleared | [sudo and su](templates/audit.rules.j2#L174 "§doc auditd.rules-sudo"), [every command run as root](templates/audit.rules.j2#L194 "§doc auditd.rules-root") |
| A backdoor in SSH | [SSH configuration and authorized_keys watched](templates/audit.rules.j2#L147 "§doc auditd.rules-ssh") |
| Persistence through cron or systemd timers | [scheduled tasks watched](templates/audit.rules.j2#L404 "§doc auditd.rules-cron") |
| A rootkit loaded into the kernel | [module loading recorded](templates/audit.rules.j2#L323 "§doc auditd.rules-modules") |
| Tracks covered by deleting files | [deletions and renames by admins and root](templates/audit.rules.j2#L605 "§doc auditd.rules-deletion") |
| A container runtime abused to reach the host, or one project to reach another | [the runtime rules](templates/audit.rules.j2#L435 "§doc auditd.rules-containers"): Docker's or containerd's socket and data; Podman's configuration, ID ranges and admins' podman runs |
| The audit rules switched off | [rules locked until reboot](templates/audit.rules.j2#L753 "§doc auditd.rules-immutable") |
| The records deleted locally | [read from audit.log as they are written](tasks/audisp.yml#L2 "§doc auditd.audisp") and sent off the server by the logging role |
| Audit records crowding the journal | [auditd's syslog plugin kept off](tasks/audisp.yml#L2 "§doc auditd.audisp"): the journal keeps the services' messages, audit.log the records |
| The disk filled, or the record silently stopped | [a warning, then suspension](templates/auditd.conf.j2#L150 "§doc auditd.conf-space") |

### Security measures in detail

The measures are applied in the order listed. Expand each to read what it does and what threat it mitigates.

<details id="identity-file-monitoring">
<summary><strong>Identity file monitoring</strong></summary>

> **Records every write to /etc/passwd, /etc/shadow, /etc/group so unauthorized account changes are captured immediately.**
>
> Adding a new user, changing a password, or modifying group membership are all standard steps in establishing persistence after a system compromise. The audit subsystem watches these files with `-p wa` (write and attribute-change) rules. Any modification generates an audit event with the PID, UID, timestamp, and syscall that caused the change — even if the attacker tries to cover their tracks by deleting shell history afterward.
>
> **Toggle:** [`auditd_identity_file_monitoring_enabled`](defaults/main.yml#L9 "§doc auditd.settings") (default `true`). Turning it off does not permit any new account changes — it only removes the record of them. A 🚨 DANGER warning is printed during the Ansible run if disabled.
>
> **In the code:** [the rules](templates/audit.rules.j2#L94 "§doc auditd.rules-identity").
>
> [Read more 🡽](https://github.com/linux-audit/audit-documentation/wiki)

</details>

<details id="privilege-escalation-logging">
<summary><strong>Privilege escalation logging</strong></summary>

> **Logs every sudo and su invocation, including failures, to provide a complete record of who accessed root and when.**
>
> Failed sudo attempts are as forensically useful as successes — they indicate someone tested their access or tried an unauthorized elevation. The audit rules watch the `sudo` and `su` binaries for execution (`-p x`) so every invocation is recorded at the kernel level, independent of syslog. Because auditd runs in the kernel and writes directly to `/var/log/audit/`, it cannot be silenced by a compromised syslog daemon.
>
> **Toggle:** [`auditd_privilege_escalation_logging_enabled`](defaults/main.yml#L9 "§doc auditd.settings") (default `true`), gating the `execve()`-via-sudo (`privileged-commands`) syscall rule. Turning it off does not change who sudo permits to escalate — it only removes the record of what they ran afterward. A 🚨 DANGER warning is printed during the Ansible run if disabled.
>
> With the [webhook role](../webhook/README.md#privileged-commands-first-alert-then-a-digest) enabled, these records also reach chat: the first command an admin runs as root is posted at once, and everything that admin runs in the following minutes is summarised in one digest.
>
> **In the code:** [the rules](templates/audit.rules.j2#L194 "§doc auditd.rules-root").
>
> [Read more 🡽](https://github.com/linux-audit/audit-documentation/wiki)

</details>

<details id="root-command-timeline">
<summary><strong>Root command timeline</strong></summary>

> **Logs every command executed as root at the syscall level, creating a forensic record that survives shell history deletion.**
>
> Shell history can be cleared with `history -c` or by setting `HISTSIZE=0`. Audit rules that log every `execve()` by `euid=0` cannot be cleared without a reboot (and then only if `auditd` was running). After a compromise, investigators can reconstruct exactly which commands the attacker ran as root, in what order, and with what arguments — even if every log file on disk was wiped.
>
> **Toggle:** [`auditd_root_command_logging_enabled`](defaults/main.yml#L9 "§doc auditd.settings") (default `true`), gating the `root-commands` syscall rule. Root can already run any command regardless of this setting; disabling it only removes the forensic timeline. A 🚨 DANGER warning is printed during the Ansible run if disabled.
>
> **In the code:** [the rules](templates/audit.rules.j2#L194 "§doc auditd.rules-root").
>
> [Read more 🡽](https://github.com/linux-audit/audit-documentation/wiki)

</details>

<details id="ssh-and-sudoers-file-monitoring">
<summary><strong>SSH and sudoers file monitoring</strong></summary>

> **Records modifications to SSH config and sudo rules, which are primary targets for establishing persistent backdoor access.**
>
> Attackers who gain temporary root access commonly add a backdoor by modifying `/etc/ssh/sshd_config` (enabling password auth or adding `AuthorizedKeysFile`), dropping a file in `/etc/sudoers.d/` (granting a service account sudo), or modifying `/etc/ssh/authorized_keys` globally. Audit watches on these paths mean any such modification is recorded with a kernel timestamp that cannot be altered after the fact.
>
> **Toggle:** [`auditd_ssh_sudoers_monitoring_enabled`](defaults/main.yml#L9 "§doc auditd.settings") (default `true`) — shared with [authorized key injection detection](#authorized-key-injection-detection) below, since both watch the same SSH config and sudoers paths. Turning it off does not change who can edit these files, only whether the edit is recorded. A 🚨 DANGER warning is printed during the Ansible run if disabled.
>
> **In the code:** [the rules](templates/audit.rules.j2#L147 "§doc auditd.rules-ssh").
>
> [Read more 🡽](https://github.com/linux-audit/audit-documentation/wiki)

</details>

<details id="authorized-key-injection-detection">
<summary><strong>Authorized key injection detection</strong></summary>

> **Watches all authorized_keys files for additions, which is the most common method of establishing persistent SSH access.**
>
> After gaining initial access, attackers almost universally add their own SSH public key to `~/.ssh/authorized_keys` to ensure they can return even if the initial exploit is patched. Audit watches on all users' `.ssh/` directories record any write to `authorized_keys`, including the process that performed the write and the UID it ran as. This often reveals the persistence attempt within seconds of it occurring.
>
> **Toggle:** shares [`auditd_ssh_sudoers_monitoring_enabled`](defaults/main.yml#L9 "§doc auditd.settings") (default `true`) with [SSH and sudoers file monitoring](#ssh-and-sudoers-file-monitoring) above — there is no separate rule to gate independently, as both are the same underlying SSH config watch. A 🚨 DANGER warning is printed during the Ansible run if disabled.
>
> **In the code:** [the rules](templates/audit.rules.j2#L147 "§doc auditd.rules-ssh").
>
> [Read more 🡽](https://github.com/linux-audit/audit-documentation/wiki)

</details>

<details id="cron-and-systemd-timer-monitoring">
<summary><strong>Cron and systemd timer monitoring</strong></summary>

> **Logs all changes to cron files and systemd timer units, which are the most common locations for attacker persistence.**
>
> A cron job or systemd timer that runs every minute can maintain attacker access even through reboots and user-level remediation. This is such a common persistence technique that it appears in virtually every post-exploitation framework. Audit rules watch `/etc/cron*`, `/var/spool/cron/`, `/etc/systemd/system/`, and related paths. A new file in any of these locations generates an audit event with the full path and creating process.
>
> **Toggle:** [`auditd_cron_monitoring_enabled`](defaults/main.yml#L9 "§doc auditd.settings") (default `true`). Turning it off does not stop a cron job or timer from being installed — it only removes the record of the install. A ⚠️  WARNING is printed during the Ansible run if disabled.
>
> **In the code:** [the rules](templates/audit.rules.j2#L404 "§doc auditd.rules-cron").
>
> [Read more 🡽](https://github.com/linux-audit/audit-documentation/wiki)

</details>

<details id="kernel-module-loading-monitoring">
<summary><strong>Kernel module loading monitoring</strong></summary>

> **Records insmod, modprobe, and the underlying kernel syscalls so rootkit installation is captured at the lowest level.**
>
> A rootkit that loads as a kernel module can hide itself from all userspace tools — ps, ls, netstat, and even auditd itself. But the module loading syscalls (`init_module`, `finit_module`) happen before the rootkit can hide, and they are logged by auditd before any module code runs. These records, forwarded to a remote log server, capture rootkit installation even if the attacker subsequently hides the module from local inspection.
>
> **Toggle:** [`auditd_kernel_module_monitoring_enabled`](defaults/main.yml#L9 "§doc auditd.settings") (default `true`). This does not control whether modules can be loaded (that's MAC policy and kernel lockdown mode) — it only controls whether the load is recorded. A ⚠️  WARNING is printed during the Ansible run if disabled.
>
> **In the code:** [the rules](templates/audit.rules.j2#L323 "§doc auditd.rules-modules").
>
> [Read more 🡽](https://github.com/linux-audit/audit-documentation/wiki)

</details>

<details id="file-deletion-monitoring-by-privileged-users">
<summary><strong>File deletion monitoring by privileged users</strong></summary>

> **Logs file deletions by admins and root, capturing attacker cleanup activity after a compromise.**
>
> After completing an attack, adversaries try to erase evidence by deleting downloaded tools, clearing logs, and removing modified files. Audit rules logging `unlink`, `unlinkat`, `rename`, and `renameat` syscalls by users with `auid>=1000` (interactive users) and `auid=0` (root) capture this cleanup activity. The record shows what was deleted and when — often the most useful signal in forensic investigations.
>
> **Toggle:** [`auditd_file_deletion_monitoring_enabled`](defaults/main.yml#L9 "§doc auditd.settings") (default `true`). It does not stop anyone who could already delete a file from deleting it — it only removes the record of the deletion. A ⚠️  WARNING is printed during the Ansible run if disabled.
>
> **In the code:** [the rules](templates/audit.rules.j2#L605 "§doc auditd.rules-deletion").
>
> [Read more 🡽](https://github.com/linux-audit/audit-documentation/wiki)

</details>

<details id="container-runtime-monitoring-mode-aware">
<summary><strong>Container runtime monitoring (mode-aware)</strong></summary>

> **On Compose hosts watches docker.sock and config; on K8s nodes watches containerd.sock, cluster PKI, and etcd data.**
>
> The privileged interface for each container platform is different. On a Compose host, `docker.sock` grants root-equivalent access to every container. On a Kubernetes node, `containerd.sock` is the equivalent, and `/etc/kubernetes/` holds the cluster's TLS certificates and kubeconfigs — modification of which is equivalent to full cluster takeover. The audit rules are rendered at deploy time to match the actual container mode, watching the right paths without generating noise from paths that don't exist.
>
> **Toggle:** [`auditd_container_runtime_monitoring_enabled`](defaults/main.yml#L9 "§doc auditd.settings") (default `true`). It is independent of `container_platform` — that setting controls which rules are rendered (Kubernetes vs. Compose paths), this flag controls whether they are rendered at all. Disabling it does not change who has access to the runtime socket, only whether use of that access is recorded. A ⚠️  WARNING is printed during the Ansible run if disabled.
>
> **In the code:** [the rules](templates/audit.rules.j2#L435 "§doc auditd.rules-containers").
>
> [Read more 🡽](https://github.com/linux-audit/audit-documentation/wiki)

</details>

<details id="audit-rule-immutability--e-2">
<summary><strong>Audit rule immutability (-e 2)</strong></summary>

> **Locks the audit ruleset after loading so disabling auditing requires a reboot, which itself generates an audit record.**
>
> `auditctl -e 2` puts the audit system in immutable mode: the rules cannot be modified while the kernel is running, not even by root. An attacker who gains root cannot silence the audit trail without rebooting — and a reboot is itself a highly visible event. The immutability flag is the last line in the rules file so it only takes effect after all rules are loaded successfully.
>
> **Toggle:** [`auditd_immutable_enabled`](defaults/main.yml#L9 "§doc auditd.settings") (default `true`). This one is different from the other nine: it is *not* primarily a visibility toggle, it's the mechanism that makes the other nine tamper-resistant. It exists as a variable — rather than staying permanently hardcoded — purely to formalize an operational escape hatch that already existed informally (the template's own comments have long told operators to comment out `-e 2` by hand during rule-debugging sessions). Turning an ad hoc manual edit of a "do not edit manually" file into a reviewable, git-diffable Ansible variable is a maintenance improvement, not a new weakness: anyone who can flip this variable already has write access to this repository/vault and the ability to re-run the playbook, which is a far more direct path to compromising the host than fighting an immutable ruleset. It also cannot be used to retroactively unlock a kernel that is already running with `-e 2` set — that requires a reboot regardless of this variable's value on a later run. The risk is entirely about **forgetting to turn it back on**: a 🚨 DANGER warning (the most severe level used in this role) is printed on every Ansible run where it is disabled, precisely so a temporary debugging setting doesn't quietly become the permanent production posture.
>
> [Read more 🡽](https://github.com/linux-audit/audit-documentation/wiki)
>
> **In the code:** [the -e 2 line](templates/audit.rules.j2#L753 "§doc auditd.rules-immutable").

</details>

## On your runtime

The rules for the container runtime follow `container_platform`:

<details>
<summary><strong>Compose hosts</strong> (Podman or Docker, rootless) — project files, ID ranges, the engine's configuration, and the engine run by people</summary>

Rootless projects have no root daemon and no socket that grants root. What could break a project's isolation, or run code as root, is recorded instead ([the rules](templates/audit.rules.j2#L551 "§doc auditd.rules-projects")):

- changes to the project definitions and the WAF's files (`/etc/projects`), to the root-run `projectctl` helpers, to the subordinate ID ranges that keep projects apart (`/etc/subuid`, `/etc/subgid`) and to the records of verified images;
- changes to the engine's own configuration (Podman's `/etc/containers`, or the launchers of Docker's rootless daemons);
- every `podman` or `docker` command run by a person, including project-admins through `sudo -u ct-<project>`.

Runs started by systemd (updates, health checks) are not recorded, so the log stays readable.

</details>

<details>
<summary><strong>A root Docker daemon</strong> (<code>container_platform: docker_root</code>) — the Docker socket, binary, data and configuration</summary>

Anyone who can use the Docker socket is effectively root, so every access to it is recorded, as are runs of the `docker` binary and direct writes to `/var/lib/docker` and `/etc/docker` ([the rules](templates/audit.rules.j2#L456 "§doc auditd.rules-docker")).

</details>

<details>
<summary><strong>Kubernetes</strong> — containerd, the cluster PKI, kubelet and etcd data</summary>

On a node the runtime is containerd: its socket is recorded like Docker's, and so are writes to the cluster's certificates (`/etc/kubernetes`), the kubelet's data (pod secrets are mounted from there), etcd's data, and runs of `kubectl`, `kubeadm` and `crictl` ([the rules](templates/audit.rules.j2#L483 "§doc auditd.rules-k8s")).

</details>

## Check it yourself

These commands only read; the fourth makes a harmless change that is the point of the test.

1. **The rules are loaded and locked:**

   ```bash
   sudo auditctl -s | grep enabled
   ```

   Expect `enabled 2`: rules locked until reboot.

2. **How many rules are active:**

   ```bash
   sudo auditctl -l | wc -l
   ```

   Over a hundred lines. `sudo auditctl -l` shows them, each ending in its key.

3. **What admins did as root today:**

   ```bash
   sudo ausearch -k privileged-commands -ts today -i | tail -20
   ```

   Each record names the command and `auid=`, the admin who ran it through `sudo`. (`-k root-commands` lists every command run as root, cron jobs included.)

4. **A watched file is recorded.** Re-apply a watched file's own permissions (nothing changes, but the kernel sees an attribute change):

   ```bash
   sudo chmod --reference=/etc/gshadow /etc/gshadow
   sudo ausearch -k identity -ts recent -i | tail -5
   ```

   A record with `name=/etc/gshadow` and your user as `auid`.

5. **syslog-ng reads the audit log, and the journal holds no copy:**

   ```bash
   sudo syslog-ng-ctl stats | grep 'audit.log'; journalctl -t audispd --since today | wc -l
   ```

   A `processed` count that grows from one run of the command to the next, and `0`: audit records are in `audit.log` (and, with `syslog_remote_host`, on the collector), not in the journal.

## Running it

### Changing the rules

With `-e 2` the running kernel refuses rule changes, so a run that changes the rules writes them to disk and says that they take effect at the next reboot. Plan rule changes with a reboot window.

### Sizing the log

Retention is set by size: `num_logs` files of `max_log_file` MiB each (75 × 50 MiB ≈ 3.7 GiB, about a year at 10 MiB a day), two keys of auditd's own `auditd.conf`. To size it for your server, let it run a normal week, then:

```bash
sudo ls -l --time-style=+%F /var/log/audit/   # file dates show how fast 50 MiB fills up
# MiB per day = 50 / days per file
# num_logs    = MiB per day × 365 / 50   (round up, max 999)
```

and set it in your deployment's `settings.yml`, with any other `auditd.conf` key you change:

```yaml
auditd_conf:
  num_logs: 150
```

Raising `num_logs` never deletes anything; lowering it deletes the oldest files at the next rotation. auditd does not compress, so reserve the whole total on `/var`. On a small disk the default keeps fewer files, at most `auditd_disk_share_percent` of the filesystem that holds `/var/log/audit` (20%, or 70% when it is a volume of its own, which with ext4's reserve keeps a full history below the monitoring server's 80% disk warning: [separate volumes](../base/README.md#separate-volumes-for-what-can-fill-the-disk)) ([sized to the disk](tasks/configure.yml#L63 "§doc auditd.disk-share")), and the run says how much that is; a `num_logs` you set is kept, with a warning on every run while it is larger. If the disk cannot hold a year, keep a shorter local window and rely on the [remote copy](../logging/README.md#remote-syslog-over-tls).

Once every file is full and auditd deletes the oldest, each run [says how many days the history reaches back](tasks/configure.yml#L92 "§doc auditd.history-days"), and warns below `auditd_history_warn_days` (90): a host that does more records more, so the same size lasts months on one and days on another. `sudo aureport --key --summary --input-logs` shows which rules fill it.

### When logging was suspended

At `admin_space_left` MiB free, auditd stops writing records until space is freed and `sudo systemctl restart auditd` is run (or the server reboots). The warning email at `space_left` is there so you never reach this point.

## Where it lives in the code

- **Settings you change:** [`auditd_conf`, the rule groups and immutability](defaults/main.yml#L9 "§doc auditd.settings") ([checked](tasks/configure.yml#L17 "§doc auditd.conf-checks")).
- **The rules**, `templates/audit.rules.j2`, each with the threat it records: [the audit log itself](templates/audit.rules.j2#L62 "§doc auditd.rules-logs") · [identity, sudoers, PAM](templates/audit.rules.j2#L94 "§doc auditd.rules-identity") · [SSH](templates/audit.rules.j2#L147 "§doc auditd.rules-ssh") · [sudo and su](templates/audit.rules.j2#L174 "§doc auditd.rules-sudo") · [root commands](templates/audit.rules.j2#L194 "§doc auditd.rules-root") · [privileged binaries](templates/audit.rules.j2#L241 "§doc auditd.rules-privileged") · [network configuration](templates/audit.rules.j2#L288 "§doc auditd.rules-network") · [kernel modules](templates/audit.rules.j2#L323 "§doc auditd.rules-modules") · [time](templates/audit.rules.j2#L358 "§doc auditd.rules-time") · [AppArmor and SELinux](templates/audit.rules.j2#L381 "§doc auditd.rules-mac") · [cron and timers](templates/audit.rules.j2#L404 "§doc auditd.rules-cron") · [container runtime](templates/audit.rules.j2#L435 "§doc auditd.rules-containers") ([rootless projects](templates/audit.rules.j2#L551 "§doc auditd.rules-projects"), [a root Docker daemon](templates/audit.rules.j2#L456 "§doc auditd.rules-docker"), [Kubernetes](templates/audit.rules.j2#L483 "§doc auditd.rules-k8s")) · [deletions](templates/audit.rules.j2#L605 "§doc auditd.rules-deletion") · [denied access](templates/audit.rules.j2#L635 "§doc auditd.rules-denied") · [network operations](templates/audit.rules.j2#L669 "§doc auditd.rules-netops") · [crypto tools](templates/audit.rules.j2#L721 "§doc auditd.rules-crypto") · [immutability](templates/audit.rules.j2#L753 "§doc auditd.rules-immutable")
- **The daemon**, `templates/auditd.conf.j2`: [rotation and retention](templates/auditd.conf.j2#L51 "§doc auditd.conf-rotation") · [low-disk warning and suspension](templates/auditd.conf.j2#L150 "§doc auditd.conf-space")
- **The tasks:** [the distribution's rule that switches syscall auditing off removed](tasks/distro_rules.yml#L2 "§doc auditd.task-never") · [rules deployed](tasks/configure.yml#L171 "§doc auditd.deploy-rules") · [changes held for a reboot when locked](tasks/configure.yml#L198 "§doc auditd.immutable-detect") · [rules loaded](tasks/configure.yml#L215 "§doc auditd.load") · [the syslog plugin kept off](tasks/audisp.yml#L2 "§doc auditd.audisp")
- **Per distribution**, package, service and file names: `vars/Debian.yml`, `vars/RedHat.yml`, `vars/Suse.yml`.

## Trade-offs

- **The rule switches are visibility only.** Turning one off allows nothing new, but removes the record you would need after an incident.
- **Immutability makes rule changes wait for a reboot.** That is the point: turning it off lets root switch the recording off without a trace.
- **Suspending logging on a nearly full disk leaves a gap** in the record, chosen over a full disk; the earlier warning email is the guard.
- **Recording every root command is busy.** Cron jobs, timers and health checks produce most of the volume; size the log for it.

## Going further

- [Linux audit documentation 🡽](https://github.com/linux-audit/audit-documentation/wiki): rules, `ausearch` and `aureport`.
- [auditctl(8) 🡽](https://man7.org/linux/man-pages/man8/auditctl.8.html) and [auditd.conf(5) 🡽](https://man7.org/linux/man-pages/man5/auditd.conf.5.html).
- [The logging role](../logging/README.md): how the records leave the server.
