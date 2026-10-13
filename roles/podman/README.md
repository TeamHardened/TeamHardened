# podman role

Runs every `docker_projects` entry with **rootless Podman**, each project as its own unprivileged Linux account. It replaces the [docker role](../docker/README.md) for Compose projects, and is the default: `container_runtime` in `group_vars/all/features.yml` resolves to `podman` on every `container_mode: compose` host except the monitoring server. The design, the decisions behind it and the test results it was built from are in [docs/design/podman-plan.md](../../docs/design/podman-plan.md) .

## Why rootless Podman

On a Docker host every project runs on one daemon that runs as root, and anything that can reach `/var/run/docker.sock` can start a privileged container and take over the host. That is why project-admins get no Docker access on production hosts, and why one compromised project can reach every other project's files.

With this role:

- **Each project runs as its own account** (`ct-<project>`), with its own range of 65,536 subordinate user and group IDs. "root" inside a container is that account on the host, and every other user in the container maps into the account's range. A container escape lands in an account that owns its own project and nothing else: no other project's files, volumes or secrets, and no root.
- **No daemon, no root socket.** There is no Docker socket to steal. Each account has a private Podman API socket that only it can open.
- **Per-project egress.** Container traffic leaves the host as the project account's own process, so the firewall can tell projects apart: each project reaches only its own `egress_ports` (plus DNS). On Docker hosts the allow-list is shared by all containers.
- **No firewall bypass.** Rootless Podman writes no firewall rules. A published port is an ordinary socket, filtered by UFW like any other service. (Docker's published ports bypass UFW unless the docker role's DOCKER-USER block catches them.)
- **Project-admins can run their own project.** Because a project account cannot escalate to root, a project-admin can be given full Podman control of their project's account on production hosts (see [Project-admins](#project-admins)).

## What it creates

| Account | What it does | Egress |
|---|---|---|
| `ct-<project>` | Runs the project's containers. Owns its image store, named volumes and `podman secret`s, in a home directory only it can read (`/var/lib/podman-accounts/ct-<project>`, mode 0700). | DNS and the project's `egress_ports` only. It never pulls or builds images. |
| `ct-pull` | Downloads every image for every project and hands it over. Runs no containers. | DNS and tcp/443 (registries). |
| `ct-build-<project>` | Only for projects with a `build:` service: builds that project's images. Runs nothing else. | DNS, tcp/80 and tcp/443 (base images, package installs in `RUN` steps). |

None of these accounts can log in: no password, `nologin` shell, no SSH keys. Each gets lingering (`loginctl enable-linger`), so its systemd user manager, which owns its containers, starts at boot.

Subordinate ID ranges start at `podman_subid_base` (1,000,000,000) and come from a counter that only grows: two accounts never share IDs, and the range of a deleted account is never handed out again, because files owned by its IDs can outlive it.

## How a project starts and updates

```mermaid
flowchart LR
    R[(Registries)] -->|"tcp/443"| PULL["ct-pull"]
    PULL -->|"image archive, named by image ID"| SH["/var/lib/container-images/shared/"]
    SH -->|"podman load, ID checked by root"| P["ct-project"]
    B["ct-build-project"] -->|"its own project only"| BD["/var/lib/container-images/builds/project/"]
    BD --> P
```

`podman-project` (`/usr/local/sbin/podman-project`, run as root by systemd) never runs a container as root. It only switches between accounts:

