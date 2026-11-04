# Role: gui

![Layer: access](../../docs/diagrams/layer-access.svg)

## In one sentence

An optional desktop, **discouraged on servers**, for learning or for a machine you sit in front of: XFCE on Debian, Ubuntu and openSUSE, GNOME on Rocky and AlmaLinux 10, with a login screen on the machine's own monitor, and remote access over RDP a separate, further choice, reached through a VPN (Tailscale or WireGuard) or an SSH tunnel and open to admins only.

**Assumes:** [the firewall](../firewall/README.md), and a VPN ([Tailscale](../tailscale/README.md) or [WireGuard](../wireguard/README.md)) or SSH for the way in. **Builds on:** [ids](../ids/README.md) for the RDP fail2ban jail, and the [users](../users/README.md) role's admin accounts and `admin_group`. Off by default (`gui_enabled`).

## Concepts

### Should a server have a desktop?

No. Configuration, logs, services and containers are faster to manage over SSH, and a desktop adds hundreds of packages, a display server and a login screen: software to patch, and attack surface a server never needs. The role exists for two cases: learning Linux with a familiar desktop, and a physical workstation provisioned with this playbook. Every run warns while it is on.

### The desktop and the way in: two choices

Turning the desktop on (`gui_enabled`) gives it a login screen on the machine's own monitor (`gui_local_login_enabled`) and nothing more: no port, no remote login. Remote access is a separate setting (`gui_remote_access`, `none` by default) because it is a separate risk: it puts a login prompt in reach of the network. Turning it back to `none` removes the remote access and keeps the desktop.

### Two ways in

<details>
<summary>Two ways in, two desktops</summary>

Remote desktop is reached through a VPN (Tailscale or WireGuard) or an SSH tunnel, whose own login is the second factor and the preferred way, or through a public RDP port, which is password-only and so needs gui_rdp_password_only_accepted, with UFW rate limiting and optional allowed sources. On Debian, Ubuntu and openSUSE, xrdp accepts TLS only, drops root to its own account and runs in a systemd sandbox; xrdp-sesman, which stays root, checks the password through PAM, admits only admin_group and never root, and starts an XFCE session as the admin that is killed two minutes after a disconnect. On Rocky and AlmaLinux 10, gnome-remote-desktop accepts NLA only with the shared gateway credentials, then the GDM login screen asks for the user’s own password and refuses root, and starts a GNOME session. The clipboard is on; drives, printers and audio are off. Services the desktop pulls in, such as Avahi and Bluetooth, are switched off again.

</details>

![Two ways in, two desktops](diagrams/rdp.svg)

With `gui_remote_access: xrdp`, RDP logins check a password, nothing more: there is no second factor as with SSH's key and TOTP. Reached **through a VPN (Tailscale or WireGuard) or an SSH tunnel**, the tunnel's own login supplies that second factor, and the RDP port stays closed in the firewall. A **public RDP port** puts the password alone in front of the internet; the role refuses to open one unless you acknowledge exactly that.

### Two desktops

Debian, Ubuntu and openSUSE get **XFCE with xrdp**: xrdp handles the connection, its session manager checks the login and starts a desktop for the user. RHEL 10 removed the X server xrdp needs, so Rocky and AlmaLinux 10 get Red Hat's own replacement, **GNOME with gnome-remote-desktop**, which asks for shared gateway credentials first and then shows GNOME's login screen.

## How this project hardens it

### Security threats addressed

