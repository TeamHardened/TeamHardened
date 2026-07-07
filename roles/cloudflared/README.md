# Role: cloudflared

Installs and configures [Cloudflare Tunnel 🡽](https://developers.cloudflare.com/cloudflare-one/connections/connect-networks/) (`cloudflared`). When enabled, this host connects outbound to Cloudflare's edge and exposes container services via a secure tunnel — no inbound firewall ports are opened.

## What problem does this solve?

The default firewall posture of this playbook is deny-all inbound. Exposing a web service traditionally requires opening port 80 or 443, which puts the host's public IP in DNS and makes it a direct target for DDoS attacks, scanners, and brute-force attempts.

Cloudflare Tunnel solves this differently:

1. `cloudflared` connects **outbound** to Cloudflare's edge over HTTPS/QUIC.
2. You map public hostnames (e.g. `app.example.com`) to local service URLs (e.g. `http://localhost:8080`) in the ingress config.
3. Requests for those hostnames arrive at Cloudflare's edge, travel through the already-established outbound tunnel, and are forwarded to the local service.
4. **No inbound ports are ever opened.** The host's public IP never appears in DNS.

Additional benefits at no cost from Cloudflare's free tier:

- **DDoS protection** — Cloudflare absorbs volumetric attacks before they reach your server.
- **TLS termination** — Cloudflare handles HTTPS automatically; the tunnel carries unencrypted HTTP internally (on localhost, so this is acceptable).
- **IP masking** — DNS points to Cloudflare's edge IPs, not your host.
- **Zero Trust access policies** — add identity-aware access controls in the Cloudflare dashboard without touching this playbook.

## How cloudflared works (brief)

1. You create a tunnel in the Cloudflare Zero Trust dashboard (Networks → Tunnels → Create a tunnel).
2. The dashboard issues a tunnel token — a single credential that identifies and authenticates this connector.
3. `cloudflared service install <token>` writes a systemd unit that embeds the token and starts the daemon.
4. The daemon opens 4 outbound connections to different Cloudflare edge PoPs (for redundancy).
5. Cloudflare routes requests for your configured hostnames through those connections to this host.
6. `cloudflared` forwards each request to the matching local service URL.

## BunkerWeb WAF integration

When `bunkerweb_enabled: true`, all tunnelled traffic is automatically routed through the BunkerWeb WAF before reaching your containers. You do **not** configure individual service URLs for BunkerWeb-proxied services — the cloudflared role reads `bunkerweb_server_names` directly and routes each hostname to BunkerWeb's HTTP listener (`localhost:80`). BunkerWeb applies full WAF inspection (ModSecurity OWASP CRS, rate limiting, bot filtering, bad behaviour detection) to every request before proxying to the correct backend container.

```
Internet → Cloudflare edge → cloudflared tunnel → BunkerWeb WAF (localhost:80) → container
```

**Without BunkerWeb** (`bunkerweb_enabled: false`), configure direct routes in `cloudflared_ingress`. Note that these bypass all WAF inspection:

```
Internet → Cloudflare edge → cloudflared tunnel → container (no WAF)
```

### Real-IP passthrough

cloudflared forwards requests to BunkerWeb via localhost. Without additional configuration, BunkerWeb's NGINX would see all requests as originating from `127.0.0.1` or the Docker bridge gateway — breaking per-IP rate limiting, bad behaviour tracking, and country blocking.

This playbook solves this automatically: when `cloudflared_enabled: true`, BunkerWeb is configured with:

| Setting | Value | Purpose |
|---|---|---|
| `USE_REAL_IP` | `yes` | Enable NGINX realip module |
| `REAL_IP_FROM` | `127.0.0.1 172.16.0.0/12` | Trust connections from localhost and Docker bridge |
| `REAL_IP_HEADER` | `CF-Connecting-IP` | Read real IP from Cloudflare's header |

Cloudflare's edge sets the `CF-Connecting-IP` header to the original client IP before packets enter the tunnel. BunkerWeb's NGINX reads this header and uses it as the source IP for all WAF decisions.

If your Docker daemon uses a custom bridge CIDR, override `bunkerweb_cloudflared_real_ip_from` in `group_vars/all/advanced.yml`.

## Prerequisites

Before running this role you must:

1. Have a [Cloudflare account 🡽](https://dash.cloudflare.com/sign-up) with at least one domain in Cloudflare DNS.
2. Create a tunnel in the [Cloudflare Zero Trust dashboard 🡽](https://one.dash.cloudflare.com/):
   - Go to **Networks → Tunnels → Create a tunnel**
   - Choose **Cloudflared** as the connector type
   - Copy the tunnel token shown on the install step (it looks like `eyJhIjoiYW...`)
3. Add `vault_cloudflared_tunnel_token` to `vault/secrets.yml` (see Secrets section below).
4. Set `cloudflared_enabled: true` in `group_vars/all/features.yml`.
5. If using BunkerWeb: ensure the hostnames are in `bunkerweb_server_names` (no changes to `cloudflared_ingress` needed). If not using BunkerWeb: populate `cloudflared_ingress`.

DNS CNAME records for each hostname can be configured either:
- **In the Cloudflare dashboard** when you configure the tunnel routes (recommended — done automatically).
- Or manually in Cloudflare DNS as `<hostname> CNAME <tunnel-id>.cfargotunnel.com`.

## Enabling this role

### With BunkerWeb WAF (recommended)

1. Set both `cloudflared_enabled: true` and `bunkerweb_enabled: true` in `group_vars/all/features.yml`.
2. List your public hostnames in `bunkerweb_server_names`:

   ```yaml
   bunkerweb_server_names:
     - "app.example.com"
     - "admin.example.com"
   ```

3. Add your tunnel token to `vault/secrets.yml`:

   ```yaml
   vault_cloudflared_tunnel_token: "eyJhIjoiYW..."
   ```

4. Run the playbook:

   ```bash
   ansible-playbook playbook.yml -i inventory/hosts.ini --tags cloudflared,bunkerweb --ask-vault-pass
   ```

### Without BunkerWeb

1. Set `cloudflared_enabled: true` in `group_vars/all/features.yml`.
2. Add your tunnel token to `vault/secrets.yml`.
3. Define ingress rules with explicit service targets:

   ```yaml
   cloudflared_ingress:
     - hostname: app.example.com
       service: http://localhost:8080
   ```

4. Run the playbook:

   ```bash
   ansible-playbook playbook.yml -i inventory/hosts.ini --tags cloudflared --ask-vault-pass
   ```

## Getting the tunnel token

The tunnel token is generated by the Cloudflare Zero Trust dashboard when you create a tunnel:

1. Sign in to [one.dash.cloudflare.com 🡽](https://one.dash.cloudflare.com/).
2. Navigate to **Networks → Tunnels**.
3. Click **Create a tunnel**.
4. Name your tunnel (e.g. `myserver-tunnel`).
5. On the **Install connector** step, select **Linux** and look for the `--token` argument in the displayed command. The long base64 string after `--token` is your tunnel token.
6. Copy that token into `vault/secrets.yml` as `vault_cloudflared_tunnel_token`.

The same token can be reused across playbook runs — it identifies the tunnel persistently. If you rotate the token (e.g. after a suspected leak), update `vault/secrets.yml`, delete `/etc/systemd/system/cloudflared.service` on the host, and re-run the playbook.

## Variables

**`group_vars/all/features.yml`:**

| Variable | Default | Description |
|---|---|---|
| `cloudflared_enabled` | `false` | Set `true` to install and activate the tunnel connector |
| `cloudflared_ingress` | `[]` | Direct-to-service routes, bypassing the WAF (see below) |

**`group_vars/all/advanced.yml`:**

| Variable | Default | Description |
|---|---|---|
| `bunkerweb_cloudflared_real_ip_from` | `"127.0.0.1 172.16.0.0/12"` | IP ranges trusted for real-IP extraction; only active when `cloudflared_enabled: true` |

### `cloudflared_ingress`

When `bunkerweb_enabled: true`, **you do not need `cloudflared_ingress`** for web-facing services. List those hostnames in `bunkerweb_server_names` instead — cloudflared routes them through BunkerWeb automatically.

Use `cloudflared_ingress` only for services that should **not** go through the WAF (non-HTTP protocols, or services intentionally excluded):

```yaml
cloudflared_ingress:
  - hostname: db.example.com
    service: tcp://localhost:5432   # database — not HTTP, can't go through BunkerWeb
  - hostname: ssh.example.com
    service: ssh://localhost:22     # SSH browser terminal
```

When `bunkerweb_enabled: false`, use `cloudflared_ingress` for all routes:

```yaml
cloudflared_ingress:
  - hostname: app.example.com
    service: http://localhost:8080
  - hostname: admin.example.com
    service: http://localhost:9000
```

**`service`** URL formats:

| Protocol | Example | Notes |
|---|---|---|
| `http://` | `http://localhost:8080` | Plain HTTP to local service |
| `https://` | `https://localhost:8443` | HTTPS to local service (self-signed cert OK) |
| `tcp://` | `tcp://localhost:5432` | Raw TCP — requires a Zero Trust Access policy |
| `ssh://` | `ssh://localhost:22` | SSH via browser terminal — requires Zero Trust |
| `http_status:404` | — | Catch-all (appended automatically; do not add manually) |

### Secret

| Secret | Where to get it |
|---|---|
| `vault_cloudflared_tunnel_token` | Cloudflare Zero Trust dashboard → Networks → Tunnels → (your tunnel) → Configure → Token |

## Verifying the tunnel

After the role runs, check that the connector is connected:

```bash
# On the server — show active tunnel connections
cloudflared tunnel info

# Check the service is running
systemctl status cloudflared

# Follow tunnel logs
journalctl -u cloudflared -f
```

In the Cloudflare Zero Trust dashboard (**Networks → Tunnels**), your tunnel should show a green **Healthy** status with connector count ≥ 1.

Test a configured route:

```bash
# From any machine — the public hostname should resolve and respond
curl -I https://app.example.com
```

## Removal

Set `cloudflared_enabled: false` in `group_vars/all/features.yml` and re-run the playbook. The role will:

1. Stop and disable the `cloudflared` systemd service.
2. Run `cloudflared service uninstall` to remove the systemd unit.
3. Remove the `cloudflared` package (or binary on openSUSE).

The `/etc/cloudflared/` directory and config file are intentionally left in place (standard package manager behaviour for config files) so that re-enabling the feature restores previous ingress rules without reconfiguration.

To also remove the config directory:

```bash
rm -rf /etc/cloudflared
```

## Firewall integration

**This role opens no firewall ports.**

cloudflared makes outbound HTTPS connections (TCP 443) and QUIC connections (UDP 443) to Cloudflare's edge. The default UFW outbound policy (`allow all`) already permits these. Inbound request traffic travels back through those same established outbound connections — UDP 443 outbound to Cloudflare's edge IP acts as the return path for inbound HTTP requests. No dedicated inbound rule is required.

This is fundamentally different from every other tunnel approach:

| Approach | Inbound ports opened |
|---|---|
| Direct exposure | 80, 443 |
| Tailscale | UDP 41641 (WireGuard) |
| Cloudflare Tunnel | **None** |

## Security considerations

**TLS inside the tunnel:** By default, cloudflared forwards requests to local services over plain HTTP (e.g. `http://localhost:8080`). This is acceptable because the connection is on the loopback interface and never leaves the host. If you require end-to-end encryption (e.g. for compliance), configure `service: https://localhost:8443` and run your container with TLS enabled.

**Token security:** The tunnel token is embedded in the systemd unit file at `/etc/systemd/system/cloudflared.service` and is readable only by root. Do not print or log it. A compromised token allows an attacker to register additional connectors for your tunnel and intercept or proxy your traffic. Rotate via the Cloudflare dashboard if you suspect compromise.

**Access policies:** By default, any URL accessible at `app.example.com` is publicly reachable. To require authentication before users can access a tunnelled service, add a Zero Trust Access application in the Cloudflare dashboard (Access → Applications → Add an application → Self-hosted). This applies identity-aware access control (SSO via Google, GitHub, etc.) without any changes to this playbook.

**Ingress catch-all:** The config template always appends `service: http_status:404` as the final catch-all rule. This prevents cloudflared from proxying requests for hostnames not explicitly listed in `cloudflared_ingress`. Without a catch-all, cloudflared rejects the config entirely — but an explicit 404 is clearer than the default behaviour.
