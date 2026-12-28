# Hosts on more than one network

Most servers have one network interface: everything, from the internet to your SSH session, arrives on it. Some have two or more, for one of two reasons:

- **Redundancy:** two cables to two switches, so a failed port, cable or switch does not take the server offline. The interfaces are joined into one (a *bond*), and the host still looks as if it had a single interface.
- **Several networks:** the host has a separate address on each network. Typical: a public interface for the websites, a backend network shared with the database servers, and a management network for SSH and monitoring. Each one carries different traffic and deserves different trust.

This page explains how the playbook behaves on such a host, what to set, and how to run a Compose project that serves more than one network without connecting them to each other.

## What the playbook does and does not do

The playbook does not set up the host's network interfaces: their addresses, bonds and routes are yours (it adds only virtual interfaces of its own, for the VPNs and the containers' DNS). Distributions manage interfaces with three different tools (netplan, NetworkManager, ifupdown), and a mistake in any of them, applied over SSH, leaves the server unreachable. Set interfaces up when the server is installed, or from the provider's console, and the playbook then works with what exists.

On a host with several interfaces, every network is treated alike unless you say otherwise:

| What | By default | On a host with several networks |
|---|---|---|
| SSH | open on every interface | `firewall_ssh_interfaces` limits it ([below](#ssh-on-the-management-network-only)) |
| A project's `public_ports` | open on every interface | `interfaces:` on the entry opens it there alone ([below](#a-compose-project-on-more-than-one-network)) |
| The WAF (ports 80 and 443) | open on every interface | `bunkerweb_interfaces` limits it; sites for VPN users only open it on their VPNs ([bunkerweb role](../roles/bunkerweb/README.md#sites-for-vpn-users-only)) |
| Reverse-path filtering | strict on every interface | `sysctl_rp_filter_loose_interfaces` loosens it where routes are asymmetric ([below](#asymmetric-routes-and-reverse-path-filtering)) |
| knockd, Suricata | the interface of the default route | `port_knocking_interface`, `suricata_interface` |
| Forwarding between networks | off | not supported ([below](#routing-between-networks)) |
| DNS | every lookup goes to `dns_provider` over TLS | names known only to a LAN's own DNS server do not resolve: use addresses (or `dns_provider: dhcp`, which gives up encrypted lookups) |

## Redundancy: bonding

A bond joins two or more interfaces (eno1 and eno2, say) into one, `bond0`, which carries the host's address. The playbook then sees a single interface, `bond0`, and nothing else needs to change. How the bond uses its members is its *mode*:

| Mode | Needs from the switch | What it gives |
|---|---|---|
| `active-backup` | nothing | one member carries the traffic and the other takes over when it fails. The two can go to different switches, so a switch failure is survived too. The safe choice. |
| `802.3ad` (LACP) | LACP configured on the switch ports, or on a pair of switches that support it together (MLAG) | failover, and the members' bandwidth added up across many connections |
| `balance-alb` | nothing | failover and some load sharing, less predictable than LACP |

Bonding matters on physical servers. On a virtual server (Linode, Hetzner Cloud, a Proxmox or vSphere guest) the virtual interface is already backed by the provider's redundant network, and a bond of two virtual interfaces adds nothing.

### Setting a bond up without losing the server

Changing the interface that carries your SSH session cuts the session if anything is wrong, and nothing on the server can be reached to fix it. Do it from the provider's console (or a physical one), or with a tool that undoes the change by itself unless you confirm it:

- **Ubuntu, and Debian cloud images** (netplan): `sudo netplan try` applies the configuration and puts the old one back after 120 seconds unless you press Enter.
- **Rocky Linux, AlmaLinux and openSUSE Leap** (NetworkManager): use the console.
- **Debian installed from its installer** (ifupdown): use the console.

An `active-backup` bond in each tool, for a host whose address is 203.0.113.10 (replace the interface names, address and gateway with your own; `ip -br link` lists the interfaces):

<details>
<summary>netplan (Ubuntu, Debian cloud images): /etc/netplan/60-bond.yaml</summary>

```yaml
network:
  version: 2
  ethernets:
    eno1: {}
    eno2: {}
  bonds:
    bond0:
      interfaces: [eno1, eno2]
      addresses: [203.0.113.10/24]
      routes:
        - to: default
          via: 203.0.113.1
      parameters:
        mode: active-backup
        primary: eno1
        mii-monitor-interval: 100
```

Remove the members' old address configuration from the other files in /etc/netplan (an interface in a bond has no address of its own), then `sudo netplan try`. No DNS servers are needed here: the [dns role](../roles/dns/README.md) sets them.

</details>

<details>
<summary>NetworkManager (Rocky Linux, AlmaLinux, openSUSE Leap)</summary>

```sh
sudo nmcli connection add type bond con-name bond0 ifname bond0 \
    bond.options "mode=active-backup,miimon=100,primary=eno1" \
    ipv4.method manual ipv4.addresses 203.0.113.10/24 ipv4.gateway 203.0.113.1
sudo nmcli connection add type ethernet con-name bond0-eno1 ifname eno1 port-type bond controller bond0
sudo nmcli connection add type ethernet con-name bond0-eno2 ifname eno2 port-type bond controller bond0
# From the console: take the old connection of eno1 down, then the bond up
sudo nmcli connection down "<old connection of eno1>"
sudo nmcli connection up bond0
```

`nmcli connection show` lists the old connection's name. Delete it once the bond works, or it comes back at the next boot.

</details>

<details>
<summary>ifupdown (Debian from its installer): /etc/network/interfaces</summary>

```
# sudo apt install ifenslave first, while the network still works
auto bond0
iface bond0 inet static
    address 203.0.113.10/24
    gateway 203.0.113.1
    bond-slaves eno1 eno2
    bond-mode active-backup
    bond-miimon 100
    bond-primary eno1
```

Remove the old `iface eno1 ...` block, then `sudo systemctl restart networking` from the console.

</details>

`cat /proc/net/bonding/bond0` shows the mode, which member is active and whether each one has a link. Pull one cable, or `sudo ip link set eno1 down`, to watch the other take over. Then run the playbook again: settings that name an interface (`firewall_ssh_interfaces`, `suricata_interface`, `interfaces:` on a project's ports) must name `bond0` now, not its members.

More on each tool: [netplan bonds 🡽](https://netplan.readthedocs.io/en/stable/netplan-yaml/#properties-for-device-type-bonds), [Red Hat: configuring a network bond 🡽](https://docs.redhat.com/en/documentation/red_hat_enterprise_linux/10/html/configuring_and_managing_networking/configuring-a-network-bond), [Debian wiki: bonding 🡽](https://wiki.debian.org/Bonding).

## SSH on the management network only

When the host has a management network, SSH does not need to be reachable from the internet at all. `firewall_ssh_interfaces` lists the interfaces SSH is open on; on every other one, the public interface included, the SSH port is closed:

```yaml
# group_vars/all/settings.yml (or the host's entry in hosts.yml)
firewall_ssh_interfaces: [eth2]
```

1. Make sure you can reach the host over that network, and set `ansible_host` in hosts.yml to its address there.
2. Set `firewall_ssh_interfaces` and run the playbook.

The run [refuses](../roles/firewall/tasks/main.yml#L440 "§doc firewall.ssh-interfaces") a name the host does not have, and refuses while it connects through an interface not on the list: it would cut itself off. Each listed interface gets its own rate-limited SSH rule, added before the rule for every interface is deleted. The VPN interfaces (tailscale0, wg0, ipsec0) let SSH through whatever the list says, so [Tailscale, WireGuard or strongSwan](remote-access.md) stays a way in.

sshd itself still listens on every address; the firewall decides where it can be reached, as for every other port. If the firewall were ever stopped, SSH would answer on every interface again, still behind its key and TOTP.

`firewall_ssh_interfaces` cannot be combined with `firewall_ssh_public_enabled: false` (SSH only over the VPN) or with port knocking: both decide on their own where SSH is open. [`change-ssh-port.yml`](../change-ssh-port.yml) moves the rule of each listed interface to the new port.

## Asymmetric routes and reverse-path filtering

The kernel drops a packet when the reply to its sender would leave through a different interface than the packet came in on: *strict reverse-path filtering* (`rp_filter`, [set by the base role](../roles/base/templates/sysctl-hardening.conf.j2#L39 "§doc base.sysctl-routing")). It is what stops a packet from the internet that claims to come from your backend network: its reply would go out on the backend interface, not the public one, so it is dropped. Rules that trust a source address (`peer_ports`, `firewall_peer_rules`) are safer for it.

On a host with several networks, it can also drop real traffic. An example:

- eth0 is public and holds the default route;
- eth1 is on the backend network, 10.0.1.0/24;
- a monitoring server at 10.0.9.5, on another backend network behind a router at 10.0.1.254, connects to the host's 10.0.1.5.

The host has no route to 10.0.9.0/24 through eth1, so its reply would leave through the default route on eth0, and the incoming packet is dropped. Nothing is reported to the client (the connection times out); the kernel logs a *martian source* line (`sudo journalctl -k | grep -i martian`).

The fixes, best first:

1. **Add the missing route** to the host's network configuration (10.0.9.0/24 via 10.0.1.254 on eth1). Replies then leave where requests arrive, and strict filtering stays.
2. **Route by source address** (policy routing): replies from 10.0.1.5 always leave through eth1. The network tools above each support it; it is the fix when the remote networks are too many to list.
3. **Loosen the filter on that one interface**:

   ```yaml
   sysctl_rp_filter_loose_interfaces: [eth1]
   ```

   A packet on eth1 then passes if its source is reachable through any interface. The cost is on eth1 alone: a packet arriving there that claims an address of another network is no longer dropped. Every run warns about it. Keep the firewall rules on such a host scoped by interface (`interfaces:`), not by source address alone.

## A Compose project on more than one network

A project's containers never join a network themselves. The host does not route between networks, and the [projects role](../roles/projects/README.md) runs each project as its own unprivileged account, behind the firewall in both directions:

- **inbound**, a project is reached only on the ports listed in its `public_ports` (or `peer_ports`), on the interfaces they name;
- **outbound**, it reaches only the destinations listed in its `egress_ports`, enforced by its account's user ID, whatever network the destination is on.

A project that serves several networks is therefore not a bridge between them: it can only reach what its entry allows. Five rules keep it that way.

### 1. Open each port on the interface that serves it

`interfaces:` on a `public_ports` entry opens the port on those interfaces alone, and the redirect of a port below 1024 happens only there. On a host with several networks, give every entry its interfaces, even the public ones: a port without them is open on every network, including any network added later.

### 2. Bind each published port to its network's address

The Compose file can publish a port on one address instead of all of them: `"10.0.1.5:9000:9000"`. The firewall already decides who reaches it, but the binding is a second barrier. If a firewall rule is wrong, or the firewall is stopped, the port still exists on that network alone.

Two exceptions:

- a port below 1024 is published as its redirect target (`"8443:443"`): leave it on every address, because connections made from the host itself reach it through the loopback. Its `interfaces:` already limit where the redirect happens, and the target port itself is never opened in the firewall;
- a project behind the WAF publishes its upstream on `127.0.0.1` only ([required](../roles/projects/README.md#writing-compose-files-for-a-rootless-host)).

### 3. Name the exact destination of every outbound connection

`dest:` on each `egress_ports` entry should be the one address (or the smallest network) the project needs: `{port: 5432, proto: tcp, dest: 10.0.1.20}` reaches the database and nothing else on the backend network. `dest: any` with a port lets the project reach that port on every network, the backend included; `port: any` lifts the restriction entirely. On a host with several networks, avoid both. Pings follow the same rule: `{proto: icmp, dest: 10.0.1.0/24}` lets a monitoring project ping that one network.

### 4. Split a project when only part of it needs the backend

The outbound rules belong to the project's account, so every container in the project gets them. If the internet-facing web server and the job that writes to the backend database are in one project, a break-in through the web server can reach the database too. Run them as two projects: the one the internet reaches gets no rule towards the backend network.

### 5. Limit who on a network can connect

`interfaces:` admits everyone on that network. When the clients are hosts in this inventory, use `peer_ports` instead: the firewall then admits only their addresses. Other known clients go in `firewall_peer_rules` with their address. A forged source address cannot complete a TCP connection (the reply goes to the real owner), but a single UDP packet needs no reply: strict reverse-path filtering ([above](#asymmetric-routes-and-reverse-path-filtering)) is what drops one that claims a backend address and arrives on another interface.

### An example

A shop on a host with three networks: eth0 public, eth1 backend (10.0.1.0/24, the database at 10.0.1.20) and eth2 management (192.168.50.5):

```yaml
# group_vars/all/settings.yml
firewall_ssh_interfaces: [eth2]

projects:
  - name: shop
    repo: "https://git.example.com/shop.git"
    public_ports:
      - { port: 443, proto: tcp, interfaces: [eth0], comment: "Shop HTTPS" }
      - { port: 9443, proto: tcp, interfaces: [eth2], comment: "Shop admin, management network only" }
    egress_ports:
      - { port: 5432, proto: tcp, dest: 10.0.1.20, comment: "Shop database" }
```

```yaml
# docker-compose.yml in the shop's repository
services:
  shop:
    ports:
      - "8443:443"                    # public 443, redirected on eth0 only
      - "192.168.50.5:9443:9443"      # admin interface, on the management address only
```

What each network sees:

- **internet (eth0):** port 443, nothing else, not even SSH;
- **management (eth2):** SSH and the shop's admin port;
- **backend (eth1):** nothing on this host. The shop connects out to 10.0.1.20:5432, and can reach no other backend machine.

## Routing between networks

A host that forwards traffic from one network to another (a firewall, a gateway, a VPN concentrator for a whole LAN) is not something this playbook builds:

- **It contradicts the host's own protection.** UFW refuses all forwarded traffic, and forwarding is off (on only for Kubernetes nodes, whose pods need it). A router needs both turned around, per pair of networks.
- **Rootless containers cannot own a host interface.** A containerised router would need the root daemon with macvlan or ipvlan networks, which gives up the per-project isolation every Compose host here is built on.
- **One break-in would open every network.** A router that also runs internet-facing applications puts each network behind it one container escape away.

Put routing on its own machine (a firewall distribution, or a minimal host running only nftables), or in a virtual machine of its own with the interfaces passed through, and keep the hosts this playbook provisions as members of each network, as on this page.

## Check it yourself

```sh
ip -br addr                              # each interface and its addresses
ip route                                 # which interface each network is reached through
sudo ufw status verbose                  # "on eth2" marks a rule for one interface
sudo ss -tlnp                            # what listens, and on which address
sysctl net.ipv4.conf.eth1.rp_filter      # 1 strict, 2 loose (the higher of this and "all" applies)
sudo journalctl -k | grep -i martian     # packets reverse-path filtering dropped
```

From a machine on each network, try each port you expect closed as well as the ones you expect open: `nc -vz -w 3 <address> <port>`.
