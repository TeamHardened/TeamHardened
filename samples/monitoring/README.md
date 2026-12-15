# Monitoring — Prometheus, Alertmanager and Grafana as projects

Three services that together watch your hosts and tell you when something is wrong:

- **[Prometheus](prometheus/)** collects each host's metrics (from node_exporter, the [monitoring_exporter role](../../roles/monitoring_exporter/README.md)) and evaluates the alert rules.
- **[Alertmanager](alertmanager/)** groups the alerts Prometheus raises and sends them on: to a webhook here, to email and chat on a provisioned host.
- **[Grafana](grafana/)** shows dashboards over Prometheus, and Alertmanager's alerts and silences.

Each directory is a sample of its own, so each runs as its own [project](../../roles/projects/README.md), in its own account, with its own engine and firewall rules: a compromised Grafana can't use Prometheus' way out to every host, and reaches the other two only through the ports it is linked to. The [monitoring_server role](../../roles/monitoring_server/README.md) runs these three on the monitoring server, as `monitoring-prometheus`, `monitoring-alertmanager` and `monitoring-grafana`, with the configuration it writes from your fleet; the entries below are for running them yourself, on any other host.

---

## How they fit together

Prometheus sends alerts to Alertmanager on port 9093, and Grafana reads both, on 9090 and 9093. Each finds the other by its project name (`prometheus`, `alertmanager`), on either engine: on a provisioned host the name leads to the other project's port on `127.0.0.1` ([Links between projects](../../roles/projects/README.md#links-between-projects)), and elsewhere to the other container on the Compose network they share.

