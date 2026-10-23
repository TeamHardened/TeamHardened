# Plan: a honeypot as an included project

**Status:** draft (2026-10-23). Decisions needed are marked **H1–H8** (section 5); H6 and H7 are decided. Nothing is built yet.

## 1. Why

A honeypot is a service that has no real users, so everyone who talks to it is, by definition, probing. That makes it useful in three ways this playbook cares about:

- **Detection.** Hidden on a private network or the VPN, any connection to it means something already inside is looking around: a compromised host, a stolen laptop on the tailnet. Nothing legitimate ever touches it, so its alerts have almost no false positives.
- **Defence.** The addresses that knock on it are attackers. Fed to CrowdSec, they can be banned from the real services before they reach them.
- **Education** (the project's third goal). Watching real brute-force attempts and the commands bots type after a "successful" login shows what the hardening in this playbook is for.

It is also a risk: it invites attackers to a host on purpose. The design below is mostly about containing that.

## 2. What to run

| Option | What it is | Fit |
|---|---|---|
| **[Cowrie 🡽](https://github.com/cowrie/cowrie)** | SSH and Telnet honeypot (medium interaction): accepts logins, emulates a shell and a file system, records every command and session. Actively maintained (3.1.3, October 2026); official image `cowrie/cowrie`; configured by `cowrie.cfg` or `COWRIE_*` environment variables. | **Recommended.** One small process, one protocol people attack all day, rich logs. Runs unprivileged on a high port, so it suits a rootless project. |
| **[OpenCanary 🡽](https://github.com/thinkst/opencanary)** | Low-interaction, many protocols (SSH, HTTP, FTP, SMB, MySQL, Redis, RDP, ...), from Thinkst; meant for detecting intruders *inside* a network. 0.9.10, September 2026; BSD licence. | A later option for the tripwire use (H1): more protocols, but thinner logs, and its usual Docker setup uses host networking, which projects may not. |
| **[T-Pot 🡽](https://github.com/telekom-security/tpotce)** | A whole distribution of 20+ honeypots with Elasticsearch and dashboards. | **Out of scope.** 8–16 GB of RAM, its own installer that takes over the machine, and far more attack surface than this playbook would accept. |

Version figures come from the projects' release pages; phase 0 confirms the image's user, ports and log format on the test hosts.

## 3. Proposed design

**A project like the WAF.** A `honeypot` role renders Cowrie's Compose file and settings; the projects role runs it as the internal project `honeypot`, under its own account `ct-honeypot` (section 2 of [rootless-docker-plan.md](rootless-docker-plan.md) and [podman-plan.md](podman-plan.md): own UID range, images pulled and ID-checked by `ct-pull`, updates with rollback, `no-new-privileges`). That gives it, for free, the strongest containment the playbook has, and it runs on either engine.

**Two exposures** (H1), one setting:

- `public`: on the internet, for research and ban lists. Expect thousands of attempts a day; the alert is a daily digest.
- `private`: on the VPN interfaces only (Tailscale, WireGuard; and optionally a LAN interface), as a tripwire. Any login attempt is an immediate alert.

**Containment, beyond a normal project:**

- **No outbound traffic at all, not even DNS.** Every project account may resolve names today; a honeypot gets an empty egress list and a new per-account flag that drops DNS too, since DNS can carry data out. It needs nothing outside: it only answers.
- **No real downloads, no forwarding, by default.** Cowrie can fetch the files an attacker `wget`s, and relay `ssh -L` port forwards. Both turn it into a tool attackers use against others (or against this host's private networks), so the shipped Compose file has both off, with a comment at each setting saying so (H6). They stay the user's to change; turning one on also needs outbound rules in the project's `egress_ports` (and DNS), since the account may send nothing by default, and the comment says that too.
- **Read-only container, no capabilities**, its writable state (session logs) in one named volume in the account's home.
- **A changed disguise.** Cowrie's default host name, banner and fake users are on every fingerprinting list; the role sets its own (from settings), so a bot cannot tell it from a real server at a glance.

**Ports.** Cowrie listens on 2222 (and 2223 for Telnet, H7); the projects role's existing low-port redirect sends public 22 (and 23) there. The real `sshd` must then not be on 22 (H4): `ssh_port` moves first, with `change-ssh-port.yml`. The firewall role now refuses any project whose public or peer port, or low-port redirect target, is `ssh_port` (2026-10-23): before, a project listing 22 replaced SSH's rate-limit rule and redirected every SSH connection, the admins' too, to itself. On a `private` honeypot the redirect applies on the VPN interfaces only.

**Where its findings go:**

- **Logs:** Cowrie's JSON log to the container's output, so the journal under `ct-honeypot`'s UID (`project-logs honeypot`), and from there to the remote syslog collector like every other log.
- **Bans** (H5): CrowdSec reads those lines, matched on the account's UID as it does for the WAF, and bans the address on this host's real services.
- **Alerts:** a digest timer (`public`) or an immediate `host-alert` per new source (`private`), through the one alert path.

**Placement** (H3): a host of its own is safest. On a host with real projects, an attacker who breaks out of Cowrie and then out of its account is next to them, and the host's address becomes better known to attackers.

## 4. Risks and what is out of scope

- **A container escape** lands in `ct-honeypot`, which owns nothing else and can send nothing out. A kernel exploit is the remaining path, as for every project; a dedicated host limits what it reaches.
- **Legal and provider terms.** Some hosting providers forbid honeypots, or treat the traffic they attract as abuse. Session logs hold what attackers type, which can include credentials stolen elsewhere: they are retained for a fixed time (H8) and readable by root only. The README says to check both before turning it on.
- **Out of scope:** high-interaction honeypots (real systems for attackers to use), malware capture and analysis, and sharing data with outside feeds (DShield, CrowdSec's community blocklist beyond what `crowdsec_enabled` already does).

## 5. Decisions needed

- **H1. Purpose.** (a) Both exposures, `public` and `private`, one role. (b) `public` only. (c) `private` (tripwire) only. Recommended: (a); the code is the same apart from the interfaces and the alert.
- **H2. How it is delivered.** Both ways run it through the projects role, so the account, ID range, checked images, updates and outbound rules are the same; they differ in what lives outside the Compose file.
  - (a) **A role** (`honeypot_enabled`) that runs it as an internal project, like the WAF. Adds: Cowrie's configuration rendered root-owned from the inventory, so downloads and forwarding stay off; the image pinned by digest in the role and bumped by review; and the host wiring (CrowdSec's log source, the alerts, the `private` redirect). Costs a role to maintain.
  - (b) **A companion guide** (`docs/honeypot/`) with a Compose file and a `projects` entry to copy. Simple and editable, but no-DNS, the `private` redirect and the CrowdSec source have no way to be expressed, and downloads and forwarding are whatever the project's repository says.
  - (c) **The middle path:** (b), plus general features of `projects` that every project can use: a per-project switch that drops DNS from its egress, public ports limited to the VPN interfaces (for `private`), and a per-project CrowdSec log source (by account UID, as the WAF's). The SSH-port check this needs is already in place. What stays Cowrie-specific: downloads and forwarding, off in the shipped Compose file with comments on the risk (H6), and the alert digest.
  - Recommended: (c); the general features help every project, and the honeypot teaches the pattern rather than hiding it in a role.
- **H3. Placement.** (a) Allowed next to other projects, with a warning on every run. (b) Refused on a host with other projects. (c) Allowed anywhere, no warning. Recommended: (a); a dedicated host is better, but small setups would otherwise not run one at all.
- **H4. The SSH port.** (a) Refuse a `public` honeypot while `ssh_port` is 22, and explain `change-ssh-port.yml`. (b) Put the honeypot on a different public port (2222) instead. Recommended: (a); bots mostly try 22, so (b) catches little.
- **H5. Bans.** (a) CrowdSec bans honeypot visitors on this host. (b) Logs only. Recommended: (a), when `crowdsec_enabled`; phase 0 checks whether CrowdSec's hub has a Cowrie parser or one must be written.
- **H6. Downloads and forwarding. Decided (2026-10-23): configurable, off in the shipped Compose file.** Each setting carries a comment on the risk: with downloads on, Cowrie fetches whatever URL an attacker types (other people's servers, or this host's private networks); with forwarding on, it relays the attacker's connections, so their attacks leave from your address. The comment also says either needs outbound rules in the project's `egress_ports`, since the account may send nothing by default, so turning one on is two deliberate edits, not one.
- **H7. Telnet. Decided (2026-10-23): off by default**, with a comment in the Compose file saying why: Telnet traffic is mostly IoT botnets replaying default passwords, far noisier than SSH and less instructive, and it is one more public port (23) with its own redirect. Turning it on is one setting plus `23` in `public_ports`.
- **H8. Session log retention.** (a) 30 days, a setting. (b) Kept until removed by hand. Recommended: (a).

## 6. Phases

0. **Spike** on the test hosts: Cowrie's image as a rootless project on both engines (its user, ports, read-only root), the JSON log in the journal, memory use, the client's address through the redirect, and whether CrowdSec's hub can parse Cowrie.
1. **The role and its tests**: `honeypot_enabled`, the `public` exposure, the containment (no egress, no DNS; downloads and forwarding off, with the warning comments), the SSH-port check; a Molecule scenario that logs in from the peer, runs commands, and proves the container can reach nothing, DNS included.
2. **Findings**: the digest, CrowdSec bans, and the `private` exposure with its immediate alert.
3. **OpenCanary** as a second tripwire engine, if wanted.
