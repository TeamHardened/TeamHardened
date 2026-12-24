# Role: tor

![Layer: access](../../docs/diagrams/layer-access.svg)

## In one sentence

Tor publishes this host's SSH as an onion service, an address only Tor reaches and only the admins holding a key can find, so SSH can stay closed to the internet while you reach it from anywhere, without a VPN or a fixed address.

**Assumes:** [the firewall](../firewall/README.md), which lets Tor's own account out under egress filtering and closes the public SSH port once you ask it to, and a Tor client on your workstation (Tor itself, or Tor Browser). **Builds on:** [ssh](../ssh/README.md): the login still takes your key and TOTP code. Off by default ([`tor_ssh_onion_enabled`](../common/defaults/main/access.yml#L133 "§doc tor.enable-setting")). To compare it with Tailscale, WireGuard and knockd, see [Choosing a remote-access role](../../docs/remote-access.md).

## Concepts

### An address only Tor reaches

A server's SSH normally waits on a public address: every scanner on the internet finds it within minutes, and its address tells anyone where the server is. An **onion service** turns that around. Tor on the server builds circuits through three relays of the Tor network to a few *introduction points*, and publishes a signed *descriptor* saying how to reach them, under an address made from the service's own key (56 characters, then `.onion`). A client's Tor looks the descriptor up, builds its own circuit, and both sides meet at a *rendezvous point*: neither learns the other's address, and the server never accepts a connection from the internet. Tor hands each connection to sshd on the loopback address, so the server opens no port at all.

The address is the service's public key, so it cannot be spoofed: a client that reaches `<address>.onion` talks to the holder of that key, end to end encrypted, before SSH adds its own host key check.

### Found only by the admins with a key

