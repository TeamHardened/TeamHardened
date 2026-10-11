# knockd — Port Knocking Pre-Authentication for SSH

Port knocking adds a secret challenge layer in front of SSH. The SSH port is kept closed on the public internet; a client must attempt connections to a secret sequence of closed ports in order before `knockd` opens SSH access for that source IP.

> **Choosing between knockd, tailscale, wireguard and cloudflared?** They solve different problems and can be combined; see [Choosing a remote-access role](../../docs/remote-access.md) .

## What it does

1. `knockd` listens on the network interface at the raw packet level (libpcap), watching all ports without opening any of them.
2. The SSH UFW rule is removed — the SSH port appears closed to the world.
3. When `knockd` sees a SYN packet to port A, then port B, then port C (in order, within the timeout window), from the same source IP, it runs:
   ```
   ufw allow from <source_IP> to any port <ssh_port> proto tcp
   ```
4. After the configured auto-close window (or upon receiving the reverse knock sequence), the rule is removed.

## What threat it addresses

**Automated SSH scanners and credential-stuffing bots** — these tools scan for open SSH ports and attempt logins at high volume. With port knocking, `nmap` and similar scanners see a closed SSH port. The bots stop there; they never reach `sshd`.

**Targeted attackers who know your SSH port** — port knocking does not protect against an attacker who intercepts network traffic and observes the knock sequence. It is obscurity on top of cryptographic access control, not a replacement for it. SSH key authentication and TOTP 2FA remain essential.

## What it does NOT replace

- **SSH public key authentication** — still required; knockd only controls firewall access
- **TOTP 2FA** — still enforced by `sshd` after knockd opens the port
- **fail2ban** — still monitors `sshd` logs for repeated failures (belt-and-suspenders)

Consider using **Tailscale** (`tailscale_enabled: true`) as a higher-assurance alternative: WireGuard encryption protects the knock equivalent, and mutual authentication happens at the network layer rather than relying on traffic analysis by an observer.

## Variables

### features.yml

| Variable | Default | Description |
|---|---|---|
| `port_knocking_enabled` | `false` | Enable or disable port knocking |
| `port_knocking_sequence` | `[7000, 8000, 9000]` | Three-port knock sequence. **Change this before deploy.** |

### advanced.yml

| Variable | Default | Description |
|---|---|---|
| `port_knocking_seq_timeout` | `15` | Seconds to complete the sequence. All three ports must be knocked within this window. |
| `port_knocking_autoclose_seconds` | `30` | Seconds before the per-IP UFW rule is automatically revoked. Set to `0` to disable auto-close (requires manual reverse knock to close). |
| `port_knocking_interface` | `""` | Network interface to monitor. Empty string auto-detects from `ansible_facts.default_ipv4.interface`. Override for multi-homed servers. |

## Choosing a sequence

Pick three ports that are:
- **Not assigned to running services** — a port your server already uses will not produce a clean SYN to `knockd`.
- **Not in the common port list** — avoid ports 80, 443, 8080, 8443, 3306, 5432 that scanners probe routinely.
- **Not obviously sequential** — `1234, 1235, 1236` is weaker than `47291, 12039, 55847`.
- **Below 65535** — valid TCP port range.

Generate a random sequence:
```bash
python3 -c "import random; print(random.sample(range(1024, 65535), 3))"
```

## Client usage

Install the `knock` client:

| Platform | Command |
|---|---|
| Debian/Ubuntu | `apt install knockd` |
| RHEL/Rocky/AlmaLinux | `dnf install knock` |
| macOS | `brew install knock` |
| Windows | Download from https://www.zeroflux.org/projects/knock |

Open SSH access from your current IP:
```bash
knock your-server.example.com 7000 8000 9000
ssh admin1@your-server.example.com
```

Close SSH access when done:
```bash
knock your-server.example.com 9000 8000 7000
```

If `port_knocking_autoclose_seconds > 0`, the rule closes automatically — the close knock is still available for early revocation.

## Firewall interaction

When `port_knocking_enabled: true`, the firewall role skips the public SSH `limit` and `allow` rules. `knockd` adds and removes per-IP rules dynamically:

```
# After successful knock from 203.0.113.5:
ufw allow from 203.0.113.5 to any port <ssh_port> proto tcp

# After close knock or auto-close timeout:
ufw delete allow from 203.0.113.5 to any port <ssh_port> proto tcp
```

These dynamic rules do not appear in `group_vars` and are not idempotent across playbook runs — they are transient access grants, not permanent firewall configuration.

## Running Ansible against a port-knocking host

Ansible connects via SSH, so it faces the same closed port as any other client. There are two clean approaches:

### Recommended: Tailscale alongside port knocking

Enable both `tailscale_enabled: true` and `port_knocking_enabled: true`. Point Ansible at the host's Tailscale IP (`100.x.x.x`) in your inventory:

```ini
# inventory/hosts.ini
[all]
myserver ansible_host=100.x.x.x ansible_port=22
```

Tailscale traffic arrives on `tailscale0`, a separate interface from the one knockd monitors. The UFW `tailscale0` allow rules are permanent and unaffected by port knocking, so Ansible connects without ever needing to knock. This is the intended pairing.

### Without Tailscale: knock before running the playbook

Use the provided wrapper script, which knocks, waits briefly for UFW to update, then runs the playbook:

```bash
scripts/ansible-knock.sh [ansible-playbook arguments]

# Example:
scripts/ansible-knock.sh playbook.yml --ask-vault-pass
```

The script reads the knock sequence and server hostname from `group_vars/all`. Once Ansible's SSH session is established, iptables state tracking keeps it alive regardless of the auto-close window — the playbook runs to completion even if the per-IP rule expires mid-run.

Increase `port_knocking_autoclose_seconds` if Ansible's initial connection is slow (e.g. on high-latency links). The default 30 seconds is ample for most connections.

## Recovering from lockout

If you cannot connect and cannot knock:

1. Use an existing SSH session to knock from the server itself: `knock localhost 7000 8000 9000`
2. Use out-of-band console access (cloud provider console, IPMI) to temporarily allow SSH.
3. Set `port_knocking_enabled: false` and re-run via an already-open session or console — the firewall role restores the public SSH rule automatically.

**Always test a new knock sequence from a second terminal before closing your current SSH session.**

## Disabling port knocking

Set `port_knocking_enabled: false` and re-run the playbook:

```bash
ansible-playbook playbook.yml --ask-vault-pass
```

The firewall role re-adds the public SSH rate-limit rule, and the knockd role stops the `knockd` service. No manual UFW cleanup is required.

## Security measures in detail

### Port knocking SSH pre-authorization

**Keeps the SSH port invisible to internet scanners until an administrator sends the correct knock sequence.**

Port scanners continuously probe the internet for open SSH ports to target for brute-force attacks. Port knocking keeps the SSH port closed in UFW by default — it only opens for a specific source IP for 30 seconds after that IP sends TCP connections to three secret ports in the correct sequence within a 15-second window. Automated scanners never see an open port. Port knocking is not a replacement for SSH key authentication and 2FA — it is an additional obscurity layer that reduces scanner noise.

[Read more 🡽](https://github.com/jvinet/knock/)
