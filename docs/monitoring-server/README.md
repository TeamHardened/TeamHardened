# Monitoring Server — Prometheus + Grafana

> **Being replaced.** Hosts no longer run Netdata: with `monitoring_enabled: true` they run Prometheus node_exporter, installed and secured by the [monitoring_exporter](../../roles/monitoring_exporter/README.md) role (port 9100, VPN or TLS + basic auth, reachable only from the `monitoring_server` host). The Netdata scrape configuration below no longer matches; a `monitoring_server` role that deploys the server side for node_exporter is planned ([design](../design/monitoring-plan.md)) and will replace this guide.

This directory contains a Docker Compose stack that runs Prometheus and Grafana
on a **separate monitoring server** and scrapes metrics from the Netdata agent
deployed by this playbook.

```
Monitored host                 Monitoring server
──────────────────             ──────────────────────────────
Netdata :19999  ←──scrape──── Prometheus :9090
                               Grafana    :3000 ──── your browser
                                              via SSH tunnel
```

Both Prometheus and Grafana bind to `127.0.0.1` on the monitoring server.
Access them through an SSH tunnel — no ports are opened to the internet.

---

## Prerequisites

### On the monitored host (via Ansible)

In `group_vars/all.yml`:

```yaml
monitoring_enabled: true
monitoring_prometheus_enabled: true
monitoring_prometheus_allowed_ips:
  - "10.0.0.5"      # IP of your monitoring server, or
  - "100.x.x.x"     # its Tailscale IP (recommended — encrypted in transit)
```

Run the playbook:

```bash
ansible-playbook playbook.yml --tags monitoring --ask-vault-pass
```

This opens TCP 19999 from the listed IPs only and configures Netdata's
`allow from` ACL to match.

### On the monitoring server

- Docker Engine 24+ and the Compose plugin (`docker compose`)
- Outbound TCP access to the monitored host on port 19999

---

## Setup

**1. Clone or copy this directory onto the monitoring server.**

**2. Edit `prometheus.yml`** — replace the placeholder scrape target with
the actual hostname or IP of your monitored host:

```yaml
static_configs:
  - targets:
      - "your-server.example.com:19999"
    labels:
      instance: my-server
```

**3. Create the environment file:**

```bash
cp .env.example .env
```

Open `.env` and set a strong Grafana admin password:

```bash
# Generate a random password
openssl rand -base64 32
```

**4. Download the Netdata Grafana dashboard** into the provisioning directory
so Grafana loads it automatically on first start:

```bash
curl -fsSL \
  "https://grafana.com/api/dashboards/2701/revisions/latest/download" \
  -o provisioning/dashboards/netdata-system-overview.json
```

If the monitoring server has no internet access, download the file on another
machine and copy it across with `scp`.

> The dashboard ID 2701 is the official **Netdata System Overview** dashboard
> maintained by Netdata. For a full list of Netdata dashboards on Grafana.com
> search for "netdata" at https://grafana.com/grafana/dashboards/.

**5. Start the stack:**

```bash
docker compose up -d
```

**6. Verify Prometheus is scraping successfully:**

```bash
# Open an SSH tunnel to the monitoring server
ssh -L 9090:localhost:9090 user@monitoring-server

# In your browser:
# http://localhost:9090/targets  →  netdata should show State: UP
```

**7. Open Grafana:**

```bash
# Open an SSH tunnel (can be combined with the Prometheus tunnel above)
ssh -L 3000:localhost:3000 -L 9090:localhost:9090 user@monitoring-server

# In your browser:
# http://localhost:3000
# Username: admin
# Password: value from .env
```

The Netdata dashboard appears under **Dashboards → Netdata** in the sidebar.

---

## Directory structure

```
docs/monitoring-server/
├── docker-compose.yml                        # Prometheus + Grafana stack
├── prometheus.yml                            # Scrape config — edit targets here
├── .env.example                              # Copy to .env, set password
└── provisioning/
    ├── datasources/
    │   └── prometheus.yml                    # Auto-configures Prometheus datasource
    └── dashboards/
        ├── dashboards.yml                    # Tells Grafana where to find JSON files
        └── netdata-system-overview.json      # Download with curl command above
```

---

## Adding more monitored hosts

Edit `prometheus.yml` and add a new `static_configs` entry under the `netdata`
job. Each host needs its own `instance` label so Grafana can filter by host:

```yaml
static_configs:
  - targets: ["server-a.example.com:19999"]
    labels:
      instance: server-a
  - targets: ["server-b.example.com:19999"]
    labels:
      instance: server-b
```

Reload Prometheus without restarting the container:

```bash
docker compose exec prometheus \
  wget -qO- --post-data='' http://127.0.0.1:9090/-/reload
```

Each additional host also needs `monitoring_prometheus_allowed_ips` updated via
the Ansible playbook to allow the monitoring server's IP.

---

## Metrics retention and storage

Prometheus is configured to retain **90 days** of data. At a 10-second scrape
interval with ~2000 Netdata metrics per host, expect roughly:

| Hosts | Daily storage | 90-day storage |
|-------|--------------|----------------|
| 1     | ~50 MB       | ~4.5 GB        |
| 5     | ~250 MB      | ~22 GB         |

Adjust `--storage.tsdb.retention.time` in `docker-compose.yml` if disk is
constrained. A retention of `30d` halves the storage requirement.

---

## Connecting to Netdata Cloud instead

If you prefer Netdata's hosted dashboard over self-hosted Prometheus + Grafana,
set `monitoring_cloud_enabled: true` in `group_vars/all.yml` and add your claim
token to `vault/secrets.yml`. The cloud setup does not use this Docker Compose
stack at all — see `roles/monitoring/README.md` for that path.

---

## Security notes

- Grafana and Prometheus are bound to `127.0.0.1` — no ports are publicly
  reachable on the monitoring server. Access only via SSH tunnel.
- The Netdata scrape port (19999) on the monitored host is opened only to the
  IPs listed in `monitoring_prometheus_allowed_ips`. Using Tailscale IPs for
  this is recommended: traffic is WireGuard-encrypted end-to-end and the port
  is never reachable from the public internet.
- The Grafana admin password is stored in `.env`, which is excluded from git
  by `.gitignore`. Never commit `.env`.
- Both containers run as unprivileged users (`nobody` for Prometheus, `grafana`
  for Grafana) with `read_only: true` filesystems.
