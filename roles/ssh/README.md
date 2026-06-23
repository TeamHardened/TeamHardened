# Role: ssh

Hardens the OpenSSH server configuration, enforces two-factor authentication (SSH key + TOTP), replaces weak host keys, and configures PAM (Pluggable Authentication Modules) to require a Google Authenticator code on every login.

## What it does

1. **Installs** `openssh-server` (or `openssh` on SUSE) and the Google Authenticator PAM module.
2. **Removes conflicting cloud-image drop-ins** in `/etc/ssh/sshd_config.d/` (e.g. `50-cloud-init.conf`) that re-enable weak settings like `PasswordAuthentication yes`.
3. **Deploys a hardened `sshd_config`** — validated with `sshd -t` before placement to prevent deploying a broken config.
4. **Deploys a PAM config** that routes the keyboard-interactive step through `pam_google_authenticator`, requiring a TOTP code as the second factor.
5. **Regenerates host keys** — removes DSA and RSA keys, generates Ed25519 and ECDSA-384 if missing.
6. **Enables and starts** the sshd service.
7. **Deploys `/usr/local/sbin/setup-totp.sh`** and prints a reminder to enroll TOTP.

## Security threats addressed

| Threat | Mitigation |
|---|---|
| Password brute-force | `PasswordAuthentication no` — no password to guess |
| Stolen SSH key | `AuthenticationMethods publickey,keyboard-interactive` — key alone is insufficient; TOTP code also required |
| Root login | `PermitRootLogin no` — privilege escalation must go through named admin accounts + sudo |
| Non-admin SSH access | `AllowGroups {{ admin_group }}` — all other accounts are rejected before authentication |
| Weak crypto | KexAlgorithms / Ciphers / MACs restricted to modern algorithms without known weaknesses |
| Lateral movement via agent forwarding | `AllowAgentForwarding no` |
| Firewall bypass via tunnel | `PermitTunnel no`, `GatewayPorts no` |
| Weak host keys | DSA (broken) and RSA removed; Ed25519 and ECDSA-384 generated |
| Cloud image permissive defaults | Conflicting drop-ins in `sshd_config.d/` removed |

## Two-factor authentication flow

```
Client connects
    │
    ├─ Step 1: Public key (handled by sshd)
    │   └── Rejected if key not in ~/.ssh/authorized_keys → connection closed
    │
    └─ Step 2: Keyboard-interactive (handled by PAM → pam_google_authenticator)
        └── Prompted for 6-digit TOTP code from phone app
            └── Rejected if code is wrong or expired → connection closed
```

An attacker needs **both** the admin's private key file **and** physical access to their TOTP device.

## Variables

All variables are defined in `group_vars/all.yml`. No defaults are set in this role.

| Variable | Description |
|---|---|
| `ssh_port` | Port sshd listens on. Default: `22`. See `group_vars/all.yml` for how to change it after bootstrap. |
| `admin_group` | Group whose members are allowed to connect via SSH. Default: `admins`. The `users` role creates this group and adds all active admins to it before this role runs. |
| `tailscale_ssh` | When `true`, adds a comment to `sshd_config` noting that Tailscale SSH handles authentication for connections via the Tailscale interface. No functional change to the sshd config itself. |

## Per-distro variables (vars/)

Each `vars/<Family>.yml` file provides:

| Variable | Purpose |
|---|---|
| `ssh_package` | Package name for the OpenSSH server |
| `totp_package` | Package name for the Google Authenticator PAM module |
| `sshd_config_path` | Path to `sshd_config` |
| `sshd_config_dir` | Path to `sshd_config.d/` drop-in directory |
| `pam_sshd_path` | Path to `/etc/pam.d/sshd` |
| `sshd_service` | Systemd service name (`ssh` on Debian/Ubuntu, `sshd` elsewhere) |

## TOTP enrollment

After the role runs, each admin must enroll their phone as a TOTP device **before the nullok option is removed from the PAM config**:

```bash
# Run as each admin user (not as root):
/usr/local/sbin/setup-totp.sh
```

The script displays a QR code. Scan it with Google Authenticator, Authy, or any RFC (Request for Comments) 6238-compatible TOTP app. Save the emergency scratch codes in a password manager.

Once **all** admins have enrolled, remove `nullok` from `roles/ssh/templates/pam_sshd.j2` and re-run:

```bash
ansible-playbook playbook.yml --tags ssh --ask-vault-pass
```

Until `nullok` is removed, an admin who has not enrolled TOTP can log in with only their SSH key — this is intentional for the bootstrap period.

## Bootstrap safety

This role is tagged `bootstrap` and runs as position 3 in the role sequence:

```
base (1) → users (2) → ssh (3) → firewall (4)
```

The `users` role (position 2) creates all admin accounts and adds them to `{{ admin_group }}` before this role runs. `AllowGroups {{ admin_group }}` in `sshd_config` therefore includes the Ansible control user, preventing lockout when sshd reloads.

## Re-enabling features (tradeoffs)

**AllowTcpForwarding yes** — TCP forwarding is enabled to support SSH tunnels for accessing internal admin tools without opening firewall ports. If you want to disable it (more restrictive):

```
AllowTcpForwarding no
```

Note that this breaks `ssh -L` tunnels used to access internal services like Prometheus, Grafana, or Portainer.

**AgentForwarding** is disabled because a compromised server could use a forwarded agent to authenticate to other servers. If you need agent forwarding for a specific workflow, consider using `Match` blocks to enable it only for specific users or source IPs rather than globally.

**nullok in PAM** — Allows login without TOTP for users who have not enrolled. Intentional during the bootstrap period. Remove it once all admins have enrolled TOTP.

## Post-quantum cryptography status

All algorithms deployed by this role are best-in-class for classical security but are **quantum-vulnerable** against a Cryptographically Relevant Quantum Computer (CRQC). The primary risk is **harvest-now-decrypt-later (HNDL)**: an adversary recording SSH traffic today can decrypt it retroactively once a CRQC is available — exposing admin sessions, transferred credentials, and key material.

| Component | Algorithm | Quantum status | Replacement when available |
|---|---|---|---|
| Key exchange | `curve25519-sha256`, `diffie-hellman-group16/18` | Broken by Shor's algorithm | ML-KEM (NIST Federal Information Processing Standards, FIPS 203), hybrid `mlkem768x25519-sha256` |
| Host key signatures | `ecdsa-sha2-nistp384/256`, `rsa-sha2-512/256` | Broken by Shor's algorithm | ML-DSA (NIST FIPS 204) |
| Host key / user auth | `ssh-ed25519` | Not directly broken by Shor's; not provably PQC-safe | Hybrid Ed25519+ML-DSA |
| Symmetric ciphers | AES-256-GCM, ChaCha20-Poly1305 | Safe (Grover's halves to ~128-bit) | No change needed |
| MACs | HMAC-SHA2-512-etm, HMAC-SHA2-256-etm | Safe at current key sizes | No change needed |

**Migration path:** OpenSSH does not yet ship stable post-quantum key exchange or host-key signing in mainline releases. Comments in `templates/sshd_config.j2` mark the exact lines to update and the hybrid algorithm names to use. See `PQC_ROADMAP.md` at the repository root for the full phased plan and links to track upstream OpenSSH progress.
