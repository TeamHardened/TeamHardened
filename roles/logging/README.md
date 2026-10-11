# Role: logging

Manages three concerns: consolidated log rotation for all security-relevant log files, optional TLS-encrypted forwarding of security syslog messages to a remote log collector, and (with egress filtering) alerts about blocked outbound connections.

## What it does

### 1. Logrotate (`tasks/logrotate.yml`)

Every security-relevant log keeps **52 weekly rotations** (one year; `log_rotate_frequency` × `log_rotate_keep`), compressed (`compress` + `delaycompress`, so the newest archive stays plain text), with `missingok` and `notifempty`. Two files carry this role's part:

**The syslog files.** syslog-ng (`templates/syslog-ng.conf.j2`) writes three files on every host:

| File | Contents |
|---|---|
| `/var/log/auth.log` (Debian/Ubuntu) or `/var/log/secure` (Rocky/Alma, openSUSE) | `auth`/`authpriv`: SSH logins, sudo, PAM |
| `/var/log/syslog` (Debian/Ubuntu) or `/var/log/messages` (Rocky/Alma, openSUSE) | everything else |
| `/var/log/kern.log` (all) | `kern` only: UFW firewall drops, OOM kills, hardware errors (also copied to the general log) |

`/var/log/kern.log` exists on every family because CrowdSec's iptables port-scan collection and the Wazuh agent read it. RHEL and openSUSE have no kernel-only log by default, so without this file those detectors would watch a file that never appears.

The role **replaces the distribution's own syslog logrotate file** with `templates/logrotate-syslog.conf.j2` (path in `logging_syslog_logrotate_file`, `vars/<family>.yml`). The distribution defaults keep only about four weeks (Debian/Ubuntu rotate `/var/log/syslog` daily and keep 7), far too short for an intrusion discovered months later. After rotating, `syslog-ng-ctl reopen` makes syslog-ng write to the new files (without it, it keeps writing into the renamed `auth.log.1`).

