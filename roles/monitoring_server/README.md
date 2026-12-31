# Role: monitoring_server

![Layer: detection](../../docs/diagrams/layer-detection.svg)

## In one sentence

The monitoring server collects every host's metrics, keeps their history, and emails and posts an alert when a disk fills, a service fails or a host stops answering: Prometheus collects and decides, Alertmanager groups and routes, Grafana draws.

**Assumes:** [monitoring_exporter](../monitoring_exporter/README.md) on every host, and a rootless Compose host here ([projects](../projects/README.md), `container_platform: podman` or `docker`). **Builds on:** the base role's `host-alert`, [logging](../logging/README.md) and [webhook](../webhook/README.md), through which its alerts leave. Runs on the hosts in the `[monitoring_server]` inventory group when `monitoring_enabled` is on.

## Concepts

### Collect, decide, tell

<details>
<summary>The monitoring stack and its exits</summary>

On the monitoring server, Prometheus, Alertmanager and Grafana run as three rootless projects, each in its own unprivileged account, read-only, with no capabilities, from an image pinned by digest. They reach one another only through links on 127.0.0.1, which the firewall opens to the linked account alone. Only Prometheus’ account may send anything out: to node_exporter on each host, over the VPN or over HTTPS with a password and the monitoring CA. Alertmanager hands alerts to the alert bridge, a sandboxed host service on 127.0.0.1 that accepts only Alertmanager’s account with its token and raises them through host-alert and syslog, the host’s one alert path to email and chat. Admins reach Grafana and Prometheus on 127.0.0.1 through an SSH tunnel, with passwords.

</details>

![The monitoring stack and its exits](diagrams/stack.svg)

**Prometheus** scrapes each host's exporter every 30 seconds, stores the numbers, and evaluates **alert rules** ("disk more than 90 % full for 10 minutes"). A firing rule goes to **Alertmanager**, which groups related alerts and repeats them at a sensible pace. **Grafana** draws the history for a person to look at. None of them sends email itself: alerts leave through the same path as every other alert on the server.

### Three projects, written for you

The three are the [monitoring samples](../../samples/monitoring/README.md), run as the projects `monitoring-prometheus`, `monitoring-alertmanager` and `monitoring-grafana`. You don't list them in `projects`: [the common role derives them](../common/vars/main.yml#L184 "§doc mon.projects") on the monitoring server, and the projects role runs them like any other, with the same isolation, updates, backups and checks. This role adds what only it knows: the scrape targets from the exporters' records, Prometheus' and Alertmanager's configuration, and the alert bridge. Their names, and the alert bridge's port, are [kept for it](../projects/tasks/validate.yml#L140 "§doc projects.reserved").

### One host or several

