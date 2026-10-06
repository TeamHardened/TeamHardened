# Role: cloudflared

Installs and configures [Cloudflare Tunnel 🡽](https://developers.cloudflare.com/cloudflare-one/connections/connect-networks/) (`cloudflared`). When enabled, this host connects outbound to Cloudflare's edge and exposes container services via a secure tunnel — no inbound firewall ports are opened.

## What problem does this solve?

The default firewall posture of this playbook is deny-all inbound. Exposing a web service traditionally requires opening port 80 or 443, which puts the host's public IP in DNS and makes it a direct target for DDoS attacks, scanners, and brute-force attempts.

Cloudflare Tunnel solves this differently:

1. `cloudflared` connects **outbound** to Cloudflare's edge over HTTPS/QUIC.
2. You map public hostnames (e.g. `app.example.com`) to local service URLs (e.g. `http://localhost:80`) in the Cloudflare dashboard (see [Routing is configured in the Cloudflare dashboard](#routing-is-configured-in-the-cloudflare-dashboard)).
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
3. This role writes the token to `/etc/cloudflared/token` (readable by root only) and installs its own systemd unit that runs `cloudflared tunnel run --token-file /etc/cloudflared/token` (see [Token security](#token-security)).
4. The daemon opens 4 outbound connections to different Cloudflare edge locations (for redundancy).
5. Cloudflare sends this connector its routing table (public hostname → local service), which you maintain in the dashboard.
6. Requests for those hostnames travel through the tunnel, and `cloudflared` forwards each one to its local service URL.

## Routing is configured in the Cloudflare dashboard

A tunnel created in the dashboard and run with its token is **remotely managed** ([Cloudflare: tunnel configuration 🡽](https://developers.cloudflare.com/cloudflare-one/networks/connectors/cloudflare-tunnel/configure-tunnels/)). Its routes (which public hostname reaches which local service) are stored at Cloudflare and pushed to the connector; an `ingress:` section in a local `/etc/cloudflared/config.yml` is ignored. This playbook therefore does **not** manage routes. It installs the connector, keeps the token safe, and keeps the connector running. (Earlier versions of this role wrote a local ingress file from `cloudflared_ingress` and `bunkerweb_server_names`. It never had any effect and has been removed, along with `cloudflared_ingress`.)

To publish a hostname, in the Cloudflare dashboard open **Tunnels → (your tunnel) → Routes → Add route → Published application** ([Cloudflare: published applications 🡽](https://developers.cloudflare.com/cloudflare-one/networks/connectors/cloudflare-tunnel/routing-to-tunnel/)) and fill in:

| Field | With BunkerWeb (`bunkerweb_enabled: true`) | Without BunkerWeb |
|---|---|---|
| Hostname | `app.example.com` (also list it in `bunkerweb_server_names`) | `app.example.com` |
| Service URL | `http://localhost:80` (BunkerWeb's HTTP listener) | The container's published port, e.g. `http://localhost:8080` |

The dashboard creates the DNS record (`app.example.com CNAME <tunnel-id>.cfargotunnel.com`) for you. Repeat for each hostname. Changes take effect within seconds, without touching the host or re-running the playbook.

**With BunkerWeb, every web hostname must point at `http://localhost:80`.** BunkerWeb then applies full WAF inspection (ModSecurity OWASP CRS, rate limiting, bot filtering, bad behaviour detection) and proxies the request to the right container:

```
Internet → Cloudflare edge → cloudflared tunnel → BunkerWeb WAF (localhost:80) → container
```

> ⚠️ **A hostname whose Service URL points straight at a container port (for example `http://localhost:8080`) bypasses the WAF entirely**, even with `bunkerweb_enabled: true`:
>
> ```
> Internet → Cloudflare edge → cloudflared tunnel → container (no WAF)
> ```
>
> Nothing on the host can stop a dashboard route from doing this, so review the tunnel's routes whenever you add one. Use direct routes only for services that cannot go through BunkerWeb (non-HTTP protocols) and protect those with a Cloudflare Access policy (see [Security considerations](#security-considerations)).

Service URL formats you can use in the dashboard:

| Protocol | Example | Notes |
|---|---|---|
| `http://` | `http://localhost:80` | Plain HTTP to a local service (BunkerWeb or a container) |
| `https://` | `https://localhost:8443` | HTTPS to a local service (enable "No TLS Verify" for a self-signed certificate) |
| `tcp://` | `tcp://localhost:5432` | Raw TCP — protect it with a Zero Trust Access policy |
| `ssh://` | `ssh://localhost:22` | SSH via browser terminal — protect it with a Zero Trust Access policy |

Requests for a hostname with no matching route receive HTTP 404 from Cloudflare's catch-all rule, which the dashboard always keeps last.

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
5. Add a published application route for each public hostname in the dashboard (see [Routing is configured in the Cloudflare dashboard](#routing-is-configured-in-the-cloudflare-dashboard)). The dashboard also creates each hostname's DNS record.

## Enabling this role

### With BunkerWeb WAF (recommended)

1. Set both `cloudflared_enabled: true` and `bunkerweb_enabled: true` in `group_vars/all/features.yml`.
2. List your public hostnames in `bunkerweb_server_names` (BunkerWeb uses them to decide which sites it serves):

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

5. In the Cloudflare dashboard, add a published application route for each of those hostnames with Service URL `http://localhost:80` .

### Without BunkerWeb

1. Set `cloudflared_enabled: true` in `group_vars/all/features.yml`.
2. Add your tunnel token to `vault/secrets.yml`.
3. Run the playbook:

   ```bash
   ansible-playbook playbook.yml -i inventory/hosts.ini --tags cloudflared --ask-vault-pass
   ```

4. In the Cloudflare dashboard, add a published application route for each hostname, pointing at the container's port (e.g. `http://localhost:8080`). These routes have no WAF in front of them.

## Getting the tunnel token

The tunnel token is generated by the Cloudflare Zero Trust dashboard when you create a tunnel:

1. Sign in to [one.dash.cloudflare.com 🡽](https://one.dash.cloudflare.com/).
2. Navigate to **Networks → Tunnels**.
3. Click **Create a tunnel**.
4. Name your tunnel (e.g. `myserver-tunnel`).
5. On the **Install connector** step, select **Linux** and look for the `--token` argument in the displayed command. The long base64 string after `--token` is your tunnel token.
6. Copy that token into `vault/secrets.yml` as `vault_cloudflared_tunnel_token`.

The same token can be reused across playbook runs — it identifies the tunnel persistently. To rotate it, see [Token security](#token-security).

## Variables

**`group_vars/all/features.yml`:**

| Variable | Default | Description |
|---|---|---|
| `cloudflared_enabled` | `false` | Set `true` to install and activate the tunnel connector |

There is no routing variable: routes are configured in the Cloudflare dashboard (see [Routing is configured in the Cloudflare dashboard](#routing-is-configured-in-the-cloudflare-dashboard)).

**`group_vars/all/advanced.yml`:**

| Variable | Default | Description |
|---|---|---|
| `bunkerweb_cloudflared_real_ip_from` | `"127.0.0.1 172.16.0.0/12"` | IP ranges trusted for real-IP extraction; only active when `cloudflared_enabled: true` |
| `standalone_tools_update_policy` | `auto` | **openSUSE only.** `auto`: install the newest release on each playbook run, verified against the SHA256 in its release notes. `pinned`: install exactly `cloudflared_suse_version` . Shared with Trivy, kube-bench and Proton Mail Bridge. |
| `cloudflared_suse_version` | `"2026.9.3"` | openSUSE only: version for pinned mode (and the fallback when GitHub is unreachable on a first install) |
| `cloudflared_suse_checksum_amd64` / `cloudflared_suse_checksum_arm64` | (2026.9.3 values) | openSUSE only: SHA256 of `cloudflared-linux-amd64` / `cloudflared-linux-arm64` for `cloudflared_suse_version` |

### Secret

| Secret | Where to get it |
|---|---|
| `vault_cloudflared_tunnel_token` | Cloudflare Zero Trust dashboard → Networks → Tunnels → (your tunnel) → Configure → Token |

## Verifying the tunnel

After the role runs, check that the connector is connected:

```bash
# On the server — "readyConnections" > 0 means the tunnel is connected
curl -s http://127.0.0.1:20241/ready

# Check the service is running
systemctl status cloudflared

# Follow tunnel logs
journalctl -u cloudflared -f
```

In the Cloudflare Zero Trust dashboard (**Networks → Tunnels**), your tunnel should show a green **Healthy** status with connector count ≥ 1.

The playbook runs the same `/ready` check after starting the connector and prints a warning if the tunnel has no edge connections. (`cloudflared tunnel info` does not work on a token-only host: it needs the account certificate from `cloudflared tunnel login`.)

Test a configured route:

```bash
# From any machine — the public hostname should resolve and respond
curl -I https://app.example.com
```

## Removal

Set `cloudflared_enabled: false` in `group_vars/all/features.yml` and re-run the playbook. The role runs on every host, whether or not cloudflared is enabled, so that disabling it really takes the tunnel down. On a host with cloudflared disabled it will:

1. Stop and disable the `cloudflared` service (and the legacy `cloudflared-update.timer` , if an old version of the role created it).
2. Delete the systemd units (`/etc/systemd/system/cloudflared.service` and any legacy `cloudflared-update.*` units).
3. Delete the tunnel token file `/etc/cloudflared/token` .
4. Remove the `cloudflared` package (or binary on openSUSE).
5. Remove `/etc/vendor-packages.d/cloudflared.list` .

On hosts that never had cloudflared, these steps change nothing.

The `/etc/cloudflared/` directory itself is left in place in case it holds files you created. Removing the connector from the host does not delete the tunnel or its routes at Cloudflare; delete the tunnel in the dashboard if you no longer need it (that also invalidates the token everywhere).

To also remove the directory:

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

## Package updates

On Debian/Ubuntu and RHEL, `cloudflared` is installed from Cloudflare's own repository, which the distro's automatic security updates never touch. The role therefore registers it in `/etc/vendor-packages.d/cloudflared.list` , and the base role's [vendor package update mechanism](../base/README.md#10-vendor-package-updates) keeps it patched according to `vendor_packages_update_policy` : by default (`auto`) it is upgraded daily and you get an email listing `old → new`; with `pinned` it is installed at the exact version in `vendor_package_versions` , held, and a weekly email tells you when a newer release exists. The linked section explains how to pin a fleet and how to bump a pin. Removing the role (`cloudflared_enabled: false`) also removes the list file.

### openSUSE: binary from GitHub releases

Cloudflare publishes no zypper repository, so on openSUSE `cloudflared` is a single binary downloaded from Cloudflare's [GitHub releases 🡽](https://github.com/cloudflare/cloudflared/releases) to `/usr/local/bin/cloudflared` (x86_64 and aarch64). Earlier versions of this role downloaded `releases/latest` with no checksum at all; the binary is now always a specific version whose SHA256 is checked **before** it replaces the installed one. Which version is set by `standalone_tools_update_policy` in `group_vars/all/advanced.yml` :

| | `auto` (default) | `pinned` |
|---|---|---|
| Version | Newest release, looked up through the GitHub API on **each playbook run** | Exactly `cloudflared_suse_version` |
| Verified against | The "SHA256 Checksums" list in that release's notes, written by Cloudflare's release automation (Cloudflare publishes no separate checksums file or signature for the raw binaries) | `cloudflared_suse_checksum_amd64` / `_arm64` , committed in your repository |
| Newer release | Installed on the next run, then the daemon restarts | Not installed; each run prints a ⚠️ notice |
| GitHub unreachable | Keeps the installed version (or installs the pinned one, verified, on a fresh host) | Unaffected |

If the release notes have no checksum for the asset, the play stops and installs nothing. A version newer than the pin is never downgraded automatically. Auto mode protects against tampered downloads but trusts whatever Cloudflare publishes; pinned mode only installs what you reviewed.

**Bumping the pin:** read the release notes, then copy the two checksums from them and confirm them against your own download:

```bash
V=2026.9.3
curl -s "https://api.github.com/repos/cloudflare/cloudflared/releases/tags/$V" \
  | python3 -c 'import json,sys; print(json.load(sys.stdin)["body"])' | grep -E '^cloudflared-linux-(amd64|arm64):'
curl -sL "https://github.com/cloudflare/cloudflared/releases/download/$V/cloudflared-linux-amd64" | sha256sum
```

Set `cloudflared_suse_version` , `cloudflared_suse_checksum_amd64` and `cloudflared_suse_checksum_arm64` in `group_vars/all/advanced.yml` and re-run with `--tags cloudflared` .

### cloudflared's own self-updater is disabled

Cloudflare's `cloudflared service install` normally also creates `cloudflared-update.timer` , which runs `cloudflared update` every day. On the openSUSE binary install that would replace the binary behind the playbook's back, bypassing both the checksum check and a pin. This role does not use `service install` at all (it writes its own unit, see [Token security](#token-security)), runs the daemon with `--no-autoupdate` , and stops and disables a `cloudflared-update.timer` left by an earlier version of the role on every distribution. (Package builds on Debian/RHEL refuse to self-update anyway; the vendor package updater above keeps them current.)

## Security considerations

**TLS inside the tunnel:** By default, cloudflared forwards requests to local services over plain HTTP (e.g. `http://localhost:80`). This is acceptable because the connection is on the loopback interface and never leaves the host. If you require end-to-end encryption (e.g. for compliance), use an `https://localhost:8443` Service URL in the dashboard and run your container with TLS enabled.

### Token security

**The tunnel token is stored in `/etc/cloudflared/token` (owner root, mode `0600`) and nowhere else on the host.**

The token is the tunnel's only credential: anyone who has it can run their own connector for your tunnel, and Cloudflare will then send part of your visitors' requests to the attacker's machine. Cloudflare's documented `cloudflared service install <token>` (which earlier versions of this role used) writes the token onto the `ExecStart=` line of the systemd unit. systemd exposes unit definitions to every local user (`systemctl show -p ExecStart cloudflared` needs no sudo, whatever the file's permissions), and the running process shows the token in `ps` output to every user on the host.

This role instead:

- writes the token to `/etc/cloudflared/token` (root:root `0600`, inside a `0750` directory), with `no_log` so it never appears in the Ansible output;
- installs its own unit at `/etc/systemd/system/cloudflared.service` that runs `cloudflared tunnel run --token-file /etc/cloudflared/token` ([run parameters 🡽](https://developers.cloudflare.com/cloudflare-one/networks/connectors/cloudflare-tunnel/configure-tunnels/run-parameters/)), so neither the unit nor the process arguments contain the token. `--token-file` needs cloudflared 2025.4.0 or newer; the role stops with an error on an older version;
- overwrites a token-bearing unit left by an earlier version of the role, and deletes the token file when `cloudflared_enabled` is set back to `false` .

Check it on the host (none of these should print the token):

```bash
systemctl cat cloudflared
ps -o args= -C cloudflared
sudo ls -l /etc/cloudflared/token    # -rw------- root root
```

**Rotating the token** (after a suspected leak, or a team member with access leaves):

1. In the dashboard, open the tunnel and regenerate (refresh) its token. This invalidates the old token for new connections.
2. Put the new token in `vault/secrets.yml` (`ansible-vault edit vault/secrets.yml`).
3. Re-run the playbook (`--tags cloudflared` is enough). The token file changes, cloudflared restarts and reconnects with the new token.

**Access policies:** By default, any URL accessible at `app.example.com` is publicly reachable. To require authentication before users can access a tunnelled service, add a Zero Trust Access application in the Cloudflare dashboard (Access → Applications → Add an application → Self-hosted). This applies identity-aware access control (SSO via Google, GitHub, etc.) without any changes to this playbook.

**Review dashboard routes:** routing lives in your Cloudflare account, so anyone with edit access to the tunnel in the dashboard can publish any port on this host's loopback interface (including one that bypasses BunkerWeb). Limit who has Cloudflare Zero Trust edit rights and require MFA on the Cloudflare account.

### Repository signing key verification

**Pins the fingerprint of Cloudflare's package signing key and stops the play if the downloaded key does not match.**

Every package from the Cloudflare repository is trusted because it is signed with Cloudflare's GPG key. Downloading that key and trusting whatever arrives ("trust on first download") means anyone who can tamper with the download (a compromised web server or CDN, a DNS hijack, a TLS-intercepting proxy) could substitute their own key and push malicious packages that install as root. This role downloads the key to `/var/cache/repo-signing-keys/cloudflared.gpg` , checks that its primary-key fingerprint(s) exactly match `cloudflared_gpg_fingerprints` in `vars/<Family>.yml` , and only then installs it (the apt keyring at `/usr/share/keyrings/cloudflare-main.gpg` , or `/etc/pki/rpm-gpg/RPM-GPG-KEY-cloudflare` plus the RPM database on RHEL) and adds the repository. The match is exact, so a key file with an extra key appended also fails. RHEL repositories point `gpgkey=` at the verified local file rather than a URL, so dnf never imports a key straight from the network.

| Family | Pinned fingerprint | Key | Corroborated by |
|---|---|---|---|
| Debian / Ubuntu, RHEL / Rocky / Alma | `CC94 B39C 77AE 7342 A68B 8962 8A68 2D30 8D4E 5E73` | CloudFlare Software Packaging 2025, no expiry | not printed by Cloudflare; computed from the download on 2026-10-04 |

On RHEL the repository is now written by `yum_repository` instead of downloading Cloudflare's `.repo` file, because a downloaded `.repo` file is itself unverified. openSUSE installs a checksum-verified binary from GitHub releases instead of a repository (see [openSUSE: binary from GitHub releases](#opensuse-binary-from-github-releases)), so no signing key is involved there.

**If the vendor rotates its key,** the play stops with a `SECURITY CHECK FAILED` message before anything is installed. Do not copy the new fingerprint from the error message, since that is exactly what an attacker would want. Inspect the downloaded key with `gpg --show-keys /var/cache/repo-signing-keys/cloudflared.gpg` , confirm the fingerprint against Cloudflare's [package repository page 🡽](https://pkg.cloudflare.com/index.html) or Cloudflare support , then update `cloudflared_gpg_fingerprints` in each affected `vars/<Family>.yml` file.
