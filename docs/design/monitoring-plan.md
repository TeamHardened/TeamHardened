# Plan: optional monitoring role

**Status:** implemented (2026-10-11) — Phase 1 [monitoring_exporter](../../roles/monitoring_exporter/README.md), Phase 2 [monitoring_server](../../roles/monitoring_server/README.md), Phase 3 docs. Decisions are recorded in section 3; the role READMEs describe what was built.

## 1. Why

`group_vars` define 16 `monitoring_*` variables and the vault example has `vault_netdata_claim_token`, and docs/monitoring-server/ told operators to run `--tags monitoring` — but **no monitoring role exists**. The server-side example (Prometheus 3.4 + Grafana 12, both bound to `127.0.0.1`) assumes a Netdata agent on each host that nothing installs.

Direction: implement monitoring **optionally**, with the server side running **on a managing host as secured Docker containers**.

## 2. Shape

```mermaid
flowchart LR
    subgraph M["Managing host (inventory group: monitoring_server)"]
        P[Prometheus] --> AM[Alertmanager]
        G[Grafana<br/>127.0.0.1 only] --> P
        AM -->|webhook, internal network| B[alert bridge<br/>host service, sandboxed]
        B -->|sendmail -t| MR[(mail_relay<br/>Postfix null client)]
        B -->|logger → syslog-ng| WH[webhook pipeline<br/>alert_level + digests]
    end
    subgraph H["Each managed host (monitoring_enabled)"]
        X[node_exporter<br/>systemd + textfile collectors]
    end
    P -->|"VPN (Tailscale/WireGuard) when enabled<br/>else TLS + basic auth"| X
    A[Admin browser] -->|SSH tunnel / tailnet| G
```

- **Managed hosts** run Prometheus `node_exporter`, reachable **only** from the monitoring host.
- **Managing host** runs Prometheus, Alertmanager and Grafana as hardened containers through the docker role's compose machinery, so it inherits pinned images, the digest watch, ufw-docker route rules and auto-update/rollback.
- **Alerts** (CPU, memory, disk, load, failed systemd units, S.M.A.R.T. health, scrape target down) go out through the existing mail relay and webhook pipeline — no new outbound mail path and no SMTP listener.

Container hardening for the server stack (all three): pinned image tags tracked by the digest watch, `read_only: true` root filesystem with named volumes for data only, `cap_drop: [ALL]`, `no-new-privileges`, non-root user, memory/CPU limits, `127.0.0.1` port bindings (Grafana reached by SSH tunnel or the tailnet), an internal-only network between Prometheus, Alertmanager and the alert bridge, Grafana admin password from vault, anonymous access and sign-up disabled. **None of them gets the Docker socket.**

## 3. Decisions

**M1 — Exporter: Prometheus `node_exporter`** (replaces Netdata).
- Packaged on all four targets (Debian/Ubuntu `prometheus-node-exporter`, EPEL 10, Leap); runs under the same DynamicUser sandbox pattern as cloudflared.
- Collectors: defaults plus **`systemd`** (unit state, for "failed unit" alerts) and **`textfile`** (for **S.M.A.R.T.** health written by a small root timer using `smartctl`, gated on `monitoring_smart_enabled`; skipped on hosts without SMART-capable disks, e.g. most VMs).
- Netdata-specific variables are retired (`monitoring_cloud_enabled`, `vault_netdata_claim_token`, `monitoring_retention_seconds`); alert thresholds (`monitoring_alert_*`) become Prometheus alert rules.

**M2 — Transport: VPN when enabled, otherwise TLS + basic auth.**
- **Tailscale or WireGuard enabled:** node_exporter binds to the host's VPN address; Prometheus scrapes over the VPN (encrypted and peer-authenticated by the VPN).
- **No VPN enabled:** node_exporter serves **TLS + basic auth** via its `web.config` (per-host certificate signed by a small CA the role generates; scrape credentials in vault), on the host's address.
- **Either way, UFW allows the exporter port only from the monitoring host** — its VPN IP when a VPN is enabled, otherwise its single inventory address. Never from anywhere else.

**M3 — Managing host: any host in the `monitoring_server` inventory group.** It need not be dedicated and may also run `docker_projects`. It is provisioned and hardened by this same playbook like every other host.

**M4 — Alerting: Alertmanager → mail relay + webhooks.**
The mail relay is a Postfix null client with no SMTP listener (by design), so Alertmanager cannot hand it mail over SMTP. Alertmanager instead posts to an **alert bridge**: a small, sandboxed host service (socket-activated, reachable only from the stack's internal network) that turns each notification into:
- an email via `/usr/sbin/sendmail -t -i` (the project's single mail path), and
- a syslog line via `logger`, which the existing syslog-ng webhook routing delivers — so monitoring alerts get the same per-target `alert_level` filtering and burst digesting as every other alert.

**M5 — Retention: local Prometheus storage, sized by variables** (time and size limits, e.g. `monitoring_prometheus_retention_time` / `monitoring_prometheus_retention_size`). Long-term storage may be added later and is out of scope now.

## 4. Phases

1. **Exporter role** (`monitoring_exporter`) on managed hosts: install node_exporter, sandboxed unit, systemd + textfile collectors, S.M.A.R.T. textfile timer, transport per M2 (VPN binding, or TLS + basic auth with role-generated CA), UFW rule restricted to the monitoring host, removal path, molecule scenario.
2. **Server role** (`monitoring_server`) on hosts in the `monitoring_server` group: hardened compose stack (Prometheus, Alertmanager, Grafana), the alert bridge, scrape targets generated from the inventory (VPN or TLS per host), alert rules from the threshold variables, starter dashboard, retention per M5, molecule scenario (Docker-in-Docker, like `molecule/docker`).
3. **Docs:** fold `docs/monitoring-server/README.md` into the role READMEs; retire unused variables; update the top-level README.
