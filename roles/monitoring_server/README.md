# Role: monitoring_server

![Layer: detection](../../docs/diagrams/layer-detection.svg)

## In one sentence

The monitoring server collects every host's metrics, keeps their history, and emails and posts an alert when a disk fills, a service fails or a host stops answering: Prometheus collects and decides, Alertmanager groups and routes, Grafana draws.

**Assumes:** [monitoring_exporter](../monitoring_exporter/README.md) on every host, and [docker](../docker/README.md) on this one. **Builds on:** the base role's `host-alert`, [logging](../logging/README.md) and [webhook](../webhook/README.md), through which its alerts leave. Runs on the hosts in the `[monitoring_server]` inventory group when `monitoring_enabled` is on.

## Concepts

### Collect, decide, tell

<details>
<summary>The monitoring stack and its exits</summary>

On the monitoring server, Prometheus, Alertmanager and Grafana run on an internal network with no route out. Each container runs as its own host account, read-only, with no capabilities and no Docker socket, from an image pinned by digest. Prometheus alone also has a scrape network, through which it reaches node_exporter on each host, over the VPN or over HTTPS with a password and the monitoring CA. Alertmanager hands alerts to the alert bridge, a sandboxed host service that accepts only Alertmanager with its token and raises them through host-alert and syslog, the host’s one alert path to email and chat. Admins reach Grafana and Prometheus on 127.0.0.1 through an SSH tunnel, with passwords.

</details>

![The monitoring stack and its exits](diagrams/stack.svg)

**Prometheus** scrapes each host's exporter every 30 seconds, stores the numbers, and evaluates **alert rules** ("disk more than 90 % full for 10 minutes"). A firing rule goes to **Alertmanager**, which groups related alerts and repeats them at a sensible pace. **Grafana** draws the history for a person to look at. None of them sends email itself: alerts leave through the same path as every other alert on the server.

### A target worth protecting

This server knows the scrape password of every host and holds a map of the whole fleet, and anyone who can reach Alertmanager can **silence alerts** before doing something noisy. So its web interfaces listen on `127.0.0.1` only and require passwords, its containers run as separate unprivileged accounts with no way to control Docker, and they talk over a network with no route to the internet. Only Prometheus has a way out, to the exporters.

### Alerts through one door

Alertmanager hands each notification to the **alert bridge**, a small sandboxed service on the host, which raises it with `host-alert` (email, and the saved report) and logs it for the webhook role (chat). The server gets no second mail path, no SMTP listener and no mail credentials.

## How this project hardens it

### Security threats addressed

