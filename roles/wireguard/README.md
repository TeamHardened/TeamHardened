# Role: wireguard

![Layer: access](../../docs/diagrams/layer-access.svg)

## In one sentence

WireGuard links your servers and admin workstations with encrypted tunnels that you run yourself, with no coordination server and no account anywhere, so services between them never have to face the internet.

**Assumes:** [the firewall](../firewall/README.md). **Builds on:** nothing else; every host in the play joins the mesh. Off by default (`wireguard_enabled`). To compare it with Tailscale, knockd and Cloudflare Tunnel, see [Choosing a remote-access role](../../docs/remote-access.md).

## Concepts

### A mesh of keys

<details>
<summary>A WireGuard mesh: keys and paths</summary>

Each server makes its own WireGuard key pair; the private key never leaves it and is readable by root only. The Ansible controller collects only the public keys and writes every server a wg0.conf listing the other servers as peers. Servers talk through an encrypted tunnel, each peer allowed only its own /32 tunnel address; each trusts its wg0 interface and opens UDP 51820. An admin workstation at .200 makes its own key and connects with a client config written on the controller, with a 25-second keepalive. Services bound to a tunnel address are reachable from the mesh only; internet traffic keeps using the normal interface.

</details>

![A WireGuard mesh: keys and paths](diagrams/mesh.svg)

Each server makes its own key pair. Its **private key** never leaves it; its **public key** is its identity in the mesh. Every server lists every other server as a **peer**: a public key, the one tunnel address that peer may use (`/32`), and where to reach it. A packet from a key that is not listed is dropped without an answer, so the WireGuard port can be open to the whole internet. Ansible does the bookkeeping: it collects the public keys and writes each server's list.

### Only the tunnel addresses

Each server gets an address in `wireguard_subnet` (`10.100.0.0/24` by default) on the `wg0` interface. Only traffic for those addresses goes through the tunnel; internet traffic keeps using the normal interface. A service bound to a tunnel address (syslog to the collector, backups, metrics, a database replica) can then be reached by the other servers only, encrypted, without a firewall rule per port.

### WireGuard vs Tailscale

