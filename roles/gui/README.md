# Role: gui

Installs an optional **XFCE desktop environment** with remote access via xrdp (recommended), SSH X11 forwarding, or TigerVNC. Disabled by default.

> **Not available on Rocky Linux / AlmaLinux 10.** RHEL 10 removed the X.Org and TigerVNC servers, and EPEL 10 has no XFCE desktop, LightDM or xrdp packages. On those hosts `gui_enabled: true` prints a warning and the role installs nothing (`gui_available: false` in `vars/RedHat.yml`). Debian 13, Ubuntu 26.04 and openSUSE Leap 16.0 are unaffected.

## Should I enable this?

A server is different from a workstation. Most administrative tasks — editing config files, checking logs, managing services, deploying containers — are done more efficiently at the command line over SSH. The GUI is useful when:

- You need to run a graphical application (a GUI-only admin tool, a browser for internal dashboards, etc.)
- You are provisioning a **physical workstation** with this playbook and want a desktop environment
- Your team is more comfortable with a desktop than a terminal

It is **not** useful for general server administration if your team is comfortable with SSH.

## What this role installs

- XFCE 4 desktop environment (individual component packages, not the metapackage — see the [Security model](#security-model) for why)
- xrdp (or TigerVNC or X11 forwarding — controlled by `gui_remote_access`)
- D-Bus and polkit (required by XFCE; already present on most systems via systemd)

## What this role explicitly disables after installing

XFCE's package dependencies can pull in services the server does not need. This role re-disables them after installation:

| Service | Why disabled |
|---|---|
| `avahi-daemon` | mDNS/Bonjour — announces the server on the LAN; unnecessary on a server |
| `bluetooth` | Servers do not have Bluetooth hardware |
| `cups` | Print spooler — already disabled by the `base` role; re-asserted here |
| `colord` | Colour management — no use on a headless server |
| `accounts-daemon` | AccountsService D-Bus API — broader polkit surface not needed without a login greeter |
| PulseAudio | Audio — servers do not produce meaningful audio |
| gvfs daemons | Virtual filesystem for automounting — unnecessary and a potential exploit surface |
| NetworkManager | May be pulled in by XFCE deps on RHEL; would override static network config |

## Enabling this role

1. Set `gui_enabled: true` in `group_vars/all.yml`
2. Choose a remote access method (`gui_remote_access: xrdp` is recommended)
3. Set up Tailscale (`tailscale_enabled: true`) — see [Connecting remotely](#connecting-remotely)
4. Run the playbook: `ansible-playbook playbook.yml -i inventory/hosts.ini --ask-vault-pass`
5. **Re-initialise the AIDE baseline** — installing new packages invalidates the existing baseline:
   ```bash
   sudo aide --init
   sudo mv /var/lib/aide/aide.db.new /var/lib/aide/aide.db
   ```

## Connecting remotely

### xrdp (recommended)

xrdp presents a full XFCE desktop over the RDP protocol. Every platform has an RDP client:

| Platform | Client |
|---|---|
| Windows | Built-in (`mstsc` / Remote Desktop Connection) |
| macOS | Microsoft Remote Desktop (free, App Store) |
| Linux | Remmina or `xfreerdp` |

**Via Tailscale (strongly preferred):**
```
rdp://100.x.x.x:3389
```
Run `tailscale ip` on the server to get its tailnet IP. No firewall hole required.

**Via SSH tunnel (no Tailscale):**
```bash
ssh -L 3389:localhost:3389 admin1@your-server
# Then connect your RDP client to: rdp://localhost:3389
```

**Direct (not recommended):** set `gui_open_remote_port: true` and ensure `gui_fail2ban_jail: true`. This exposes xrdp to the internet.

### SSH X11 forwarding

Forwards individual GUI applications over the existing SSH connection. No extra port needed.

```bash
# Forward a single application
ssh -X admin1@your-server some-gui-app

# Forward a full XFCE session
ssh -X admin1@your-server startxfce4
```

**Use `-X` (untrusted mode) not `-Y` (trusted).** See [X11 security](#x11-security) below.

Requires an X server on your workstation:
- Linux: built-in (`DISPLAY` is already set)
- macOS: install [XQuartz 🡽](https://www.xquartz.org/)
- Windows: install VcXsrv or Xming

### TigerVNC

VNC is less recommended than RDP. Always use an SSH tunnel or Tailscale — never expose raw VNC to the internet.

```bash
# SSH tunnel
ssh -L 5901:localhost:5901 admin1@your-server
# Connect VNC client to localhost:5901

# Each admin must set a VNC password once (after SSH-ing in):
vncpasswd
```

## Variables

| Variable | Default | Description |
|---|---|---|
| `gui_enabled` | `false` | Enable the GUI role |
| `gui_desktop` | `xfce` | Desktop environment (`xfce` only in v1) |
| `gui_remote_access` | `xrdp` | Remote access method: `xrdp`, `x11`, `tigervnc` |
| `gui_rdp_port` | `3389` | xrdp listen port |
| `gui_vnc_port` | `5901` | TigerVNC listen port |
| `gui_open_remote_port` | `false` | Open RDP/VNC port in UFW (internet-exposed) |
| `gui_display_manager` | `false` | Install LightDM for physical console access |
| `gui_x11_forwarding` | `false` | Enable X11Forwarding in sshd_config |
| `gui_fail2ban_jail` | `true` | Add fail2ban jail for RDP/VNC failures |
| `gui_rdp_channel_clipboard` | `true` | RDP clipboard (copy/paste) |
| `gui_rdp_channel_drives` | `false` | RDP drive redirection (local disk access) |
| `gui_rdp_channel_printer` | `false` | RDP printer redirection |
| `gui_rdp_channel_audio` | `false` | RDP audio redirection |

## Security model

### What this role adds (attack surface)

- **xrdp**: a network-facing daemon that accepts RDP connections and creates X11 sessions. xrdp has had remote code execution CVEs (CVE-2022-23468, CVE-2023-42822). It is kept patched via unattended-upgrades.
- **Polkit/D-Bus**: exercised more heavily by a GUI stack. polkit has had privilege escalation bugs (PwnKit, CVE-2021-4034). polkit is already present on modern Linux via systemd; enabling the GUI does not introduce a new polkit instance, only additional rules.
- **XFCE package surface**: ~200 MB of additional libraries and binaries. All are monitored by AIDE.

### What this role does to compensate

1. **Tailscale-first access**: keep `gui_open_remote_port: false` and `tailscale_enabled: true`. xrdp is never reachable from the public internet — only from authenticated Tailscale peers.
2. **TLS mandatory on xrdp**: `security_layer=tls`, `crypt_level=high`. No classic RDP encryption (RC4).
3. **Virtual channels individually controlled**: clipboard on by default (useful for admins); drives, printer, and audio off by default. Each is a documented, opt-in risk.
4. **Root login blocked**: `AllowRootLogin=false` in sesman.ini . Admins must use named accounts.
5. **Short session timeout**: disconnected sessions are killed after 2 minutes (`KillDisconnected=true`, `DisconnectedTimeLimit=120`).
6. **fail2ban jail**: bans IPs after 5 auth failures within 10 minutes. Mitigates brute-force when the port is publicly exposed.
7. **AppArmor/SELinux enforced**: xrdp profiles are enforced on Debian/Ubuntu; SELinux booleans and port labels are set on RHEL/openSUSE.
8. **Service bloat re-disabled**: Avahi, PulseAudio, gvfs, NetworkManager, Bluetooth, and AccountsService are explicitly stopped and disabled after package installation.
9. **AIDE coverage**: new binaries are covered by AIDE's file integrity monitoring. Re-initialise the baseline after enabling this role.
10. **install_recommends: false** (Debian/Ubuntu): prevents apt from pulling in ~50 extra packages as recommends of XFCE.

### RDP virtual channels

| Channel | Variable | Default | Risk |
|---|---|---|---|
| Clipboard | `gui_rdp_channel_clipboard` | **true** | Server can read local clipboard; admin may paste sensitive data |
| Drives | `gui_rdp_channel_drives` | false | Server can read/write admin's local filesystem |
| Printer | `gui_rdp_channel_printer` | false | Printer driver loading (historical Windows RDP exploit vector) |
| Audio | `gui_rdp_channel_audio` | false | Audio subsystem dependency; no security risk on its own |

Drives and printer share the `rdpdr` RDP channel. Enabling either one enables the channel.

### X11 security

The X11 protocol was designed when local network access implied trust. All X11 clients connected to the same display can read other windows' content and inject keyboard/mouse events. X11 forwarding specifically:

- Requires `X11Forwarding yes` and `X11UseLocalhost yes` in sshd_config (set automatically when `gui_x11_forwarding: true`)
- The `X11UseLocalhost yes` directive prevents the forwarding port from binding to non-loopback interfaces
- **Use `ssh -X` (untrusted mode)**: restricts what the server can do with the local display
- **Never use `ssh -Y` (trusted mode)**: grants the server unrestricted access to the local X11 session, enabling keylogging of all other local applications

### Display manager

`gui_display_manager: false` is the only appropriate default for a server. LightDM runs a persistent X server and login greeter at boot — additional surface with no benefit when the host has no physical monitor. Only enable for physical workstations.

## Post-quantum cryptography status

The xrdp TLS certificate generated by `tasks/xrdp.yml` uses **RSA-4096**, which is broken by Shor's algorithm on a CRQC (integer factorisation). A post-quantum adversary could factor the certificate's private key, forge a valid server certificate, and perform a man-in-the-middle attack on RDP sessions.

**Mitigations already applied:**
- Certificate validity is capped at **730 days (2 years)** — shorter-lived certificates reduce the ciphertext window exposed to harvest-now-decrypt-later attacks. Re-generate the certificate every ~2 years by deleting `/etc/xrdp/cert.pem` and re-running the role.
- xrdp is exposed only via Tailscale by default (`gui_open_remote_port: false`), which limits the network-level attack surface.

**Migration path:** When OpenSSL with liboqs integration (Open Quantum Safe) is available on the target distribution, replace `-newkey rsa:4096` with `-newkey dilithium3` or a hybrid RSA+Dilithium algorithm in `tasks/xrdp.yml`. See `PQC_ROADMAP.md` at the repository root.

**To rotate the certificate now:**
```bash
sudo rm /etc/xrdp/cert.pem /etc/xrdp/key.pem
ansible-playbook playbook.yml -i inventory/hosts.ini --tags gui --ask-vault-pass
```

## Removing this role

Set `gui_enabled: false` and re-run the playbook (or `--tags gui`). The role
automatically removes all XFCE and remote access packages, purges their
configuration files, withdraws the fail2ban jail, closes any UFW rules that
were opened for remote access ports, and re-initialises the AIDE file integrity
baseline so the next scheduled scan does not report false-positive removals.
