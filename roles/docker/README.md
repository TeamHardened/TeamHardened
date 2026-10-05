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
| `userland-proxy` | `false` (default) | Disables the docker-proxy process (runs as root) for port forwarding; uses kernel NAT instead. Reduces root-process attack surface. Controlled by the `docker_daemon_hardening_enabled` umbrella toggle — see below |
| `no-new-privileges` | `true` (default) | Prevents setuid/setgid binaries and file capabilities inside containers from granting the process additional Linux capabilities. Mitigates container escape via privilege escalation. Controlled by `docker_no_new_privileges_enabled` — see below |
| `icc` | `false` (default) | Disables inter-container communication on the default bridge network. Containers that need to communicate must use named networks, which forces explicit network design and limits lateral movement. Controlled by `docker_disable_icc` — see below |
| `default-ulimits.nofile` | `65536` | Raises the open-file descriptor limit for containers. Databases and web servers routinely exhaust the kernel default of 1024 |
| `storage-driver` | `overlay2` | Recommended driver for all modern kernels; efficient copy-on-write layering |
| `iptables` | `true` | Allows Docker to manage its own iptables rules for NAT and port forwarding |

The three settings marked "(default)" above are individually toggle-able (see
[Daemon hardening toggles](#daemon-hardening-toggles-all-modes) below) because
they are the ones operators most commonly need to relax for compatibility
with legacy images or network setups. When a toggle is set to `false`, its
key is simply omitted from `daemon.json` — the file is always deployed and
always valid JSON, only that one setting falls back to Docker's own
upstream default (which is the pre-hardening, less restrictive behavior).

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

## ACL note

The `compose` mode uses `ansible.posix.acl` to set default ACLs on project directories. This requires the `acl` package on the target host (`apt install acl` / `dnf install acl`). Add this to the `base` role's package list.

## Post-quantum cryptography status

This role configures the Docker daemon to communicate **via Unix socket only** (`/var/run/docker.sock`). The socket uses POSIX file permissions for access control — no TLS, no asymmetric cryptography. There is no quantum-vulnerable cryptography in the current daemon configuration.

**If Docker TCP TLS is enabled in future:** Docker's TCP TLS mode uses RSA or ECDSA certificates by default (passed via `tlscert`, `tlskey`, `tlscacert` in `daemon.json`). If you enable TCP TLS, generate those certificates with **ML-DSA (NIST FIPS 204)** or a hybrid scheme when your OpenSSL version supports it, and use short validity periods (≤ 1 year).

See `PQC_ROADMAP.md` at the repository root.

## Package updates

Docker CE (`docker-ce`, `docker-ce-cli`, `containerd.io`, `docker-buildx-plugin`, `docker-compose-plugin`) is installed from Docker's own repository, which the distro's automatic security updates never touch. The role therefore registers these packages in `/etc/vendor-packages.d/docker.list` , and the base role's [vendor package update mechanism](../base/README.md#10-vendor-package-updates) keeps them patched according to `vendor_packages_update_policy` : by default (`auto`) they are upgraded daily and you get an email listing `old → new`; with `pinned` they are installed at the exact version in `vendor_package_versions` , held, and a weekly email tells you when a newer release exists. The linked section explains how to pin a fleet and how to bump a pin.

Auto-upgrading the engine does not interrupt your workloads: `daemon.json` sets `"live-restore": true` , so running containers keep running while `dockerd` and `containerd` restart.

## Security measures in detail

### Repository signing key verification

**Pins the fingerprint of Docker's package signing key and stops the play if the downloaded key does not match.**

Every package from the Docker repository is trusted because it is signed with Docker's GPG key. Downloading that key and trusting whatever arrives ("trust on first download") means anyone who can tamper with the download (a compromised web server or CDN, a DNS hijack, a TLS-intercepting proxy) could substitute their own key and push malicious packages that install as root. This role downloads the key to `/var/cache/repo-signing-keys/docker.asc` , checks that its primary-key fingerprint(s) exactly match `docker_gpg_fingerprints` in `vars/<Family>.yml` , and only then installs it (the apt keyring at `/etc/apt/keyrings/docker.gpg` , or `/etc/pki/rpm-gpg/RPM-GPG-KEY-docker-ce` plus the RPM database on RHEL (the RPM database only on openSUSE)) and adds the repository. The match is exact, so a key file with an extra key appended also fails. RHEL repositories point `gpgkey=` at the verified local file rather than a URL, so dnf never imports a key straight from the network, and zypper is told not to auto-import keys.

| Family | Pinned fingerprint | Key | Corroborated by |
|---|---|---|---|
| Debian / Ubuntu | `9DC8 5822 9FC7 DD38 854A E2D8 8D81 803C 0EBF CD88` | Docker Release (CE deb), no expiry | previously printed in Docker's Debian/Ubuntu install docs; the current page no longer shows it |
| RHEL / Rocky / Alma, openSUSE | `060A 61C5 1B55 8A7F 742B 77AA C52F EB6B 621E 9F35` | Docker Release (CE rpm), no expiry | [Docker CentOS install docs 🡽](https://docs.docker.com/engine/install/centos/) |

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
