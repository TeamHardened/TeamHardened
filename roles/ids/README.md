# Role: ids

![Layer: detection](../../docs/diagrams/layer-detection.svg)

## In one sentence

Intrusion detection watches for the signs of an attack in three places, the login logs, the network traffic and the system's own files, so that an attempt is stopped or at least reported while there is still time to act.

**Assumes:** [audit trails](../../README.md#monitoring-audit-trails-and-accountability). **Builds on:** the [firewall](../firewall/README.md) (where bans take effect) and the [logging](../logging/README.md) role (which forwards the evidence off the server); alerts are raised with the [base](../base/README.md) role's `host-alert`.

## Concepts

### Three places to look

<details>
<summary>Three places to look for an intruder</summary>

The ids role watches three things on this server. fail2ban watches the login logs, SSH and local logins such as su and sudo, and after repeated authentication failures bans the address in the firewall for hours; it also reports the bans. Suricata, which is opt-in and needs about 600 MB of memory, watches a copy of every packet on the main network interface for known attack patterns. Samhain, on Debian and Ubuntu, watches programs, libraries, boot files and security settings for changes against a baseline. All three report through one digest per period, raised with host-alert: logged first, then a summary emailed. fail2ban acts on its own; Suricata and Samhain only report, and a person decides what to do.

</details>

![Three places to look for an intruder](diagrams/watch-points.svg)

No single tool sees every attack. **Logs** show what was attempted against a service: a bot trying password after password. **Network traffic** shows what was sent, whether or not anyone logged in: an exploit aimed at a known vulnerability, or a compromised program calling its operator. **Files on disk** show what an intruder left behind: a replaced program, a new account, a loosened setting. This role runs one tool for each: **fail2ban** for the logs, **Suricata** for the traffic, **Samhain** for the files. fail2ban stops the attempt itself; the other two only report, because a wrong automatic reaction to them could lock out legitimate users.

### Banning a repeat offender

<details>
<summary>How fail2ban bans an address</summary>

fail2ban reads failed logins from the authentication log. A jail counts them per address within a time window, for example three in five minutes for the sshd jail, and when the count is reached bans the address for the jail's ban time, after which the ban is removed. Every ban is recorded in fail2ban.log, kept a year and sent to the remote collector, to chat and to the digest. The ban adds the address to the f2b chain of that jail, which sits first in the firewall's INPUT chain: a new packet from any address meets that check before UFW's rules, which allow SSH with a rate limit, and before sshd itself. A banned address is therefore refused on the jail's ports, the SSH port for the SSH jails, though UFW allows them, and a firewall reload does not lift the ban.

</details>

![How fail2ban bans an address](diagrams/ban.svg)

A bot guessing passwords makes thousands of attempts. fail2ban counts the failures per address, and once an address has failed too often within a short time it is refused by the firewall for a while. The ban sits in front of the firewall's other rules, so the address is refused on the port it attacked even though that port, SSH, is open to everyone. With key-only SSH a password guess can never succeed anyway, but the ban stops the noise and keeps bots away from the login code entirely.

### Watching the traffic

A network intrusion detection system reads a **copy** of every packet and compares it with signatures of known attacks, tens of thousands of them, published by Emerging Threats. Because it only reads a copy, a wrong signature, an overload or a crash can only cost alerts, never connections. It is **opt-in**: it needs about 600 MB of memory.

### Noticing changed files

An intruder with root usually changes something so they can come back: a program replaced with one that lets them in, an account added, a setting loosened. Integrity monitoring records a **baseline**, a checksum of every important file, and reports any difference. After a legitimate change (a package update, your own edit) you accept it into the baseline; anything else is a reason to look closely.

### Digests, not one email per event

One scan can raise hundreds of alerts a minute. One email each would bury the inbox and use up the mail provider's sending limit, after which no alert from this server gets through at all. Each tool's events are therefore gathered into one digest per period (15 minutes by default) and raised as one alert.

## How this project hardens it

### Security threats addressed

| Threat | Mitigation in the code |
|---|---|
| Password guessing against SSH | [the SSH jails](templates/fail2ban-jail.local.j2#L127 "§doc ids.jail-sshd"), with bans [in front of UFW](templates/fail2ban-jail.local.j2#L75 "§doc ids.banaction") |
| Guessing local passwords (su, sudo) | [the pam-generic jail](templates/fail2ban-jail.local.j2#L192 "§doc ids.jail-pam") |
| Exploits against services, malware calling out | [Suricata](tasks/suricata.yml#L2 "§doc ids.suricata"), watching [a copy of the traffic](templates/suricata.yaml.j2#L171 "§doc ids.capture") with this server [counted as "us"](templates/suricata.yaml.j2#L27 "§doc ids.home-net") |
| A tampered rule set | [every new set must load before use](templates/suricata-rules-update.sh.j2#L5 "§doc ids.rules-update"); [what is and is not verified](templates/suricata-rules-update.sh.j2#L24 "§doc ids.rules-supply") |
| A rule update killing the running engine | [skipped when memory is short](templates/suricata-rules-update.sh.j2#L122 "§doc ids.rules-memory") |
| A compromised packet parser running as root | [the engine drops root](tasks/suricata.yml#L307 "§doc ids.suricata-unit") and [is sandboxed](templates/suricata.yaml.j2#L254 "§doc ids.suricata-hardening") |
| Replaced programs, new accounts, loosened settings | [Samhain](tasks/samhain.yml#L2 "§doc ids.samhain") against [a baseline](tasks/samhain.yml#L169 "§doc ids.samhain-baseline") of [these paths](templates/samhain.rc.j2#L111 "§doc ids.samhain-paths") |
| Alerts lost to mail limits during a flood | digests: [bans](templates/fail2ban-digest.sh.j2#L5 "§doc ids.fail2ban-digest"), [Suricata](templates/suricata-alert-digest.sh.j2#L8 "§doc ids.suricata-digest"), [Samhain](templates/samhain-digest.sh.j2#L9 "§doc ids.samhain-digest"), each event [reported once](templates/log-digest-common.sh.j2#L24 "§doc ids.digest-position") |

### Security measures in detail

<details id="fail2ban-ssh-brute-force-banning">
<summary><strong>fail2ban brute-force banning</strong></summary>

> **Bans an address after repeated failed logins, in front of every other firewall rule.**
>
> The `sshd` jail bans after 3 failed logins in 5 minutes for 2 hours, so an admin who mistypes a TOTP code twice is not banned; `sshd-ddos` bans connection floods (connections that send no SSH greeting, or drop before authenticating) after 6 within the default window, for 24 hours, and never counts failed logins ([the flood filter](templates/fail2ban-filter-sshd-flood.conf.j2#L3 "§doc ids.filter-sshd-flood")); `pam-generic` (local logins such as `su` and `sudo`) after the defaults, 5 in 10 minutes, for 24 hours. Each jail has its own chain (`f2b-<jail>`), created at its first ban and placed first in `INPUT`: a banned address is refused on that jail's ports (the SSH port for the SSH jails, every port for `pam-generic`) before UFW's rules allow them, and `ufw reload` does not lift the ban. Addresses in `fail2ban_ignoreip` are never banned. Every ban is in `/var/log/fail2ban.log`, kept a year and forwarded to the collector.
>
> **Configurable:** `fail2ban_enabled`, `fail2ban_ignoreip`, and any jail.local key in `fail2ban_jail`, by section in fail2ban's own names (`DEFAULT`, `sshd`, or a jail of your own) — ⚠️ a change that bans later, for less time or not at all warns on every run. **In the code:** [the overview](tasks/fail2ban.yml#L2 "§doc ids.fail2ban"), [the ban action](templates/fail2ban-jail.local.j2#L75 "§doc ids.banaction"), [the SSH jails](templates/fail2ban-jail.local.j2#L127 "§doc ids.jail-sshd"), [the settings](defaults/main.yml#L12 "§doc ids.settings"), [the checks](tasks/fail2ban.yml#L19 "§doc ids.jail-checks").

</details>

<details id="suricata-network-intrusion-detection">
<summary><strong>Suricata network intrusion detection</strong></summary>

> **Matches the traffic against known attack signatures, without ever blocking it.**
>
> Suricata reads a copy of each packet on the default-route interface and alerts on matches from the Emerging Threats Open rule set, about 50 000 signatures, including outbound traffic: the main way to notice that something on the server calls home. It is passive by design: an inline IPS would drop packets on a false positive, possibly the SSH session you need to fix it. Rules are updated daily, and a new set reaches the engine only after it loads cleanly with the complete configuration; otherwise the previous rules stay and an alert is raised. The engine starts as root only to open the capture socket, then runs as the `suricata` account in a systemd sandbox.
>
> **Configurable:** `suricata_enabled`, `suricata_home_net`, `suricata_interface`, `suricata_disabled_sids`, `suricata_alert_max_priority`. **In the code:** [the overview](tasks/suricata.yml#L2 "§doc ids.suricata"), [capture](templates/suricata.yaml.j2#L171 "§doc ids.capture"), [HOME_NET](templates/suricata.yaml.j2#L27 "§doc ids.home-net"), [memory limits](templates/suricata.yaml.j2#L216 "§doc ids.suricata-limits"), [the rule update](templates/suricata-rules-update.sh.j2#L5 "§doc ids.rules-update"), [the setting](../common/defaults/main/ids.yml#L24 "§doc ids.suricata-setting").

</details>

<details id="samhain-host-integrity-monitoring">
<summary><strong>Samhain host integrity monitoring</strong></summary>

> **Detects changed programs, libraries, boot files and security settings, the footprint of a successful intrusion.**
>
> Samhain checks its baseline hourly and logs every difference with a severity: a changed, added or removed monitored file is `crit`. Events of `warn` and above go to syslog (forwarded off the server); those at `samhain_alert_min_severity` and above are raised in the digest. Its own mailer is off: it would go straight to the recipient's mail server on port 25, past the mail relay, and most networks block that. Samhain is packaged for Debian and Ubuntu only.
>
> A package update changes the very files Samhain watches, and so would raise `crit` alerts for every upgrade. The baseline is therefore [taken again after each change to the installed packages](templates/samhain-post-update.sh.j2#L3 "§doc ids.samhain-update"): after each unattended upgrade or vendor update, and at the end of every playbook run, which installs the later roles' packages after Samhain's first baseline. Only a change to the list of installed packages and their versions counts, so a replaced program with no package change is still reported.
>
> Its port check finds a listening service that `ss` does not show, as a rootkit hides its own, by trying to bind every port every few minutes. The [auditd](../auditd/README.md) role records every bind made as root, except samhain's once it is installed; until the running audit rules skip it (from the first run after a reboot on a new server), the check is off and the run says so.
>
> **Configurable:** `samhain_enabled`, `samhain_digest_enabled`, `samhain_alert_min_severity`, `samhain_portcheck_interval_minutes` (0 turns the port check off; raise it on a slow CPU, where one pass can take longer than the default 5 minutes). **In the code:** [the overview](tasks/samhain.yml#L2 "§doc ids.samhain"), [what is watched](templates/samhain.rc.j2#L111 "§doc ids.samhain-paths"), [severities](templates/samhain.rc.j2#L54 "§doc ids.samhain-severity"), [logging and mail](templates/samhain.rc.j2#L29 "§doc ids.samhain-log"), [the baseline](tasks/samhain.yml#L169 "§doc ids.samhain-baseline"), [the port check](tasks/samhain.yml#L115 "§doc ids.samhain-portcheck"), [the baseline after package changes](tasks/samhain.yml#L185 "§doc ids.samhain-update-tasks").

</details>

<details id="ids-digests">
<summary><strong>Digests reported exactly once</strong></summary>

> **Each tool's events are raised as one alert per period, and every event is reported once, across log rotation too.**
>
> The Suricata and Samhain digests remember the position in the log they last reported (inode and offset), so a rotated log is finished before the new one is read, and a failed run is retried with the same events. Suricata's digest lists only alerts at rule priority 1 to `suricata_alert_max_priority`; lower ones are counted. fail2ban's bans are queued by its own action and flushed by the digest timer.
>
> **Configurable:** `fail2ban_digest_interval_minutes`, `suricata_digest_interval_minutes`, `samhain_digest_interval_minutes`. **In the code:** [the position](templates/log-digest-common.sh.j2#L24 "§doc ids.digest-position"), [bans](templates/fail2ban-digest.sh.j2#L5 "§doc ids.fail2ban-digest"), [Suricata](templates/suricata-alert-digest.sh.j2#L8 "§doc ids.suricata-digest"), [Samhain](templates/samhain-digest.sh.j2#L9 "§doc ids.samhain-digest").

</details>

## On your runtime

<details>
<summary><strong>Podman</strong> (default) — container traffic is seen; logins are the host's</summary>

The jails watch the server's own logins, not the projects' applications. Suricata sees traffic between the internet and the projects, because it crosses the monitored interface; traffic between two projects on the same server does not, and is not inspected.

</details>

<details>
<summary><strong>Docker</strong> — the same</summary>

As with Podman: the jails cover the server's logins, and Suricata sees what crosses the main interface, not traffic between containers on a Docker bridge.

</details>

<details>
<summary><strong>Kubernetes</strong> — node traffic only</summary>

Suricata on a node sees what crosses that node's main interface. Pod-to-pod traffic inside the overlay network, and the cluster's own components, are not inspected; use the cluster's own tooling (Falco for runtime behaviour, see the [falco](../falco/README.md) role).

</details>

## Check it yourself

These commands only read, apart from the last, which prints a digest and marks its alerts as reported.

1. **fail2ban runs its jails, and bans sit in front of UFW:**

   ```bash
   sudo fail2ban-client status
   sudo iptables -S INPUT | head -n 3
   ```

   The jails `pam-generic`, `sshd` and `sshd-ddos`. Once a jail has banned an address, the first `INPUT` rules jump to its `f2b-…` chain (for `sshd`, `-p tcp -m multiport --dports <ssh_port> -j f2b-sshd`), ahead of UFW's `ufw-before-logging-input`. Before the first ban there is no such chain yet.

2. **Suricata inspects traffic and its rules are current** (with `suricata_enabled: true`):

   ```bash
   systemctl is-active suricata
   systemctl list-timers suricata-rules-update.timer
   sudo journalctl -u suricata-rules-update -n 5 --no-pager
   ```

   `active`, the daily timer scheduled, and the last run ending with the rule count or "unchanged".

3. **Suricata loaded its rules and is inspecting:**

   ```bash
   sudo grep -E 'signatures processed|Engine started' /var/log/suricata/suricata.log | tail -n 2
   sudo tail -n 3 /var/log/suricata/fast.log
   ```

   About 50 000 signatures processed and `Engine started`; `fast.log` holds the alerts seen so far, one per line (on most servers some `ET INFO` lines appear within a day, package downloads among them).

4. **Samhain watches** (Debian and Ubuntu):

   ```bash
   systemctl is-active samhain
   sudo tail -n 2 /var/log/samhain/samhain.log
   ```

   `active`, and the latest entry (an hourly `MARK` when nothing changed) followed by its signature line: every entry is signed, so an edited log shows.

5. **What the next digest would say:**

   ```bash
   sudo HOST_ALERT_DRY_RUN=1 /usr/local/sbin/suricata-alert-digest.sh
   ```

   The email it would raise, and the report kept on the server, or nothing when there are no new alerts.

## Running it

### Before the first run

Add your workstation's address to [`fail2ban_ignoreip`](../common/defaults/main/ids.yml#L12 "§doc ids.ignoreip-setting"): a few failed attempts from your own machine (a wrong key) would otherwise ban you.

### Turning on Suricata

Set [`suricata_enabled: true`](../common/defaults/main/ids.yml#L24 "§doc ids.suricata-setting") on a server with at least 1.5 GB of free memory: the engine takes about 550 MB, a rule reload briefly twice that, and loading the rules takes about 30 seconds. It is available on Debian, Ubuntu, Rocky and AlmaLinux (EPEL), not on openSUSE. With egress filtering, the firewall role opens the rule downloads.

### When something goes wrong

- **You banned yourself:** from another address or the console, `sudo fail2ban-client set sshd unbanip <address>`, then add it to `fail2ban_ignoreip`.
- **A rule keeps firing on legitimate traffic:** take its ID from the digest (`[1:<sid>:<rev>]`), check the traffic really is legitimate, and add it to `suricata_disabled_sids`. A disabled rule is a blind spot.
- **"rule update SKIPPED … low memory" alerts:** the server is too small for Suricata alongside its workload.
- **After a package update Samhain reports changed files:** the baseline follows package changes by itself, so this means a change outside the package manager (or a package installed by hand, which joins the baseline only at the next update or playbook run). If you made the change yourself, accept it: `sudo /usr/local/sbin/samhain-post-update.sh --force`; its log is `/var/log/samhain/samhain-update.log`.
- **After editing `/etc/suricata/rules/local.rules`:** `sudo /usr/local/sbin/suricata-rules-update.sh --reload-only` checks and loads them with the same safety net.

## Where it lives in the code

- **Settings you change:** [addresses never banned](../common/defaults/main/ids.yml#L12 "§doc ids.ignoreip-setting") and [Suricata on or off](../common/defaults/main/ids.yml#L24 "§doc ids.suricata-setting") (shared, `roles/common`), [`fail2ban_jail` and everything else](defaults/main.yml#L12 "§doc ids.settings") (`defaults/main.yml`).
- **fail2ban**: [overview](tasks/fail2ban.yml#L2 "§doc ids.fail2ban") · [ban action](templates/fail2ban-jail.local.j2#L75 "§doc ids.banaction") · [SSH jails](templates/fail2ban-jail.local.j2#L127 "§doc ids.jail-sshd") · [local logins](templates/fail2ban-jail.local.j2#L192 "§doc ids.jail-pam") · [the digest](templates/fail2ban-digest.sh.j2#L5 "§doc ids.fail2ban-digest")
- **Suricata**: [overview](tasks/suricata.yml#L2 "§doc ids.suricata") · [HOME_NET](templates/suricata.yaml.j2#L27 "§doc ids.home-net") · [outputs](templates/suricata.yaml.j2#L98 "§doc ids.suricata-outputs") · [capture](templates/suricata.yaml.j2#L171 "§doc ids.capture") · [memory](templates/suricata.yaml.j2#L216 "§doc ids.suricata-limits") · [hardening](templates/suricata.yaml.j2#L254 "§doc ids.suricata-hardening") · [the unit](tasks/suricata.yml#L307 "§doc ids.suricata-unit") · [rule updates](tasks/suricata.yml#L228 "§doc ids.rules-tasks"), [the script](templates/suricata-rules-update.sh.j2#L5 "§doc ids.rules-update"), [rule integrity](templates/suricata-rules-update.sh.j2#L24 "§doc ids.rules-supply"), [memory safety](templates/suricata-rules-update.sh.j2#L122 "§doc ids.rules-memory") · [the digest](templates/suricata-alert-digest.sh.j2#L8 "§doc ids.suricata-digest")
- **Samhain**: [overview](tasks/samhain.yml#L2 "§doc ids.samhain") · [baseline](tasks/samhain.yml#L169 "§doc ids.samhain-baseline") · [port check](tasks/samhain.yml#L115 "§doc ids.samhain-portcheck") · [what is watched](templates/samhain.rc.j2#L111 "§doc ids.samhain-paths") · [severities](templates/samhain.rc.j2#L54 "§doc ids.samhain-severity") · [logging and mail](templates/samhain.rc.j2#L29 "§doc ids.samhain-log") · [the digest](tasks/samhain.yml#L275 "§doc ids.samhain-digest-tasks"), [its script](templates/samhain-digest.sh.j2#L9 "§doc ids.samhain-digest")
- **Digests**: [each event once](templates/log-digest-common.sh.j2#L24 "§doc ids.digest-position"); **per distribution**, package and path names: `vars/Debian.yml`, `vars/RedHat.yml`, `vars/Suse.yml`.

## Trade-offs

- **Suricata reports, never blocks.** A malicious connection it recognises still completes; blocking is left to fail2ban and [CrowdSec](../crowdsec/README.md), which act on narrower evidence.
- **The Emerging Threats rules are not signed.** They come over HTTPS with a verified certificate, but a compromise of the rule server itself would not be detected; rules cannot run code, and each set must load before use.
- **Suricata needs memory**, and is off by default; **Samhain runs on Debian and Ubuntu only**; Suricata is not packaged for openSUSE.
- **Port scans** are detected by CrowdSec (reading UFW's drop log) and by Suricata, not by fail2ban. With neither, scans are only blocked by UFW's default deny.

## Going further

- [fail2ban 🡽](https://github.com/fail2ban/fail2ban): jails, filters and actions.
- [Suricata documentation 🡽](https://docs.suricata.io/): rules, thresholds ([global thresholds 🡽](https://docs.suricata.io/en/latest/configuration/global-thresholds.html)) and performance.
- [Emerging Threats Open 🡽](https://rules.emergingthreats.net/): the rule set.
- [Samhain manual 🡽](https://la-samhna.de/samhain/): configuration and severities.
