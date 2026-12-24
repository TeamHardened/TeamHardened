# Role: cloudflared

![Layer: network edge](../../docs/diagrams/layer-network-edge.svg)

## In one sentence

Cloudflare Tunnel publishes your web services through Cloudflare without opening any inbound port: a small connector on the server dials out to Cloudflare, and visitors' requests come back through that connection.

**Assumes:** a Cloudflare account with your domain, and a tunnel created in its dashboard. **Builds on:** [BunkerWeb](../bunkerweb/README.md), which should sit behind the tunnel, and the [firewall](../firewall/README.md), which opens the tunnel's outbound port under egress filtering. Off by default (`cloudflared_enabled`). To compare it with Tailscale, WireGuard and knockd, see [Choosing a remote-access role](../../docs/remote-access.md).

## Concepts

### A door opened from the inside

<details>
<summary>A Cloudflare Tunnel: in through a door opened from inside</summary>

A visitor asks for app.example.com, which resolves to Cloudflare. The Cloudflare edge terminates TLS, absorbs DDoS traffic, can apply an Access policy, routes by the rules set in the dashboard, and adds the CF-Connecting-IP header. The server has no inbound port open: cloudflared, running as a throwaway user in a systemd sandbox with its token handed over by systemd, dials out to the edge on port 7844 and requests come back through that tunnel. cloudflared passes them to BunkerWeb on localhost:80, which trusts the visitor-address header only from this host, and BunkerWeb forwards them to the project on 127.0.0.1 and its upstream port. A dashboard route that points straight at a port skips the WAF.

</details>

![A Cloudflare Tunnel: in through a door opened from inside](diagrams/tunnel.svg)

A web server normally waits for visitors on ports 80 and 443, so its address is public and every scanner on the internet reaches it. With a tunnel, the connector (`cloudflared`) opens connections from the server to Cloudflare's edge (port 7844), and Cloudflare sends visitors' requests back through them. The server opens no inbound port, and its address appears in no DNS record: your hostnames point at Cloudflare.

### Routing is configured in the Cloudflare dashboard

Which public hostname goes to which local service is set in Cloudflare's dashboard, not on the server: the connector learns the routes from Cloudflare. That is convenient (changes apply in seconds), but anyone who can edit the tunnel in your Cloudflare account can publish any port on this server's loopback, including one that skips the WAF. Treat Cloudflare access like root access, with MFA.

### The connector holds a key, and faces the internet

The **tunnel token** is the connector's only credential: whoever has it can run their own connector for your tunnel and receive part of your visitors' requests. And `cloudflared` is the process that parses everything arriving from the internet. So the token is kept out of every place other users can read, and the connector runs without root, in a sandbox.

## How this project hardens it

### Security threats addressed

