# Role: monitoring_server

Runs the monitoring server: [Prometheus 🡽](https://prometheus.io/) collects the metrics that the [monitoring_exporter](../monitoring_exporter/README.md) role publishes on every host, evaluates alert rules and keeps a history; [Alertmanager 🡽](https://prometheus.io/docs/alerting/latest/alertmanager/) groups and routes the alerts; [Grafana 🡽](https://grafana.com/oss/grafana/) draws the graphs. The three run as hardened Docker containers on the host(s) in the `monitoring_server` inventory group. Alerts reach you the same way as every other alert of this playbook: by email through the [mail relay](../mail_relay/README.md) and as chat posts through the [webhook](../webhook/README.md) pipeline.

This is phase 2 of the monitoring design ([docs/design/monitoring-plan.md](../../docs/design/monitoring-plan.md)).

```mermaid
flowchart LR
    subgraph M["Monitoring server (inventory group monitoring_server)"]
        subgraph I["internal network (no route out)"]
            P[Prometheus] --> AM[Alertmanager]
            G[Grafana] --> P
            G --> AM
        end
        AM -->|"HTTP + token, internal gateway"| B["alert bridge<br/>(systemd socket, sandboxed)"]
        B -->|"mail job → host-alert"| MR[(alert email)]
        B -->|"logger -t monitoring-alert"| WH[syslog-ng → webhooks]
        P -->|scrape network| X0[node_exporter on this host]
    end
    P -->|"VPN: plain HTTP<br/>else TLS + basic auth"| X[node_exporter on each host]
    A[Admin browser] -->|SSH tunnel to 127.0.0.1| G
```

## When it runs

The role always runs and decides per host:

| Host | `monitoring_enabled` | Result |
|---|---|---|
| in `[monitoring_server]` | `true` | stack deployed and kept up to date |
| in `[monitoring_server]` | `false` | stack removed ([Removal](#removal)) |
| not in `[monitoring_server]` | any | stack removed if it was ever there; otherwise nothing happens |

The group can hold any host, also one that runs `docker_projects` (design decision M3). Several hosts in the group (e.g. a redundant pair) each run a full, independent stack.

## Prerequisites

- `container_mode: compose` on the monitoring server (the role fails with an explanation otherwise). The [docker](../docker/README.md) role must run on it first (it does in a full run).
- `vault_monitoring_grafana_admin_password` in `vault/secrets.yml` (16+ characters, `openssl rand -base64 32`).
- Without a VPN: `vault_monitoring_scrape_password` and the monitoring CA, both from the [monitoring_exporter](../monitoring_exporter/README.md) setup.
- A full playbook run against all hosts, so every exporter has written its scrape-target record ([Scraping](#scraping)).

## Security threats addressed

| Threat | Mitigation |
|---|---|
| A bug in Prometheus, Alertmanager or Grafana becomes control of the host | Each container runs as its own unprivileged host account, read-only root file system, `cap_drop: [ALL]`, `no-new-privileges`, memory/CPU/PID limits. **No container gets the Docker socket** (which would be root on the host) |
| A tampered image (a tag republished with different content, as happened to Trivy in March 2026) | Images are deployed as `<tag>@sha256:<digest>`, the digest coming from `ci/image-digests.lock`, which the CI digest watch checks and Trivy scans |
| Web interfaces reachable from the network | Grafana and Prometheus are published on `127.0.0.1` only; Alertmanager is not published at all. Admins use an SSH tunnel ([Access](#accessing-grafana-and-prometheus)) |
| Local users on the monitoring host reading every host's metrics, or **silencing alerts** before doing something noisy | Container addresses are reachable from any local account, so Prometheus and Alertmanager require a password on every request (generated on the host, root-only). Grafana requires the vault password; anonymous access and sign-up are off |
| A compromised container moving sideways or exfiltrating data | Prometheus, Alertmanager and Grafana talk over an `internal` Docker network with no route out. Only Prometheus has a second network to reach the exporters; with egress filtering on, the docker role lets only Prometheus' address reach the exporter port |
| Grafana phoning home or installing code | Usage reporting, update checks, news feed, external snapshots, plugin catalogue and plugin pre-install are all off; only the plugins bundled in the pinned image exist; its network has no NAT to the outside |
| A broken configuration silently stopping alerting | Every file is checked with `promtool` / `amtool` from the pinned image **before** it replaces the live one; the full configuration is checked again before any reload. The stack also alerts on its own failures ([Alert rules](#alert-rules)) |
| A fake or flooding alert source | The alert bridge listens on the internal network's gateway only, accepts only Alertmanager's address (systemd IP filter **and** a UFW rule) and only with a bearer token; requests are size- and time-limited, and its sandbox has no network and no write access outside its outbox |
| Alert mail sent anywhere else, or through a second mail path | The bridge never chooses addresses: From/To come from `host-alert`'s configuration. Mail takes the host's one alert path (`host-alert` → syslog → the alert mailer → Postfix null client), with no SMTP credentials in any container |
| A forgotten monitoring server | The [removal path](#removal) stops it, deletes configuration and secrets, and the prune step deletes its firewall rule |

## The containers

All three share the hardening listed above; every setting is commented in [templates/compose.yml.j2](templates/compose.yml.j2).

| Container | Image (pinned) | Runs as | Networks | Published | Data volume |
|---|---|---|---|---|---|
| `monitoring-prometheus` | `prom/prometheus` (distroless: no shell, no busybox) | `monitoring-prometheus` | internal `.2`, scrape `.2` | `127.0.0.1:9090` | `monitoring-server-prometheus-data` |
| `monitoring-alertmanager` | `prom/alertmanager` | `monitoring-alertmanager` | internal `.3` | — | `monitoring-server-alertmanager-data` |
| `monitoring-grafana` | `grafana/grafana` | `monitoring-grafana` | internal `.4`, ui | `127.0.0.1:3000` | `monitoring-server-grafana-data` |

- **Host accounts:** the role creates one system account per container (no login, no home) and runs the container as that UID. A process that escapes its container is an account that owns nothing on the host but its own volume, and each secret file is readable by exactly one container (file group).
- **Files:** `/opt/monitoring-server/` (root-owned): `compose.yml`, and one directory per component (`root:<account> 0750`) mounted **read-only**. Generated secrets live in `/opt/monitoring-server/secrets/` (root only).
- **Volumes** are created by the role (external to Compose), so `docker compose down` never deletes data.
- **Networks** (fixed subnets, [variables](#variables)): `internal` (`internal: true`, no route anywhere; the alert bridge listens on its gateway `.1`), `scrape` (Prometheus only: the way out to the exporters), `ui` (Grafana only — Docker cannot publish a port of a container that is only on an internal network; masquerading is off on it, so Grafana's outgoing packets keep a private source address no reply can return to: no usable way out, egress filter or not).
- **Health checks** for all three (Prometheus with `promtool check healthy`, the others with `wget`). The role waits until all three report healthy.
- **systemd:** `monitoring-server.service` runs `docker compose up -d` / `down`, like the docker role's per-project units, with `OnFailure=` mailing the alert address. There is no image auto-update timer: the images are pinned by digest, and an upgrade is a reviewed change ([Upgrading](#upgrading-the-images)).

**Why not a `docker_projects` entry:** the docker role's project machinery clones a git repository and runs its auto-update/rollback against moving tags. This stack is generated from templates by the playbook and pinned by digest, so the role owns its compose project with the same conventions (systemd unit, `OnFailure=` notification, loopback-only ports that need no UFW route rule, container egress through the docker role's `DOCKER-USER` block) instead.

### Image signatures

None of the three publishers signs its Docker Hub images with cosign (checked October 2026: no signature, attestation or SBOM attached), so the digest pin is the protection. If they start signing, add a `cosign-*` policy to their lines in `ci/image-digests.lock` (see [ci/README.md](../../ci/README.md#signed-images)).

### Upgrading the images

1. Change the tag in [vars/main.yml](vars/main.yml) and in the five CI configs' Trivy scan lists.
2. `ci/check-image-digests.sh update <image:tag>` — the script also scans `roles/*/vars/main.yml`, review `git diff ci/image-digests.lock`.
3. Commit all of them together and run the playbook. It pulls the new image, validates the configuration with it, and recreates only the changed container.

Without step 2 the role stops with "has no approved digest".

## Scraping

The target list comes from the records the monitoring_exporter role writes on the controller on every run (`<monitoring_pki_dir>/targets/<host>.json`), limited to hosts **still in the inventory** (a stale record is reported so you can delete it). A `--limit` run therefore keeps every host, and Tailscale addresses are remembered.

| Exporter mode | Prometheus scrapes | Security |
|---|---|---|
| `wireguard` / `tailscale` | `http://<VPN address>:9100` | the VPN encrypts and authenticates |
| `tls` | `https://<scrape address>:9100` | certificate must chain to the monitoring CA (mounted read-only; no public CA trusted) and name the address; basic auth with `monitoring_scrape_username` and the password from a container-readable file (`password_file`), never written into `prometheus.yml` |

Each host appears with `instance="<inventory hostname>"` and `job="node"`. Prometheus also scrapes itself and Alertmanager (jobs `prometheus`, `alertmanager`).

### Scraping the monitoring host itself

Prometheus runs in a container, so its connection to the exporter on its **own** host does not come from the host's inventory address (what every exporter allows) but from the container's address. Options considered:

| Option | Verdict |
|---|---|
| Host networking for Prometheus | Rejected: Prometheus would see every loopback-only service on the host (other projects' admin ports, the Grafana port) and could not join the internal network, so Alertmanager would need a published port |
| Allow Docker's whole bridge range on the exporter | Rejected: every container on the host (including `docker_projects`) could scrape it |
| **Allow exactly Prometheus' fixed address** on the scrape network | **Chosen** |

Prometheus has the fixed address `.2` in `monitoring_server_scrape_subnet`, and only Prometheus is on that network. On monitoring servers, the monitoring_exporter role adds exactly that address to the exporter's UFW rule and systemd `IPAddressAllow=`. Prometheus reaches the local exporter
- in TLS mode through the scrape network's gateway `.1` — always an address of this host, also behind cloud NAT where the public IP is on no interface — and verifies the certificate for the recorded scrape address (`tls_config.server_name`);
- in VPN mode through this host's own VPN address.
Both are local deliveries (UFW input rules), not forwarded traffic.

### Egress filtering

With `egress_filtering_enabled: true`, containers may open only the connections in the docker role's container allow-list ([docker README](../docker/README.md#container-traffic-and-ufw)). On an active monitoring server that list gets one extra rule: TCP to `monitoring_exporter_port` **from Prometheus' scrape address only**. No other container gains the port. The internal network has no route out at all, filter or not.

## Alert rules

[templates/rules/node.yml.j2](templates/rules/node.yml.j2) and [templates/rules/stack.yml.j2](templates/rules/stack.yml.j2). Thresholds are the `monitoring_alert_*` settings in `advanced.yml`; a critical alert inhibits the warning of the same alert for the same host/mount point/device.

| Alert | Fires when | Severity |
|---|---|---|
| `TargetDown` | a target (host exporter, Prometheus, Alertmanager) could not be scraped for 5 min | critical |
| `HostCpuHigh` | CPU busy share (10-min average) above `monitoring_alert_cpu_warn_pct` / `_crit_pct` for 10 min | warning / critical |
| `HostMemoryHigh` | memory used (MemAvailable-based) above `monitoring_alert_mem_*` | warning / critical |
| `HostDiskSpaceLow` | a real, writable file system above `monitoring_alert_disk_*` | warning / critical |
| `HostLoadHigh` | 15-min load per CPU above `monitoring_alert_load_*` | warning / critical |
| `SystemdUnitFailed` | any unit in the failed state for 5 min (also failing backup/scan/update timers) | warning |
| `SmartDeviceUnhealthy` / `SmartNvmeCriticalWarning` | a disk fails its own S.M.A.R.T. assessment / NVMe critical warning bits set | critical |
| `SmartSectorsFailing` | pending, uncorrectable or newly reallocated sectors | warning |
| `SmartDataStale` | no S.M.A.R.T. result for 3 h (the timer is hourly) | warning |
| `TextfileCollectorError` | a textfile metric file cannot be parsed | warning |
| `ExporterCertificateExpiring` | exporter TLS certificate expires in < 21 / < 7 days (the playbook renews at 30) | warning / critical |
| `PrometheusConfigReloadFailed`, `PrometheusRuleEvaluationFailing`, `PrometheusNotificationsFailing`, `PrometheusAlertmanagerMissing`, `AlertmanagerConfigReloadFailed`, `AlertmanagerNotificationsFailing` | the stack itself is not working | critical |
| `PrometheusTsdbProblems` | storage compaction/truncation/WAL errors | warning |

**Limitation:** if alert delivery itself is broken, the alerts about it cannot be delivered either. They remain visible in Grafana and Prometheus, and the bridge logs every failure (`journalctl -u 'monitoring-alert-*'`). A "dead man's switch" (an outside service that alerts when it stops hearing from you) is not part of this role.

Add your own rules by placing a `*.yml` file in `/opt/monitoring-server/prometheus/rules/` (readable by group `monitoring-prometheus`), checking it with the command in [Troubleshooting](#troubleshooting) and sending Prometheus `SIGHUP` (`docker kill --signal=HUP monitoring-prometheus`). Files the role does not know are left alone.

## Alert bridge

Design decision M4: the mail relay is a Postfix null client without an SMTP listener, so Alertmanager cannot hand it mail over SMTP — and giving Alertmanager its own SMTP credentials would create a second, unaudited mail path. Alertmanager posts each notification to the bridge instead.

| Unit | Role |
|---|---|
| `monitoring-alert-bridge.socket` | listens on the internal network's gateway (`<internal subnet>.1:monitoring_alert_bridge_port`, `FreeBind=` so it can start before Docker creates the bridge); `IPAddressAllow=` Alertmanager's address only; at most 8 parallel connections |
| `monitoring-alert-bridge@.service` | one short-lived process per request ([files/monitoring-alert-bridge.py](files/monitoring-alert-bridge.py), Python standard library only) |
| `monitoring-alert-mail.path` / `.service` | sends the queued mail jobs ([files/monitoring-alert-mail.py](files/monitoring-alert-mail.py)) |

For each notification the bridge
1. checks the request: `POST /alert`, `Authorization: Bearer <token>` (constant-time compare), `Content-Length` required, headers ≤ 16 KiB, body ≤ 256 KiB, everything within 10 s; JSON in Alertmanager's webhook shape;
2. writes **one syslog line per alert** with `logger -t monitoring-alert -p daemon.<severity>` — `critical` → `crit`, `warning` → `warning`, `info` → `info`, anything else → `warning`. A resolved alert keeps its alert's severity, so a webhook target that received the alert also receives its resolution. At most 10 alerts per notification get their own line; the rest are summed up in one. The webhook role's syslog-ng drop-in routes program `monitoring-alert` to every target whose `alert_level` admits that severity ([webhook README](../webhook/README.md));
3. queues **one mail job** (subject and body only); `monitoring-alert-mail.service` raises it with `host-alert` ([base](../base/README.md) role), which adds the sender, the security list and `alert_email_subject_prefix`; the bridge account is in the trusted alert senders. Subject example: `[SERVER] [FIRING:1] HostDiskSpaceLow on web01 (critical)`; `[RESOLVED] ...` when it is over.

Every field from the request is stripped of control characters and truncated before use, and external programs get their arguments as a list (never a shell) with `--` before the message.

**Why two services for mail:** the request handler faces the network, so it has the strictest sandbox — and that sandbox implies `NoNewPrivileges=`, which makes the kernel ignore the setgid bit of Postfix's `postdrop` (how `sendmail` queues mail). The mail service only reads the outbox, so it can run with file-system restrictions only. Both use one static system account (`monitoring-alert-bridge`) because they share the outbox; a `DynamicUser=` would imply `NoNewPrivileges=` too.

Measured `systemd-analyze security` exposure (Debian 13): **`monitoring-alert-bridge@.service` 0.2 SAFE** (private network namespace — the connection is passed in by systemd — `AF_UNIX` only, no capabilities, private users, read-only system, seccomp allow-list); `monitoring-alert-mail.service` 5.0 MEDIUM, by design (see above; no network, read-only system except Postfix's maildrop and its own outbox).

A mail job `host-alert` refuses is moved to `/var/lib/monitoring-alert-bridge/failed/` and reported as a `monitoring-alert` syslog line at `err` (so webhooks still hear about it). The bridge refuses new mail jobs once 1,000 are waiting.

Alertmanager timing (variables): `group_wait` before the first message of a group, `group_interval` before announcing additions, `repeat_interval` for still-firing alerts (critical ones use `monitoring_alertmanager_critical_repeat_interval`). Grouping is per alert name and host.

## Accessing Grafana and Prometheus

Both listen on `127.0.0.1` of the monitoring server only. Use an SSH tunnel (over the tailnet or WireGuard too, if you SSH that way):

```bash
ssh -L 3000:127.0.0.1:3000 -L 9090:127.0.0.1:9090 admin@monitor01
# Grafana:    http://localhost:3000   user monitoring_grafana_admin_user, password vault_monitoring_grafana_admin_password
# Prometheus: http://localhost:9090   user "monitoring", password: sudo cat /opt/monitoring-server/secrets/web_password
```

Grafana has the **Prometheus** data source, the **Alertmanager** data source (Alerting → Silences, choose "Alertmanager", to silence alerts during maintenance) and the dashboard **Monitoring server → Hosts overview**. Provisioned data sources and dashboards are read-only; save a copy to customise a dashboard. Changing the vault password and re-running the playbook changes Grafana's admin password (the role tests the vault password and resets it with `grafana cli` when it no longer works).

### Starter dashboard

[files/node-overview.json](files/node-overview.json), written for this role (not vendored): exporters up/down, firing alerts, uptime, CPU, memory, disk space, load per CPU, network, disk I/O, failed systemd units and S.M.A.R.T. health, with a host selector. For more detail, the community "Node Exporter Full" dashboard ([grafana.com 1860 🡽](https://grafana.com/grafana/dashboards/1860-node-exporter-full/)) can be imported in the UI as JSON (Dashboards → New → Import → upload), since plugin and dashboard downloads from Grafana are disabled.

## Retention and disk sizing

Design decision M5: local storage only, limited by `monitoring_prometheus_retention_time` (default `30d`) and `monitoring_prometheus_retention_size` (default `10GB`) — whichever is reached first deletes the oldest data.

Rough sizing: node_exporter produces about 1,000–1,500 series per host (more with many disks, interfaces or units). At the default 30 s interval Prometheus stores ~1–2 bytes per sample, i.e. **5–10 MB per host per day**: 10 hosts × 30 days ≈ 2–3 GB. Halving the interval doubles it. Keep `retention_size` well below the free space of the disk that holds `/var/lib/docker` (the "disk full" alert covers the monitoring server too), and size Prometheus' memory limit at roughly 3–5 KB per active series (1 GB default covers 50+ hosts).

## Removal

When `monitoring_enabled` is `false` or the host is no longer in `[monitoring_server]`, the role stops `monitoring-server.service` (`docker compose down`: containers and networks), removes its units, `/opt/monitoring-server` (configuration and generated secrets), the alert bridge (units, scripts, settings, outbox) and the four system accounts. The bridge's UFW rule is no longer recorded, so the prune step deletes it on the same full run.

**Kept:** the three data volumes (metrics history, Grafana's database with any users and saved dashboards, Alertmanager's silences), so re-enabling continues where it left off — and the pulled images (`docker image prune -a` frees the space). Set `monitoring_server_purge_data: true` and run the playbook again to delete the volumes as well (irreversible).

## Variables

| Variable | File | Default | Description |
|---|---|---|---|
| `monitoring_enabled` | `features.yml` | `false` | Turns monitoring on (exporters everywhere, this stack on `[monitoring_server]` hosts) |
| `vault_monitoring_grafana_admin_password` | `vault/secrets.yml` | — | Grafana admin password (16+ characters) |
| `monitoring_grafana_admin_user` | `advanced.yml` | `admin` | Grafana admin user name |
| `monitoring_prometheus_scrape_interval` | `advanced.yml` | `30s` | Scrape and rule evaluation interval |
| `monitoring_prometheus_retention_time` / `_size` | `advanced.yml` | `30d` / `10GB` | Retention limits ([Retention](#retention-and-disk-sizing)) |
| `monitoring_grafana_port` / `monitoring_prometheus_port` | `advanced.yml` | `3000` / `9090` | Ports on `127.0.0.1` |
| `monitoring_alertmanager_group_wait` / `_group_interval` / `_repeat_interval` / `_critical_repeat_interval` | `advanced.yml` | `30s` / `5m` / `12h` / `4h` | Notification timing |
| `monitoring_{prometheus,alertmanager,grafana}_memory_limit` / `_cpu_limit` | `advanced.yml` | `1g`/`1.0`, `128m`/`0.25`, `512m`/`0.5` | Container limits |
| `monitoring_server_internal_subnet` / `_scrape_subnet` | `advanced.yml` | `172.31.250.0/24` / `172.31.251.0/24` | Fixed Docker subnets; change only on a clash |
| `monitoring_alert_bridge_port` | `advanced.yml` | `9095` | Alert bridge port on the internal gateway |
| `monitoring_server_purge_data` | `advanced.yml` | `false` | Delete the data volumes on removal |
| `monitoring_alert_*` | `advanced.yml` | | Alert thresholds ([Alert rules](#alert-rules)) |

Exporter settings (`monitoring_exporter_port`, `monitoring_scrape_username`, `monitoring_pki_dir`, ...) are in the [monitoring_exporter README](../monitoring_exporter/README.md#variables). Image tags, paths and account names are internal constants in [vars/main.yml](vars/main.yml).

## Troubleshooting

```bash
sudo systemctl status monitoring-server monitoring-alert-bridge.socket monitoring-alert-mail.path
sudo docker ps --filter name=monitoring-            # all three "(healthy)"
sudo docker logs monitoring-prometheus              # also -alertmanager, -grafana
sudo journalctl -u 'monitoring-alert-*'             # bridge refusals, mail errors
sudo journalctl -t monitoring-alert                 # the alert lines the webhooks get
# Check a rule file with the pinned promtool:
sudo docker run --rm --network=none -v /opt/monitoring-server/prometheus:/etc/prometheus:ro \
  --entrypoint /bin/promtool "$(sudo docker inspect -f '{{.Config.Image}}' monitoring-prometheus)" \
  check config /etc/prometheus/prometheus.yml
```

A target that is down: compare its row on the Prometheus Targets page with the exporter's [Transport](../monitoring_exporter/README.md#transport) section (UFW rule, VPN address, certificate).

## Testing

[molecule/monitoring_server/](../../molecule/monitoring_server/) runs a Debian 13 monitoring server (Docker in Docker, egress filtering on, logging + webhook roles with a local sink) and a Rocky Linux 10 host with the exporter in TLS mode, and checks: three healthy containers, non-root, read-only root, no capabilities, `no-new-privileges`, no Docker socket, ports on `127.0.0.1` only and unreachable from the other host; both hosts **up** in Prometheus (self-scrape and remote TLS with basic auth); `promtool`/`amtool` checks; Grafana only with the vault password (anonymous and wrong password refused), data sources healthy, dashboard present; Prometheus requires its password; the bridge refuses other sources and requests without the token; a real failed unit on the Rocky host raises an alert that arrives as an email and as webhook posts (with `alert_level` respected), followed by its resolution; the bridge's sandbox score; idempotence; and the removal path (stack, units, accounts and firewall rule gone, volumes kept). See [molecule/README.md](../../molecule/README.md#moleculemonitoring_server--prometheus-alertmanager-grafana-and-the-alert-bridge).

Not covered: a real WireGuard/Tailscale tunnel, a real mail relay (the mail is captured), openSUSE/SELinux labels (`:z` mounts) on the monitoring server.
