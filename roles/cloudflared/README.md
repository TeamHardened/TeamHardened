# Role: cloudflared

Installs and configures [Cloudflare Tunnel 🡽](https://developers.cloudflare.com/cloudflare-one/connections/connect-networks/) (`cloudflared`). When enabled, this host connects outbound to Cloudflare's edge and exposes container services via a secure tunnel — no inbound firewall ports are opened.

> **Choosing between knockd, tailscale, wireguard and cloudflared?** They solve different problems and can be combined; see [Choosing a remote-access role](../../docs/remote-access.md) .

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
3. This role writes the token to `/etc/cloudflared/token` (readable by root only) and installs its own systemd unit. systemd hands the token to cloudflared, which runs as an unprivileged, sandboxed throw-away user (see [Token security](#token-security) and [Sandboxing](#sandboxing-cloudflared-does-not-run-as-root)).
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
| `cloudflared_icmp_proxy_enabled` | `false` | ⚠️ Escape hatch. `true` relaxes the sandbox so cloudflared's ICMP proxy (ping/traceroute from WARP clients to private networks routed through this tunnel) can start. Only useful with private-network routing; see [ICMP proxy](#icmp-proxy-cloudflared_icmp_proxy_enabled) |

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
2. Delete the systemd units (`/etc/systemd/system/cloudflared.service` , any drop-in overrides in `/etc/systemd/system/cloudflared.service.d/` , and any legacy `cloudflared-update.*` units). The service's dynamic user and its credential copy of the token disappear on their own when the service stops.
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
- installs its own unit at `/etc/systemd/system/cloudflared.service` . systemd (as root) reads the token file at every start and gives the service a private read-only copy with `LoadCredential=token:/etc/cloudflared/token` ([systemd credentials 🡽](https://systemd.io/CREDENTIALS/)), at `/run/credentials/cloudflared.service/token` on an in-memory file system that only the service's own user can read. cloudflared runs `tunnel run --token-file ${CREDENTIALS_DIRECTORY}/token` ([run parameters 🡽](https://developers.cloudflare.com/cloudflare-one/networks/connectors/cloudflare-tunnel/configure-tunnels/run-parameters/)), so neither the unit nor the process arguments nor its environment contain the token. The service user itself cannot read `/etc/cloudflared/token` . `--token-file` needs cloudflared 2025.4.0 or newer; the role stops with an error on an older version;
- overwrites a token-bearing unit left by an earlier version of the role, and deletes the token file when `cloudflared_enabled` is set back to `false` .

Check it on the host (none of these should print the token):

```bash
systemctl cat cloudflared
ps -o args= -C cloudflared             # --token-file /run/credentials/cloudflared.service/token
sudo ls -l /etc/cloudflared/token      # -rw------- root root
sudo ls -l /run/credentials/cloudflared.service/   # -r--r-----+ root root token (ACL for the service user)
```

**Rotating the token** (after a suspected leak, or a team member with access leaves):

1. In the dashboard, open the tunnel and regenerate (refresh) its token. This invalidates the old token for new connections.
2. Put the new token in `vault/secrets.yml` (`ansible-vault edit vault/secrets.yml`).
3. Re-run the playbook (`--tags cloudflared` is enough). The token file changes, cloudflared restarts, systemd makes a fresh credential copy, and the connector reconnects with the new token.

### Sandboxing: cloudflared does not run as root

**cloudflared runs as a throw-away unprivileged user, with no capabilities, inside a systemd sandbox.**

cloudflared is the internet-facing process on this host: it holds connections to Cloudflare's edge, parses what arrives over them, and forwards every visitor request to a local service. Cloudflare's own `service install` unit runs it as root with no confinement, so a single vulnerability in cloudflared (or in one of its many Go dependencies), or a malicious release, would give an attacker full control of the server. The role's unit (`templates/cloudflared.service.j2` , where every setting has a comment) limits what a compromised cloudflared can do:

| Setting | What it stops |
|---|---|
| `DynamicUser=yes` , `PrivateUsers=yes` | systemd creates a fresh UID/GID (61184–65519) at each start and deletes it at stop. It has no password, home, shell or group memberships and owns no files, so an attacker gets a nobody-account that leaves nothing behind |
| `CapabilityBoundingSet=` , `AmbientCapabilities=` (both empty), `NoNewPrivileges=yes` , `RestrictSUIDSGID=yes` | No Linux capabilities, and no way to regain any through setuid binaries |
| `ProtectSystem=strict` , `ProtectHome=yes` , `PrivateTmp=yes` , `PrivateDevices=yes` , `UMask=0077` | The whole file system is read-only (cloudflared writes no files, so it needs no state or cache directory). Home directories are invisible, `/tmp` is private, and there is no access to disks or hardware devices |
| `ProtectKernelTunables/Modules/Logs=yes` , `ProtectControlGroups=yes` , `ProtectClock=yes` , `ProtectHostname=yes` | No changing sysctl settings, loading kernel modules, reading dmesg, or changing cgroups, the clock or the hostname |
| `ProtectProc=invisible` , `ProcSubset=pid` | Other users' processes are invisible, and so are system-wide `/proc` files (less reconnaissance). `ProcSubset=pid` is dropped when `cloudflared_icmp_proxy_enabled: true` |
| `RestrictAddressFamilies=AF_INET AF_INET6 AF_UNIX` | Only IPv4/IPv6 and local sockets. No raw packet sockets and no netlink (routes, firewall, interfaces) |
| `RestrictNamespaces=yes` , `RestrictRealtime=yes` , `LockPersonality=yes` , `MemoryDenyWriteExecute=yes` | Blocks common exploit techniques: new namespaces, real-time CPU hogging, personality tricks, and executing injected code from writable memory |
| `SystemCallFilter=@system-service` , `~@privileged @resources` , `SystemCallArchitectures=native` | seccomp allow-list. System calls that a normal network service never makes (mount, reboot, module loading, chown/setuid, scheduling changes, 32-bit ABI) fail with `EPERM` |

`systemd-analyze security cloudflared.service` rates the exposure of this unit at **1.1 ("OK")**, down from **9.6 ("UNSAFE")** for the previous root unit (measured on Debian 13 and Rocky Linux 10, systemd 257, cloudflared 2026.10.0). The settings this rating still flags (`PrivateNetwork=` , `IPAddressDeny=` , internet sockets) are what a tunnel connector needs to work at all.

Settings that were **not** used, and why:

- `AF_NETLINK` is not allowed. cloudflared only uses it to list network interfaces when it picks an IPv6 source address for the ICMP proxy. Without it, cloudflared uses `::` and lets the kernel choose.
- No `StateDirectory=` / `CacheDirectory=` . A token-run, remotely managed tunnel writes nothing to disk.
- `PrivateNetwork=` and `IPAddressDeny=` would cut the tunnel off from Cloudflare's edge and from the local services it forwards to.

**Verify it on the host:**

```bash
ps -o user,pid,args -C cloudflared       # USER = cloudflared (or a number such as 62260), never root
systemctl show cloudflared -p User -p DynamicUser   # User=cloudflared DynamicUser=yes
grep -E '^(Uid|CapEff|CapAmb|NoNewPrivs|Seccomp):' /proc/$(pidof cloudflared)/status
                                         # UID 61184–65519, CapEff/CapAmb all zeros, NoNewPrivs 1, Seccomp 2
sudo systemd-analyze security cloudflared.service | tail -1
```

The dynamic user exists only while the service runs. `getent passwd cloudflared` resolves it then (through systemd's `nss-systemd` module) and returns nothing after the service stops. `ps` shows the numeric UID where `nss-systemd` is not configured in `/etc/nsswitch.conf` .

**What a sandbox does not change:** the token copy is still readable by the cloudflared process, so a compromised cloudflared can still leak it (rotate it as above), and it can still reach every service that the dashboard routes to. The sandbox protects the rest of the host, not the tunnel. It also does not protect against a tampered binary being *installed*, which is why the [Repository signing key verification](#repository-signing-key-verification) and the openSUSE checksum checks exist.

**Escape hatch for troubleshooting:** if a future cloudflared release needs something the sandbox blocks, `journalctl -u cloudflared` shows `operation not permitted` / `permission denied` errors. Add a drop-in such as `systemctl edit cloudflared` to relax only the setting involved, then report it as an issue here. The role does not overwrite drop-ins in `/etc/systemd/system/cloudflared.service.d/` , so remove yours once the role is fixed. (Setting `cloudflared_enabled: false` deletes them.)

### ICMP proxy (`cloudflared_icmp_proxy_enabled`)

cloudflared contains an ICMP proxy. When you route **private networks** (CIDR routes) through the tunnel to [WARP clients 🡽](https://developers.cloudflare.com/cloudflare-one/networks/connectors/cloudflare-tunnel/private-net/), it answers their `ping` and `traceroute` to hosts behind this server. Published applications (public hostnames, the usual use of this role) never use it.

The proxy does **not** need raw sockets or `CAP_NET_RAW` . On Linux it opens unprivileged ICMP "ping sockets", which the kernel allows for any process whose group ID lies within `net.ipv4.ping_group_range` . systemd's default for that range (`0 2147483647`) includes the dynamic user's GID. Granting `CAP_NET_RAW` would not help (ping sockets ignore it) and would only add attack surface, so the role never grants it.

Before opening its IPv4 ping sockets, cloudflared reads `/proc/sys/net/ipv4/ping_group_range` . The `ProcSubset=pid` setting hides that file:

| | `false` (default) | `true` |
|---|---|---|
| `ProcSubset=pid` | set (`/proc/sys` and other system-wide `/proc` files hidden) | not set (`/proc/sys` stays read-only) |
| IPv4 ICMP proxy | does not start. cloudflared logs one `WRN ... GID ... not within ping_group_range ... no such file or directory` line at start-up. **This warning is expected** | starts (log: `ICMP proxy will use <ip> as source for IPv4`, with no warning) |
| IPv6 ICMP proxy | starts if `ping_group_range` allows the GID (cloudflared does not check the file for IPv6) | starts if `ping_group_range` allows the GID |
| Capabilities | none | none |
| `systemd-analyze security` | 1.1 | 1.1 |

cloudflared has no option to switch the ICMP proxy off, and no systemd setting can block ping sockets for a single service (`RestrictAddressFamilies=` cannot tell them apart from ordinary UDP sockets, and `SocketBindDeny=` does not apply to them). So `false` is the tightest sandbox rather than a guaranteed "ICMP off". In practice no ICMP reaches the proxy unless the dashboard routes a private network to this tunnel. To stop ICMPv6 as well, narrow the host-wide range with sysctl (e.g. `net.ipv4.ping_group_range = 1 0` , which also stops unprivileged `ping` for every local user).

> ⚠️ **Set `true` only if you use private-network routing and need ICMP through it.** The service can then read system-wide `/proc` files (kernel settings, network tables), which gives an attacker more reconnaissance after compromising cloudflared. WARP clients allowed by your Zero Trust policies can also ping any host this server reaches on the routed networks. Check `sysctl net.ipv4.ping_group_range` on the host. If the range does not cover 61184–65519 the proxy still cannot start, and cloudflared's warning says why.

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
