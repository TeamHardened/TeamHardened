# Role: ids

Installs and configures three complementary intrusion detection tools. Each addresses a different attack surface — running them together is defence-in-depth. Controlled by `ids_enabled` in `advanced.yml`; individual tools have their own flags.

## Tools

### fail2ban — log-based brute-force protection

Watches authentication logs for repeated failures and inserts temporary iptables `REJECT` rules for offending source IPs. Even with key-only SSH auth enabled (meaning password guesses fail instantly), stopping bots at the firewall level reduces PAM stack load and log noise.

Bans use `banaction = iptables-multiport` on every distribution. UFW is itself a front end for iptables (the nftables-backed `iptables-nft`) and depends on it everywhere, so the tools are always present; fail2ban puts its jump to `f2b-<jail>` first in the `INPUT` chain, ahead of UFW's chains, so a banned address is rejected even on ports UFW allows, and `ufw reload` does not remove it. `banaction = ufw` was rejected because it rewrites UFW's saved rules on every ban and EPEL's fail2ban does not ship that action. On Rocky/AlmaLinux the role installs `fail2ban-server`, not the `fail2ban` meta-package, because the meta-package pulls in firewalld (see the [firewall role](../firewall/README.md)). Check a ban with `sudo iptables -S f2b-sshd`.

Ban events are batched into a digest email every `fail2ban_digest_interval_minutes` minutes rather than sending one email per ban — a bot surge triggering hundreds of bans in minutes produces one email, not hundreds.

```mermaid
flowchart TD
    A["sshd / PAM failures in the auth log<br/>(/var/log/auth.log or /var/log/secure)"] --> J{"fail2ban jails"}
    J -->|"sshd: 3 failures in 5 min"| B2H["ban 2 hours"]
    J -->|"sshd-ddos: 6 in 10 min"| B24["ban 24 hours"]
    J -->|"pam-generic: 5 in 10 min"| B24
    B2H --> BAN["Ban the source IP"]
    B24 --> BAN
    BAN --> IPT["f2b-&lt;jail&gt; chain, first in INPUT<br/>(ahead of UFW): REJECT the IP"]
    BAN --> FL[("/var/log/fail2ban.log<br/>kept one year")]
    FL -->|"syslog-ng file source s_fail2ban<br/>(logging role)"| SNG["remote collector (auth)<br/>webhook: pam-generic at once,<br/>other jails one summary per window"]
    BAN --> QF["mail-digest action appends to<br/>/var/spool/fail2ban-digest/"]
    QF --> T["fail2ban-digest.timer<br/>(every 15 min)"]
    T -->|"host-alert"| M["one digest alert, emailed as a summary"]
    IPT -->|"ban time over"| U["Unban: rule removed"]
```

The thresholds shown are the role's defaults: the `sshd` jail sets its own (3 failures in 5 minutes, 2-hour ban), the others use `fail2ban_maxretry`, `fail2ban_findtime` and `fail2ban_bantime` . Addresses in `fail2ban_ignoreip` are never banned.

`/var/log/fail2ban.log` (the record of every ban and unban) keeps the playbook's security-log retention (`log_rotate_frequency` × `log_rotate_keep`, one year by default) instead of the package's few weeks: the role replaces the package's `/etc/logrotate.d/fail2ban` in place, so the log is still listed in exactly one logrotate file (see [Log rotation ownership](../logging/README.md#a-year-of-history)).

### Suricata — network intrusion detection (opt-in)

Inspects a copy of the traffic on the server's network interface and matches it against the [Emerging Threats Open 🡽](https://rules.emergingthreats.net/) rule set (~50 000 enabled signatures): exploit payloads against your services, malware command-and-control callbacks from this host, scanner fingerprints, protocol anomalies. **Off by default** (`suricata_enabled: false`) because of its memory footprint (see [Resource use](#resource-use)).

Suricata replaced Snort, which no supported release packages any more (removed from Debian 13 and Ubuntu 26.04, never in EPEL 10 or openSUSE Leap).

### PSAD — removed