| Threat | Mitigation in the code |
|---|---|
| A desktop on a server at all | [a warning on every run](tasks/main.yml#L84 "§doc gui.discouraged"); remote access a separate choice, off by default |
| A password-only login exposed to the internet | the port closed by default; [opening it must be acknowledged](tasks/main.yml#L124 "§doc gui.public-port"), [limited to allowed sources and rate-limited](tasks/firewall.yml#L15 "§doc gui.firewall") |
| Any local account logging in over RDP | [admins only](templates/xrdp-sesman.ini.j2#L24 "§doc gui.rdp-admins"), [never root](templates/xrdp-sesman.ini.j2#L21 "§doc gui.root") |
| A bug in xrdp, which parses every connection, becoming root | [xrdp without root, in a systemd sandbox](tasks/xrdp.yml#L94 "§doc gui.xrdp-sandbox") |
| Logins read or altered on the way | [TLS only](templates/xrdp.ini.j2#L21 "§doc gui.xrdp-tls"), with [xrdp's own certificate](tasks/xrdp.yml#L22 "§doc gui.xrdp-cert"); NLA on GNOME |
| The remote session reaching the admin's computer | [drives, printers and audio off](templates/xrdp.ini.j2#L65 "§doc gui.channels") |
| A left-open session reused | [killed two minutes after a disconnect](templates/xrdp-sesman.ini.j2#L42 "§doc gui.sessions") (xrdp) |
| Password guessing on an open port | [a fail2ban jail](tasks/fail2ban.yml#L11 "§doc gui.fail2ban") (xrdp) and UFW's rate limit |
| Services the desktop drags in (Avahi, Bluetooth, ...) | [switched off again](tasks/disable_services.yml#L19 "§doc gui.services") |
| Remote access left behind after it is turned off | [xrdp removed](tasks/remove_xrdp.yml#L7 "§doc gui.xrdp-remove"), or [GNOME's remote login](tasks/remove_gnome_rdp.yml#L10 "§doc gui.gnome-rdp-remove"), with its key, credentials and firewall rule |
| A desktop left behind after it is turned off | [removed](tasks/remove.yml#L9 "§doc gui.disable"), on GNOME only what the role installed |

### Security measures in detail

<details id="security-model">
<summary><strong>Admins only, through a tunnel</strong></summary>

> **Only members of `admin_group` may log in over RDP, root never, and the RDP port stays closed unless you open it deliberately.**
>
> With `gui_rdp_public_enabled: true` the role also wants `gui_rdp_password_only_accepted: true`, since anyone who reaches the port can guess passwords; narrow it with `gui_rdp_allowed_sources`. UFW rate-limits new connections per source, and on xrdp a fail2ban jail bans repeated failures. Over a VPN the port needs no rule at all: the tailscale and wireguard roles trust everything on `tailscale0` and `wg0`, so every tailnet device, or every peer of the WireGuard mesh (your other servers too), reaches the login screen; over SSH, tunnel `3389` to `localhost`.
>
> **Configurable:** `gui_rdp_public_enabled`, `gui_rdp_password_only_accepted`, `gui_rdp_allowed_sources`, `gui_rdp_fail2ban_enabled`. **In the code:** [the acknowledgement](tasks/main.yml#L124 "§doc gui.public-port"), [admins only](templates/xrdp-sesman.ini.j2#L24 "§doc gui.rdp-admins"), [the firewall rule](tasks/firewall.yml#L15 "§doc gui.firewall"), [the jail](tasks/fail2ban.yml#L11 "§doc gui.fail2ban").

</details>

<details id="xrdp">
<summary><strong>xrdp: TLS only, without root</strong></summary>

> **xrdp accepts TLS 1.2 or 1.3 only, with a certificate of its own, and runs as its `xrdp` account in a systemd sandbox.**
>
> xrdp parses every connection from the network; the package runs it as root. It needs no root (its port is above 1024 and its key is readable by group `xrdp`), so the unit runs it as `xrdp` with no capabilities, no new privileges and a read-only system. Debian's and Ubuntu's packages ship no AppArmor profile for it, so this sandbox is its confinement. The session manager (`xrdp-sesman`) stays root to start sessions; it listens on a local socket only. The packages point xrdp at the system's shared "snakeoil" certificate; the role gives it its own (RSA 4096, two years) and leaves the shared one alone.
>
> **In the code:** [the sandbox](tasks/xrdp.yml#L94 "§doc gui.xrdp-sandbox"), [the certificate](tasks/xrdp.yml#L22 "§doc gui.xrdp-cert"), [TLS](templates/xrdp.ini.j2#L21 "§doc gui.xrdp-tls").

</details>

<details id="rdp-virtual-channels">
<summary><strong>RDP virtual channels</strong></summary>

> **The clipboard is on; drives, printers and audio are off.**
>
> | Channel | Setting | Default | Risk |
> |---|---|---|---|
> | Clipboard | `gui_rdp_clipboard_enabled` | on | the server reads what you copy; you may paste secrets |
> | Drives | `gui_rdp_drives_enabled` | off | the server reads and writes your local files |
> | Printer | `gui_rdp_printer_enabled` | off | printer drivers, a historical exploit path |
> | Audio | `gui_rdp_audio_enabled` | off | more code, little benefit |
>
> Drives and printers share one channel, so either turns both on. On GNOME the server cannot switch channels off: it offers what the client asks for, so turn them off in the client.
>
> **In the code:** [the channels](templates/xrdp.ini.j2#L65 "§doc gui.channels").

</details>

<details id="sessions">
<summary><strong>Sessions that do not linger</strong></summary>

> **On xrdp a disconnected session is killed after two minutes; on GNOME it keeps running until you log out.**
>
> **In the code:** [the session settings](templates/xrdp-sesman.ini.j2#L42 "§doc gui.sessions").

</details>

<details id="services">
<summary><strong>What the desktop pulls in, switched off</strong></summary>

> **Avahi (announces the server on the LAN), Bluetooth, CUPS, colord, AccountsService, PulseAudio, gvfs and NetworkManager are stopped and disabled after installation.**
>
> Debian and Ubuntu install without recommended packages (about 50 fewer). On GNOME, AccountsService and colord stay: GDM needs them. NetworkManager is left alone on Rocky, where it is the network stack.
>
> **In the code:** [the packages](tasks/packages.yml#L12 "§doc gui.packages"), [the services](tasks/disable_services.yml#L19 "§doc gui.services").

</details>

<details id="gnome-remote-login">
<summary><strong>Rocky / AlmaLinux 10: GNOME remote login</strong></summary>

> **gnome-remote-desktop accepts NLA only, with shared gateway credentials, then GDM asks for the user's own password.**
>
> RHEL 10 removed the X server and TigerVNC and names gnome-remote-desktop as their replacement. The daemon runs unprivileged in its own SELinux domain and checks the gateway credentials (`vault_gui_rdp_username`, `vault_gui_rdp_password`, at least 16 characters) inside TLS before any session starts; GDM's login screen then checks the user's own password and refuses root (a PAM rule, since GDM 47 dropped `AllowRoot`). The credentials are passed to `grdctl` on a pseudo-terminal, never on a command line. It logs no client address for a failed login, so there is no fail2ban jail; UFW's rate limit takes its place. The role writes a state file before it installs anything, so removal takes away only what it added.
>
> **In the code:** [the desktop](tasks/gnome.yml#L15 "§doc gui.gnome"), [the remote login](tasks/gnome_rdp.yml#L2 "§doc gui.gnome-rdp"), [turning it off](tasks/remove_gnome_rdp.yml#L10 "§doc gui.gnome-rdp-remove"), [removing the desktop](tasks/remove_gnome.yml#L12 "§doc gui.gnome-remove").

</details>

<details id="x11-security">
<summary><strong>SSH X11 forwarding</strong></summary>

> **`gui_remote_access: x11` forwards single programs over SSH; use `ssh -X`, never `ssh -Y`.**
>
> X11 trusts every program on a display: they can read each other's windows and type into them. `-X` (untrusted) limits what the server can do to your display; `-Y` lets it read everything you type in other windows. `X11UseLocalhost yes` keeps the forwarding port on loopback. Not on Rocky/AlmaLinux 10, which have no X server.
>
> **Configurable:** `gui_remote_access`, `gui_x11_forwarding_enabled`. **In the code:** [X11 forwarding](tasks/x11_forwarding.yml#L12 "§doc gui.x11").

</details>

## On your runtime

The desktop runs on the host itself, the same with Podman, Docker or Kubernetes.

## Check it yourself

**Whether anything listens for remote logins**, on any host with the desktop:

```bash
sudo ss -ltnp 'sport = :3389'
```

Nothing with `gui_remote_access: none` (or `x11`); one listener with `xrdp`.

With `gui_remote_access: xrdp` (Debian, Ubuntu, openSUSE):

1. **xrdp without root:**

   ```bash
   ps -o user=,args= -C xrdp -C xrdp-sesman
   systemctl show xrdp -p NoNewPrivileges -p ProtectSystem
   ```

   `xrdp` for xrdp, `root` for xrdp-sesman, and `yes`, `full`.

2. **Its own certificate, TLS only:**

   ```bash
   sudo ls -l /etc/xrdp/cert.pem /etc/xrdp/key.pem
   sudo grep -E 'Security protocol|TLS connection' /var/log/xrdp.log | tail -2
   ```

   Two regular files (`root:xrdp`, the key 0640), not links; after a connection, `configured [SSL]` and `TLSv1.3`.

3. **Who got in:**

   ```bash
   sudo grep -E 'Access (granted|denied)|AUTHFAIL' /var/log/xrdp-sesman.log | tail
   ```

   `Access granted` for admins; `not in TerminalServerUsers group ... Access denied` for anyone else.

On Rocky/AlmaLinux 10 with remote login: `sudo grdctl --system status` shows RDP enabled with a TLS fingerprint.

## Running it

### Enabling

1. Set [`gui_enabled: true`](../common/defaults/main/gui.yml#L5 "§doc gui.enable-setting"). That alone gives a desktop on the machine's own monitor.
2. Only if you need it from elsewhere, set `gui_remote_access: xrdp` (and `gui_local_login_enabled: false` on a machine without a monitor). On Rocky/AlmaLinux 10, add `vault_gui_rdp_username` and `vault_gui_rdp_password` (`openssl rand -base64 24`) to `secrets.yml`.
3. Give each admin who will log in a Linux password (`sudo passwd <user>`); both login screens check it.
4. Run the playbook. With GNOME's remote login it prints the certificate's fingerprint: note it to check the first connection. The run also [refreshes the AIDE baseline](tasks/aide.yml#L2 "§doc gui.aide") for the new packages, as it does when the desktop is removed.

### Connecting

Over Tailscale, connect to `<tailnet address>:3389`; over WireGuard, to the server's `wireguard_ip`. Over SSH, `ssh -L 3389:localhost:3389 <you>@<server>` and connect to `localhost`. Clients: `mstsc` on Windows, Windows App on macOS, Remmina or `xfreerdp3` on Linux. On GNOME the client first asks for the gateway credentials, then shows the login screen.

### Rotating the certificate

The certificates are valid two years. Delete them and run the playbook with `--tags gui`: on xrdp `/etc/xrdp/cert.pem` and `key.pem`; on GNOME `rdp-tls.crt` and `rdp-tls.key` under `/var/lib/gnome-remote-desktop/.local/share/gnome-remote-desktop/certificates/`.

### Turning it off

`gui_remote_access: none` removes the remote access alone: xrdp with its key, certificate and sandbox, or GNOME's remote login with its credentials, plus the fail2ban jail and the RDP firewall rule; the desktop stays. `gui_enabled: false` removes the desktop as well (the firewall rule also by [rule pruning](../firewall/README.md#rule-pruning)). On GNOME it removes only the packages it installed and restores the previous boot target, so a host that already had GNOME keeps it.

## Where it lives in the code

- **Settings you change:** [the desktop, its local login, remote access, the open port](../common/defaults/main/gui.yml#L5 "§doc gui.enable-setting"); [port, sources, acknowledgement, channels, jail](defaults/main.yml#L16 "§doc gui.settings"); the GNOME gateway credentials (`secrets.yml`).
- **The tasks:** [what the role sets up](tasks/main.yml#L2 "§doc gui.overview") · [the acknowledgement](tasks/main.yml#L124 "§doc gui.public-port") · [packages](tasks/packages.yml#L12 "§doc gui.packages") · [services switched off](tasks/disable_services.yml#L19 "§doc gui.services") · [xrdp's certificate](tasks/xrdp.yml#L22 "§doc gui.xrdp-cert") · [xrdp's sandbox](tasks/xrdp.yml#L94 "§doc gui.xrdp-sandbox") · [the firewall](tasks/firewall.yml#L15 "§doc gui.firewall") · [fail2ban](tasks/fail2ban.yml#L11 "§doc gui.fail2ban") · [X11 forwarding](tasks/x11_forwarding.yml#L12 "§doc gui.x11") · [the warning](tasks/main.yml#L84 "§doc gui.discouraged") · [GNOME](tasks/gnome.yml#L15 "§doc gui.gnome") · [GNOME's remote login](tasks/gnome_rdp.yml#L2 "§doc gui.gnome-rdp") · [xrdp off](tasks/remove_xrdp.yml#L7 "§doc gui.xrdp-remove") · [GNOME's remote login off](tasks/remove_gnome_rdp.yml#L10 "§doc gui.gnome-rdp-remove") · [removal](tasks/remove.yml#L9 "§doc gui.disable") · [GNOME's removal](tasks/remove_gnome.yml#L12 "§doc gui.gnome-remove")
- **Templates:** [TLS](templates/xrdp.ini.j2#L21 "§doc gui.xrdp-tls") · [channels](templates/xrdp.ini.j2#L65 "§doc gui.channels") · [admins only](templates/xrdp-sesman.ini.j2#L24 "§doc gui.rdp-admins") · [no root](templates/xrdp-sesman.ini.j2#L21 "§doc gui.root") · [sessions](templates/xrdp-sesman.ini.j2#L42 "§doc gui.sessions")
- **Tests:** the [gui scenario](../../molecule/README.md#moleculegui--the-gui-role-xfce--xrdp-on-debian-13-gnome-on-rocky-linux-10) logs in with real RDP clients on both stacks (an admin, a non-admin, root, a wrong password), checks TLS, the sandbox and the certificate, the refusals of an unacknowledged open port and of a desktop nothing can reach, turning remote access off with the desktop kept, and removal. Not covered: a full graphical session after login, the fail2ban jail, Ubuntu and openSUSE.

## Trade-offs

- **No second factor for RDP**: keep it behind a VPN or SSH.
- **Hundreds of megabytes more software** to patch (GNOME about three times XFCE), and AIDE has to track it.
- **On GNOME**, GDM always runs, also with `gui_local_login_enabled: false` when remote login needs it (and shows a login screen on a VM console), sessions persist after disconnect, everyone shares the gateway credentials, and channels can only be switched off in the client.
- **The clipboard is on** by default.
- **RSA certificates** are not quantum-safe; they are valid two years, and the RDP port is closed by default.

## Going further

- [xrdp 🡽](https://github.com/neutrinolabs/xrdp/wiki): its configuration files.
- [RHEL 10: remotely accessing the desktop 🡽](https://docs.redhat.com/en/documentation/red_hat_enterprise_linux/10/html/administering_rhel_by_using_the_gnome_desktop_environment/remotely-accessing-the-desktop_administering-rhel-by-using-the-gnome-desktop-environment): the GNOME remote login this role sets up.
