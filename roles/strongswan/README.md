# Role: strongswan

![Layer: access](../../docs/diagrams/layer-access.svg)

## In one sentence

strongSwan runs an IKEv2 VPN server that the admins' phones, laptops and desktops join with the VPN client their system already has, each with a certificate from a CA only your controller holds, so SSH and the host's own services can stay off the internet, and a device can send all its traffic out through the host.

**Assumes:** [the firewall](../firewall/README.md), which trusts the tunnel's interface, forwards an exit node's traffic to the internet only, and closes the public SSH port once you ask it to. **Builds on:** [ssh](../ssh/README.md): the login still takes your key and TOTP code. Off by default ([`strongswan_enabled`](../common/defaults/main/access.yml#L175 "§doc strongswan.enable-setting")). To compare it with Tailscale, WireGuard, Tor and knockd, see [Choosing a remote-access role](../../docs/remote-access.md).

## Concepts

### A VPN the devices already speak

**IPsec** encrypts IP packets between two machines; **IKEv2** is the protocol that authenticates them and agrees on the keys. iOS, iPadOS, macOS and Windows have an IKEv2 client built in, Android has the strongSwan app, and Linux has strongSwan itself. So unlike [WireGuard](../wireguard/README.md), a device joins with nothing to install on most systems: you import one profile. Joined, it gets an address in the tunnel (`strongswan_subnet`, 10.102.0.0/24 by default) and reaches the host at the first one, 10.102.0.1: SSH and anything bound there, and nothing else on the host's network.

WireGuard is simpler, faster and has less code; IPsec is what a corporate laptop or a phone without extra apps can use, and some networks let only IPsec through. Both can run on one host.

### Certificates from your own CA

Each device in [`strongswan_clients`](../common/defaults/main/access.yml#L175 "§doc strongswan.enable-setting") gets a certificate signed by a small **CA** that the run makes once on your controller (`strongswan-pki/`, git-ignored). The server proves itself with a certificate from the same CA, for the name the devices dial (`strongswan_server_name`), so a device can tell the real server from one that intercepts the connection. There are no passwords to phish or guess: a device without a key the CA certified gets no further than the first, unauthenticated exchange.

The server's key is made on the host and never leaves it. A device's key is made on the controller, because its profile must carry it (an iPhone or Windows imports a PKCS#12 file, key and certificate together).

### Only the listed devices

Each device has a connection of its own on the server, which accepts **only the certificate issued to it**, not any certificate the CA signed. Take a device off the list and run the playbook: its connection is gone, its certificate is deleted from the hosts and the controller, and the device is refused, though its certificate is still valid and signed. No revocation list to publish or fetch.

### An exit node

With [`strongswan_exit_node: true`](../common/defaults/main/access.yml#L223 "§doc strongswan.exit-setting") on a host, the devices whose entry names it in `exit_via` send **all** their internet traffic (IPv4 and IPv6) through it, and their DNS lookups to its resolver. On a café's network, the network then sees only encrypted packets to the host. The host passes the traffic on to the internet only, never to private networks, link-local addresses or the cloud's metadata service, exactly as a [WireGuard exit node](../wireguard/README.md#an-exit-node) does: the two share the base role's forwarding and the firewall's forward block. A device without `exit_via` reaches only the host, even if it asks for more (an iPhone always does): the server narrows what it may send.

### Only a patched server runs

An IKE server answers anyone on the internet before they authenticate, so a flaw in how it reads their first messages is open to everyone. The role keeps a list of the strongSwan security fixes that reach a server set up this way (from strongSwan's own advisories), and reads the installed package: each fix must be in its upstream release, or named in its changelog (distributions backport fixes into older releases). If one is missing, the role upgrades the package, and if even the newest lacks it, stops the server and refuses, naming the CVEs. It starts again on the first run after the distribution's security update.

### ML-KEM, where the package has it

A key exchange recorded today could be decrypted by a future quantum computer. **ML-KEM** is a key exchange designed to resist one. Where the host's strongSwan can do it (strongSwan 6 with OpenSSL 3.5, as on Ubuntu 26.04), the server offers X25519 and then ML-KEM-768 together (a hybrid): the keys stay secret as long as either holds. Debian 13's strongSwan 6.0.1 cannot, and offers X25519 or P-384 alone. Apple's and Windows' clients offer neither X25519 nor ML-KEM, and get P-384.

## How this project hardens it

### Security threats addressed

| Threat | Mitigation in the code |
|---|---|
| SSH and the host's services found and attacked on the public address | reached over the tunnel, then [the public port closed](../firewall/tasks/main.yml#L367 "§doc firewall.ssh-vpn-only") |
| A password phished, guessed or leaked | [certificates from your own CA](tasks/pki.yml#L41 "§doc strongswan.ca"), no passwords |
| A lost or retired device's certificate still accepted | [one connection per device, accepting only its certificate](templates/swanctl.conf.j2#L4 "§doc strongswan.connections"); [its files deleted when it leaves the list](tasks/pki.yml#L342 "§doc strongswan.revoke") |
| A server impersonated by someone in the path | [the server's certificate, for the name the devices dial](tasks/pki.yml#L103 "§doc strongswan.server-cert"), its key never off the host |
| A known flaw in the IKE daemon used before anyone authenticates | [no server without the listed security fixes](tasks/fixes.yml#L2 "§doc strongswan.fixes") ([the list](vars/main.yml#L13 "§doc strongswan.fixes-list")) |
| A flaw in the daemon turned into a foothold | [a sandbox](templates/strongswan-hardening.conf.j2#L2 "§doc strongswan.unit"), the distribution's AppArmor or SELinux profile |
| Recorded traffic decrypted later by a quantum computer | [ML-KEM-768 with X25519, where the package has it](tasks/configure.yml#L19 "§doc strongswan.mlkem") |
| A device using the VPN to reach further than the host | [its traffic selector: the host's tunnel address only](templates/swanctl.conf.j2#L4 "§doc strongswan.connections") |
| An exit node used to reach the provider's internal network or metadata service | [the firewall's forward block](../firewall/tasks/exit_forward.yml#L2 "§doc firewall.exit-forward") |
| A café's network reading an exit device's DNS lookups | [the exit node answers them](tasks/exit.yml#L2 "§doc strongswan.exit-dns"), over DNS over TLS |
| A VPN server left running after it is turned off | [the server, its keys and its interface removed](tasks/remove.yml#L2 "§doc strongswan.remove") |

### Security measures in detail

<details id="the-tunnel-interface">
<summary><strong>The tunnel interface</strong></summary>

> **What the devices send arrives decrypted on `ipsec0`, an XFRM interface, and only there.**
>
> Every IPsec SA of the VPN carries the interface's ID, so the kernel delivers what it decrypted on `ipsec0`, and encrypts what the host routes to a device's address. The firewall trusts `in on ipsec0` as it trusts `wg0`; a packet that claims a tunnel address but arrives on the public interface is not on `ipsec0`, and gets nothing. IKE (500/udp) and ESP in UDP (4500/udp) are the only ports opened; the server always uses UDP encapsulation, so networks that drop plain ESP still pass it.
>
> **In the code:** [the interface](templates/strongswan-ipsec0.service.j2#L2 "§doc strongswan.interface"), [the firewall rules](tasks/firewall.yml#L2 "§doc strongswan.firewall").

</details>

<details id="proposals">
<summary><strong>Proposals</strong></summary>

> **AES-256-GCM, SHA-384 to derive keys, and X25519 (with ML-KEM where the package has it) or P-384; nothing weaker.**
>
> Each SA's rekeying runs its own key exchange (perfect forward secrecy), so a key stolen from memory later opens at most an hour's traffic. Windows offers 1024-bit Diffie-Hellman by default: its script sets the same strong proposals. The certificates are ECDSA P-384, which every client here accepts.
>
> **In the code:** [the connections](templates/swanctl.conf.j2#L4 "§doc strongswan.connections"), [ML-KEM](tasks/configure.yml#L19 "§doc strongswan.mlkem").

</details>

<details id="the-sandbox">
<summary><strong>The daemon's sandbox</strong></summary>

> **charon runs with the system read-only, no new privileges, only the network capabilities IPsec needs, and a system-call filter.**
>
> It parses what anyone sends to the IKE ports, so a flaw in it is reachable from the internet; the sandbox limits what code run through such a flaw could do. It also starts only after `ipsec0`, so no SA is set up before the interface its traffic belongs to.
>
> **In the code:** [the sandbox](templates/strongswan-hardening.conf.j2#L2 "§doc strongswan.unit").

</details>

<details id="the-security-fixes-check">
<summary><strong>The security fixes check</strong></summary>

> **Each listed fix must be in the package's upstream release or its changelog; otherwise it is upgraded, and if still missing, the server is stopped and the run refuses.**
>
> The list names each CVE that reaches an IKEv2 server set up as this one, with the release that fixed it; the comment above it names those left out and why (EAP, PT-TLS, high availability). When strongSwan publishes a new advisory, its CVEs go on the list, and a host whose package lacks them stops serving until it is patched. Distributions list backported fixes only in the changelog, so on a system built without `/usr/share/doc` (some minimized images), backports go unseen and the refusal says the changelog could not be read. The server is not stopped while the run connects through it, which would cut the run off: the run refuses, and says so.
>
> **In the code:** [the check](tasks/fixes.yml#L2 "§doc strongswan.fixes"), [the list](vars/main.yml#L13 "§doc strongswan.fixes-list").

</details>

<details id="the-devices-profiles">
<summary><strong>The devices' profiles</strong></summary>

> **Written to `strongswan-clients/<device>/` on the controller, one set per server, mode 0600.**
>
> Each profile carries the device's private key, or the password to its PKCS#12 file. That file's own encryption is 3DES with SHA-1, the only kind Apple's profiles accept: it protects the file on its way to the device, under a random password, and nothing once it is imported.
>
> **In the code:** [the profiles](tasks/clients.yml#L2 "§doc strongswan.profiles"), [the devices' certificates](tasks/pki.yml#L206 "§doc strongswan.client-certs").

</details>

## On your runtime

The VPN is the same with Podman, Docker or Kubernetes: strongSwan runs on the host, not in a container.

## Check it yourself

1. **The server and its interface:**

   ```bash
   systemctl is-active strongswan strongswan-ipsec0
   ip -d link show ipsec0
   ```

   `active` twice, and `xfrm if_id 0x2a`.

2. **One connection per device:**

   ```bash
   sudo swanctl --list-conns | grep '^th-'
   ```

   `th-<device>` for each device in `strongswan_clients`.

3. **Who is connected, and with what:**

   ```bash
   sudo swanctl --list-sas
   ```

   Each device's IKE SA, `ESTABLISHED`, with its proposal (`AES_GCM_16-256/PRF_HMAC_SHA2_384/CURVE_25519`, with `ML_KEM_768` where the host has it) and, under the child SA, what it may reach (`10.102.0.1/32` for a device that only reaches the host).

4. **ML-KEM:**

   ```bash
   sudo swanctl --list-algs | grep -i kem
   ```

   `ML_KEM_768` where the server offers it; nothing on Debian 13.

## Running it

### Enabling

1. List the devices in `strongswan_clients`, a lowercase name each, and set `strongswan_enabled: true` (for all hosts in `settings.yml`, or one host in `hosts.yml`).
2. Check `strongswan_server_name`: the name or public address the devices connect to. It defaults to `ansible_host`; set a DNS name if the host has one.
3. Run the playbook. A host whose strongSwan lacks a listed fix refuses, naming the CVEs: today Debian 13 has them all, while Ubuntu 26.04, openSUSE Leap 16.1 and Rocky Linux 10 (EPEL) wait for their distribution's update.

### Joining from each device

The run writes `strongswan-clients/<device>/` on the controller, with one set of profiles per server. Each holds the device's key: move it over a channel you trust (a cable, an encrypted message to yourself), then delete the copies you no longer need.

- **iPhone, iPad, Mac:** open `<host>.mobileconfig` and install it (iOS: Settings, Profile Downloaded). It carries the CA, the device's key and the connection.
- **Windows:** copy the device's directory, open PowerShell as administrator there and run `.\<host>.ps1`. It trusts the CA, imports the device's certificate into the machine's store (Windows' IKEv2 client uses only machine certificates), and adds the connection with strong proposals.
- **Android:** install the strongSwan app, then open `<host>.sswan` in it; it asks for the password in `<device>.p12-password`.
- **Linux:** install strongSwan's `charon-systemd` and `strongswan-swanctl`, then follow the steps at the top of `<host>.swanctl.conf`.

### Removing a device

Delete its entry from `strongswan_clients` and run the playbook: its connection, its certificate on every host, and its key and profiles on the controller go. To replace a device's certificate instead (one that expires, or a key you no longer trust), delete `strongswan-pki/clients/<device>.*` and run again, then import the new profile.

### SSH only over the VPN

Join from your workstation. In `hosts.yml`, on the host's entry, set `strongswan_server_name` to the name or address the devices connect to now (the value `ansible_host` has, unless you had set another), and `ansible_host` to `10.102.0.1` (the first address of its `strongswan_subnet`). Without the first, the server's certificate would be made for an address inside the tunnel and every device would refuse the server, so the role [stops](tasks/validate.yml#L2 "§doc strongswan.checks") instead. Run once over the tunnel. Then set `firewall_ssh_public_enabled: false` and run again: the firewall checks that this run arrived over the tunnel, then removes the public SSH rule. Keep your provider's web console as the way back in.

## Where it lives in the code

- **Settings you change:** [on or off, the devices, the subnet](../common/defaults/main/access.yml#L175 "§doc strongswan.enable-setting"); [an exit node](../common/defaults/main/access.yml#L223 "§doc strongswan.exit-setting"); [the server's name, IPv6, certificates, MTU](defaults/main.yml#L10 "§doc strongswan.settings").
- **The role:** [what it sets up](tasks/main.yml#L2 "§doc strongswan.overview") · [the checks](tasks/validate.yml#L2 "§doc strongswan.checks") · [the security fixes](tasks/fixes.yml#L2 "§doc strongswan.fixes") · [the CA](tasks/pki.yml#L41 "§doc strongswan.ca") · [the server's certificate](tasks/pki.yml#L103 "§doc strongswan.server-cert") · [the devices' certificates](tasks/pki.yml#L206 "§doc strongswan.client-certs") · [a device taken off the list](tasks/pki.yml#L342 "§doc strongswan.revoke") · [ML-KEM](tasks/configure.yml#L19 "§doc strongswan.mlkem") · [the firewall rules](tasks/firewall.yml#L2 "§doc strongswan.firewall") · [the exit node's DNS](tasks/exit.yml#L2 "§doc strongswan.exit-dns") · [the profiles](tasks/clients.yml#L2 "§doc strongswan.profiles") · [turning it off](tasks/remove.yml#L2 "§doc strongswan.remove")
- **Templates:** [the connections](templates/swanctl.conf.j2#L4 "§doc strongswan.connections") · [the interface](templates/strongswan-ipsec0.service.j2#L2 "§doc strongswan.interface") · [the exit node's NAT](templates/strongswan-ipsec0.service.j2#L28 "§doc strongswan.exit-nat") · [the sandbox](templates/strongswan-hardening.conf.j2#L2 "§doc strongswan.unit")
- **Elsewhere:** [packet forwarding](../base/tasks/forwarding.yml#L2 "§doc base.forwarding") (base role) · [what an exit node forwards](../firewall/tasks/exit_forward.yml#L2 "§doc firewall.exit-forward") (firewall role) · [closing public SSH](../firewall/tasks/main.yml#L367 "§doc firewall.ssh-vpn-only") (firewall role)

## Trade-offs

- **Only patched packages run:** today that is Debian 13 alone. Ubuntu 26.04 and openSUSE Leap 16.1 lack strongSwan 6.2.0's fixes, and EPEL's package for Rocky Linux and AlmaLinux lacks 6.1.0's too; the role starts there on its own once they are patched. Red Hat's own IPsec, Libreswan, is not used.
- **The controller makes the devices' keys:** unlike WireGuard, where each workstation makes its own, a profile carries the device's key, so whoever gets the profile can join as that device. Move profiles over a channel you trust, and keep `strongswan-pki/` as safe as your vault password.
- **A device is locked out at the next run, not before:** removing it takes effect when the playbook runs; until then, its certificate still works. There is no revocation list a server checks between runs.
- **Windows uses a machine certificate:** every account on that Windows machine can use the connection, and the script needs an administrator.
- **One subnet per host, the same by default:** a device joined to two hosts at once would get two addresses in the same subnet; give each host its own `strongswan_subnet` if a device joins several.
- **UDP only:** a network that blocks UDP 500 and 4500 blocks the VPN; there is no fallback over TCP.
- **Certificates expire:** a device's after three years (`strongswan_client_cert_days`), when it must import a new profile; the run warns 60 days before. The server's renews itself.

## Going further

- [strongSwan's documentation 🡽](https://docs.strongswan.org/docs/latest/): swanctl.conf, proposals, and its client interoperability pages.
- [strongSwan's security advisories 🡽](https://strongswan.org/security/): where the fixes list comes from.
- [docs/remote-access.md](../../docs/remote-access.md): strongSwan compared with Tailscale, WireGuard, Tor and knockd.