PSAD (Port Scan Attack Detector) was removed because it is blind behind UFW: UFW's `low` logging is rate-limited to about 3 `[UFW BLOCK]` lines per minute, while psad's danger levels count 1 500–10 000 dropped packets, so no real scan ever reached an alert or block. Port scans are detected by [CrowdSec](../crowdsec/README.md)'s `crowdsecurity/iptables` collection (reads `/var/log/kern.log`; set `crowdsec_enabled: true`, not available on openSUSE), by Suricata when enabled, and brute force by fail2ban. With neither CrowdSec nor Suricata enabled, scans are only blocked by UFW's default deny and recorded as `[UFW BLOCK]` lines. On hosts provisioned by an earlier version, the role flushes psad's blocks, stops it and purges the package (`/var/log/psad` is kept as evidence); a leftover `psad_*` variable triggers a warning.

### Samhain — host-based integrity monitoring

Builds a cryptographic baseline of system binaries, libraries, boot files and security configuration on first run, then re-checks them hourly and reports changes — file content, permissions, ownership, new or deleted files, new SUID/SGID binaries. Complements AIDE (Advanced Intrusion Detection Environment, in the `security_scanning` role). **Note:** Samhain is Debian/Ubuntu only; skipped with a warning on RHEL and openSUSE.

## Security threats addressed

