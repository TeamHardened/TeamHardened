# Role: firewall

Configures UFW (Uncomplicated Firewall) with a default-deny inbound policy, rate-limited SSH, and explicit rules for all intended open ports. Tagged `bootstrap` — runs fourth in the role sequence, immediately after SSH is hardened, so the firewall is in place before any other services are installed.

## What it does

1. **Installs UFW** on all four supported distributions (apt on Debian/Ubuntu, EPEL+dnf on RHEL, zypper on openSUSE).
2. **Resets to a clean baseline** on first run (skipped if UFW is already active, to avoid discarding rules set by earlier roles in the same play).
3. **Sets default policies** — deny all inbound, deny all routed/forwarded traffic. Outbound defaults to allow unless `egress_filtering_enabled: true`.
4. **Rate-limits SSH** before enabling UFW — prevents lockout and stops automated brute-force without requiring fail2ban. Skipped when `port_knocking_enabled: true`.
5. **Opens ports** from `ufw_allowed_ports` and each `docker_projects[].public_ports`.
6. **Applies cross-host rules** — auto-generated from `docker_projects[].peer_ports` for each peer host, merged with manual `ufw_cross_host_rules`.
7. **Blocks ports** in `ufw_blocked_ports` with explicit DENY rules (stronger than simply having no ALLOW rule).
8. **Enables UFW** and ensures it starts at boot, then **masks firewalld** on Rocky/AlmaLinux and openSUSE if it is installed. Two firewall managers stack (a packet must pass both), and firewalld's default zone allows only SSH on port 22, so firewalld starting after a reboot would block every other port UFW opened, including a non-default SSH port. Reverse with `systemctl unmask firewalld` only if you replace UFW.
9. **Enables logging** at `low` level — required by PSAD for port-scan detection.
10. **Applies egress allow rules** when `egress_filtering_enabled: true` (from `firewall_egress_allow` in `advanced.yml`).
11. **Deploys egress block alerting** — a syslog-ng drop-in and daily cron digest for unexpected outbound connections (egress filtering only).

## Security threats addressed

| Threat | Mitigation |
|---|---|
| Internet-exposed services that didn't intend to be | Default-deny inbound — services are unreachable unless explicitly opened |
| SSH brute-force and credential-stuffing | `ufw limit` drops connections exceeding 6/30s per source IP before fail2ban fires |
| Docker publishing ports that bypass UFW | `ufw_blocked_ports` uses explicit DENY rules; `docker_projects[].public_ports` is the source of truth for container internet exposure |
| Host acting as a network relay | Default-deny routed policy blocks all forwarded traffic |
| Port scanners building a target map | UFW logging at `low` feeds PSAD, which auto-blocks detected scanners |
| Compromised host exfiltrating data | Egress filtering (optional) limits outbound to a whitelisted destination set |

## Port rule sources

UFW rules are derived from four sources, merged at runtime:

| Source | Purpose |
|---|---|
| `ufw_allowed_ports` | Manual allow rules — internet-facing host services (the SSH port is **always skipped** here; see below) |
| `docker_projects[].public_ports` | Per-project internet-facing ports (HTTP, HTTPS) |
| `docker_projects[].peer_ports` | Per-project source-IP-restricted ports (replication, admin APIs) |
| `ufw_cross_host_rules` | Manual source-IP rules for services not auto-generated |

