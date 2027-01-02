# Role: logging

![Layer: response](../../docs/diagrams/layer-response.svg)

## In one sentence

Logs are the record of what happened on a server; this role keeps a year of them on the server, copies the important ones to another machine as they happen, so an intruder cannot erase them, and tells you when the server tries to reach somewhere it should not.

**Assumes:** [audit trails](../../README.md#monitoring-audit-trails-and-accountability). **Builds on:** the [firewall](../firewall/README.md) (whose blocked-connection lines it watches); the [auditd](../auditd/README.md), [ids](../ids/README.md) and [webhook](../webhook/README.md) roles send their events through it.

## Concepts

### Where the logs go

<details>
<summary>Where the logs go</summary>

Events come from four kinds of source: logins through SSH, sudo and PAM; the kernel, including firewall drops and out-of-memory kills; the detectors Samhain and Suricata; and two log files, auditd's audit log and fail2ban's ban log. syslog-ng receives them all, sorts them by facility, and has its configuration checked before every restart. It writes them (all but the audit records, which are in the audit log already) to three local files (authentication, general and kernel), rotated weekly with 52 kept; sends them to a remote collector over TLS, queued on disk while the collector is unreachable; and, with egress filtering, writes blocked outbound connections to their own log, which is emailed as a daily digest.

</details>

![Where the logs go](diagrams/log-path.svg)

Programs tag each message with a *facility*, who is speaking (`auth` for logins, `kern` for the kernel, `local6` for the audit log, …), and the system logger, `syslog-ng`, sorts by it.

### A copy the intruder cannot reach

The first thing an intruder with root does is delete or edit the logs that show how they got in. A copy on another machine, sent as each line is written, defeats that: by the time they can reach the files, the evidence is already elsewhere. The copy travels over TLS, so nobody in between can read or forge it, and when the collector is down syslog-ng queues the lines on disk and sends them later.

### A year of history

Intrusions are often discovered months later. Every security log keeps 52 weekly rotations, compressed. Rotation needs care: logrotate accepts each log in only one place, and a second entry for the same file makes it skip the *whole* later file, so its logs quietly stop rotating until the disk fills. Every log therefore has exactly one owner, and every run checks it.

A year is counted in rotations, not days, and a flood (a program logging the same error a thousand times a second) can fill a disk long before the week is out. Every log this playbook rotates is therefore also rotated early once it passes `log_rotate_max_size_mb` (100 MiB), checked every hour. The trade-off: a log that floods uses up its 52 copies sooner, so its oldest history goes first; the flood itself is kept, compressed, and the remote collector still has everything. The audit log and the journal are not rotated by logrotate: auditd keeps a share of its disk ([auditd](../auditd/README.md)) and the journal 10% of its own.

### Hearing about a server that calls out

Malware that lands on a server usually tries to contact its operator first. Where outgoing traffic is limited (with egress filtering, for every project, and for the WAF), the firewall blocks that attempt and logs a line; this role collects those lines into their own log and emails a daily digest, so a blocked call does not go unnoticed.

### Turning alerts into email

Every alert on this server, whatever raised it, arrives here as log lines: `host-alert` ([base](../base/README.md) role) writes each one on a facility of its own, `local3`. This role gathers those lines into `/var/log/host-alerts.log`, and a small service, the **alert mailer**, puts each alert back together and emails its summary through the [mail relay](../mail_relay/README.md). Because the email is built from what was logged, what reached your inbox is always what the logs and the remote collector hold. With a collector you can also let the **collector** send the email instead: then an intruder with root here cannot stop an alert that has already left.

Writing to the log needs no privilege, so anyone on the server could write a line that looks like an alert. Only lines whose sender the kernel reports as root, or as one of a few service accounts, count as alerts.

## How this project hardens it

### Security threats addressed

| Threat | Mitigation in the code |
|---|---|
| Logs deleted after a break-in | [forwarded to a remote collector](tasks/remote_syslog.yml#L26 "§doc logging.remote") as they are written |
| The forwarded logs read or forged in transit | [TLS with a verified certificate](templates/syslog-ng-remote.conf.j2#L20 "§doc logging.remote-tls") |
| Logs lost while the collector is down | [a disk queue](templates/syslog-ng-remote.conf.j2#L20 "§doc logging.remote-tls") |
| Forwarding that stopped unnoticed (a collector down, an expired certificate) | [an hourly check raises an alert](templates/syslog-forward-check.sh.j2#L5 "§doc logging.forward-check") |
| A disk filled by logs, or rotation silently stopped | [one logrotate stanza per log](tasks/logrotate.yml#L2 "§doc logging.logrotate"), [each rotated early past its size, checked hourly](tasks/logrotate.yml#L46 "§doc logging.logrotate-hourly"), [checked on every run](../../playbook.yml#L2353 "§doc logging.logrotate-check") |
| History too short for a late discovery | [a year for the syslog files](tasks/logrotate.yml#L37 "§doc logging.syslog-logrotate") and [for every log this playbook creates](tasks/logrotate.yml#L82 "§doc logging.security-logrotate") |
| A broken logging configuration stopping all logging | [checked before syslog-ng restarts](tasks/main.yml#L70 "§doc logging.check") |
| A blocked call-out going unnoticed | [egress block log and daily digest](tasks/egress_alert.yml#L2 "§doc logging.egress-alert") |
| An alert lost with its email | [collected into the alert log](templates/syslog-ng-host-alerts.conf.j2#L5 "§doc logging.host-alerts") before [the mailer](files/host-alert-mail.py#L7 "§doc logging.alert-mailer") sends it, retried until it goes through |
| A local account faking alerts, or mailing anyone through the server | [only root's and trusted accounts' alerts count](templates/syslog-ng.conf.j2#L259 "§doc logging.trusted-alerts") |
| Audit records crowding every other message out of the journal, or a local account faking one | [read from the audit log itself](templates/syslog-ng.conf.j2#L152 "§doc logging.source-audit"), which [SELinux hosts allow with one rule](tasks/syslog_ng.yml#L108 "§doc logging.audit-selinux") |
| Inboxes or the provider's sending limit flooded | [an hourly cap](files/host-alert-mail.py#L7 "§doc logging.alert-mailer"), the rest listed in one summary |
| An intruder with root stopping alerts before they are sent | [the collector sends them](../common/defaults/main/logging.yml#L30 "§doc logging.alert-source") (`alert_email_source: collector`) |

### Security measures in detail

<details id="remote-syslog-over-tls">
<summary><strong>Remote syslog over TLS</strong></summary>

> **Forwards security logs to a remote server so an attacker who compromises the host cannot delete the evidence.**
>
> The most common post-compromise cleanup step is deleting or truncating log files on the compromised host. Remote syslog defeats this: events are forwarded to a separate server in real time, before any local cleanup can occur. TLS encryption prevents interception in transit. syslog-ng queues logs to disk (256 MiB by default) when the remote server is unreachable, so no events are lost during network outages or server restarts. Only security-relevant facilities are forwarded ([the filter](templates/syslog-ng-remote.conf.j2#L102 "§doc logging.remote-filter")), plus [fail2ban's ban log](templates/syslog-ng.conf.j2#L120 "§doc logging.source-fail2ban").
>
> **Configurable:** `syslog_remote_host` (empty: no forwarding) and `syslog_mtls_enabled` for collectors that authenticate clients by certificate. **In the code:** [the forwarding](tasks/remote_syslog.yml#L26 "§doc logging.remote"), [the setting](../common/defaults/main/logging.yml#L7 "§doc logging.remote-setting").

</details>

<details id="logwatch-daily-email-digest">
<summary><strong>Logwatch daily email digest</strong></summary>

> **Emails a morning summary of auth failures, cron events, and disk usage so administrators maintain daily situational awareness.**
>
> Security is as much about routine visibility as incident response. Logwatch parses the previous day's logs and emails a structured summary: SSH login failures and successes, cron job outcomes, disk utilization, package updates, and service start/stop events. Arriving before business hours, it creates a daily habit of reviewing system health even when nothing is actively wrong, making anomalies stand out against the established baseline. Logwatch is installed by the [security_scanning](../security_scanning/README.md) role; this role rotates its log.

</details>

<details id="one-year-of-local-log-retention">
<summary><strong>One year of local log retention</strong></summary>

> **Retains 52 weekly log rotations locally to satisfy audit and compliance requirements.**
>
> Many security frameworks (PCI-DSS 10.7, HIPAA) require 12 months of log retention. Logrotate is configured for weekly rotation with 52 historical copies, compressed to minimize disk use. Combined with remote syslog forwarding, logs exist in at least two independent locations for the full retention period, satisfying both the retention requirement and the integrity requirement.
>
> **Configurable:** `log_rotate_frequency`, `log_rotate_keep` and `log_rotate_max_size_mb`. **In the code:** [the syslog files](tasks/logrotate.yml#L37 "§doc logging.syslog-logrotate"), [the setting](defaults/main.yml#L18 "§doc logging.settings").

</details>

<details id="alert-email-from-the-log">
<summary><strong>Alert email from the log</strong></summary>

> **Every alert is logged first and emailed from that record, so an alert never exists only in an inbox.**
>
> syslog-ng writes the `local3` lines of root and trusted service accounts to `/var/log/host-alerts.log` (kept for a year like the other security logs). The `host-alert-mail` service follows that file, rebuilds each alert from its lines and sends the summary; an alert it cannot send is retried every minute, and its saved position never passes an unsent alert, so a restart or a rotation loses nothing. More than `alert_mail_max_per_hour` alerts in an hour are held back and listed in one email. Alerts `host-alert` already mailed directly are not sent twice.
>
> **Configurable:** `alert_mail_max_per_hour`, `alert_email_source`. **In the code:** [collection](templates/syslog-ng-host-alerts.conf.j2#L5 "§doc logging.host-alerts"), [the filter](templates/syslog-ng.conf.j2#L259 "§doc logging.trusted-alerts"), [the mailer](files/host-alert-mail.py#L7 "§doc logging.alert-mailer"), [the tasks](tasks/host_alerts.yml#L2 "§doc logging.host-alerts-tasks"), [the settings](../common/defaults/main/alerting.yml#L5 "§doc base.alert-settings").

</details>

## On your runtime

<details>
<summary><strong>Compose hosts</strong> (Podman or Docker) — the projects role rotates its own update log</summary>

`/var/log/project-updates.log` is rotated by `/etc/logrotate.d/project-updates`, which the [projects](../projects/README.md) role installs with the log. Containers write to the system journal on either engine, which `project-logs` reads per project. Each project account's outgoing connections are always limited, so the egress block log and its digest are deployed on every Compose host; a blocked project connection is logged as `[UFW PROJECTS EGRESS BLOCK]`.

</details>

<details>
<summary><strong>A root Docker daemon</strong> (<code>container_platform: docker_root</code>) — blocked container connections</summary>

With egress filtering, blocked connections from its containers appear in the egress block log tagged `[UFW DOCKER EGRESS BLOCK]`. Container output goes to Docker's own log files, rotated by Docker (`docker_log_max_size`, `docker_log_max_file`).

</details>

<details>
<summary><strong>Kubernetes</strong> — node logs only</summary>

The role handles the node's own logs. Pod logs belong to the kubelet and the container runtime; collect them with the cluster's own tooling.

</details>

## Check it yourself

These commands only read; they are safe on a production server.

1. **syslog-ng is running a valid configuration:**

   ```bash
   systemctl is-active syslog-ng && sudo syslog-ng --check-startup --control=/run/syslog-ng-check.ctl >/dev/null && echo ok
   ```

   Expect `active` and `ok`. The check gets a control socket of its own; on the default one it would take over the running daemon's, and `syslog-ng-ctl` would stop working until the next restart.

2. **The three log files:**

   ```bash
   ls /var/log/auth.log /var/log/secure /var/log/syslog /var/log/messages /var/log/kern.log 2>/dev/null
   ```

   On Debian and Ubuntu `auth.log`, `syslog` and `kern.log`; on Rocky, AlmaLinux and openSUSE `secure`, `messages` and `kern.log`. sudo's lines, which are in the authentication log, are also copied to `/var/log/sudo.log`, which exists from the first time an admin uses sudo.

3. **Rotation keeps a year, with no conflicts:**

   ```bash
   sudo logrotate -d /etc/logrotate.conf 2>&1 | grep -c '^error'
   grep -E '^\s*(rotate|weekly)' /etc/logrotate.d/security | sort | uniq -c
   ```

   Expect `0` errors, and as many `rotate 52` as `weekly` lines.

4. **Blocked call-outs are collected** (with egress filtering, or on Compose hosts):

   ```bash
   systemctl list-timers ufw-egress-alert.timer
   sudo tail -5 /var/log/ufw-egress-block.log
   ```

   The daily digest timer is scheduled; each blocked outgoing connection is one line with protocol, port and destination.

5. **The copy reaches the collector** (with `syslog_remote_host` set):

   ```bash
   sudo ss -tn state established '( dport = :6514 )'
   ```

   One connection to the collector; `journalctl -u syslog-ng` shows TLS errors when there is none.

6. **Alerts are collected and mailed:**

   ```bash
   systemctl is-active host-alert-mail
   sudo tail -n 3 /var/log/host-alerts.log
   ```

   `active` (with `alert_email_source: host`), and each alert as an `ALERT id=…` line, its report lines and an `ALERT-END` line. `journalctl -u host-alert-mail` names any alert it could not send yet.

## Running it

### Sending logs to a collector

Set [`syslog_remote_host`](../common/defaults/main/logging.yml#L7 "§doc logging.remote-setting") and `syslog_remote_port`, put the collector's CA certificate in [`vault_syslog_ca_cert`](../../vault/secrets.yml.example#L141 "§doc logging.vault"), and run the playbook. For a collector that authenticates clients, also set `syslog_mtls_enabled: true` and the host's own client certificate and key, in that host's vault file (`host_vars/<host>/secrets.yml`). The [syslog-collector sample](../../samples/syslog-collector/README.md) requires them: it refuses a host without a certificate, and files each host's logs under the certificate's name, so a compromised host cannot write into another's record. Use ECDSA-384 or stronger certificates with short lifetimes; see [PQC_ROADMAP.md](../../PQC_ROADMAP.md) for post-quantum certificates. To stop forwarding, empty `syslog_remote_host` and run the playbook.

### Who sends the alert email

By default this server does. To let the remote collector send it instead, set up its mailer ([samples/syslog-collector/](../../samples/syslog-collector/README.md#emailing-alerts-from-the-collector)), then set [`alert_email_source: collector`](../common/defaults/main/logging.yml#L30 "§doc logging.alert-source") and run the playbook. The server keeps its alert log and still mails a full disk or a failed syslog-ng itself.

### When something goes wrong

- **A run fails on the syslog-ng configuration check:** the running syslog-ng keeps its last good configuration; the error names the file and line. `sudo syslog-ng --check-startup --control=/run/syslog-ng-check.ctl` repeats the check.
- **Nothing reaches the collector:** `journalctl -u syslog-ng` shows TLS handshake errors; the collector's certificate must name `syslog_remote_host`.
- **The disk queue keeps growing:** the collector is unreachable, or refuses this host (an expired certificate); it drains by itself once the connection is back. [An hourly check](templates/syslog-forward-check.sh.j2#L5 "§doc logging.forward-check") raises an alert once nothing has been delivered for [`syslog_forward_stall_hours`](defaults/main.yml#L42 "§doc logging.forward-check-setting") (6), and a warning 30 days before the collector's CA or this host's client certificate expires.
- **A run fails on the logrotate check:** two stanzas name the same log; the message names both. Each log has one owner ([the rule](tasks/logrotate.yml#L2 "§doc logging.logrotate")), so remove the extra one.

## Where it lives in the code

- **Settings you change:** [the remote collector](../common/defaults/main/logging.yml#L7 "§doc logging.remote-setting"), [rotation and the queue](defaults/main.yml#L18 "§doc logging.settings"), [the certificates](../../vault/secrets.yml.example#L141 "§doc logging.vault") (`secrets.yml`).
- **syslog-ng**, `templates/syslog-ng.conf.j2`: [the system log](templates/syslog-ng.conf.j2#L65 "§doc logging.source-system") · [fail2ban's ban log](templates/syslog-ng.conf.j2#L120 "§doc logging.source-fail2ban") · [the audit log](templates/syslog-ng.conf.j2#L152 "§doc logging.source-audit") · [the log files](templates/syslog-ng.conf.j2#L281 "§doc logging.files"); the remote copy, `templates/syslog-ng-remote.conf.j2`: [TLS and the disk queue](templates/syslog-ng-remote.conf.j2#L20 "§doc logging.remote-tls") · [what is forwarded](templates/syslog-ng-remote.conf.j2#L102 "§doc logging.remote-filter")
- **The tasks:** [syslog-ng replaces rsyslog](tasks/syslog_ng.yml#L18 "§doc logging.syslog-ng") · [the audit log under SELinux](tasks/syslog_ng.yml#L108 "§doc logging.audit-selinux") · [checked before a restart](tasks/main.yml#L70 "§doc logging.check") · [one stanza per log](tasks/logrotate.yml#L2 "§doc logging.logrotate") · [the syslog files](tasks/logrotate.yml#L37 "§doc logging.syslog-logrotate") · [logs this playbook creates](tasks/logrotate.yml#L82 "§doc logging.security-logrotate") · [remote forwarding](tasks/remote_syslog.yml#L26 "§doc logging.remote") · [egress block alerts](tasks/egress_alert.yml#L2 "§doc logging.egress-alert")
- **Alerts**: [collected](templates/syslog-ng-host-alerts.conf.j2#L5 "§doc logging.host-alerts") · [who counts](templates/syslog-ng.conf.j2#L259 "§doc logging.trusted-alerts") · [the mailer](files/host-alert-mail.py#L7 "§doc logging.alert-mailer") · [its tasks](tasks/host_alerts.yml#L2 "§doc logging.host-alerts-tasks")
- **The end-of-run logrotate check**, [playbook.yml](../../playbook.yml#L2353 "§doc logging.logrotate-check"); **per distribution**, the file names: `vars/Debian.yml`, `vars/RedHat.yml`, `vars/Suse.yml`.

## Trade-offs

- **Only security facilities are forwarded.** The collector stays readable and cheap; ordinary application logs stay on the server.
- **The disk queue is finite** (`syslog_queue_max_mb`). A collector down for longer than the queue lasts loses the oldest queued lines.
- **The distribution's own syslog rotation is replaced** to keep a year; package updates keep this version (see the [base role](../base/README.md#automatic-os-security-updates)).
- **Certificates are yours to provide.** The playbook verifies them but does not issue or renew them.

## Going further

- [syslog-ng documentation 🡽](https://syslog-ng.github.io/): sources, filters, TLS and disk buffers.
- [RFC 5425 🡽](https://www.rfc-editor.org/rfc/rfc5425): syslog over TLS.
- [samples/syslog-collector/](../../samples/syslog-collector/): a collector to run on another server.
