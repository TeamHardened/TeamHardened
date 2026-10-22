# Plan: rootless Docker, one daemon per project

**Status:** built. Phase 1 (2026-10-19): the projects role runs Compose projects on rootless Docker. Phase 2 (2026-10-20): BunkerWeb as its own account there, as on Podman (section 7). Both tested by `molecule/projects_docker`. Phase 0 (the spike) results are in section 3. Decided (section 5): R1 (a), R2 (b), R3 none needed (nothing deployed yet), R4 (a), R5 (a).

## 1. Why

A Compose host on Docker runs every project under one daemon, `dockerd`, as root. The docker role hardens that daemon (no-new-privileges, no inter-container traffic on the default bridge, no userland proxy, egress allow-lists in `DOCKER-USER`, every use of the socket audited), but three things stay true:

- **Container root is host root.** A container escape lands as root.
- **One daemon for all projects.** Whoever reaches the socket controls every project and the host; project-admins therefore get no Docker CLI.
- **One shared ID space.** Projects are not separated by account, as Podman's `ct-<project>` accounts separate them.

Rootless Docker runs `dockerd` as an unprivileged user, inside a user namespace. One daemon per project account gives Docker hosts the isolation Podman hosts have: the same accounts, ID ranges, egress rules, image supply and project-admin scope.

## 2. Proposed design

**The podman role's per-project model, with Docker as the engine.** The podman role already runs each project through `docker-compose` against a per-account API socket, from `podman-project`, which owns accounts, ID ranges, image supply (`ct-pull` pulls, each project loads what it was handed, root checks the ID), the override (verified IDs, no pulls, no-new-privileges), updates with rollback, and cleanup. What is engine-specific is small: the `podman` CLI calls (pull, build, save, load, tag, image inspect, images, rmi) and where the socket is. Docker's CLI has an equivalent for each, and Docker image IDs survive save and load (section 3), so the hand-over check holds. So: one implementation, two engines.

Per project account, when the engine is Docker:

- a user unit `docker.service` running `dockerd-rootless.sh` under the account's lingering user manager (written by the role, not by `dockerd-rootless-setuptool.sh`, whose host pre-flight misfires where nf_tables is built in);
- `~/.config/docker/daemon.json`: `log-driver: journald`, `no-new-privileges: true`, `icc: false`, `userland-proxy: false`, and an explicit `bip` and `default-address-pools` (section 3: the default 172.17.0.0/16 collides with any host network that uses it);
- RootlessKit with **pasta** networking (`DOCKERD_ROOTLESS_ROOTLESSKIT_NET=pasta`, port driver `implicit`): the only setting that kept the client's address on all four distributions;
- dockerd's iptables stay **on**: in rootless mode they live in the account's network namespace, never in the host's (`icc: false` needs them).

