<p align="center">
  <img src="https://raw.githubusercontent.com/homarr-labs/dashboard-icons/main/svg/wazuh.svg" alt="Wazuh logo" width="96" height="96" />
</p>

<h1 align="center">Wazuh server</h1>

<p align="center">Manager, indexer and dashboard for the hosts' Wazuh agents, the dashboard private by default</p>

<p align="center">
  <img src="https://img.shields.io/badge/BunkerWeb-1.6.20-0b5577?labelColor=1d6f93&style=flat" alt="BunkerWeb 1.6.20" />
  <img src="https://img.shields.io/badge/OWASP_CRS-4-0b5577?labelColor=1d6f93&style=flat" alt="OWASP CRS 4" />
</p>

<p align="center">
  <a href="../README.md">All samples</a> ·
  <a href="#prerequisites">Prerequisites</a> ·
  <a href="#install">Install</a> ·
  <a href="#settings">Settings</a> ·
  <a href="#files">Files</a> ·
  <a href="#validation">Validation</a>
</p>

A single-node Wazuh SIEM as a Compose project, on a **dedicated server**, receiving security telemetry from the `wazuh_agent` role on every managed host. Its BunkerWeb template is for the dashboard only, when it must be served through the WAF; the agents' ports never pass the WAF.

```
Managed hosts (via Ansible)          Wazuh server (this stack)
────────────────────────────         ──────────────────────────────────────
wazuh-agent :1514 ────────────────→  wazuh.manager  (rules, correlation)
wazuh-agent :1515 ────────────────→  wazuh.manager  (agent enrollment)
                                     wazuh.indexer  (OpenSearch — event store)
                                     wazuh.dashboard :20443 ─→ SSH tunnel
                                                               ──→ browser
```

The dashboard and API are bound to `127.0.0.1`: access them through an SSH tunnel, or serve the dashboard through the host's WAF (optional, [below](#through-the-waf-optional)). Agent ports (1514/1515) are exposed to the host network so managed hosts can reach the manager.

## At a glance

| Fact        | Value                         |
| ----------- | ----------------------------- |
| Template id | `wazuh-server`                |
| Tested with | not yet tested behind a WAF   |
| Configs     | 0                             |
| Upstream    | `https://wazuh.dashboard`     |

## Prerequisites

