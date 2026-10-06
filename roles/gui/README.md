# Role: gui

Installs an optional **XFCE desktop environment** with remote access via xrdp (RDP, recommended) or SSH X11 forwarding. Disabled by default. Remote desktop is RDP on every supported distribution ([TigerVNC was removed](#tigervnc-was-removed)).

> **Rocky Linux / AlmaLinux 10 get a different stack.** RHEL 10 removed the X.Org and TigerVNC servers, and EPEL 10 has no XFCE desktop, LightDM or xrdp packages. On those hosts the role installs RHEL 10's own supported remote desktop instead: **GNOME with gnome-remote-desktop**, serving RDP through the GDM login screen. Only `gui_remote_access: xrdp` (meaning "RDP") is accepted there. See [Rocky Linux / AlmaLinux 10: GNOME remote login](#rocky-linux--almalinux-10-gnome-remote-login). Everything else in this README describes the XFCE stack used on Debian 13, Ubuntu 26.04 and openSUSE Leap 16.0 , which is unchanged.

## Should I enable this?

A server is different from a workstation. Most administrative tasks — editing config files, checking logs, managing services, deploying containers — are done more efficiently at the command line over SSH. The GUI is useful when:

- You need to run a graphical application (a GUI-only admin tool, a browser for internal dashboards, etc.)
- You are provisioning a **physical workstation** with this playbook and want a desktop environment
- Your team is more comfortable with a desktop than a terminal

It is **not** useful for general server administration if your team is comfortable with SSH.

## What this role installs

- XFCE 4 desktop environment (individual component packages, not the metapackage — see the [Security model](#security-model) for why)
- xrdp (or X11 forwarding — controlled by `gui_remote_access`)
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
| NetworkManager | May be pulled in by XFCE deps; would override static network config. Not touched on Rocky/AlmaLinux, where it is the network stack |

On Rocky/AlmaLinux 10 (GNOME), `accounts-daemon` and `colord` are left running. GDM needs AccountsService to log users in, and GNOME starts colord over D-Bus on every login screen, so stopping it would not last.

## Enabling this role

1. Set `gui_enabled: true` in `group_vars/all/features.yml`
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

### TigerVNC was removed

Earlier versions offered `gui_remote_access: tigervnc`. It never worked (two of its templates were never committed), Rocky/AlmaLinux 10 ship no TigerVNC server at all, and VNC's own password authentication is weak (DES-based, at most 8 significant characters, a separate password from the Linux account). RDP covers the same need on every supported distribution with TLS and normal PAM logins, so it is now the only remote desktop protocol this role sets up. Setting `gui_remote_access: tigervnc` stops the play with an explanation.

If you really need VNC, set it up yourself outside this role and keep it off the network:

1. Configure the VNC server to listen on localhost only (TigerVNC: the `localhost` option in its configuration file).
2. Do not open its port (5900 + display number) in UFW.
3. Reach it through SSH, which adds key + TOTP authentication and encryption:

   ```bash
   ssh -L 5901:localhost:5901 admin1@your-server
   # Then point the VNC client at localhost:5901
   ```

**Leftovers from manual experiments:** the role's removal path (`gui_enabled: false`) does not touch TigerVNC. If you installed it by hand, remove it yourself (Debian/Ubuntu: `sudo apt purge tigervnc-standalone-server tigervnc-xorg-extension`; openSUSE: `sudo zypper remove tigervnc`) and delete any UFW rule you added for it (`sudo ufw status numbered`, then `sudo ufw delete <number>`).

## Variables

| Variable | Default | Description |
|---|---|---|
| `gui_enabled` | `false` | Enable the GUI role |
| `gui_desktop` | `xfce` | Desktop environment (`xfce` only in v1) |
| `gui_remote_access` | `xrdp` | Remote access method: `xrdp` (RDP; the only value on Rocky/AlmaLinux 10) or `x11` (SSH X11 forwarding) |
| `gui_rdp_port` | `3389` | RDP listen port (xrdp, or gnome-remote-desktop on Rocky/AlmaLinux 10) |
| `gui_rdp_allowed_sources` | `[]` | With `gui_open_remote_port: true`, only these addresses/CIDRs may reach the RDP port (empty = any) |
| `gui_open_remote_port` | `false` | Open the RDP port in UFW (internet-exposed) |
| `gui_display_manager` | `false` | Install LightDM for physical console access |
| `gui_x11_forwarding` | `false` | Enable X11Forwarding in sshd_config |
| `gui_fail2ban_jail` | `true` | Add fail2ban jail for RDP (xrdp) login failures |
| `gui_rdp_channel_clipboard` | `true` | RDP clipboard (copy/paste) |
| `gui_rdp_channel_drives` | `false` | RDP drive redirection (local disk access) |
| `gui_rdp_channel_printer` | `false` | RDP printer redirection |
| `gui_rdp_channel_audio` | `false` | RDP audio redirection |
| `vault_gui_rdp_username` / `vault_gui_rdp_password` | — | Rocky/AlmaLinux 10 only: RDP gateway credentials, in `vault/secrets.yml` (password ≥ 16 characters) |

On Rocky/AlmaLinux 10 `gui_desktop`, `gui_display_manager`, `gui_x11_forwarding` and `gui_fail2ban_jail` have no effect, and the channel toggles are only partly enforceable — see [Channel toggles on Rocky/AlmaLinux 10](#channel-toggles-on-rockyalmalinux-10).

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

## Rocky Linux / AlmaLinux 10: GNOME remote login

RHEL 10 [removed the X.Org server and TigerVNC 🡽](https://docs.redhat.com/en/documentation/red_hat_enterprise_linux/10/html/10.0_release_notes/removed-features) and names **gnome-remote-desktop** (RDP) as their replacement. This role follows Red Hat's documented ["headless server for multiple users" setup 🡽](https://docs.redhat.com/en/documentation/red_hat_enterprise_linux/10/html/administering_rhel_by_using_the_gnome_desktop_environment/remotely-accessing-the-desktop#connecting-to-a-remote-desktop-session-on-a-headless-server-for-multiple-users) ("Remote Login"), automated without any interactive step. The implementation is in `tasks/gnome_rdp.yml` (install) and `tasks/remove_gnome_rdp.yml` (removal).

### How a connection works

1. The RDP client connects to the **gnome-remote-desktop system daemon** (`gnome-remote-desktop.service`, running as the unprivileged `gnome-remote-desktop` account, confined by SELinux).
2. The daemon accepts **only NLA** (Network Level Authentication: the credential check happens inside TLS before any session starts). The client must present the shared **gateway credentials** (`vault_gui_rdp_username` / `vault_gui_rdp_password`). Wrong credentials are rejected here, and clients that offer only plain TLS or classic RDP encryption are refused before authentication.
3. The daemon asks **GDM** for a headless login screen and streams it. The user logs in with **their own Linux account and password** (PAM, `/etc/pam.d/gdm-password`).
4. GDM starts the user's GNOME session and a per-user gnome-remote-desktop instance takes the connection over ("handover").

Reaching a desktop therefore takes two separate secrets: the gateway password and the user's own password. The gateway credentials are not a Linux account, and everyone who uses remote desktop on that host shares them. Rotate them in the vault when someone leaves, then re-run the role.

### What differs from the xrdp stack

| | XFCE + xrdp (Debian, Ubuntu, openSUSE) | GNOME + gnome-remote-desktop (Rocky/AlmaLinux 10) |
|---|---|---|
| Desktop | XFCE on Xorg, one X server per connection | GNOME Shell on Wayland, one headless session per user |
| Login | xrdp login dialog, then PAM | NLA with gateway credentials, then GDM login screen (PAM) |
| Transport security | TLS 1.2+ (`security_layer=tls`) | NLA only, always over TLS (hard-coded in gnome-remote-desktop) |
| Display manager | none needed (`gui_display_manager` adds LightDM) | GDM always runs; the host boots into `graphical.target` |
| Disconnected sessions | killed after 2 minutes | keep running; reconnecting requires both logins again |
| Brute-force protection | fail2ban jail on xrdp-sesman log | UFW `limit` rule (no fail2ban, see below) |
| Root login | `AllowRootLogin=false` | PAM rule at the top of `gdm-password` (GDM 47 dropped `AllowRoot`), plus root's password is locked by the users role |
| Channel toggles | enforced by xrdp | only partly, see below |
| Install size | ~200 MB | ~700 MB, ~300 packages (with weak dependencies off) |

### Enabling on Rocky/AlmaLinux 10

1. Add the gateway credentials to the vault (`ansible-vault edit vault/secrets.yml`), as shown in `vault/secrets.yml.example`:
   ```yaml
   vault_gui_rdp_username: "rdp-gateway"
   vault_gui_rdp_password: "<output of: openssl rand -base64 24>"
   ```
2. Set `gui_enabled: true` and keep `gui_remote_access: xrdp` in `group_vars/all/features.yml`.
3. Make sure each user who will log in has a Linux password (`sudo passwd <user>`): the GDM login screen checks it, just as xrdp does.
4. Run the playbook. It prints the certificate's SHA-256 fingerprint. Note it down, so you can check it the first time each client connects.
5. Re-initialise the AIDE baseline: `sudo aide --init && sudo mv /var/lib/aide/aide.db.new.gz /var/lib/aide/aide.db.gz`

### Connecting

Use the Tailscale IP, or an SSH tunnel (`ssh -L 3389:localhost:3389 admin1@your-server`, then connect to `localhost`), exactly as for xrdp. The client first asks for the gateway credentials, then shows the GNOME login screen.

| Client | How |
|---|---|
| Windows | `mstsc /v:<host>:3389`. Enter the gateway credentials when prompted. Accept the certificate only if its fingerprint matches |
| Linux, Remmina | New RDP profile; put the gateway credentials in *Username*/*Password*. Untick *Share clipboard* / audio if you want them off |
| Linux, FreeRDP 3 | `sdl-freerdp3 /v:<host>:3389 /u:rdp-gateway` (or `xfreerdp3`/`xfreerdp`). Add `-clipboard` and `/audio-mode:2` to keep the clipboard and audio off |
| macOS | Windows App (formerly Microsoft Remote Desktop) |

### Threat model and controls

| Threat | Control |
|---|---|
| Internet scanning / exploitation of the RDP daemon | Port closed by default (`gui_open_remote_port: false`); reach it over Tailscale or an SSH tunnel. If opened: `gui_rdp_allowed_sources` limits who can connect |
| Password guessing against the gateway | NLA, a vault password of at least 16 characters (checked by the role), and a UFW `limit` rule: an address opening 6+ connections in 30 s is dropped |
| Password guessing against user accounts | Only reachable after the gateway login. Uses the system's PAM password policy |
| Credential theft on the wire / man-in-the-middle | Everything runs over TLS. Clients verify the self-signed certificate's fingerprint on first connect, or you install a CA-signed one (below) |
| Secrets leaking on the server | Gateway credentials are passed to `grdctl` on a pseudo-terminal's stdin, never as command-line arguments (which every local user can read in `/proc`). Every Ansible task that handles them has `no_log`. They are stored sealed by the TPM if there is one, otherwise in a `0600` file in the service account's `0700` home |
| A compromised daemon | It runs unprivileged as `gnome-remote-desktop` in the SELinux domain `gnome_remote_desktop_t` (stock policy, enforcing). It can bind only `gnome_remote_desktop_port_t` ports (3389-3399) and can read only its own `gnome_remote_desktop_var_lib_t` files |
| Root logging in remotely | Refused by PAM at the GDM login screen |

**Why there is no fail2ban jail.** fail2ban bans the address it finds in a log line. gnome-remote-desktop (49.3 on Rocky 10.2) logs a failed NLA login as `[com.freerdp.core.transport] - [transport_accept_nla]: client authentication failure`, with no client address, and its RDP session code has no peer-address logging. That leaves fail2ban nothing to ban. The role uses UFW's `limit` rule instead, which counts connections per source address in the kernel. Failed logins at the GDM screen behind the gateway were not examined, because that screen cannot run in the test container. Set `gui_fail2ban_jail` as you like; on this stack it has no effect.

**SELinux.** The stock `selinux-policy-targeted` (42.1 on Rocky 10.2) has a dedicated, enforcing (not permissive) domain for the daemon. That policy is the reason for two design choices. The certificate and key live under `/var/lib/gnome-remote-desktop/` (`gnome_remote_desktop_var_lib_t`), because the daemon may not read `cert_t` files such as `/etc/pki/tls/private/*`. A `gui_rdp_port` outside 3389-3399 needs a port label, so the role adds one with `community.general.seport` and removes it again on removal. The role also runs `restorecon` on the daemon's home. Red Hat's *single-user* headless setup asks for permissive mode. The multi-user system daemon used here does not, and the role never changes SELinux mode.

### Channel toggles on Rocky/AlmaLinux 10

gnome-remote-desktop has no server-side switches for RDP virtual channels. It offers whatever the client asks for. The role prints a notice when a toggle asks for something it cannot enforce.

| Toggle | gnome-remote-desktop behaviour | What to do |
|---|---|---|
| `gui_rdp_channel_clipboard` | Clipboard (including file copy/paste) works whenever the client enables it | To keep it off, disable clipboard sharing in the client (`-clipboard`, Remmina *Share clipboard*, mstsc *Local Resources → Clipboard*) |
| `gui_rdp_channel_audio` | Audio playback and microphone work if the client enables them | Disable in the client (`/audio-mode:2`, mstsc *Local Resources → Remote audio → Do not play*) |
| `gui_rdp_channel_drives` | Not implemented, so always off | — |
| `gui_rdp_channel_printer` | Not implemented, so always off | — |

### Replacing the certificate with a CA-signed one

The daemon reads the key itself, as the `gnome-remote-desktop` user, so the key cannot be root-only. The tightest arrangement is the one the role uses: owner `gnome-remote-desktop`, mode `0600`, inside `0700` directories, with the correct SELinux label. To use your own certificate, overwrite the role's two files and keep that arrangement:

```bash
D=/var/lib/gnome-remote-desktop/.local/share/gnome-remote-desktop/certificates
sudo install -o gnome-remote-desktop -g gnome-remote-desktop -m 0644 fullchain.pem $D/rdp-tls.crt
sudo install -o gnome-remote-desktop -g gnome-remote-desktop -m 0600 privkey.pem  $D/rdp-tls.key
sudo restorecon -RF /var/lib/gnome-remote-desktop
sudo systemctl restart gnome-remote-desktop
sudo grdctl --system status    # "TLS fingerprint" must not be (null)
```

The role only generates a certificate when `rdp-tls.crt` is missing, so later runs keep yours. To rotate the self-signed certificate (every ~2 years, see [Post-quantum cryptography status](#post-quantum-cryptography-status)), delete both files and re-run `--tags gui`.

### Trade-offs

- **Heavier stack.** GNOME Shell, mutter, GDM, PipeWire and their libraries come to about 300 packages and 700 MB, roughly three times the XFCE stack. All of it has to be patched, and AIDE has to track it.
- **GDM is always running**, and the host boots into `graphical.target`. If the machine has a display device (most VMs do), GDM also shows a login screen on the local console, the same exposure as `gui_display_manager: true` on the XFCE stack.
- **Wayland.** X11-only applications run through Xwayland. Tools that grab the screen or inject input in X11 style (`xdotool`, some remote-support tools) do not work across applications. That is a security improvement, but it may break workflows.
- **Shared gateway credentials.** All users share them. They are a gate in front of the per-user login, not a replacement for it.
- **Sessions persist after disconnect.** Unlike xrdp, a disconnected GNOME session keeps running, and its processes keep using memory. Log out instead of closing the client when you are done.
- **Weak dependencies are skipped** (`install_weak_deps: false`): there is no ibus (input methods for non-Latin scripts), gnome-tour, Bluetooth or Thunderbolt support. Install them separately if you need them.

### What has and has not been tested

The `molecule/gui/` scenario (Rocky Linux 10 container) converges the role twice (the second run must change nothing). It then checks the running services, `grdctl --system status`, the key's permissions, the listener, and real FreeRDP NLA logins: wrong credentials are rejected, correct ones accepted, and TLS-only and classic-RDP clients refused. It also checks the source-restricted UFW `limit` rule and the PAM root rule. Finally it runs the removal path and checks that packages, secrets, the UFW rule, the PAM change and the default target were all undone. The scenario **cannot** show a graphical session: the test client stops after NLA, so the GDM login screen, the user login and the handover into GNOME have not been exercised in CI. Check those on a real VM after changing this code path.

### Sources

- Red Hat: [RHEL 10 removed features, Desktop 🡽](https://docs.redhat.com/en/documentation/red_hat_enterprise_linux/10/html/10.0_release_notes/removed-features) (X.Org server and TigerVNC removed; gnome-remote-desktop replaces TigerVNC)
- Red Hat: [Administering RHEL 10 by using the GNOME desktop environment, chapter 1, Remotely accessing the desktop 🡽](https://docs.redhat.com/en/documentation/red_hat_enterprise_linux/10/html/administering_rhel_by_using_the_gnome_desktop_environment/remotely-accessing-the-desktop) (required packages, certificate location, `grdctl --system` steps, `gdm` + `gnome-remote-desktop.service` + `graphical.target`)
- GNOME: [gnome-remote-desktop README 🡽](https://gitlab.gnome.org/GNOME/gnome-remote-desktop/-/blob/master/README.md) (remote login via GDM; certificates owned by `gnome-remote-desktop` under its home)
- GNOME: gnome-remote-desktop 49.3 source, [`grd-settings-system.c` 🡽](https://gitlab.gnome.org/GNOME/gnome-remote-desktop/-/blob/49.3/src/grd-settings-system.c) (system config keys: `enabled`, `port`, `tls-cert`, `tls-key`) and [`grd-session-rdp.c` 🡽](https://gitlab.gnome.org/GNOME/gnome-remote-desktop/-/blob/49.3/src/grd-session-rdp.c) (NLA-only security; channels joined on client request)
- Verified on Rocky Linux 10.2 (gnome-remote-desktop 49.3, gdm 47.0, selinux-policy 42.1): `grdctl --help`, `sesearch` and `semanage` output, the daemon's log lines, and FreeRDP 3.10 connection attempts

## Removing this role

Set `gui_enabled: false` and re-run the playbook (or `--tags gui`). The role
automatically removes all XFCE and remote access packages, purges their
configuration files, withdraws the fail2ban jail, closes any UFW rules that
were opened for remote access ports, and re-initialises the AIDE file integrity
baseline so the next scheduled scan does not report false-positive removals.

On Rocky/AlmaLinux 10 the removal is driven by a state file
(`/var/lib/ansible-gui-role/gnome-rdp.json`) that the role writes before it
installs anything. The role disables RDP and clears the stored gateway
credentials through `grdctl`. It deletes the key, certificate, credentials file
and `grd.conf`, removes the PAM root rule, and restores the previous systemd
default target. It then removes **only the packages it installed**, plus
dependencies nothing else needs. A host where GNOME was already installed (for
example with the "Server with GUI" installer option) keeps its desktop, and a
host with no state file is not touched at all.