1. **Read** the Compose file as the project account (`docker-compose config`, no network).
2. **Pull** each image as `ct-pull`. A digest-pinned reference (`image: name:tag@sha256:…`) is checked against the registry by the pull itself. **Build** `build:` services as the project's builder.
3. **Hand over** each image as an archive in its own format (OCI, or Docker's for images published that way: converting would change the image ID) and load it into the project account. Root then checks that the loaded image ID equals the ID that was pulled or built. The image ID is the hash of the image's configuration, which lists the hash of every layer, so a swapped or altered archive is refused.
4. **Run** Compose as the project account with an override file (`/etc/podman-host/overrides/<project>.json`, root-owned, readable by the account) that points each service at its verified image ID, adds `no-new-privileges`, and forbids pulls. Your Compose file is never changed.

**Why image IDs and not your digests:** `podman save` re-encodes the manifest, so the registry digest does not survive the hand-off and a `tag@sha256` reference would no longer resolve. Your digest pins still matter: step 2 enforces them.

**Updates** (`podman-auto-update.timer`, every `docker_update_interval_minutes`) work like the docker role's: `git pull --ff-only`, new images pulled and built, changed services restarted one at a time in dependency order. A service that fails its health check within `rollback_wait_seconds` is rolled back to its previous image, the failing image is **held** (not retried until a different image is published), the remaining services are left alone, and the alert email and the project's project-admins are told.

**Cleanup** keeps what a rollback could need and removes the rest. Root-owned state files (`/var/lib/container-images/state/<project>.json`) record each project's running image IDs and `podman_rollback_generations` (default 1) previous sets:

| Place | Keeps | Removed |
|---|---|---|
| Project account | running set + previous set(s), each tagged `localhost/podman-host/<project>:<id>` | right after a successful update: the set that fell out of "previous", by image ID. Never `podman image prune`: an image whose tag moved to a newer release is still the rollback target |
| Archive directories | nothing between runs | at the end of every update run: archives are a hand-off area; a rollback restarts images already in the account |
| `ct-pull` cache | every image some project runs | at the end of every update run, and daily (`podman-images-gc.timer`) |

With one generation, update N+1 removes N−1's images; N stays the rollback target until N+2 succeeds. A failed update changes nothing, so failures never delete the last good images. Updates and cleanup take the same lock, so cleanup never sees an image an update is still handing over. Volumes are never touched.

## Firewall

The role adds a block to `/etc/ufw/before.rules` and `before6.rules`, and installs `/etc/ufw/before.init`:

- **Per-account egress chains**, hooked in **first** in UFW's output chain, so a host-wide egress allowance (`firewall_egress_allow`) can never open anything for a project account. Blocked attempts are logged with the prefix `[UFW PODMAN EGRESS BLOCK]`. This applies whatever `egress_filtering_enabled` says. `egress_ports: [{port: any}]` lifts the restriction for one project.
- **Ports below 1024.** An unprivileged account cannot bind them, so each `public_ports` entry below 1024 is redirected to port + `podman_low_port_offset` (8000): 443 → 8443. The project publishes `"8443:443"` instead of `"443:443"`. The redirect target is accepted **only** for redirected traffic (`--ctstate DNAT --ctorigdstport 443`): a connection sent straight to 8443 is dropped. The redirect keeps the client's IP address, but a container on a Compose network (the default) sees Podman's gateway address instead, because rootless bridge networks forward published ports through a user-space proxy. Only a container using Podman's `pasta` networking sees the real client address; the [WAF](#the-bunkerweb-waf) uses it. Connections made on the host itself to a redirected port (`curl http://localhost/`, cloudflared) are redirected too. `before.init` adds the redirect jumps (nat PREROUTING and OUTPUT) when UFW starts and removes them when UFW stops; UFW does not flush built-in nat chains, so a jump written in `before.rules` would be duplicated on every reload.
- **Published ports are not opened automatically** (unlike the docker role). List them in `public_ports` or `peer_ports`; the firewall role opens them as normal INPUT rules.

- **WAF upstream guard.** A project behind the WAF publishes its upstream on `127.0.0.1`, which every local account could otherwise reach. Only `ct-bunkerweb`, the project's own account and root may connect to it; everyone else is refused (`WAF upstream of <project>: WAF only`).
- **The block is tested before UFW sees it.** It is rendered to `/etc/podman-host/ufw/ufw-block-v4.rules` / `-v6.rules` and loaded into a throwaway network namespace first (`/usr/local/sbin/ufw-block-validate`). A block UFW cannot load would leave the host without a firewall at the next boot.

## The BunkerWeb WAF

With `bunkerweb_enabled: true`, the WAF runs as the internal project `bunkerweb` under the account `ct-bunkerweb`, with the same image hand-off, updates and rollback as every project. Public 80/443 belong to it, and projects join it with a `waf:` section in their `docker_projects` entry instead of publishing ports themselves. Its settings, why there is no autodiscovery, and what protects each site are described in [roles/bunkerweb/README.md](../bunkerweb/README.md#bunkerweb-on-podman).

`podman-project` keeps the WAF's scheduler working when the WAF container is recreated (an image update, or a new site changing its network). The scheduler shares the WAF container's network namespace (`network_mode: service:bunkerweb`), and Podman refuses to remove a container whose namespace another one uses. So the services inside a namespace are removed first and started again in the new one. Without this, Compose failed halfway and left the WAF down. Any project can use that Compose pattern.

## Writing Compose files for a Podman host

Most Compose files run unchanged. The role checks the rest and stops with an explanation:

| Not allowed | Why | Instead |
|---|---|---|
| Publishing a port below 1024 (`"443:443"`) | An unprivileged account cannot bind it | Publish `"8443:443"` and list 443 in `public_ports` |
| `network_mode: host` | Rootless host networking shares the host's loopback, where other projects' services listen | Publish the ports it needs |
| Mounting `docker.sock` / `podman.sock` | There is no Docker socket, and the account's Podman socket would let a container start containers with any setting | Remove the mount |
| `build:` with `dockerfile_inline`, or a build context outside the project directory | The builder only reads the project's checkout | Commit a Dockerfile in the repository |

Other differences:

- **The checkout is read-only to the project.** Compose files and everything in the repository are owned by root; containers cannot write there. Keep writable data in named volumes, which live in the account's private home.
- **Keep secrets out of the repository.** The project directory is closed to other accounts (mode 2770), but files inside keep `o=rX`, because non-root users inside a rootless container read bind-mounted files through those bits. Prefer `podman secret` (a project-admin can create them with `sudo -u ct-<project> podman secret create …`) or named volumes over secrets in `.env` files.
- **Mounting the whole project directory** (`./:/app`) into a container that runs as a non-root user fails: that user cannot enter the directory (mode 2770). Mount a subdirectory instead.
- **Short image names mean Docker Hub,** as with Docker: `nginx:1.27` is `docker.io/library/nginx:1.27`. Podman is configured with Docker Hub as its only search registry, so a short name can never resolve to a look-alike image on another registry.
- **Container logs go to the journal** (rotated by journald and forwarded by the logging role). Because the project accounts are system accounts, their entries are in the system journal, which they cannot read, so `podman logs` shows nothing. Use `sudo podman-project-logs <project> [-c <container>]`: it shows only that project's entries, accepts a fixed set of options and never starts a pager (a pager run as root can open a root shell).
- **`build_network: false`** on a `docker_projects` entry runs its `RUN` steps with no network. Base images are still pulled by the builder.

## Project-admins

A project-admin assigned to a project (`docker_projects[].project_admins`) gets, on a Podman host:

```text
sudo -u ct-<project> podman ps | exec | inspect | secret …  # full Podman control of THAT account
sudo systemctl start|stop|restart podman-project-<project>.service
sudo podman-project-logs <project> [-n LINES] [-f] [-c CONTAINER] [-s SINCE]  # its container logs
```

They become that project's account, which can reach that project's containers, images, volumes and secrets, and nothing else. They cannot run commands other than `podman` as the account, cannot reach other projects, and cannot gain root. Compose file changes still go through git, reviewed by a superuser.

## Variables

All in `group_vars/all/`:

| Variable | File | Default | Meaning |
|---|---|---|---|
| `container_runtime` | features.yml | `podman` on Compose hosts, `docker` on Kubernetes nodes, `container_mode: none` and the monitoring server | `podman` selects this role (requires `container_mode: compose`) |
| `docker_projects` | features.yml | `[]` | The projects; `build_network` is Podman-only (see above) |
| `docker_update_interval_minutes` | advanced.yml | `60` | Update timer interval (shared with Docker hosts) |
| `podman_accounts_home` | advanced.yml | `/var/lib/podman-accounts` | Where the accounts' image stores, volumes and secrets live |
| `podman_subid_base` | advanced.yml | `1000000000` | First subordinate ID handed out. Never lower it on a provisioned host |
| `podman_rollback_generations` | advanced.yml | `1` | Previous image sets kept for rollback |
| `podman_low_port_offset` | advanced.yml | `8000` | Redirect target offset for public ports below 1024 |
| `podman_no_new_privileges_enabled` | advanced.yml | `true` | Add `no-new-privileges` to every service. Images that need setuid tools (ping, sudo, mount) break with it |

**Private registries:** put a registry credentials file (the format `podman login --authfile` writes) at `/etc/podman-host/registry-auth/<project>.json`, owner `root:ct-pull`, mode 0640. That project's images are then pulled with it and handed over through the project's own directory, never the shared one, so other projects cannot read them.

## Supported distributions

| Distribution | Podman | docker-compose | Notes |
|---|---|---|---|
| Debian 13 | 5.4 | distribution package (2.26) | |
| Ubuntu 26.04 | 5.7 | distribution package `docker-compose-v2` | installed without recommended packages, which would add the Docker engine |
| Rocky Linux 10 | 5.8 | upstream release, pinned and SHA-256-checked | not packaged |
| openSUSE Leap 16 | 5.4 | upstream release, pinned and SHA-256-checked | the package requires the Docker engine; the role re-enables the CPU/memory cgroup delegation SUSE's defaults turn off for user managers |

On Podman 5.4 (Debian 13, Leap 16), Podman's own `auto-update` rollback leaves a failed service down, which is why updates use `podman-project` instead.

## Not supported yet

From [docs/design/podman-plan.md](../../docs/design/podman-plan.md):

- The **monitoring server** still needs Docker (phase 3); the role refuses to run on a host in `[monitoring_server]` with `monitoring_enabled`.
- **Migrating an existing Docker host** is manual. `container_runtime` defaults to `podman`, so the playbook stops on a host that still has `docker-project-<name>` services until you either set `container_runtime: docker` (keep Docker) or migrate: stop each project and remove its service (`systemctl disable --now docker-project-<name>` and `rm /etc/systemd/system/docker-project-<name>.service`), copy its volumes (`docker run --rm -v vol:/v -v $PWD:/b busybox tar cf /b/vol.tar -C /v .`), run the playbook, then restore each volume as the project account (`sudo -u ct-<project> podman volume import <volume> vol.tar`). Remove Docker afterwards; the role warns while `docker.service` is still running.
- `auditd`, `sbom_scan`, `backup` and `crowdsec` do not yet have Podman-specific integrations (phase 3).

## Removing a project

Removing an entry from `docker_projects` and running the playbook stops the project, deletes its accounts **with their homes** (image store, named volumes, podman secrets), its unit, its firewall chain and its state. **Export the volumes you want to keep first:** `sudo -u ct-<project> podman volume export <volume> > backup.tar`.

## Files

| Path | What |
|---|---|
| `/usr/local/sbin/podman-project` | start / stop / update / gc / subid-ensure |
| `/etc/podman-host/projects.json` | project list read by `podman-project` |
| `/etc/podman-host/overrides/<project>.json` | the generated Compose override (image IDs, no-new-privileges) |
| `/var/lib/container-images/state/` | which images each project runs and keeps (root only) |
| `/var/log/podman-updates.log` | update and cleanup log |
| `/etc/containers/containers.conf.d/50-podman-host.conf` | host-wide Podman settings (journald logging, pasta) |
| `/etc/containers/registries.conf.d/50-podman-host.conf` | short names resolve on Docker Hub only |
| `/etc/ufw/before.rules`, `before6.rules`, `before.init` | the firewall block and its hook |
