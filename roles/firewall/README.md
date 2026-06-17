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
8. **Enables UFW** and ensures it starts at boot.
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
| `ufw_allowed_ports` | Manual allow rules — SSH and any internet-facing host services |
| `docker_projects[].public_ports` | Per-project internet-facing ports (HTTP, HTTPS) |
| `docker_projects[].peer_ports` | Per-project source-IP-restricted ports (replication, admin APIs) |
| `ufw_cross_host_rules` | Manual source-IP rules for services not auto-generated |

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