Each host in `[monitoring_server]` runs the services in its [`monitoring_services`](../common/defaults/main/monitoring.yml#L54 "§doc mon.services-setting") (all three when it doesn't say). Most deployments put all three on one host. Spreading them out is useful, for example, when Grafana should live on a host where admins already work, or when two Prometheus servers should watch each other's hosts. Between them, the hosts must run at least one Prometheus, exactly one Alertmanager and at most one Grafana. Services on different hosts reach each other over the VPN, which both hosts must share.

### Outside sites

A service can also run at an **outside site**: a machine the playbook doesn't provision, such as a home NAS with its own container app. You list it in [`monitoring_outside_sites`](../common/defaults/main/monitoring.yml#L79 "§doc mon.sites-setting") with its VPN address and its services, which count with the hosts'. The run can't change that machine, so it writes a **bundle** on the controller instead, under `.monitoring-sites/<site>/` in the deployment directory. You copy the bundle to the site and start it with Docker Compose. Its `README.txt` has the steps.

The bundle runs the same samples, with the same pinned images and container hardening, and the configuration the hosts get. It can't carry what the playbook does on a host: no account per service, no firewall rules, no automatic updates or rollback. The NAS runs a root Docker daemon on firmware this project doesn't harden. Where the NAS can run a virtual machine, a provisioned VM on it is the better choice, with the whole design. [A home NAS](../../docs/examples/home-nas.md) works through both forms, with the backups beside the monitoring.

### More databases for Grafana

Grafana can chart more than Prometheus: measurements a project keeps in PostgreSQL, such as the pings, SNMP values and sensor readings that the [Node-RED sample 🡽](https://codefloe.com/TeamHardened/node-red) writes to the [TimescaleDB sample](../../samples/timescaledb/README.md). You list each database in [`monitoring_grafana_postgres_sources`](../common/defaults/main/monitoring.yml#L102 "§doc mon.postgres-setting"), with the project that runs it, its host if that isn't Grafana's, and a role that may only read:

```yaml
monitoring_grafana_postgres_sources:
  - name: Network and sensors
    project: timescaledb
    host: mon1                         # leave it out when Grafana runs on the database's host
    database: metrics
    user: reader
    password_var: vault_timescaledb_reader_password
```

The database stays an ordinary project, in the host's `projects`, and the run does the rest: it [links Grafana to it](../common/vars/main.yml#L149 "§doc mon.postgres") as one project links to another (over the VPN when it runs on another host, which must run Podman), mounts the password into Grafana from the vault as a secret, and [adds a data source](templates/grafana-datasources.yml.j2#L51 "§doc mon.postgres-sources") that can't be changed in the web interface. A database removed from the list leaves Grafana too.

The role must only read. Grafana runs whatever SQL a dashboard holds, so with a role that may write, anyone who may edit a dashboard could change or delete the measurements. The sample's `reader` is read-only, and each of its queries ends after 60 seconds.

### Dashboards and alert rules of your own

Dashboards made by hand in Grafana's web interface drift from what you keep, and alert rules on a database's measurements (a room too warm, a website slow, fewer orders than usual) have no file to live in. Keep both in the deployment instead, in a folder named by [`monitoring_grafana_files`](../common/defaults/main/monitoring.yml#L128 "§doc mon.grafana-files-setting") (`.grafana`: Ansible reads any folder in the deployment whose name has no leading dot as inventory, and warns about each file in it):

```text
inventories/<name>/.grafana/
├── dashboards/sales.json      # Grafana: Share → Export, without "Export for sharing externally"
└── alerting/home.yml          # Grafana: Alerting → Alert rules → Export, as YAML
```

The run [checks each file](tasks/validate.yml#L199 "§doc mon.grafana-files-check") before it reaches the host: a file Grafana can't provision would stop it from starting, and a dashboard with another one's `uid` would replace it without a word. The dashboards appear read-only in their own folder (`monitoring_grafana_files_folder`), like the role's own, so a change is a commit in the deployment. A dashboard removed from the folder leaves Grafana; an alert rule removed from its file stays in Grafana until a `deleteRules` entry names it, which is how Grafana's provisioning works.

**Grafana's alerts take the one path every alert takes.** Grafana [sends them to the deployment's Alertmanager alone](tasks/grafana_admin.yml#L53 "§doc mon.grafana-alertmanager"), never to its built-in one, which could only send mail from Grafana itself. Alertmanager [groups them by name](templates/alertmanager.yml.j2#L49 "§doc mon.routing-grafana"), not by host, and hands them to the alert bridge like any other alert. Give each rule a `severity` label (`critical`, `warning` or `info`). With alert rules in the folder, Grafana also fires a [Watchdog of its own](templates/grafana-watchdog.yml.j2#L2 "§doc mon.grafana-watchdog"), and [the heartbeat](#the-heartbeat) waits for it as for each Prometheus' Watchdog: when Grafana stops evaluating its rules, the pings stop.

### Alerts for other people

The admins get the host's alerts. A rule of your own can be for other people: the team that runs a room hears that it is too warm, the shop's staff that orders have stopped, and neither needs the admins' failed logins. Name each such team in [`alert_groups`](../common/defaults/main/alerting.yml#L39 "§doc alert.groups-setting"), with its addresses, its chat channels and the severity from which each is told, and give its rules the label `notify: <name>`:

```yaml
alert_groups:
  - name: operators
    email: [operations@example.com]
    alert_level: critical              # by email: only what can't wait
    webhooks:
      - name: "Slack #operations"
        url: "{{ vault_webhook_url_operators }}"
        type: slack
        alert_level: warning           # in the channel: warnings too
```

**A group's alerts reach that group alone**: never the admins' email or their `webhook_targets`. Alertmanager groups alerts by the label too, so one notification is for one group. The bridge [names the group](files/monitoring-alert-bridge.py#L203 "§doc mon.bridge-groups"), never an address, both in its mail job and at the head of its syslog lines. `host-alert` [looks up the group's addresses](../base/templates/host-alert.j2#L147 "§doc base.host-alert-groups"), the mailer [leaves out what is below the group's `alert_level`](../logging/files/host-alert-mail.py#L342 "§doc logging.alert-groups"), and the webhook role [posts the lines to the group's channels only](../webhook/templates/syslog-ng-webhook-confd.conf.j2#L478 "§doc webhook.monitoring-groups"). So a bridge taken over can still mail only the admins and the groups you listed. A label that names no group reaches the admins, with a line saying so: a typo can't lose an alert. Only alerts through Alertmanager can name a group. The host's own alerts (scans, logins, its disks) always go to the admins.

With `alert_email_source: collector` the collector does the mailing, from its own configuration: with the [syslog-collector sample](../../samples/syslog-collector/README.md) v1.1.0 or later, copy each group's lines (`ALERT_GROUPS`, `ALERT_TO_GROUP_<name>`, `ALERT_LEVEL_GROUP_<name>`) from `/etc/host-alert.conf` on a host into its `alert-mail.conf`. Until then a group's emails reach the admins; its chat posts leave from the hosts either way.

### Signing in to Grafana with your single sign-on

Grafana's admin account is one password for everyone who uses it, and Grafana can't tell them apart. With an identity provider, such as the Keycloak sample ([samples/README.md](../../samples/README.md)), each person signs in as themselves, with their own password and one-time code or through your Google or Microsoft accounts, and their groups there decide their role in Grafana. You give the provider in [`monitoring_grafana_sign_in`](../common/defaults/main/monitoring.yml#L158 "§doc mon.grafana-sign-in-setting"), and Grafana's address in [`monitoring_grafana_url`](../common/defaults/main/monitoring.yml#L142 "§doc mon.grafana-url-setting"), with its own WAF site in `monitoring_grafana_waf` if people should reach it without a tunnel:

```yaml
monitoring_grafana_url: https://grafana.example.org
monitoring_grafana_waf: {server_names: [grafana.example.org], networks: [tailscale]}
monitoring_grafana_sign_in:
  issuer: https://sso.example.org/realms/staff
  project: sso                       # the Keycloak sample's projects entry
  port: 8180
```

and in the vault `vault_sso_client_grafana`, the secret the provider's entry gives its `grafana` client too. The run [writes Grafana's sign-in](templates/grafana.ini.j2#L23 "§doc mon.grafana-oidc") into `grafana.ini`:

- **Who gets which role:** `grafana-admins` Admin, `grafana-editors` Editor, `staff` Viewer, by default, at every sign-in, so a change of groups at the provider counts at the person's next sign-in. Someone in none of them is refused, rather than let in as a Viewer.
- **The browser only carries a code.** The person signs in on the provider's page; Grafana then fetches who they are from the provider itself, through a link to its loopback port, as it reaches Prometheus. Grafana's account still sends nothing out, so a sign-in through a provider on your network works while the internet is down. PKCE ties the code to the browser that asked for it.
- **The admin account stays**, with its password from the vault: the way in while the provider is down or misconfigured. Keep that password for that day.

The [checks](tasks/validate.yml#L299 "§doc mon.grafana-sign-in-check") refuse a sign-in without its secret, or with groups or addresses that would not fit in Grafana's file.

### The heartbeat

Alerting can't report its own failure: a dead monitoring host, a stopped Alertmanager, a NAS that's offline and a stuck mail queue all look like silence, just like a quiet night. So the deployment tells an **outside check service** every 5 minutes that alerting works, and that service, which notices silence, tells you on its own channel (its email, an app) when the messages stop.

The proof is the `Watchdog` alert, which every Prometheus fires all the time. Alertmanager passes it to the alert bridge every few minutes, and the bridge notes the time. Beside the bridge, `monitoring-heartbeat.timer` pings the check service only when every Prometheus' Watchdog (and Grafana's, when it has [alert rules of yours](#dashboards-and-alert-rules-of-your-own)) arrived in the last 10 minutes and the mail queue holds nothing stuck for over an hour. One ping therefore covers Prometheus, its rules, Alertmanager, the bridge, the mail queue and the VPN between them. The ping is a bare request: the service learns when your pings arrive, and nothing about your hosts.

The check service must not depend on anything it watches: not on a monitored host, and its notices must not go through your mail relay. [Healthchecks.io 🡽](https://healthchecks.io/) (open source, with a free tier) is one choice, or run one yourself at another provider. Create a check with a **period of 5 minutes and a grace time of 10**, and give the playbook its ping URL: the first run asks for it, and it's kept in the vault as `vault_monitoring_heartbeat_url`, since anyone holding it could send pings that hide an outage. [`monitoring_heartbeat_enabled: false`](../common/defaults/main/monitoring.yml#L191 "§doc mon.heartbeat-setting") turns it off, and every run then warns.

### A target worth protecting

This server knows the scrape password of every host and holds a map of the whole fleet, and anyone who can reach Alertmanager can **silence alerts** before doing something noisy. So each of the three runs in its own unprivileged account with no root daemon anywhere, its web interface listens on `127.0.0.1` only and asks for a password, and the firewall lets only the projects linked to it, the admins and root connect. Only Prometheus' account may send anything out, and only to the exporters' port.

### Alerts through one door

Alertmanager hands each notification to the **alert bridge**, a small sandboxed service on the host, which raises it with `host-alert` (email, and the saved report) and logs it for the webhook role (chat). The server gets no second mail path, no SMTP listener and no mail credentials.

## How this project hardens it

### Security threats addressed

| Threat | Mitigation in the code |
|---|---|
| A bug in Prometheus, Alertmanager or Grafana taking the host | [each service a rootless project in its own account](../common/vars/main.yml#L184 "§doc mon.projects"), read-only and without capabilities ([the samples](../../samples/monitoring/README.md#what-is-hardened-and-why)) |
| A tampered image | images pinned by digest in the samples' Compose files and `ci/image-digests.lock` |
| Web interfaces reached by another local account, or alerts silenced | `127.0.0.1` only, guarded per account by the firewall, and [a password on every request](tasks/password.yml#L15 "§doc mon.secrets") |
| A compromised service moving sideways or exfiltrating | links to the other two only; no egress and no DNS but Prometheus' to the exporters |
| A broken configuration silently stopping alerting | [every file checked before it is used](tasks/render.yml#L13 "§doc mon.validated"); [rules that watch the stack itself](templates/rules/stack.yml.j2#L16 "§doc mon.rules-stack") |
| A fake or flooding alert source | [the bridge listens for Alertmanager only](templates/monitoring-alert-bridge.socket.j2#L27 "§doc mon.bridge-socket"), [with a token, in a sandbox](templates/monitoring-alert-bridge@.service.j2#L18 "§doc mon.bridge-sandbox"), [and a firewall guard](../projects/tasks/firewall.yml#L80 "§doc projects.host-service-guards") |
| Alert mail sent anywhere else | [every alert to the bridge](templates/alertmanager.yml.j2#L22 "§doc mon.routing"), which [raises it with host-alert](tasks/bridge.yml#L36 "§doc mon.bridge") |
| A dashboard changing or deleting a database's measurements, or its password in a file | [a role that only reads, the password as a secret](tasks/validate.yml#L128 "§doc mon.postgres-check") |
| A Grafana admin password that no longer matches the vault | [set back to the vault's on every run](tasks/grafana_admin.yml#L18 "§doc mon.grafana-admin") |
| Metrics and the shared password crossing the internet between monitoring hosts | [services on different hosts linked over the VPN only](tasks/validate.yml#L71 "§doc mon.placement-check") |
| Alerting stopping without a word (a dead host, a stuck mail queue, a site offline) | [the heartbeat](tasks/heartbeat.yml#L14 "§doc mon.heartbeat"): an outside check service misses its pings and tells you |
| A forgotten monitoring server | [removed](tasks/main.yml#L71 "§doc mon.disable") when the host leaves the group or a service moves away |

### Security measures in detail

<details id="the-projects">
<summary><strong>The projects</strong></summary>

> **Three rootless projects, each in its own unprivileged account with its own subordinate IDs, read-only, with no capabilities and no new privileges.**
>
> | Project | Image | Links to | Admin port | Egress |
> |---|---|---|---|---|
> | `monitoring-prometheus` | `prom/prometheus` (distroless) | Alertmanager | `127.0.0.1:9090` | the exporters' port |
> | `monitoring-alertmanager` | `prom/alertmanager` | (the alert bridge) | — | — |
> | `monitoring-grafana` | `grafana/grafana` | Prometheus, Alertmanager | `127.0.0.1:3000` | — |
>
> A process that escapes its container is an account that owns nothing but its own data. Their configuration is written by root into each project's configuration directory and mounted read-only. None of them may use DNS.
>
> Each project clones the monitoring sample's repository and runs its service's own Compose file. The host stays on the release this playbook pins, because the role writes the configuration from the playbook's copy of that release (`samples/monitoring`, which the control node needs checked out). To run a fork, set `monitoring_server_repo` to its URL and `monitoring_server_repo_branch` to the branch or tag to follow; its files must still fit the role's configuration.
>
> **In the code:** [the entries](../common/vars/main.yml#L184 "§doc mon.projects"), [the repository](../common/defaults/main/monitoring.yml#L66 "§doc mon.repo-setting"), [the configuration](tasks/render.yml#L13 "§doc mon.validated").

</details>

<details id="placement">
<summary><strong>Services on several hosts</strong></summary>

> **A service on another host is reached over the VPN, by the same name, and only by the project linked to it.**
>
> [The common role works out](../common/vars/main.yml#L52 "§doc mon.placement") which host runs each service and which links that makes: each Prometheus to the Alertmanager, Grafana to its own host's Prometheus (or else the first one) and to the Alertmanager. A link on one host stays on its loopback. A link to another host is a [link over the VPN](../projects/README.md#links-to-another-host-over-the-vpn): the provider publishes the port on its VPN address too, and the firewall admits only the linked host there and, on that host, only the linked project's account. Both hosts need the same VPN, and the provider must run Podman. The password the services share is therefore [generated once on the controller](tasks/password.yml#L15 "§doc mon.secrets"), beside the monitoring CA, so every host presents the one the others check.
>
> The exporters admit only the hosts that run Prometheus. The alert bridge runs beside Alertmanager, and is removed from a host that no longer runs it.
>
> A service that moves to another host starts there with no history. Its data stays, locked, on the old host until `monitoring_server_data_purge_enabled` deletes it.
>
> **In the code:** [the placement](../common/vars/main.yml#L52 "§doc mon.placement"), [its checks](tasks/validate.yml#L71 "§doc mon.placement-check").

</details>

<details id="the-bundle">
<summary><strong>An outside site's bundle</strong></summary>

> **One Compose project per site, written privately on the controller, checked before it starts, and reached over the VPN only.**
>
> The bundle holds:
>
> - `compose.yml`, which includes each service's sample unchanged.
> - Beside each sample, a `site.yml` that adds what the site needs.
> - The rendered configuration.
> - The passwords, in plain text.
> - `check.sh` and `README.txt`.
>
> The directory is `0700`, and a `.gitignore` keeps it out of the deployment's repository.
>
> - **Network.** The site's services reach each other on an internal network, with no route out. A service joins a second network only if it must reach another place, or be reached from one. Its port is published on the site's VPN address alone; Grafana's is too, for the admins on the VPN.
> - **Links.** A service that links to a host reaches it by the same name it uses on a host, at that host's VPN address.
> - **Alerts.** A site's Alertmanager sends to the alert bridge of its `alert_bridge_host`. For it, that bridge listens on its own VPN address, and only there. The socket's IP filter and a firewall rule admit only the site's address, and the token still applies. The site holds no mail credentials.
> - **Who scrapes.** The exporters admit a site's Prometheus at its VPN address. A site can't scrape a TLS-mode exporter, so it may run Prometheus only when every host is on the VPN.
> - **Checks.** Each file with a check is checked in its service's image before it is written, on a host that runs the same service. `check.sh` checks every file again on the site, in the image the bundle runs, before `docker compose up` replaces what runs there. That is the only check for a service that runs at the site alone.
> - **Previous bundle.** A bundle that changed replaces the old one, which is kept as `<site>.previous` for a rollback. The project is always named `monitoring`, so both directories use the same data volumes.
>
> **In the code:** [the sites, checked](tasks/validate.yml#L91 "§doc mon.sites-check"), [the bundle](tasks/sites.yml#L26 "§doc mon.sites"), [the bridge for a site](tasks/bridge.yml#L130 "§doc mon.bridge-site").

</details>

<details id="scraping">
<summary><strong>Scraping the hosts</strong></summary>

> **The targets come from the records each exporter writes on the controller, limited to hosts still in the inventory.**
>
> A `--limit` run therefore keeps every host, and Tailscale addresses (known only from facts) are remembered. VPN targets are scraped over plain HTTP inside the tunnel; TLS targets with the monitoring CA (no public CA trusted) and the scrape password. Every host appears as `instance="<inventory name>"`. Egress filtering lets Prometheus' account reach each exporter's port, at its address where the record holds one.
>
> **In the code:** [the targets](tasks/targets.yml#L35 "§doc mon.targets").

</details>

<details id="scraping-the-monitoring-host-itself">
<summary><strong>Scraping the monitoring host itself</strong></summary>

> **Prometheus reaches this host's exporter on its loopback, and the firewall opens that port there to Prometheus' account alone.**
>
> The exporter is a host service for one project: Prometheus asks for `host-loopback`, its engine's network helper connects to `127.0.0.1` as the project's account, and the firewall's owner guard refuses every other account but root. In the VPN modes the monitoring server's exporter also listens on `127.0.0.1` for this. In TLS mode the certificate is checked for the host's recorded address.
>
> **In the code:** [the exporter side](../monitoring_exporter/tasks/transport.yml#L193 "§doc mexp.loopback"), [the guard](../projects/tasks/firewall.yml#L80 "§doc projects.host-service-guards").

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
> | `Watchdog` | always: the proof that alerting works, for [the heartbeat](#the-heartbeat) (never emailed) | none |
>
> A critical alert hides the warning of the same alert. If alert delivery itself is broken, the alerts about it cannot be delivered either: they remain in Grafana and Prometheus, and the bridge logs every failure.
>
> **Configurable:** `monitoring_alert_*`. **In the code:** [host rules](templates/rules/node.yml.j2#L20 "§doc mon.rules-node"), [stack rules](templates/rules/stack.yml.j2#L16 "§doc mon.rules-stack").

</details>

<details id="alert-bridge">
<summary><strong>The alert bridge</strong></summary>

> **A socket-activated host service turns each Alertmanager notification into a `host-alert` email and syslog lines for chat.**
>
> It listens on `127.0.0.1`, where the firewall lets only Alertmanager's account and root connect and systemd's IP filter drops any other address, and it asks for the password the three share as a bearer token; requests are limited in size and time. It writes one `monitoring-alert` syslog line per alert, at the alert's severity, for the webhook role, and queues one mail job that a second service raises with `host-alert` (sender and recipients come from `host-alert`, never from the request). The request handler runs with no network of its own and no capabilities (`systemd-analyze` 0.2, "SAFE"); mail is a separate service because Postfix's `postdrop` needs what that sandbox forbids.
>
> **In the code:** [the bridge](tasks/bridge.yml#L36 "§doc mon.bridge"), [the socket](templates/monitoring-alert-bridge.socket.j2#L27 "§doc mon.bridge-socket"), [the sandbox](templates/monitoring-alert-bridge@.service.j2#L18 "§doc mon.bridge-sandbox"), [Alertmanager's routing](templates/alertmanager.yml.j2#L22 "§doc mon.routing").

</details>

<details id="heartbeat">
<summary><strong>The heartbeat</strong></summary>

> **The ping leaves only when the whole alert path works, and carries nothing but itself.**
>
> Alertmanager sends `Watchdog` to the bridge's `/heartbeat` (with the same token as every alert), one group per Prometheus, every 4 to 5 minutes. The bridge records the time per Prometheus, only for the Prometheus servers the deployment has, and only while its own mail path works: no job it couldn't raise, none waiting over 10 minutes. Every 5 minutes `monitoring-heartbeat.service` checks those records and Postfix's queue as root, in a sandbox, and skips the ping if anything is late, saying why in its journal. The ping runs as its own account without privileges, reads the URL from a credential systemd hands it (never a command line), follows no redirect and sends a bare `GET`. The firewall's [egress rule for it](../firewall/tasks/egress.yml#L475 "§doc firewall.egress-heartbeat") comes from the URL, as a webhook's does.
>
> **In the code:** [the heartbeat](tasks/heartbeat.yml#L14 "§doc mon.heartbeat"), [its two steps](templates/monitoring-heartbeat.service.j2#L16 "§doc mon.heartbeat-unit"), [Watchdog's route](templates/alertmanager.yml.j2#L36 "§doc mon.routing-watchdog").

</details>

<details id="validated-configuration">
<summary><strong>Every configuration checked before it is used</strong></summary>

> **Each file is checked with `promtool` or `amtool` in the service's own pinned image, with no network, before it replaces the live one.**
>
> A broken rule file therefore fails the run and never reaches the running Prometheus. After the projects start, the role checks that Grafana accepts the admin password from the vault, and sets it when it doesn't: Grafana reads its password file only when it creates its database.
>
> **In the code:** [the checks](tasks/render.yml#L13 "§doc mon.validated"), [Grafana's admin password](tasks/grafana_admin.yml#L18 "§doc mon.grafana-admin"), [the prerequisites](tasks/validate.yml#L9 "§doc mon.validate").

</details>

<details id="removal">
<summary><strong>Removal keeps the data</strong></summary>

> **When monitoring is off, the host leaves `[monitoring_server]` or a service leaves its `monitoring_services`, those projects stop and their services go, and so do the alert bridge and its copy of the password where Alertmanager went; the projects' accounts are kept, locked, with their data.**
>
> Metrics history, Grafana's database and Alertmanager's silences survive, so re-enabling continues where it left off. `monitoring_server_data_purge_enabled: true` deletes them too, irreversibly.
>
> **In the code:** [the removal](tasks/main.yml#L71 "§doc mon.disable").

</details>

## On your runtime

Each monitoring host needs a rootless Compose host: `container_platform: podman` (the default) or `docker`, where each service runs on its own account's engine as any project does. A `docker_root` host or a Kubernetes node is refused ([the prerequisites](tasks/validate.yml#L9 "§doc mon.validate")). A host whose Prometheus or Alertmanager another monitoring host links to must run Podman: a rootless Docker daemon cannot publish a port on the VPN address alone. The other hosts may run anything: they need only the exporter.

## Check it yourself

On the monitoring server (where the services are spread out, on the host that runs each):

1. **They run:**

   ```bash
   systemctl is-active project-monitoring-prometheus project-monitoring-alertmanager \
     project-monitoring-grafana monitoring-alert-bridge.socket monitoring-alert-mail.path
   ```

   `active` for each service the host runs, and for the last two beside Alertmanager. `sudo project-logs monitoring-prometheus` shows a project's log.

2. **Only loopback, only with a password:**

   ```bash
   sudo ss -ltn | grep -E ':(3000|9090|9093|9095) '
   curl -s -o /dev/null -w '%{http_code}\n' http://127.0.0.1:9090/api/v1/targets
   ```

   Every port on `127.0.0.1` only, and `401` (as an admin; any other account gets no answer at all).

3. **Every host is scraped** (on a Prometheus host, with the password from `monitoring-pki/web_password` on the controller):

   ```bash
   read -rsp 'Password: ' pw; echo
   curl -s -u "monitoring:$pw" \
     http://127.0.0.1:9090/api/v1/targets | python3 -c 'import json,sys
   for t in json.load(sys.stdin)["data"]["activeTargets"]: print(t["labels"]["instance"], t["health"])'
   ```

   Every host with `up`.

4. **Alerts that went out:**

   ```bash
   sudo journalctl -t monitoring-alert --since today --no-pager
   ```

5. **The heartbeat** (beside the alert bridge):

   ```bash
   systemctl list-timers monitoring-heartbeat.timer
   sudo journalctl -u monitoring-heartbeat --since -1h --no-pager
   ```

   A run every 5 minutes, and no "No heartbeat this time" line. The check service's page shows the pings arriving.

## Running it

### Enabling

1. Put the host in `[monitoring_server]`, give it `container_platform: podman` (the default) or `docker`, and set [`monitoring_enabled: true`](../common/defaults/main/monitoring.yml#L6 "§doc mon.enable-setting"). To spread the services over several hosts, put each in the group with its `monitoring_services` in its `host_vars`, and give them a VPN.
2. Create the [heartbeat](#the-heartbeat)'s check and have its ping URL ready. With monitoring on from the first run, the run that creates `secrets.yml` asks for the URL and generates Grafana's admin password and the exporters' scrape password into it (`ansible-vault view` shows them). On a deployment that already has a vault, add them yourself: `vault_monitoring_heartbeat_url`, `vault_monitoring_grafana_admin_password` (16+ characters) and, without a VPN, `vault_monitoring_scrape_password`; the run says which are missing before it changes anything.
3. Run the full playbook against all hosts, so every exporter has recorded its target. `--tags monitoring_server` and `--tags projects` each run both roles.

### Accessing Grafana and Prometheus

Both listen on the loopback of the host that runs each; use an SSH tunnel (`project-help` shows the command):

```bash
ssh -L 3000:127.0.0.1:3000 -L 9090:127.0.0.1:9090 admin@monitor01
# Grafana:    http://localhost:3000  (admin, vault_monitoring_grafana_admin_password)
# Prometheus: http://localhost:9090  (user "monitoring", password in monitoring-pki/web_password on the controller)
```

Grafana has the Prometheus and Alertmanager data sources (silence alerts during maintenance under Alerting → Silences), [your databases](#more-databases-for-grafana) and a **Hosts overview** dashboard.

### Retention and disk sizing

History is kept for `monitoring_prometheus_retention_time` (30 days) or up to `monitoring_prometheus_retention_size` (10 GB), whichever comes first: about 5–10 MB per host per day at the default interval. It is in Prometheus' configuration file, so a change is applied by a reload.

### Upgrading the images

The images are pinned in the [samples](../../samples/monitoring/README.md)' Compose files; their digests are checked against `ci/image-digests.lock`. A newer playbook pins a newer release of the sample; the projects role's update timer applies it like any project's new commit.

## Where it lives in the code

- **Settings you change:** [on or off](../common/defaults/main/monitoring.yml#L6 "§doc mon.enable-setting"); [which host runs which service](../common/defaults/main/monitoring.yml#L54 "§doc mon.services-setting"); [outside sites](../common/defaults/main/monitoring.yml#L79 "§doc mon.sites-setting"); [Grafana's databases](../common/defaults/main/monitoring.yml#L102 "§doc mon.postgres-setting"); [Grafana\'s sign-in](../common/defaults/main/monitoring.yml#L158 "§doc mon.grafana-sign-in-setting") and [address](../common/defaults/main/monitoring.yml#L142 "§doc mon.grafana-url-setting"); [the heartbeat](../common/defaults/main/monitoring.yml#L191 "§doc mon.heartbeat-setting"); [retention, timing and alert thresholds](defaults/main.yml#L10 "§doc mon.settings") and [the exporter's](../monitoring_exporter/defaults/main.yml#L10 "§doc mexp.settings"); `vault_monitoring_grafana_admin_password` and `vault_monitoring_heartbeat_url` (`secrets.yml`).
- **The tasks:** [what the role sets up](tasks/main.yml#L2 "§doc mon.overview") · [where it runs](../common/vars/main.yml#L45 "§doc mon.active") · [which host runs which service](../common/vars/main.yml#L52 "§doc mon.placement") · [the three projects](../common/vars/main.yml#L184 "§doc mon.projects") · [prerequisites](tasks/validate.yml#L9 "§doc mon.validate") · [the placement checked](tasks/validate.yml#L71 "§doc mon.placement-check") · [Grafana's databases](../common/vars/main.yml#L149 "§doc mon.postgres"), [checked](tasks/validate.yml#L128 "§doc mon.postgres-check") · [Grafana\'s sign-in, checked](tasks/validate.yml#L299 "§doc mon.grafana-sign-in-check") · [targets](tasks/targets.yml#L35 "§doc mon.targets") · [the shared password](tasks/password.yml#L15 "§doc mon.secrets") · [checked configuration](tasks/render.yml#L13 "§doc mon.validated") · [the bridge](tasks/bridge.yml#L36 "§doc mon.bridge") · [the heartbeat](tasks/heartbeat.yml#L14 "§doc mon.heartbeat") · [Grafana's admin password](tasks/grafana_admin.yml#L18 "§doc mon.grafana-admin") · [removal](tasks/main.yml#L71 "§doc mon.disable")
- **Templates:** [Alertmanager's routing](templates/alertmanager.yml.j2#L22 "§doc mon.routing") · [Grafana's PostgreSQL sources](templates/grafana-datasources.yml.j2#L51 "§doc mon.postgres-sources") · [Grafana\'s sign-in](templates/grafana.ini.j2#L23 "§doc mon.grafana-oidc") · [host rules](templates/rules/node.yml.j2#L20 "§doc mon.rules-node") · [stack rules](templates/rules/stack.yml.j2#L16 "§doc mon.rules-stack") · [the bridge socket](templates/monitoring-alert-bridge.socket.j2#L27 "§doc mon.bridge-socket") · [its sandbox](templates/monitoring-alert-bridge@.service.j2#L18 "§doc mon.bridge-sandbox") · [Watchdog's route](templates/alertmanager.yml.j2#L36 "§doc mon.routing-watchdog") · [the heartbeat's two steps](templates/monitoring-heartbeat.service.j2#L16 "§doc mon.heartbeat-unit")
- **Tests:** the [monitoring_server scenario](../../molecule/README.md#moleculemonitoring_server--prometheus-alertmanager-grafana-and-the-alert-bridge) runs Prometheus and Alertmanager on one Debian host and Grafana on another, on Podman (egress filtering on), linked over a stand-in VPN, and a Rocky host in TLS mode. It checks the hardened containers, that each host runs only its own services, scraping, who reaches each port, Grafana's password following the vault, the alert path to email and chat, the refused placements, and removal. A real VPN tunnel and a real mail relay are not covered.

## Trade-offs

- **The heartbeat depends on an outside service**: whatever it watches can't watch it. That service learns when your pings arrive (and from which address), and nothing more; while it is down itself, nothing warns you.
- **This server is the most valuable target in the fleet**: it can reach every exporter and holds their password.
- **Local storage only**: losing the host loses the history (the alerting still works on a new one after a full run).
- **An outside site is only as safe as its machine**: the playbook can't harden it, and its bundle holds the shared password, and Grafana's if Grafana runs there. Its services answer anyone on the VPN who has that password: unlike a host, a site has no firewall rule naming the one host that may connect.

## Going further

- [Prometheus 🡽](https://prometheus.io/docs/), [Alertmanager 🡽](https://prometheus.io/docs/alerting/latest/alertmanager/) and [Grafana 🡽](https://grafana.com/docs/grafana/latest/) documentation.
- [The monitoring design](../../docs/design/monitoring-plan.md): the decisions behind both monitoring roles.
