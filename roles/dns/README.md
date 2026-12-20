# Role: dns

![Layer: network edge](../../docs/diagrams/layer-network-edge.svg)

## In one sentence

Every name the server looks up goes, encrypted and to a provider you chose, to a resolver that proves who it is, so nobody on the way can read which names the server asks for or slip it a forged answer.

**Assumes:** nothing. **Builds on:** nothing; the [firewall](../firewall/README.md) lets DNS reach only the chosen provider, and [Tailscale](../tailscale/README.md) keeps answering tailnet names. On by default with Quad9 (`dns_provider`).

## Concepts

### Every connection starts with a lookup

Before the server fetches an update, sends an alert or pulls a container image, it asks a DNS resolver for the address of a name. Ordinary DNS is plain text on port 53, sent to whatever server the network hands out (DHCP). Anyone on the way, a hosting provider's network, a compromised router, a hostile Wi-Fi, can read every name the server asks for and, worse, answer first with an address of their choosing. A forged answer for an update server or a mail relay sends the server's traffic to the attacker.

### DNS over TLS

DNS over TLS sends the same questions inside an encrypted connection on port 853, like HTTPS does for web pages. The resolver proves who it is with a certificate for its name (`dns.quad9.net`), so an answer from anyone else is refused. The lookups then reveal nothing to the network, and only the provider can answer them.

### A resolver you choose

