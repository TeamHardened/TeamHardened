# Role: tailscale

![Layer: access](../../docs/diagrams/layer-access.svg)

## In one sentence

Tailscale puts this server on a private, encrypted network with your laptop and your other servers (a "tailnet"), so admin tools and SSH are reachable at a `100.x` address without opening them to the internet.

**Assumes:** [the firewall](../firewall/README.md). **Builds on:** the [ssh](../ssh/README.md) role, whose key and TOTP still guard SSH over the tailnet unless you turn on [Tailscale SSH](#tailscale-ssh). Off by default (`tailscale_enabled`). To compare it with knockd, WireGuard and Cloudflare Tunnel, see [Choosing a remote-access role](../../docs/remote-access.md).

## Concepts

### A private network that follows you

<details>
<summary>A tailnet: who talks to whom</summary>

Each server and laptop enrolls with the coordination server, the hosted Tailscale or your own Headscale, which hands out WireGuard keys, 100.x addresses and access rules but never sees traffic. This server trusts its tailscale0 interface; on its public interface only UDP 41641 and the services you opened are reachable, and only the tailnet's own names go to Tailscale's resolver, every other name to the DNS provider. Traffic between nodes is WireGuard-encrypted end to end and goes directly when it can, otherwise through a DERP relay on TCP 443, which forwards packets it cannot read. Without Tailscale SSH, logins still go to sshd with key and TOTP.

</details>

![A tailnet: who talks to whom](diagrams/tailnet.svg)

Every enrolled device gets a stable `100.x` address that only other members of the tailnet can reach. Traffic between two members is encrypted with WireGuard, end to end, and goes directly between them when their networks allow it, otherwise through a relay ("DERP") that forwards packets it cannot read. Your laptop at home, in a café or behind a corporate NAT reaches the server the same way, so Prometheus, Grafana or SSH never need a public port.

### The coordination server

A **coordination server** decides who is in the tailnet: it enrolls devices, hands out their keys and addresses, and distributes the access rules (ACLs). It never sees the traffic itself, but whoever controls it controls who can join, so its accounts deserve the strongest login you have. By default it is Tailscale's hosted service (proprietary, see [NON_FOSS.md](../../NON_FOSS.md)); [Headscale 🡽](https://github.com/juanfont/headscale) is a free, self-hosted replacement that the same client speaks to (`tailscale_login_server`).

A site that must keep working while its internet connection is down needs its own: a device that restarts cannot connect while Tailscale's hosted service is out of reach. The [Headscale sample 🡽](https://codefloe.com/TeamHardened/headscale) runs one as a project, with its own relay, the policy kept in the deployment, an alert on every change to who may reach what, and a probe that tries from an ordinary member's device what no member may reach.

### Trusting the interface, not ports

Every packet arriving on `tailscale0` has been decrypted with the key of a member the coordination server admitted. So the firewall trusts the whole interface, and services you bind to all addresses become reachable over the tailnet, and only there. Who among the members may reach what is then set by the tailnet's ACLs, not by this host.

## How this project hardens it

### Security threats addressed

| Threat | Mitigation in the code |
|---|---|
| Admin tools and SSH exposed to the internet | [the tailnet trusted in the firewall](tasks/main.yml#L83 "§doc tailscale.firewall"), the public side closed |
| A host left reachable after Tailscale is turned off | [logged out, its key deleted](tasks/remove.yml#L46 "§doc tailscale.logout") when [turned off](tasks/main.yml#L53 "§doc tailscale.disable") |
| Configuration that says one thing while the host does another | [settings kept in step](tasks/configure.yml#L105 "§doc tailscale.converge") on every run |
| A login path that skips key and TOTP | [Tailscale SSH](#tailscale-ssh) off by default, and a [warning on every run](tasks/main.yml#L164 "§doc tailscale.ssh-warning") while on |
| Direct paths blocked by egress filtering | [the egress rules Tailscale needs](../firewall/tasks/egress.yml#L557 "§doc firewall.egress-tailscale") |
| A tampered Tailscale package | [the signing key checked](tasks/install.yml#L101 "§doc tailscale.key") against [a pinned fingerprint](vars/Debian.yml#L30 "§doc tailscale.fingerprint") |

### Security measures in detail

<details id="tailscale--headscale-mesh-vpn">
<summary><strong>Enrollment with an auth key</strong></summary>

> **The host joins the tailnet once, with `vault_tailscale_authkey`, and keeps its identity afterwards.**
>
> `tailscale up` runs only while the host is not enrolled, so a re-run never re-enrolls it. The auth key is never shown in the output. Use a reusable key for servers you may rebuild; it expires, but an enrolled host keeps working (only re-enrolling needs a valid key). Tags (`tailscale_tags`) and the coordination server (`tailscale_login_server`) are applied here only.
>
> **Configurable:** `tailscale_hostname`, `tailscale_tags`, `tailscale_login_server`. **In the code:** [the enrollment](tasks/configure.yml#L76 "§doc tailscale.enroll").

</details>

<details id="firewall-integration">
<summary><strong>The tailnet trusted in the firewall</strong></summary>

> **Everything in and out on `tailscale0` is allowed, and UDP 41641 on the public interface.**
>
> Inbound on `tailscale0` is traffic from tailnet members; outbound is what this host sends them (with egress filtering, it would otherwise be stopped before it is encrypted). UDP 41641 lets peers build a direct path instead of relaying; WireGuard ignores packets without a valid key. With egress filtering, the firewall role also opens what Tailscale needs outbound: UDP from port 41641 to any address (peers behind NAT answer on other ports), STUN on UDP 3478, TCP 443 for the coordination server and the relays, and the login server's port when it is another one.
>
> **In the code:** [the rules](tasks/main.yml#L83 "§doc tailscale.firewall"), [the egress rules](../firewall/tasks/egress.yml#L557 "§doc firewall.egress-tailscale").

</details>

<details id="settings-kept-in-step">
<summary><strong>Settings kept in step after enrollment</strong></summary>

> **On every run the node's preferences are compared with the configuration and changed with `tailscale set` when they differ.**
>
> That covers Tailscale SSH, subnet routes, the exit node, DNS and the host name. Without it, turning `tailscale_ssh` off would leave Tailscale SSH running on enrolled hosts.
>
> **Configurable:** `tailscale_ssh`, `tailscale_accept_routes`, `tailscale_advertise_exit_node`, `tailscale_accept_dns`. **In the code:** [the comparison](tasks/configure.yml#L105 "§doc tailscale.converge"), [the settings](defaults/main.yml#L13 "§doc tailscale.settings").

</details>

<details id="dns">
<summary><strong>DNS from the tailnet</strong></summary>

> **With a DNS provider (the [dns](../dns/README.md) role's `dns_provider`, Quad9 by default), only the tailnet's own names go to Tailscale.**
>
> Tailscale's resolver, `100.100.100.100`, answers on the server itself and knows the tailnet's names (MagicDNS: `<machine>.<tailnet domain>`). Tailscale would normally take the server's whole DNS over to reach it, sending every lookup to the resolvers set in the tailnet's admin console. With a provider, the provider wins: Tailscale is enrolled with `--accept-dns=false`, and `tailscale-dns-route` tells systemd-resolved to send names under the tailnet's domain, and only those, to `100.100.100.100` on `tailscale0`. Every other name still goes to the provider over TLS. `tailscale0` is created anew whenever `tailscaled` starts, so the route is set again each time (and when systemd-resolved restarts). With MagicDNS off in the tailnet there is nothing to route.
>
> **With `dns_provider: dhcp`, `tailscale_accept_dns` decides.** True (Tailscale's default): `/etc/resolv.conf` points at `100.100.100.100`, which answers tailnet names and forwards everything else to the console's resolvers. Set those global nameservers there, or the server resolves nothing; whoever controls the console decides where this server's lookups go, and lookups fail while `tailscaled` is down. False: the server keeps the network's resolvers, and tailnet names do not resolve.
>
> **Configurable:** `tailscale_accept_dns`, `dns_provider`. **In the code:** [the route](templates/tailscale-dns-route.j2#L4 "§doc tailscale.dns-route"), [its tasks](tasks/dns_route.yml#L2 "§doc tailscale.dns-route-tasks"), [the enrollment flag](tasks/configure.yml#L76 "§doc tailscale.enroll"), [kept in step](tasks/configure.yml#L105 "§doc tailscale.converge").

</details>

<details id="removal">
<summary><strong>Turning it off takes the host out</strong></summary>

> **With `tailscale_enabled: false` the role logs the host out, removes Tailscale and deletes its node key.**
>
> It first refuses to continue if Ansible itself connects over Tailscale (removing it would cut the run off). Then `tailscale logout` expires the node's key on the coordination server, the daemon and package go, and `/var/lib/tailscale` (the node's private key), the repository and its signing key are deleted. The firewall rules are deleted by [rule pruning](../firewall/README.md#rule-pruning) on the same full run. Remove the machine from the admin console yourself.
>
> **In the code:** [the removal](tasks/main.yml#L53 "§doc tailscale.disable"), [the logout](tasks/remove.yml#L46 "§doc tailscale.logout").

</details>

<details id="repository-signing-key-verification">
<summary><strong>Repository signing key verification</strong></summary>

> **The play stops before installing Tailscale if the downloaded signing key does not match the pinned fingerprint.**
>
> Whoever could swap the key during download could push packages that install as root. The role checks the key's fingerprint, `2596 A99E AAB3 3821 893C 0A79 458C A832 957F 5868` (Tailscale does not publish it; [request 🡽](https://github.com/tailscale/tailscale/issues/13284)), then installs it and adds the repository; on RHEL the repository is written by the role, not downloaded. If the key is rotated, the play stops with `SECURITY CHECK FAILED`: confirm the new fingerprint with Tailscale, never from the error.
>
> **In the code:** [the check](tasks/install.yml#L101 "§doc tailscale.key"), [the pin](vars/Debian.yml#L30 "§doc tailscale.fingerprint").

</details>

## On your runtime

Tailscale works the same with Podman, Docker or Kubernetes. A service published on all addresses becomes reachable over the tailnet, and the WAF's admin UI listens there (and on WireGuard) only with `bunkerweb_ui_remote_access`.

## Check it yourself

1. **The host is in the tailnet:**

   ```bash
   tailscale status
   tailscale ip -4
   ```

   Its peers with their `100.x` addresses, and its own.

2. **The path to a peer is direct** (from the server):

   ```bash
   tailscale ping --c 5 --until-direct <peer>
   ```

   `pong from <peer> ... via <address>:41641`. `via DERP` means relayed: allowed, but slower.

3. **The firewall rules:**

   ```bash
   sudo ufw show added | grep -i tailscale
   ```

   `allow in on tailscale0`, `allow out on tailscale0`, `allow 41641/udp`, and with egress filtering the outbound rules.

4. **Where DNS goes:**

   ```bash
   resolvectl status tailscale0
   ```

   With a DNS provider: `DNS Servers: 100.100.100.100` and `DNS Domain: ~<tailnet domain>` (only those names), while `resolvectl query <machine>.<tailnet domain>` answers with `link: tailscale0`. With `dns_provider: dhcp` and `tailscale_accept_dns`, `grep nameserver /etc/resolv.conf` shows `100.100.100.100`.

## Running it

### Enabling

1. Set [`tailscale_enabled: true`](../common/defaults/main/access.yml#L7 "§doc tailscale.enable-setting"), and `tailscale_login_server` if you use Headscale.
2. Create an auth key (Tailscale: [admin console → Keys 🡽](https://login.tailscale.com/admin/settings/keys); Headscale: `headscale preauthkeys create --user <user> --reusable`) and add it to `secrets.yml` as `vault_tailscale_authkey`. A **reusable** key suits servers you may rebuild; a one-time key cannot enroll a second device if it leaks.
3. Run the playbook with `--tags tailscale`.

### Tailscale SSH

> 🚨 **Off by default (`tailscale_ssh: false`).** With it on, a 🚨 DANGER warning prints on every run.

Tailscale SSH is a second SSH server inside `tailscaled` that answers on port 22 of the tailnet address. It does not add to the hardened `sshd`; it replaces it for those connections:

| | Hardened `sshd` | Tailscale SSH |
|---|---|---|
| Who may log in | `admin_users` with a key | whoever the tailnet ACL `"ssh"` rules admit |
| Authentication | SSH key and TOTP | your Tailscale login and an enrolled device |
| Brute-force protection | fail2ban, UFW's rate limit | none on the host |
| Login records here | `auth.log`, auditd | `tailscaled`'s journal only |

Anyone who takes over an SSO account or an enrolled laptop that the ACL covers gets a shell without the TOTP code. Turn it on only when your identity provider enforces strong MFA (ideally security keys), the ACL `"ssh"` rules are narrow and use `"action": "check"`, and you rely on Tailscale's audit log or session recording:

```json
"ssh": [
  { "action": "check", "src": ["group:server-admins"], "dst": ["tag:server"], "users": ["autogroup:nonroot"] }
]
```

Without an `"ssh"` rule nobody can log in this way; `sshd` keeps working. Tailscale SSH always takes port 22 on the tailnet address, whatever `ssh_port` is: if `ssh_port` is 22, `sshd` is then reachable on the public address only. Setting `tailscale_ssh: false` switches it off on the next run.

### Changing settings after enrollment

Tags and the coordination server are applied at enrollment only. Change tags on the machine's page in the admin console (or re-enroll with `sudo tailscale up --force-reauth ...` and a fresh key). To move between Tailscale and Headscale, run `sudo tailscale logout` on the host, set `tailscale_login_server`, and run the playbook.

### Exit node and subnet routes

[`tailscale_advertise_exit_node`](../common/defaults/main/access.yml#L313 "§doc tailscale.exit-setting") lets other members send their internet traffic through this server (approve it in the admin console; mind the bandwidth). The base role turns [packet forwarding](../base/tasks/forwarding.yml#L2 "§doc base.forwarding") on for it, which an exit node needs to pass that traffic on; every other host keeps it off. `tailscale_accept_routes` lets this server use subnet routes other members advertise.

### Package updates

Tailscale's packages come from its own repository, kept current by the base role's [vendor package updates](../base/README.md#vendor-package-updates). During an upgrade `tailscaled` restarts and tailnet connections drop for a few seconds.

## Where it lives in the code

- **Settings you change:** [on or off, tags, login server](../common/defaults/main/access.yml#L7 "§doc tailscale.enable-setting"); [the exit node](../common/defaults/main/access.yml#L313 "§doc tailscale.exit-setting") (shared: the base role reads it too); [routes, DNS, Tailscale SSH](defaults/main.yml#L13 "§doc tailscale.settings"); `vault_tailscale_authkey` (`secrets.yml`).
- **The role:** [what it sets up](tasks/main.yml#L2 "§doc tailscale.overview") · [the key check](tasks/install.yml#L101 "§doc tailscale.key") · [the pin](vars/Debian.yml#L30 "§doc tailscale.fingerprint") · [enrollment](tasks/configure.yml#L76 "§doc tailscale.enroll") · [settings kept in step](tasks/configure.yml#L105 "§doc tailscale.converge") · [the firewall rules](tasks/main.yml#L83 "§doc tailscale.firewall") · [the Tailscale SSH warning](tasks/main.yml#L164 "§doc tailscale.ssh-warning") · [turning it off](tasks/main.yml#L53 "§doc tailscale.disable") · [the logout](tasks/remove.yml#L46 "§doc tailscale.logout")
- **Firewall:** [the egress rules](../firewall/tasks/egress.yml#L557 "§doc firewall.egress-tailscale")
- **Tests:** [tests/kernel/tailscale-dns.yml](../../tests/kernel/README.md#tailscale-beside-a-dns-provider) enrolls real VMs with Headscale and checks where names go with a DNS provider; the [tailscale scenario](../../molecule/README.md#moleculetailscale--a-headscale-tailnet-firewall--tailscale-roles) enrolls two nodes with a Headscale server through egress filtering and checks direct paths, DNS, tunnel-only reachability and removal.

## Trade-offs

- **The coordination server decides who joins.** Protect its admin accounts; with Tailscale's hosted service that is a third party ([NON_FOSS.md](../../NON_FOSS.md)), with Headscale it is your server.
- **Every member reaches every service on `tailscale0`** unless the tailnet's ACLs say otherwise; write ACLs before adding devices you trust less. On a tailnet for people (phones and laptops reaching the pages you publish to them), keep the servers' own links on WireGuard, whose peers are the hosts you list and nobody else: a peer host is reached at its WireGuard address where both have one, before its Tailscale address (`peer_ports`).
- **The DNS provider wins over the tailnet:** the DNS servers set in the tailnet's admin console are never used while `dns_provider` manages DNS; only the tailnet's names go to Tailscale. With `dns_provider: dhcp`, DNS follows the tailnet by default (`tailscale_accept_dns`).
- **Tailscale SSH** trades the TOTP check for SSO convenience ([above](#tailscale-ssh)).
- **Removing a machine from the admin console** is left to you; the role only logs it out.

## Going further

- [Tailscale documentation 🡽](https://tailscale.com/kb): ACLs, MagicDNS, exit nodes and Tailscale SSH.
- [Headscale 🡽](https://github.com/juanfont/headscale): the self-hosted coordination server.
- [docs/remote-access.md](../../docs/remote-access.md): Tailscale compared with knockd, WireGuard and Cloudflare Tunnel.
