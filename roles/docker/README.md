# Role: docker

![Layer: workloads](../../docs/diagrams/layer-workloads.svg)

## In one sentence

Where a host needs Docker's root daemon, this role installs it from a verified source, sets the daemon's safer defaults, and makes the firewall, not Docker, decide which container ports the internet can reach.

**Assumes:** [least privilege](../../README.md#principle-of-least-privilege) and [attack surfaces](../../README.md#attack-surfaces). **Builds on:** the [firewall](../firewall/README.md) role (UFW, which this role hands container traffic to) and the [users](../users/README.md) role (who may use Docker). It runs on Kubernetes nodes, and with `container_platform: docker_root` (Docker CE for containers you manage yourself). Compose projects never run on it: the [projects](../projects/README.md) role runs them rootless, on Podman or on one rootless Docker daemon per project, and uses this role's verified installation for the latter.

## Concepts

### One daemon, as root

Every Docker container is started by `dockerd`, which runs as root, and anyone who can use its socket can start a container with full access to the host. Membership of the `docker` group is therefore the same as root. This project gives it to superusers only; project-admins get no Docker access on production servers. That is why Compose projects run [rootless](../projects/README.md#why-rootless) instead, each as its own account.

### Why `ufw allow` does not open a container port

<details>
<summary>How container traffic meets the firewall</summary>

Inbound: a client connects to a published port, for example host port 8080 of the mapping 8080:80. Docker rewrites the packet to the container's address and port 80 before the firewall filters it, so it crosses the FORWARD chain and meets DOCKER-USER, the chain UFW owns. If a UFW route rule allows container port 80, the packet reaches the container; if not, it is logged as UFW DOCKER BLOCK and dropped. A plain ufw allow 8080 rule sits in the INPUT chain and never sees this traffic. Outbound, with egress filtering: a container's new connection meets DOCKER-USER, which lets it through to its destination on the internet only if it is in the allow-list shared by all containers; otherwise it is logged as UFW DOCKER EGRESS BLOCK and dropped. Replies to allowed connections always pass, and traffic between containers is left to Docker's own isolation.

</details>

![How container traffic meets the firewall](diagrams/forward-path.svg)

Because Docker rewrites the packet **before** the firewall looks at it, ordinary `ufw allow` rules never see it: out of the box, every published port is reachable whatever `ufw status` says, the most common Docker firewall mistake. `DOCKER-USER` is the one chain Docker keeps for the administrator; this role lets **UFW own it**, so a published port is reachable only when a UFW **route** rule allows it.

### Containers calling out

A compromised container usually tries to reach its operator. With egress filtering, the same chain lets containers open connections only to an allow-list. Docker's firewall sees addresses, not containers, so the list is shared by every container on the server (the [projects](../projects/README.md) role gives each project its own). With or without that list, no container reaches [the provider's metadata service](../firewall/README.md#the-providers-metadata-service).

### Safer daemon defaults

A few daemon settings close common escape routes for every container at once, whatever its Compose file says: programs inside cannot gain privileges (`no-new-privileges`), containers on the default network cannot talk to each other (`icc: false`), and no root helper process forwards ports (`userland-proxy: false`).

## How this project hardens it

### Security threats addressed

| Threat | Mitigation in the code |
|---|---|
| A tampered Docker package | [the repository key checked](tasks/install.yml#L83 "§doc docker.key") against [a pinned fingerprint](vars/Debian.yml#L35 "§doc docker.fingerprint-debian") |
| Published ports open behind the firewall's back | [UFW owns DOCKER-USER](tasks/ufw_docker.yml#L2 "§doc docker.ufw"), [its rules](templates/ufw-docker-after.rules.j2#L26 "§doc docker.after-rules") |
| A compromised container calling out | [the container allow-list](tasks/ufw_docker.yml#L87 "§doc docker.egress") |
| A container reading the provider's metadata service (user data, cloud keys) | [refused](templates/ufw-docker-after.rules.j2#L48 "§doc docker.metadata") whether or not egress is filtered |
| Privilege escalation inside a container, lateral movement | [daemon defaults](templates/daemon.json.j2#L1 "§doc docker.daemon"), [warned when relaxed](tasks/main.yml#L37 "§doc docker.daemon-deploy") |
| Docker access handed to the wrong person | [the docker group managed by the users role](tasks/main.yml#L123 "§doc docker.group") |

### Security measures in detail

<details id="repository-signing-key-verification">
<summary><strong>Repository signing key verification</strong></summary>

> **The play stops before installing anything if Docker's signing key does not match the pinned fingerprint.**
>
> Every package from Docker's repository is trusted because it is signed with Docker's key, so whoever could swap the key during download (a compromised mirror, a DNS hijack, an intercepting proxy) could push packages that install as root. The role downloads the key to a staging area, checks its primary fingerprint against the one pinned in `vars/`, and only then installs it and adds the repository; RHEL repositories point at the verified local file, never a URL. If Docker rotates its key, the play stops with `SECURITY CHECK FAILED`: confirm the new fingerprint against [Docker's install documentation 🡽](https://docs.docker.com/engine/install/), never from the error message, then update `docker_gpg_fingerprints`. openSUSE installs its own `docker` package, signed with the key the system already trusts.
>
> **In the code:** [the check](tasks/install.yml#L83 "§doc docker.key"), [Debian and Ubuntu's pin](vars/Debian.yml#L35 "§doc docker.fingerprint-debian"), [Rocky and AlmaLinux's](vars/RedHat.yml#L34 "§doc docker.fingerprint-redhat").

</details>

<details id="docker-daemon-hardening">
<summary><strong>Docker daemon hardening</strong></summary>

> **`daemon.json` sets safer defaults for every container: no-new-privileges, no inter-container traffic on the default network, no userland proxy.**
>
> It also caps container log files and keeps containers running while the daemon restarts (`live-restore`, so a Docker update does not stop them). Three settings can be relaxed for old images: `containers_no_new_privileges_enabled` (images that need setuid tools such as `ping`), `docker_icc_enabled` (containers that rely on the default bridge) and `docker_daemon_hardening_enabled` (`userland-proxy`, for hairpin NAT). Each relaxation omits just that key and warns on every run.
>
> With a `dns_provider`, every container's DNS server is the host's own resolver, which sends lookups on over TLS ([`dns`](templates/daemon.json.j2#L51 "§doc docker.container-dns"); [why](../dns/README.md#on-your-runtime)).
>
> **Configurable:** those three, `docker_log_max_size`, `docker_log_max_file`. **In the code:** [the settings](templates/daemon.json.j2#L1 "§doc docker.daemon"), [their deployment](tasks/main.yml#L37 "§doc docker.daemon-deploy"), [the defaults](defaults/main.yml#L10 "§doc docker.settings").

</details>

<details id="container-traffic-and-ufw">
<summary><strong>Container traffic and UFW</strong></summary>

> **UFW owns `DOCKER-USER`: a published port is reachable only with a route rule, and the decision survives restarts in any order.**
>
> The role writes a block at the end of UFW's `after.rules` and `after6.rules` that declares and fills `DOCKER-USER`; UFW loads it at boot and on every reload, and Docker leaves its contents alone. In the chain, replies pass; a new connection to a published port (conntrack state `DNAT`) goes to UFW's route rules and is otherwise logged as `[UFW DOCKER BLOCK]` and dropped; traffic between containers is left to Docker's own isolation; a container's new outbound connection meets the allow-list. Compared with the upstream [ufw-docker 🡽](https://github.com/chaifeng/ufw-docker) design, private source addresses get no free pass (on a cloud network every neighbour would reach every port), and container-to-container traffic is not accepted (that would bypass `icc: false`). The order of starts does not matter: at boot UFW creates the chain before Docker starts; a Docker restart leaves it untouched; a UFW reload replaces its contents without duplicates; `ufw disable` leaves published ports **unreachable**, failing closed. In `container_platform: kubernetes` Docker writes no firewall rules and the block is removed: the cluster network plugin's policies govern pod traffic.
>
> **In the code:** [the overview](tasks/ufw_docker.yml#L2 "§doc docker.ufw"), [the rules](templates/ufw-docker-after.rules.j2#L26 "§doc docker.after-rules").

</details>

<details id="container-egress-mode-a--mode-b">
<summary><strong>Container egress (Mode A / Mode B)</strong></summary>

> **With egress filtering, containers may open connections only to the listed ports and addresses.**
>
> The list is every `firewall_egress_allowlist` entry with `process: docker_user`, shared by all containers. (A project's `egress_ports` belong to its own account, never to this list: [projects](../projects/README.md#firewall).) **Mode A** (egress filtering off, or any entry with `port: "any"`) restricts nothing. **Mode B** allows only the listed `proto`/`port`/`dest` and logs the rest as `[UFW DOCKER EGRESS BLOCK]`, which the [logging](../logging/README.md) role reports. Destinations must be addresses, never host names: UFW loads these rules at boot, before DNS works, and a name would stop UFW from starting. Containers' DNS needs no entry: with a `dns_provider` they ask the host's resolver, which this filter never sees, and DNS to any other server is refused before it ([containers' DNS](../dns/README.md#on-your-runtime)); with `dns_provider: dhcp` list `udp` and `tcp` port 53.
>
> **Configurable:** `firewall_egress_enabled`, `firewall_egress_allowlist`. **In the code:** [the allow-list](tasks/ufw_docker.yml#L87 "§doc docker.egress").

</details>

## On your runtime

With `container_platform: docker_root` this role installs and hardens Docker and nothing more: you run the containers. On Kubernetes nodes ([mode notes](tasks/mode_kubernetes.yml#L2 "§doc docker.k8s")) it prepares containerd and leaves the firewall to the cluster, but for one rule: pods' DNS goes to the host's resolver ([the kubelet's resolver file](tasks/mode_kubernetes.yml#L57 "§doc docker.k8s-dns")), and nowhere outside the cluster. On a Compose host the root daemon is stopped and masked ([projects](../projects/README.md#docker-engine)).

## Check it yourself

These commands only read.

1. **UFW owns the container chain:**

   ```bash
   sudo iptables -S DOCKER-USER | head -n 6
   sudo ufw status | grep FWD
   ```

   Replies `RETURN` first; new connections to published ports (`--ctstate DNAT`) go to `ufw-user-forward` (the route rules) and then `ufw-docker-logging-deny` (logged and dropped); traffic between Docker bridges returns to Docker. One `ALLOW FWD` route rule per container port you opened.

2. **The daemon runs with its defaults:**

   ```bash
   docker info --format '{{.SecurityOptions}} live-restore={{.LiveRestoreEnabled}}'
   sudo grep -E '"(no-new-privileges|icc|userland-proxy)"' /etc/docker/daemon.json
   ```

   `live-restore=true`, and `no-new-privileges: true`, `icc: false`, `userland-proxy: false` (unless relaxed).

3. **Who may use Docker:**

   ```bash
   getent group docker
   ```

   Superusers only: each member is effectively root.

4. **Blocked container traffic is logged:**

   ```bash
   sudo journalctl -k --since today | grep -c 'UFW DOCKER'
   ```

   A count of blocked inbound and outbound attempts today.

## Running it

### Published ports

Nothing a container publishes is reachable from the network until you add a UFW **route** rule for it, naming the **container** port (a route rule is evaluated after Docker's rewrite):

```bash
# docker run -p 8080:80 …, or "8080:80" in a Compose file:
sudo ufw route allow proto tcp to any port 80 comment 'my-app web (host port 8080)'
```

- **A rule for container port 80 admits every published port that maps to port 80**, on any container.
- **Loopback-bound ports** (`"127.0.0.1:8090:80"`) need no rule and stay unreachable from the network; a local reverse proxy or `cloudflared` still reaches them.
- **`firewall_blocked_ports`** (host port and protocol): add no route rule for their container ports.
- **The playbook keeps your rule.** Its [rule pruning](../firewall/README.md#rule-pruning) deletes only rules it created itself (marked `[managed]`).

### Updates of Docker itself

Docker's packages come from Docker's repository, which the distribution's updates never touch, so the base role's [vendor package updates](../base/README.md#vendor-package-updates) keep them current under `vendor_packages_update_policy`. `live-restore` keeps containers running while the engine restarts. On openSUSE, Docker is the distribution's own package and arrives with its security patches.

## Where it lives in the code

- **Settings you change:** [`container_platform`](../common/defaults/main/host.yml#L16 "§doc projects.platform-setting"); [the Docker settings](defaults/main.yml#L10 "§doc docker.settings").
- **Installation**: [overview](tasks/main.yml#L2 "§doc docker.install") · [Docker CE from a verified repository](tasks/install.yml#L2 "§doc docker.install-tasks") · [the key check](tasks/install.yml#L83 "§doc docker.key") · [daemon.json](tasks/main.yml#L37 "§doc docker.daemon-deploy") · [the docker group](tasks/main.yml#L123 "§doc docker.group"); [the daemon settings](templates/daemon.json.j2#L1 "§doc docker.daemon"); the pins: [Debian, Ubuntu](vars/Debian.yml#L35 "§doc docker.fingerprint-debian") · [Rocky, AlmaLinux](vars/RedHat.yml#L34 "§doc docker.fingerprint-redhat")
- **The firewall**: [UFW owns DOCKER-USER](tasks/ufw_docker.yml#L2 "§doc docker.ufw") · [the allow-list](tasks/ufw_docker.yml#L87 "§doc docker.egress") · [the rules](templates/ufw-docker-after.rules.j2#L26 "§doc docker.after-rules")
- **Modes**: [Kubernetes nodes](tasks/mode_kubernetes.yml#L2 "§doc docker.k8s")

## Trade-offs

- **The `docker` group is root.** Anyone in it can take over the server; there is no finer Docker permission.
- **One allow-list for all containers**: Docker's firewall cannot tell containers apart.
- **Route rules are yours to add** on a `container_platform: docker_root` host; the playbook does not read your containers.
- **Route rules name container ports**, so one rule may admit several published ports that map to the same container port.
- **`no-new-privileges` breaks images that need setuid tools**; relaxing it applies to every container.
- **The daemon's socket uses file permissions only** (no TCP, no TLS). If you ever enable Docker's TCP TLS, use short-lived certificates ([PQC_ROADMAP.md](../../PQC_ROADMAP.md)).

## Going further

- [Docker security 🡽](https://docs.docker.com/engine/security/): the daemon's attack surface.
- [Docker and iptables 🡽](https://docs.docker.com/engine/network/packet-filtering-firewalls/): why published ports bypass `INPUT`.
- [ufw-docker 🡽](https://github.com/chaifeng/ufw-docker): the design this role follows, with the changes above.