```mermaid
flowchart TD
    L["ssh_port: LIMIT rule<br/>(sole owner - rate-limited)"] --> INPUT
    W["ufw_allowed_ports<br/>(ssh_port always skipped)"] --> INPUT
    P["docker_projects public_ports"] --> INPUT
    X["peer_ports + ufw_cross_host_rules<br/>(source-IP restricted)"] --> INPUT
    D["ufw_blocked_ports: DENY"] --> INPUT
    INPUT["iptables INPUT (via UFW)"] --> POL["default: deny in / allow out / deny routed"]
    C["Docker published ports"] -. "DNAT bypasses INPUT/UFW" .-> FWD["FORWARD / DOCKER chain"]
```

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
| `docker_projects` | `features.yml` | Compose projects; `public_ports` and `peer_ports` drive UFW rules |
| `firewall_port_whitelist_enabled` | `advanced.yml` | Default `true`. Opens ports listed in `ufw_allowed_ports`. Disabling withholds public access but never widens it (fails closed) |
| `firewall_peer_restrictions_enabled` | `advanced.yml` | Default `true`. Applies cross-host rules from `docker_projects[].peer_ports` and `ufw_cross_host_rules`. Disabling removes peer access, not exposure |
| `firewall_port_blocking_enabled` | `advanced.yml` | Default `true`. Applies explicit DENY rules from `ufw_blocked_ports`. Disabling removes the safety net against Docker publishing a blocked port |
| `firewall_logging_enabled` | `advanced.yml` | Default `true`. Enables UFW logging at `low` level. Disabling removes PSAD/forensic visibility only — does not change what traffic is allowed |

## Egress filtering

With `egress_filtering_enabled: true` the outbound default changes from allow to deny. The role auto-injects rules for DNS, NTP, SMTP, package repositories, and configured service endpoints. **Populate `firewall_egress_allow` before enabling** — missing rules silently break package manager access, DNS resolution, and NTP synchronisation.

An egress block alert is written to `/var/log/ufw-egress-block.log` and emailed daily when unexpected outbound connections are dropped.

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

> **Ports in ufw_blocked_ports receive explicit DENY rules so Docker can never accidentally publish them.**
>
> Docker manipulates iptables directly to publish container ports, bypassing UFW's rules. A port in `ufw_blocked_ports` gets an explicit `DENY` rule in the UFW `before` chain — evaluated before Docker's NAT rules. This is the correct way to prevent Docker from accidentally opening a port you intend to keep closed, because Docker's iptables rules cannot override rules in the `ufw-before-forward` chain.
>
> Controlled by `firewall_port_blocking_enabled` (default `true`). Disabling it removes this safety net: a port listed in `ufw_blocked_ports` will no longer get an explicit DENY, so Docker (or a future role) could still publish it with nothing at the UFW level to stop it.

</details>

<details id="egress-filtering">
<summary><strong>Egress filtering</strong></summary>

> **Changes outbound default to deny-all and allows only whitelisted destinations, containing the blast radius of a compromised host.**
>
> With default-allow outbound, a compromised host can immediately call back to an attacker's command-and-control server, exfiltrate data to any destination, or scan the internal network. With `egress_filtering_enabled: true`, the playbook generates explicit allow rules for known-good destinations (DNS resolvers, NTP servers, package repositories, SMTP relay, and any enabled service's endpoints). A compromised host cannot initiate arbitrary outbound connections.

</details>

<details id="container-egress-restriction">
<summary><strong>Container egress restriction</strong></summary>

> **Limits what external destinations each Docker container can reach via dedicated iptables rules.**
>
> Docker containers run with outbound network access by default. The `egress_ports` field on each `docker_projects[]` entry generates rules in the `DOCKER-USER` iptables chain (evaluated before Docker's own NAT rules) that restrict what ports and protocols each project's containers can use. A web application container that only needs to reach a database and an SMTP relay should not be able to initiate connections to arbitrary internet addresses.

</details>

<details id="ufw-logging-enabled">
<summary><strong>UFW logging enabled</strong></summary>

> **Records blocked packets to the kernel log so port-scan detection can analyze them.**
>
> UFW logging writes a `[UFW BLOCK]` line to the kernel log for every dropped packet. By itself this is just visibility. In combination with PSAD (which reads these lines and scores them for scan patterns), it becomes active port-scan detection. Without UFW logging, PSAD has no data to work with. Logging is set to "low" (only blocked traffic, not allowed traffic) to avoid filling disks during normal operation.
>
> Controlled by `firewall_logging_enabled` (default `true`). Disabling it does not change what traffic is allowed or blocked — it only removes the log lines PSAD and incident response depend on for visibility into blocked traffic.
>
> [Read more 🡽](https://ubuntu.com/server/docs/security-firewall)

</details>