| Threat | Tool |
|---|---|
| SSH credential-stuffing and brute-force | fail2ban |
| Slow/distributed brute-force staying under per-IP thresholds | CrowdSec (separate role, uses heuristics across sources) |
| Exploit attempts against exposed services, malware C2 callbacks | Suricata |
| Port scanning as a precursor to targeting | CrowdSec (`crowdsecurity/iptables` collection on UFW's drop log, separate role); Suricata scan signatures when enabled |
| File tampering after a successful intrusion | Samhain |
| Persistence via modified binaries or config files | Samhain |

## Alert routing

| Tool | Local log | Syslog (forwarded off-host by the `logging` role) | Email |
|---|---|---|---|
| fail2ban | `/var/log/fail2ban.log` | `auth`, program `fail2ban` — fail2ban writes only its own file; the logging role's syslog-ng reads it (source `s_fail2ban`) | digest every `fail2ban_digest_interval_minutes` |
| Suricata | `/var/log/suricata/fast.log`, `eve.json` | `local5`, program `suricata`, one JSON line per alert | digest of priority 1–`suricata_email_max_priority` every `suricata_digest_interval_minutes` |
| Suricata rule updates | journal of `suricata-rules-update` | `daemon` (`err` on failure) | on failure |
| Samhain | `/var/log/samhain/samhain.log` (signed) | `local4` (warn and above) | digest of severity ≥ `samhain_email_severity` every `samhain_digest_interval_minutes` |

Every digest is raised with `host-alert` ([base](../base/README.md) role): recorded in syslog, then emailed as a summary through the [mail_relay](../mail_relay/README.md) role, with the full digest kept on the server. The webhook role (when enabled) sends one aggregated chat notification per grouping window for Suricata alerts at the email priority threshold, and one per failed rule update. For fail2ban it sends `pam-generic` bans at once and one summary per jail and grouping window for every other jail.

**Why digests:** a single scan can trigger hundreds of IDS alerts per minute. One email per alert would bury the inbox and can exhaust the relay provider's sending quota, after which *every* alert from this host is lost. Each digest script remembers the byte position in the log it last reported (an inode + offset state file under `/var/lib/*-digest/`), so every event is mailed exactly once — also across log rotation — and a failed send is retried on the next run.

## Suricata in detail

### Passive IDS, not inline IPS

Suricata reads a **copy** of each packet through `AF_PACKET` on the default-route interface (or `suricata_interface`). It never sits in the forwarding path: a bad rule, an overload or a crash can only cost alerts, never connectivity.

An inline IPS (NFQUEUE or AF_PACKET copy-mode `ips`) would *drop* packets matching `drop` rules. One false positive there can cut off legitimate traffic — including the SSH session you would need to fix it — and an overloaded IPS adds latency to every connection. Blocking on this host is left to fail2ban and CrowdSec, which act on narrower, well-understood evidence. Switching to IPS mode is deliberately not offered by this role.

### HOME_NET and interface

Most rules look for `$EXTERNAL_NET -> $HOME_NET` (attacks on us) or `$HOME_NET -> $EXTERNAL_NET` (a compromised host calling out). With `suricata_home_net` empty, HOME_NET is the private ranges (`10.0.0.0/8`, `172.16.0.0/12`, `192.168.0.0/16`, `fc00::/7`) plus every address configured on the host, so a public IP is covered automatically. `SSH_PORTS` includes `ssh_port`.

### Rules and what is (and is not) verified

Rules come from Emerging Threats Open via `suricata-update`, which ships with Suricata on all three supported families. Rule files are executable-like input to a root-started packet parser, so they are a **supply-chain input**:

- **Verified:** the download uses HTTPS with certificate and host-name verification (Python's default TLS context in `suricata-update`; `--no-check-certificate` is never used). An attacker on the network path cannot substitute rules without a valid certificate for `rules.emergingthreats.net`.
- **Not verified:** ET Open is **not signed**. `suricata-update` also fetches a `.md5` file from the same server, but only to skip re-downloading an unchanged archive — it is not an integrity check. A compromise of the rule server itself would not be detected.
- **Mitigations:** rules cannot execute code (Lua rules are disabled by default in Suricata 7/8 unless explicitly allowed), every new set must load under `suricata -T` before use, the engine drops root after start-up, and failures are reported. `suricata-update` sends a User-Agent with the Suricata, Python and OS versions.

### Daily update with validation

`suricata-rules-update.timer` (daily, randomised by up to 1 h, catches up after downtime) runs `/usr/local/sbin/suricata-rules-update.sh`:

1. snapshot the current rule directory;
2. `suricata-update` downloads ET Open, applies `suricata_disabled_sids`, disables rules for protocols turned off in `suricata.yaml`, and itself runs `suricata -T` on the merged file (restoring its backup if that fails);
3. the script then runs `suricata -T` on the **complete** configuration (including `local.rules` and `threshold.config`);
4. only if both pass is the engine told to reload (`SIGUSR2` — the new rule set is built beside the old one and swapped in, inspection never stops).

On any failure the previous files are restored, the engine is **not** reloaded (it keeps running on the rules it has), and an email plus a `daemon.err` syslog line are sent. After editing `/etc/suricata/rules/local.rules`, run `sudo /usr/local/sbin/suricata-rules-update.sh --reload-only` (validate + reload, same safety net).

### Resource use

Measured on Debian 13, Ubuntu 26.04 and Rocky 10 with the full ET Open set and this role's settings (`detect.profile: low`, one capture thread, capped flow/stream memory):

| | |
|---|---|
| Engine memory (RSS) | ~510–540 MB |
| Rule load at start-up | ~30 s (no inspection meanwhile) |
| Live reload | briefly ~2× engine memory while the new set is built |
| Daily update | ~1 min of one CPU core (two `suricata -T` loads, ~500 MB each) at low priority (`Nice=10`, idle I/O class) |
| CPU while running | low for typical server traffic; one core at a few hundred Mbit/s |

Plan for **at least 1.5 GB of free RAM** before enabling Suricata; on a 1–2 GB VPS leave it off. If `suricata.log` reports `kernel_drops` at shutdown, raise `suricata_af_packet_threads`.

**Why the update never kills the engine.** Each test load and each live reload briefly needs a second copy of the rule set. If the host runs out of memory at that moment, the kernel's OOM killer kills the largest process (the running engine), and systemd restarts it: a rule update, even a rejected one, would cost a restart and a ~30 s blind spot. To prevent that, the update job and everything it starts are marked as the OOM killer's first choice (`OOMScoreAdjust=1000`), and the script skips the run (email + `daemon.err` "SKIPPED … low memory") when `MemAvailable` is below the engine's size plus 25 %. Repeated "SKIPPED" mails mean the host is too small for Suricata alongside its workload.

### Hardening

- Starts as root only to open the capture socket, then runs as the unprivileged `suricata` account (`--user/--group`), keeping just the capture capabilities.
- systemd sandboxing in the unit override (`NoNewPrivileges`, `ProtectSystem=full`, `ProtectHome`, `PrivateTmp`, restricted address families, …).
- **MAC:** neither Debian/Ubuntu (AppArmor) nor Rocky/Alma (SELinux) ship a policy for Suricata — on EL10 the binary is labelled `bin_t` and runs as `unconfined_service_t`, and no AppArmor profile exists in `apparmor-profiles`/`apparmor-profiles-extra` (checked on all three). The configured paths are therefore not restricted by MAC; the privilege drop and sandboxing above are its confinement.
- Control socket (`suricatasc`) disabled; core dumps off (they would contain captured traffic); logs `0640`, readable by root and the `suricata` group only (they contain IPs, host names, URLs).
- `/etc/logrotate.d/suricata` is replaced in place (same path as the package's file, so there is never a duplicate stanza); it follows the logging role's retention and also rotates any log above 100 MB.

### Tuning noisy rules

Find the rule ID in the digest (`[1:<sid>:<rev>]`) and add it to `suricata_disabled_sids`; it stays disabled across updates. Only do this after checking that the traffic is legitimate — a disabled rule is a blind spot. For rate limiting rather than disabling, edit `/etc/suricata/threshold.config` (see the [Suricata thresholding docs 🡽](https://docs.suricata.io/en/latest/configuration/global-thresholds.html)).

## Samhain in detail

- **Mail:** Samhain's built-in SMTP client is switched off (`MailSeverity=none`). It delivers directly to the recipient domain's MX on port 25, bypassing the authenticated, TLS-verified relay, and most cloud providers block that port — alerts silently vanished. `samhain-digest.timer` instead reads Samhain's signed log file and mails events at or above `samhain_email_severity` via `sendmail -t`.
- **Severities** are names, lowest to highest: `debug`, `info`, `notice`, `warn`, `mark`, `err`, `crit`, `alert`. Changed, added or removed monitored files are `crit`; a shrinking log (rotation) is `warn`. Earlier versions of this role used numbers, which Samhain rejected — together with inline comments and an unsupported `dir=-1/...` syntax this had left Samhain monitoring nothing; the template now uses only syntax Samhain accepts and the molecule test fails on any "Invalid input" message.
- **Monitored:** `/usr/bin`, `/usr/sbin`, `/usr/lib`, `/usr/local/{bin,sbin}`, `/boot`, `/etc/{ssh,pam.d,sudoers.d,apparmor.d}` and the account files fully; `/etc` and `/etc/systemd/system` for ownership/permissions and new files; auth, audit and fail2ban logs as growing logs. Only paths that exist when the playbook runs are listed.
- **After package updates** the changed files are reported once. If they are expected, accept them into the baseline: `sudo samhain -t update && sudo systemctl restart samhain`.
- If `samhain -t init` or the service fails, the play prints a loud ⚠️ WARNING instead of silently continuing.

## Variables

| Variable | Description |
|---|---|
| `ids_enabled` | Master switch. `false` skips the entire role. |
| `fail2ban_enabled` | Enable fail2ban (default: `true`) |
| `fail2ban_send_email` | Queue bans for the digest email (default: `true`) |
| `fail2ban_ignoreip` | Space-separated IPs/CIDRs to never ban. **Add your workstation IP before first run.** |
| `fail2ban_maxretry` | Failures before ban (default: `5`) |
| `fail2ban_findtime` | Observation window in seconds (default: `600`) |
| `fail2ban_bantime` | Ban duration in seconds; `-1` for permanent (default: `86400` = 24h) |
| `fail2ban_digest_interval_minutes` | How often to send a batched ban digest email (default: `15`) |
| `suricata_enabled` | Enable the Suricata network IDS (default: `false`) |
| `suricata_home_net` | HOME_NET CIDRs (string or list); empty = private ranges + this host's addresses (`features.yml`) |
| `suricata_interface` | Interface to monitor; empty = default-route interface |
| `suricata_af_packet_threads` | Capture threads (default: `1`) |
| `suricata_email_max_priority` | Mail (and webhook) alerts with rule priority 1..N (default: `2`) |
| `suricata_digest_interval_minutes` | Suricata digest interval (default: `15`) |
| `suricata_disabled_sids` | Rule IDs kept disabled across updates (default: `[]`) |
| `samhain_enabled` | Enable Samhain host integrity monitoring (default: `true`) |
| `samhain_email_alerts` | Email the Samhain digest through the mail relay (default: `true`; `false` = log only). Samhain's built-in mailer is always off. |
| `samhain_email_severity` | Lowest Samhain severity **name** that is emailed (default: `crit`) |
| `samhain_digest_interval_minutes` | Samhain digest interval (default: `15`) |

All variables are defined in `group_vars/all/` (quickstart, features, or advanced). Retired variables (`snort_enabled`, `snort_home_net`, `snort_interface`, and the `psad_*` settings) trigger a warning if still set.

## Distribution availability

| Tool | Debian 13 / Ubuntu 26.04 | Rocky/Alma 10 | openSUSE Leap 16 |
|---|---|---|---|
| fail2ban | yes | yes (EPEL) | yes |
| Suricata | yes — Debian main 7.0.x, Ubuntu universe 8.0.x | yes — EPEL 10, 8.0.x | no (warn + skip) |
| Samhain | yes | no (warn + skip) | no (warn + skip) |

EPEL is enabled with the `epel-release` package from the distribution's signed extras repository; dnf verifies EPEL packages against the EPEL GPG key it installs.

## Egress filtering

With `egress_filtering_enabled: true`, the firewall role adds an outbound HTTPS rule (`process: suricata_rules`) when Suricata is enabled, so rule downloads keep working.

## Verification

```bash
# fail2ban — show active jails and banned IPs
sudo fail2ban-client status
sudo fail2ban-client status sshd

# fail2ban — test an unban (if you locked yourself out)
sudo fail2ban-client set sshd unbanip <your-ip>

# Suricata — status, recent alerts, last rule update
sudo systemctl status suricata
sudo tail /var/log/suricata/fast.log
sudo journalctl -u suricata-rules-update -n 20
# Harmless test alert (ET rule 2100498, "GPL ATTACK_RESPONSE id check returned root"):
curl -s http://testmynids.org/uid/index.html

# Samhain — daemon state, recent events, verify the signed log
sudo systemctl status samhain
sudo tail /var/log/samhain/samhain.log
sudo samhain -L /var/log/samhain/samhain.log

# Preview a digest without sending it
sudo HOST_ALERT_DRY_RUN=1 /usr/local/sbin/suricata-alert-digest.sh   # prints the email; marks the alerts as reported
```

## Security measures in detail

### fail2ban SSH brute-force banning

**Watches auth logs and inserts firewall rules after repeated failed attempts to stop credential-stuffing attacks.**

Brute-force and credential-stuffing attacks rely on being able to make thousands of attempts without consequences. fail2ban watches `/var/log/auth.log` (or `/var/log/secure` on RHEL) and inserts an iptables `REJECT` rule for any source IP that reaches the failure limit within the jail's time window. The `sshd` jail bans after 3 failures in 5 minutes for 2 hours; `sshd-ddos` and `pam-generic` use `fail2ban_maxretry` / `fail2ban_findtime` and ban for `fail2ban_bantime` (24 hours by default). Digest emails batch ban events to avoid notification flood during large bot surges.

[Read more 🡽](https://www.fail2ban.org/)

### Suricata network intrusion detection

**Inspects network traffic against tens of thousands of known attack signatures, without ever blocking traffic itself.**

fail2ban and CrowdSec detect attacks by looking at logs — they see the result of a connection but not its content. Suricata matches the packets themselves against the Emerging Threats signature set: exploitation attempts against specific CVEs, malware command-and-control protocols, reconnaissance tools. It alerts on traffic that looks malicious whether or not any authentication was attempted, and it sees outbound traffic too — the main way to notice that a compromised container is calling home. See [Suricata in detail](#suricata-in-detail) for the design and resource requirements.

[Read more 🡽](https://suricata.io/)

### Samhain host integrity monitoring

**Detects changed system binaries and configuration — the footprint of a successful intrusion.**

Attackers who gain root typically replace binaries, add accounts or loosen authentication so they can come back. Samhain checksums these files and reports any change hourly, by syslog (forwarded off-host before an attacker can erase it) and by email digest through the mail relay.

[Read more 🡽](https://la-samhna.de/samhain/)
