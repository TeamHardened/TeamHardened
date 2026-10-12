# Role: docker

Installs Docker (Docker CE from Docker's own repository; openSUSE's own `docker` package on openSUSE Leap), hardens the Docker daemon, and configures the host for one of three orchestration modes controlled by the `container_mode` variable: `compose`, `kubernetes`, or `none`.

## What this role does

1. Removes legacy Docker packages that conflict with the Docker build this role installs
2. Adds Docker's official package repository, after verifying its signing key (Debian/Ubuntu and RHEL family; see [openSUSE](#opensuse-the-distributions-docker-package))
3. Installs the Docker engine, CLI, containerd, BuildKit, and the Compose plugin
4. Installs `container-selinux` on SELinux distros (required for Docker to run under SELinux enforcing mode)
5. Deploys a hardened `/etc/docker/daemon.json`
6. Hands container traffic to UFW: writes a managed block into `/etc/ufw/after.rules` and `after6.rules` that makes UFW the owner of Docker's `DOCKER-USER` chain (published ports need a UFW route rule; optional container egress allow-list); see [Container traffic and UFW](#container-traffic-and-ufw)
7. Enables and starts the Docker daemon
8. Creates the `docker-projects` group and adds admin users to the `docker` group
9. Delegates to a mode-specific sub-task file based on `container_mode` (in `compose` mode this includes UFW route rules for every published port)

## Supported distributions

| Distribution | Family | Notes |
|---|---|---|
| Debian 13 "Trixie" | Debian | AppArmor |
| Ubuntu Server 26.04 LTS | Debian | AppArmor |
| Rocky Linux 10 / AlmaLinux 10 | RedHat | SELinux, requires `container-selinux` |
| openSUSE Leap 16.0 | Suse | SELinux, requires `container-selinux` ; Docker from the distribution repository |

### openSUSE: the distribution's Docker package