Unchanged from Podman hosts, because the spike showed the same mechanics: per-account egress with `-m owner` (the account's pasta/slirp process makes the host-side connections), the low-port redirect in `before.rules` (published ports are sockets owned by the account), project-logs from the journal by `_UID`, the shared project directory and groups, `project-<name>.service`.

**Project-admins** get `sudo -u ct-<project> docker ...` for their projects, as Podman hosts give `podman`: the account's daemon reaches that project only, so the Docker CLI is no longer root-equivalent.

**What stays rootful Docker:** Kubernetes nodes (containerd for the kubelet), `container_mode: none` (Docker CE for containers managed by hand), and the monitoring server until a later phase.

## 3. Phase 0 results (2026-10-19)

**Environment:** the four distributions as privileged systemd containers on this workstation (WSL2, kernel 6.18), each with two accounts (`ct-a`, `ct-b`), disjoint 65,536-ID ranges, lingering user managers and their own rootless `dockerd`; account homes on a volume (ext4). Docker CE 29.9.1 with RootlessKit 3.3.0 from Docker's repository on Debian, Ubuntu and Rocky; Leap's own Docker 29.4.0 with RootlessKit 2.0.0.

| Test | Debian 13 | Ubuntu 26.04 | Rocky 10 | Leap 16 |
|---|---|---|---|---|
| Rootless daemon starts from a role-written user unit | ✅ | ✅ | ✅ | ✅ |
| Security options: builtin seccomp, rootless, private cgroup namespace, no-new-privileges; cgroup v2 with the systemd driver; journald logs | ✅ | ✅ | ✅ | ✅ |
| Container root is the account on the host | ✅ | ✅ | ✅ | ✅ |
| Another account cannot use the account's socket | ✅ | ✅ | ✅ | ✅ |
| Container output in the journal under the account's `_UID` (`docker logs` cannot read it back; `project-logs` can) | ✅ | ✅ | ✅ | ✅ |
| Image ID unchanged after `docker save` in one account and `docker load` in another | ✅ | ✅ | ✅ | ✅ |
| Memory, pids and CPU limits | ✅ | ✅ | ✅ | ⚠️ CPU refused: SUSE withholds the cpu controller from user managers (the podman role already restores it) |
| A published port is a socket owned by the account | ✅ | ✅ | ✅ | ✅ |
| Client address seen by the container, builtin port driver | ✅ | ✅ | ✅ | ❌ gateway (RootlessKit 2.0) |
| Client address seen by the container, pasta (`implicit`) | ✅ | ✅ | ✅ | ✅ |
| Per-account egress (`-m owner --uid-owner`): only that account's containers blocked | – | – | ✅ | – |
| Memory of one account's engine (dockerd, containerd, RootlessKit, network helper), idle with one container | 227 MB | 227 MB | 231 MB | 196 MB |

Egress was measured on Rocky only; the mechanism (the account's own network helper makes the host-side connection, owned by the account) is the same on all four, and phase 1's scenario checks it everywhere.

**Found along the way:**

- **Bridge ranges must be set.** With the default `bip` (172.17.0.0/16), an account's containers could not reach a host on that range, and port drivers that keep the client's address could not answer it: replies went into the account's own bridge. Set `bip` and `default-address-pools` to ranges no host network uses.
- **`--iptables=false` refuses `icc: false`.** Keep dockerd's iptables; they are namespaced.
- **Rocky's test image loses `newuidmap`'s file capabilities** (rpm sets them, the image layers drop them), as for Podman: a test-only fix, `setcap` in prepare.
- **Not testable here:** SELinux (Rocky), AppArmor's restriction on unprivileged user namespaces (Ubuntu 26.04; Docker ships a RootlessKit profile for it), real swap accounting. As for Podman, these are for a VM before release.

## 4. The cost

**About 200–230 MB of RAM per project**, always (measured as RSS for one daemon; with several running they share program code, and their PSS is ~110–145 MB each: REQUIREMENTS.md) (the daemon must run while its containers do), against a few MB per container for Podman. Ten projects: 2–2.3 GB. The pull and builder accounts need a daemon only while they work, so `podman-project` can start and stop theirs.

## 5. Decisions needed

- **R1. Where the code lives.** (a) Generalise the podman role into one role for rootless Compose projects, named for what it does (`projects`), with `engine: podman | docker`; the docker role keeps the rootful paths. (b) Keep the role called `podman` and give it a Docker engine. (c) A second role for rootless Docker, copying the helper. Recommended: (a); (b) misleads, (c) duplicates the security-critical code.
- **R2. Is rootful Docker still offered for Compose projects?** For images that need privileged containers, host networking or the Docker API of the whole host. (a) Yes, as an escape hatch (`docker_rootless_enabled: false`) that warns on every run. (b) No: such projects belong on a dedicated host with `container_mode: none`. Recommended: (a).
- **R3. Moving existing Docker hosts.** Their volumes live in `/var/lib/docker/volumes` and must move into each account's store, re-owned into its ID range. (a) A guided, per-project migration command (`project-migrate <name>`: stop, export each volume, import as the account, start), run by an admin. (b) Manual steps in the README, as for Docker → Podman today. (c) Automatic on the first run. Recommended: (a); (c) moves databases without anyone watching.
- **R4. The memory cost.** (a) Accept it and state it (REQUIREMENTS.md, and a warning when the projects' daemons exceed a share of RAM). (b) Make Podman the only rootless engine and leave Docker rootful. Recommended: (a); the user asked for Docker hosts hardened like Podman's.
- **R5. BunkerWeb on rootless-Docker hosts.** (a) As on Podman: its own account `ct-bunkerweb`, pasta, the low-port redirect (one model for both engines). (b) Rootful on the host network, as today. Recommended: (a).

## 6. Phases

1. **Rootless Docker engine** for Compose projects: daemons, image supply, override, updates and rollback, egress, logs, project-admins, CVE scan, backups, audit rules; a Molecule scenario on all four distributions (the podman scenario's checks, with Docker as the engine).
2. **BunkerWeb** on rootless-Docker hosts.
3. **Migration** of existing rootful Docker hosts (R3), and the monitoring server.

## 7. Phase 2: BunkerWeb on rootless Docker (2026-10-20)

The WAF runs as the internal project `bunkerweb` under `ct-bunkerweb`, as on Podman; only how it reaches the protected projects' upstreams (on the host's 127.0.0.1) differs. Podman gives the WAF container one `pasta -T` forward per upstream. Rootless Docker has no per-container pasta, so the WAF account's daemon is started with `DOCKERD_ROOTLESS_ROOTLESSKIT_DISABLE_HOST_LOOPBACK=false`: RootlessKit's pasta then maps the host's loopback to its gateway address, 10.0.2.2, and the WAF proxies to `http://10.0.2.2:<upstream_port>`. Measured on the test hosts:

- the host-side connection belongs to the account (an owner match counted it), so the existing upstream guards admit it unchanged;
- every other account's daemon keeps RootlessKit's default `--disable-host-loopback`;
- a published UDP port (HTTP/3) works through the implicit port driver;
- a connection from the host itself to 127.0.0.1:<published port> reaches the container from the gateway of its bridge network, a connection to the host's own address from that address: behind a Cloudflare tunnel, `REAL_IP_FROM` therefore adds `projects_docker_address_pool`.

**The new exposure, and its fix.** The mapping exposes the host's *whole* loopback to the WAF's containers, not just the upstreams, while the per-account chains let every account through on loopback. An account entry may now carry `loopback_only`: those ports, and DNS, are all it may reach on loopback (and on the host's own addresses, also routed over `lo`); the rest is logged and refused. The WAF's account gets its upstreams there on both engines, so a compromised WAF reaches neither CrowdSec's local API nor a project's loopback-only port. The scenario checks it from the host and from inside the WAF's network namespace.

**Found along the way:** Docker's journald log driver names each line's program (`SYSLOG_IDENTIFIER`) after the container's ID, Podman after its name; CrowdSec's BunkerWeb parser takes only programs starting with `bunkerweb`, so it read the WAF's lines and parsed none. Each account's `daemon.json` sets `log-opts.tag` to the container's name. Also, Docker's default build attestations (provenance, recording the build time) are covered by the image ID on the containerd image store, so every rebuild of an unchanged project counted as an update; projectctl builds with `--provenance=false --sbom=false`.
