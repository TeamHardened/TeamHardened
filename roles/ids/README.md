# Role: ids

Installs and configures four complementary intrusion detection tools. Each addresses a different attack surface — running all four is defence-in-depth. Controlled by `ids_enabled` in `features.yml`; individual tools have their own flags.

## Tools

### fail2ban — log-based brute-force protection

Watches authentication logs for repeated failures and inserts temporary iptables `DROP` rules for offending source IPs. Even with key-only SSH auth enabled (meaning password guesses fail instantly), stopping bots at the firewall level reduces PAM stack load and log noise.

Ban events are batched into a digest email every `fail2ban_digest_interval_minutes` minutes rather than sending one email per ban — a bot surge triggering hundreds of bans in minutes produces one email, not hundreds.

### Snort — network intrusion detection

Deep-packet inspection against a signature database of known attack patterns: malware C2 callbacks, specific CVE exploit byte sequences, reconnaissance tool fingerprints. Detects malicious traffic by content, not just by authentication outcome. **Note:** Snort is not packaged on any supported release — it was removed from Debian 13 and Ubuntu 26.04 and was never in EPEL 10 or openSUSE Leap. `ids_snort_available` is `false` in every `vars/` file, so the Snort tasks are skipped with a warning. Suricata is the closest packaged alternative, but adopting it is a separate design change (different configuration and rule format).

### PSAD — port-scan detection

Reads UFW (Uncomplicated Firewall) `[UFW BLOCK]` log lines (enabled by the `firewall` role's `low` logging level) and scores them by scan pattern and volume. Auto-inserts iptables `DROP` rules for confirmed scanners. Requires no additional packet capture — it works entirely from existing firewall log entries. **Note:** PSAD is Debian/Ubuntu only; skipped with a warning on RHEL and openSUSE.

### Samhain — host-based integrity monitoring

Builds a cryptographic baseline of system files on first run, then alerts on unexpected changes — file content, permissions, ownership, SUID/SGID state, and open network ports. Complements AIDE (Advanced Intrusion Detection Environment, in the `security_scanning` role): Samhain runs continuously and alerts in near-real-time, while AIDE runs as a scheduled batch job. **Note:** Samhain is Debian/Ubuntu only; skipped with a warning on RHEL and openSUSE.

## Security threats addressed

| Threat | Tool |
|---|---|
| SSH credential-stuffing and brute-force | fail2ban |
| Slow/distributed brute-force staying under per-IP thresholds | CrowdSec (separate role, uses heuristics across sources) |
| Known malware C2 callbacks, exploit traffic | Snort |
| Port scanning as a precursor to targeting | PSAD |
| File tampering after a successful intrusion | Samhain |
| Persistence via modified binaries or config files | Samhain |

## Syslog integration

IDS tools log to facilities already forwarded by the `logging` role:

| Tool | Facility |
|---|---|
| fail2ban | `auth` |
| Snort | `auth` (`LOG_AUTH LOG_ALERT`) |
| PSAD | `daemon` (`daemon.warn`, `daemon.err`) |
| Samhain | `local4` |

No additional rsyslog configuration is needed when `syslog_remote_host` is set and the `logging` role has run.

## Variables

| Variable | Description |
|---|---|
| `ids_enabled` | Master switch. `false` skips the entire role. |
| `fail2ban_enabled` | Enable fail2ban (default: `true` when `ids_enabled`) |
| `fail2ban_ignoreip` | Space-separated IPs/CIDRs to never ban. **Add your workstation IP before first run.** |
| `fail2ban_maxretry` | Failures before ban (default: `5`) |
| `fail2ban_findtime` | Observation window in seconds (default: `600`) |
| `fail2ban_bantime` | Ban duration in seconds; `-1` for permanent (default: `86400` = 24h) |
| `fail2ban_digest_interval_minutes` | How often to send a batched ban digest email (default: `30`) |
| `snort_enabled` | Enable Snort network IDS (default: `true`) |
| `snort_home_net` | Your server's public IP or CIDR — used in Snort rule matching |
| `psad_enabled` | Enable PSAD port-scan detection (default: `true`) |
| `samhain_enabled` | Enable Samhain host integrity monitoring (default: `true`) |

All variables are defined in `group_vars/all/` (quickstart, features, or advanced).

## Distribution availability

| Tool | Debian/Ubuntu | RHEL/Rocky/Alma | openSUSE |
|---|---|---|---|
| fail2ban | yes | yes | yes |
| Snort | no (warn + skip) — removed from Debian 13 / Ubuntu 26.04 | no (warn + skip) | no (warn + skip) |
| PSAD | yes | no (warn + skip) | no (warn + skip) |
| Samhain | yes | no (warn + skip) | no (warn + skip) |

## Verification

```bash
# fail2ban — show active jails and banned IPs
sudo fail2ban-client status
sudo fail2ban-client status sshd

# fail2ban — test an unban (if you locked yourself out)
sudo fail2ban-client set sshd unbanip <your-ip>

# Snort — check service status
sudo systemctl status snort

# PSAD — show scan detection status and top scanners
sudo psad --Status

# Samhain — show current database
sudo samhain -t check 2>&1 | tail -20
```

## Security measures in detail

### fail2ban SSH brute-force banning

**Watches auth logs and inserts firewall rules after repeated failed attempts to stop credential-stuffing attacks.**

Brute-force and credential-stuffing attacks rely on being able to make thousands of attempts without consequences. fail2ban watches `/var/log/auth.log` (or `/var/log/secure` on RHEL) and inserts an iptables `DROP` rule for any source IP that triggers more than `fail2ban_maxretry` failures within `fail2ban_findtime` seconds. The default ban lasts 24 hours. Digest emails batch ban events to avoid notification flood during large bot surges.

[Read more 🡽](https://www.fail2ban.org/)

### Snort network intrusion detection

**Performs deep-packet inspection to detect malware C2 callbacks, known exploits, and reconnaissance traffic in real time.**

fail2ban and CrowdSec detect attacks by looking at auth logs — they see the result of a network connection but not the content. Snort intercepts raw network packets and matches them against a signature database of known attack patterns: specific byte sequences used by malware command-and-control protocols, exploitation attempts against specific CVEs, reconnaissance tool fingerprints, and more. It alerts on traffic that looks malicious regardless of whether authentication was attempted.

> **Availability:** Snort is not packaged on any currently supported release (see [Distribution availability](#distribution-availability)), so `snort_enabled: true` currently results in a warning and no Snort install.

[Read more 🡽](https://www.snort.org/)

### PSAD port-scan detection and auto-blocking

**Reads UFW drop logs and automatically blocks IPs that are actively scanning for open ports.**

Port scanning is typically the first step in a targeted attack — the attacker probes which services are running before choosing an exploit. PSAD reads the `[UFW BLOCK]` entries that the firewall writes for every dropped packet, scores them by pattern and volume (distributed scans, specific dangerous port combinations), and automatically inserts iptables `DROP` rules for confirmed scanners. This works entirely from existing firewall logs — no additional packet capture overhead.

[Read more 🡽](https://www.cipherdyne.org/psad/)