The three sign in to one another with **one password**, `web_password`. Prometheus and Alertmanager ask for it once their `web-config.yml` lists its hash; Grafana's data sources and the health checks read it from a file, never from their configuration. Grafana's own admin has a password of its own, `admin_password`. Prometheus has one more, `scrape_password`, for exporters it scrapes over TLS with a password (as this playbook's [monitoring_exporter](../../roles/monitoring_exporter/README.md) serves them without a VPN).

Prometheus' starting configuration watches the monitoring services themselves and carries one rule, **Watchdog**, an alert that always fires. While it reaches Alertmanager, rules are evaluated and alerts are delivered. An outside check service that stops hearing about it knows alerting has stopped. Alertmanager's configuration routes Watchdog nowhere until you give it such a service.

## On a host this playbook provisions

Add an entry per service to `projects` (`settings.yml`). Prometheus' and Alertmanager's configuration then comes from your deployment, checked in the service's own image before it replaces the live file ([Configuration files from the host](../../roles/projects/README.md#configuration-files-from-the-host)). The password comes from the vault ([Secrets from the vault](../../roles/projects/README.md#secrets-from-the-vault)):

```yaml
projects:
  - name: prometheus
    repo: samples/monitoring/prometheus
    # scrape_password: your exporters' password, if Prometheus scrapes them
    # over TLS (as a var from the vault); generated, and unused, otherwise.
    secrets: [{ name: web_password, var: vault_monitoring_web_password }, scrape_password]
    configs:
      - service: prometheus
        mount: /etc/prometheus
        files:
          prometheus.yml:                  # your hosts' exporters under scrape_configs
            src: monitoring/prometheus.yml
            check: [/bin/promtool, check, config, --syntax-only, /check/file]
          rules/watchdog.yml:
            src: monitoring/watchdog.yml
            check: [/bin/promtool, check, rules, /check/file]
          promtool-http.yml: { src: monitoring/promtool-http.yml }
          web-config.yml:
            content: "{{ monitoring_web_config }}"
            check: [/bin/promtool, check, web-config, /check/file]
        on_change: reload                  # SIGHUP: no restart, no gap in the data
    connects_to:
      - { project: alertmanager, port: 9093 }
    admin_ports: [9090]                    # superusers, through an SSH tunnel
    egress_ports:                          # node_exporter on each host, and nothing else
      - { port: 9100, proto: tcp, dest: 10.0.0.0/24, comment: "node_exporter" }
    egress_dns: false

  - name: alertmanager
    repo: samples/monitoring/alertmanager
    secrets: [{ name: web_password, var: vault_monitoring_web_password }]
    configs:
      - service: alertmanager
        mount: /etc/alertmanager
        files:
          alertmanager.yml:                # your receiver
            src: monitoring/alertmanager.yml
            check: [/bin/amtool, check-config, /check/file]
          web-config.yml: { content: "{{ monitoring_web_config }}" }
        on_change: reload
    egress_ports: []                       # add your receiver's port and address
    egress_dns: false

  - name: grafana
    repo: samples/monitoring/grafana
    secrets: [admin_password, { name: web_password, var: vault_monitoring_web_password }]
    connects_to:
      - { project: prometheus, port: 9090 }
      - { project: alertmanager, port: 9093 }
    admin_ports: [3000]
    egress_ports: []                       # nothing out at all
    egress_dns: false

# The hash Prometheus and Alertmanager check the password against. A fixed
# salt keeps the file the same on every run, so it is not rewritten each time.
monitoring_web_config: |
  {{ lookup('file', playbook_dir ~ '/samples/monitoring/prometheus/config/web-config.yml') }}
  basic_auth_users:
    monitoring: "{{ vault_monitoring_web_password | password_hash('bcrypt', salt='monitoringwebpassworde', rounds=10) }}"
```

Copy the samples' files from `prometheus/config/` and `alertmanager/config/` into a `monitoring/` directory of your deployment and change them there: `src:` is read from the deployment directory. Put `vault_monitoring_web_password` in the vault (`ansible-vault edit`), 40 random characters. Grafana's admin password is generated on the host: read it with `sudo cat /var/lib/project-accounts/ct-grafana/project-secrets/admin_password`.

**Without `configs`, Prometheus and Alertmanager ask for no password**: every account on the host can connect to their ports on `127.0.0.1`, read every host's metrics and silence alerts. The firewall still refuses all but the linked projects' accounts, the admins and root ([Admin ports through an SSH tunnel](../../roles/projects/README.md#admin-ports-through-an-ssh-tunnel)), but the password is the second lock.

**Opening the web interfaces:** each port is on `127.0.0.1` only. Open Grafana with an SSH tunnel (`project-help` shows the command), and sign in as `admin`.

## Running them elsewhere

On any machine with Docker or Podman, the three run together as one Compose project, [`compose.all.yml`](compose.all.yml):

```bash
openssl rand -hex 20 > web_password.txt              # the password the three share
openssl rand -hex 20 > grafana/admin_password.txt    # Grafana's admin
openssl rand -hex 20 > prometheus/scrape_password.txt  # exporters' password, if scraped over TLS
docker compose -f compose.all.yml up -d --wait
```

The password files are never committed ([.gitignore](.gitignore)). As shipped, Prometheus and Alertmanager ask for no password. Before you add hosts, give them its hash: `htpasswd -nbBC 10 monitoring "$(cat web_password.txt)"` prints `monitoring:<hash>`. Put it under `basic_auth_users:` in both `web-config.yml` files (the comment there shows where), and restart the two. Then add your hosts to `prometheus/config/prometheus.yml` and your receiver to `alertmanager/config/alertmanager.yml`.

## What is hardened, and why

| Measure | What it stops |
|---|---|
| Each image pinned to its digest (`<tag>@sha256:…`, the same as [ci/image-digests.lock](../../ci/image-digests.lock)) | A tag republished by whoever holds the publisher's registry account brings no other code |
| `read_only: true`, a small `tmpfs` for `/tmp` (`noexec`) | A compromised service can't replace a program in its image, or run one it writes |
| `cap_drop: [ALL]`, `no-new-privileges` | No Linux capabilities, and setuid programs can't raise privileges |
| Memory, CPU and process limits | A runaway query or a fork bomb stops at the service |
| Ports on `127.0.0.1` only | No interface faces the network; admins use a tunnel, or the WAF for Grafana |
| Configuration mounted read-only | A service can't change its own rules, receivers or data sources |
| Passwords as Compose secrets, read from files | They never appear in a configuration file, an environment variable or Grafana's database |
| Prometheus without the admin API and lifecycle endpoints | No one can delete series or shut it down over HTTP |
| Alertmanager without a cluster listener | No peer can join and add silences |
| Grafana without plugins, analytics, update checks or news | It sends nothing out, and runs only the code in its pinned image |
| Health checks | The host's updater rolls a release back when it doesn't become healthy |

## Behind the WAF

Each service is also a [BunkerWeb template 🡽](https://github.com/bunkerity/bunkerweb-templates) (`template.json`) that imports into any BunkerWeb's web UI:

- **Grafana:** WebSockets for live dashboards, one login attempt a second per address, and no bot challenge, which would break the dashboards' requests.
- **Prometheus** (reads and queries only, five queries a second) and **Alertmanager** (reads, and silences made and expired): no bot challenge, which API clients can't answer.

Put only Grafana behind the WAF. Prometheus' and Alertmanager's APIs read every host's metrics and silence alerts, and Grafana already shows both to its signed-in users. To put Grafana behind this host's WAF, add a `waf:` section to its entry with `upstream_port: 3000` ([Sites](../../roles/bunkerweb/README.md#sites)). Its login page then faces wherever the WAF does.

## Check it yourself

`molecule/monitoring_samples` runs the three as projects, on Podman (Debian 13) and rootless Docker (Rocky Linux 10), configured as above. It checks that:

- both targets are up and Watchdog reaches Alertmanager;
- Grafana reaches both data sources and has its starter dashboard;
- a request without the password gets 401, and accounts that aren't linked get no answer;
- a rule file with an error fails its check, in Prometheus' own image.
