# Role: docker

![Layer: workloads](../../docs/diagrams/layer-workloads.svg)

## In one sentence

Docker runs containers from one daemon that acts as root; this role installs it from a verified source, sets the daemon's safer defaults, and makes the firewall, not Docker, decide which container ports the internet can reach.

**Assumes:** [least privilege](../../README.md#principle-of-least-privilege) and [attack surfaces](../../README.md#attack-surfaces). **Builds on:** the [firewall](../firewall/README.md) role (UFW, which this role hands container traffic to) and the [users](../users/README.md) role (who may use Docker). It runs when `container_runtime` is `docker`: on Kubernetes nodes, with `container_mode: none`, on the monitoring server, or when you choose it; Compose hosts use the [podman](../projects/README.md) role by default.

## Concepts

### One daemon, as root

Every Docker container is started by `dockerd`, which runs as root, and anyone who can use its socket can start a container with full access to the host. Membership of the `docker` group is therefore the same as root. This project gives it to superusers only; project-admins get no Docker access on production servers. If you need projects isolated from each other, the [podman](../projects/README.md#why-rootless-podman) role runs each one as its own account.

### Why `ufw allow` does not open a container port

![How container traffic meets the firewall](diagrams/forward-path.svg)

Publishing a port (`"8080:80"`) makes Docker rewrite each packet for host port 8080 to the container's address and port 80 **before** the firewall looks at it. The packet then passes the firewall's `FORWARD` chain, not `INPUT`, where ordinary `ufw allow` rules live. Out of the box, every published port is reachable whatever `ufw status` says: the most common Docker firewall mistake. Docker always sends forwarded traffic through one chain kept for the administrator, `DOCKER-USER`; this role lets **UFW own that chain**, so a published port is reachable only when a UFW **route** rule allows it.

### Containers calling out

A compromised container usually tries to reach its operator. With egress filtering, the same chain lets containers open connections only to an allow-list. Docker's firewall sees addresses, not projects, so the list is shared by every container on the server (the [podman](../projects/README.md) role can give each project its own).

### Safer daemon defaults

A few daemon settings close common escape routes for every container at once, whatever its Compose file says: programs inside cannot gain privileges (`no-new-privileges`), containers on the default network cannot talk to each other (`icc: false`), and no root helper process forwards ports (`userland-proxy: false`).

## How this project hardens it

### Security threats addressed

| Threat | Mitigation in the code |
|---|---|
| A tampered Docker package | [the repository key checked](tasks/main.yml#L111 "§doc docker.key") against [a pinned fingerprint](vars/Debian.yml#L35 "§doc docker.fingerprint-debian") |
| Published ports open behind the firewall's back | [UFW owns DOCKER-USER](tasks/ufw_docker.yml#L2 "§doc docker.ufw"), [its rules](templates/ufw-docker-after.rules.j2#L25 "§doc docker.after-rules"); [route rules only for published ports](tasks/mode_compose.yml#L25 "§doc docker.published-ports") |
| A compromised container calling out | [the container allow-list](tasks/ufw_docker.yml#L88 "§doc docker.egress") |
| Privilege escalation inside a container, lateral movement | [daemon defaults](templates/daemon.json.j2#L1 "§doc docker.daemon"), [warned when relaxed](tasks/main.yml#L368 "§doc docker.daemon-deploy") |
| Docker access handed to the wrong person | [the docker group managed by the users role](tasks/main.yml#L454 "§doc docker.group") |
| A project's Compose file changed by someone without the right | [project directory permissions](tasks/project_repos.yml#L65 "§doc docker.project-perms") |
| A bad image update taking a project down | [health checks and rollback](templates/docker-update-rollback.sh.j2#L3 "§doc docker.rollback") |

### Security measures in detail

<details id="repository-signing-key-verification">
<summary><strong>Repository signing key verification</strong></summary>

> **The play stops before installing anything if Docker's signing key does not match the pinned fingerprint.**
>
> Every package from Docker's repository is trusted because it is signed with Docker's key, so whoever could swap the key during download (a compromised mirror, a DNS hijack, an intercepting proxy) could push packages that install as root. The role downloads the key to a staging area, checks its primary fingerprint against the one pinned in `vars/`, and only then installs it and adds the repository; RHEL repositories point at the verified local file, never a URL. If Docker rotates its key, the play stops with `SECURITY CHECK FAILED`: confirm the new fingerprint against [Docker's install documentation 🡽](https://docs.docker.com/engine/install/), never from the error message, then update `docker_gpg_fingerprints`. openSUSE installs its own `docker` package, signed with the key the system already trusts.
>
> **In the code:** [the check](tasks/main.yml#L111 "§doc docker.key"), [Debian and Ubuntu's pin](vars/Debian.yml#L35 "§doc docker.fingerprint-debian"), [Rocky and AlmaLinux's](vars/RedHat.yml#L34 "§doc docker.fingerprint-redhat").

</details>

<details id="docker-daemon-hardening">
<summary><strong>Docker daemon hardening</strong></summary>

> **`daemon.json` sets safer defaults for every container: no-new-privileges, no inter-container traffic on the default network, no userland proxy.**
>
> It also caps container log files and keeps containers running while the daemon restarts (`live-restore`, so a Docker update does not stop them). Three settings can be relaxed for old images: `containers_no_new_privileges_enabled` (images that need setuid tools such as `ping`), `docker_disable_icc` (containers that rely on the default bridge) and `docker_daemon_hardening_enabled` (`userland-proxy`, for hairpin NAT). Each relaxation omits just that key and warns on every run.
>
> **Configurable:** those three, `docker_log_max_size`, `docker_log_max_file`. **In the code:** [the settings](templates/daemon.json.j2#L1 "§doc docker.daemon"), [their deployment](tasks/main.yml#L368 "§doc docker.daemon-deploy"), [the defaults](../../group_vars/all/advanced.yml#L103 "§doc docker.settings").

</details>

<details id="container-traffic-and-ufw">
<summary><strong>Container traffic and UFW</strong></summary>

> **UFW owns `DOCKER-USER`: a published port is reachable only with a route rule, and the decision survives restarts in any order.**
>
> The role writes a block at the end of UFW's `after.rules` and `after6.rules` that declares and fills `DOCKER-USER`; UFW loads it at boot and on every reload, and Docker leaves its contents alone. In the chain, replies pass; a new connection to a published port (conntrack state `DNAT`) goes to UFW's route rules and is otherwise logged as `[UFW DOCKER BLOCK]` and dropped; traffic between containers is left to Docker's own isolation; a container's new outbound connection meets the allow-list. Compared with the upstream [ufw-docker 🡽](https://github.com/chaifeng/ufw-docker) design, private source addresses get no free pass (on a cloud network every neighbour would reach every port), and container-to-container traffic is not accepted (that would bypass `icc: false`). The order of starts does not matter: at boot UFW creates the chain before Docker starts; a Docker restart leaves it untouched; a UFW reload replaces its contents without duplicates; `ufw disable` leaves published ports **unreachable**, failing closed. In `container_mode: kubernetes` Docker writes no firewall rules and the block is removed: the cluster network plugin's policies govern pod traffic.
>
> **In the code:** [the overview](tasks/ufw_docker.yml#L2 "§doc docker.ufw"), [the rules](templates/ufw-docker-after.rules.j2#L25 "§doc docker.after-rules"), [published ports](tasks/mode_compose.yml#L25 "§doc docker.published-ports").

</details>

<details id="container-egress-mode-a--mode-b">
<summary><strong>Container egress (Mode A / Mode B)</strong></summary>

> **With egress filtering, containers may open connections only to the listed ports and addresses.**
>
> The list is every `projects[].egress_ports` entry plus every `firewall_egress_allow` entry with `process: docker_user`, shared by all containers. **Mode A** (egress filtering off, or any entry with `port: "any"`) restricts nothing. **Mode B** allows only the listed `proto`/`port`/`dest` and logs the rest as `[UFW DOCKER EGRESS BLOCK]`, which the [logging](../logging/README.md) role reports. Destinations must be addresses, never host names: UFW loads these rules at boot, before DNS works, and a name would stop UFW from starting. Containers' own DNS lookups pass through the filter too, so list `udp` and `tcp` port 53 when they resolve external names. On an active monitoring server one more rule lets Prometheus, and only Prometheus, reach the exporters.
>
> **Configurable:** `egress_filtering_enabled`, `projects[].egress_ports`, `firewall_egress_allow`. **In the code:** [the allow-list](tasks/ufw_docker.yml#L88 "§doc docker.egress").

</details>

## On your runtime

This role **is** the Docker runtime. In `container_mode: compose` it runs `projects` as one systemd service each, with updates and rollback; with `none` it installs and hardens Docker and nothing more; on Kubernetes nodes ([mode notes](tasks/mode_kubernetes.yml#L2 "§doc docker.k8s")) it prepares containerd and leaves the firewall to the cluster.

## Check it yourself

These commands only read.

1. **UFW owns the container chain:**

   ```bash
   sudo iptables -S DOCKER-USER | head -n 6
   sudo ufw status | grep FWD
   ```

   Replies `RETURN` first; new connections to published ports (`--ctstate DNAT`) go to `ufw-user-forward` (the route rules) and then `ufw-docker-logging-deny` (logged and dropped); traffic between Docker bridges returns to Docker. One `ALLOW FWD` route rule per published container port, its comment naming the project and host port.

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

   Superusers only (and project-admins on a server marked `unsafe_dev_server`): each member is effectively root.

4. **Blocked container traffic is logged:**

   ```bash
   sudo journalctl -k --since today | grep -c 'UFW DOCKER'
   ```

   A count of blocked inbound and outbound attempts today.

## Running it

### Projects

In `container_mode: compose`, each `projects` entry with a `repo` is cloned into `projects_dir` and gets a service, `project-<name>.service`: the same entry, directory, service and groups as on a Podman host, so a project moves between the two runtimes without being renamed. Project-admins read its logs with `sudo project-logs <name>`, as on Podman. Every `projects_update_interval_minutes` the update timer pulls new images and restarts changed services one at a time; a service that fails its health check within `rollback_wait_seconds` goes back to its previous image and stays there until a different image is published, and the alert reaches the security list and the project's project-admins. A project's fields:

```yaml
projects:
  - name: my-app                         # directory under projects_dir
    repo: "https://github.com/org/app"
    branch: main
    compose_file: docker-compose.yml
    update_enabled: true
    rollback_wait_seconds: 30
    egress_ports:                        # the container allow-list (Mode B)
      - { port: 443, proto: tcp, dest: any, comment: "HTTPS APIs" }
    public_ports: []                     # only for network_mode: host services
    peer_ports: []                       # source-restricted (firewall role)
```

### Published ports

Ports are read from each project's normalised Compose file. Every port published on a non-loopback address gets a route rule for the **container** port (a route rule is evaluated after Docker's rewrite):

```bash
# "8080:80" in a Compose file becomes:
sudo ufw route allow proto tcp from any to any port 80 comment 'Compose: my-app/web (host port 8080) [managed]'
```

- **A rule for container port 80 admits every published port that maps to port 80**, on any container.
- **Loopback-bound ports** (`"127.0.0.1:8090:80"`) get no rule and stay unreachable from the network; a local reverse proxy or `cloudflared` still reaches them.
- **`ufw_blocked_ports`** (host port and protocol) get no route rule, so they stay closed; the role warns when another allowed port shares the container port.
- **Ports Docker picks at random**, and projects whose Compose file cannot be normalised (missing environment variables), get no rule.
- A removed port's rule is deleted on the next full run ([rule pruning](../firewall/README.md#rule-pruning)).

### Updates of Docker itself

Docker's packages come from Docker's repository, which the distribution's updates never touch, so the base role's [vendor package updates](../base/README.md#vendor-package-updates) keep them current under `vendor_packages_update_policy`. `live-restore` keeps containers running while the engine restarts. On openSUSE, Docker is the distribution's own package and arrives with its security patches.

## Where it lives in the code

- **Settings you change:** `container_mode`, `projects` (`quickstart.yml`, `features.yml`); [the Docker settings](../../group_vars/all/advanced.yml#L103 "§doc docker.settings") (`advanced.yml`).
- **Installation**, `tasks/main.yml`: [overview](tasks/main.yml#L2 "§doc docker.install") · [the key check](tasks/main.yml#L111 "§doc docker.key") · [daemon.json](tasks/main.yml#L368 "§doc docker.daemon-deploy") · [the docker group](tasks/main.yml#L454 "§doc docker.group"); [the daemon settings](templates/daemon.json.j2#L1 "§doc docker.daemon"); the pins: [Debian, Ubuntu](vars/Debian.yml#L35 "§doc docker.fingerprint-debian") · [Rocky, AlmaLinux](vars/RedHat.yml#L34 "§doc docker.fingerprint-redhat")
- **The firewall**: [UFW owns DOCKER-USER](tasks/ufw_docker.yml#L2 "§doc docker.ufw") · [the allow-list](tasks/ufw_docker.yml#L88 "§doc docker.egress") · [the rules](templates/ufw-docker-after.rules.j2#L25 "§doc docker.after-rules") · [published ports](tasks/mode_compose.yml#L25 "§doc docker.published-ports")
- **Projects**: [directory permissions](tasks/project_repos.yml#L65 "§doc docker.project-perms") · [the update timer](tasks/compose_project_services.yml#L38 "§doc docker.update-timer") · [updates and rollback](templates/docker-update-rollback.sh.j2#L3 "§doc docker.rollback") · [Kubernetes nodes](tasks/mode_kubernetes.yml#L2 "§doc docker.k8s")

## Trade-offs

- **The `docker` group is root.** Anyone in it can take over the server; there is no finer Docker permission.
- **One allow-list for all containers**: Docker's firewall cannot tell projects apart.
- **Route rules name container ports**, so one rule may admit several published ports that map to the same container port.
- **`no-new-privileges` breaks images that need setuid tools**; relaxing it applies to every container.
- **The daemon's socket uses file permissions only** (no TCP, no TLS). If you ever enable Docker's TCP TLS, use short-lived certificates ([PQC_ROADMAP.md](../../PQC_ROADMAP.md)).

## Going further

- [Docker security 🡽](https://docs.docker.com/engine/security/): the daemon's attack surface.
- [Docker and iptables 🡽](https://docs.docker.com/engine/network/packet-filtering-firewalls/): why published ports bypass `INPUT`.
- [ufw-docker 🡽](https://github.com/chaifeng/ufw-docker): the design this role follows, with the changes above.
