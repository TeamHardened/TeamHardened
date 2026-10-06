# Role: logging

Manages two concerns: consolidated log rotation for all security-relevant log files, and optional TLS-encrypted forwarding of security syslog messages to a remote log collector.

## What it does

### 1. Logrotate (`tasks/logrotate.yml`)

Deploys `/etc/logrotate.d/security` — a single drop-in covering every log file produced by the other roles in this playbook:

| Log path | Produced by |
|---|---|
| `/var/log/secure`, `/var/log/kern.log` (openSUSE); `/var/log/kern.log` (Rocky/Alma) | syslog-ng (see below) |
| `/var/log/audit/audit.log` | auditd |
| `/var/log/aide/aide-check.log` | AIDE integrity checker |
| `/var/log/security-scan.log` | rkhunter / chkrootkit weekly scan |
| `/var/log/lynis.log`, `/var/log/lynis-cron.log` | Lynis CIS audit |
| `/var/log/clamav/*.log` | ClamAV malware scanner |
| `/var/log/logwatch.log` | Logwatch daily digest cron |
| `/var/log/fail2ban.log` | fail2ban |
| `/var/log/sudo.log` | sudo I/O logging (users role) |
| `/var/log/docker-updates.log` | Docker auto-update script |

Rotation parameters: **weekly**, **52 rotations** (one year), **compress** + **delaycompress**, **missingok**, **notifempty**. Postrotate scripts send `SIGHUP` to syslog-ng, auditd, fail2ban, and clamd so each daemon reopens its log file handle after rotation.

**Local syslog files.** syslog-ng (`templates/syslog-ng.conf.j2`) writes three files on every host:

| File | Contents | Rotated by |
|---|---|---|
| `/var/log/auth.log` (Debian/Ubuntu) or `/var/log/secure` (Rocky/Alma, openSUSE) | `auth`/`authpriv`: SSH logins, sudo, PAM | distro file, except openSUSE: `security` |
| `/var/log/syslog` (Debian/Ubuntu) or `/var/log/messages` (Rocky/Alma, openSUSE) | everything else | distro file |
| `/var/log/kern.log` (all) | `kern` only: UFW/PSAD firewall drops, OOM kills, hardware errors (also copied to the general log) | distro file on Debian/Ubuntu, `security` elsewhere |

`/var/log/kern.log` exists on every family because CrowdSec's iptables port-scan collection, PSAD and the Wazuh agent all read it. RHEL and openSUSE have no kernel-only log by default, so without this file those detectors would watch a file that never appears.

logrotate allows a file in only **one** stanza: a duplicate makes it print "duplicate log entry" and skip the whole later config file, so every log in that file stops rotating. The `security` drop-in therefore lists only the syslog files the distribution's own logrotate file (`/etc/logrotate.d/syslog-ng` on Debian/Ubuntu, `/etc/logrotate.d/syslog` on Rocky/Alma, `/usr/etc/logrotate.d/syslog` on openSUSE) does not already rotate (`logging_logrotate_syslog_paths` in `vars/<family>.yml`). Those distro-managed files keep the distribution's shorter retention (about four weeks; `/var/log/syslog` is 7 daily rotations on Debian/Ubuntu), not 52 weeks; to keep them longer, change `rotate` in that distro file.

### 2. Remote syslog forwarding (`tasks/remote_syslog.yml`)

When `syslog_remote_host` is set, installs the rsyslog GnuTLS driver and deploys `/etc/rsyslog.d/99-remote.conf`. Only security-relevant syslog facilities are forwarded (auth, kern, daemon.warn/err, local6 for auditd, local4 for Samhain, local5 for Suricata). Messages are encrypted with TLS; the CA certificate you provide is used to verify the server. If the server is unreachable, rsyslog queues messages to a disk queue and replays them when connectivity returns.

Mutual TLS is available (set `syslog_mtls_enabled: true`) for environments where the log collector authenticates clients by certificate.

## Security threats addressed

- **Log tampering after compromise**: An attacker who gains root can delete `/var/log/auth.log` and erase all evidence of their intrusion. Forwarding logs to an independent server before they can be tampered with preserves the forensic record.
- **Log exhaustion attacks**: Without rotation, security tools that write large logs (ClamAV, auditd) can fill the disk, causing services to fail or logging to stop. Rotation with a 1-year cap balances retention against disk safety.
- **Man-in-the-middle log interception**: An attacker with network access between the host and the log collector could read or forge log entries in an unencrypted stream. TLS with CA verification prevents both eavesdropping and forgery.

## Configurable variables (`group_vars/all.yml`)

| Variable | Default | Description |
|---|---|---|
| `logging_enabled` | `true` | Set `false` to skip the role entirely |
| `log_rotate_frequency` | `weekly` | logrotate frequency directive |
| `log_rotate_keep` | `52` | Number of rotated archives to keep |
| `syslog_remote_host` | `""` | Hostname/IP of remote log server; leave blank to disable forwarding |
| `syslog_remote_port` | `6514` | TLS syslog port (IANA standard, RFC 5425) |
| `syslog_remote_facilities` | `auth,authpriv.*;kern.*;daemon.warn;daemon.err;local6.*;local4.*;local5.*` | rsyslog facility selector for forwarded messages |
| `syslog_mtls_enabled` | `false` | Enable mutual TLS (client cert required) |
| `syslog_queue_dir` | `/var/spool/rsyslog` | Disk queue directory for queued messages |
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

This role does not disable any services. If you need to stop remote forwarding, set `syslog_remote_host: ""` and re-run the playbook — the role will remove `/etc/rsyslog.d/99-remote.conf` and restart rsyslog.

## Troubleshooting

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
