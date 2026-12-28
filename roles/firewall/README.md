# Role: firewall

![Layer: network edge](../../docs/diagrams/layer-network-edge.svg)

## In one sentence

A firewall decides which network connections may reach the server at all; this role closes every port except the ones you deliberately open, rate-limits SSH, and keeps the open list in step with your configuration.

**Assumes:** [attack surfaces](../../README.md#attack-surfaces) and [defence in depth](../../README.md#defence-in-depth). **Builds on:** nothing; it runs fourth, right after [ssh](../ssh/README.md), so the server is closed before any other service is installed. The firewall used is [UFW 🡽](https://help.ubuntu.com/community/UFW) (Uncomplicated Firewall).

## Concepts

### Default deny

A firewall can start from "allow everything, block the bad" or from "block everything, allow the good". The first needs a complete list of every bad thing, which nobody has. The second needs a list of what you meant to offer, which you have. This role takes the second: every incoming connection is refused unless a rule allows it, so a program that starts listening on a port by mistake is still unreachable.

### Three paths through the server

<details>
<summary>Three paths through the firewall</summary>

Traffic between the internet and the server takes one of three paths, each checked by a different part of the firewall. INPUT, traffic to the server itself: denied unless a rule allows it, with SSH rate-limited; it reaches services on the server such as sshd, the WAF and the published ports of Podman projects. OUTPUT, traffic from the server: allowed, or with egress filtering only to the places listed; it comes from programs on the server such as updates, alerts and backups, and from anything that has been compromised. FORWARD, traffic through the server: routed traffic is denied, and a port published by Docker needs a route rule, because Docker rewrites the address to the container before the firewall sees it. Kubernetes hostPorts are the exception: the cluster's own rules forward them before UFW is consulted.

</details>

![Three paths through the firewall](diagrams/paths.svg)

Each path has its own rules. With egress filtering, OUTPUT allows only the destinations each enabled feature needs; FORWARD opens only where a container runtime needs it (see [On your runtime](#on-your-runtime)).

### Rate limiting

SSH has to stay open, so it gets a rate limit instead of a wall: an address that opens 6 or more connections in 30 seconds is refused until it slows down. Password-guessing tools need thousands of attempts; a person needs one. The rate limit lives in the kernel, so it keeps working even if fail2ban stops.

### Egress filtering

A compromised server usually calls out: to fetch more tools, to report to its operator, to send data away. With `firewall_egress_enabled`, outgoing connections are refused too, except those each enabled feature needs (DNS, time, package updates, the mail relay, webhooks, …). Firewall rules name addresses, not host names, so a few destinations take care: the mail relay's rule follows the address ranges its provider publishes, or its DNS answers.

### The provider's metadata service

Every cloud answers one address from inside a server, `http://169.254.169.254/`: the *metadata service*, which tells the server its name, its network and the user data it was created with, and on some clouds hands out keys to the account that owns it. It asks for no password, because only the server can reach it. A web application on the server can too. When an attacker finds one that fetches an address they choose (*server-side request forgery*, SSRF), this is the first address they try.

So containers never reach it, even when they may call out to anywhere: [each project account's rules](templates/ufw-owner-rules.j2#L151 "§doc firewall.metadata") refuse it, and so do the [root Docker daemon's](../docker/templates/ufw-docker-after.rules.j2#L48 "§doc docker.metadata"). Root still reaches it, for cloud-init. A project that needs it names the address in its `egress_ports`; the [list of addresses](../common/defaults/main/firewall.yml#L111 "§doc firewall.metadata-setting") is a setting.

### Rules that follow the configuration

Every rule this playbook creates is marked `[managed]` in its comment. At the end of each full run, a managed rule that nothing asked for any more is deleted. A port removed from the configuration is then closed on the server too, instead of staying open where an attacker's scan finds it and your review does not.

## How this project hardens it

### Security threats addressed

| Threat | Mitigation in the code |
|---|---|
| A service exposed by mistake | [default deny inbound and routed](tasks/main.yml#L319 "§doc firewall.defaults") |
| SSH brute force | [SSH rate limit](tasks/main.yml#L516 "§doc firewall.ssh-limit"), before fail2ban |
| sshd reachable by every scanner on the internet (and its next vulnerability with it) | [SSH only over the VPN](tasks/main.yml#L367 "§doc firewall.ssh-vpn-only"), optional, with checks against locking yourself out |
| SSH answering on networks it does not serve (the public interface of a host with a management network) | [SSH on chosen interfaces](tasks/main.yml#L440 "§doc firewall.ssh-interfaces"), optional, with the same check against locking yourself out |
| A project taking over the SSH port (and its rate limit, or every admin's connection) | [refused](tasks/main.yml#L129 "§doc firewall.ssh-port-projects"): no project's public or peer port, or low-port redirect target, may be `ssh_port` |
| A port left open after its service went | [rule pruning](tasks/prune.yml#L2 "§doc firewall.prune") |
| A peer-only service reachable from the internet | [peer rules](tasks/cross_host_rules.yml#L2 "§doc firewall.cross-host-gen") name each peer's address |
| A port that must never open | [explicit DENY rules](tasks/main.yml#L789 "§doc firewall.blocked") |
| A compromised server calling out | [egress filtering](tasks/egress.yml#L49 "§doc firewall.egress"), with [rules per enabled feature](tasks/egress.yml#L150 "§doc firewall.egress-auto") |
| A web application tricked into reading the provider's metadata service (SSRF) | [refused to every project account](templates/ufw-owner-rules.j2#L151 "§doc firewall.metadata") and [container](../docker/templates/ufw-docker-after.rules.j2#L48 "§doc docker.metadata"), whatever else they may reach |
| A mail relay rule open to the whole internet | [the provider's published ranges](filter_plugins/smtp_egress.py#L2 "§doc firewall.smtp-ranges"), or [its DNS answers, refreshed daily](tasks/smtp_resolved.yml#L2 "§doc firewall.smtp-resolved") |
| A second firewall manager undoing UFW's rules | [firewalld masked](tasks/main.yml#L872 "§doc firewall.firewalld") |
| UFW undoing the kernel's network hardening (its own settings turn SYN cookies off) | [kernel settings left to the base role](tasks/main.yml#L223 "§doc firewall.sysctl") |
| Scans going unnoticed | [logging at low](tasks/main.yml#L949 "§doc firewall.logging") feeds CrowdSec's scan detection |

### Security measures in detail

The measures are applied in the order listed. Expand each to read what it does and what threat it mitigates.

<details id="default-deny-inbound-policy">
<summary><strong>Default-deny inbound policy</strong></summary>

> **Blocks all incoming connections unless a rule explicitly allows them.**
>
> A default-allow firewall requires you to enumerate every bad thing to block — an impossible task. A default-deny firewall requires you to enumerate every good thing to allow — a finite and auditable list. UFW is configured with `default deny incoming` before any rules are added. Any service not explicitly opened is unreachable from the network, regardless of what it binds to on the host.
>
> [Read more 🡽](https://ubuntu.com/server/docs/security-firewall)

</details>

<details id="ssh-rate-limiting">
<summary><strong>SSH rate limiting</strong></summary>

> **UFW drops connections above a threshold rate before fail2ban fires, slowing brute-force attempts.**
>
> `ufw limit <port>/tcp` refuses new connections from a source address that has opened 6 or more in the last 30 seconds. This is applied to the SSH port before any application-layer rate limiting (fail2ban). It is a kernel-level defense that requires no daemon and survives a fail2ban crash. It also reduces the log noise that fail2ban must process during large-scale connection floods.
>
> UFW stops at the first rule that matches, so the limit works only if no `ALLOW` for the same port comes before it. On RHEL, EPEL's `ufw` package adds `allow SSH` (and `allow mDNS`) by default, so the role [deletes those rules](tasks/main.yml#L584 "§doc firewall.epel-defaults").
>
> [Read more 🡽](https://ubuntu.com/server/docs/security-firewall)

</details>

<details id="ssh-only-over-the-vpn">
<summary><strong>SSH only over the VPN (optional)</strong></summary>

> **With `firewall_ssh_public_enabled: false`, no public SSH port: admins reach sshd only through a VPN (Tailscale, WireGuard or strongSwan) or a Tor onion service.**
>
> A rate limit, keys and TOTP make guessing a login hopeless, but sshd still answers everyone, so a flaw in sshd itself (CVE-2024-6387, "regreSSHion", let unauthenticated attackers run code as root) is exposed to every scanner on the internet. Behind a VPN, a packet must first be authenticated by the VPN's own keys before it reaches sshd, and the public port simply does not answer. The VPN interfaces are already trusted by the [tailscale](../tailscale/README.md), [wireguard](../wireguard/README.md) and [strongswan](../strongswan/README.md) roles, and the [tor](../tor/README.md) role's onion service reaches sshd over the loopback interface, so closing the public rule is all this takes.
>
> Closing the only way in is the classic lockout, so the role [checks three things first](tasks/main.yml#L367 "§doc firewall.ssh-vpn-only"): a VPN or the onion service is configured, port knocking is off, and this run's own SSH session arrived over one of them. That makes it a two-step change: bring the VPN up and connect through it (`ansible_host` set to the host's VPN address, or its onion address, in `hosts.yml`; with [WireGuard](../wireguard/README.md#ssh-only-over-the-tunnel) or [strongSwan](../strongswan/README.md#ssh-only-over-the-vpn), keep the outside address in its own setting first), then close public SSH. If the VPN ever fails, your provider's web console is the way back in: know where it is before you need it.
>
> **Configurable:** [`firewall_ssh_public_enabled`](../common/defaults/main/firewall.yml#L26 "§doc firewall.ssh-public-setting"). `change-ssh-port.yml` then moves only sshd: the VPN interfaces let any port through.

</details>

<details id="ssh-on-chosen-interfaces">
<summary><strong>SSH on chosen interfaces (optional)</strong></summary>

> **With `firewall_ssh_interfaces`, SSH is open only on the interfaces listed, such as a management network.**
>
> On a host with more than one network, the rule for every interface also opens SSH on the public one. Listing the management interface replaces it with one rate-limited rule per listed interface, and the SSH port stops answering everywhere else. The role [refuses](tasks/main.yml#L440 "§doc firewall.ssh-interfaces") a name the host does not have, and a run that connects through an interface not on the list. The VPN interfaces let SSH through regardless. How it fits with the rest of a host on several networks: [Hosts on more than one network](../../docs/multiple-networks.md#ssh-on-the-management-network-only).
>
> **Configurable:** [`firewall_ssh_interfaces`](../common/defaults/main/firewall.yml#L42 "§doc firewall.ssh-interfaces-setting"). `change-ssh-port.yml` moves each listed interface's rule.

</details>

<details id="public-port-allowlist">
<summary><strong>Public port allowlist</strong></summary>

> **Only ports listed in public_ports are opened to the internet — everything else stays closed regardless of what applications bind to.**
>
> Docker and other services can bind to `0.0.0.0` and accidentally become internet-accessible if the firewall doesn't have explicit rules. This playbook derives UFW allow rules from the `public_ports` list in `projects[]` — the firewall configuration is the single source of truth for internet exposure, not the application's bind address. A service that binds to a public port not in this list stays unreachable.
>
> **Configurable:** [`firewall_public_ports_enabled`](defaults/main.yml#L32 "§doc firewall.settings") — turning it off opens nothing new; it only withholds the ports you meant to open. **In the code:** [the task](tasks/main.yml#L624 "§doc firewall.allowed-ports").

</details>

<details id="peer-to-peer-port-restriction">
<summary><strong>Peer-to-peer port restriction</strong></summary>

> **Internal service ports are reachable only from explicitly listed peer IP addresses.**
>
> Some inter-service ports (replication, cluster communication, admin APIs) should be accessible from sibling servers but not from the open internet. The `peer_ports` field in `projects[]` generates UFW rules that allow a given port from specific source IPs only. A database replication port open to a known peer is a very different risk profile from the same port open to `0.0.0.0`.
>
> **Configurable:** [`firewall_peer_rules_enabled`](defaults/main.yml#L32 "§doc firewall.settings") — turning it off removes the access granted to peers; nothing becomes more exposed. **In the code:** [the task](tasks/main.yml#L745 "§doc firewall.cross-host").

</details>

<details id="explicit-port-blocking">
<summary><strong>Explicit port blocking</strong></summary>

> **Ports in firewall_blocked_ports stay closed, for host services and for container ports alike.**
>
> For services on the host, a port in `firewall_blocked_ports` gets an explicit `DENY` rule (INPUT), so it stays closed even if something later adds an `ALLOW` for it, and `ufw status` shows the intent. Container ports are different: Docker rewrites a published port to the container before filtering, so it crosses `FORWARD`, never `INPUT`, and an INPUT `DENY` cannot touch it. There the list works by omission: add no route rule for a blocked host port, and the docker role's UFW-owned `DOCKER-USER` chain drops every published port without one (see [Container traffic and UFW](../docker/README.md#container-traffic-and-ufw), including the caveat for two host ports that share a container port).
>
> **Configurable:** [`firewall_blocked_ports_enabled`](defaults/main.yml#L32 "§doc firewall.settings") — turning it off removes the explicit DENY for host services; a blocked container port still gets no route rule. **In the code:** [the task](tasks/main.yml#L789 "§doc firewall.blocked").

</details>

<details id="egress-filtering">
<summary><strong>Egress filtering</strong></summary>

> **Changes outbound default to deny-all and allows only allowlisted destinations, containing the blast radius of a compromised host.**
>
> With default-allow outbound, a compromised host can immediately call back to an attacker's command-and-control server, exfiltrate data to any destination, or scan the internal network. With `firewall_egress_enabled: true`, the playbook generates explicit allow rules for known-good destinations (DNS resolvers, NTP servers, package repositories, SMTP relay, and any enabled service's endpoints). A compromised host cannot initiate arbitrary outbound connections.

</details>

<details id="container-egress-restriction">
<summary><strong>Container egress restriction</strong></summary>

> **Limits what external destinations containers can reach.**
>
> On Compose hosts every project account has its own outbound rules, on either engine, always on, whatever `firewall_egress_enabled` says (see the [projects role](../projects/README.md#firewall)). On a root Docker daemon (`container_platform: docker_root`, the monitoring server) it works as follows. Its containers run with outbound network access by default, and their traffic crosses `FORWARD`, so UFW's outbound policy (OUTPUT) does not apply to them. With `firewall_egress_enabled: true`, the `process: docker_user` entries form an allow-list in the docker role's block in `/etc/ufw/after.rules`: new container connections to anything else are logged and dropped, and UFW restores the list at every boot. A web application container that only needs to reach an SMTP relay should not be able to connect to arbitrary internet addresses. Details: [Container egress](../docker/README.md#container-egress-mode-a--mode-b).

</details>

<details id="container-dns">
<summary><strong>Containers' DNS only to the host's resolver</strong></summary>

> **Keeps containers' lookups encrypted, whatever the image does.**
>
> With a `dns_provider`, every container asks the host's resolver, which sends the lookups on over TLS ([dns role](../dns/README.md#on-your-runtime)). The firewall makes that the only way: a container asking any other DNS server, an image's own or the provider's in plain text, gets no answer, and the refusal is logged and alerted, always, whatever `firewall_egress_enabled` says. A project account may send DNS only to the host, over loopback. Root Docker's containers and Kubernetes pods arrive on container interfaces ([`dns_container_interfaces`](../common/defaults/main/dns.yml#L58 "§doc dns.container-settings")): a block in `before.rules` accepts their DNS to the host's address, and an nftables table of its own, `container_dns_guard`, refuses DNS they would forward anywhere else. Its own table because Docker and the Kubernetes network plugins accept container traffic in their own rules before UFW's; this one runs first ([the guard](templates/container-dns-guard.nft.j2#L4 "§doc firewall.container-dns-guard")).
>
> **In the code:** [the tasks](tasks/container_dns.yml#L2 "§doc firewall.container-dns"), [the per-account rule](templates/ufw-owner-rules.j2#L143 "§doc firewall.container-dns-accounts").

</details>

<details id="ufw-logging-enabled">
<summary><strong>UFW logging enabled</strong></summary>

> **Records blocked packets to the kernel log so port-scan detection can analyze them.**
>
> UFW logging writes a `[UFW BLOCK]` line to the kernel log for dropped packets (rate-limited to about 3 per minute at `low`). By itself this is just visibility. With the crowdsec role, its `crowdsecurity/iptables` collection reads these lines from `/var/log/kern.log` and bans scanners. Logging is set to "low" (only blocked traffic, not allowed traffic) to avoid filling disks during normal operation.
>
> **Configurable:** [`firewall_logging_enabled`](defaults/main.yml#L32 "§doc firewall.settings") — turning it off changes nothing that is allowed or blocked, but removes the log lines CrowdSec and incident response read. **In the code:** [the task](tasks/main.yml#L949 "§doc firewall.logging").
>
> [Read more 🡽](https://ubuntu.com/server/docs/security-firewall)

</details>

## On your runtime

How a container's published port meets the firewall depends on the runtime:

<details>
<summary><strong>Compose hosts</strong> (Podman or Docker, rootless) — an ordinary socket on the INPUT path</summary>

A rootless project publishes a port as an ordinary socket of its own account, so it meets the firewall on the INPUT path like any service on the server: it is reachable only if the project lists it in `public_ports` or `peer_ports`. A public port below 1024 (80, 443) is redirected to port + 8000, because unprivileged accounts cannot listen below 1024. A public port with `interfaces` is opened, and redirected, on those interfaces only (a VPN or a LAN). Outgoing connections are limited per project account, always; `egress_dns: false` takes DNS away too. These rules live in UFW's `before.rules`, written through [the per-account rules task](tasks/owner_rules.yml#L2 "§doc firewall.owner-rules"); the [projects role](../projects/README.md#firewall) explains them.

</details>

<details>
<summary><strong>A root Docker daemon</strong> (<code>container_platform: docker_root</code>) — rewritten before the firewall sees it; opened by route rules</summary>

Docker rewrites a published port's destination to the container's address before the firewall looks, so the traffic crosses the FORWARD path and INPUT rules never see it. The docker role therefore makes UFW the owner of Docker's `DOCKER-USER` chain, and a published port opens only with a route rule you add; a port in `firewall_blocked_ports` simply gets none. With egress filtering, containers may reach only the `process: docker_user` destinations. Details: [Container traffic and UFW](../docker/README.md#container-traffic-and-ufw).

</details>

<details>
<summary><strong>Kubernetes</strong> — hostPorts bypass UFW</summary>

The cluster's own rules (kube-proxy, the network plugin) forward hostPort and NodePort traffic before UFW's chains are consulted, so UFW protects only the node's own services. Keep pods with hostPorts off nodes that should stay closed, and limit traffic between pods with NetworkPolicies, as the [bunkerweb role](../bunkerweb/README.md#kubernetes) does. The firewall still opens the ports the nodes need between each other.

</details>

## Check it yourself

These commands only read; they are safe on a production server.

1. **The policy and the logging:**

   ```bash
   sudo ufw status verbose | head -4
   ```

   Expect `Status: active`, `Logging: on (low)` and `Default: deny (incoming), allow (outgoing), deny (routed)`. With egress filtering, the middle one reads `deny (outgoing)`.

2. **SSH is rate-limited, and owned by one rule:**

   ```bash
   sudo ufw status | grep -E '^(22|<your ssh_port>)/tcp'
   ```

   Expect `LIMIT` lines (IPv4 and IPv6) and no `ALLOW` line for that port, such as the `22/tcp (SSH)` that EPEL's package adds on RHEL.

3. **Every rule the playbook made is marked:**

   ```bash
   sudo ufw status | grep -c '\[managed\]'
   ```

   A count of the rules your configuration asks for. A rule without the marker was added by hand, by fail2ban or knockd, and pruning never touches it.

4. **A closed port is silent.** From another machine, try a port nothing is allowed on:

   ```bash
   nc -zv -w 5 your-server.example.com 9999
   ```

   Expect a timeout, not "connection refused": the firewall drops the packet without answering, so a scanner learns nothing.

5. **What was blocked:**

   ```bash
   sudo journalctl -k -g 'UFW BLOCK' -n 5
   ```

   Recent dropped connections, with source address and port; at `low`, about three per minute are logged.

## Running it

### Opening a port

Add it to [`firewall_public_ports`](../common/defaults/main/firewall.yml#L7 "§doc firewall.allowed-ports-setting") for a service of the server itself, or to a project's `public_ports` or `peer_ports` in `projects`. A port only peers should reach goes in `peer_ports`, or in [firewall_peer_rules](defaults/main.yml#L10 "§doc firewall.cross-host-setting") for a source outside the inventory. Do not list the SSH port: it has its own rate-limited rule, and an `ALLOW` for it would replace the limit.

A service that takes a whole span of ports gets a range, `"low:high"` with `proto` `tcp` or `udp` (UFW opens a range for one protocol only), in any of these lists and in [`firewall_egress_allowlist`](../common/defaults/main/firewall.yml#L58 "§doc firewall.egress-settings"). A phone system (Asterisk) is the usual case: it sends each call's audio (RTP) on a UDP port of its own, taken from the range in its `rtp.conf`, so list that same range and keep it as small as the calls you expect need. Every list is checked before any rule changes ([the check](tasks/main.yml#L75 "§doc firewall.port-lists-check")): a reversed or malformed range stops the run, and so does a range that contains the SSH port.

### Turning on egress filtering

Leave `firewall_egress_enabled` off until you know what the server must reach. Then turn it on, run the playbook, and watch the blocked-connection log (`/var/log/ufw-egress-block.log`, set up by the [logging role](../logging/README.md)) for a while: anything legitimate that shows up there needs an entry in [`firewall_egress_allowlist`](../common/defaults/main/firewall.yml#L58 "§doc firewall.egress-settings").

### Rule pruning

Pruning runs only at the end of a **full** run (no `--tags` or `--skip-tags`), because on a partial run the roles that did not run recorded nothing and their rules would look stale. `--check --diff` lists what it would delete. Rules without the `[managed]` marker are never deleted, and the SSH rate-limit rule deliberately carries none.

### On an exit node

An exit node ([WireGuard's](../wireguard/README.md#an-exit-node), `wireguard_exit_node`, or [strongSwan's](../strongswan/README.md#an-exit-node), `strongswan_exit_node`) passes its tunnel clients' traffic on to the internet. UFW forwards nothing by default; [a block](tasks/exit_forward.yml#L2 "§doc firewall.exit-forward") at the head of its forward rules lets the clients out through the uplink and refuses them every destination in [`exit_node_blocked_networks`](../common/defaults/main/access.yml#L131 "§doc firewall.exit-blocked-setting"): private ranges, link-local addresses (the cloud's metadata service, which hands out the host's credentials) and multicast, so the exit is not a way into the provider's network. Nor does it forward from one client to another. Egress filtering limits what the host itself sends, not what it forwards. `sudo iptables -v -n -L ufw-exit-forward` lists the rules and what each matched.

### On the jump host

With a jump host (`ssh_jump_host`, [the ssh role](../ssh/README.md#one-code-for-every-host-a-jump-host)), every other host lets the jump host's address in on the key alone. So on the jump host, only root and the admins may connect to those hosts' SSH ports, and everything else there is refused: a service, a project, any other account ([the block](tasks/jump_egress.yml#L2 "§doc firewall.jump-egress")). An admin's `ssh -J` connection is made by their own sshd process, which runs as them, so it passes. The block also lets admins through where egress filtering would not. Each host's address is its `ansible_host`, resolved on the jump host when it is a name; a name that does not resolve there is reported, and its port is limited from the first run where it does. `sudo iptables -S ufw-jump-output` on the jump host lists the rules.

### Bootstrap safety

This role is tagged `bootstrap` and runs fourth, after `base`, `users` and `ssh`. The SSH rate-limit rule is added before UFW is enabled, so the run that turns the firewall on cannot cut Ansible's own connection.

The kernel modules UFW's rules need are made sure of by the base role, which runs first ([The firewall's kernel modules](../base/README.md#the-firewalls-kernel-modules)): a Rocky or AlmaLinux 10 cloud image leaves them out. The firewall role [checks again](tasks/kernel_modules.yml#L2 "§doc firewall.kernel-modules") before enabling UFW, and stops the run rather than leave the host half firewalled. It also has systemd [load them at boot, before UFW](tasks/kernel_modules.yml#L44 "§doc firewall.boot-modules") ([which](../common/defaults/main/firewall.yml#L150 "§doc firewall.boot-modules-list")): when UFW is the first to use them, the kernel loads them in the middle of its restore, which can fail and leave the host dropping every packet, SSH included.

## Where it lives in the code

- **Settings you change:** [public ports](../common/defaults/main/firewall.yml#L7 "§doc firewall.allowed-ports-setting"), [egress filtering](../common/defaults/main/firewall.yml#L58 "§doc firewall.egress-settings") and [pruning](../common/defaults/main/firewall.yml#L130 "§doc firewall.prune-setting") (shared, `roles/common`); [manual peer rules](defaults/main.yml#L10 "§doc firewall.cross-host-setting"), [the escape hatches and blocked ports](defaults/main.yml#L32 "§doc firewall.settings") (`defaults/main.yml`); each project's `public_ports`, `peer_ports` and `egress_ports` in `projects`.
- **The tasks**, `tasks/main.yml`: [UFW installed](tasks/main.yml#L177 "§doc firewall.install") · [kernel settings left to the base role](tasks/main.yml#L223 "§doc firewall.sysctl") · [the kernel modules checked](tasks/kernel_modules.yml#L2 "§doc firewall.kernel-modules") ([which](../common/defaults/main/firewall.yml#L141 "§doc firewall.kernel-modules-list")) · [loaded at boot](tasks/kernel_modules.yml#L44 "§doc firewall.boot-modules") · [a clean baseline on the first run](tasks/main.yml#L275 "§doc firewall.reset") · [default policies](tasks/main.yml#L319 "§doc firewall.defaults") · [SSH on chosen interfaces](tasks/main.yml#L440 "§doc firewall.ssh-interfaces") · [SSH rate limit](tasks/main.yml#L516 "§doc firewall.ssh-limit") · [public ports](tasks/main.yml#L624 "§doc firewall.allowed-ports") · [projects' public ports](tasks/main.yml#L702 "§doc firewall.public-ports") · [peer rules](tasks/main.yml#L745 "§doc firewall.cross-host") · [explicit DENY](tasks/main.yml#L789 "§doc firewall.blocked") · [UFW enabled](tasks/main.yml#L839 "§doc firewall.enable") · [firewalld masked](tasks/main.yml#L872 "§doc firewall.firewalld") · [logging](tasks/main.yml#L949 "§doc firewall.logging")
- **Peers**, [tasks/cross_host_rules.yml](tasks/cross_host_rules.yml#L2 "§doc firewall.cross-host-gen"); **per-account rules** for the projects and the WAF, [tasks/owner_rules.yml](tasks/owner_rules.yml#L2 "§doc firewall.owner-rules"); **pruning**, [tasks/prune.yml](tasks/prune.yml#L2 "§doc firewall.prune"); **containers' DNS**, [tasks/container_dns.yml](tasks/container_dns.yml#L2 "§doc firewall.container-dns")
- **Egress**, `tasks/egress.yml`: [the overview](tasks/egress.yml#L49 "§doc firewall.egress") · [rules per feature](tasks/egress.yml#L150 "§doc firewall.egress-auto") · [the mail relay](tasks/egress.yml#L186 "§doc firewall.egress-smtp") · [webhooks](tasks/egress.yml#L431 "§doc firewall.egress-webhook") · [the monitoring heartbeat](tasks/egress.yml#L475 "§doc firewall.egress-heartbeat") · [shared rules merged](tasks/egress.yml#L665 "§doc firewall.egress-merge"); the mail relay's [provider ranges](filter_plugins/smtp_egress.py#L2 "§doc firewall.smtp-ranges"), [DNS-following rules](tasks/smtp_resolved.yml#L2 "§doc firewall.smtp-resolved") and [their refresh script](templates/smtp-egress-refresh.sh.j2#L2 "§doc firewall.smtp-refresh")

## Trade-offs

- **Egress filtering breaks what it does not know.** A service the server needs but no rule allows fails quietly; introduce it as described in [Running it](#turning-on-egress-filtering).
- **A container image with a DNS server of its own stops resolving** (with a `dns_provider`): it may ask only the host's resolver. Rare; it would need fixing in the image or its Compose file (`dns:`), since the point is that no container sends plain lookups. A Kubernetes network plugin whose interfaces are not in `dns_container_interfaces` needs them added there.
- **Some egress rules cannot name one destination.** UFW rules take addresses, not host names, so a webhook or a monitoring heartbeat given by host name opens its port to any destination, and a mail relay without published ranges follows its DNS answers (each change is emailed). Use an IP address where you can.
- **Kubernetes hostPorts bypass UFW** (see [On your runtime](#on-your-runtime)).
- **The escape hatches** each print a warning on every run while turned off; none of them opens anything new.

## Going further

- [UFW manual 🡽](https://manpages.ubuntu.com/manpages/noble/man8/ufw.8.html): rule syntax, `limit`, route rules.
- [docs/remote-access.md](../../docs/remote-access.md): port knocking, VPNs and tunnels in front of the firewall.
- [docs/multiple-networks.md](../../docs/multiple-networks.md): a host on more than one network, and Compose projects that serve several.
- The [projects](../projects/README.md#firewall) and [docker](../docker/README.md#container-traffic-and-ufw) roles: how projects' and a root daemon's containers meet the firewall.