| Distribution | File replaced | What a package update does |
|---|---|---|
| Debian / Ubuntu | `/etc/logrotate.d/syslog-ng` (dpkg conffile of `syslog-ng-core`) | keeps ours; unattended-upgrades runs dpkg with `--force-confold` (see the [base role](../base/README.md#9-automatic-security-updates)) |
| Rocky / AlmaLinux | `/etc/logrotate.d/syslog` (EPEL `syslog-ng`, `%config(noreplace)`) | keeps ours; a changed upstream copy is saved as `syslog.rpmnew`, which logrotate ignores |
| openSUSE Leap | `/etc/logrotate.d/syslog`, which overrides the vendor `/usr/etc/logrotate.d/syslog` | nothing: no package owns the `/etc` copy |

Every playbook run re-applies the file either way. The distribution files also listed legacy files (`mail.log`, `daemon.log`, `cron`, `maillog`, `warn`, …) that this syslog-ng configuration no longer writes; they are left as they are and do not grow. On Debian/Ubuntu rsyslog is **purged**, not just removed, so its leftover logrotate file (which names the same three files) cannot come back as a duplicate.

**`/etc/logrotate.d/security`** covers the logs that only this playbook creates:

| Log path | Produced by |
|---|---|
| `/var/log/security-scan.log` | rkhunter / chkrootkit weekly scan |
| `/var/log/lynis.log`, `/var/log/lynis-cron.log` | Lynis CIS audit |
| `/var/log/logwatch.log` | Logwatch daily digest cron |
| `/var/log/sudo.log` | sudo I/O logging (users role) |
| `/var/log/docker-updates.log` | Docker auto-update script |
| `/var/log/ufw-egress-block.log` | syslog-ng egress drop-in ([egress block alerting](#3-egress-block-alerting-tasksegress_alertyml)) |

Postrotate scripts signal the daemon that keeps each file open (syslog-ng for the egress log) so it reopens the new file. `/var/log/audit/audit.log` is deliberately **not** in this file: auditd rotates it itself, by size (see the [auditd role](../auditd/README.md#audit-log-rotation-and-retention)), and two rotators on one file would race.

### Log rotation ownership

logrotate accepts each log file in only **one** stanza. A second one makes it print `duplicate log entry` and skip the **whole** later config file, so every log in that file silently stops rotating until the disk fills. With several roles and many packages writing to `/etc/logrotate.d/`, the playbook follows one rule:

- **If a distribution package already ships a logrotate file for a log, that file is the log's only stanza.** Where the playbook needs a year of history, the role that installs the package replaces the file *in place* (same path) and never adds a second one:

  | Log | File | Owner |
  |---|---|---|
  | syslog-ng output (above) | the distribution's syslog file | logging |
  | `/var/log/fail2ban.log` | `/etc/logrotate.d/fail2ban` | [ids](../ids/README.md) |
  | `/var/log/suricata/*` | `/etc/logrotate.d/suricata` | [ids](../ids/README.md) |
  | `/var/log/aide/*.log` | `/etc/logrotate.d/aide` (package file on Rocky/Alma, new elsewhere) | [security_scanning](../security_scanning/README.md) |

  ClamAV's `/var/log/clamav/freshclam.log` (Debian/Ubuntu only) keeps the package's own `/etc/logrotate.d/clamav-freshclam` (12 weeks, and it signals freshclam correctly): it records signature downloads, not security events. On Rocky/Alma and openSUSE freshclam logs to the journal.
- **Everything else** (logs only this playbook creates) is listed once, in `/etc/logrotate.d/security`.

**Checked on every run.** `playbook.yml`'s `post_tasks` run logrotate in dry-run mode (`logrotate -d`; on openSUSE the same file list `logrotate.service` uses) after all roles have deployed their files, and **fail the play** on any configuration error such as a duplicate entry, naming the file and log. A stanza whose log does not exist yet (no `missingok`) is only reported. To check by hand:

```bash
sudo logrotate -d /etc/logrotate.conf 2>&1 | grep '^error'
```

### 2. Remote syslog forwarding (`tasks/remote_syslog.yml`)

When `syslog_remote_host` is set, deploys the syslog-ng drop-in `/etc/syslog-ng/conf.d/50-remote.conf` (syslog-ng's TLS support is built in, so no extra driver package is needed). Only security-relevant syslog facilities are forwarded (auth, kern, daemon.warn/err, local6 for auditd, local4 for Samhain, local5 for Suricata), plus fail2ban's ban log (below). Messages are encrypted with TLS; the CA certificate you provide is used to verify the server. If the server is unreachable, syslog-ng queues messages in a disk buffer (`syslog_queue_dir`) and replays them when connectivity returns.

Mutual TLS is available (set `syslog_mtls_enabled: true`) for environments where the log collector authenticates clients by certificate.

**fail2ban's ban log.** fail2ban writes bans and unbans only to `/var/log/fail2ban.log`, never to syslog, so `syslog-ng.conf` defines a second source, `s_fail2ban`, that follows that file (program `fail2ban`, facility `auth`, severity taken from fail2ban's own level, event time from the line). `50-remote.conf` forwards it to the collector, and the [webhook role](../webhook/README.md) reads it for ban alerts. The source exists on every host: a file source waits quietly for a missing file (syslog-ng logs "Follow-mode file source not found, deferring open" once at start), and defining it unconditionally keeps the webhook and remote drop-ins valid whatever `fail2ban_enabled` is set to. syslog-ng remembers its read position across restarts and follows log rotation (the ids role's logrotate stanza renames the file, then `fail2ban-client flushlogs` makes fail2ban start a new one). The first time syslog-ng reads an existing file it starts at the top, so the collector receives the ban history once, each line with its original time; the webhook ignores lines older than 10 minutes.

### 3. Egress block alerting (`tasks/egress_alert.yml`)

Only with `egress_filtering_enabled: true` (the firewall role then denies outbound traffic by default). Malware that has landed on a host usually tries to "phone home" to its operator's server first; with egress filtering that attempt is blocked, and this step makes sure someone hears about it:

- `/etc/syslog-ng/conf.d/70-egress-alert.conf` picks the kernel's `[UFW BLOCK]` (host) and `[UFW DOCKER EGRESS BLOCK]` (container, docker role) lines for outbound traffic out of the system log and writes protocol, port and destination to `/var/log/ufw-egress-block.log` (root:adm 0640). The [webhook role](../webhook/README.md) also reports host egress blocks, one summary per grouping window.
- `ufw-egress-alert.timer` runs `/usr/local/sbin/ufw-egress-alert.sh` once a day and emails a digest of the entries added since the last run to `alert_email` .

It lives in this role rather than the firewall role because the drop-in needs syslog-ng and the `s_system` source this role's `syslog-ng.conf` defines; the firewall role runs earlier and failed on a fresh host when it deployed the file itself. The digest runs from a systemd timer (`Persistent=true` , so a day missed while the host was off is caught up at boot) instead of `/etc/cron.daily` , because minimal Rocky/AlmaLinux and openSUSE installs have no cron daemon and the script would silently never run. Hosts that had the old `/etc/cron.daily/ufw-egress-alert` get it removed, so digests are not sent twice. With `logging_enabled: false` none of this is deployed and the firewall role prints a warning.

## Security threats addressed

- **Log tampering after compromise**: An attacker who gains root can delete `/var/log/auth.log` and erase all evidence of their intrusion. Forwarding logs to an independent server before they can be tampered with preserves the forensic record.
- **Log exhaustion attacks**: Without rotation, security tools that write large logs (auditd, syslog-ng under a brute-force flood) can fill the disk, causing services to fail or logging to stop. Rotation with a 1-year cap balances retention against disk safety. A duplicate logrotate stanza silently disables rotation of a whole file, which is why ownership is fixed and checked (above).
- **Man-in-the-middle log interception**: An attacker with network access between the host and the log collector could read or forge log entries in an unencrypted stream. TLS with CA verification prevents both eavesdropping and forgery.

## Configurable variables (`group_vars/all/`)

| Variable | Default | Description |
|---|---|---|
| `logging_enabled` | `true` | Set `false` to skip the role entirely |
| `log_rotate_frequency` | `weekly` | logrotate frequency directive |
| `log_rotate_keep` | `52` | Number of rotated archives to keep |
| `syslog_remote_host` | `""` | Hostname/IP of remote log server; leave blank to disable forwarding |
| `syslog_remote_port` | `6514` | TLS syslog port (IANA standard, RFC 5425) |
| `syslog_remote_facilities` | `auth,authpriv.*;kern.*;daemon.warn;daemon.err;local6.*;local4.*;local5.*` | Informational: records which facilities are forwarded. The filter itself is in `templates/syslog-ng-remote.conf.j2` ; change both together |
| `syslog_mtls_enabled` | `false` | Enable mutual TLS (client cert required) |
| `syslog_queue_dir` | `/var/spool/syslog-ng` | Disk queue directory for queued messages |
| `syslog_queue_max_mb` | `256` | Maximum disk queue size in MiB |

## Vault secrets (`vault/secrets.yml`)

Required when `syslog_remote_host` is set:

| Variable | Purpose |
|---|---|
| `vault_syslog_ca_cert` | PEM CA certificate to verify the remote server |
| `vault_syslog_client_cert` | PEM client certificate (only when `syslog_mtls_enabled: true`) |
| `vault_syslog_client_key` | PEM client private key (only when `syslog_mtls_enabled: true`) |

See `vault/secrets.yml.example` for placeholder format.

## Re-enabling things this role disables

This role does not disable any services. If you need to stop remote forwarding, set `syslog_remote_host: ""` and re-run the playbook — the role will remove `/etc/syslog-ng/conf.d/50-remote.conf` and restart syslog-ng.

## Troubleshooting

- **"failed to validate" on `Deploy syslog-ng main configuration`, or `Check the complete syslog-ng configuration` failing**: the playbook checks every syslog-ng configuration with `syslog-ng --check-startup` (grammar and references such as an undefined source) *before* syslog-ng is restarted or reloaded, so a broken file fails the run instead of stopping all logging and alerting. The running syslog-ng keeps its last good configuration. The error names the file and line; a broken file in `/etc/syslog-ng/conf.d/` stays on disk until fixed, so fix it (or the template it came from) and re-run. Run the same check by hand with `sudo syslog-ng --check-startup` .

- **syslog-ng fails to start after enabling forwarding**: check that the syslog-ng TLS module is installed and that the CA certificate at `/etc/syslog-ng/syslog-ca.pem` is valid PEM.
- **Messages not reaching the remote server**: inspect `journalctl -u syslog-ng` for TLS handshake errors. Verify the remote server's certificate CN or SAN matches `syslog_remote_host`.
- **Disk queue growing without bound**: the remote server is unreachable. Check network connectivity and firewall rules allowing outbound TCP to `syslog_remote_port`. The queue will drain automatically when the connection is restored.

## Post-quantum cryptography status

When `syslog_remote_host` is set, TLS certificates are used for server verification and (if `syslog_mtls_enabled: true`) mutual authentication. This playbook does not generate those certificates — they are provided externally via `vault_syslog_ca_cert`, `vault_syslog_client_cert`, and `vault_syslog_client_key`.

**Risk:** If those certificates use RSA or ECDSA, they are broken by Shor's algorithm on a CRQC. An adversary recording the encrypted syslog stream today can retroactively decrypt it (harvest-now-decrypt-later), exposing the full audit and authentication log history. Forged certificates could also allow a rogue log collector to intercept the stream.

**Mitigations to apply when generating certificates:**
- Use **short validity periods (≤ 1 year)** to limit the volume of ciphertext exposed per certificate.
- Use **ECDSA-384 at minimum** today; migrate to **ML-DSA (NIST FIPS 204)** or hybrid RSA+Dilithium certificates when your CA software and syslog-ng's TLS library support them.

**Migration path:** Syslog-ng inherits its TLS algorithm support from the system's TLS library (GnuTLS or OpenSSL). Post-quantum cipher suites will become available once those libraries ship stable NIST PQC support. See `PQC_ROADMAP.md` at the repository root.

## Security measures in detail

### Remote syslog over TLS

**Forwards security logs to a remote server so an attacker who compromises the host cannot delete the evidence.**

The most common post-compromise cleanup step is deleting or truncating log files on the compromised host. Remote syslog defeats this: events are forwarded to a separate server in real time, before any local cleanup can occur. TLS encryption prevents interception in transit. The syslog-ng client queues up to 256 MB of logs to disk when the remote server is unreachable, ensuring no events are lost during network outages or server restarts.

### Logwatch daily email digest

**Emails a morning summary of auth failures, cron events, and disk usage so administrators maintain daily situational awareness.**

Security is as much about routine visibility as incident response. Logwatch parses the previous day's logs and emails a structured summary: SSH login failures and successes, cron job outcomes, disk utilization, package updates, and service start/stop events. Arriving before business hours, it creates a daily habit of reviewing system health even when nothing is actively wrong — making anomalies stand out against the established baseline.

### One year of local log retention

**Retains 52 weekly log rotations locally to satisfy audit and compliance requirements.**

Many security frameworks (PCI-DSS 10.7, HIPAA) require 12 months of log retention. Logrotate is configured for weekly rotation with 52 historical copies, compressed to minimize disk use. Combined with remote syslog forwarding, logs exist in at least two independent locations for the full retention period — satisfying both the retention requirement and the integrity requirement.
