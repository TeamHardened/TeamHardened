# Plan: the monitoring server as rootless projects

**Status:** proposed (2026-12-13). Not built. It carries out the `monitoring_server` row of [the Podman plan's Phase 3](podman-plan.md#48-everything-else-that-touches-docker), and replaces the Docker parts of [the monitoring plan](monitoring-plan.md) (M1–M5 still hold).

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

One directory per service, not one stack, so that each runs as its own project and account. Each follows [Writing Compose files for a rootless host](../../roles/projects/README.md#writing-compose-files-for-a-rootless-host). It keeps today's container hardening (read-only root, `cap_drop: [ALL]`, no new privileges, CPU, memory and process limits, a health check, a tmpfs `/tmp`), with one service and no Compose network. Configuration and passwords are Compose `configs:` and `secrets:` whose `file:` points at the `.example` files, so `docker compose up` works on any machine as it stands. On this host the projects override replaces those sources with the files the host provides (F1, F3), as it does for generated secrets today. Like every sample, each one is also a BunkerWeb template (§3.5).

The samples alone are a working monitoring stack for someone running Compose elsewhere. On a host this playbook provisions, the `monitoring_server` role supplies what only the inventory knows (§3.3).

**Images stay pinned by digest** (`<tag>@sha256:…`), as now: the monitoring server holds every host's scrape password, so its images change only when a reviewed playbook update changes the pin. `ci/check-image-digests.sh` and the Trivy scan read the samples' Compose files instead of the role's vars. The updater still runs these projects, so a playbook update that changes a pin is applied under health checks and rolled back if the new release fails.

### 3.2 Generic project features

Every feature below is a `projects` entry field, so any project can use it. The monitoring role sets the fields on its own entries (§3.3). Each line names the code it extends.

**F1. Configuration files from the host** (`configs`). The host renders a file and validates it before the live copy is replaced. The project reads it as a Compose config, and is reloaded or restarted when it changes.

```yaml
configs:
  - name: prometheus.yml            # the Compose config of that name, in the project's file
    content: "{{ … }}"              # or src: <path in the inventory directory>, rendered as a template
    service: prometheus             # which service reads it: for the check and the reload
    check: [promtool, check, config, /check/file]   # run in that service's verified image
    on_change: reload               # reload (SIGHUP) | restart | none
```

- **Where it lives.** It is written root-owned beside the generated secrets in the account's private home (`project-configs/`), labelled for containers on SELinux hosts (as `project-secrets/` is). It is readable inside the container the way generated secrets are, never writable by the account.
- **The check.** The check runs the service's own verified image as the project's account, with no network, a read-only root and no capabilities, against the new file mounted read-only (`projectctl check <project> <service> …`). Only a file that passes replaces the live one. This is today's `promtool`/`amtool` validation, made generic. A rule file with a typo fails the run and never reaches the running Prometheus.
- **The reload.** `projectctl signal <project> <service> HUP`, or a restart of the service through projectctl.
- **Extends:** the override's secret mapping ([projectctl override](../../roles/projects/files/projectctl.py#L378 "§doc projects.override")), [generated secrets](../../roles/projects/tasks/accounts.yml#L96 "§doc projects.secrets") and [SELinux labels](../../roles/projects/tasks/selinux.yml#L2 "§doc projects.selinux").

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
  - **Podman:** the service runs on `pasta` with one `-T` forward per linked port, as the WAF does, and `host-loopback` is `127.0.0.1`.
  - **Rootless Docker:** the account's daemon maps the host's loopback, as it does for the WAF, and `host-loopback` is `10.0.2.2`.
- **What the playbook refuses:** a consumer service that has a Compose network of its own (pasta mode cannot join one), a linked port the consumer itself listens on, and a link to a project not on this host.

**F3. Secrets from the inventory** (`secrets: [{name, value}]`). A secret whose value the deployment provides (from the vault), next to the generated ones. It is written by root with `no_log`, and rewritten when the value changes, unlike a generated secret. That's needed for Grafana's admin password (`vault_monitoring_grafana_admin_password`) and the scrape password. It also suits the samples that take an outside credential (Mattermost's SMTP password, for example) without `put-secret` by hand. **Extends:** [generated secrets](../../roles/projects/tasks/accounts.yml#L96 "§doc projects.secrets").

**F4. Keeping data when a project is removed** (`keep_data_on_removal: true`). Today a removed project loses its account and home, volumes included. With this field set, the service and its configuration go, but the account (locked) and its home stay, so a project added back finds its volumes. `projects_purge_kept_data: [<name>]` deletes them. The monitoring role sets it, keeping today's promise that metrics history, Grafana's database and silences survive turning monitoring off and on (`monitoring_server_data_purge_enabled`). **Extends:** [removing a project](../../roles/projects/tasks/remove.yml#L2 "§doc projects.remove").

**F5. Admins through an SSH tunnel** (`admin_ports: [3000]`). A loopback port that superusers may reach, as well as the linked accounts. An SSH tunnel's connection is made by the admin's own session process, so the guard admits the superusers' group (`-m owner --gid-owner <group> --suppl-groups`), and project-admins of the project when it has some. Without it, a guarded port would refuse the tunnel. Unguarded loopback ports (the default for a project that is not linked) are unchanged.

### 3.3 What the monitoring_server role becomes

It adds the three projects as **internal projects**, the way the bunkerweb role adds the WAF ([projects/tasks/waf.yml](../../roles/projects/tasks/waf.yml#L17 "§doc bw.project")). It keeps what only it knows: the targets, rules, passwords and the bridge. Nothing in the deployment's `projects` list is needed; `monitoring_enabled` and the `[monitoring_server]` group stay the only switches.

| Project | From | `configs` (F1) | `secrets` | `connects_to` (F2) | egress | published |
|---|---|---|---|---|---|---|
| `monitoring-prometheus` | `samples/monitoring/prometheus` | `prometheus.yml`, `rules/*.yml`, `web-config.yml`, `ca.crt` (TLS mode); checked with `promtool`, reload on change | `web_password` (generated), `scrape_password` (F3) | alertmanager 9093; this host's exporter (§3.4) | the exporter port to each target's address only; no DNS | `127.0.0.1:9090` (Grafana; admins, F5) |
| `monitoring-alertmanager` | `samples/monitoring/alertmanager` | `alertmanager.yml`, `web-config.yml`; checked with `amtool`, reload on change | `web_password`, `bridge_token` | the alert bridge (§3.4) | none, no DNS | `127.0.0.1:9093` (Prometheus, Grafana) |
| `monitoring-grafana` | `samples/monitoring/grafana` | provisioning, the starter dashboard; restart on change | `admin_password` (F3), `web_password` | prometheus 9090, alertmanager 9093 | none, no DNS | `127.0.0.1:3000` (admins, F5; the WAF, §3.5) |

- **One password, three copies.** The `web_password` is generated once by the role and given to each project as an inventory secret (F3), as one value. A generated secret is per project, so it can't be shared.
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

## 6. Decisions to make

- **D1. Three projects or one?** Proposed: **three**. One project with three services would keep a Compose network between them and need no links (F2), but all three would share one account and one egress list: Grafana would get Prometheus' way out to every exporter, and today's per-container accounts would be lost.
- **D2. Grafana behind the WAF: allowed, and from where?** Proposed: allowed, off by default, with a warning on every run. A monitoring server usually serves no public site, so the WAF would open 80/443 to the internet for Grafana alone. **A generic WAF option would narrow that:** `bunkerweb_interfaces: [tailscale0]`, the WAF's public ports opened on those interfaces only, like `public_ports[].interfaces`. That puts Grafana on the VPN, behind the WAF, and suits any internal site. Without it, Grafana's login page faces the internet, with the WAF's rate limit and Grafana's password in front.
- **D3. Generated secrets shared between projects?** F3 handles `web_password` as an inventory secret the role generates. A generic "shared secret" between projects would be neater, but nothing else needs it yet. Proposed: not now.
- **D4. Keep data on removal (F4) for every project?** Proposed: off by default, as now. The README already tells people to export first, and a kept home keeps a locked account and its ID range.

## 7. To check before building (on the lab VMs, one per distribution)

1. **Chained links on pasta.** Each check runs with egress closed, on each distribution:
   - Grafana (pasta, `-T 9090,9093`) reaches Prometheus and Alertmanager, each published on `127.0.0.1` by another account.
   - The owner guards refuse a third account, its containers and an admin without the group.
2. **An SSH tunnel through an F5 guard.** `ssh -L 3000:127.0.0.1:3000` works for a superuser and fails for a project-admin of another project. This confirms the tunnel's connection is owned by the admin's session, and that `--suppl-groups` matches the superusers' group.
3. **Configs read by a non-root container user.** Prometheus runs as `nobody` inside the container, which maps to a subordinate ID, not the account. It must read files root renders, on SELinux enforcing (Rocky, Leap) and AppArmor (Ubuntu), the way it reads generated secrets.
4. **node_exporter with two listen addresses** (VPN address and `127.0.0.1`) at the version each distribution gets.
5. **The bridge on loopback.** Alertmanager on pasta (`-T 9095`) reaches the socket-activated bridge. The owner guard refuses every other account, and the alert reaches email and chat.
6. **Reloads.** `projectctl signal … HUP` reloads Prometheus and Alertmanager under rootless Podman and rootless Docker. A configuration that fails the check leaves the running service untouched.

## 8. Phases

1. **Generic features, F1–F5,** in the projects role, each with a Molecule assertion in the `podman` scenario and the rootless Docker one. Each is a plain project feature with its own CHANGELOG entry and a section in the projects README.
2. **The three samples,** with READMEs and templates, run as ordinary projects in a Molecule scenario (like `first_site`).
3. **The monitoring_server role as a provider of internal projects,** the bridge and self-scrape on loopback, and `docker_rootful` without its monitoring clause. The `monitoring_server` Molecule scenario moves from Docker-in-Docker to the Podman scenario's systemd containers and keeps its checks: healthy services, every target scraped, an alert to email and chat, removal with data kept.
4. **Lab runs** on the four distributions (§7 first), then the docs:
   - The monitoring_server README rewritten. Its "Docker, not Podman" trade-off goes.
   - The projects README: the new fields, and the monitoring server line under Trade-offs removed.
   - CLAUDE.md's docker role line, without the monitoring server.
   - A CHANGELOG entry, and [podman-plan.md](podman-plan.md) §4.8 marked done.

## 9. Rejected

- **A rootful Podman for the stack.** It's a root engine again, with netavark writing its own firewall rules beside UFW ([P1](podman-plan.md#6-decisions-2026-10-12)).
- **Host networking for the three.** Each would see every loopback service on the host, which the projects role refuses for good reason.
- **Prometheus scraping the exporters of other hosts through `host-loopback`.** Its traffic to other hosts already leaves as its account, which the egress rule can name. Only this host's exporter needs loopback.
- **Translating the stack to Quadlet units.** The projects role runs Compose files on both engines, and the samples should run with `docker compose` elsewhere.
- **Leaving the role's own Compose stack and only switching its engine.** It would keep the role's second copy of the projects machinery (images, updates, accounts, health), which is what makes it the odd one out.