**Container runtime.** This stack is written for Docker Compose (`docker compose`) on a root Docker daemon. If this machine is provisioned by this playbook, it runs Compose projects rootless (on Podman by default, or Docker), so either first adapt the stack as [Writing Compose files for a rootless host](../../roles/projects/README.md#writing-compose-files-for-a-rootless-host) describes (ports below 1024, host networking and kernel tuning are what usually need changes), or give the machine `container_platform: docker_root` (in `host_vars/<host>.yml`) and run the stack yourself on the root daemon that mode installs, opening its ports with UFW route rules ([docker](../../roles/docker/README.md#published-ports)).

### On the Wazuh server

- Docker Engine 24+ and the Compose plugin (`docker compose`)
- At least **8 GB RAM** available for the stack (Wazuh Indexer's OpenSearch JVM needs 4 GB; leave the rest for the manager and OS)
- At least **50 GB** free disk for event storage (depends on number of agents and retention period)
- Inbound TCP access from agent hosts on ports **1514** and **1515**

### On each managed host (via Ansible)

In `settings.yml` (or per-group override):

```yaml
wazuh_agent_enabled: true
wazuh_manager_host: "100.x.x.x"   # Tailscale or WireGuard IP — recommended
```

In `secrets.yml`:

```yaml
vault_wazuh_agent_enrollment_password: "your-strong-random-password"
```

Run the playbook:

```bash
ansible-playbook playbook.yml --tags wazuh_agent --ask-vault-pass
```

## Install

**1. Clone or copy this directory onto the Wazuh server.**

**2. Create the environment file:**

```bash
cp .env.example .env
```

Edit `.env` and set strong passwords for all four variables. Generate them with:

```bash
openssl rand -base64 32   # run once per password
```

**3. Generate TLS certificates (run once):**

```bash
docker compose -f generate-certs.yml run --rm certs-generator
```

This reads `config/certs.yml` and writes certificate files to `config/certs/`. The generator creates a self-signed root CA and issues individual certificates for the Indexer, Manager, and Dashboard. All three components verify each other using this shared CA (mutual TLS).

**4. Start the stack:**

```bash
docker compose up -d
```

Wait 2–3 minutes for the Indexer to initialise before the other services become healthy:

```bash
docker compose ps         # check status
docker compose logs -f    # watch logs during startup
```

**5. Require the agent enrollment password on the manager.**

The manager's enrollment service (authd, port 1515) hands an agent key to anyone who asks unless `use_password` is on: the password file alone changes nothing. The password must match `vault_wazuh_agent_enrollment_password` in your Ansible vault. After the manager container is running:

```bash
# Replace 'your-strong-random-password' with the value from secrets.yml
docker exec wazuh-manager \
  bash -c 'echo "your-strong-random-password" > /var/ossec/etc/authd.pass && \
           chmod 640 /var/ossec/etc/authd.pass && \
           chown root:wazuh /var/ossec/etc/authd.pass && \
           sed -i "s|<use_password>no</use_password>|<use_password>yes</use_password>|" /var/ossec/etc/ossec.conf'

# Restart the manager to pick up both
docker compose restart wazuh.manager
```

**6. Give the manager an enrollment certificate for its address, and the agents a copy.**

Agents enroll only with a manager whose certificate they hold and which names the address they connect to (`wazuh_manager_host`), so nobody on the path can pose as the manager. The certificate the manager makes for itself names only its container's host name, so replace it with one for that address. For an IP address (a Tailscale or WireGuard one, say 100.64.0.10):

```bash
docker exec wazuh-manager bash -c '
  openssl req -x509 -newkey rsa:3072 -nodes -days 3650 -subj "/CN=wazuh-manager" \
    -addext "subjectAltName=IP:100.64.0.10" \
    -keyout /var/ossec/etc/sslmanager.key -out /var/ossec/etc/sslmanager.cert &&
  chmod 600 /var/ossec/etc/sslmanager.key'
docker compose restart wazuh.manager
docker exec wazuh-manager cat /var/ossec/etc/sslmanager.cert
```

For a host name, use `subjectAltName=DNS:wazuh.example.com`. Paste the printed certificate into `wazuh_manager_ca_cert` in `settings.yml` (a certificate is public; it needs no Vault). The playbook stops if it does not name `wazuh_manager_host`.

The certificate lives in the `wazuh-manager-etc` volume and is valid for ten years. If you replace it (or the volume is recreated), enrolled agents keep working with their keys, but new agents enroll only after you update `wazuh_manager_ca_cert`.

**7. Open the dashboard:**

```bash
# Open an SSH tunnel to the Wazuh server
ssh -L 8443:localhost:20443 admin@wazuh-server

# In your browser:
# https://localhost:8443
# Username: admin
# Password: value of INDEXER_PASSWORD from .env
```

Accept the self-signed certificate warning on first visit (the certificate is issued by the root CA generated in step 3, which your browser does not trust by default).

### Through the WAF (optional)

> [!WARNING]
> The dashboard shows every alert of every host, and its `admin` login is the indexer's password, which grants full access to all the events. Served on the internet, that login page is open to everyone. Prefer the tunnel or the VPN. If you must serve it, run it on a host that serves nothing else, give the `admin` account a long random password, and create named accounts with fewer rights for daily use.

On a Wazuh server this playbook provisions, give the project's entry a `waf:` section. The dashboard listens on the host's loopback (`127.0.0.1:20443`) and answers HTTPS only, with its own certificate, so the WAF connects with TLS (`upstream_tls`):

```yaml
projects:
  - name: wazuh
    repo: "https://git.example.org/you/wazuh-server.git"
    waf:
      server_names: [wazuh.example.org]
      upstream_port: 20443
      upstream_tls: true
```

The host then applies [template.json](template.json) with every update, under the same rules as a project's labels ([projects role](../../roles/projects/README.md#waf-settings-from-the-projects-template)). With a BunkerWeb of your own instead, import the template as the community templates' [installation guide 🡽](https://github.com/bunkerity/bunkerweb-templates#install) describes, then set `SERVER_NAME` and `REVERSE_PROXY_HOST`.

The dashboard's searches hold query text that can look like an attack to the Core Rule Set. `sudo waf-log wazuh --request <Request ID>` names the rule behind a 403, and the [bunkerweb README](../../roles/bunkerweb/README.md#when-the-waf-blocks-someone-it-should-not) shows how to exclude it for one path.

## Settings

[template.json](template.json) gives the dashboard's site these BunkerWeb settings, on top of the WAF's defaults (on a provisioned host, [the host's](../../roles/common/defaults/main/waf.yml)):

- `REDIRECT_HTTP_TO_HTTPS` (`yes`): the admin password never crosses the network unencrypted.
- `ALLOWED_METHODS` (`GET|POST|HEAD|PUT|DELETE|OPTIONS`): the methods the dashboard's own API calls use.
- `LIMIT_REQ_URL_1` and `LIMIT_REQ_RATE_1` (`^/auth/login$`, `1r/s`): one login attempt a second per address, against password guessing.
- `REVERSE_PROXY_HOST` (`https://wazuh.dashboard`): HTTPS, because the dashboard answers nothing else. On a provisioned host, `upstream_tls: true` does the same.
- `SERVER_NAME`, `USE_REVERSE_PROXY`, `REVERSE_PROXY_URL` and `AUTO_LETS_ENCRYPT` are placeholders for a BunkerWeb elsewhere. A provisioned host ignores them, and `REVERSE_PROXY_HOST`: the `projects` entry names the site and its upstream.

## Files

```
samples/wazuh-server/
├── template.json                # BunkerWeb template for the dashboard (optional)
├── docker-compose.yml           # Main three-service stack
├── generate-certs.yml           # Certificate generator (run once before main stack)
├── .env.example                 # Copy to .env, fill in passwords
└── config/
    ├── certs.yml                # Node definitions for certificate generator
    ├── wazuh.indexer.yml        # OpenSearch node configuration
    └── certs/                   # Created by generate-certs.yml (gitignored)
        ├── root-ca.pem          # Shared root CA certificate
        ├── wazuh.indexer.pem    # Indexer TLS certificate
        ├── wazuh.manager.pem    # Manager/Filebeat TLS certificate
        ├── wazuh.dashboard.pem  # Dashboard TLS certificate
        └── admin.pem            # OpenSearch admin certificate
```

## Validation

Run `jq . template.json` to confirm the template is valid JSON before importing it. Through the WAF, `curl -sI https://wazuh.example.org/` answers with the dashboard's login page, and `sudo waf-log wazuh -f` shows the WAF's answers live while you log in.

## Adding managed hosts

Agents enroll automatically when the `wazuh_agent` role runs. After the playbook run completes, verify enrollment from the manager:

```bash
# List registered agents
docker exec wazuh-manager /var/ossec/bin/agent_control -l

# Check a specific agent's connection status (replace 001 with agent ID)
docker exec wazuh-manager /var/ossec/bin/agent_control -i 001
```

A healthy agent shows `Status: Active`.

## Adding this host to the Ansible inventory

Add the Wazuh server to the appropriate inventory group so the playbook provisions it with the same Linux hardening as every other host:

```ini
# hosts.yml

[monitoring_server]
wazuh01 ansible_host=192.168.1.21 ansible_port=22

# or, if it hosts both Wazuh and your syslog collector:
[log_server]
wazuh01 ansible_host=192.168.1.22 ansible_port=22
```

Create a per-group override so the stack is deployed as a Compose project, on Docker, and the agent ports are opened:

```yaml
# group_vars/monitoring_server/overrides.yml
container_platform: docker   # the stack is written for Docker (see Prerequisites)
projects:
  - name: wazuh-server
    repo: "https://github.com/YOUR-ORG/wazuh-server-compose.git"
    peer_ports:
      - { port: 1514, proto: tcp, comment: "Wazuh agent-manager communication" }
      - { port: 1515, proto: tcp, comment: "Wazuh agent enrollment (authd)" }
```

The `peer_ports` declaration causes the firewall role to automatically open these ports from all other hosts in the inventory — so managed hosts can reach the manager without manual UFW rule configuration.

## Retention and storage

Wazuh Indexer (OpenSearch) does not have a built-in automated retention policy. To prevent unbounded disk growth, configure an Index State Management (ISM) policy from the dashboard:

**Dashboard → Index Management → ISM Policies → Create policy:**

```json
{
  "policy": {
    "description": "Delete Wazuh indices older than 90 days",
    "default_state": "hot",
    "states": [
      {
        "name": "hot",
        "actions": [],
        "transitions": [{"state_name": "delete", "conditions": {"min_index_age": "90d"}}]
      },
      {
        "name": "delete",
        "actions": [{"delete": {}}],
        "transitions": []
      }
    ]
  }
}
```

Rough storage estimates at default event volume:

| Agents | Daily storage | 90-day storage |
|--------|--------------|----------------|
| 5      | ~2 GB        | ~180 GB        |
| 20     | ~8 GB        | ~720 GB        |

Adjust the ISM policy retention period based on your available disk. Compliance requirements (PCI DSS, GDPR) typically mandate 90 days minimum.

## Upgrading

Wazuh releases Manager, Indexer, and Dashboard as matching versions — all three must run the same version. Agents must never be **newer** than the manager: Wazuh only guarantees compatibility when the manager is the same version or newer than its agents, so the server is always upgraded first and the agents last.

1. Pick a release at least 7 days old, and in `docker-compose.yml` set the indexer, manager and dashboard images to its version and digest (`docker buildx imagetools inspect wazuh/wazuh-manager:<version>` prints the digest; the images are pinned by digest because a tag can be republished with other content). If the release pairs with a different certificate generator (see the matching tag of [wazuh-docker 🡽](https://github.com/wazuh/wazuh-docker)), update `generate-certs.yml` the same way
2. `docker compose pull`
3. `docker compose up -d`
4. Set `wazuh_agent_version` in `settings.yml` to the same version, then run `ansible-playbook playbook.yml --tags wazuh_agent --ask-vault-pass` . The playbook pins and holds the agent at exactly this version, so it never auto-updates past the manager; the weekly vendor-package check emails you when a newer agent exists, as a reminder to upgrade the server first.

**A manager on an older release:** keep `wazuh_agent_version` in `settings.yml` at the manager's version until you upgrade it (steps above): an agent newer than its manager can stop reporting. The playbook refuses to downgrade an agent that is newer than the pin, and stops with instructions instead.

## Security notes

- **Dashboard** is bound to `127.0.0.1:20443`, reachable only via SSH tunnel, or through the WAF when you choose to serve it. Port 20443 rather than 443, so the stack also runs as a project of this playbook, whose unprivileged accounts can't bind ports below 1024, and rather than 8443, the WAF's own port. Never publish the dashboard port directly to the internet.
- **API** (port 55000) is also bound to `127.0.0.1` — same rationale.
- **Agent ports** (1514/1515) must be reachable from managed hosts. If using Tailscale or WireGuard, bind these to the VPN interface instead of `0.0.0.0` — agents connect via Tailscale IPs, and the ports are never reachable from the public internet.
- The **enrollment password** (`authd.pass`) is the credential that allows new agents to register. If it leaks, an attacker could enroll a rogue agent. Rotate it by updating `secrets.yml`, re-running the playbook, and updating `authd.pass` on the manager.
- **Certificates** in `config/certs/` are gitignored. Store them alongside your Ansible vault backup in a secure location — loss requires re-generating certificates and restarting all three services.
- The `INDEXER_PASSWORD` in `.env` grants full read/write access to the OpenSearch cluster and to the dashboard. Treat it like a root password.

---

<p align="center">
  <a href="../README.md">All samples</a>
</p>