Unlike Tailscale there is no coordination server, so nothing outside your servers decides who joins. The price: peers are reached at fixed addresses (each server's `ansible_host`), adding a host means re-running the playbook on all of them, and a peer behind NAT must be the one that connects (admin workstations do, with a keepalive).

## How this project hardens it

### Security threats addressed

| Threat | Mitigation in the code |
|---|---|
| Internal services exposed to the internet | services bound to [this host's tunnel address](templates/wg0.conf.j2#L5 "§doc wireguard.interface"); [the tunnel trusted, the rest default-deny](tasks/firewall.yml#L10 "§doc wireguard.firewall") |
| Traffic between servers read or altered on the way | WireGuard's encryption, with [each peer pinned to its key and address](templates/wg0.conf.j2#L23 "§doc wireguard.peers") |
| A stolen private key | [made on the host, root-only, never copied](tasks/keys.yml#L25 "§doc wireguard.keys") |
| A host left in the mesh after WireGuard is turned off | [interface down, keys deleted](tasks/remove.yml#L32 "§doc wireguard.disable") |
| A mesh built with peers missing | [every host in the play, or the run stops](tasks/main.yml#L38 "§doc wireguard.all-hosts") |

### Security measures in detail

<details id="wireguard-mesh-vpn">
<summary><strong>The mesh between the servers</strong></summary>

> **Each server lists every other server as a peer allowed exactly its own tunnel address.**
>
> `AllowedIPs` is a `/32` per peer: a peer can neither send from another address nor receive traffic meant for one. Each peer's endpoint is its `ansible_host` on `wireguard_port` (UDP 51820). The interface's MTU is 1420 (Ethernet's 1500 minus WireGuard's overhead).
>
> **Configurable:** `wireguard_ip` (per host), `wireguard_subnet`, `wireguard_port`, `wireguard_mtu`. **In the code:** [this host's tunnel](templates/wg0.conf.j2#L5 "§doc wireguard.interface"), [the peers](templates/wg0.conf.j2#L23 "§doc wireguard.peers"), [the settings](defaults/main.yml#L10 "§doc wireguard.settings").

</details>

<details id="keys">
<summary><strong>Private keys that never leave the host</strong></summary>

> **`wg genkey` runs on each server; the key is written root-only and loaded by wg-quick from its file.**
>
> The key file is created under `umask 077` in a 0700 directory, so it is never readable by anyone else, even for a moment. `wg0.conf` does not contain it (`PostUp = wg set %i private-key ...`), and Ansible reads only the public key, so the private key is not in the controller's memory or in any diff.
>
> **In the code:** [the key](tasks/keys.yml#L25 "§doc wireguard.keys"), [how wg-quick loads it](templates/wg0.conf.j2#L5 "§doc wireguard.interface").

</details>

<details id="firewall">
<summary><strong>The tunnel trusted in the firewall</strong></summary>

> **UDP 51820 is open to everyone; `wg0` is allowed in and out; everything else stays default-deny.**
>
> Packets arriving on `wg0` were decrypted with a listed peer's key, so they are trusted as a whole. Outbound on `wg0` is what this server sends its peers: with egress filtering it would otherwise be stopped before it is encrypted, and no handshake would ever start. The encrypted packets leave through the firewall role's egress rule for `wireguard_port`.
>
> **In the code:** [the rules](tasks/firewall.yml#L10 "§doc wireguard.firewall").

</details>

<details id="admin-workstations">
<summary><strong>Admin workstations</strong></summary>

> **A workstation makes its own key; the role writes it a client config to finish by hand.**
>
> `wireguard_admin_peers` lists each workstation's public key and tunnel address. The servers list it with no endpoint (it roams) and a 25-second keepalive; the client config the role writes on the controller (`wireguard-clients/<name>.conf`, ignored by git) lists every server, with `PASTE_YOUR_PRIVATE_KEY_HERE` where the workstation's own key goes.
>
> **Configurable:** `wireguard_admin_peers`, `wireguard_client_configs_dir`. **In the code:** [the servers' side](templates/wg0.conf.j2#L47 "§doc wireguard.admin-peers"), [the client configs](tasks/client_configs.yml#L11 "§doc wireguard.clients").

</details>

<details id="removal">
<summary><strong>Turning it off closes the tunnel</strong></summary>

> **With `wireguard_enabled: false` the role takes `wg0` down and deletes the keys and the configuration.**
>
> It refuses to continue if Ansible itself connects through WireGuard. An unused private key is only something to steal: whoever holds it can pose as this host to every peer that still lists it, so it is deleted, and `wireguard-tools` is removed unless another tunnel remains. Run the playbook without `--limit` so the other servers drop this one from their peers; the firewall rules are deleted by [rule pruning](../firewall/README.md#rule-pruning). Delete the admin client configs on the controller yourself.
>
> **In the code:** [the removal](tasks/remove.yml#L32 "§doc wireguard.disable").

</details>

## On your runtime

WireGuard works the same with Podman, Docker or Kubernetes. The firewall lets everything arriving on `wg0` through, so a service published on all addresses is reachable from every peer, as on Tailscale; publish it on `127.0.0.1` to keep it off the mesh. The WAF's admin UI listens there only with `bunkerweb_ui_remote_access`.

## Check it yourself

1. **The tunnel and its peers:**

   ```bash
   sudo wg show
   ```

   Every other server as a peer, each with a recent "latest handshake" once traffic has flowed.

2. **A peer answers over the tunnel:**

   ```bash
   ping -c 3 10.100.0.2      # another server's wireguard_ip
   ```

3. **The private key is in its file only:**

   ```bash
   sudo stat -c '%a %U %n' /etc/wireguard /etc/wireguard/wg0.key
   sudo grep -c PrivateKey /etc/wireguard/wg0.conf
   ```

   `700 root` and `600 root`, and `0`.

4. **The firewall rules:**

   ```bash
   sudo ufw show added | grep -i wireguard
   ```

   The port, and `wg0` in and out.

## Running it

### Enabling

1. Give every host a unique `wireguard_ip` in `host_vars/<host>.yml`, for example `wireguard_ip: "10.100.0.1"`. A suggested plan for the `/24`: `.1`–`.49` servers, `.50`–`.99` reserved, `.200`–`.254` workstations.
2. Set [`wireguard_enabled: true`](../common/defaults/main/access.yml#L32 "§doc wireguard.enable-setting").
3. Run the playbook on **all hosts at once** (no `--limit`, no `serial: 1`): each server's peer list comes from the other hosts in the same run, and the role stops if hosts are missing.

### Adding an admin workstation

1. On the workstation: `umask 077; wg genkey | tee ~/.wireguard/wg0.key | wg pubkey > ~/.wireguard/wg0.pub`.
2. Add `{name: <name>, public_key: <contents of wg0.pub>, wireguard_ip: 10.100.0.200}` to `wireguard_admin_peers` and run the playbook.
3. Open `wireguard-clients/<name>.conf` on the controller, replace `PASTE_YOUR_PRIVATE_KEY_HERE` with the workstation's private key, and import it (`sudo wg-quick up ./<name>.conf`, or the WireGuard app).

## Where it lives in the code

- **Settings you change:** [on or off, admin peers](../common/defaults/main/access.yml#L32 "§doc wireguard.enable-setting"); [port, subnet, MTU, client configs](defaults/main.yml#L10 "§doc wireguard.settings"); `wireguard_ip` (`host_vars`).
- **The role:** [what it sets up](tasks/main.yml#L2 "§doc wireguard.overview") · [all hosts in the play](tasks/main.yml#L38 "§doc wireguard.all-hosts") · [the keys](tasks/keys.yml#L25 "§doc wireguard.keys") · [the firewall rules](tasks/firewall.yml#L10 "§doc wireguard.firewall") · [client configs](tasks/client_configs.yml#L11 "§doc wireguard.clients") · [turning it off](tasks/remove.yml#L32 "§doc wireguard.disable")
- **`templates/wg0.conf.j2`:** [this host's tunnel](templates/wg0.conf.j2#L5 "§doc wireguard.interface") · [the server peers](templates/wg0.conf.j2#L23 "§doc wireguard.peers") · [admin workstations](templates/wg0.conf.j2#L47 "§doc wireguard.admin-peers")
- **Tests:** the [wireguard scenario](../../molecule/README.md#moleculewireguard--a-real-wireguard-mesh-firewall--wireguard-roles) builds a mesh through egress filtering, joins an admin workstation with its generated config, and removes WireGuard from one server.

## Trade-offs

- **Every peer reaches every service on `wg0`**: a compromised server can reach the others' tunnel-bound services. Bind services to the tunnel address only where every server may reach them.
- **Fixed addresses:** peers are reached at their `ansible_host`; a server that changes address needs a playbook run on all of them.
- **No central revocation:** removing a host means re-running the playbook everywhere.
- **Admin workstations** are trusted like servers once their key is listed; remove a lost laptop from `wireguard_admin_peers` and run the playbook.
- **A change to the peers restarts `wg0`**, dropping tunnel traffic for about a second.

## Going further

- [WireGuard 🡽](https://www.wireguard.com/): the protocol and its design.
- [docs/remote-access.md](../../docs/remote-access.md): WireGuard compared with Tailscale, knockd and Cloudflare Tunnel.
