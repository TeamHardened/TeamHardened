# Role: bunkerweb

Deploys [BunkerWeb 🡽](https://www.bunkerweb.io/) — an NGINX-based Web Application Firewall — as a Docker Compose stack. Provides OWASP ModSecurity Core Rule Set protection, automatic Let's Encrypt TLS, DDoS mitigation, bot filtering, and an optional CrowdSec integration.

## Security threats addressed

| Threat | Mitigation |
|---|---|
| OWASP Top 10 (SQLi, XSS, RCE, path traversal, …) | ModSecurity + OWASP CRS ruleset, inspects every request |
| Application-layer DDoS and floods | Rate limiting (`LIMIT_REQ_RATE`), bad behaviour auto-ban (`BAD_BEHAVIOR_THRESHOLD`) |
| Bot scraping, credential stuffing bots | JavaScript challenge (`USE_ANTIBOT`) |
| Known malicious IPs | CrowdSec community threat feed (optional, `bunkerweb_use_crowdsec`) |
| Oversized request bodies | `MAX_CLIENT_SIZE` cap |
| Disallowed HTTP methods | `ALLOWED_METHODS` allowlist |
| Expired or self-signed TLS | Automatic Let's Encrypt certificate issuance and renewal |
| Insecure admin UI exposure | UI bound to `127.0.0.1` only; never publicly reachable |

## Prerequisites

- `container_mode: compose` — the role fails validation if `container_mode` is not `compose`
- At least one entry in `bunkerweb_server_names` that resolves to this host's public IP
- Ports 80 and 443 reachable through UFW (added automatically by this role). BunkerWeb is a container that publishes host 80 → container 8080 and host 443 → container 8443, and the [docker role](../docker/README.md#container-traffic-and-ufw) hands container traffic to UFW, so the role adds UFW **route** rules for the container ports: `ufw route allow proto tcp to any port 8080` and `… port 8443` (route rules are matched after Docker rewrites the destination, so they name the container port). A plain `ufw allow 80` would not affect a container. If you change the port mapping in `templates/docker-compose.yml.j2` , change `tasks/firewall.yml` too.
- mail_relay role configured (for Let's Encrypt expiry notifications)

## Variables

All variables are defined under `group_vars/all/` (`features.yml` and `advanced.yml`).

### Core

| Variable | Default | Description |
|---|---|---|
| `bunkerweb_enabled` | `false` | Master switch |
| `bunkerweb_version` | `"1"` | BunkerWeb image tag. `"1"` floats across 1.x minor releases, `"1.6"` across patches, `"1.6.1"` pins one release (see [Automatic upgrades](#automatic-upgrades-bunkerweb_auto_update_enabled)). |
| `bunkerweb_server_names` | `[]` | Domain names BunkerWeb handles (required) |

### TLS

| Variable | Default | Description |
|---|---|---|
| `bunkerweb_auto_lets_encrypt` | `true` | Obtain and auto-renew Let's Encrypt certificates |

### WAF tuning

| Variable | Default | Description |
|---|---|---|
| `bunkerweb_use_modsecurity` | `true` | Enable the ModSecurity WAF engine |
| `bunkerweb_use_modsecurity_crs` | `true` | Apply the OWASP Core Rule Set |
| `bunkerweb_crs_paranoia_level` | `1` | CRS paranoia level 1–4. Level 1 = broad coverage, low false positives. Level 2+ = stricter; test before deploying. |
| `bunkerweb_use_bad_behavior` | `true` | Auto-ban IPs with high error rates |
| `bunkerweb_bad_behavior_threshold` | `10` | Bad requests per window before auto-ban |
| `bunkerweb_use_antibot` | `true` | JavaScript challenge for bot user-agents |
| `bunkerweb_use_limit_req` | `true` | Per-IP request rate limiting |
| `bunkerweb_limit_req_rate` | `2r/s` | Requests per second per client IP |
| `bunkerweb_allowed_methods` | `GET POST HEAD` | Allowed HTTP methods (others get 405) |
| `bunkerweb_max_client_size` | `10m` | Max request body size |
| `bunkerweb_use_gzip` | `true` | Gzip response compression |
| `bunkerweb_blacklist_countries` | `[]` | ISO 3166-1 alpha-2 country codes to block |

### CrowdSec

| Variable | Default | Description |
|---|---|---|
| `bunkerweb_use_crowdsec` | `false` | Enable CrowdSec threat intelligence feed |

### Admin UI

| Variable | Default | Description |
|---|---|---|
| `bunkerweb_ui_enabled` | `false` | Deploy the web administration UI |
| `bunkerweb_ui_port` | `7000` | UI port (bound to 127.0.0.1 only) |
| `bunkerweb_ui_open_on_tailscale` | `true` | Open UI port on `tailscale0` interface when `tailscale_enabled: true` |

### Logging

| Variable | Default | Description |
|---|---|---|
| `bunkerweb_log_to_volume` | `false` | Write NGINX-format access/error logs to the `bw-data` volume (managed by logrotate) |

## Vault secrets (`vault/secrets.yml`)

| Variable | Required when | Description |
|---|---|---|
| `vault_bunkerweb_le_email` | `bunkerweb_auto_lets_encrypt: true` | Let's Encrypt contact email (receives expiry warnings) |
| `vault_bunkerweb_ui_user` | `bunkerweb_ui_enabled: true` | Admin UI username |
| `vault_bunkerweb_ui_password` | `bunkerweb_ui_enabled: true` | Admin UI password |
| `vault_bunkerweb_crowdsec_api_key` | `bunkerweb_use_crowdsec: true` | CrowdSec API key (from https://app.crowdsec.net/) |

## Connecting backend services

Backend services join the `bw-services` Docker network and declare their routing configuration via Docker labels. BunkerWeb's scheduler auto-discovers them — no NGINX config editing required.

In `docker-compose.yml` of your application stack:

```yaml
networks:
  bw-services:
    external: true   # created and managed by the bunkerweb role

services:
  myapp:
    image: myapp:latest
    networks:
      - bw-services
    labels:
      - "bunkerweb.SERVER_NAME=myapp.example.com"
      - "bunkerweb.USE_REVERSE_PROXY=yes"
      - "bunkerweb.REVERSE_PROXY_URL=/"
      - "bunkerweb.REVERSE_PROXY_HOST=http://myapp:8080"
```

## Behind a Cloudflare Tunnel (`cloudflared_enabled: true`)

The playbook does **not** route tunnel traffic to BunkerWeb by itself. The tunnel is managed from the Cloudflare dashboard, so for each hostname in `bunkerweb_server_names` add a published application route on the tunnel with Service URL `http://localhost:80` (BunkerWeb). A route that points straight at a container port bypasses the WAF. Step-by-step instructions are in the [cloudflared role README](../cloudflared/README.md#routing-is-configured-in-the-cloudflare-dashboard).

What the playbook does configure automatically is real-IP passthrough: BunkerWeb trusts the `CF-Connecting-IP` header from localhost and the Docker bridge (`bunkerweb_cloudflared_real_ip_from`), so rate limiting and bad-behaviour bans apply to the real visitor, not to the tunnel.

## Accessing the BunkerWeb UI

The UI is bound to `127.0.0.1` and is never reachable from the public internet. There are two access methods:

### Via SSH tunnel (always available)

```bash
ssh -L 7000:localhost:7000 admin@your-server.example.com
# Then open: http://localhost:7000
```

### Via Tailscale (when `tailscale_enabled: true` and `bunkerweb_ui_open_on_tailscale: true`)

```bash
# Get the server's Tailscale IP:
tailscale ip -4   # run this on the server
# Then open: http://100.x.x.x:7000
```

## Backup

The `bw-data` Docker volume contains Let's Encrypt certificates and BunkerWeb's configuration database. Add it to `backup_sources` in `group_vars/all/features.yml`:

```yaml
backup_sources:
  - /opt/docker-projects
  - /etc
  - /var/log
  - /var/lib/docker/volumes/bw-data   # add this line
```

## Upgrading BunkerWeb

### Manual upgrade (always available)

Update `bunkerweb_version` in `group_vars/all/advanced.yml` and re-run:

```bash
ansible-playbook playbook.yml -i inventory/hosts.ini --tags bunkerweb --ask-vault-pass
```

### Automatic upgrades (`bunkerweb_auto_update_enabled`)

When `bunkerweb_auto_update_enabled: true`, a systemd timer runs on `bunkerweb_auto_update_schedule` (default Tuesday 06:30). It pulls the `bunkerweb_version` image tag and restarts the stack only when a newer digest is available. An email alert is sent after each successful update. No action is taken when images are already up to date.

The **upgrade range** is controlled entirely by the image tag in `bunkerweb_version`:

| `bunkerweb_version` | Upgrade range | Example: current `1.6.1`, new release `1.6.2` |
|---|---|---|
| `"1.6.1"` | Pinned — never upgrades | No update |
| `"1.6"` | Minor-floating — upgrades patch releases | Updates to `1.6.2` |
| `"1"` | Major-floating — upgrades minor and patch releases | Updates to `1.6.2`, and later to `1.7.0` |

**Recommendation:** use `"1.6"` (minor-floating) as the default. Patch releases contain bug fixes and security patches; minor releases may contain breaking changes to WAF configuration or plugin behaviour that warrant a manual review before upgrading.

To pin after an auto-update installs an unwanted version, set `bunkerweb_version: "1.6.2"` (exact) and re-run `--tags bunkerweb`.

Check auto-update history:
```bash
journalctl -u bunkerweb-update.service
cat /var/log/bunkerweb-update.log
```

## Security tradeoffs

**Docker socket mount on `bw-scheduler`:** `bw-scheduler` mounts `/var/run/docker.sock:ro` to discover containers by label. Even read-only socket access grants wide visibility into the host's container metadata. Mitigations: official image only, `:ro` prevents state modification, `no-new-privileges: true` in `daemon.json`.

**`docker inspect` env exposure:** Secrets passed via `env_file:` are still visible in `docker inspect <container>` under the `Env` array. Mitigating factors: `bw.env` on the host is `0600` (non-root processes cannot read it), and `docker` group membership is restricted to admins by the `docker` role. Do not add untrusted users to the `docker` group.

**Paranoia level 1:** The OWASP CRS at level 1 blocks the most common attacks with low false-positive rates. Higher levels block more but require application-specific exclusion rules. Test any level above 1 in a staging environment before production deployment.