Encryption moves the trust to the provider: it sees every name the server looks up. So the provider is a deliberate choice, in [`dns_provider`](../common/defaults/main/dns.yml#L3 "§doc dns.settings"):

| `dns_provider` | Who answers | What it filters |
|---|---|---|
| `quad9` (default) | [Quad9 🡽](https://quad9.net/), a Swiss non-profit that keeps no IP addresses | known malware and phishing domains; validates DNSSEC |
| `nextdns` | your [NextDNS 🡽](https://nextdns.io/) profile (`dns_nextdns_profile`) | what your profile says; its logs show the server by name |
| `controld` | your [Control D 🡽](https://controld.com/) resolver (`dns_controld_resolver`), or a free one (`p0` to `p3`) | what your resolver says (free: nothing, malware, + ads, + social) |
| `cloudflare` | [Cloudflare's 1.1.1.1 🡽](https://one.one.one.one/) | nothing |
| `custom` | one to four servers you name (`dns_custom_servers`) | yours |
| `dhcp` | the network's server, unencrypted, as before | the network's |

NextDNS and Control D accounts are recognised by name, not address: the server connects to the provider's shared addresses and asks for `<device>-<profile>.dns.nextdns.io` or `<resolver>.dns.controld.com`, which picks out your account and its filters.

### No names from the local network

systemd-resolved can also find names by asking the whole local network (LLMNR, and mDNS for names ending in `.local`), the way computers on a home network find each other. Nothing proves who answers: any machine on the same network segment can answer for any name, and the server then connects to it, sending what was meant for the real server, logins included. systemd-resolved asks that way for a name without a dot (`db`, `backup`), so a short or mistyped name is enough. A server's names come from DNS, so the role [turns both off](templates/resolved-local-names.conf.j2#L2 "§doc dns.local-names"), whatever `dns_provider` says.

## How this project hardens it

### Security threats addressed

| Threat | Measure |
|---|---|
| Lookups read on the way (which update servers, mail relays, sites the server uses) | [DNS over TLS](templates/resolved-dns.conf.j2#L2 "§doc dns.resolved-conf") to the provider |
| A forged answer sending the server's traffic elsewhere | the provider's certificate checked against its name, `address#name` |
| Lookups quietly going to a server nobody chose | no fallback servers, the network's own servers given no lookups (`FallbackDNS=` empty, `Domains=~.`) |
| An attacker blocking port 853 to force plain DNS | strict mode: no lookup rather than an unencrypted one ([`dns_over_tls`](../common/defaults/main/dns.yml#L3 "§doc dns.settings")) |
| Malware using any DNS server to reach its controller or smuggle data out | with egress filtering, [DNS only to the provider](../firewall/tasks/egress.yml#L82 "§doc firewall.dns-egress") |
| Containers' lookups read or forged on the way (engines hand out the provider's addresses, queried in plain DNS) | [every container asks the host's resolver](#on-your-runtime); the firewall refuses any other DNS server |
| A neighbour on the local network answering for a name (LLMNR poisoning) | [LLMNR and mDNS off](templates/resolved-local-names.conf.j2#L2 "§doc dns.local-names") |
| A change that leaves the server without DNS | [a lookup checked after the change](tasks/main.yml#L287 "§doc dns.check"), the previous resolver put back if it fails |

### Security measures in detail

<details id="resolver">
<summary><strong>systemd-resolved, with the network's servers set aside</strong></summary>

> All four distributions package systemd-resolved, which answers on `127.0.0.53` and speaks DNS over TLS. `/etc/resolv.conf` points at it, so every program uses it. The network still hands out its own servers, through NetworkManager (Rocky/AlmaLinux, openSUSE), systemd-networkd (the Debian and Ubuntu cloud images) or dhcpcd (Debian from its installer), and those reach systemd-resolved too; the routing domain `~.` sends every name to the provider instead, so they get no lookups.
>
> **In the code:** [the role](tasks/main.yml#L2 "§doc dns.role"), [the settings it checks](tasks/main.yml#L18 "§doc dns.checks"), [systemd-resolved's settings](templates/resolved-dns.conf.j2#L2 "§doc dns.resolved-conf").

</details>

<details id="checked-and-undone">
<summary><strong>Checked after the change, undone if it fails</strong></summary>

> A server without DNS cannot update, send alerts or reach anything by name, and a run that broke it could not repair it. So after the change the run looks up [`dns_check_name`](defaults/main.yml#L8 "§doc dns.check-setting") through the new resolver, and through `/etc/resolv.conf` as programs do. If no answer comes (a network that blocks port 853, a mistyped account ID), it puts back the previous `/etc/resolv.conf` and services, and stops with the likely causes. DNS then works as before the run.
>
> **In the code:** [the check](tasks/main.yml#L287 "§doc dns.check").

</details>

## On your runtime

A container cannot use `127.0.0.53`: inside its own network, that address is the container itself. So left to themselves, Docker, Podman and Kubernetes give containers the provider's addresses, and the containers query them in plain DNS on port 53, readable and forgeable on the way. With a `dns_provider`, on a host that runs containers, every container uses the host's resolver instead, whatever image it runs:

- **One address for every container.** systemd-resolved also answers on [`dns_container_address`](../common/defaults/main/dns.yml#L58 "§doc dns.container-settings"), `169.254.53.53`, held by a dummy interface, `hostdns0` ([the address](templates/hostdns-link.service.j2#L3 "§doc dns.hostdns-link"), [the listener](templates/resolved-containers.conf.j2#L2 "§doc dns.resolved-containers")). It is link-local: a container's packet to it reaches the host, and no router carries it further. Kubernetes' NodeLocal DNSCache uses the same pattern.
- **Every engine hands it out.** [Podman](../projects/templates/containers-hardening.conf.j2#L23 "§doc projects.container-dns") and rootless Docker (the [projects](../projects/README.md) role), the [root Docker daemon](../docker/templates/daemon.json.j2#L51 "§doc docker.container-dns"), and [the kubelet](../docker/tasks/mode_kubernetes.yml#L57 "§doc docker.k8s-dns") give it to each container or pod as its DNS server. On a Compose network the engine's own DNS server answers the containers' names and asks the host for the rest.
- **The firewall refuses every other DNS server.** A project account may send DNS only to the host ([per-account rules](../firewall/templates/ufw-owner-rules.j2#L143 "§doc firewall.container-dns-accounts")), and root Docker's containers and Kubernetes pods only to the host or, on Kubernetes, to the cluster's own DNS ([the guard](../firewall/tasks/container_dns.yml#L2 "§doc firewall.container-dns")). An image with a DNS server of its own gets no answer, and the refusal is logged and alerted (`[UFW PROJECTS EGRESS BLOCK]`, `[UFW CONTAINER DNS EGRESS BLOCK]`).

The lookups then take the host's path: over TLS to the provider, through the same cache. With `dns_provider: dhcp` all of it is taken out, and containers use the network's servers again. On a Kubernetes node set up before the cluster exists, the kubelet has no configuration yet: give `kubeadm` `resolvConf: /etc/kubernetes/host-dns.conf` in its `KubeletConfiguration`, or run the playbook again afterwards.

> **In the code:** [the address and the listener](tasks/containers.yml#L2 "§doc dns.containers").

## Check it yourself

1. **Which servers, over TLS:**

   ```bash
   resolvectl dns
   resolvectl status | grep -o -m1 '+DNSOverTLS'
   ```

   Expect `Global:` followed by the provider's addresses, each with `#` and its name, and `+DNSOverTLS`.

2. **Every program uses it:**

   ```bash
   readlink /etc/resolv.conf
   ```

   Expect `../run/systemd/resolve/stub-resolv.conf`.

3. **The provider answers:**

   ```bash
   resolvectl query --cache=no example.com
   ```

   Expect an address. For NextDNS, the lookup appears in your profile's logs under the server's name; for Quad9, [on.quad9.net 🡽](https://on.quad9.net/) says "Yes" from a browser using the same resolver.

4. **Nothing asked or answered on the local network:**

   ```bash
   resolvectl status | grep -m1 Protocols; sudo ss -lntup | grep -c ':5355 '
   ```

   Expect `-LLMNR -mDNS` and `0`.

## Running it

### Choosing a provider

Set `dns_provider` in the deployment's `settings.yml`, with the account's ID where it needs one:

```yaml
dns_provider: nextdns
dns_nextdns_profile: abc123      # my.nextdns.io → Setup
```

```yaml
dns_provider: custom
dns_custom_servers:
  - "192.0.2.53#dns.example.net"   # address#name on the server's certificate
  - "198.51.100.53#dns.example.net"
```

Run the playbook, or only this role: `--tags dns`.

### A network that blocks port 853

The run fails with "No lookup worked", and DNS stays as it was. Ask for outgoing port 853 to be opened, or set `dns_over_tls: opportunistic` (encrypted where 853 is open, plain where not), or `dns_provider: dhcp`.

### A network with its own DNS servers

An Active Directory domain, or any network with names only its own servers know (split-horizon DNS), needs those servers: a public provider cannot answer for `dc1.corp.example`, so `quad9` would break every internal name. Name them as `custom` servers, without a TLS name, and let the lookups go unencrypted to them when they don't offer DNS over TLS (Windows' DNS server does not; most routers do not either):

```yaml
dns_provider: custom
dns_over_tls: opportunistic        # TLS where a server offers it, plain where not
dns_custom_servers:
  - "192.0.2.5"                    # the domain controllers
  - "192.0.2.6"
```

The lookups stay on your network, to the servers you named, and with egress filtering the firewall lets DNS reach [those servers only](../firewall/tasks/egress.yml#L82 "§doc firewall.dns-egress"). A server installed with the same addresses in its own network settings (netplan's `nameservers:`, as Ubuntu's installer writes them) keeps them: the [check](tasks/main.yml#L257 "§doc dns.link-servers") accepts a per-interface server that is one you named, with `opportunistic`. `dns_provider: dhcp` works too, but then the role does not know the network's servers, and with egress filtering DNS may go to any server, which malware can use to reach its controller.

### Turning it off

`dns_provider: dhcp` removes the provider's settings: systemd-resolved then uses the servers the network hands out, unencrypted. It stays installed, answering on `127.0.0.53`.

## Where it lives in the code

- **Settings you change:** [`dns_provider` and its accounts](../common/defaults/main/dns.yml#L3 "§doc dns.settings"); [the name looked up to check it](defaults/main.yml#L8 "§doc dns.check-setting"); [the containers' address and interfaces](../common/defaults/main/dns.yml#L58 "§doc dns.container-settings").
- **The providers' addresses and names:** `dns_providers` in [roles/common/vars/main.yml](../common/vars/main.yml).
- **The tasks:** [the role](tasks/main.yml#L2 "§doc dns.role") · [settings checked](tasks/main.yml#L18 "§doc dns.checks") · [the lookup check](tasks/main.yml#L287 "§doc dns.check") · [systemd-resolved's settings](templates/resolved-dns.conf.j2#L2 "§doc dns.resolved-conf") · [no names from the local network](templates/resolved-local-names.conf.j2#L2 "§doc dns.local-names") · [containers' lookups](tasks/containers.yml#L2 "§doc dns.containers")
- **Elsewhere:** [DNS only to the provider](../firewall/tasks/egress.yml#L82 "§doc firewall.dns-egress") and [containers' DNS only to the host](../firewall/tasks/container_dns.yml#L2 "§doc firewall.container-dns") (firewall role).

## Trade-offs

- **The provider sees every name the server looks up.** Encryption hides them from the network, not from the provider; choose one whose privacy policy you accept, or run your own (`custom`).
- **Strict mode fails closed.** On a network that blocks port 853, the server has no DNS at all; `dns_over_tls: opportunistic` keeps it working there, at the price of plain lookups an attacker can force.
- **One provider is one dependency.** If it is down, lookups fail (strict), as they would if the network's own server were down; Quad9, NextDNS, Control D and Cloudflare all answer from many places at once.
- **An image with its own DNS server stops resolving.** Containers may ask only the host's resolver; one that hard-codes `8.8.8.8` (rare) gets no answer. DNS over HTTPS, inside ordinary HTTPS, cannot be told apart and is not stopped; only egress filtering limits where a container may connect at all.
- **Kubernetes pods may still ask a DNS server at a private address** (the cluster's DNS runs at one, perhaps on another node), so a resolver on the local network stays reachable from pods. With Cilium's eBPF host routing the guard does not see pod traffic at all; there only the kubelet's resolver file applies.

## Going further

- [systemd-resolved 🡽](https://www.freedesktop.org/software/systemd/man/latest/systemd-resolved.service.html) and [resolved.conf 🡽](https://www.freedesktop.org/software/systemd/man/latest/resolved.conf.html): `DNSOverTLS`, `Domains=~.`, `FallbackDNS`.
- [RFC 7858 🡽](https://www.rfc-editor.org/rfc/rfc7858): DNS over TLS.