Docker, Inc. publishes no x86_64 or aarch64 packages for SLES/openSUSE (its `download.docker.com/linux/sles` repository carries only s390x builds), so on openSUSE Leap this role installs openSUSE's own packages from the standard `repo-oss` repository: `docker` (engine and CLI), `docker-compose` (the Compose **v2** CLI plugin, so `docker compose …` works exactly as on the other distributions) and `docker-buildx` . They are signed with the openSUSE key the system already trusts, so no extra vendor key is downloaded or pinned, and no third-party repository is added. Security fixes arrive as openSUSE patches through the base role's daily `zypper-security-update` timer; `vendor_packages_update_policy` does not apply to them. The hardened `daemon.json` , the UFW integration and every `container_mode` work the same; `daemon.json` additionally keeps `"selinux-enabled": true` (the openSUSE package's default), so each container runs in its own SELinux context. On hosts provisioned by an earlier version of this role, the Docker CE repository (`docker-ce-stable`) and any Docker CE packages are removed.

## Deployment modes

Set `container_mode` in `group_vars/all/quickstart.yml` or pass it on the command line (`-e container_mode=compose`). If it is unset when the playbook runs, you will be prompted to choose.

### `compose` — Standalone Docker Compose host

Clones each project listed in `docker_projects` into `docker_projects_dir`, creates a systemd service per project (`docker-project-<name>.service`), and sets up a periodic auto-update timer (`docker-auto-update.timer`) that pulls new images and rolls back on health-check failure. Every port a compose file publishes on a non-loopback address gets a UFW route rule (see [Published ports](#published-ports)).

### `none` — Docker only

Docker CE is installed and hardened, but no orchestration is configured. Appropriate for build hosts, bastion nodes, or hosts where orchestration is managed manually. To add orchestration later, change `container_mode` and re-run `--tags docker`.

## Daemon hardening (daemon.json)

All modes receive these settings:

| Setting | Value | Why |
|---|---|---|
| `log-driver` | `json-file` | Structured logs with rotation; prevents disk exhaustion |
| `log-opts.max-size` | configurable | Caps each container's log file size |
| `log-opts.max-file` | configurable | Number of rotated log files to retain |
| `live-restore` | `true` | Keeps containers running when the daemon restarts; prevents accidental downtime during Docker updates |
| `userland-proxy` | `false` (default) | Disables the docker-proxy process (runs as root) for port forwarding; uses kernel NAT instead. Reduces root-process attack surface. Controlled by the `docker_daemon_hardening_enabled` umbrella toggle — see below |
| `no-new-privileges` | `true` (default) | Prevents setuid/setgid binaries and file capabilities inside containers from granting the process additional Linux capabilities. Mitigates container escape via privilege escalation. Controlled by `docker_no_new_privileges_enabled` — see below |
| `icc` | `false` (default) | Disables inter-container communication on the default bridge network. Containers that need to communicate must use named networks, which forces explicit network design and limits lateral movement. Controlled by `docker_disable_icc` — see below |
| `default-ulimits.nofile` | `65536` | Raises the open-file descriptor limit for containers. Databases and web servers routinely exhaust the kernel default of 1024 |
| `storage-driver` | `overlay2` | Recommended driver for all modern kernels; efficient copy-on-write layering |
| `iptables` | `true` (`false` in `kubernetes` mode) | Allows Docker to manage its own iptables rules for NAT and port forwarding. UFW controls what those rules let through (see [Container traffic and UFW](#container-traffic-and-ufw)) |

The three settings marked "(default)" above are individually toggle-able (see
[Daemon hardening toggles](#daemon-hardening-toggles-all-modes) below) because
they are the ones operators most commonly need to relax for compatibility
with legacy images or network setups. When a toggle is set to `false`, its
key is simply omitted from `daemon.json` — the file is always deployed and
always valid JSON, only that one setting falls back to Docker's own
upstream default (which is the pre-hardening, less restrictive behavior).

## Variables

All variables are defined under `group_vars/all/` (`quickstart.yml`, `features.yml` and `advanced.yml`). The role reads them from there.

### Mode selection

| Variable | Default | Description |
|---|---|---|
| `container_mode` | *(prompt)* | `compose`, `kubernetes`, or `none`. Unset triggers an interactive prompt |

### Compose variables (used only when `container_mode: compose`)

| Variable | Default | Description |
|---|---|---|
| `docker_projects_dir` | `/opt/docker-projects` | Base directory for all Compose projects |
| `docker_projects` | `[]` | List of projects to clone and manage. See schema below |
| `docker_update_interval_minutes` | `60` | How often the auto-update timer fires (minutes) |

**Project schema:**
```yaml
docker_projects:
  - name: my-app                        # Subdirectory name under docker_projects_dir
    repo: "https://github.com/org/app"  # Git repository URL
    branch: main                        # Branch to track
    compose_file: docker-compose.yml    # Compose file relative to project dir
    update_enabled: true                # Include in auto-update cycle
    rollback_wait_seconds: 30           # Seconds to wait before health check
    egress_ports:                       # Container egress allow-list (egress_filtering_enabled only)
      - { port: 443, proto: tcp, dest: any, comment: "HTTPS APIs" }
    public_ports: []                    # Host INPUT rules — only for network_mode: host services
    peer_ports: []                      # Source-restricted INPUT rules (firewall role)
```

Published ports need no entry here: they are read from the compose file (see [Published ports](#published-ports)).

### Daemon hardening variables (all modes)

| Variable | Default | Description |
|---|---|---|
| `docker_log_max_size` | `50m` | Max size of each container log file |
| `docker_log_max_file` | `5` | Number of rotated log files to retain |

#### Daemon hardening toggles (all modes)

The daemon hardening bundle is mandatory, but three individual settings within
it can be relaxed for compatibility. Each defaults to `true` (fully hardened);
setting one to `false` omits that key from `daemon.json` so Docker falls back
to its own upstream default for it. Disabling any of these does **not** skip
`daemon.json` deployment — the rest of the bundle still applies.

| Variable | Default | Description |
|---|---|---|
| `docker_no_new_privileges_enabled` | `true` | Sets `no-new-privileges: true`. Disable only if a legacy image relies on setuid/setgid tooling (e.g. `ping`, `sudo`, `mount`) inside the container — 🚨 disabling this widens the container-breakout / privilege-escalation attack surface |
| `docker_disable_icc` | `true` | Sets `icc: false`, disabling inter-container communication on the default bridge network. Disable only if legacy containers rely on unrestricted communication over the default bridge instead of an explicit named network — ⚠️ disabling this allows easier lateral movement between containers |
| `docker_daemon_hardening_enabled` | `true` | Umbrella toggle for the remaining hardening settings not covered above — currently `userland-proxy: false`. Disable only if you need the userland proxy for hairpin NAT (a container reaching its own published port via the host's external IP) — ⚠️ disabling this increases the root-process attack surface |

Disabling any of these logs an Ansible warning (🚨 for `no-new-privileges`,
⚠️ for the other two) on every run so the relaxed setting isn't forgotten.

## Container traffic and UFW

**UFW decides which published container ports are reachable and, optionally, where containers may connect. Docker does not get to open ports behind the firewall's back.**

### The problem

Docker writes its own iptables rules. Publishing a port (`"8080:80"`) creates a DNAT rule: a packet to host port 8080 is rewritten to `<container IP>:80` *before* the firewall filters it, and then crosses the `FORWARD` chain, not `INPUT`. UFW's ordinary rules (`ufw allow 8080`) live in `INPUT`, so out of the box UFW neither opens nor closes published ports. Every published port is reachable from the internet, whatever `ufw status` says. This is the most common Docker firewall mistake.

### The design

The role follows the [ufw-docker 🡽](https://github.com/chaifeng/ufw-docker) approach. Docker always sends forwarded traffic through a chain reserved for the administrator, `DOCKER-USER`, first, and never flushes it. The role adds a block (between `# BEGIN/END ANSIBLE MANAGED BLOCK — docker role` markers) at the end of `/etc/ufw/after.rules` and `/etc/ufw/after6.rules` that declares and fills `DOCKER-USER`. The rest of each file stays as the package ships it. From then on **UFW owns the chain**: it loads it at boot and on every `ufw reload`, and Docker leaves its contents alone.

```mermaid
flowchart TD
    IN["Packet in FORWARD<br/>(after Docker's DNAT)"] --> DU["DOCKER-USER (owned by UFW)"]
    DU -->|"reply: ESTABLISHED / RELATED"| RET["RETURN → Docker's own chains"]
    DU -->|"NEW, to a published port (ctstate DNAT)"| UF["ufw-user-forward<br/>(ufw route allow … rules)"]
    UF -->|"route rule matches container port"| ACC["ACCEPT → container"]
    UF -->|"no rule"| DENY["[UFW DOCKER BLOCK] log + DROP"]
    DU -->|"container ↔ container"| RET
    DU -->|"NEW from a container (in on docker0 / br-*)"| EG{"egress filtering<br/>Mode B?"}
    EG -->|"no (Mode A)"| RET
    EG -->|"yes: port in allow-list"| RET
    EG -->|"yes: not listed"| EDENY["[UFW DOCKER EGRESS BLOCK] log + DROP"]
```

Changes from upstream ufw-docker, all deliberate:

- **Inbound is matched by conntrack state `DNAT`** ("this is a published port"), not by private destination ranges, so route rules can only open ports Docker actually publishes.
- **No free pass for private source addresses.** Upstream returns everything from `10.0.0.0/8`, `172.16.0.0/12` and `192.168.0.0/16`, so on a cloud VPC or a LAN any neighbour reaches every published port. Here every client needs a route rule.
- **No `ACCEPT` for container-to-container traffic.** An `ACCEPT` would bypass Docker's own `icc: false` isolation, so the block returns that traffic to Docker instead.
- **Optional container egress allow-list** in the same block.

The role must run after the firewall role (UFW installed); it stops with an explanation otherwise. In `kubernetes` mode Docker does not manage iptables (`iptables: false`), so the block is removed and the CNI plugin's NetworkPolicy governs pod traffic.

### Published ports

In `compose` mode the role reads every project's normalised compose file (`docker compose config --format json`) and adds, for each port published on a non-loopback address, a UFW **route** rule for the **container** port:

```bash
# "8080:80" in the compose file becomes:
sudo ufw route allow proto tcp from any to any port 80 comment 'Compose: my-app/web (host port 8080)'
```

Route rules are evaluated after Docker's DNAT, when the packet already carries the container's address and port, so they name the container port (80), never the host port (8080). This follows ufw-docker's documentation. One consequence: a route rule for container port 80 admits *every* published port that maps to a container port 80, on any container.

- **Loopback-bound ports** (`"127.0.0.1:8090:80"`) get no rule and stay unreachable from the network. Processes on the host reach them through `OUTPUT`, which `DOCKER-USER` never sees, so a local reverse proxy or `cloudflared` → `http://localhost:…` keeps working (tested with host egress filtering on).
- **`ufw_blocked_ports`** (matched on the *host* port and protocol): no route rule is created, so `DOCKER-USER` drops the port. The block is enforced, not just documented. If a blocked host port shares its container port with an allowed one, the role prints a ⚠️ warning, because the allowed port's route rule also admits it. Bind such a port to `127.0.0.1` instead.
- **Ports Docker picks at random** (`"80"` with no host port) and projects whose compose file cannot be normalised (missing environment variables) get no rule, so they stay closed.
- Each route rule's comment ends in `[managed]`. When a port is removed from a compose file (or the project, or compose mode, goes away), the next full playbook run deletes its rule — see [Rule pruning](../firewall/README.md#rule-pruning).
- Upgrading: earlier versions added plain `ufw allow <host port>` INPUT rules ("Compose: …"). They never governed the container and open nothing, so they are left in place (UFW identifies rules by port, so deleting them automatically could remove another role's rule for the same port). Remove them by hand after checking `sudo ufw status numbered`.

Other roles that publish container ports add their own route rules (for example [bunkerweb](../bunkerweb/README.md) for container ports 8080/8443 behind host ports 80/443).

### Container egress (Mode A / Mode B)

Only when `egress_filtering_enabled: true` (`advanced.yml`). The allow-list is built from every `docker_projects[].egress_ports` entry plus every `firewall_egress_allow` entry with `process: docker_user`, and is shared by all containers (`DOCKER-USER` sees IP addresses, not projects). On an active monitoring server ([monitoring_server](../monitoring_server/README.md#egress-filtering) role) one more rule is added automatically: TCP to `monitoring_exporter_port`, from Prometheus' fixed scrape-network address **only** (a `src` limit no user entry has), so Prometheus can reach every exporter and no other container gains the port.

| Mode | When | Effect |
|---|---|---|
| A — allow all | egress filtering off, or any entry has `port: "any"` | Container egress is not restricted (Docker's defaults) |
| B — allow-list | otherwise | NEW connections from containers (in on `docker0` or `br-*`) are allowed only to the listed `proto`/`port`/`dest`; everything else is logged as `[UFW DOCKER EGRESS BLOCK]` (picked up by the firewall role's egress digest) and dropped. Replies always pass (the `ESTABLISHED,RELATED` rule comes first). |

Entry fields: `port` (number or range `8000:8100`), `proto` (`tcp`, `udp` or `any` for both), `dest` (`any`, or an IP address / CIDR, never a host name), `comment`. Host names are rejected because UFW loads these rules at boot before DNS works, and a name would stop UFW from starting. Containers' DNS lookups also pass through this filter (Docker's embedded resolver forwards them from the container's network), so list `udp`+`tcp`/53 when containers resolve external names.

### Restarts and reboots

Tested on Debian 13 and Rocky Linux 10 (molecule scenario `docker`) and openSUSE Leap 16 (by hand) with Docker 29 and UFW 0.35/0.36:

| Event | What happens to `DOCKER-USER` |
|---|---|
| Boot | `ufw.service` starts before the network and creates the chain; dockerd starts later, keeps the contents and puts its jump in front of `FORWARD` |
| Docker started before UFW | dockerd creates an empty chain; UFW fills it when it starts |
| `systemctl restart docker` | dockerd rebuilds its own chains and leaves `DOCKER-USER` untouched |
| `ufw reload` / `systemctl restart ufw` | the `:DOCKER-USER` declaration flushes the chain before refilling it, so rules never pile up; Docker's jump stays |
| `ufw disable` | published ports become **unreachable** (the chain still drops DNATed traffic and the route rules are unloaded): fail-closed |

No persistence package is involved. Earlier versions saved the chain with `iptables-persistent` (Debian/Ubuntu: `ufw` declares `Breaks: iptables-persistent`, so installing it **removed UFW**), `iptables-nft-services` (RHEL: conflicts with `ufw.service` and flushes all rules when stopped) or a custom restore unit (openSUSE). The [firewall role](../firewall/README.md) removes them from existing hosts without flushing the live rules.

### Verification

```bash
sudo iptables -S DOCKER-USER                 # the UFW-owned chain (ip6tables -S DOCKER-USER for IPv6)
sudo ufw status | grep FWD                   # route rules = published container ports allowed
sudo grep -A3 'BEGIN ANSIBLE MANAGED BLOCK' /etc/ufw/after.rules
sudo journalctl -k | grep 'UFW DOCKER'       # blocked inbound / container egress attempts
```

## ACL note

The `compose` mode uses `ansible.posix.acl` to set default ACLs on project directories. This requires the `acl` package on the target host (`apt install acl` / `dnf install acl`). Add this to the `base` role's package list.

## Post-quantum cryptography status

This role configures the Docker daemon to communicate **via Unix socket only** (`/var/run/docker.sock`). The socket uses POSIX file permissions for access control — no TLS, no asymmetric cryptography. There is no quantum-vulnerable cryptography in the current daemon configuration.

**If Docker TCP TLS is enabled in future:** Docker's TCP TLS mode uses RSA or ECDSA certificates by default (passed via `tlscert`, `tlskey`, `tlscacert` in `daemon.json`). If you enable TCP TLS, generate those certificates with **ML-DSA (NIST FIPS 204)** or a hybrid scheme when your OpenSSL version supports it, and use short validity periods (≤ 1 year).

See `PQC_ROADMAP.md` at the repository root.

## Package updates

On openSUSE, Docker is a distribution package and is updated with the other openSUSE security patches (see [above](#opensuse-the-distributions-docker-package)); this section applies to Debian/Ubuntu and the RHEL family.

Docker CE (`docker-ce`, `docker-ce-cli`, `containerd.io`, `docker-buildx-plugin`, `docker-compose-plugin`) is installed from Docker's own repository, which the distro's automatic security updates never touch. The role therefore registers these packages in `/etc/vendor-packages.d/docker.list` , and the base role's [vendor package update mechanism](../base/README.md#10-vendor-package-updates) keeps them patched according to `vendor_packages_update_policy` : by default (`auto`) they are upgraded daily and you get an email listing `old → new`; with `pinned` they are installed at the exact version in `vendor_package_versions` , held, and a weekly email tells you when a newer release exists. The linked section explains how to pin a fleet and how to bump a pin.

Auto-upgrading the engine does not interrupt your workloads: `daemon.json` sets `"live-restore": true` , so running containers keep running while `dockerd` and `containerd` restart.

## Security measures in detail

### Repository signing key verification

**Pins the fingerprint of Docker's package signing key and stops the play if the downloaded key does not match.**

Every package from the Docker repository is trusted because it is signed with Docker's GPG key. Downloading that key and trusting whatever arrives ("trust on first download") means anyone who can tamper with the download (a compromised web server or CDN, a DNS hijack, a TLS-intercepting proxy) could substitute their own key and push malicious packages that install as root. This role downloads the key to `/var/cache/repo-signing-keys/docker.asc` , checks that its primary-key fingerprint(s) exactly match `docker_gpg_fingerprints` in `vars/<Family>.yml` , and only then installs it (the apt keyring at `/etc/apt/keyrings/docker.gpg` , or `/etc/pki/rpm-gpg/RPM-GPG-KEY-docker-ce` plus the RPM database on RHEL) and adds the repository. The match is exact, so a key file with an extra key appended also fails. RHEL repositories point `gpgkey=` at the verified local file rather than a URL, so dnf never imports a key straight from the network. openSUSE uses no Docker repository, so there is no key to verify there.

| Family | Pinned fingerprint | Key | Corroborated by |
|---|---|---|---|
| Debian / Ubuntu | `9DC8 5822 9FC7 DD38 854A E2D8 8D81 803C 0EBF CD88` | Docker Release (CE deb), no expiry | previously printed in Docker's Debian/Ubuntu install docs; the current page no longer shows it |
| RHEL / Rocky / Alma | `060A 61C5 1B55 8A7F 742B 77AA C52F EB6B 621E 9F35` | Docker Release (CE rpm), no expiry | [Docker CentOS install docs 🡽](https://docs.docker.com/engine/install/centos/) |

**If the vendor rotates its key,** the play stops with a `SECURITY CHECK FAILED` message before anything is installed. Do not copy the new fingerprint from the error message, since that is exactly what an attacker would want. Inspect the downloaded key with `gpg --show-keys /var/cache/repo-signing-keys/docker.asc` , confirm the fingerprint against [Docker's install documentation 🡽](https://docs.docker.com/engine/install/) , then update `docker_gpg_fingerprints` in each affected `vars/<Family>.yml` file.

### Docker daemon hardening

**Enables no-new-privileges, disables inter-container communication, and sets resource limits in daemon.json.**

Docker's default configuration is permissive for developer convenience. This playbook configures `daemon.json` to enable `no-new-privileges` (containers cannot gain capabilities beyond what they start with), disable `icc` (inter-container communication requires explicit network configuration, preventing containers from reaching each other by default), disable the userland proxy (uses iptables directly, smaller attack surface), and set a file-descriptor ulimit. These are host-level defaults that apply to every container even if the Compose file doesn't specify them.

`daemon.json` is always deployed — this bundle as a whole cannot be turned
off. However, three settings within it are the ones most likely to cause
real compatibility friction (legacy images relying on setuid tooling,
legacy containers relying on unrestricted default-bridge networking, or
network setups relying on the userland proxy for hairpin NAT), so each has
its own toggle: `docker_no_new_privileges_enabled`, `docker_disable_icc`,
and the umbrella `docker_daemon_hardening_enabled` (covering the remaining,
less commonly contested settings). All three default to `true`. Disabling
any of them omits just that key from `daemon.json`, falling back to
Docker's own upstream default, and logs a warning on every playbook run —
see [Daemon hardening toggles](#daemon-hardening-toggles-all-modes).

[Read more 🡽](https://docs.docker.com/engine/security/)
