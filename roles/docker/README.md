# Role: docker

Installs Docker CE, hardens the Docker daemon, and configures the host for one of three orchestration modes controlled by the `container_mode` variable.

## What this role does

1. Removes legacy Docker packages that conflict with Docker CE
2. Adds Docker's official package repository (per-distro)
3. Installs Docker CE, CLI, containerd, BuildKit, and the Compose plugin
4. Installs `container-selinux` on SELinux distros (required for Docker to run under SELinux enforcing mode)
5. Deploys a hardened `/etc/docker/daemon.json`
6. Enables and starts the Docker daemon
7. Creates the `docker-projects` group and adds admin users to the `docker` group
8. Delegates to a mode-specific sub-task file based on `container_mode`

## Supported distributions

| Distribution | Family | Notes |
|---|---|---|
| Debian 12 "Bookworm" | Debian | AppArmor |
| Ubuntu Server 26.04 LTS | Debian | AppArmor |
| Rocky Linux 9 / AlmaLinux 9 | RedHat | SELinux, requires `container-selinux` |
| openSUSE Leap 16.0 | Suse | SELinux, requires `container-selinux` |

## Deployment modes

Set `container_mode` in `group_vars/all.yml` or pass it on the command line (`-e container_mode=compose`). If it is unset when the playbook runs, you will be prompted to choose.

### `swarm` — Docker Swarm cluster node

Initializes a new Swarm (if `swarm_role: manager` and no swarm exists) or joins an existing one (if `swarm_role: worker`). Also opens the three ports required for Swarm cluster communication on UFW.

**To switch away from swarm mode:** You must manually run `docker swarm leave --force` before changing `container_mode`. The playbook cannot safely perform a swarm leave automatically.

**To rotate join tokens:**
```bash
docker swarm join-token --rotate worker
docker swarm join-token --rotate manager
```
Update `vault/secrets.yml` with the new tokens after rotation.

### `compose` — Standalone Docker Compose host

Clones each project listed in `docker_projects` into `docker_projects_dir`, creates a systemd service per project (`docker-project-<name>.service`), and sets up a periodic auto-update timer (`docker-auto-update.timer`) that pulls new images and rolls back on health-check failure.

### `none` — Docker only

Docker CE is installed and hardened, but no Swarm or Compose orchestration is configured. Appropriate for build hosts, bastion nodes, or hosts where orchestration is managed manually. To add orchestration later, change `container_mode` and re-run `--tags docker`.

## Daemon hardening (daemon.json)

All modes receive these settings:

| Setting | Value | Why |
|---|---|---|
| `log-driver` | `json-file` | Structured logs with rotation; prevents disk exhaustion |
| `log-opts.max-size` | configurable | Caps each container's log file size |
| `log-opts.max-file` | configurable | Number of rotated log files to retain |
| `live-restore` | `true` | Keeps containers running when the daemon restarts; prevents accidental downtime during Docker updates |
| `userland-proxy` | `false` | Disables the docker-proxy process (runs as root) for port forwarding; uses kernel NAT instead. Reduces root-process attack surface |
| `no-new-privileges` | `true` | Prevents setuid/setgid binaries and file capabilities inside containers from granting the process additional Linux capabilities. Mitigates container escape via privilege escalation |
| `icc` | `false` | Disables inter-container communication on the default bridge network. Containers that need to communicate must use named networks, which forces explicit network design and limits lateral movement |
| `default-ulimits.nofile` | `65536` | Raises the open-file descriptor limit for containers. Databases and web servers routinely exhaust the kernel default of 1024 |
| `storage-driver` | `overlay2` | Recommended driver for all modern kernels; efficient copy-on-write layering |
| `iptables` | `true` | Allows Docker to manage its own iptables rules for NAT and port forwarding |

**Swarm-only additions:**

| Setting | Value | Why |
|---|---|---|
| `metrics-addr` | `127.0.0.1:9323` | Exposes Prometheus metrics for Swarm cluster monitoring. Bound to loopback only — exposing to `0.0.0.0` would leak cluster topology to the network |

## Variables

All variables are defined in `group_vars/all.yml`. The role reads them from there.

### Mode selection

| Variable | Default | Description |
|---|---|---|
| `container_mode` | *(prompt)* | `swarm`, `compose`, or `none`. Unset triggers an interactive prompt |

### Swarm variables (used only when `container_mode: swarm`)

| Variable | Default | Description |
|---|---|---|
| `swarm_role` | `manager` | `manager` to initialize/manage the swarm; `worker` to join an existing one |
| `swarm_advertise_addr` | Primary IP | IP address Swarm listens on for cluster traffic |
| `vault_swarm_worker_token` | vault | Token workers use to join the swarm. Obtain from manager: `docker swarm join-token worker` |
| `vault_swarm_manager_token` | vault | Token additional managers use to join. Obtain from manager: `docker swarm join-token manager` |
| `vault_swarm_manager_addr` | vault | `host:2377` of the manager to join (workers only) |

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
```

### Daemon hardening variables (all modes)

| Variable | Default | Description |
|---|---|---|
| `docker_log_max_size` | `50m` | Max size of each container log file |
| `docker_log_max_file` | `5` | Number of rotated log files to retain |

## Firewall note

The `docker` role opens Swarm cluster ports directly via UFW when `container_mode: swarm`. This is a deliberate deviation from the convention that all firewall rules flow through the `firewall` role — co-locating the rules with the reason they are needed makes it easier to understand and audit the full impact of choosing swarm mode.

Ports opened in swarm mode, **restricted to inventory hosts only**:
- TCP 2377 — Swarm cluster management API
- TCP/UDP 7946 — Node gossip protocol
- UDP 4789 — VXLAN overlay network

The `from_ip` for each rule is derived at runtime from `hostvars[item].ansible_host` (falling back to the inventory hostname). This means Swarm cluster ports are never open to the public internet — only to the IPs explicitly listed in `inventory/hosts.ini`.

**Adding a new swarm node:** re-run the playbook against **all** swarm hosts, not just the new one. Existing nodes need their firewall updated with the new peer's IP before cluster traffic can flow.

## ACL note

The `compose` mode uses `ansible.posix.acl` to set default ACLs on project directories. This requires the `acl` package on the target host (`apt install acl` / `dnf install acl`). Add this to the `base` role's package list.

## Post-quantum cryptography status

This role configures the Docker daemon to communicate **via Unix socket only** (`/var/run/docker.sock`). The socket uses POSIX file permissions for access control — no TLS, no asymmetric cryptography. There is no quantum-vulnerable cryptography in the current daemon configuration.

**If Docker TCP TLS is enabled in future:** Docker's TCP TLS mode uses RSA or ECDSA certificates by default (passed via `tlscert`, `tlskey`, `tlscacert` in `daemon.json`). If you enable TCP TLS, generate those certificates with **ML-DSA (NIST FIPS 204)** or a hybrid scheme when your OpenSSL version supports it, and use short validity periods (≤ 1 year).

See `PQC_ROADMAP.md` at the repository root.
