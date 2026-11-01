# Plan: honeypots as included projects (Cowrie and OpenCanary)

**Status:** built (2026-10-23): H1–H8 and O1–O4 in section 6, all as recommended. The guide is [docs/honeypot/](../../samples/honeypot/README.md); the general features are in the projects, firewall and crowdsec roles; `molecule/honeypot/` tests both honeypots on both engines.

## 1. Why

A honeypot is a service that has no real users, so everyone who talks to it is, by definition, probing. That makes it useful in three ways this playbook cares about:

- **Detection.** Hidden on a private network or the VPN, any connection to it means something already inside is looking around: a compromised host, a stolen laptop on the tailnet. Nothing legitimate ever touches it, so its alerts have almost no false positives.
- **Defence.** The addresses that knock on it are attackers. Fed to CrowdSec, they can be banned from the real services before they reach them.
- **Education** (the project's third goal). Watching real brute-force attempts and the commands bots type after a "successful" login shows what the hardening in this playbook is for.

It is also a risk: it invites attackers to a host on purpose. The design below is mostly about containing that.

## 2. What to run

| Option | What it is | Fit |
|---|---|---|
| **[Cowrie 🡽](https://github.com/cowrie/cowrie)** | SSH and Telnet honeypot (medium interaction): accepts logins, emulates a shell and a file system, records every command and session. Actively maintained (3.1.3, October 2026); official image `cowrie/cowrie`; configured by `cowrie.cfg` or `COWRIE_*` environment variables. | **The first one.** One small process, one protocol people attack all day, rich logs. Suits both exposures. |
| **[OpenCanary 🡽](https://github.com/thinkst/opencanary)** | Low-interaction, many protocols (FTP, HTTP/HTTPS, MySQL, MSSQL, Redis, RDP, VNC, SIP, SNMP, TFTP, Git, SSH, Telnet, ...), from Thinkst; meant for detecting intruders *inside* a network. 0.9.10, September 2026; BSD licence; configured by one JSON file, `opencanary.conf`; logs to standard output and a file. | **The second one, a tripwire.** Each listening service is a trap an intruder's port scan finds; any touch is an alert. Thin logs, so little to learn from on the open internet. |
| **[T-Pot 🡽](https://github.com/telekom-security/tpotce)** | A whole distribution of 20+ honeypots with Elasticsearch and dashboards. | **Out of scope.** 8–16 GB of RAM, its own installer that takes over the machine, and far more attack surface than this playbook would accept. |

Version figures come from the projects' release pages; phase 0 confirms each image's user, ports and log format on the test hosts.

## 3. How they are delivered (H2: the middle path)

**A companion guide, `docs/honeypot/`**, with two Compose projects, `cowrie/` and `opencanary/`: each a Compose file, its configuration, and the `projects` entry to copy into the inventory. Each runs through the projects role like any project: its own account (`ct-cowrie`, `ct-opencanary`), its own UID range, images pulled and ID-checked by `ct-pull`, updates with rollback, `no-new-privileges`, on either engine ([podman-plan.md](podman-plan.md), [rootless-docker-plan.md](rootless-docker-plan.md)). No role of its own: the guide teaches the pattern, and the user edits the files.

**General features of `projects`** that the honeypots need and every project can use:

| # | Feature | Why the honeypots need it |
|---|---|---|
| F1 | **No DNS** for a project's account (`egress_dns: false`); with no `egress_ports`, the account can then send nothing at all | Every account may resolve names today, and DNS can carry data out. A honeypot only answers. |
| F2 | **Public ports limited to interfaces** (`public_ports[].interfaces: [tailscale0, wg0]`, or a LAN interface): the low-port redirect and the accept rule apply there only | The `private` exposure (H1): a tripwire on the VPN, invisible from the internet. |
| F3 | **A CrowdSec log source per project** (`crowdsec:` with the parser or collection): its container's journal lines, matched on the account's UID as the WAF's are | Bans (H5). Only the account's own lines count, so another account cannot get an address banned by faking them. |
| F4 | **Alerts from a project's log** (`log_alerts:` immediate per new source address, or a daily digest), through `host-alert` | The tripwire's whole point is the alert (immediate); a public honeypot's is the digest. |
| F5 | **A placement warning** (`exposed_to_attackers: true` on the entry): every run warns while such a project shares a host with others | H3. A dedicated host is safer; small setups may still share one. |
| F6 | **No public port claimed twice**: two projects, or a project and `ufw_allowed_ports`, listing the same port and protocol are refused | Both honeypots on one host must not collide (Cowrie and OpenCanary's SSH module on 22, say); today the first redirect silently wins. |

Already in place (2026-10-23): the firewall role refuses any project whose public or peer port, or low-port redirect target, is `ssh_port`, which H4 needs.

**Client addresses on Podman.** A container behind a Compose network on Podman sees the gateway's address, not the attacker's, which would make bans and alerts useless. On Podman the Compose files use `pasta` networking, as the WAF does; on rootless Docker, published ports keep the address already. The guide ships both variants and says which to use.

## 4. Cowrie

**Two exposures** (H1), set in its `projects` entry:

- `public`: on the internet, for research and ban lists. Expect thousands of attempts a day; the alert is a daily digest (F4).
- `private`: on the VPN interfaces only (F2), as a tripwire. Any login attempt is an immediate alert.

**Containment, beyond a normal project:**

- **No outbound traffic at all, not even DNS** (F1). It needs nothing outside.
- **No real downloads, no forwarding, by default.** Cowrie can fetch the files an attacker `wget`s, and relay `ssh -L` port forwards. Both turn it into a tool attackers use against others (or against this host's private networks), so the shipped Compose file has both off, with a comment at each setting saying so (H6). They stay the user's to change; turning one on also needs outbound rules in the project's `egress_ports` (and DNS), since the account may send nothing by default, and the comment says that too.
- **Read-only container, no capabilities**, its writable state (session logs) in one named volume in the account's home, kept 30 days by default (H8).
- **A changed disguise.** Cowrie's default host name, banner and fake users are on every fingerprinting list; the shipped configuration replaces them, and the guide says to pick your own.

**Ports.** Cowrie listens on 2222 (and 2223 for Telnet, off by default, H7); the projects role's low-port redirect sends public 22 (and 23) to 8022 (8023), which the Compose file publishes to them. The real `sshd` must then not be on 22 (H4): the general SSH-port check refuses it, and the guide explains `change-ssh-port.yml`.

**Where its findings go:** its JSON log to the container's output, so the journal under the account's UID (`project-logs cowrie`) and the remote syslog collector; CrowdSec bans (F3, H5); the digest or immediate alert (F4).

## 5. OpenCanary

**A tripwire first.** On the open internet every port is scanned all day, so a many-service honeypot there mostly produces noise; on a private network or the VPN, any touch means an intruder. The shipped `projects` entry is `private` (F2); `public` is possible (O1).

**Differences from upstream's Compose file:**

- **No host networking.** Upstream runs it with `network_mode: host`, which the projects role refuses (a project on the host's network could reach every loopback service). It publishes its ports instead, with `pasta` on Podman for real addresses (section 3). The `portscan` module, which needs the host's iptables, stays off, as it already is under Docker.
- **Unprivileged ports inside.** Each low service listens on its standard port plus `projects_low_port_offset` (FTP 21 on 8021, HTTP 80 on 8080), the port the redirect sends public 21 and 80 to, and is published on that same port. That works whatever the engine allows inside the container's namespace (Docker, and possibly Podman, let a container bind low ports without capabilities; phase 0 checks), and keeps the container's ports and the host's the same. Services above 1023 (MySQL 3306, Redis 6379, RDP 3389) keep their own.
- **Logs to standard output only.** The file handler (`/var/tmp/opencanary.log`) is dropped: the root file system is read-only, and the journal already has every line.
- **No outbound traffic, not even DNS** (F1); read-only, no capabilities, as Cowrie.

**Which services** (O2): a handful an intruder's scan looks for, each with a comment on what it imitates, the others listed and off. SSH and Telnet stay off when Cowrie runs on the same host (F6 refuses the clash anyway).

**Its findings:** every OpenCanary line is an event (a connection, a login attempt), so the alert is immediate per new source (F4); bans through CrowdSec (F3) when a parser exists (phase 0).

## 6. Decisions

Cowrie (decided 2026-10-23):

- **H1. Purpose: both exposures**, `public` and `private`, one Compose project, chosen in its `projects` entry.
- **H2. Delivery: the middle path**: the companion guide plus general project features (section 3).
- **H3. Placement: allowed next to other projects, with a warning on every run** (F5).
- **H4. The SSH port: refused while `ssh_port` is the honeypot's public port**, with directions to `change-ssh-port.yml` (in place for every project).
- **H5. Bans: CrowdSec bans honeypot visitors** on this host, when `crowdsec_enabled` (F3).
- **H6. Downloads and forwarding: configurable, off in the shipped Compose file.** Each setting carries a comment on the risk: with downloads on, Cowrie fetches whatever URL an attacker types (other people's servers, or this host's private networks); with forwarding on, it relays the attacker's connections, so their attacks leave from your address. The comment also says either needs outbound rules in the project's `egress_ports`, since the account may send nothing by default, so turning one on is two deliberate edits, not one.
- **H7. Telnet: off by default**, with a comment in the Compose file saying why: Telnet traffic is mostly IoT botnets replaying default passwords, far noisier than SSH and less instructive, and it is one more public port (23) with its own redirect. Turning it on is one setting plus `23` in `public_ports`.
- **H8. Session log retention: 30 days**, a setting.

OpenCanary (decided 2026-10-23, as recommended):

- **O1. Exposure.** (a) `private` in the shipped entry, `public` possible with a comment on the noise. (b) `private` only. Recommended: (a); the same F2 setting decides, and a lab may want to watch the internet's scans.
- **O2. Services on by default.** (a) A small set an intruder's scan looks for: HTTP (a login page), FTP, MySQL, Redis and RDP, the rest listed and off. (b) Only FTP, as upstream ships. (c) Everything that works without extra packages. Recommended: (a); a tripwire needs a few likely targets, and each service is one more parser of hostile input.
- **O3. The image.** (a) Thinkst's published image, pinned by digest like every image here. (b) Built from its Dockerfile by the project's builder account. Recommended: (a) if phase 0 finds the published image current and maintained, otherwise (b).
- **O4. Both honeypots on one host.** (a) Allowed, with distinct ports (F6). (b) One per host. Recommended: (a); together they cover SSH in depth and the rest wide.

## 7. Phase 0 results (2026-10-23)

Both images run by hand as the project account `ct-second` on the Podman test host (Debian 13), attacked from the Rocky host: read-only, every capability dropped, `no-new-privileges`, `pasta` networking, the account's empty outbound rules.

| Finding | Cowrie 3.1.2 | OpenCanary 0.9.10 |
|---|---|---|
| Image | `cowrie/cowrie`, signed; runs as UID 999; no shell in it (distroless) | `thinkst/opencanary`, about 1.2 GB; starts as root and drops to `nobody` itself |
| Runs as configured | yes, with one named volume for `var/` (session logs) | yes, as `user: 65534:65534`, started with `twistd -noy .../opencanary.tac --pidfile=` directly: `opencanaryd --dev` writes `/var/run/opencanaryd.pid` (read-only here) and calls the real `sudo` when not root |
| Events in the journal | JSON, with `COWRIE_HONEYPOT_LOGTYPE=plain` and `COWRIE_OUTPUT_JSONLOG_LOGFILE=/dev/stdout` (the image's rotating log type cannot seek on standard output) | JSON, the console handler alone; startup lines are `logtype` 1001, real events carry their own (Redis 17001) |
| The attacker's address | `src_ip` the peer's own address through `pasta` | `src_host` the peer's own address through `pasta` |
| Recorded | every login attempt with user name and password, the commands typed, a TTY log per session, the client's SSH fingerprint | the request or command per service; bare connects are not logged by most services |
| Downloads | **no setting turns them off**: `wget`, `curl`, `tftp` and `nc` in its shell connect for real. With no outbound rules, they hang until the session times out | n/a |
| Forwarding | **on by default** (`forwarding = true`); `COWRIE_SSH_FORWARDING=no` turned it off, and an `ssh -L` tunnel got nothing | n/a |
| Memory | ~73 MB, plus ~17 MB for the account's `pasta` | ~61 MB |

**CrowdSec's hub** has an official `crowdsecurity/cowrie-logs` parser, but it only reads Cowrie's text "new connection" lines for Telnet, and no official scenario bans on honeypot events; the rest are third-party community items. So the crowdsec role ships its own small parser per honeypot (their JSON) and one scenario: any touch bans the address at once. A touch cannot come from a spoofed address: SSH and the TCP services chosen for OpenCanary (O2) need a completed handshake. Addresses CrowdSec whitelists (private ranges, so a `private` tripwire's intruders on the VPN) are alerted on but not banned.

**Settled by the spike:**

- **Downloads (H6):** the shipped Compose file cannot switch them off; the account's empty outbound rules stop them. Its comment says so: giving the project `egress_ports` lets every `wget` an attacker types leave from your address.
- **One Compose file per engine:** `network_mode: pasta` exists on Podman only, so each honeypot ships `docker-compose.yml` (rootless Docker, which keeps addresses already) and `docker-compose.podman.yml`, picked with the entry's `compose_file`.
- **OpenCanary next to the WAF:** its HTTP service cannot take public 80 (the WAF holds it, and 8080, the redirect target). F6 must count the WAF's ports too.
- **Retention (H8):** a second container in Cowrie's Compose project, on the same volume and with no network, deletes session logs older than `RETENTION_DAYS` (30) at start and once a day.

**Found while building it** (the Molecule scenario):

- **A Compose change without a new image was never applied.** The playbook and the updater fast-forwarded the checkout, but only image changes recreated containers, so a changed port or disguise waited for the next reboot. A playbook run that moves a checkout now reloads the project, and the updater applies the commits it pulls; Compose recreates only the services they touch.
- **Public 22 lands on 8022**, the redirect target (port + `projects_low_port_offset`), so Cowrie's Compose file publishes `8022:2222`, not `2222:2222`. The projects role's warning for an unpublished redirect target named it.
- **OpenCanary refuses to start when two services share a port**, enabled or not: `httpproxy` moved to 3128, off the HTTP service's 8080.
- **DNS through a NAT rule** (Docker's embedded resolver on 127.0.0.11) reaches its listener on another port, so `egress_dns: false` matches the connection's original port 53, not the port it ends up at.

## 8. Risks and what is out of scope

- **A container escape** lands in the honeypot's account, which owns nothing else and can send nothing out. A kernel exploit is the remaining path, as for every project; a dedicated host limits what it reaches.
- **Legal and provider terms.** Some hosting providers forbid honeypots, or treat the traffic they attract as abuse. Session logs hold what attackers type, which can include credentials stolen elsewhere: they are retained for a fixed time (H8) and readable by root only. The guide says to check both before turning one on.
- **Out of scope:** high-interaction honeypots (real systems for attackers to use), malware capture and analysis, and sharing data with outside feeds (DShield, CrowdSec's community blocklist beyond what `crowdsec_enabled` already does).

## 9. Phases

0. **Spike** on the test hosts, for both images: as rootless projects on both engines (user, ports, read-only root, OpenCanary on unprivileged ports), their logs in the journal, memory use, the client's address through the redirect (`pasta` on Podman), and whether CrowdSec's hub parses either.
1. **The general features** F1, F2, F5 and F6 in the projects and firewall roles, with tests (no DNS proven from inside a container; a VPN-only public port reachable over `wg0` and not over the public address; duplicate ports refused).
2. **Cowrie's Compose project and guide**: both exposures, the warning comments, the disguise; a Molecule scenario that logs in from the peer, runs commands, and proves the container can reach nothing, DNS included.
3. **Findings**: F3 (CrowdSec) and F4 (alerts), for Cowrie's digest and immediate alerts.
4. **OpenCanary's Compose project**: the services chosen (O2), private by default (O1), its immediate alerts; added to the same scenario.
