# Plan: the monitoring server as rootless projects

**Status:** proposed (2026-12-13), lab checks done the same day ([§7](#7-lab-checks-2026-12-13)); placement on several hosts or a NAS, and the heartbeat, added the same day ([§3.7](#37-placement-several-hosts-or-a-nas), [§3.8](#38-the-heartbeat)). Phase 3 built (2026-12-14 and 15, [§8](#8-phases)): the role on the rootless engine, placement per service, the outside-site bundle and the heartbeat. Phases 4 (lab runs) and 5 (docs) done 2026-12-16: the plan is complete. It carries out the `monitoring_server` row of [the Podman plan's Phase 3](podman-plan.md#48-everything-else-that-touches-docker), and replaces the Docker parts of [the monitoring plan](monitoring-plan.md) (M1–M5 still hold).

## 1. Why

The monitoring server is the only Compose host that still needs a **root Docker daemon**. Its stack (Prometheus, Alertmanager, Grafana) is written for that daemon, so every monitoring server carries the one engine the rest of the design removes:

- **A root socket.** Whoever reaches `/run/docker.sock` is root. On every other Compose host nothing listens there (the projects role stops and masks it).
- **Two code paths for everything that touches containers.** The auditd, sbom_scan and backup roles each keep a `docker_rootful` branch, and the monitoring role keeps its own copies of things the projects role already does: image pinning, health waits, volumes, accounts and secrets.
- **Isolation built on Docker's own features:** an `internal: true` network, a bridge with address translation off (Grafana's "no way out"), fixed container addresses for the firewall and the alert bridge. None of these exist on a rootless engine, which is why the stack was never ported.

The aim is to run the stack the way every other workload runs here: **as projects**, each in its own account, on the host's engine (`podman`, or rootless `docker`). As far as possible each service becomes **a sample project with a BunkerWeb template**, like [samples/wordpress](../../samples/wordpress/README.md), and the parts only monitoring needs become generic project features that other projects can use too.

## 2. Shape

| | Today | Proposed |
|---|---|---|
| Engine | root `dockerd` (`docker_rootful`) | the host's engine, rootless: Podman by default |
| Units | one Compose stack, `monitoring-server.service` | three projects: `project-monitoring-prometheus`, `-alertmanager`, `-grafana` |
| Accounts | three host accounts (`monitoring-*`, `user:` in Compose), all under one daemon | three project accounts (`ct-monitoring-*`), each with its own subordinate ID range, home and engine |
| Compose files | rendered by the role (`compose.yml.j2`) | `samples/monitoring/<service>/docker-compose.yml`, runnable anywhere; configuration comes from the host (§3.2 F1) |
| Between the services | Docker's internal network (no route out) | loopback ports, each guarded by owner to the accounts that use it (§3.2 F2) |
| Grafana's "no way out" | address translation off on its bridge | its account may send nothing at all: no egress ports, no DNS |
| Prometheus' egress | exporter port to any address, by bridge address | exporter port to each target's address, by its account |
| Alert bridge | listens on the internal network's gateway, admits Alertmanager's fixed address | listens on `127.0.0.1`, admits Alertmanager's account (owner rule), plus the token |
| Self-scrape | Prometheus' fixed scrape address added to the exporter's rule | the exporter on `127.0.0.1` too, guarded to Prometheus' account |
| Images | pinned by digest in role vars; pulled by root | pinned by digest in the samples' Compose files; pulled by `ct-pull`, ID-checked, loaded into each account |
| Updates and rollback | the role's handlers, on playbook runs | the projects updater (checks, backup, health-gated rollback) |
| Web access | SSH tunnel to `127.0.0.1:3000` and `:9090` | the same; optionally Grafana behind the WAF, from its template (§3.5) |
| Placement | all three on each `[monitoring_server]` host | each service on any monitoring host, or at an outside site such as a home NAS; on loopback wherever two share a host (§3.7) |
| Is alerting alive? | nothing outside notices if it stops | a heartbeat to an outside check service, on by default (§3.8) |

## 3. Design

### 3.1 Three samples

```text
samples/monitoring/
  README.md                       what the three are, how they fit, running them elsewhere
  prometheus/
    docker-compose.yml            prom/prometheus:<tag>@sha256:…, hardened
    prometheus.yml.example        a working configuration that scrapes itself
    template.json                 BunkerWeb template (§3.5)
  alertmanager/
    docker-compose.yml
    alertmanager.yml.example      routes everything to a webhook placeholder
    template.json
  grafana/
    docker-compose.yml
    provisioning/…example         data sources pointing at the other two
    template.json
```

One directory per service, not one stack, so that each runs as its own project and account. Each follows [Writing Compose files for a rootless host](../../roles/projects/README.md#writing-compose-files-for-a-rootless-host). It keeps today's container hardening (read-only root, `cap_drop: [ALL]`, no new privileges, CPU, memory and process limits, a health check, a tmpfs `/tmp`), with one service and no Compose network. Configuration is a directory of the sample (`./config/`, holding the `.example` files) mounted read-only where the service reads it, and passwords are Compose `secrets:` with `.example` files, so `docker compose up` works on any machine as it stands. On this host the projects override replaces those sources with what the host provides (F1, F3), as it does for generated secrets today. Like every sample, each one is also a BunkerWeb template (§3.5).

The samples alone are a working monitoring stack for someone running Compose elsewhere. On a host this playbook provisions, the `monitoring_server` role supplies what only the inventory knows (§3.3).

**Images stay pinned by digest** (`<tag>@sha256:…`), as now: the monitoring server holds every host's scrape password, so its images change only when a reviewed playbook update changes the pin. `ci/check-image-digests.sh` and the Trivy scan read the samples' Compose files instead of the role's vars. The updater still runs these projects, so a playbook update that changes a pin is applied under health checks and rolled back if the new release fails.

### 3.2 Generic project features

Every feature below is a `projects` entry field, so any project can use it. The monitoring role sets the fields on its own entries (§3.3). Each line names the code it extends.

**F1. Configuration files from the host** (`configs`). The host renders a service's configuration files, validates each before the live copy is replaced, and mounts their directory into the service, which is reloaded or restarted when one changes.

```yaml
configs:
  - service: prometheus             # which service reads them: for the mount, the check and the reload
    mount: /etc/prometheus          # replaces the sample's own ./config mount at that path
    files:
      prometheus.yml:
        content: "{{ … }}"          # or src: <path in the inventory directory>, rendered as a template
        check: [promtool, check, config, --syntax-only, /check/file]   # run in that service's verified image
      rules/node.yml: {content: "{{ … }}", check: [promtool, check, rules, /check/file]}
    on_change: reload               # reload (SIGHUP) | restart | none
```

- **Where it lives.** One root-owned directory per service in the account's private home (`project-configs/<service>/`), labelled for containers on SELinux hosts (as `project-secrets/` is). The files are 0644: the service's own user inside the container (a subordinate ID) reads them, and neither the account nor the container's root can change them (checked on all four distributions, §7).
- **A directory, never single files.** A file is replaced by renaming a checked copy over it, so a reader never sees half a file. A single-file bind mount (what Compose's own `configs:` and `secrets:` are, outside Swarm) keeps showing the old file after such a rename, until the container is recreated; a mounted directory shows the new one (§7).
- **The check.** The check runs the service's own verified image as the project's account, with no network, a read-only root and no capabilities, against the new file mounted read-only (`projectctl check <project> <service> …`). Only a file that passes replaces the live one. This is today's `promtool`/`amtool` validation, made generic. A rule file with a typo fails the run and never reaches the running Prometheus.
- **The reload.** `projectctl signal <project> <service> HUP` (the engine's `kill --signal HUP`, as the account), or a restart of the service through projectctl.
- **Extends:** the override's secret mapping ([projectctl override](../../roles/projects/files/projectctl.py#L426 "§doc projects.override")), [generated secrets](../../roles/projects/tasks/accounts.yml#L97 "§doc projects.secrets") and [SELinux labels](../../roles/projects/tasks/selinux.yml#L2 "§doc projects.selinux").

**F2. Links between projects on loopback** (`connects_to`).

```yaml
- name: monitoring-grafana
  connects_to:
    - { project: monitoring-prometheus, port: 9090 }
    - { project: monitoring-alertmanager, port: 9093 }
```

- **The provider** publishes the port on `127.0.0.1`, which is already checked for WAF upstreams. The playbook refuses a link to a port the provider doesn't publish on loopback.
- **The firewall.** The provider's port gets an owner guard: its own account, root, each project that `connects_to` it, and, for admin SSH tunnels, the superusers (F5). This is the [WAF upstream guard](../../roles/firewall/tasks/owner_rules.yml#L2 "§doc firewall.owner-rules") with more than one allowed account. The consumer's account gets the port in its `host_loopback` list, the existing "only these loopback ports" rule.
- **Reaching it.** The override gives the consumer's services the host name `host-loopback`, so configuration is the same on both engines:
  - **Podman:** the consumer account's pasta maps `169.254.1.3` to the host's loopback (`--map-host-loopback`, in that account's own Podman settings), and `host-loopback` is that address. Its services keep their Compose networks. Checked on the four lab VMs: a bridge network reaches the host's loopback as the account, so the owner rules apply, and a refused port is refused at once.
  - **Rootless Docker:** the account's daemon maps the host's loopback, as it does for the WAF, and `host-loopback` is `10.0.2.2`.
- **What the playbook refuses:** a link to a port the provider doesn't publish on loopback only, and a link to a project on another host that doesn't name that host (F6). An earlier version forwarded each port with pasta `-T`, which needs pasta mode and so one service per consumer; the mapping keeps Compose networks, so multi-service projects (an application and its database) can have links.

**F3. Secrets from the inventory** (`secrets: [{name, var}]`). A secret whose value the deployment provides (from the vault), next to the generated ones. The entry names the variable that holds the value, never the value: a failed loop over projects prints its whole item. A `var` that isn't a defined variable's name (a mistaken `"{{ vault_x }}"` puts the value there) stops the run in the pre_tasks, under `no_log`, naming only the project and the secret. It is written by root with `no_log`, and rewritten when the value changes, unlike a generated secret. That's needed for Grafana's admin password (`vault_monitoring_grafana_admin_password`) and the scrape password. It also suits the samples that take an outside credential (Mattermost's SMTP password, for example) without `put-secret` by hand. **Extends:** [generated secrets](../../roles/projects/tasks/accounts.yml#L97 "§doc projects.secrets").

**F4. Keeping data when a project is removed** (`keep_data_on_removal: true`). Today a removed project loses its account and home, volumes included. With this field set, the service and its configuration go, but the account (locked) and its home stay, so a project added back finds its volumes. `projects_purge_kept_data: [<name>]` deletes them. The monitoring role sets it, keeping today's promise that metrics history, Grafana's database and silences survive turning monitoring off and on (`monitoring_server_data_purge_enabled`). **Extends:** [removing a project](../../roles/projects/tasks/remove.yml#L2 "§doc projects.remove").

**F5. Admins through an SSH tunnel** (`admin_ports: [3000]`). A loopback port that superusers may reach, as well as the linked accounts. An SSH tunnel's connection is made by the admin's own session process, so the guard admits the superusers' group (`-m owner --gid-owner <group> --suppl-groups`), and project-admins of the project when it has some. Without it, a guarded port would refuse the tunnel. Unguarded loopback ports (the default for a project that is not linked) are unchanged.

**F6. Links to another host, over the VPN** (`connects_to: [{project, port, host}]`). F2 across hosts, for a provider project that runs on another inventory host.

```yaml
- name: monitoring-grafana
  connects_to:
    - { project: monitoring-prometheus, port: 9090, host: mon-cloud }
```

- **Loopback first.** A link whose provider runs on the same host is always F2, with or without `host:`. F6 is only for a provider elsewhere.
- **Only over the VPN.** Both hosts must use the same VPN mode (WireGuard or Tailscale), and the link uses their VPN addresses. Without one the playbook refuses the link: the services' own passwords would be the only thing between the port and the internet, and they would travel in plain HTTP.
- **The provider** publishes the port on its VPN address as well as on loopback. The firewall admits each linked consumer host's VPN address to it, and nothing else. This is `peer_ports` narrowed to the hosts that link to it.
- **The consumer's** account gets the port in its `egress_ports`, with `dest:` set to the provider's VPN address. Rootless traffic to other hosts leaves as the account, as Prometheus' scrapes do.
- **One name for both.** Each link adds the provider project's name as a host name in the consumer's services (Compose `extra_hosts`). It resolves to `host-loopback` for F2 and to the provider's VPN address for F6, so a configuration says `http://monitoring-prometheus:9090` wherever the provider runs, and moving it changes no file.
- **The links follow the inventory.** A provider that moves away loses its VPN port and its rules on the next full run, as other rules do ([rule pruning](../../roles/firewall/README.md#rules-that-follow-the-configuration)).

### 3.3 What the monitoring_server role becomes

It adds the three projects as **internal projects**, the way the bunkerweb role adds the WAF ([projects/tasks/waf.yml](../../roles/projects/tasks/waf.yml#L17 "§doc bw.project")). It keeps what only it knows: the targets, rules, passwords and the bridge. Nothing in the deployment's `projects` list is needed; `monitoring_enabled`, the `[monitoring_server]` group and where each service runs (§3.7) are the only switches. The table shows all three on one host. Split across hosts, a `connects_to` entry gains the provider's `host:` (F6).

| Project | From | `configs` (F1) | `secrets` | `connects_to` (F2) | egress | published |
|---|---|---|---|---|---|---|
| `monitoring-prometheus` | `samples/monitoring/prometheus` | `/etc/prometheus`: `prometheus.yml`, `rules/*.yml`, `web-config.yml`, `ca.crt` (TLS mode); checked with `promtool`, reload on change | `web_password` (generated), `scrape_password` (F3) | alertmanager 9093; this host's exporter (§3.4) | the exporter port to each target's address only; no DNS | `127.0.0.1:9090` (Grafana; admins, F5) |
| `monitoring-alertmanager` | `samples/monitoring/alertmanager` | `alertmanager.yml`, `web-config.yml`; checked with `amtool`, reload on change | `web_password`, `bridge_token` | the alert bridge (§3.4) | none, no DNS | `127.0.0.1:9093` (Prometheus, Grafana) |
| `monitoring-grafana` | `samples/monitoring/grafana` | provisioning, the starter dashboard; restart on change | `admin_password` (F3), `web_password` | prometheus 9090, alertmanager 9093 | none, no DNS | `127.0.0.1:3000` (admins, F5; the WAF, §3.5) |

- **One password, three copies.** The `web_password` is generated once by the role and given to each project as an inventory secret (F3): each entry names the role's variable that holds it. A generated secret is per project, so it can't be shared.
- **The rest of the role stays as it is:** the targets from the exporters' records, the alert rules from the thresholds, the Grafana admin password check and reset (now `projectctl exec monitoring-grafana grafana grafana cli admin reset-admin-password`), and removal.
- **Names.** `monitoring-*` project names are reserved. A deployment entry of that name is refused, as `bunkerweb` is.
- **The settings.** These go away: `monitoring_server_internal_subnet`, `monitoring_server_scrape_subnet` and the bridge interface names. The deployment is not yet deployed, so they are simply removed. The resource limits and ports stay, as settings of the projects.
- **`docker_rootful`** loses its monitoring clause ([common vars](../../roles/common/vars/main.yml)), so the docker role no longer runs on a monitoring server. `container_platform` must be `podman` or `docker`, as it is today.

### 3.4 Alerts and self-scrape on loopback

**The alert bridge.** It keeps its sandbox, token and the separate mail service. Only where it listens changes:

- The socket listens on `127.0.0.1:{{ monitoring_alert_bridge_port }}`. The `IPAddressAllow=` filter becomes `127.0.0.1`, and the address check moves to the firewall.
- An owner guard admits `ct-monitoring-alertmanager` and root only. It is a host service, so the guard is the same F2 mechanism with a host service as the provider.
- Alertmanager reaches it as `host-loopback:9095`.

The three layers stay three: the owner rule replaces the UFW address rule, the socket filter keeps out every non-loopback address, and the token stays. `FreeBind=` and the wait for Docker's bridge go away.

**Self-scrape.**
- **TLS mode:** the exporter already listens on every address. Prometheus scrapes `host-loopback:9100`, with `server_name` set to the host's certificate name.
- **VPN modes:** the exporter listens on the VPN address only, so it also gets `127.0.0.1` (a second `--web.listen-address`).

Either way, the exporter's loopback port gets a guard: `ct-monitoring-prometheus` and root. Today any local account that knows the scrape password can read it there. `monitoring_exporter_local_prometheus` and its UFW rule go away.

**Prometheus to the other hosts.** Its account's `egress_ports` list the exporter port with `dest:` set to each target's address (VPN or public). That's tighter than today's rule (the exporter port to any address). The list is rebuilt from the same exporter records on every run.

### 3.5 BunkerWeb templates and Grafana behind the WAF

Each sample carries a `template.json` (and `configs/` where needed), so it imports into any BunkerWeb's web UI and is read by the updater under the labels' rules ([WAF settings from the project's template](../../roles/projects/README.md#waf-settings-from-the-projects-template)):

| Sample | Template settings (sketch) |
|---|---|
| grafana | `REVERSE_PROXY_WS: yes` (Grafana Live), `LIMIT_REQ_URL_1: ^/login$` at `1r/s`, `USE_ANTIBOT: no` (dashboards poll the API), headers allowing Grafana's own scripts |
| prometheus | `LIMIT_REQ` on `/api/v1/query*`, `ALLOWED_METHODS: GET\|POST`, `USE_ANTIBOT: no` |
| alertmanager | `ALLOWED_METHODS: GET\|POST\|DELETE` (silences), `USE_ANTIBOT: no` |

**On this host the role puts only Grafana behind the WAF, and only when asked:** `monitoring_grafana_waf: {server_names: [grafana.example.org]}` becomes the project's `waf:` section, with `upstream_port: 3000`. The WAF is then the only way in to Grafana from the network. Prometheus and Alertmanager are never put behind it: their APIs can silence alerts, and through Grafana an admin already sees both. Their templates are for other people's deployments.

Off by default, and every run warns while it's on: it puts the fleet's map behind a login page reachable from wherever the WAF is (§6, D2).

### 3.6 Removal

Turning monitoring off removes the three internal projects, with data kept (F4), the bridge, its guard and the exporter's loopback guard. `monitoring_server_data_purge_enabled: true` names the three in `projects_purge_kept_data`.

### 3.7 Placement: several hosts, or a NAS

Each of the three services may run where it costs least: on any monitoring host, or at an **outside site**, a machine the playbook doesn't provision, such as a home NAS (Synology, QNAP) with its own container app. The rule throughout: **services in one place link on loopback**, and only a link between places crosses the VPN.

**On provisioned hosts.** A `[monitoring_server]` host runs the services in its `monitoring_services` (host_vars; default `[prometheus, alertmanager, grafana]`, today's single server).

- **Counts, checked across the deployment:** Prometheus at least once (two make the redundant pair the exporter role already allows), Alertmanager exactly once (two without clustering would send every alert twice), Grafana at most once.
- **Links:** on the same host, F2 on loopback; on another host, F6 over the VPN. The role writes the `connects_to` entries from where each service runs. Placing services on different hosts without a VPN is refused.
- **The alert bridge** runs beside Alertmanager and stays on loopback there (§3.4). The heartbeat (§3.8) runs beside the bridge.
- **Who may scrape:** the exporters admit the hosts that run Prometheus, not every host in the group, plus outside sites that run it. That's narrower than today's rule.
- **Moving a service:** change `monitoring_services` and run. The old host removes its project with data kept (F4), and the new one starts empty. To bring its history along, restore the account's volumes there first (the [backup role](../../roles/backup/README.md)'s restore, or the engine's volume export).

**At an outside site.** A deployment lists the sites it has:

```yaml
monitoring_outside_sites:
  - name: home-nas
    vpn_address: 100.101.102.103     # the NAS on the tailnet, or a WireGuard peer
    services: [prometheus, grafana]  # any of the three
    alert_bridge_host: mon1          # a provisioned host, if Alertmanager runs here
```

- **The bundle.** For each site the role writes a bundle on the control node, in the deployment directory under `.monitoring-sites/<site>/`, git-ignored and 0700. It holds one Compose project that `include:`s the chosen samples, the rendered configuration (each file checked as F1 checks it, in the verified image with no network, on a provisioned monitoring host: the control node may have no engine), the secrets as files, and a `README.txt` with the steps below. The run reports that the bundle changed and that it holds plaintext secrets for the NAS only.
- **Loopback on the NAS too.** Services in one bundle share a Compose network with `internal: true`, so they reach each other with no route out and nothing open on the LAN. Only a port another place needs is published, on the NAS's VPN address.
- **Alerts.** Alertmanager at a site sends to the alert bridge on `alert_bridge_host` over the VPN. That bridge then also listens on its VPN address and admits the site's address only, and the token stays. Alerts still leave through `host-alert`, and the NAS holds no mail credentials.
- **The network.** The site needs a VPN address: the vendors' Tailscale packages join the tailnet, or the WireGuard role adds the site as an outside peer, as it does `wireguard_admin_peers`. TLS mode is refused for a site: a home address changes, and the exporters' rules name addresses.
- **What carries over:** the samples' container hardening (read-only root, `cap_drop: [ALL]`, no new privileges, a non-root user, limits, health checks) and the pinned digests. **What doesn't:** an account and ID range per service, owner rules, the updater's health-gated rollback, and every host measure, since the NAS runs a root Docker daemon on firmware the playbook doesn't harden. The NAS holds the scrape password for every host (when it runs Prometheus) and the fleet map. The example tells people to keep its admin interface off the internet, to apply firmware updates promptly, and to prefer the hardened VM when the NAS can run one.

**A hardened VM on the NAS** is a provisioned host like any other (Synology VMM and QNAP Virtualization Station run them on most x86 models), with the full design on it. That is the recommended form; the bundle is for NAS models without VM support or the memory for one.

**Upgrade and recovery, by placement:**

| | Provisioned host (cloud, or a VM on the NAS) | Outside site (the NAS's containers) |
|---|---|---|
| Image upgrade | a playbook update changes a digest; the updater applies it, checks health and rolls back on failure | the next run renders a new bundle and keeps the last one as `<site>.previous`; copy it to the NAS, then `docker compose pull && docker compose up -d --wait` |
| Rollback | automatic (the updater) | `docker compose up -d --wait` in the previous bundle |
| Configuration change | applied on the run, checked first (F1) | a new bundle, checked before it is written |
| Losing the machine | rebuild it (`launch.yml`, or the VM from a golden image), run the playbook, restore the data volumes from restic | render the bundle again on any NAS or Docker machine; restore the volumes from the NAS's own backup |
| Losing the data | Prometheus' history starts again; dashboards and data sources come back provisioned; hand-made dashboards and silences come from the backup | the same |

**Restic storage on the NAS** (`samples/rest-server-backup`) runs in either form: a project in the hardened VM, or the plain Compose sample on the NAS. Append-only holds either way. Two things change with it at home:

- **One box, two jobs.** With monitoring beside it, one taken-over or dead NAS hits both. In the VM form the two run as separate accounts; two VMs separate them further, if the NAS has the memory.
- **A second copy.** The NAS's read-only snapshots of the repository share protect against the pruner's key, which can delete what it opens. A copy away from home (the NAS's cloud sync of the repository share, which holds only ciphertext, or `restic copy`) protects against losing the house. The example walks through restoring a cloud host from that copy with the NAS gone, using the restic password kept in the vault.

### 3.8 The heartbeat

Alerting can't report its own failure: a dead monitoring host, a NAS that's offline, a stuck mail queue and a broken bridge all look like silence. **An outside check service** notices silence: the deployment pings it every few minutes, and it tells you on its own channel (its email, an app, a text) when the pings stop. It's **on by default, wherever monitoring runs** (D6).

- **What a ping proves.** Each Prometheus fires the always-on `Watchdog` alert, and Alertmanager routes it to the bridge every 5 minutes. The bridge raises no alert for it: it records the time of the last Watchdog per Prometheus. A timer beside the bridge (`monitoring-heartbeat.timer`, every 5 minutes) pings only when every Prometheus' Watchdog is under 10 minutes old and the mail relay holds no alert deferred for over an hour. So one ping covers Prometheus, the rules, Alertmanager, the bridge and the mail queue, and with an outside site, the VPN between them.
- **The URL is a secret** (`vault_monitoring_heartbeat_url`): anyone holding it can send pings that hide an outage. With monitoring on, the first-run prompts ask for it; a later run without it fails, saying where to get one and how to turn the heartbeat off. `monitoring_heartbeat_enabled: false` turns it off, with a warning on every run.
- **The way out.** The ping runs as its own system account. Its egress rule comes from the URL, as the webhook targets' rules do ([webhook egress](../../roles/firewall/tasks/egress.yml#L431 "§doc firewall.egress-webhook")). It sends a bare request: no fleet data leaves.
- **Where the check runs.** It must not depend on anything it watches: not on a monitored host, not on the NAS, and its notices must not go through our mail relay. A hosted service such as [Healthchecks.io 🡽](https://healthchecks.io/) (open source, with a free tier) fits, or a self-hosted one at a different provider. The README tells people to set its period to 5 minutes and its grace time to 10.
- **What it replaces:** the monitoring README's trade-off "Alert delivery cannot report its own failure", and the note in the stack's rules ([stack.yml.j2](../../roles/monitoring_server/templates/rules/stack.yml.j2)).

## 4. What it removes

- **The root Docker daemon** on monitoring servers, and with it the root socket, Docker's iptables rules and the `DOCKER-USER` block there. It leaves only Kubernetes nodes and `docker_root` hosts.
- **The monitoring role's own container plumbing:** the Compose template and unit, the volume ownership task, the image pull and digest lookup, the health wait, the internal and scrape networks and their settings, the bridge's UFW address rule, and the exporter's rule for Prometheus' fixed address.
- **About 100–150 MB of memory** (dockerd and containerd), against three Podman projects at ~20–35 MB each ([REQUIREMENTS.md](../../REQUIREMENTS.md#what-each-project-costs)). It's about even on rootless Docker: three daemons at ~110–145 MB each, which the monitoring README should say.

## 5. Threats, before and after

| Threat | Today | Proposed |
|---|---|---|
| An escape from one monitoring container | lands in its host account, but beside a root daemon whose socket is one mistake away | lands in its project account, with no root daemon on the host |
| One compromised service reaching the others | the internal network: any of the three reaches the others' ports | each reaches only the ports it `connects_to`; Alertmanager reaches no one but the bridge |
| Grafana calling out | no address translation on its network (a Docker option) | its account may send nothing, DNS included (an owner rule) |
| Prometheus calling out | the exporter port, any address | the exporter port, to each target only |
| A local account reading metrics or silencing alerts | needs the web password (container addresses are reachable by everyone) | needs the password **and** to be a linked account, root or a superuser (F5) |
| A local account faking an alert | needs the token; the bridge admits Alertmanager's address only | needs the token; the bridge admits Alertmanager's account only |
| A bad update or configuration | configuration validated; images change only with the playbook | the same, plus the updater's health-gated rollback |
| Alerting stops silently (a dead host, a stuck mail queue, a NAS offline) | nothing notices | the outside check service misses the heartbeat and tells you on its own channel (§3.8) |
| A service on another host is reached | — | only over the VPN, from the linked hosts' VPN addresses, and with the web password (F6) |
| The NAS (an outside site) is taken over | — | its services and their secrets, the scrape password included (§3.7); never the alert bridge or mail credentials |

## 6. Decisions to make

- **D1. Three projects or one?** Proposed: **three**. One project with three services would keep a Compose network between them and need no links (F2), but all three would share one account and one egress list: Grafana would get Prometheus' way out to every exporter, and today's per-container accounts would be lost.
- **D2. Grafana behind the WAF: allowed, and from where?** Proposed: allowed, off by default, with a warning on every run. A monitoring server usually serves no public site, so the WAF would open 80/443 to the internet for Grafana alone. **A generic WAF option would narrow that:** `bunkerweb_interfaces: [tailscale0]`, the WAF's public ports opened on those interfaces only, like `public_ports[].interfaces`. That puts Grafana on the VPN, behind the WAF, and suits any internal site. Without it, Grafana's login page faces the internet, with the WAF's rate limit and Grafana's password in front.
- **D3. Generated secrets shared between projects?** F3 handles `web_password` as an inventory secret the role generates. A generic "shared secret" between projects would be neater, but nothing else needs it yet. Proposed: not now.
- **D4. Keep data on removal (F4) for every project?** Proposed: off by default, as now. The README already tells people to export first, and a kept home keeps a locked account and its ID range.
- **D5. Split across hosts, per service or as a whole stack?** Decided (2026-12-13): **per service**, so a deployment can put each one where it's cheapest, a home NAS included. Services that share a host or a NAS still link on loopback or a network with no route out; only a link between places uses the VPN (F6, §3.7).
- **D6. The heartbeat: a setting, or on by default?** Decided (2026-12-13): **on by default, wherever monitoring runs**. Only an outside check notices that alerting has stopped, and a single monitoring host has the same blind spot as a NAS (§3.8).

## 7. Lab checks (2026-12-13)

Run by hand on the four lab VMs, each provisioned by this playbook with its default hardening, against throwaway accounts made the way the projects role makes them (own subordinate ID range, lingering user manager, images pulled by `ct-pull` and loaded by ID). The firewall rules were the owner rules this design adds, in a separate chain, and a socket-activated stand-in for the alert bridge. Everything was removed afterwards.

| Check | Debian 13 (Podman 5.4.2) | Ubuntu 26.04 (5.7.0) | Rocky 10 (6.1.4) | Leap 16.1 (5.8.2, runc) |
|---|---|---|---|---|
| 1. Grafana's account reaches Prometheus and Alertmanager through pasta `-T`; Prometheus reaches Alertmanager | ✅ | ✅ | ✅ | ✅ ¹ |
| 1. A third account, its containers and a non-superuser are refused; root is let through; Grafana's account reaches nothing else, the internet included | ✅ | ✅ | ✅ | ✅ ¹ |
| 2. A superuser's SSH tunnel passes the guard (`--gid-owner --suppl-groups`); its tunnel to the bridge does not | ✅ | ✅ | ✅ | ✅ ¹ |
| 2. A project-admin's SSH tunnel is refused, and passes once its UID is allowed (control) | — ² | — ² | ✅ | — ² |
| 3. Prometheus' user (`nonroot`, a subordinate ID) reads root-owned 0644 files; the account and the container's root cannot change them; no SELinux or AppArmor denial | ✅ | ✅ | ✅ (enforcing) | ✅ ¹ (enforcing) |
| 4. node_exporter listens on `127.0.0.1` and the host's address at once | ✅ 1.9.0 | ✅ 1.10.2 | ✅ 1.13.1 (EPEL) | ✅ 1.8.2 |
| 5. Alertmanager's account reaches the socket-activated bridge on loopback; other accounts' containers and a superuser are refused | ✅ | ✅ | ✅ | ✅ ¹ |
| 6. `promtool` in the verified image, as the account, with no network, passes a good file and refuses a bad one | ✅ | ✅ | ✅ | ✅ ¹ |
| 6. A file renamed into a mounted directory, then `kill --signal HUP` as the account: the new configuration is live | ✅ | ✅ | ✅ | ✅ ¹ |
| 6. A single-file mount after a rename still shows the old file; after an in-place write, the new one | stale / new | stale / new | stale / new | stale / new ¹ |

¹ Only with `/proc` remounted without `hidepid` for the run (see below); restored exactly afterwards.
² The project-admin account has a TOTP enrolment on the Rocky VM only. On the others the same refusal was checked from the host (`sudo -u pa1`), not through SSH.

**What changed in the design because of it:** F1 mounts a directory per service instead of single files (a renamed file is invisible behind a single-file mount), and F2 notes that a refused link looks like a timeout. Prometheus' image runs as `nonroot` (65532), not `nobody`.

**Not checked:** the design's links and guards under rootless Docker (its daemons map the host's loopback differently; the Docker run above stopped at the hidepid fault); the real alert path to email and chat, which needs the built role.

### Found: `/proc` hidepid stops every rootless container on openSUSE Leap

Not caused by this design, and blocking it on Leap: **with the base role's `proc_hidepid_enabled` (the default), no rootless container starts on Leap 16.1**, a one-line `echo` included. Leap ships only runc (1.4.3 since its 2026-12-10 update; no crun in 16.1). Inside the account's user namespace runc asks `busctl --user status` for the user manager's owner (`OwnerUID`), which sd-bus reads from the manager's `/proc/<pid>/cgroup`. hidepid hides the account's own user manager from inside its user namespace, so no owner is found, runc assumes it is root, asks the system's systemd for the container's cgroup, and polkit refuses ("Interactive authentication required"). Remounting `/proc` without hidepid made the same container start, and restoring it broke it again. Debian, Ubuntu and Rocky use crun, which does not make this lookup, and are not affected. The lab missed it because its Leap VM runs no projects.

**Rootless Docker is affected too, confirmed on Leap.** With `container_platform: docker` and a one-service test project, the project's own dockerd failed the same way ("Interactive authentication required"); with `/proc` remounted without hidepid the same project started and served, and with hidepid back it failed again. Docker runs its containers with runc on every distribution (Docker CE bundles it; [its daemon.json](../../roles/projects/templates/dockerd-daemon.json.j2) sets no cgroup driver, so cgroup v2 hosts use systemd's), and the same check on Debian 13 failed with Docker's runc too ("unable to start unit … Permission denied") while crun started the container.

**Resolved (2026-12-13):** each rootless Docker daemon now runs its containers with the distribution's crun on Debian, Ubuntu and Rocky, which then keep hidepid on either engine; a Leap host with projects keeps `/proc` open, with a warning on every run, until a runc release finds the user manager without `/proc` (a report for Podman is drafted for opencontainers/cgroups; Docker's RootlessKit case is fixed in opencontainers/cgroups v0.1.1, so runc 1.6). Checked on Debian (Docker with crun under hidepid, and runc failing there as a control) and on Leap (Podman with hidepid off).

Two smaller faults the Docker run showed, both in the projects role, now fixed:

- **Switching a host back from `docker` to `podman` fails**, even with no projects left: Docker mode leaves root-owned `~/.config` and `~/.docker/contexts` trees (and a Docker store) in `ct-pull`'s home, and Podman refuses to run while `~/.config` is not the account's own ("exists and it is not owned by the current user"). The Podman engine now removes those Docker-only paths. Docker mode's masks on `docker.service`, `docker.socket` and `containerd.service` stay behind, on purpose: with Docker's packages still installed, a masked root daemon is the safe state.
- **The project unit's description says "Podman Compose project"** on a Docker host. It now names the engine.

The Debian Docker run then found four more, also fixed: rootless dockerd did not start at all without the `br_netfilter` module (now loaded on Docker-engine hosts); the root daemon's iptables chains, left from its one start when the package was installed, were removed one layer per run, and never in IPv6; the monitoring_server role's removal step failed on a host with a masked root daemon; and moving back to Podman on Debian and Ubuntu failed on Docker's Compose plugin, which installs the same file as the distribution's `docker-compose`. A removed project also left its checkout and git data, so adding a project of that name again failed.

Also seen: a `restorecon -R` over a project account's home relabels Podman's image store to `var_lib_t` (the policy default for that path), after which images with dynamically linked programs fail under SELinux ("cannot apply additional memory protection after relocation"). Podman labels the store itself when it creates it, and nothing in the playbook relabels it, but a full relabel (`/.autorelabel`, `fixfiles`) would. A file-context rule for `<projects_accounts_home>/[^/]+/\.local/share/containers` (as the policy has for `/home`) would keep it; still to be checked on Rocky.

## 8. Phases

0. ~~**First, the hidepid blocker** (§7)~~ Done 2026-12-13: crun for rootless Docker, `/proc` open on Leap Compose hosts until runc can do without it.
1. **Generic features, F1–F6,** in the projects role, each with a Molecule assertion in the `podman` scenario and the rootless Docker one. Each is a plain project feature with its own CHANGELOG entry and a section in the projects README. F6 needs two hosts on a VPN, so Molecule checks only its rules and refusals; the link itself is checked in the lab (phase 4). **Built:** F1, F2, F3 and F4 (2026-12-13), F5 and F6 (2026-12-14); F6's link over a real VPN checked in the lab (2026-12-15, phase 4).
2. **The three samples,** with READMEs and templates, run as ordinary projects in a Molecule scenario (like `first_site`). **Built** (2026-12-14): [samples/monitoring](../../samples/monitoring/README.md), tested by `molecule/monitoring_samples` on Podman and rootless Docker. Each Compose file pins its image by digest inline; the role's vars and `ci/image-digests.lock` still hold the same pins until phase 3 moves the digest check onto the samples. The samples ship without a password on Prometheus and Alertmanager (a password needs its hash in `web-config.yml`, which a sample can't make); on a host the configuration from the host turns it on.
3. **The monitoring_server role as a provider of internal projects,** the bridge and self-scrape on loopback, and `docker_rootful` without its monitoring clause. The `monitoring_server` Molecule scenario moves from Docker-in-Docker to the Podman scenario's systemd containers and keeps its checks: healthy services, every target scraped, an alert to email and chat, removal with data kept. **Built** (2026-12-14): the three projects come from `monitoring_server_projects` (roles/common/vars/main.yml), the projects role's `host_services` gives Alertmanager the bridge and Prometheus the exporter on loopback, the bridge's token is the shared password, and the monitoring roles run before `projects`. The digest check reads the samples' inline pins. Then, in the same role:
   - ~~Placement per service and the count checks (§3.7), with Molecule assertions for the refusals.~~ **Built** (2026-12-14): `monitoring_services` per host, `monitoring_placement` and `monitoring_links` derived in roles/common/vars/main.yml, the shared password generated on the controller (each host must present the one the others check), and the `monitoring_server` scenario split across two hosts with a stand-in VPN.
   - ~~The outside-site bundle, rendered and checked in Molecule, and run there with `docker compose`.~~ **Built** (2026-12-15): `monitoring_outside_sites`, the bundle (tasks/sites.yml), and the bridge on its VPN address for a site's Alertmanager. A site file is checked on a monitoring host when one runs the same service; otherwise only by the bundle's `check.sh` on the site, in the image that will run (decided 2026-12-15: Alertmanager at a site has no provisioned host to check it on). The bundle publishes Grafana on the site's VPN address for the admins, beside the ports other places link to.
   - ~~The heartbeat (§3.8): the Watchdog route, the bridge's record, the timer and its egress rule, the first-run prompt. Molecule pings a local stand-in.~~ **Built** (2026-12-15): `monitoring_heartbeat_enabled`, tasks/heartbeat.yml and `monitoring-heartbeat.py`. The bridge records a Watchdog only while its own mail path works (no failed job, none waiting over 10 minutes), which covers the step from the bridge to `host-alert`. The check runs as root in the unit's sandbox (`ExecCondition=!`, to read Postfix's queue), and the ping as its own account.
4. **Lab runs** of the built roles on the four distributions:
   - All three services on one host, on each distribution.
   - Split across two lab VMs over the VPN: Grafana on one, Prometheus and Alertmanager on the other.
   - An outside site: a lab VM the playbook doesn't provision, with Docker CE and Tailscale, standing in for the NAS. The bundle's upgrade and rollback steps, and a restore of its volumes.
   - The heartbeat against a real check service: a ping every 5 minutes, then silence when Prometheus stops, the bridge stops, and the mail queue sticks.
   - Before the example calls itself tested, one run on a real Synology or QNAP (the user's, if they have one).

   **Done** (2026-12-15):
   - All three services on one host, on each of the four distributions: a rerun changes nothing, every service listens on loopback only, and Prometheus refuses requests without its password.
   - The heartbeat on each distribution against a local stand-in for the check service:
     - It refuses while mail is stuck in the queue and pings once the queue clears.
     - It stops pinging within 12 to 16 minutes of Alertmanager stopping, and resumes when Alertmanager is back.
     - Its sandbox scores 1.5 in `systemd-analyze security`, with no SELinux denials on Rocky and openSUSE.
   - Alertmanager at an outside site on a real QNAP (Container Station, Docker 27, Compose v5) over Tailscale, with Prometheus, Grafana and the bridge on a Debian lab VM:
     - The bundle's `check.sh` passed, and the service came up healthy.
     - Prometheus sent alerts to the NAS, which delivered them to the bridge on the VM's tailnet address.
     - The heartbeat pinged Healthchecks.io. With the NAS Alertmanager stopped, the pings stopped and Healthchecks.io emailed after 15 minutes. With it started again, they resumed within 2 minutes.
     - This also checks F6's link over a real VPN.

   **Done** (2026-12-16): the split across two lab VMs (2 GB each) over Tailscale, with Grafana on Debian and Prometheus, Alertmanager, the bridge and the heartbeat on Rocky.
   - Grafana read both over the tailnet.
   - Prometheus scraped Debian's exporter on its tailnet address.
   - Moving the services removed them from Debian without a failed unit and kept their data, locked.
   - The heartbeat pinged Healthchecks.io from Rocky.
   - The run found a gap in F6: on the consumer host, any account that isn't a project account could reach the linked port, stopped only by the service's password. A guard now admits only the linking project's account and root (`projects.remote-link-guards`). It refuses with an ICMP error, because Tailscale's anti-spoofing rules drop the TCP reset that the loopback guards use.

   **Done** (2026-12-16): the bundle's steps on a stand-in site. The site was a Debian 13 cloud image with Docker CE 29, Compose v5 and Tailscale, not provisioned by the playbook, with Prometheus and Grafana on the Debian lab VM.
   - A marker silence in Alertmanager's volume survived each step:
     - **Upgrade:** a new bundle copied beside the running one, checked, and started from there.
     - **Rollback:** the previous directory started again.
     - **Restore:** the volume backed up with `tar` in a throwaway container, deleted (the silence was gone), then restored (it was back).
   - Alerts and the Watchdog reached the bridge over the tailnet.
   - The run found that a password file made owner-only (`chmod 600`, which this plan's NAS instructions had said) leaves the service, which doesn't run as root, unable to read it. Alertmanager was unhealthy and couldn't sign in to the bridge. `check.sh` now reads each password file as the service's user and refuses to start the bundle, and the bundle's README says to lock the directory instead. The QNAP tolerated it, probably because of how its shared folders handle file ownership.

   Phase 4 is complete.
5. **The docs:** **Done** (2026-12-16). The READMEs had been rewritten phase by phase. This phase removed the last mentions of the monitoring server as a root Docker host (auditd, backup, base, firewall, logging, sbom_scan), wrote the worked example ([docs/examples/home-nas.md](../examples/home-nas.md)) and marked podman-plan §4.8 done. The list as planned:
   - The monitoring_server README rewritten. Its "Docker, not Podman" and "Alert delivery cannot report its own failure" trade-offs go.
   - The projects README: the new fields, and the monitoring server line under Trade-offs removed.
   - **A worked example, `docs/examples/home-nas.md`:** monitoring and restic storage on a home NAS, in both forms (a hardened VM, or the NAS's containers). It covers the VPN, the bundle, the heartbeat, NAS snapshots and the copy away from home, and the upgrade and recovery steps of §3.7, including restoring a cloud host with the NAS gone.
   - CLAUDE.md's docker role line, without the monitoring server.
   - A CHANGELOG entry, and [podman-plan.md](podman-plan.md) §4.8 marked done.

## 9. Rejected

- **A rootful Podman for the stack.** It's a root engine again, with netavark writing its own firewall rules beside UFW ([P1](podman-plan.md#6-decisions-2026-10-12)).
- **Host networking for the three.** Each would see every loopback service on the host, which the projects role refuses for good reason.
- **Prometheus scraping the exporters of other hosts through `host-loopback`.** Its traffic to other hosts already leaves as its account, which the egress rule can name. Only this host's exporter needs loopback.
- **Translating the stack to Quadlet units.** The projects role runs Compose files on both engines, and the samples should run with `docker compose` elsewhere.
- **Links between hosts without a VPN** (TLS and the web password only). The VPN already carries the scrapes on a VPN deployment, and an outside site usually sits behind NAT with a changing address that a firewall rule can't name.
- **Alertmanager mailing from an outside site itself** (its own `email_configs`). That would be a second mail path with mail credentials on the NAS, and alerts that skip `host-alert`'s record. Alerts from an outside site go through a bridge on a provisioned host.
- **The playbook managing the NAS over SSH.** DSM and QTS are not supported targets: neither promises the Python Ansible needs, and firmware updates replace what a role would change. The bundle needs only Compose on the NAS.
- **Leaving the role's own Compose stack and only switching its engine.** It would keep the role's second copy of the projects machinery (images, updates, accounts, health), which is what makes it the odd one out.
