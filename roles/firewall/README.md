# Role: firewall

Configures UFW (Uncomplicated Firewall) with a default-deny inbound policy, rate-limited SSH, and explicit rules for all intended open ports. Tagged `bootstrap` — runs fourth in the role sequence, immediately after SSH is hardened, so the firewall is in place before any other services are installed.

## What it does

1. **Installs UFW** on all four supported distributions (apt on Debian/Ubuntu, EPEL+dnf on RHEL, zypper on openSUSE), and **removes iptables persistence services that fight it**, left by earlier versions of the docker role: `iptables-persistent`/`netfilter-persistent` (Debian/Ubuntu, whose install removed UFW), `iptables-nft-services` (RHEL, conflicts with `ufw.service` and flushes every table when stopped; its stop action is neutralised first so the live rules survive the removal) and the custom `iptables-restore.service` (openSUSE).
2. **Resets to a clean baseline** on first run (skipped if UFW is already active, to avoid discarding rules set by earlier roles in the same play).
3. **Sets default policies** — deny all inbound, deny all routed/forwarded traffic. Outbound defaults to allow unless `egress_filtering_enabled: true`. (Container traffic is handled by the docker role's UFW-owned `DOCKER-USER` chain, see below.)
4. **Rate-limits SSH** before enabling UFW — prevents lockout and stops automated brute-force without requiring fail2ban. Skipped when `port_knocking_enabled: true`.
5. **Opens ports** from `ufw_allowed_ports` and each `docker_projects[].public_ports`.
6. **Applies cross-host rules** — auto-generated from `docker_projects[].peer_ports` for each peer host, merged with manual `ufw_cross_host_rules`.
7. **Blocks ports** in `ufw_blocked_ports` with explicit DENY rules (stronger than simply having no ALLOW rule).
8. **Enables UFW** and ensures it starts at boot, then **masks firewalld** on Rocky/AlmaLinux and openSUSE if it is installed. Two firewall managers stack (a packet must pass both), and firewalld's default zone allows only SSH on port 22, so firewalld starting after a reboot would block every other port UFW opened, including a non-default SSH port. Reverse with `systemctl unmask firewalld` only if you replace UFW.
9. **Enables logging** at `low` level — feeds CrowdSec's port-scan detection and incident response.
10. **Applies egress allow rules** when `egress_filtering_enabled: true` (from `firewall_egress_allow` in `advanced.yml`).
11. **Egress block alerting** is deployed by the [logging role](../logging/README.md#3-egress-block-alerting-tasksegress_alertyml) (it needs syslog-ng, which that role installs later in the play); this role only warns when egress filtering is on but `logging_enabled: false` , because then blocks go unreported.

## Security threats addressed

| Threat | Mitigation |
|---|---|
| Internet-exposed services that didn't intend to be | Default-deny inbound — services are unreachable unless explicitly opened |
| SSH brute-force and credential-stuffing | `ufw limit` drops connections exceeding 6/30s per source IP before fail2ban fires |
| Docker publishing ports behind the firewall's back | The docker role makes UFW the owner of Docker's `DOCKER-USER` chain: a published port is reachable only with a UFW route rule (created per published port by the docker role, never for ports in `ufw_blocked_ports`) |
| Host acting as a network relay | Default-deny routed policy blocks all forwarded traffic |
| Port scanners building a target map | Default deny shows them nothing; UFW logging at `low` feeds CrowdSec's `crowdsecurity/iptables` collection (crowdsec role), which bans detected scanners |
| Compromised host exfiltrating data | Egress filtering (optional) limits outbound to a whitelisted destination set |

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

## Egress filtering

With `egress_filtering_enabled: true` the outbound default changes from allow to deny. The role auto-injects rules for DNS, NTP, SMTP, package repositories, and configured service endpoints. **Populate `firewall_egress_allow` before enabling** — missing rules silently break package manager access, DNS resolution, and NTP synchronisation.

An egress block alert is written to `/var/log/ufw-egress-block.log` and emailed daily when unexpected outbound connections are dropped, from the host (`[UFW BLOCK]`) or from a container (`[UFW DOCKER EGRESS BLOCK]`, the docker role's container allow-list). The [logging role](../logging/README.md#3-egress-block-alerting-tasksegress_alertyml) sets this up.

Several services often need the same rule (package updates, ClamAV, rkhunter, Suricata and Tailscale all need `allow out 443/tcp`). UFW tells rules apart only by protocol, port and destination, so the role merges such entries into one rule whose comment names every reason, e.g. `Egress: package repositories; ClamAV freshclam signature updates [auto:clamav_updates,package_repos]` . Applying them one by one made each service overwrite the shared rule's comment, so every run reported a change.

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
