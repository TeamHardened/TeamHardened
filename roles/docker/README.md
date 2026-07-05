# Role: docker

Installs Docker CE, hardens the Docker daemon, and configures the host for one of three orchestration modes controlled by the `container_mode` variable: `compose`, `kubernetes`, or `none`.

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

### `compose` — Standalone Docker Compose host

Clones each project listed in `docker_projects` into `docker_projects_dir`, creates a systemd service per project (`docker-project-<name>.service`), and sets up a periodic auto-update timer (`docker-auto-update.timer`) that pulls new images and rolls back on health-check failure.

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
| `userland-proxy` | `false` | Disables the docker-proxy process (runs as root) for port forwarding; uses kernel NAT instead. Reduces root-process attack surface |
| `no-new-privileges` | `true` | Prevents setuid/setgid binaries and file capabilities inside containers from granting the process additional Linux capabilities. Mitigates container escape via privilege escalation |
| `icc` | `false` | Disables inter-container communication on the default bridge network. Containers that need to communicate must use named networks, which forces explicit network design and limits lateral movement |
| `default-ulimits.nofile` | `65536` | Raises the open-file descriptor limit for containers. Databases and web servers routinely exhaust the kernel default of 1024 |
| `storage-driver` | `overlay2` | Recommended driver for all modern kernels; efficient copy-on-write layering |
| `iptables` | `true` | Allows Docker to manage its own iptables rules for NAT and port forwarding |

## Variables

All variables are defined in `group_vars/all.yml`. The role reads them from there.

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
```

### Daemon hardening variables (all modes)

| Variable | Default | Description |
|---|---|---|
| `docker_log_max_size` | `50m` | Max size of each container log file |
| `docker_log_max_file` | `5` | Number of rotated log files to retain |

## ACL note

The `compose` mode uses `ansible.posix.acl` to set default ACLs on project directories. This requires the `acl` package on the target host (`apt install acl` / `dnf install acl`). Add this to the `base` role's package list.

## Post-quantum cryptography status

This role configures the Docker daemon to communicate **via Unix socket only** (`/var/run/docker.sock`). The socket uses POSIX file permissions for access control — no TLS, no asymmetric cryptography. There is no quantum-vulnerable cryptography in the current daemon configuration.

**If Docker TCP TLS is enabled in future:** Docker's TCP TLS mode uses RSA or ECDSA certificates by default (passed via `tlscert`, `tlskey`, `tlscacert` in `daemon.json`). If you enable TCP TLS, generate those certificates with **ML-DSA (NIST FIPS 204)** or a hybrid scheme when your OpenSSL version supports it, and use short validity periods (≤ 1 year).

See `PQC_ROADMAP.md` at the repository root.

## Security measures in detail

### Docker daemon hardening

**Enables no-new-privileges, disables inter-container communication, and sets resource limits in daemon.json.**

Docker's default configuration is permissive for developer convenience. This playbook configures `daemon.json` to enable `no-new-privileges` (containers cannot gain capabilities beyond what they start with), disable `icc` (inter-container communication requires explicit network configuration, preventing containers from reaching each other by default), disable the userland proxy (uses iptables directly, smaller attack surface), and set a file-descriptor ulimit. These are host-level defaults that apply to every container even if the Compose file doesn't specify them.

[Read more ↗](https://docs.docker.com/engine/security/)