| Threat | Mitigation in the code |
|---|---|
| The server's address and web ports exposed to scanners | the tunnel, with no inbound port; visitors pass the WAF first ([Routing](#routing)) |
| A stolen tunnel token | [a root-only file](tasks/configure.yml#L43 "§doc cloudflared.token"), [handed to the service by systemd](templates/cloudflared.service.j2#L70 "§doc cloudflared.credential"), never in the unit or `ps` |
| A compromised connector taking over the host | [no root: a throwaway user in a sandbox](templates/cloudflared.service.j2#L54 "§doc cloudflared.sandbox"), [only a service's system calls](templates/cloudflared.service.j2#L175 "§doc cloudflared.syscalls") |
| Visitors' real addresses lost behind the tunnel | BunkerWeb [trusts Cloudflare's header from this host only](../bunkerweb/templates/waf-compose.yml.j2#L152 "§doc bw.compose-cloudflare") |
| The tunnel cut off by egress filtering | [port 7844 opened outbound](../firewall/tasks/egress.yml#L588 "§doc firewall.egress-cloudflared") |
| A connector left running after it is turned off | [service, units and token removed](tasks/main.yml#L76 "§doc cloudflared.disable") |
| An update that bypasses review | cloudflared's own updater never installed; [a checksum-verified binary on openSUSE](tasks/install.yml#L272 "§doc cloudflared.suse") |
| A tampered package | [the signing key checked](tasks/install.yml#L105 "§doc cloudflared.key") against [a pinned fingerprint](vars/Debian.yml#L27 "§doc cloudflared.fingerprint") |

### Security measures in detail

<details id="token-security">
<summary><strong>The token kept out of sight</strong></summary>

> **The token is in `/etc/cloudflared/token` (root, 0600) and nowhere else on the host.**
>
> Cloudflare's own `cloudflared service install <token>` puts the token on the unit's `ExecStart` line, where `systemctl show` and `ps` reveal it to every local user. This role writes its own unit instead: systemd, as root, reads the token file at each start and hands the service a private read-only copy (`LoadCredential=`), passed as `--token-file`. A token-bearing unit written that way by hand is overwritten, and the token is deleted when the connector is turned off.
>
> **In the code:** [the token file](tasks/configure.yml#L43 "§doc cloudflared.token"), [the credential](templates/cloudflared.service.j2#L70 "§doc cloudflared.credential").

</details>

<details id="sandboxing-cloudflared-does-not-run-as-root">
<summary><strong>Not root: a throwaway account in a sandbox</strong></summary>

> **cloudflared runs as a user systemd creates at each start and deletes at stop, with no capabilities, on a read-only system.**
>
> Cloudflare's unit runs it as root, unconfined: one bug in it or its libraries would own the host. Here:
>
> | Setting | What it stops |
> |---|---|
> | `DynamicUser=yes`, `PrivateUsers=yes` | a fresh UID with no home, shell, groups or files; nothing persists |
> | empty `CapabilityBoundingSet=`, `NoNewPrivileges=yes`, `RestrictSUIDSGID=yes` | no capabilities, and no way to regain them |
> | `ProtectSystem=strict`, `ProtectHome=yes`, `PrivateTmp=yes`, `PrivateDevices=yes` | a read-only system, no homes, a private `/tmp`, no devices |
> | `ProtectKernel*`, `ProtectControlGroups`, `ProtectClock`, `ProtectHostname` | no kernel settings, modules or logs; no cgroups, clock or hostname |
> | `ProtectProc=invisible`, `ProcSubset=pid` | other processes and system-wide `/proc` files hidden |
> | `RestrictAddressFamilies=AF_INET AF_INET6 AF_UNIX` | no raw sockets, no netlink |
> | `RestrictNamespaces`, `MemoryDenyWriteExecute`, `LockPersonality`, `RestrictRealtime` | common exploit techniques |
> | `SystemCallFilter=@system-service ~@privileged @resources` | system calls a network service never makes fail with `EPERM` |
>
> `systemd-analyze security cloudflared.service` rates it 1.1 ("OK"), against 9.6 ("UNSAFE") for Cloudflare's unit. The sandbox protects the host, not the tunnel: a compromised connector can still read its token copy and reach every service the dashboard routes to.
>
> **In the code:** [the account and sandbox](templates/cloudflared.service.j2#L54 "§doc cloudflared.sandbox"), [the system call filter](templates/cloudflared.service.j2#L175 "§doc cloudflared.syscalls").

</details>

<details id="routing">
<summary><strong>Visitors through the WAF</strong></summary>

> **Every web route should point at `http://localhost:80`, BunkerWeb, which then forwards to the project.**
>
> A route straight to a project's port (`http://localhost:8090`) skips the WAF, and nothing on the host can prevent it, so review the routes whenever you add one. With `cloudflared_enabled`, BunkerWeb takes the visitor's address from Cloudflare's `CF-Connecting-IP` header, but only on connections from this host itself, so rate limits and bans hit the real visitor and nobody else can fake the header.
>
> **In the code:** [BunkerWeb's real-address setting](../bunkerweb/templates/waf-compose.yml.j2#L152 "§doc bw.compose-cloudflare").

</details>

<details id="firewall-integration">
<summary><strong>No inbound port; port 7844 outbound</strong></summary>

> **The role opens no inbound port; with egress filtering the firewall opens TCP and UDP 7844 outbound.**
>
> cloudflared reaches Cloudflare's edge on 7844 (QUIC over UDP, or HTTP/2 over TCP when UDP is blocked); its 443 traffic (update checks) is optional, and already allowed for package updates.
>
> **In the code:** [the egress rules](../firewall/tasks/egress.yml#L588 "§doc firewall.egress-cloudflared").

</details>

<details id="updates">
<summary><strong>Updates you control</strong></summary>

> **On Debian/Ubuntu and RHEL, Cloudflare's package follows the vendor package policy; on openSUSE, a binary verified against its release checksum; cloudflared's own updater is off.**
>
> Cloudflare publishes no zypper repository, so openSUSE gets the release binary, checked against the SHA256 list in its release notes (`auto`, newest release) or against checksums you committed (`pinned`, `cloudflared_suse_version`). `cloudflared-update.timer`, which would replace the binary behind the playbook's back, is never installed: the role writes its own unit instead of running `cloudflared service install`.
>
> **Configurable:** `standalone_tools_update_policy`, `cloudflared_suse_version`, `cloudflared_suse_sha256_amd64`/`_arm64`. **In the code:** [openSUSE](tasks/install.yml#L272 "§doc cloudflared.suse"), [the settings](defaults/main.yml#L10 "§doc cloudflared.settings").

</details>

<details id="removal">
<summary><strong>Turning it off removes the connector and its token</strong></summary>

> **With `cloudflared_enabled: false` the service, its units (and any drop-ins), the token file and the package are removed.**
>
> The tunnel and its routes stay in your Cloudflare account; delete the tunnel there to invalidate the token everywhere.
>
> **In the code:** [the removal](tasks/main.yml#L76 "§doc cloudflared.disable").

</details>

<details id="repository-signing-key-verification">
<summary><strong>Repository signing key verification</strong></summary>

> **The play stops before installing cloudflared if the downloaded signing key does not match the pinned fingerprint.**
>
> The pinned key is `CC94 B39C 77AE 7342 A68B 8962 8A68 2D30 8D4E 5E73` (CloudFlare Software Packaging 2025; Cloudflare does not print it, computed from the download on 2026-10-04). On RHEL the repository is written by the role, not downloaded as a `.repo` file. If the key is rotated, the play stops with `SECURITY CHECK FAILED`: confirm the new fingerprint with Cloudflare, never from the error.
>
> **In the code:** [the check](tasks/install.yml#L105 "§doc cloudflared.key"), [the pin](vars/Debian.yml#L27 "§doc cloudflared.fingerprint").

</details>

## On your runtime

<details>
<summary><strong>Podman</strong> (default) and <strong>Docker</strong> — routes to <code>localhost:80</code></summary>

On both, `localhost:80` on the host reaches BunkerWeb (on Podman through the firewall's redirect to its port 8080), and the WAF trusts the header from loopback and the host's own addresses.

</details>

<details>
<summary><strong>Kubernetes</strong></summary>

The role runs the connector on the host. Point routes at a port the cluster's WAF listens on from the node; running cloudflared inside the cluster instead is outside this role.

</details>

## Check it yourself

1. **The tunnel is connected:**

   ```bash
   curl -s http://127.0.0.1:20241/ready
   ```

   `"readyConnections"` above 0 (the dashboard shows the tunnel **Healthy**).

2. **The token appears nowhere else:**

   ```bash
   systemctl cat cloudflared | grep -c token-file
   ps -o args= -C cloudflared
   sudo ls -l /etc/cloudflared/token
   ```

   The unit and the process name only `--token-file /run/credentials/cloudflared.service/token`; the file is `-rw------- root root`.

3. **It does not run as root:**

   ```bash
   ps -o user,args -C cloudflared
   sudo systemd-analyze security cloudflared.service | tail -1
   ```

   A user named `cloudflared` (or a number), never `root`, and an exposure of about 1.1.

4. **No inbound port:**

   ```bash
   sudo ss -ltnp | grep cloudflared
   ```

   Only `127.0.0.1:20241` (its metrics and readiness).

## Running it

### Enabling

1. In the [Zero Trust dashboard 🡽](https://one.dash.cloudflare.com/): **Networks → Tunnels → Create a tunnel → Cloudflared**, and copy the token from the install command (the string after `--token`).
2. Add it to `secrets.yml` as `vault_cloudflared_tunnel_token`, and set [`cloudflared_enabled: true`](../common/defaults/main/access.yml#L181 "§doc cloudflared.enable-setting").
3. Run the playbook with `--tags cloudflared`.
4. In the dashboard, add a **published application** route per hostname, with Service URL `http://localhost:80` (the WAF; list the hostname in the project's `waf.server_names`). The dashboard creates the DNS record.

### Requiring a login

Any hostname you publish is public. To require a login first, add a Zero Trust **Access** application for it in the dashboard (Access → Applications → Self-hosted).

### Rotating the token

After a suspected leak or when someone with dashboard access leaves: regenerate the token on the tunnel's page, put it in `secrets.yml`, and run the playbook with `--tags cloudflared`. The connector restarts with the new token.

### The ICMP proxy

`cloudflared_icmp_proxy_enabled: true` loosens the sandbox (system-wide `/proc` readable) so `ping` and `traceroute` from WARP clients work through private-network routes. Leave it off unless you use private-network routing; without it, cloudflared logs one expected warning about `ping_group_range` at start. ([settings](defaults/main.yml#L10 "§doc cloudflared.settings"))

### When the sandbox blocks a new release

`journalctl -u cloudflared` then shows `operation not permitted`. Relax only that setting in a drop-in (`sudo systemctl edit cloudflared`) and report it; the drop-in is removed when cloudflared is turned off.

## Where it lives in the code

- **Settings you change:** [on or off](../common/defaults/main/access.yml#L181 "§doc cloudflared.enable-setting"); [openSUSE pin, ICMP proxy](defaults/main.yml#L10 "§doc cloudflared.settings"); `vault_cloudflared_tunnel_token` (`secrets.yml`).
- **Installation:** [what the role sets up](tasks/main.yml#L2 "§doc cloudflared.overview") · [the key check](tasks/install.yml#L105 "§doc cloudflared.key") · [the pin](vars/Debian.yml#L27 "§doc cloudflared.fingerprint") · [openSUSE](tasks/install.yml#L272 "§doc cloudflared.suse")
- **The connector:** [the token file](tasks/configure.yml#L43 "§doc cloudflared.token") · [the status check](tasks/configure.yml#L125 "§doc cloudflared.status") · `templates/cloudflared.service.j2`: [account and sandbox](templates/cloudflared.service.j2#L54 "§doc cloudflared.sandbox") · [the credential](templates/cloudflared.service.j2#L70 "§doc cloudflared.credential") · [system calls](templates/cloudflared.service.j2#L175 "§doc cloudflared.syscalls") · [turning it off](tasks/main.yml#L76 "§doc cloudflared.disable")
- **Elsewhere:** [the egress rules](../firewall/tasks/egress.yml#L588 "§doc firewall.egress-cloudflared") · [BunkerWeb's real-address setting](../bunkerweb/templates/waf-compose.yml.j2#L152 "§doc bw.compose-cloudflare")
- **Tests:** the [docker_root scenario](../../molecule/README.md#moleculedocker_root--the-root-docker-daemon-and-ufw-firewall--logging--docker-roles) reaches Cloudflare's tunnel endpoint through egress filtering. The connector itself is not tested: a tunnel needs a Cloudflare account.

## Trade-offs

- **Cloudflare sees every request in clear** (it terminates TLS), and routing lives in your Cloudflare account; the service is proprietary ([NON_FOSS.md](../../NON_FOSS.md)).
- **A dashboard route can skip the WAF**, and nothing on the host can stop it.
- **Anyone with tunnel edit rights at Cloudflare can publish any loopback port** of this server.
- **A compromised connector can still leak its token** and reach the routed services; rotate the token after an incident.
- **Not tested end to end** here (see above).

## Going further

- [Cloudflare Tunnel 🡽](https://developers.cloudflare.com/cloudflare-one/connections/connect-networks/): routes, Access policies and private networks.
- [systemd credentials 🡽](https://systemd.io/CREDENTIALS/): how the token reaches the service.
- [docs/remote-access.md](../../docs/remote-access.md): the tunnel compared with Tailscale, WireGuard and knockd.