| Threat | Mitigation in the code |
|---|---|
| A bug in Prometheus, Alertmanager or Grafana taking the host | [each container its own account, read-only, no capabilities, no Docker socket](templates/compose.yml.j2#L6 "§doc mon.hardening"); [one host account per container](tasks/config.yml#L17 "§doc mon.accounts") |
| A tampered image | images pinned by digest from `ci/image-digests.lock` ([the containers](#the-containers)) |
| Web interfaces reachable from the network, or alerts silenced by a local user | `127.0.0.1` only, and [passwords on every request](tasks/config.yml#L115 "§doc mon.secrets") |
| A compromised container moving sideways or exfiltrating | [an internal network with no route out](templates/compose.yml.j2#L228 "§doc mon.networks"); [Grafana calls nothing home](templates/compose.yml.j2#L161 "§doc mon.grafana") |
| A broken configuration silently stopping alerting | [every file checked before it is used](tasks/config.yml#L272 "§doc mon.validated"); [rules that watch the stack itself](templates/rules/stack.yml.j2#L15 "§doc mon.rules-stack") |
| A fake or flooding alert source | [the bridge listens for Alertmanager only](templates/monitoring-alert-bridge.socket.j2#L24 "§doc mon.bridge-socket"), [with a token, in a sandbox](templates/monitoring-alert-bridge@.service.j2#L18 "§doc mon.bridge-sandbox"), [and a firewall rule](tasks/firewall.yml#L27 "§doc mon.firewall") |
| Alert mail sent anywhere else | [every alert to the bridge](templates/alertmanager.yml.j2#L19 "§doc mon.routing"), which [raises it with host-alert](tasks/bridge.yml#L25 "§doc mon.bridge") |
| A forgotten monitoring server | [the stack removed](tasks/main.yml#L74 "§doc mon.disable") when the host leaves the group |

### Security measures in detail

<details id="the-containers">
<summary><strong>The containers</strong></summary>

> **Three containers, each as its own unprivileged host account, read-only, with no capabilities, no new privileges, resource limits and no Docker socket.**
>
> | Container | Image | Networks | Published |
> |---|---|---|---|
> | `monitoring-prometheus` | `prom/prometheus` (distroless) | internal, scrape | `127.0.0.1:9090` |
> | `monitoring-alertmanager` | `prom/alertmanager` | internal | — |
> | `monitoring-grafana` | `grafana/grafana` | internal, ui | `127.0.0.1:3000` |
>
> Images are `<tag>@sha256:<digest>` from `ci/image-digests.lock`, which CI watches and Trivy scans; none of the publishers signs its images, so the digest is the protection. A process that escapes its container is an account that owns nothing but its own volume. Configuration in `/opt/monitoring-server/` is root-owned and mounted read-only; the data volumes are created outside Compose, so `docker compose down` never deletes data.
>
> **In the code:** [the hardening](templates/compose.yml.j2#L6 "§doc mon.hardening"), [the accounts](tasks/config.yml#L17 "§doc mon.accounts"), [the stack's unit](tasks/stack.yml#L9 "§doc mon.stack").

</details>

<details id="networks">
<summary><strong>No route out</strong></summary>

> **The three talk over an `internal` network with no route anywhere; only Prometheus also has the `scrape` network, to reach the exporters.**
>
> Grafana has a `ui` network only so its port can be published on loopback. Grafana's usage reporting, update checks, news feed, external snapshots and plugin installation are all off; only the plugins in the pinned image exist. With egress filtering, the docker role's container allow-list lets Prometheus reach the exporter port and nothing else.
>
> **In the code:** [the networks](templates/compose.yml.j2#L228 "§doc mon.networks"), [Grafana](templates/compose.yml.j2#L161 "§doc mon.grafana").

</details>

<details id="scraping">
<summary><strong>Scraping the hosts</strong></summary>

> **The targets come from the records each exporter writes on the controller, limited to hosts still in the inventory.**
>
> A `--limit` run therefore keeps every host, and Tailscale addresses (known only from facts) are remembered. VPN targets are scraped over plain HTTP inside the tunnel; TLS targets with the monitoring CA (no public CA trusted) and the scrape password. Every host appears as `instance="<inventory name>"`.
>
> **In the code:** [the targets](tasks/targets.yml#L42 "§doc mon.targets").

</details>

<details id="scraping-the-monitoring-host-itself">
<summary><strong>Scraping the monitoring host itself</strong></summary>

> **Prometheus has a fixed address on the scrape network, and only that address is added to this host's exporter.**
>
> Its connection to the exporter on its own host does not come from the host's address. Host networking for Prometheus was rejected (it would see every loopback-only service), and so was allowing Docker's whole bridge range (every container could scrape). The exporter role allows exactly Prometheus' address; Prometheus reaches it through the scrape network's gateway in TLS mode, or the host's VPN address.

</details>

<details id="alert-rules">
<summary><strong>Alert rules</strong></summary>

> **Rules for the hosts, and rules for the stack itself.**
>
> | Alert | Fires when | Severity |
> |---|---|---|
> | `TargetDown` | a target unreachable for 5 minutes | critical |
> | `HostCpuHigh`, `HostMemoryHigh`, `HostDiskSpaceLow`, `HostLoadHigh` | above `monitoring_alert_*` thresholds | warning / critical |
> | `SystemdUnitFailed` | a unit failed for 5 minutes (also backup, scan and update timers) | warning |
> | `SmartDeviceUnhealthy`, `SmartNvmeCriticalWarning` / `SmartSectorsFailing`, `SmartDataStale` | a disk failing / wearing, or no S.M.A.R.T. data for 3 h | critical / warning |
> | `ExporterCertificateExpiring` | an exporter certificate within 21 or 7 days of expiry | warning / critical |
> | `Prometheus…`, `Alertmanager…` | the stack itself not working (reloads, rule evaluation, notifications) | critical |
>
> A critical alert hides the warning of the same alert. If alert delivery itself is broken, the alerts about it cannot be delivered either: they remain in Grafana and Prometheus, and the bridge logs every failure. Add rules as `*.yml` files in `/opt/monitoring-server/prometheus/rules/`.
>
> **Configurable:** `monitoring_alert_*`. **In the code:** [host rules](templates/rules/node.yml.j2#L20 "§doc mon.rules-node"), [stack rules](templates/rules/stack.yml.j2#L15 "§doc mon.rules-stack").

</details>

<details id="alert-bridge">
<summary><strong>The alert bridge</strong></summary>

> **A socket-activated host service turns each Alertmanager notification into a `host-alert` email and syslog lines for chat.**
>
> It listens on the internal network's gateway and accepts only Alertmanager's address (systemd's IP filter and a UFW rule) with a bearer token; requests are limited in size and time. It writes one `monitoring-alert` syslog line per alert, at the alert's severity, for the webhook role, and queues one mail job that a second service raises with `host-alert` (sender and recipients come from `host-alert`, never from the request). The request handler runs with no network of its own and no capabilities (`systemd-analyze` 0.2, "SAFE"); mail is a separate service because Postfix's `postdrop` needs what that sandbox forbids.
>
> **In the code:** [the bridge](tasks/bridge.yml#L25 "§doc mon.bridge"), [the socket](templates/monitoring-alert-bridge.socket.j2#L24 "§doc mon.bridge-socket"), [the sandbox](templates/monitoring-alert-bridge@.service.j2#L18 "§doc mon.bridge-sandbox"), [the firewall rule](tasks/firewall.yml#L27 "§doc mon.firewall"), [Alertmanager's routing](templates/alertmanager.yml.j2#L19 "§doc mon.routing").

</details>

<details id="validated-configuration">
<summary><strong>Every configuration checked before it is used</strong></summary>

> **Each file is checked with `promtool` or `amtool` from the same pinned image before it replaces the live one, and the whole configuration again before a reload.**
>
> A broken rule file therefore never stops alerting. The role waits until all three containers report healthy, and checks that Grafana accepts the admin password from the vault.
>
> **In the code:** [the checks](tasks/config.yml#L272 "§doc mon.validated"), [the stack](tasks/stack.yml#L9 "§doc mon.stack"), [the prerequisites](tasks/validate.yml#L10 "§doc mon.validate").

</details>

<details id="removal">
<summary><strong>Removal keeps the data</strong></summary>

> **When monitoring is off or the host leaves `[monitoring_server]`, the stack, its units, configuration, secrets and accounts are removed; the data volumes are kept.**
>
> Metrics history, Grafana's database and Alertmanager's silences survive, so re-enabling continues where it left off. `monitoring_server_data_purge_enabled: true` deletes them too, irreversibly.
>
> **In the code:** [the removal](tasks/main.yml#L74 "§doc mon.disable").

</details>

## On your runtime

The stack needs Docker: the monitoring server gets a root Docker daemon for it whichever engine its `container_platform` (`podman` or `docker`) picks for its projects, so the other hosts, and its own projects, can run on Podman.

## Check it yourself

On the monitoring server:

1. **The stack is healthy:**

   ```bash
   systemctl is-active monitoring-server monitoring-alert-bridge.socket monitoring-alert-mail.path
   sudo docker ps --filter name=monitoring- --format '{{.Names}} {{.Status}}'
   ```

   `active` three times, and all three containers `(healthy)`.

2. **Only loopback, only with a password:**

   ```bash
   sudo ss -ltn | grep -E ':(3000|9090|9093) '
   curl -s -o /dev/null -w '%{http_code}\n' http://127.0.0.1:9090/api/v1/targets
   ```

   `127.0.0.1:3000` and `127.0.0.1:9090` only, and `401`.

3. **Every host is scraped:**

   ```bash
   curl -s -u "monitoring:$(sudo cat /opt/monitoring-server/secrets/web_password)" \
     http://127.0.0.1:9090/api/v1/targets | python3 -c 'import json,sys
   for t in json.load(sys.stdin)["data"]["activeTargets"]: print(t["labels"]["instance"], t["health"])'
   ```

   Every host with `up`.

4. **Alerts that went out:**

   ```bash
   sudo journalctl -t monitoring-alert --since today --no-pager
   ```

## Running it

### Enabling

1. Put the host in `[monitoring_server]` and set [`monitoring_enabled: true`](../common/defaults/main/monitoring.yml#L6 "§doc mon.enable-setting").
2. Add `vault_monitoring_grafana_admin_password` (16+ characters) to `secrets.yml`, and without a VPN the exporter's scrape password.
3. Run the full playbook against all hosts, so every exporter has recorded its target.

### Accessing Grafana and Prometheus

Both listen on the server's loopback; use an SSH tunnel:

```bash
ssh -L 3000:127.0.0.1:3000 -L 9090:127.0.0.1:9090 admin@monitor01
# Grafana:    http://localhost:3000  (monitoring_grafana_admin_user, vault_monitoring_grafana_admin_password)
# Prometheus: http://localhost:9090  (user "monitoring", password in /opt/monitoring-server/secrets/web_password)
```

Grafana has the Prometheus and Alertmanager data sources (silence alerts during maintenance under Alerting → Silences) and a **Hosts overview** dashboard.

### Retention and disk sizing

History is kept for `monitoring_prometheus_retention_time` (30 days) or up to `monitoring_prometheus_retention_size` (10 GB), whichever comes first: about 5–10 MB per host per day at the default interval.

### Upgrading the images

Change the tag in [vars/main.yml](vars/main.yml) and in CI's Trivy scan lists, run `ci/check-image-digests.sh update <image:tag>`, review the lock file and commit them together. Without the new digest the role stops with "has no approved digest".

## Where it lives in the code

- **Settings you change:** [on or off](../common/defaults/main/monitoring.yml#L6 "§doc mon.enable-setting"); [retention, limits, ports, timing](defaults/main.yml#L10 "§doc mon.settings") and [the alert thresholds](../monitoring_exporter/defaults/main.yml#L10 "§doc mexp.settings"); `vault_monitoring_grafana_admin_password` (`secrets.yml`).
- **The tasks:** [what the role sets up](tasks/main.yml#L2 "§doc mon.overview") · [prerequisites](tasks/validate.yml#L10 "§doc mon.validate") · [targets](tasks/targets.yml#L42 "§doc mon.targets") · [accounts](tasks/config.yml#L17 "§doc mon.accounts") · [secrets](tasks/config.yml#L115 "§doc mon.secrets") · [checked configuration](tasks/config.yml#L272 "§doc mon.validated") · [the bridge](tasks/bridge.yml#L25 "§doc mon.bridge") · [its firewall rule](tasks/firewall.yml#L27 "§doc mon.firewall") · [the stack](tasks/stack.yml#L9 "§doc mon.stack") · [removal](tasks/main.yml#L74 "§doc mon.disable")
- **Templates:** [container hardening](templates/compose.yml.j2#L6 "§doc mon.hardening") · [Grafana](templates/compose.yml.j2#L161 "§doc mon.grafana") · [networks](templates/compose.yml.j2#L228 "§doc mon.networks") · [Alertmanager's routing](templates/alertmanager.yml.j2#L19 "§doc mon.routing") · [host rules](templates/rules/node.yml.j2#L20 "§doc mon.rules-node") · [stack rules](templates/rules/stack.yml.j2#L15 "§doc mon.rules-stack") · [the bridge socket](templates/monitoring-alert-bridge.socket.j2#L24 "§doc mon.bridge-socket") · [its sandbox](templates/monitoring-alert-bridge@.service.j2#L18 "§doc mon.bridge-sandbox")
- **Tests:** the [monitoring_server scenario](../../molecule/README.md#moleculemonitoring_server--prometheus-alertmanager-grafana-and-the-alert-bridge) runs a Debian monitoring server (egress filtering on) and a Rocky host in TLS mode, and checks healthy containers, scraping, the alert path to email and chat, and removal. A real VPN tunnel and a real mail relay are not covered.

## Trade-offs

- **Alert delivery cannot report its own failure**; an outside "dead man's switch" is not part of this role.
- **This server is the most valuable target in the fleet**: it can reach every exporter and holds their password.
- **Local storage only**: losing the host loses the history (the alerting still works on a new one after a full run).
- **Docker, not Podman**, on the monitoring server.

## Going further

- [Prometheus 🡽](https://prometheus.io/docs/), [Alertmanager 🡽](https://prometheus.io/docs/alerting/latest/alertmanager/) and [Grafana 🡽](https://grafana.com/docs/grafana/latest/) documentation.
- [The monitoring design](../../docs/design/monitoring-plan.md): the decisions behind both monitoring roles.
