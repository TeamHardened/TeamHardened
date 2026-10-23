# Honeypots — Cowrie and OpenCanary as projects

A honeypot is a service nobody legitimate uses, so everyone who connects to it is probing. This directory holds two, ready to run as [projects](../../roles/projects/README.md) of this playbook:

- **[Cowrie](cowrie/)**, an SSH honeypot, **on the internet**: it accepts logins with guessed passwords and records what attackers type. Its visitors get banned from the real services (CrowdSec), and a daily digest shows what came in.
- **[OpenCanary](opencanary/)**, a **tripwire on your VPN or LAN**: a few services an intruder's port scan looks for (FTP, a web login page, MySQL, Redis, RDP). Nothing legitimate ever connects, so every touch raises an alert at once.

Why they are built the way they are: [docs/design/honeypot-plan.md](../design/honeypot-plan.md).

---

## Before you run one

- **It invites attackers to this host on purpose.** Each runs as its own unprivileged account, read-only, with every capability dropped, and **may send nothing at all**, DNS included, so a compromised honeypot cannot call out or attack anyone. A host of its own is still safer: the playbook warns on every run while one shares a host with other projects (`exposed_to_attackers`).
- **Check your hosting provider's terms.** Some forbid honeypots, or treat the traffic they attract as abuse.
- **Session logs hold what attackers type**, which can include credentials stolen elsewhere. Cowrie deletes them after 30 days (`RETENTION_DAYS` in its Compose file); only root can read them meanwhile.
- **Move the real SSH first** (Cowrie only): it takes public port 22. Run `change-ssh-port.yml`, then set `ssh_port` to the new port. The playbook refuses any project on the SSH port, since it would take SSH away from you.

## Setup

1. **Put a honeypot's directory in a git repository of your own** (the projects role clones each project from git): `cowrie/` or `opencanary/`, as they are here, then change the disguise (Cowrie's host name and SSH banner, OpenCanary's `device.node_id`): the defaults are on every fingerprinting list.
2. **Add its entry to `projects`** (`group_vars/all/features.yml`), with the Compose file for your engine: `docker-compose.podman.yml` on Podman (the default), `docker-compose.yml` on rootless Docker. The Podman file adds `pasta` networking: without it a container sees Podman's gateway address instead of the attacker's, and bans and alerts would be useless.
3. **Run the playbook.** With `crowdsec_enabled`, CrowdSec bans from the honeypots' events.

```yaml
projects:
  # Cowrie: public SSH on 22 (redirected to 8022, the container's 2222).
  - name: cowrie
    repo: "https://git.example.com/you/cowrie.git"
    compose_file: docker-compose.podman.yml    # docker-compose.yml on rootless Docker
    exposed_to_attackers: true
    egress_ports: []          # nothing out...
    egress_dns: false         # ...not even DNS
    public_ports:
      - { port: 22, proto: tcp, comment: "Cowrie honeypot SSH" }
    crowdsec: cowrie          # its visitors banned (crowdsec_enabled)
    log_alerts: { mode: digest, source_field: src_ip }   # one summary a day

  # OpenCanary: a tripwire on the VPN only (interfaces), alerting at once.
  - name: opencanary
    repo: "https://git.example.com/you/opencanary.git"
    compose_file: docker-compose.podman.yml
    exposed_to_attackers: true
    egress_ports: []
    egress_dns: false
    public_ports:
      - { port: 21, proto: tcp, interfaces: [wg0, tailscale0], comment: "OpenCanary FTP" }
      - { port: 80, proto: tcp, interfaces: [wg0, tailscale0], comment: "OpenCanary HTTP" }
      - { port: 3306, proto: tcp, interfaces: [wg0, tailscale0], comment: "OpenCanary MySQL" }
      - { port: 6379, proto: tcp, interfaces: [wg0, tailscale0], comment: "OpenCanary Redis" }
      - { port: 3389, proto: tcp, interfaces: [wg0, tailscale0], comment: "OpenCanary RDP" }
    crowdsec: opencanary
    log_alerts: { mode: immediate, source_field: src_host }
```

`interfaces` names the interfaces the ports are opened on: your VPN (`wg0`, `tailscale0`) or a LAN interface. Without it, OpenCanary is on the internet, where it mostly records the internet's constant scanning; that is possible, but noisy. On a host that runs the WAF, leave OpenCanary's HTTP service off: the WAF holds ports 80 and 8080.

## What each setting does

| Setting | Effect |
|---|---|
| `exposed_to_attackers: true` | A warning on every run while the honeypot shares this host with other projects. |
| `egress_ports: []`, `egress_dns: false` | The account may open no connection at all, DNS included. A compromised honeypot cannot fetch tools or reach anyone. |
| `public_ports` with `interfaces` | The ports are redirected and accepted on those interfaces only; from anywhere else they are dropped. |
| `crowdsec: cowrie` / `opencanary` | CrowdSec reads the account's journal lines (matched on its UID, so no other account can fake them) and bans an address on its first event. Private addresses, a VPN intruder's included, are never banned: the log alert is what tells you. |
| `log_alerts` | `immediate`: an alert per new address, at most once a day each, within a minute. `digest`: one summary a day of every address and its events. |

Inside the Compose files, every setting that matters has a comment: why **Cowrie's port forwarding stays off** (it would relay the attacker's connections from your address), why **its downloads cannot be switched off** (only the account's empty outbound rules stop them), why **Telnet stays off** (mostly IoT botnets, far noisier and less instructive than SSH), and how OpenCanary differs from upstream's own Compose file.

## What it costs

About 90 MB of memory for Cowrie (with its account's networking) and 60 MB for OpenCanary on Podman, plus a rootless Docker daemon per project on Docker ([REQUIREMENTS.md](../../REQUIREMENTS.md#what-each-project-costs)). OpenCanary's image is about 1.2 GB, stored twice (the pull account's copy and the project's).

## Check it yourself

1. **What came in:** `sudo project-logs cowrie -n 20` (or `opencanary`): one JSON event per line, with the source address (`src_ip`, `src_host`).
2. **The account sends nothing:** `sudo iptables -S ufw-projects-uid-$(id -u ct-cowrie)` ends in a `REJECT`, with no DNS rule before it.
3. **Who got banned:** `sudo cscli decisions list` shows `host/honeypot-touch` decisions.
4. **The tripwire is closed to the internet:** from outside, OpenCanary's ports do not answer; from the VPN they do.

## Turning one off

Remove its entry from `projects` and run the playbook: its account goes with its home (session logs included), its firewall rules, and its CrowdSec source and alerts.
