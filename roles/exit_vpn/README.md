# Role: exit_vpn

![Layer: access](../../docs/diagrams/layer-access.svg)

## In one sentence

On an exit node, the exit VPN sends the clients' internet traffic out through Mullvad instead of the host's own uplink, from a network namespace of its own, so the sites they visit never see the host's address while the host's own traffic stays direct.

**Assumes:** an exit node: [WireGuard](../wireguard/README.md#an-exit-node) (`wireguard_exit_node`) or [strongSwan](../strongswan/README.md#an-exit-node) (`strongswan_exit_node`), and a Mullvad account. Not Tailscale's, for now (see [Trade-offs](#trade-offs)). **Builds on:** [the firewall](../firewall/README.md), whose exit-node block still refuses private networks. Off by default ([`exit_vpn`](defaults/main.yml#L10 "§doc exit_vpn.enable-setting")).

## Concepts

### Out through a VPN provider

An exit node passes its clients' traffic on to the internet: the network an admin sits on (a café, a hotel) then sees only encrypted packets to the host. But the sites they visit see the host's address, and the host's provider sees where the traffic goes. With the exit VPN, that traffic goes one step further, through a commercial VPN provider (Mullvad), and leaves from one of its servers: the sites see Mullvad's address, and the host's provider sees only a tunnel to Mullvad. Their DNS lookups take the same way, to Mullvad's resolver inside the tunnel; the host itself never answers them.

The host's own traffic does not: package updates, alert mail and its own DNS over TLS leave directly, as before. An exit VPN for the whole host would make every update and alert depend on Mullvad, and hide nothing the provider does not already know about its own server.

### A network namespace of its own

A **network namespace** is a separate network stack inside the same Linux kernel: its own interfaces, routes and firewall. Mullvad's daemon runs inside one, named `exitvpn`, so its tunnel, its routes and its lockdown firewall exist there alone and never touch the host's. A **veth pair**, a virtual cable with one end on the host (`exitvpn0`) and one inside (`exitvpn1`), links the two.

**Policy routing** then picks the path by where a packet came from, not only where it goes: a packet that arrives from the clients' tunnels (`wg0`, `ipsec0`) is looked up in a routing table of its own, `exitvpn`, whose default route points into the namespace. Under it lies an *unreachable* route: while the namespace or the tunnel is down, the clients' traffic is refused, never looked up in the host's own table and sent out directly. That is **failing closed**.

### Lockdown

Mullvad's **lockdown mode** blocks everything in the namespace that does not go through the tunnel, except the daemon's own calls to Mullvad. It is always on here: if the tunnel drops, the clients' traffic stops instead of leaving from the namespace without it.

## How this project hardens it

### Security threats addressed

| Threat | Mitigation in the code |
|---|---|
| The sites the clients visit, and the host's provider, linking their traffic to this host | [the clients' traffic routed into the namespace](templates/exitvpn-routing.service.j2#L2 "§doc exit_vpn.routing"), out through Mullvad |
| The clients' traffic leaving directly when the tunnel is down | [an unreachable route under the namespace's](templates/exitvpn-routing.service.j2#L2 "§doc exit_vpn.routing"), [lockdown always on](templates/exitvpn-mullvad.j2#L6 "§doc exit_vpn.configure"), [the namespace forwarding only into the tunnel](templates/exitvpn-netns.service.j2#L48 "§doc exit_vpn.netns-forward"), [the firewall refusing anything but the namespace](tasks/firewall.yml#L2 "§doc exit_vpn.firewall") |
| The clients' DNS lookups leaving outside the tunnel | [sent on to Mullvad's resolver](templates/exitvpn-routing.service.j2#L39 "§doc exit_vpn.dns"), [never answered by the host itself](templates/ufw-exit-vpn.rules.j2#L19 "§doc exit_vpn.dns-input") (over IPv6, refused) |
| The VPN taking over the host's own traffic (updates, alerts) | [the daemon in a namespace of its own](templates/exitvpn-netns.service.j2#L2 "§doc exit_vpn.netns"); [checked every 10 minutes](templates/exitvpn-check.j2#L6 "§doc exit_vpn.check") |
| A tampered package | [its hash pinned](tasks/install.yml#L2 "§doc exit_vpn.install"), [its signature checked](tasks/install.yml#L69 "§doc exit_vpn.signature") against [a pinned key](vars/main.yml#L40 "§doc exit_vpn.fingerprint") |
| A bug in the daemon turned into a foothold | [two capabilities, a read-only system, the tunnel device alone](templates/exitvpn-mullvad.service.j2#L2 "§doc exit_vpn.daemon") |
| The namespace used to reach anything but Mullvad | [only the WireGuard port and the API's HTTPS](tasks/firewall.yml#L2 "§doc exit_vpn.firewall") |
| The account number leaked | [root-only, never logged, given on standard input](tasks/configure.yml#L87 "§doc exit_vpn.account") |
| A device slot held by a host that no longer uses it | [logged out when turned off](tasks/remove.yml#L2 "§doc exit_vpn.remove") |

### Security measures in detail

<details id="installed-from-the-signed-package">
<summary><strong>Installed from the signed package</strong></summary>

> **Only the daemon, its command line and two resources, from Mullvad's .deb.**
>
> Mullvad's repositories install the desktop app, with its Electron interface's dependencies, and its install script starts the daemon in the host's own namespace. The run downloads the .deb instead, checks its SHA-256 and its signature, and unpacks only what it needs into `/opt/mullvad/<version>/`, with `ar` and `tar`, on every family alike. A new release is a change of [`exit_vpn_mullvad_version` and `exit_vpn_mullvad_deb_sha256`](defaults/main.yml#L41 "§doc exit_vpn.settings").
>
> **In the code:** [the download and checks](tasks/install.yml#L2 "§doc exit_vpn.install"), [the signature](tasks/install.yml#L69 "§doc exit_vpn.signature").

</details>

<details id="forwarding-through-lockdown">
<summary><strong>Forwarding through lockdown</strong></summary>

> **While connected, Mullvad's own firewall in the namespace lets the clients' traffic into the tunnel; while not, it drops it.**
>
> The daemon's firewall is built for a desktop, whose own traffic it guards, but its forward chain accepts whatever leaves through the tunnel's interface (`wg0-mullvad`), as the namespace's own forward policy does. Disconnected, blocked or stopped (lockdown keeps its rules in place), it drops everything forwarded: the clients get no answer. Its rules live in the namespace, though, and every start of the netns unit makes the namespace anew: until the daemon has put them back, or for good if it fails to start, that policy alone keeps the clients' traffic from going back out through the host to the ports the namespace may reach. Behind it, the host's own routes and firewall each keep the clients' traffic from leaving any other way. Tested in the lab with lockdown, multihop and DAITA, through disconnects, daemon and namespace stops, and reboots.
>
> **In the code:** [the namespace's forward policy](templates/exitvpn-netns.service.j2#L48 "§doc exit_vpn.netns-forward"), [Mullvad's firewall and the namespace](templates/exitvpn-netns.service.j2#L65 "§doc exit_vpn.f5").

</details>

<details id="kept-across-reboots">
<summary><strong>Kept across reboots</strong></summary>

> **systemd-networkd is told to leave the role's routing rules alone.**
>
> When it starts, systemd-networkd (Ubuntu's network manager, and many cloud images') deletes every routing rule and route it did not make itself. At boot it starts after the role's routing unit, so the rule that sends the clients into the namespace would be gone, and only the firewall would still hold their traffic back. A drop-in makes networkd keep other programs' rules and routes, the tunnels' and Tailscale's included.
>
> **In the code:** [the drop-in](tasks/configure.yml#L31 "§doc exit_vpn.networkd").

</details>

## Check it yourself

```bash
# The check's verdict: the clients leave through Mullvad, the host does not
sudo exitvpn-check --print

# The daemon's state, inside the namespace
sudo env MULLVAD_RPC_SOCKET_PATH=/run/exitvpn/daemon.sock /opt/mullvad/*/bin/mullvad status

# The rules that send the clients into the namespace, and its table
ip rule show | grep exitvpn
ip route show table exitvpn

# The clients' DNS, never answered by the host itself (IPv4, IPv6)
sudo iptables -S ufw-exit-vpn-input; sudo ip6tables -S ufw-exit-vpn-input
```

From a client connected to the exit node, open [am.i.mullvad.net 🡽](https://am.i.mullvad.net/) : it should say you are connected through Mullvad.

## Running it

### Turning it on

1. Put your account number in your secrets: `ansible-vault edit inventories/<name>/group_vars/all/secrets.yml`, then add `vault_mullvad_account: "<16 digits>"` (see `vault/secrets.yml.example`).
2. On the exit node (`hosts.yml` or `host_vars`), set `exit_vpn` with the exits whose clients should use it, for example `{provider: mullvad, clients_from: [wireguard], location: se}`.
3. Run `ansible-playbook playbook.yml -i inventories/<name> --tags exit_vpn --ask-vault-pass`.

Each exit node logs in once and takes one of the account's five device slots.

### Turning it off

Set `exit_vpn: {}` and run again: the daemon logs out (freeing its slot), and the namespace, routes, firewall block and files are removed. The clients then leave through the host's own uplink again.

## Where it lives in the code

- **Settings you change:** [on or off, and Mullvad's options](defaults/main.yml#L10 "§doc exit_vpn.enable-setting"); [the namespace, the routes, the check, the pin](defaults/main.yml#L41 "§doc exit_vpn.settings"); the account in `vault/secrets.yml.example`.
- **The role:** [what it sets up](tasks/main.yml#L2 "§doc exit_vpn.overview") · [the checks](tasks/validate.yml#L2 "§doc exit_vpn.checks") · [only an exit node's clients](tasks/validate.yml#L95 "§doc exit_vpn.exit-check") · [the routing table](tasks/configure.yml#L6 "§doc exit_vpn.table") · [turning it off](tasks/remove.yml#L2 "§doc exit_vpn.remove")
- **Units and scripts:** [the namespace](templates/exitvpn-netns.service.j2#L2 "§doc exit_vpn.netns") · [the daemon](templates/exitvpn-mullvad.service.j2#L2 "§doc exit_vpn.daemon") · [its settings](templates/exitvpn-mullvad.j2#L6 "§doc exit_vpn.configure") · [the health check](templates/exitvpn-check.j2#L6 "§doc exit_vpn.check")
- **Elsewhere:** [the exit node's own block](../firewall/tasks/exit_forward.yml#L2 "§doc firewall.exit-forward") (firewall role)

## Trade-offs

- **Mullvad sees the clients' traffic** instead of the host's provider: the exit VPN moves the trust, it does not remove it. Mullvad is a paid service and its servers are not open to inspection ([NON_FOSS.md](../../NON_FOSS.md)).
- **No IPv6 for the clients:** the namespace has none, so their IPv6 is refused and their systems fall back to IPv4. Their DNS too: a lookup sent to the host's IPv6 tunnel address is refused at once, and their systems ask its IPv4 address, whose lookups go through Mullvad.
- **No internet while the tunnel is down:** failing closed means a Mullvad outage, an expired account or a full set of device slots cuts the clients off. The health check alerts on it.
- **Slower:** two more hops (three with multihop), and DAITA adds padding traffic.
- **Each release by hand:** the package is pinned, so a new Mullvad release arrives with a change of the pin, not by itself.
- **Not for Tailscale's clients, for now:** a Tailscale device using an exit node sends its DNS lookups to the exit node's own Tailscale daemon, not to port 53, and that daemon answers them through the host's resolver, outside Mullvad's tunnel; Tailscale's firewall also accepts their traffic before UFW's. `clients_from: [tailscale]` is [refused](tasks/validate.yml#L69 "§doc exit_vpn.no-tailscale"). For Tailscale devices, Tailscale sells Mullvad exit nodes of its own ([Mullvad exit nodes 🡽](https://tailscale.com/kb/1258/mullvad-exit-nodes)).
- **Mesh traffic through the exit node:** a client's packets to other WireGuard or tailnet members routed through this host go into the namespace too, where they are refused; reach them directly.

## Going further

- [Mullvad's Linux app 🡽](https://github.com/mullvad/mullvadvpn-app): the daemon's source.
- [Verifying Mullvad's signatures 🡽](https://mullvad.net/en/help/verifying-signatures): the key this role pins.
- [ip-netns(8) 🡽](https://man7.org/linux/man-pages/man8/ip-netns.8.html): network namespaces.