Anyone who learns a plain onion address can connect to it, as to any address. This role always turns on **restricted discovery** (Tor's "client authorization"): the descriptor is encrypted to each admin's x25519 public key, the [`onion_client_key`](../common/defaults/main/users.yml#L6 "§doc users.admin-users") of their `admin_users` entry. Without the matching private key, Tor cannot even read where the introduction points are: the address alone leads nowhere, and no connection attempt ever reaches the server. Behind that, sshd still asks for the SSH key and the TOTP code.

You make the key pair on your workstation with [scripts/onion-client-key.py](../../scripts/onion-client-key.py) ; the private half never leaves it.

### Onion only

With [`firewall_ssh_public_enabled: false`](../common/defaults/main/firewall.yml#L26 "§doc firewall.ssh-public-setting") as well, SSH is reachable **only** as the onion service (and over a VPN, if one is on): the host's public address answers nothing on the SSH port. The firewall refuses to close it until a run arrives over the onion, so the path you need is proven before the one you have goes. Keep your provider's web console as the way back in.

### C tor and Arti

Tor has two implementations. **C tor**, the one the Tor network has run on for twenty years, is mature, packaged everywhere, and has the onion-service defenses this role uses (proof of work, introduction rate limits). **Arti** is its rewrite in Rust, a memory-safe language, and where Tor's development is heading; its onion-service support is newer. This role runs C tor ([`tor_implementation`](defaults/main.yml#L11 "§doc tor.settings")). Arti is refused for now: no supported distribution, and not the Tor Project itself, ships a package or a signed binary of a release recent enough (taking over C tor's onion keys needs Arti 1.8.0). The service's keys stay in C tor's format, which Arti imports, so switching later keeps the address.

## How this project hardens it

### Security threats addressed

| Threat | Mitigation in the code |
|---|---|
| SSH found and attacked by scanners on the public address | the onion service, then [the public port closed](../firewall/tasks/main.yml#L367 "§doc firewall.ssh-vpn-only") |
| Strangers who learn the address reaching sshd | [restricted discovery: each admin's key, no one else's](tasks/configure.yml#L81 "§doc tor.clients") |
| The host's location revealed by how admins reach it | [an onion service on loopback, no port opened](templates/torrc.j2#L36 "§doc tor.service") |
| A flood of connection attempts over Tor | [proof of work, introduction rate limits, streams per circuit](templates/torrc.j2#L36 "§doc tor.service") |
| Tor used by something on the host to get past the egress filter | [no SOCKS port, no control port](templates/torrc.j2#L7 "§doc tor.torrc"); [only Tor's account let out](../firewall/tasks/account_egress.yml#L2 "§doc firewall.account-egress") |
| A bug in Tor turned into a foothold | [a system-call filter and a sandbox](templates/tor-hardening.conf.j2#L3 "§doc tor.unit"), its own account, the distribution's AppArmor or SELinux profile |
| Admins locked out by a configuration Tor cannot read | [checked by tor before it replaces the running one](tasks/configure.yml#L122 "§doc tor.verify"); [no key, no service](tasks/validate.yml#L2 "§doc tor.checks") |
| A Tor that stopped, unnoticed, while it is the only way in | [a health check every 15 minutes, with an alert](templates/tor-onion-check.j2#L6 "§doc tor.check") |
| A tampered package | [the signing key checked](tasks/install.yml#L50 "§doc tor.key") against [a pinned fingerprint](vars/Debian.yml#L15 "§doc tor.fingerprint") |
| An onion service left published after it is turned off | [Tor and the service's keys removed](tasks/remove.yml#L2 "§doc tor.remove") |

### Security measures in detail

<details id="restricted-discovery">
<summary><strong>Restricted discovery</strong></summary>

> **The service's descriptor is encrypted to the admins' keys, one file each in `authorized_clients/`.**
>
> Each active admin with an `onion_client_key` gets a file `<name>.auth`; a suspended or removed admin's file is deleted on the next run, and with it their means to find the service. A run with no key at all is refused: nobody could reach the service, and closing the public port would lock everyone out.
>
> **In the code:** [the admins' keys](tasks/configure.yml#L81 "§doc tor.clients"), [the checks](tasks/validate.yml#L2 "§doc tor.checks").

</details>

<details id="tor-only-publishes">
<summary><strong>Tor publishes, and does nothing else</strong></summary>

> **No SOCKS port, no control port or socket, not a relay.**
>
> A SOCKS port would let any program on the host send traffic through Tor, past the egress filter; a control port would let whoever reaches it reconfigure Tor. Both are off. Tor's account is the one let out to the whole internet, on new TCP connections only (relays listen on whatever port each chose). Tor runs in its packaged systemd unit and AppArmor (Debian, Ubuntu) or SELinux (Rocky, openSUSE) profile, which the role confines further: only a network service's system calls, no new namespaces, no memory both writable and executable. Tor's own seccomp filter (`Sandbox 1`) is off: it makes Tor exit on a reload, dropping every session over the onion.
>
> **In the code:** [the torrc](templates/torrc.j2#L7 "§doc tor.torrc"), [the sandbox](templates/tor-hardening.conf.j2#L3 "§doc tor.unit"), [Tor's way out](../firewall/tasks/account_egress.yml#L2 "§doc firewall.account-egress").

</details>

<details id="flood-defenses">
<summary><strong>Defenses against floods</strong></summary>

> **Proof of work, rate-limited introductions, and at most 10 SSH connections per circuit.**
>
> An onion service cannot block an address: every client arrives through Tor. Under a flood, the proof-of-work defense makes clients solve a small puzzle and serves those that did first; the introduction points limit how fast requests reach the service at all; and a circuit asking for more than `tor_onion_max_streams` connections is closed.
>
> **In the code:** [the service and its defenses](templates/torrc.j2#L36 "§doc tor.service"), [the limits](defaults/main.yml#L11 "§doc tor.settings").

</details>

<details id="health-check">
<summary><strong>The health check</strong></summary>

> **Every 15 minutes: Tor running, joined to the Tor network since it last started, its address and at least one admin key in place.**
>
> The first failure raises an alert, its recovery a notice. Without a control port the check reads Tor's own log ("Bootstrapped 100%") rather than asking Tor whether the descriptor is published; a Tor that joined the network publishes it within minutes.
>
> **In the code:** [the check](templates/tor-onion-check.j2#L6 "§doc tor.check").

</details>

<details id="turning-it-off">
<summary><strong>Turning it off</strong></summary>

> **`tor_ssh_onion_enabled: false` stops Tor, removes it and deletes the onion service's keys.**
>
> The private key is the address: deleted, the address can never be published again, by mistake or by someone who copied the disk. Turning the feature on again makes a new address. A tor this role did not set up (its torrc without the role's header) is left alone.
>
> **In the code:** [the removal](tasks/remove.yml#L2 "§doc tor.remove").

</details>

## On your runtime

The onion service is the same with Podman, Docker or Kubernetes: Tor runs on the host, not in a container, and reaches only sshd.

## Check it yourself

1. **Tor is up, and its address:**

   ```bash
   sudo tor-onion-check --print
   ```

   `The SSH onion service is up: <address>.onion`.

2. **No SOCKS or control port:**

   ```bash
   sudo ss -ltnp | grep -w tor
   ```

   Nothing: Tor listens on no port.

3. **The admins' keys:**

   ```bash
   sudo ls /var/lib/tor/teamhardened-ssh/authorized_clients/
   ```

   One `<name>.auth` per admin with an `onion_client_key`.

4. **Without the key, the address leads nowhere:** from your workstation, with your key file moved away and your Tor reloaded,

   ```bash
   ssh -o ProxyCommand="nc -X 5 -x 127.0.0.1:9050 %h %p" <you>@<address>.onion
   ```

   fails before SSH starts (your Tor logs that the descriptor could not be decrypted). With the key back, the TOTP prompt appears.

## Running it

### Making your key

On your workstation, from the repository root:

```bash
scripts/onion-client-key.py new
```

It saves the private key in `~/.config/teamhardened/onion-client.key` (keep a copy in your password manager) and prints the public half. Put that in your `admin_users` entry as `onion_client_key`. One key serves every host.

### Enabling

1. Set `tor_ssh_onion_enabled: true` (for all hosts in `settings.yml`, or one host in `hosts.yml`) and run the playbook.
2. The run writes the address to `host_vars/<host>/onion.yml` on the controller (`tor_onion_address`).

### Connecting over the onion

Your workstation needs Tor and your private key for the host:

- **Tor (Linux, macOS):** install `tor`, then `scripts/onion-client-key.py auth-file <address>.onion --dir <dir>`, where `<dir>` is a directory your Tor can read (for a Tor run as a system service, one owned by its account, such as `/var/lib/tor/onion-auth`), and add `ClientOnionAuthDir <dir>` to its torrc. Its SOCKS port is `9050`.
- **Tor Browser:** keep it running; its SOCKS port is `9150`. It asks for the key on first connection to the address in the browser; `scripts/onion-client-key.py auth-file <address>.onion --print-private` prints it.

Then point the host's inventory entry at the onion address:

```yaml
lab-node1:
  ansible_host: <address>.onion
  ansible_ssh_common_args: >-
    -o ProxyCommand="nc -X 5 -x 127.0.0.1:9050 %h %p"
```

`nc -X 5 -x` is OpenBSD netcat (`netcat-openbsd`; on macOS, the system `nc`); `ncat --proxy-type socks5 --proxy 127.0.0.1:9050 %h %p` does the same. [scripts/ansible-connect.py](../../scripts/ansible-connect.py) uses these settings as they are: open the connection, type the TOTP code, run the playbook.

### Closing the public port

Once a run has connected over the onion, set `firewall_ssh_public_enabled: false` and run again: the firewall checks that this run arrived over the onion, then removes the public SSH rule. Before you do, open your provider's web console once, so you know the way back in if Tor fails.

## Where it lives in the code

- **Settings you change:** [on or off](../common/defaults/main/access.yml#L133 "§doc tor.enable-setting"); [each admin's key](../common/defaults/main/users.yml#L6 "§doc users.admin-users"); [which Tor, the service's limits, the check's interval](defaults/main.yml#L11 "§doc tor.settings").
- **The role:** [what it sets up](tasks/main.yml#L2 "§doc tor.overview") · [the checks](tasks/validate.yml#L2 "§doc tor.checks") · [the signing key](tasks/install.yml#L50 "§doc tor.key") · [the admins' keys](tasks/configure.yml#L81 "§doc tor.clients") · [the address on the controller](tasks/configure.yml#L181 "§doc tor.address-file") · [turning it off](tasks/remove.yml#L2 "§doc tor.remove")
- **`templates/torrc.j2`:** [Tor as an onion service only](templates/torrc.j2#L7 "§doc tor.torrc") · [the service and its defenses](templates/torrc.j2#L36 "§doc tor.service")
- **Elsewhere:** [the health check](templates/tor-onion-check.j2#L6 "§doc tor.check") · [Tor's way out](../firewall/tasks/account_egress.yml#L2 "§doc firewall.account-egress") (firewall role) · [closing public SSH](../firewall/tasks/main.yml#L367 "§doc firewall.ssh-vpn-only") (firewall role) · [your key](../../scripts/onion-client-key.py)

## Trade-offs

- **Slow:** every keystroke crosses six relays; expect a second or more of delay, and a playbook run several times longer than over the public address.
- **fail2ban sees nothing:** onion connections reach sshd from the loopback address, which fail2ban never bans. Restricted discovery keeps strangers from reaching sshd at all, and the key and TOTP code stay in force; a stolen client key alone gets no further than the login prompt.
- **Onion clients share one address:** sshd sees every onion connection come from `127.0.0.1`, so OpenSSH's per-source penalties (a refused code, a dropped connection) count against all of them together. A few wrong TOTP codes from one admin delay every admin's next login over the onion, for seconds up to a few minutes. Wait, then try again with a fresh code.
- **Removing a key takes effect at the next lookup:** a removed admin's Tor may still hold the descriptor it read before, and reach the login prompt until the service's introduction points change (within a day). Their account and TOTP, which the users role removes, still keep them out.
- **One more thing to keep running:** when SSH is reachable only over the onion, a broken Tor locks the admins out until someone uses the provider's console. The health check alerts on it.
- **The key is the address:** losing `/var/lib/tor/teamhardened-ssh` (a rebuilt disk) changes the address, and every admin's inventory then needs the new one from `onion.yml`. The [backup role](../backup/README.md#what-is-backed-up) keeps a copy: after the rebuilt host's first run, restore it in place of the new one, owned by Tor's account, restart Tor, and the old address is back.
- **Tor's network sees a Tor client:** the host's provider can tell it runs Tor, though not what for. Some networks block Tor; the host then needs [bridges 🡽](https://support.torproject.org/censorship/), which this role does not configure.

## Going further

- [Onion services 🡽](https://community.torproject.org/onion-services/): how they work, from the Tor Project.
- [Client authorization 🡽](https://community.torproject.org/onion-services/advanced/client-auth/): restricted discovery, and the key files.
- [Arti 🡽](https://tpo.pages.torproject.net/core/arti/): Tor in Rust.
- [docs/remote-access.md](../../docs/remote-access.md): the onion service compared with Tailscale, WireGuard and knockd.
