# Role: firewall

Configures UFW (Uncomplicated Firewall) with a default-deny inbound policy, rate-limited SSH, and explicit rules for all intended open ports. Tagged `bootstrap` — runs fourth in the role sequence, immediately after SSH is hardened, so the firewall is in place before any other services are installed.

## What it does

1. **Installs UFW** on all four supported distributions (apt on Debian/Ubuntu, EPEL+dnf on RHEL, zypper on openSUSE, together with `iptables`, which openSUSE's `ufw` package does not pull in although UFW cannot run without it), and **removes iptables persistence services that fight it**, left by earlier versions of the docker role: `iptables-persistent`/`netfilter-persistent` (Debian/Ubuntu, whose install removed UFW), `iptables-nft-services` (RHEL, conflicts with `ufw.service` and flushes every table when stopped; its stop action is neutralised first so the live rules survive the removal) and the custom `iptables-restore.service` (openSUSE).
2. **Resets to a clean baseline** on first run (skipped if UFW is already active, to avoid discarding rules set by earlier roles in the same play).
3. **Sets default policies** — deny all inbound, deny all routed/forwarded traffic. Outbound defaults to allow unless `egress_filtering_enabled: true`. (Container traffic is handled by the docker role's UFW-owned `DOCKER-USER` chain, see below.)
4. **Rate-limits SSH** before enabling UFW — prevents lockout and stops automated brute-force without requiring fail2ban. Skipped when `port_knocking_enabled: true`.
5. **Opens ports** from `ufw_allowed_ports` and each `docker_projects[].public_ports`.
6. **Applies cross-host rules** — auto-generated from `docker_projects[].peer_ports` for each peer host, merged with manual `ufw_cross_host_rules`.
7. **Blocks ports** in `ufw_blocked_ports` with explicit DENY rules (stronger than simply having no ALLOW rule).
8. **Enables UFW** and ensures it starts at boot, then **masks firewalld** on Rocky/AlmaLinux and openSUSE if it is installed. Two firewall managers stack (a packet must pass both), and firewalld's default zone allows only SSH on port 22, so firewalld starting after a reboot would block every other port UFW opened, including a non-default SSH port. Reverse with `systemctl unmask firewalld` only if you replace UFW.
9. **Enables logging** at `low` level — feeds CrowdSec's port-scan detection and incident response.
10. **Applies egress allow rules** when `egress_filtering_enabled: true` (from `firewall_egress_allow` in `advanced.yml`).
11. **Records every rule it creates** so the [prune step](#rule-pruning) at the end of the play can delete playbook-created rules that are no longer configured.
12. **Egress block alerting** is deployed by the [logging role](../logging/README.md#3-egress-block-alerting-tasksegress_alertyml) (it needs syslog-ng, which that role installs later in the play); this role only warns when egress filtering is on but `logging_enabled: false` , because then blocks go unreported.

## Security threats addressed

| Threat | Mitigation |
|---|---|
| Internet-exposed services that didn't intend to be | Default-deny inbound — services are unreachable unless explicitly opened |
| SSH brute-force and credential-stuffing | `ufw limit` drops connections exceeding 6/30s per source IP before fail2ban fires |
| Docker publishing ports behind the firewall's back | The docker role makes UFW the owner of Docker's `DOCKER-USER` chain: a published port is reachable only with a UFW route rule (created per published port by the docker role, never for ports in `ufw_blocked_ports`) |
| Host acting as a network relay | Default-deny routed policy blocks all forwarded traffic |
| Port scanners building a target map | Default deny shows them nothing; UFW logging at `low` feeds CrowdSec's `crowdsecurity/iptables` collection (crowdsec role), which bans detected scanners |
| Compromised host exfiltrating data | Egress filtering (optional) limits outbound to a whitelisted destination set |
| Forgotten openings — a port removed from the config but still open | [Rule pruning](#rule-pruning) deletes every playbook-created rule that is no longer configured |

## Port rule sources

UFW rules are derived from these sources, merged at runtime:

| Source | Chain | Purpose |
|---|---|---|
| `ufw_allowed_ports` | INPUT | Manual allow rules — internet-facing host services (the SSH port is **always skipped** here; see below) |
| `docker_projects[].public_ports` | INPUT | Per-project ports for services that listen on the host itself (`network_mode: host`) |
| `docker_projects[].peer_ports` | INPUT | Per-project source-IP-restricted ports (replication, admin APIs) |
| `ufw_cross_host_rules` | INPUT | Manual source-IP rules for services not auto-generated |
| Ports published in compose files (docker role) | route (FORWARD) | One `ufw route allow` rule per published **container** port |

```mermaid
flowchart TD
    L["ssh_port: LIMIT rule<br/>(sole owner - rate-limited)"] --> INPUT
    W["ufw_allowed_ports<br/>(ssh_port always skipped)"] --> INPUT
    P["docker_projects public_ports<br/>(host-network services)"] --> INPUT
    X["peer_ports + ufw_cross_host_rules<br/>(source-IP restricted)"] --> INPUT
    D["ufw_blocked_ports: DENY"] --> INPUT
    INPUT["INPUT (UFW): traffic to the host itself"] --> POL["default: deny in / allow out / deny routed"]
    C["Published container port<br/>(Docker DNATs it to the container)"] --> DU["FORWARD → DOCKER-USER<br/>(owned by UFW, docker role)"]
    R["ufw route allow … port &lt;container port&gt;<br/>(docker role; none for ufw_blocked_ports)"] --> DU
    DU -->|"route rule matches"| CT["container"]
    DU -->|"no route rule"| DROP["logged + dropped"]
```

Published container ports never pass `INPUT`: Docker rewrites them to the container's address first, so they cross `FORWARD`. The docker role therefore makes UFW the owner of Docker's `DOCKER-USER` chain (a block in `/etc/ufw/after.rules`) and allows each published port with a **route** rule naming the container port. See [Container traffic and UFW](../docker/README.md#container-traffic-and-ufw) for the full design, the container egress allow-list and restart behaviour.

> **Why the SSH port is special.** UFW identifies a rule by its `(port/proto/source)` tuple — **not** by its action. A plain `allow` and a `limit` for the same tuple are the *same rule*; the last one written wins. If `ufw_allowed_ports` emitted an `allow` for the SSH port, it would silently replace the rate-limit (`limit`) rule, disabling brute-force throttling. The whitelist therefore always skips `ssh_port`, leaving the rate-limit task (or knockd, when port knocking is enabled) as the rule's sole owner. To grant an unthrottled trusted client, add a **source-scoped** rule via `ufw_cross_host_rules` — a different tuple that coexists with the LIMIT rule.

## Variables

| Variable | File | Description |
|---|---|---|
| `ssh_port` | `quickstart.yml` | Port to rate-limit and allow for SSH |
| `ufw_allowed_ports` | `quickstart.yml` | List of `{port, proto, comment}` entries to open globally |
| `ufw_cross_host_rules` | `quickstart.yml` | Manual `{src, port, proto, comment}` rules |
| `ufw_blocked_ports` | `advanced.yml` | Ports to explicitly DENY |
| `egress_filtering_enabled` | `advanced.yml` | Enable default-deny outbound + whitelist |
| `firewall_egress_allow` | `advanced.yml` | Outbound allow rules when egress filtering is on |
| `port_knocking_enabled` | `features.yml` | Skip public SSH rule (knockd role manages SSH access) |
| `docker_projects` | `features.yml` | Compose projects; `public_ports` and `peer_ports` drive UFW INPUT rules (published ports get route rules from the docker role) |
| `firewall_port_whitelist_enabled` | `advanced.yml` | Default `true`. Opens ports listed in `ufw_allowed_ports`. Disabling withholds public access but never widens it (fails closed) |
| `firewall_peer_restrictions_enabled` | `advanced.yml` | Default `true`. Applies cross-host rules from `docker_projects[].peer_ports` and `ufw_cross_host_rules`. Disabling removes peer access, not exposure |
| `firewall_port_blocking_enabled` | `advanced.yml` | Default `true`. Applies explicit DENY rules from `ufw_blocked_ports` (host services). Container ports in the list get no route rule either way |
| `firewall_logging_enabled` | `advanced.yml` | Default `true`. Enables UFW logging at `low` level. Disabling removes CrowdSec/forensic visibility only — does not change what traffic is allowed |
| `firewall_prune_enabled` | `advanced.yml` | Default `true`. Deletes playbook-created (`[managed]`) rules that are no longer configured, at the end of every full run. `false` = rules are only ever added; see [Rule pruning](#rule-pruning) |

## Egress filtering

With `egress_filtering_enabled: true` the outbound default changes from allow to deny. The role auto-injects rules for DNS, NTP, SMTP, package repositories, and configured service endpoints. **Populate `firewall_egress_allow` before enabling** — missing rules silently break package manager access, DNS resolution, and NTP synchronisation.

An egress block alert is written to `/var/log/ufw-egress-block.log` and emailed daily when unexpected outbound connections are dropped, from the host (`[UFW BLOCK]`) or from a container (`[UFW DOCKER EGRESS BLOCK]`, the docker role's container allow-list). The [logging role](../logging/README.md#3-egress-block-alerting-tasksegress_alertyml) sets this up.

Several services often need the same rule (package updates, ClamAV, rkhunter, Suricata and Tailscale all need `allow out 443/tcp`). UFW tells rules apart only by protocol, port and destination, so the role merges such entries into one rule whose comment names every reason, e.g. `Egress: package repositories; ClamAV freshclam signature updates [auto:clamav_updates,package_repos]` . Applying them one by one made each service overwrite the shared rule's comment, so every run reported a change.

### SMTP relay

UFW rules take IP addresses, never hostnames, and a provider's SMTP host resolves to different addresses by region and over time. So the mail relay's egress rule (SMTP port only) is limited to the address ranges the provider itself publishes, downloaded on the controller on every run, or, for a relay that publishes none, to the addresses its hostname resolves to:

| `alert_smtp_provider` | Destination | Source |
|---|---|---|
| `gmail` (port 587) | Google's own ranges: every prefix of [goog.json 🡽](https://www.gstatic.com/ipranges/goog.json) that contains no Google Cloud customer range from [cloud.json 🡽](https://www.gstatic.com/ipranges/cloud.json) (about 95 prefixes) | Google |
| `outlook` (port 587) | The Exchange Online rows listing port 587 in the [Microsoft 365 endpoints web service 🡽](https://learn.microsoft.com/en-us/microsoft-365/enterprise/microsoft-365-ip-web-service) (about 27 prefixes) | Microsoft |
| `custom` with an IP address | exactly that address | — |
| `protonmail` | none needed (Postfix talks to the local Bridge; the Bridge's HTTPS has its own rule) | — |
| `fastmail` (port 465), `custom` with a hostname | the addresses the hostname resolves to (A and AAAA) on the managed host, kept current by a timer (below) | DNS |

Why not the whole of goog.json: it also lists the ranges Google leases to Google Cloud customers, so an attacker could rent a VM there and receive on the SMTP port from a compromised host. Keeping only goog.json prefixes that contain no customer range gives ~95 rules instead of the ~400 of an exact subtraction; if the SMTP host ever resolves outside them, the exact goog-minus-cloud prefix holding that address is added on that run.

Safety (gmail, outlook): both lists are validated (every entry must be a valid CIDR) and size-checked (a short list is treated as a broken download). If the download or validation fails, the run keeps the rules it created last time (read back from UFW) and warns; on a first run with no previous rules it stops with an explanation rather than block every alert silently. Ranges the provider drops are deleted by [rule pruning](#rule-pruning). A warning is printed when the SMTP host currently resolves outside the published ranges. Cost: each UFW rule takes 1–2 s per run to check, so `gmail` adds a couple of minutes to every run with egress filtering on.

#### Relays without a published list (fastmail, custom hostname)

Fastmail publishes no list of its submission servers (its SPF record lists the servers that deliver *outbound* mail, not `smtp.fastmail.com`), and a custom relay has none either. Opening the SMTP port to any address would let a compromised host send mail, or anything else on that port, to an attacker's server. Allowing only today's DNS answer forever would silently block every alert the day the provider moves its servers. So the allowed addresses follow DNS:

- **Every playbook run** resolves the hostname on the managed host (the same resolver Postfix uses) and allows exactly those addresses on the relay's port.
- **`smtp-egress-refresh.timer`** (daily, and 2 minutes after boot) runs the same check between playbook runs. When the addresses change it logs the change to syslog (tag `smtp-egress-refresh`) and emails `alert_email`. A change is usually routine provider maintenance; Postfix still verifies the relay's TLS certificate, so a spoofed DNS answer cannot read the mail or the SMTP password.

Both run the same script, `/usr/local/sbin/smtp-egress-refresh.sh` , so the playbook and the timer always agree on which rules are theirs. It touches **only** rules whose comment is `Egress: mail relay SMTP (<host>, resolved) [managed]`; every other rule is left alone. It allows new addresses *before* deleting stale ones, so mail never loses its path in between, and passes only values that parse as IP addresses to `ufw`. If the name does not resolve (DNS outage), it deletes nothing and keeps the last known-good rules (the playbook warns); on a first run with no earlier rules the playbook stops with an explanation. After it runs, the playbook records whatever rules carry that comment, so [rule pruning](#rule-pruning) keeps them.

To check by hand: `systemctl start smtp-egress-refresh.service` , then `journalctl -t smtp-egress-refresh` and `ufw status | grep resolved` .

When the timer is not needed (provider switched to gmail/outlook/protonmail or an IP address, egress filtering turned off, or a manual `smtp_relay` entry in `firewall_egress_allow`), the next run removes the timer, its service and the script, and rule pruning deletes the resolved rules. A custom relay given as an IP address gets one exact rule and no timer.

Limits: a provider that answers each lookup with a different subset of a large pool may see addresses come and go between runs (each change is emailed). If the timer adds a rule while a playbook run is between recording the rules and pruning, the prune deletes it and the next timer run adds it back. For a relay with fixed addresses, a manual `smtp_relay` entry in `firewall_egress_allow` avoids DNS entirely.

### Webhook targets

With `webhook_enabled: true` every `webhook_targets` entry gets an egress rule derived from its **URL**, whatever its `type` (`slack`, `discord`, `mattermost`, `generic` or any other): the port is the URL's explicit port, else 443 for `https://` and 80 for `http://` (a self-hosted Mattermost often listens on 8065), and the destination is the URL's host if it is an IP address, otherwise `any`. UFW accepts only IP addresses in rules and rejects hostnames ("Bad destination address"), and resolving a hostname at deploy time would pin the rule to CDN addresses that change without notice, so a hostname target opens its port to any destination; the rule comment names the host. Earlier versions derived the rule from the type only: Slack and Discord rules named a hostname (which UFW rejects, failing the run), and Mattermost or any other type got no rule at all and was silently blocked. Use an IP address in the URL, or a manual `process: webhook` entry in `firewall_egress_allow`, to scope the rule to one destination.

## Rule pruning

UFW rules used to be **only ever added**. Removing a port from `ufw_allowed_ports`, a peer from the inventory, a published port from a compose file or switching a feature off left the old ALLOW rule live — an opening that no longer appears anywhere in the configuration, which is exactly what an attacker's port scan finds and an operator's review misses.

Every rule this playbook creates now ends its comment with the marker **`[managed]`**, e.g. `HTTP [managed]` or `Egress: DNS resolution [auto:dns] [managed]`. The role that creates a rule also records it in a fact named `<role>_ufw_managed_rules` (`firewall_`, `tailscale_`, `wireguard_`, `docker_`, `gui_`, `monitoring_exporter_`). After **every** role has run, `playbook.yml` `post_tasks` runs [`tasks/prune.yml`](tasks/prune.yml):

1. `ufw show added` lists the rules UFW has saved.
2. A rule whose comment ends in `[managed]` but that no role recorded in this run (same comment, port, protocol, source and destination) is stale.
3. Each stale rule is deleted with `ufw delete …` (or `ufw route delete …`), IPv4 and IPv6 copies alike.

It runs at the end of the play, not inside this role, because roles later in the play (knockd, tailscale, wireguard, docker, gui, monitoring_exporter) add their own rules: a prune here would delete theirs before they had been recorded.

**Never deleted:**

- Rules **without** the marker: anything you added by hand, fail2ban's and knockd's per-IP rules, BunkerWeb's rules.
- The **SSH rate-limit rule** — it deliberately carries no marker. Deleting it by mistake (e.g. after editing `ssh_port` before sshd has moved) would lock every admin out; `change-ssh-port.yml` and the knockd role manage it.
- Anything on a **partial run**. The prune only runs on a full `ansible-playbook playbook.yml` without `--tags` or `--skip-tags`: on a partial run (including `--tags bootstrap`) the roles that did not run recorded nothing, and their still-wanted rules would look stale.

`--check --diff` lists the rules it would delete (the "Delete managed UFW rules" task shows each one) without deleting them.

**Upgrading:** the first full run after this change adds `[managed]` to the comments of the rules the current configuration creates. Rules from ports you had *already* removed before upgrading carry no marker and stay — find them with `sudo ufw status numbered` and remove them with `sudo ufw delete <number>`.

**Opting out:** `firewall_prune_enabled: false` in `advanced.yml` keeps the old add-only behaviour; you then delete stale rules by hand as above.

## Bootstrap safety

This role is tagged `bootstrap` and runs fourth in the sequence:

```
base (1) → users (2) → ssh (3) → firewall (4)
```

The SSH rate-limit rule is added **before** UFW is enabled to avoid dropping the Ansible control connection mid-play.

## Verification

```bash
# Show active ruleset
sudo ufw status verbose

# Confirm SSH rate limiting is in place
sudo ufw status | grep SSH

# Confirm UFW logging is active
sudo ufw status verbose | grep Logging

# Tail UFW block events
sudo tail -f /var/log/kern.log | grep 'UFW BLOCK'

# Tail egress block events (egress filtering only)
sudo tail -f /var/log/ufw-egress-block.log
```

## Security measures in detail

The measures are applied in the order listed. Expand each to read what it does and what threat it mitigates.

<details id="default-deny-inbound-policy">
<summary><strong>Default-deny inbound policy</strong></summary>

> **Blocks all incoming connections unless a rule explicitly allows them.**
>
> A default-allow firewall requires you to enumerate every bad thing to block — an impossible task. A default-deny firewall requires you to enumerate every good thing to allow — a finite and auditable list. UFW is configured with `default deny incoming` before any rules are added. Any service not explicitly opened is unreachable from the network, regardless of what it binds to on the host.
>
> [Read more 🡽](https://ubuntu.com/server/docs/security-firewall)

</details>

<details id="ssh-rate-limiting">
<summary><strong>SSH rate limiting</strong></summary>

> **UFW drops connections above a threshold rate before fail2ban fires, slowing brute-force attempts.**
>
> `ufw limit <port>/tcp` uses netfilter's `hashlimit` module to drop connections from a single source IP that exceed 6 connections in 30 seconds. This is applied to the SSH port before any application-layer rate limiting (fail2ban). It is a kernel-level defense that requires no daemon and survives a fail2ban crash. It also reduces the log noise that fail2ban must process during large-scale connection floods.
>
> [Read more 🡽](https://ubuntu.com/server/docs/security-firewall)

</details>

<details id="public-port-whitelist">
<summary><strong>Public port whitelist</strong></summary>

> **Only ports listed in public_ports are opened to the internet — everything else stays closed regardless of what applications bind to.**
>
> Docker and other services can bind to `0.0.0.0` and accidentally become internet-accessible if the firewall doesn't have explicit rules. This playbook derives UFW allow rules from the `public_ports` list in `docker_projects[]` — the firewall configuration is the single source of truth for internet exposure, not the application's bind address. A service that binds to a public port not in this list stays unreachable.
>
> Controlled by `firewall_port_whitelist_enabled` (default `true`). This only governs the `ufw_allowed_ports` mechanism — disabling it fails closed: no ports beyond the SSH rate-limit rule get opened, so intentionally-public services become unreachable rather than newly exposed.

</details>

<details id="peer-to-peer-port-restriction">
<summary><strong>Peer-to-peer port restriction</strong></summary>

> **Internal service ports are reachable only from explicitly listed peer IP addresses.**
>
> Some inter-service ports (replication, cluster communication, admin APIs) should be accessible from sibling servers but not from the open internet. The `peer_ports` field in `docker_projects[]` generates UFW rules that allow a given port from specific source IPs only. A database replication port open to a known peer is a very different risk profile from the same port open to `0.0.0.0`.
>
> Controlled by `firewall_peer_restrictions_enabled` (default `true`). Disabling it stops all cross-host rule generation (both auto-generated `peer_ports` rules and manual `ufw_cross_host_rules`) — sibling hosts lose the access they were granted, but nothing becomes more exposed than before.

</details>

<details id="explicit-port-blocking">
<summary><strong>Explicit port blocking</strong></summary>

> **Ports in ufw_blocked_ports stay closed, for host services and for container ports alike.**
>
> For services on the host, a port in `ufw_blocked_ports` gets an explicit `DENY` rule (INPUT), so it stays closed even if something later adds an `ALLOW` for it, and `ufw status` shows the intent. Container ports are different: Docker rewrites a published port to the container before filtering, so it crosses `FORWARD`, never `INPUT`, and an INPUT `DENY` cannot touch it. There the list works by omission. The docker role creates no route rule for a blocked host port, and its UFW-owned `DOCKER-USER` chain drops every published port without one (see [Container traffic and UFW](../docker/README.md#container-traffic-and-ufw), including the caveat for two host ports that share a container port).
>
> Controlled by `firewall_port_blocking_enabled` (default `true`). Disabling it removes the explicit DENY for host services. A blocked container port still gets no route rule.

</details>

<details id="egress-filtering">
<summary><strong>Egress filtering</strong></summary>

> **Changes outbound default to deny-all and allows only whitelisted destinations, containing the blast radius of a compromised host.**
>
> With default-allow outbound, a compromised host can immediately call back to an attacker's command-and-control server, exfiltrate data to any destination, or scan the internal network. With `egress_filtering_enabled: true`, the playbook generates explicit allow rules for known-good destinations (DNS resolvers, NTP servers, package repositories, SMTP relay, and any enabled service's endpoints). A compromised host cannot initiate arbitrary outbound connections.

</details>

<details id="container-egress-restriction">
<summary><strong>Container egress restriction</strong></summary>

> **Limits what external destinations Docker containers can reach, through the UFW-owned DOCKER-USER chain.**
>
> Docker containers run with outbound network access by default, and their traffic crosses `FORWARD`, so UFW's outbound policy (OUTPUT) does not apply to them. With `egress_filtering_enabled: true`, the `egress_ports` of every `docker_projects[]` entry (plus `process: docker_user` entries) form an allow-list in the docker role's block in `/etc/ufw/after.rules`: new container connections to anything else are logged and dropped, and UFW restores the list at every boot. A web application container that only needs to reach an SMTP relay should not be able to connect to arbitrary internet addresses. Details: [Container egress](../docker/README.md#container-egress-mode-a--mode-b).

</details>

<details id="ufw-logging-enabled">
<summary><strong>UFW logging enabled</strong></summary>

> **Records blocked packets to the kernel log so port-scan detection can analyze them.**
>
> UFW logging writes a `[UFW BLOCK]` line to the kernel log for dropped packets (rate-limited to about 3 per minute at `low`). By itself this is just visibility. With the crowdsec role, its `crowdsecurity/iptables` collection reads these lines from `/var/log/kern.log` and bans scanners. Logging is set to "low" (only blocked traffic, not allowed traffic) to avoid filling disks during normal operation. (PSAD used to read these lines too; it was removed because its packet-count thresholds never trigger on rate-limited logging, see the [ids role](../ids/README.md#psad--removed).)
>
> Controlled by `firewall_logging_enabled` (default `true`). Disabling it does not change what traffic is allowed or blocked — it only removes the log lines CrowdSec and incident response depend on for visibility into blocked traffic.
>
> [Read more 🡽](https://ubuntu.com/server/docs/security-firewall)

</details>
