# Role: tailscale

Installs and configures [Tailscale 🡽](https://tailscale.com/), a WireGuard-based mesh VPN. When enrolled, every host in your tailnet gets a stable `100.x.x.x` IP address that all other tailnet members can reach securely, without opening any ports on the public internet.

## What problem does this solve?

The default firewall posture of this playbook is deny-all inbound. That is the correct security stance, but it creates a usability problem: how do you access admin tools like Prometheus, Grafana, or an internal API when you cannot open public ports for them?

Traditional answers include:

- **SSH port-forwarding** (`ssh -L 9090:localhost:9090 admin@server`) — works, but requires remembering the tunnel syntax for every tool and every host.
- **Opening public ports** — increases attack surface; every open port is a potential entry point.

Tailscale's answer: every enrolled host gets a private IP on a WireGuard mesh that only your tailnet members can reach. You access `http://100.x.x.x:9090` for Prometheus the same way you would access a host on a corporate LAN. No port-forwarding incantation, no public exposure.

## How Tailscale works (brief)

1. Each device installs the Tailscale client (`tailscaled` daemon + `tailscale` CLI).
2. The device authenticates with Tailscale's coordination server using an auth key.
3. The coordination server issues a WireGuard node key and assigns a `100.x.x.x` tailnet IP.
4. Devices discover each other through the coordination server and establish direct WireGuard tunnels (or relay through DERP servers when a direct path is blocked).
5. All traffic between devices is end-to-end encrypted by WireGuard. The coordination server never sees the content of your traffic.

## Enabling this role

1. Set `tailscale_enabled: true` in `group_vars/all.yml`.
2. Get an auth key (see below) and add it to `vault/secrets.yml`:

   ```yaml
   vault_tailscale_authkey: "tskey-auth-REPLACE_WITH_YOUR_AUTH_KEY"
   ```

3. Run the playbook:

   ```bash
   ansible-playbook playbook.yml -i inventory/hosts.ini --tags tailscale --ask-vault-pass
   ```

## Getting an auth key

Auth keys are how Tailscale proves that a device is allowed to join your tailnet. Get one at:

**<https://login.tailscale.com/admin/settings/keys> 🡽**

### One-time vs. reusable keys

| Key type | When to use |
|---|---|
| **One-time** | A specific device that will be enrolled once. The key is invalidated after first use, so even if it leaks it cannot enroll additional devices. |
| **Reusable** | Machines that may be reprovisioned (wiped and re-enrolled). Running this playbook again with a reusable key re-enrolls the host without needing a new key. Recommended for servers managed by this playbook. |
| **Ephemeral** | Disposable instances (containers, CI runners) that should automatically deregister from the tailnet when the device shuts down. Not appropriate for persistent servers. |

Keys expire. Check the expiry date in the admin console and rotate before it lapses; an expired key does not affect an already-enrolled device, but re-provisioning will fail until the key is replaced in `vault/secrets.yml`.

## Variables

All variables live in `group_vars/all.yml`. See the `# Tailscale` section there for inline documentation. Quick reference:

| Variable | Default | Description |
|---|---|---|
| `tailscale_enabled` | `false` | Set `true` to activate this role |
| `tailscale_hostname` | `{{ server_hostname }}` | Name shown in the admin console |
| `tailscale_tags` | `[]` | ACL tags to apply (e.g. `["tag:server"]`) |
| `tailscale_advertise_exit_node` | `false` | Route other peers' internet traffic through this host |
| `tailscale_accept_routes` | `false` | Accept subnet routes from other peers |
| `tailscale_ssh` | `false` | Enable Tailscale SSH (read the section below first) |

## Verifying the connection

After the role runs, check that the host is connected:

```bash
# On the server — show all tailnet peers and their status
tailscale status

# From any other tailnet member — test end-to-end WireGuard connectivity
tailscale ping 100.x.x.x

# Get this host's tailnet IP
tailscale ip -4
```

## Accessing services over Tailscale

Once enrolled, any service bound to `0.0.0.0` or the tailscale0 interface is reachable via the tailnet IP — without opening a public port:

```bash
# SSH directly (no port-forwarding needed)
ssh admin1@100.x.x.x

# Prometheus (running on port 9090, loopback or tailscale0 only)
http://100.x.x.x:9090

# Grafana
http://100.x.x.x:3000

# Any internal API
http://100.x.x.x:8080/api/status
```

Add the tailnet IP to your local `/etc/hosts` for convenience:

```
100.x.x.x  myserver.tailnet
```

## Firewall integration

This role adds two UFW rules:

1. **Allow all inbound traffic on `tailscale0`** — because Tailscale's WireGuard layer already handles authentication and encryption, any packet reaching `tailscale0` comes from a trusted tailnet peer. A blanket interface allow is appropriate here; per-port rules would add friction without improving security.

2. **Allow UDP port 41641** — Tailscale's WireGuard tunnel port. Opening this enables direct peer-to-peer connections, which are faster than relaying through Tailscale's DERP servers. WireGuard silently discards packets from non-tailnet peers, so this port cannot be abused by outsiders.

## Tailscale SSH

Tailscale SSH is an alternative authentication mechanism where Tailscale handles SSH logins using your identity provider (Google, GitHub, Microsoft, etc.) and Tailscale ACL policies, instead of (or alongside) SSH keys and PAM.

Benefits:

- Login with your SSO credentials — no need to distribute SSH public keys to new team members.
- Fine-grained access control: ACLs can restrict which users may SSH to which devices, with or without interactive approval ("check mode").
- Session recording: all Tailscale SSH sessions can be recorded and stored in Tailscale's audit log.

### Before enabling `tailscale_ssh: true`

**You must configure SSH ACLs in the Tailscale admin console BEFORE enabling this option.** Without an SSH ACL entry, Tailscale will reject all SSH connections — even from the admin console owner.

1. Go to <https://login.tailscale.com/admin/acls> 🡽 and add an SSH rule:

   ```json
   "ssh": [
     {
       "action": "accept",
       "src":    ["autogroup:admin"],
       "dst":    ["tag:server"],
       "users":  ["autogroup:nonroot", "root"]
     }
   ]
   ```

   This example grants admin users SSH access to all `tag:server` devices. Adjust `src`, `dst`, and `users` to match your setup.

2. Set `tailscale_tags: ["tag:server"]` in `group_vars/all.yml` so this host receives the `tag:server` ACL tag.

3. Then set `tailscale_ssh: true` and re-run the playbook.

**Important:** Tailscale SSH and standard key-based SSH coexist. The standard `sshd` on `{{ ssh_port }}` remains active. Tailscale SSH listens on the standard SSH port but only on the tailscale0 interface. You can always fall back to key-based SSH on the public interface if Tailscale SSH is misconfigured.

## Exit node

Setting `tailscale_advertise_exit_node: true` makes this host advertise itself as a Tailscale exit node. Other tailnet members can then route all their internet traffic through this host — effectively using it as a VPN endpoint.

This is useful when:

- Team members are on untrusted networks (hotels, airports) and want to tunnel traffic through a server they control.
- You need a stable egress IP for outbound connections.

It is not appropriate for:

- Hosts in data centers with metered bandwidth (exit node traffic can be significant).
- Hosts where you do not want to act as a network gateway.

Exit nodes must be enabled in the Tailscale admin console as well — advertising the route from the host is not sufficient on its own.

## Package updates

`tailscale` is installed from Tailscale's own repository, which the distro's automatic security updates never touch. The role therefore registers it in `/etc/vendor-packages.d/tailscale.list` , and the base role's [vendor package update mechanism](../base/README.md#10-vendor-package-updates) keeps it patched according to `vendor_packages_update_policy` : by default (`auto`) it is upgraded daily and you get an email listing `old → new`; with `pinned` it is installed at the exact version in `vendor_package_versions` , held, and a weekly email tells you when a newer release exists. The linked section explains how to pin a fleet and how to bump a pin.

During an upgrade `tailscaled` restarts and tailnet connections (including SSH sessions over Tailscale) drop for a few seconds; pick `vendor_packages_update_schedule` accordingly.

## Security measures in detail

### Repository signing key verification

**Pins the fingerprint of Tailscale's package signing key and stops the play if the downloaded key does not match.**

Every package from the Tailscale repository is trusted because it is signed with Tailscale's GPG key. Downloading that key and trusting whatever arrives ("trust on first download") means anyone who can tamper with the download (a compromised web server or CDN, a DNS hijack, a TLS-intercepting proxy) could substitute their own key and push malicious packages that install as root. This role downloads the key to `/var/cache/repo-signing-keys/tailscale.gpg` , checks that its primary-key fingerprint(s) exactly match `tailscale_gpg_fingerprints` in `vars/<Family>.yml` , and only then installs it (the apt keyring at `/usr/share/keyrings/tailscale-archive-keyring.gpg` , or `/etc/pki/rpm-gpg/RPM-GPG-KEY-tailscale` plus the RPM database on RHEL (the RPM database only on openSUSE)) and adds the repository. The match is exact, so a key file with an extra key appended also fails. RHEL repositories point `gpgkey=` at the verified local file rather than a URL, so dnf never imports a key straight from the network, and zypper is told not to auto-import keys.

| Family | Pinned fingerprint | Key | Corroborated by |
|---|---|---|---|
| All families | `2596 A99E AAB3 3821 893C 0A79 458C A832 957F 5868` | Tailscale Inc. (Package repository signing key), no expiry | not published by Tailscale ([request 🡽](https://github.com/tailscale/tailscale/issues/13284)); computed from the download on 2026-10-04 |

On RHEL the repository is now written by `yum_repository` instead of downloading Tailscale's `.repo` file, because a downloaded `.repo` file is itself unverified.

**If the vendor rotates its key,** the play stops with a `SECURITY CHECK FAILED` message before anything is installed. Do not copy the new fingerprint from the error message, since that is exactly what an attacker would want. Inspect the downloaded key with `gpg --show-keys /var/cache/repo-signing-keys/tailscale.gpg` , confirm the fingerprint against an official Tailscale source (Tailscale support or the [Tailscale install docs 🡽](https://tailscale.com/kb/1031/install-linux)) , then update `tailscale_gpg_fingerprints` in each affected `vars/<Family>.yml` file.

### Tailscale / Headscale mesh VPN

**Alternative mesh VPN with automatic NAT traversal; Headscale option keeps the coordination server self-hosted.**

WireGuard requires static IPs or DDNS because peers need to know each other's addresses. Tailscale's coordination layer handles dynamic addressing and NAT traversal automatically, making it practical for servers without fixed IPs or behind firewalls. The `headscale_control_url` option routes coordination through a self-hosted Headscale server instead of Tailscale's proprietary SaaS, eliminating the external cloud dependency while keeping the convenience of automatic NAT traversal.

[Read more 🡽](https://tailscale.com/)
