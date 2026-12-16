# Plan: Podman as the container runtime

**Status:** decided (2026-10-12): P1–P6 and P8–P10 decided, P7 settled by [bunkerweb-plan.md](bunkerweb-plan.md). Phase 0 done (results in section 8); its findings have been folded into section 4. Phase 1 done: the `podman` role, tested on all four distributions (section 7). Phase 2 done: BunkerWeb on Podman (section 7b). Decisions are recorded in section 6. It replaces an earlier idea of running the web tier on a rootless Docker daemon.

## 1. Why

Today every project runs on one rootful Docker daemon:

- **Docker access is root.** Anyone who can reach `/var/run/docker.sock` can start a privileged container and own the host. That is why project-admins get no `docker` group on production hosts, and can only start and stop their project through scoped `sudo`.
- **Projects aren't isolated from each other.** Container UID 0 is host UID 0 unless a project opts into user-namespace remapping, and the daemon-wide `userns-remap` gives every project the *same* range.
- **BunkerWeb label autodiscovery needs the Docker API.** `bw-autoconf` reads one Docker API endpoint (`DOCKER_HOST`), so it only sees projects on that one daemon. That forces every WAF-fronted project onto one daemon, whether rootful or rootless.
- **The egress allow-list is global.** `DOCKER-USER` sees IP addresses, not projects, so one project's `egress_ports` applies to every container.

The goal is for each project to run as an unprivileged Linux account with its own user-namespace range. A container escape then lands in an account that owns nothing but that project, and project-admins can safely get real control of their own project.

## 2. Your assumptions, checked

| Assumption | Verdict | Detail |
|---|---|---|
| Podman's UID remapping can isolate each project's containers and secrets | ✅ **Yes, with one condition** | Each rootless account gets its own disjoint range in `/etc/subuid` and `/etc/subgid`. Container root maps to the account's own UID and every other container UID to that range, so one project can't read another's files, volumes or `podman secret`s (stored owner-only under the account's home). **Condition:** each *project* needs its own service account, not the project-admin's login account. Otherwise an admin assigned to two projects merges them, and the admin's SSH keys, shell history and dotfiles sit inside the blast radius. |
| Existing `docker-compose.yml` files keep working | ⚠️ **Mostly** | `podman compose` is a [thin wrapper 🡽](https://docs.podman.io/en/latest/markdown/podman-compose.1.html) that runs `docker-compose` (preferred when installed) or the Python `podman-compose` against the account's Podman API socket. `docker-compose` against Podman is the more compatible of the two. Things that will **not** carry over rootless: `network_mode: host` semantics, publishing ports below 1024, mounting `/var/run/docker.sock`, `privileged: true` and capabilities that need real host privilege. Bind-mounted data also needs re-owning into the account's UID range (`podman unshare chown`). |
| Podman parallels Kubernetes | ⚠️ **In format, not in runtime** | Podman has pods (containers that share a network namespace), runs Kubernetes YAML (`podman kube play`, Quadlet `.kube` units) and generates it from running containers (`podman kube generate`). That eases a later move to Kubernetes. But Podman is **not** a Kubernetes container runtime (CRI): kubelet still needs containerd or CRI-O, so `container_mode: kubernetes` is unaffected. |
| Redirect privileged ports in UFW `before.rules` to port + 8000 | ✅ **Works, with four corrections** | See §4.3. UFW filters the *redirected* port, so the allow rule must name 8443 and be pinned to redirected traffic only. IPv6 needs its own rule. Traffic from the host itself isn't redirected. And the listening container must use `pasta` networking, or client IPs are lost. |
| Podman lets BunkerWeb autodiscover projects across users | ❌ **No** | BunkerWeb 1.6 doesn't mention Podman, and `bw-autoconf` watches a [single `DOCKER_HOST` 🡽](https://docs.bunkerweb.io/latest/integrations/#docker-autoconf). Each rootless account has its own private API socket, so autoconf would see only its own account's containers. §4.4 replaces discovery with configuration generated from `docker_projects`, which is also safer. |

## 3. Facts from research that shape the design

- **Versions (Podman 5 everywhere).** Debian 13: 5.4.2; Ubuntu 26.04: 5.7; Rocky 10: 5.6 (10.1) / 5.8 (10.2); openSUSE Leap 16: 5.4.2. All from distribution repositories, so no vendor repo is needed (an improvement over Docker CE's).
- **Client source IPs (critical for a WAF).** Rootless containers on a **bridge network**, which Compose creates by default, publish ports through `rootlessport`, a userspace proxy that [replaces the client's address 🡽](https://www.mankier.com/7/podman-rootless) with the bridge gateway. Bans, rate limits and logs would all see one address. Containers on **`pasta`** networking (rootless Podman's default when no network is named) keep the real source IP. A `pasta`-based forwarder for bridge networks [was merged in May 2026 🡽](https://github.com/podman-container-tools/podman/pull/28478), but it is experimental and needs a passt newer than any target ships. **So:** containers that receive internet traffic and need the client IP (BunkerWeb) use `pasta`. Backends behind the WAF can stay on bridge networks, because BunkerWeb passes the client IP in headers.
- **No API daemon, no firewall bypass.** Rootless Podman doesn't write iptables or nftables rules. A published port is an ordinary socket owned by the account's `pasta` or `rootlessport` process, so UFW's INPUT chain filters it like any other service. The Docker-specific `ufw-docker` `after.rules` machinery isn't needed for rootless projects.
- **Container traffic carries the account's UID.** Outbound container connections leave through the account's own `pasta` process, so host netfilter can match them with `-m owner --uid-owner` (or `meta skuid`). This gives **per-project** egress filtering, which DOCKER-USER can't do.
- **systemd integration.** [Quadlet 🡽](https://docs.podman.io/en/latest/markdown/podman-systemd.unit.5.html) turns `.container`, `.pod`, `.network`, `.volume` and `.kube` files into systemd units. With `loginctl enable-linger`, an account's units run at boot without a login. [`podman auto-update` 🡽](https://docs.podman.io/en/latest/markdown/podman-auto-update.1.html) can update digest-moving tags and roll back to the previous image when the new one fails to start, which could replace `docker-update-rollback.sh` .
- **User namespaces widen the kernel's attack surface.** Rootless containers need unprivileged user namespaces, which have been the entry point for many local privilege-escalation CVEs. They are already on by default on all four targets (and `base` doesn't turn them off), so this isn't a regression, but it rules out ever turning them off. Ubuntu 26.04 limits them to AppArmor-profiled programs (`kernel.apparmor_restrict_unprivileged_userns=1`); Podman's packaged profile is allowed. Keep that restriction on.

## 4. Proposed design

```mermaid
flowchart LR
    I[Internet] -->|":443"| NAT["UFW before.rules<br/>REDIRECT 443→8443<br/>(80→8080)"]
    NAT -->|":8443, ctstate DNAT only"| BW["BunkerWeb<br/>account ct-bunkerweb<br/>pasta network"]
    BW -->|"127.0.0.1:20001<br/>skuid ct-bunkerweb only"| A["project A<br/>account ct-app-a<br/>own subuid range"]
    BW -->|"127.0.0.1:20002<br/>skuid ct-bunkerweb only"| B["project B<br/>account ct-app-b<br/>own subuid range"]
    A -->|"egress: -m owner ct-app-a"| E[(Internet)]
    B -->|"egress: -m owner ct-app-b"| E
    PA["project-admin<br/>(own login account)"] -.->|"sudo -u ct-app-a<br/>podman / systemctl --user"| A
```

### 4.1 One service account per project

- The `docker` role (renamed or split into `containers`, see P6) creates a system account `ct-<project>` for every `docker_projects` entry. The account has no password, no SSH login and `nologin` as its shell, plus a dedicated `/etc/subuid` and `/etc/subgid` range of 65,536 IDs. Ansible allocates the ranges deterministically and never reuses them, because reusing a range would hand an old project's leftover files to a new one.
- The project's repository is cloned to `/opt/docker-projects/<name>/` . It stays root-owned and read-only to the account (same tamper protection as today). Writable state lives in named volumes under the account's home.
- `loginctl enable-linger ct-<project>` so its user manager starts at boot.
- The account's `~/.config/containers/containers.conf` gets the same hardening as today's `daemon.json` (log rotation, `no-new-privileges`, default capability drop, seccomp default profile, pids limit).

### 4.2 Running the Compose file (P2)

Two workable options. Both keep the project repository's `docker-compose.yml` as the source of truth.

- **P2-a: `docker-compose` against the account's Podman socket.** A system unit `podman-project@<name>.service` runs `podman compose up -d` as the account (the user socket is `/run/user/<uid>/podman/podman.sock`, reachable only by that account). This is the closest to today and the most compatible. Packaging, as found in Phase 0: Debian's `docker-compose` (2.26) pulls in only the Docker *client*; Ubuntu's `docker-compose-v2` (2.40) must be installed with `--no-install-recommends`, or apt adds the whole `docker.io` engine and `containerd`; openSUSE's `docker-compose` hard-requires the `docker` engine, and Rocky has none (only EPEL's `podman-compose`). So Debian and Ubuntu use the distribution package, and Rocky and Leap get the upstream release binary, pinned and checked against its published SHA-256 (version bumps watched in CI like `ci/image-digests.lock`). Ubuntu and Leap install Compose only as a CLI plugin (`/usr/libexec/docker/cli-plugins/` and `/usr/lib/docker/cli-plugins/`), so the role calls it by that path.
- **P2-b: convert to Quadlet at deploy time.** Ansible translates the Compose file into Quadlet units (with [podlet 🡽](https://github.com/containers/podlet) or our own template) and installs them in the account's `~/.config/containers/systemd/` . This is systemd-native: per-container restart, journald logs per unit, built-in `auto-update` with rollback, and resource limits through systemd slices. The cost: a translation layer that will reject some Compose features, which must fail loudly with a clear message.

Phase 1 uses **P2-a**. Phase 0 ruled P2-b out for now: `podman auto-update` rolled a failing image back correctly on Podman 5.7 and 5.8 (Ubuntu, Rocky), but on 5.4.2 (Debian 13, Leap 16) it retagged the old image and left the service **failed and down** until a manual restart. So the project keeps its own update-and-rollback script, run as each account.

### 4.3 Ports below 1024 (P3)

Your redirect works. Exact rules, and why each part is there:

```text
# /etc/ufw/before.rules — top of file, before *filter
*nat
:PREROUTING ACCEPT [0:0]
-A PREROUTING -i eth0 -p tcp --dport 80  -j REDIRECT --to-ports 8080
-A PREROUTING -i eth0 -p tcp --dport 443 -j REDIRECT --to-ports 8443
-A PREROUTING -i eth0 -p udp --dport 443 -j REDIRECT --to-ports 8443   # HTTP/3
COMMIT
```

1. **UFW filters the port *after* the redirect.** NAT runs before the INPUT chain, so the allow rule must be for 8080/8443, not 80/443. A plain `ufw allow 8443` would also accept connections sent straight to `:8443`, which is harmless (same service) but bypasses any rule written for 443. Pin it instead to redirected traffic only: `-m conntrack --ctstate DNAT --ctorigdstport 443` in `before.rules`, so `:8443` itself stays closed from outside.
2. **IPv6 needs the same rules in `before6.rules`.** Without them, IPv6 clients reach nothing (fails closed, but confusingly).
3. **Locally originated traffic isn't redirected.** PREROUTING sees only incoming packets. A health check from the host to `https://localhost/` would need an `OUTPUT` NAT rule. The simpler fix is to point those checks at `:8443` directly.
4. **Port squatting.** Any local account can bind 8443 while BunkerWeb isn't running. That's far narrower than the `ip_unprivileged_port_start` sysctl (which opens every port ≥ 80 to every user), but still a gap during restarts. Netfilter can't match the *owner* of a listening socket on incoming traffic, and socket activation (a long-lived socket handed to the container) doesn't help because NGINX doesn't accept systemd sockets. So: `ct-bunkerweb`'s units start before any project account's, and a timer alerts when 8080/8443 is held by any other UID (`ss -ltnpH` shows the owning process). Phase 0 confirmed the owner is visible: the listening process is the account's `pasta`.

Choosing "port + 8000" as a convention is fine, but make the internal ports variables (`waf_http_port: 8080`, `waf_https_port: 8443`) and check that no `docker_projects` entry publishes them.

### 4.4 BunkerWeb without autodiscovery (P4)

Since autoconf can't see across accounts, generate BunkerWeb's configuration from the inventory instead of discovering it:

```yaml
docker_projects:
  - name: my-app
    waf:                                # new, optional
      server_names: [app.example.com]
      upstream_port: 20001              # the project publishes 127.0.0.1:20001
      settings: {}                      # extra BunkerWeb per-site settings, e.g. USE_LIMIT_REQ
```

The `bunkerweb` role renders one `MULTISITE` configuration (BunkerWeb's [Linux/variables mode 🡽](https://docs.bunkerweb.io/latest/integrations/#linux)) and reloads it on change.

What this buys:

- **No container API access anywhere in the WAF tier.** No socket, no socket proxy, no `bw-autoconf`, and no database required. The earlier role's problems disappear rather than being mitigated: a Docker socket mounted into the scheduler for no use, label autodiscovery that BunkerWeb 1.6 no longer ran, and the socket proxy that would have fixed it while exposing every project's environment-variable secrets through container inspection.
- **A project can't hijack another project's hostname.** With labels, any project repository could claim `bunkerweb.SERVER_NAME=shop.example.com`. Here, hostnames come from inventory that only superusers edit.
- **Backends can't be reached around the WAF.** Each project publishes its upstream on `127.0.0.1:<port>`. Loopback is reachable by every local account, so the firewall role adds `meta skuid` (owner) rules that let only `ct-bunkerweb` connect to WAF upstream ports. BunkerWeb runs on `pasta` with one outbound forward per upstream (`--network pasta:-T,20001,-T,20002`): the container connects to its own `127.0.0.1:20001`, and `pasta` opens the matching connection on the host's loopback **as `ct-bunkerweb`**, which the owner rule matches. Phase 0 found that `host.containers.internal` does *not* reach the host's loopback (it maps to a link-local address), so `-T` is the mechanism. The BunkerWeb unit is re-rendered when an upstream port is added.

The loss: projects no longer join the WAF by editing their own Compose labels; a superuser adds `waf:` in `features.yml` . That's the same review path as `public_ports` today.

### 4.5 Per-project egress (replaces DOCKER-USER for rootless)

`egress_ports` becomes per project as the field name always implied: rules in UFW's `after.rules` match `-m owner --uid-owner ct-<project>` and allow only that project's listed ports. Everything else from that UID is rejected and logged. Containers' DNS goes through `pasta` to the host resolver, so `udp/53` must be allowed for every project account. Image pulls would also run as the account (Phase 0 found a project's own egress rule blocked its `podman pull`), and registries sit behind CDNs with changing addresses, so pulling needs `tcp/443` to anywhere. **No project account pulls;** a shared pull-only account does it for them (§4.6), so project accounts never get open egress.

### 4.6 Image supply: one shared pull-only account (P8)

```mermaid
flowchart LR
    R[(Registries)] -->|"tcp/443, verified by digest"| PULL["ct-pull<br/>pulls only, runs no containers"]
    PULL -->|"podman save (image archive)<br/>named by image ID"| SH["/var/lib/project-accounts/.images/shared/<br/>ct-pull:ct-images 2750"]
    PULL -->|"images that needed credentials"| PRIV["/var/lib/project-accounts/.images/ct-app/<br/>ct-pull:ct-app 2750"]
    SH -->|"podman load + ID check"| A["ct-app<br/>DNS-only egress"]
    SH --> B["ct-other<br/>DNS-only egress"]
    PRIV --> A
```

- **`ct-pull`** is the only account with registry egress (`tcp/443`, plus DNS). It has a subordinate ID range (unpacking layers needs one) but runs no containers. Its storage is a cache; nothing is ever started from it.
- **The update script runs as root** and only switches between accounts, so no account needs rights over another. For each project:
  1. `docker-compose config --images`, as the project account, lists the images (no network needed).
  2. `ct-pull` pulls each one. A digest-pinned reference is verified against the registry by the pull itself.
  3. `ct-pull` saves each image as an archive in the image's own format (OCI or Docker; Phase 1 found that `--format oci-archive` converts Docker-format images and changes their ID) named by its image ID (the content hash of its configuration), and root records the expected IDs in a root-owned file.
  4. The project account loads the archives and root checks that each loaded image ID matches. A mismatch stops the update with an alert, so a tampered archive is never started.
  5. Root writes `images.override.yml`, which sets each service's `image:` to its verified ID, and runs `docker-compose -f <compose file> -f images.override.yml up -d --pull never`.
  6. If the health check fails, the previous override file is restored. Rollback is "start the previous IDs", which are still in the account's storage.
- **Why an override file:** saving re-encodes the manifest, so the *registry* digest doesn't survive the hand-off (Phase 0: `sha256:66a6…` came back as a different digest on each distribution) and a `tag@sha256` reference in the Compose file no longer resolves. The image ID does survive, so it is what gets run. The project's Compose file stays unchanged and its digest pins stay meaningful, because step 2 checks them.
- **Shared archive directory (your suggestion).** Public images go to `/var/lib/project-accounts/.images/shared/` (`ct-pull:ct-images`, mode 2750, files 0640), named by image ID, so an image used by several projects is stored once. Every project account is in `ct-images`; no project account can write, replace or rename an archive (Phase 0 checked all three). Integrity doesn't depend on the directory, because every load is ID-checked.
- **Exception: private images.** An image pulled with registry credentials goes to that project's own directory (`ct-pull:ct-<project>`, 2750), so a project's private image is never readable by other projects. Registry credentials live in per-project auth files readable by `ct-pull` only.
- **The saving is in archives only.** Each account still unpacks its own copy into its own storage, because rootless accounts can't share loaded layers. Cleanup is described below.
- **Cleanup: what each place keeps, and when the rest goes.** All state lives in root-owned files under `/var/lib/project-accounts/.images/state/<project>.json`: the `current` image IDs and up to `container_rollback_generations` (default 1) `previous` sets. These files are the only source of truth; nothing is deleted by age alone.

  | Place | Keeps | Removed when |
  |---|---|---|
  | Project account's storage | the IDs in its `current` and `previous` sets | right after an update passes its health check, the set that just fell out of `previous` is removed with `podman image rm` by ID (no `--force`, so an image still used by a container is kept and logged). Phase 2 dropped the planned `podman image prune`: it deletes every untagged image, including a rollback target whose tag moved to a newer release; kept images are tagged `localhost/podman-host/<project>:<id>` instead |
  | Archive directories (shared and per-project) | only archives an update in progress still has to load | at the end of each update run. Archives are a hand-off area, not storage: a rollback restarts images already in the account's storage, so it never needs an archive |
  | `ct-pull`'s storage (the download cache) | every ID in any project's `current` set | by the nightly sweep below; an image another project still runs is never removed |

  - **The sweep** (a daily timer, plus the end of every update run) builds the union of all projects' state files and removes anything in `ct-pull`'s storage or the archive directories that isn't in it. Archives younger than one hour are skipped, which covers a run that has saved an archive but not yet loaded it.
  - **Races:** updates and the sweep take the same lock (`flock` on `/run/podman-project.lock`), so a sweep never runs while an update is between "saved" and "recorded". (Phase 1 dropped the planned `pending` marker: with the lock it protected nothing.)
  - **"Moving ahead":** with the default of one generation, update N+1 succeeding removes N−1's images from that account. N stays as the rollback target until N+2 succeeds. A failed update rolls back and changes nothing, so a run of failures never deletes the last good set.
  - **Removing a project** from `docker_projects` deletes its account (its storage goes with its home directory) and its state file. The next sweep then removes its private archive directory and any cached images only it used.
  - **Volumes are never touched.** They hold data, not images; removal follows `docker_projects` removal rules as today.
  - **Visibility:** every removal is logged to the journal (`SyslogIdentifier=container-images-gc`), and a removal that fails is a warning, not a stop. node_exporter's existing disk-usage alerts catch any growth the sweep misses.
- **Images built from a Compose `build:` section (decided 2026-10-12).** A build runs the project's own `RUN` steps, which is project-controlled code, so it must never run as `ct-pull`: that account has open egress and writes the shared archive directory, so a hostile Dockerfile there could poison every project's images, and the ID check would not notice, because it trusts the IDs `ct-pull` reports. Instead, each project with a `build:` section gets a **builder account** `ct-build-<project>` (own subordinate ID range, no login, runs nothing after the build):
  1. `ct-pull` pulls the base images named in the Dockerfiles' `FROM` lines and hands them over as usual, so the builder needs no registry access for them.
  2. The builder runs `podman build --pull=never` from the project's read-only checkout. Its egress is closed except during a build, when it gets `tcp/80,443` (package installs in `RUN` steps need it). A project that builds without network sets `build_network: false`, and the build runs with `--network=none`.
  3. The result is saved as an archive into **that project's private directory only** (never the shared one), ID-checked by root and loaded into the runtime account as any other image.
  4. The builder's storage follows the same cleanup rules as `ct-pull`'s cache, limited to its own project.

  What this keeps: the runtime account never gets registry or build-time egress. Build code can't touch other projects' images, the runtime account's volumes, or its secrets (the builder can't read them). Residual risk: a build has temporary web egress, which is inherent to building images that install packages, and it's confined to the account that only produces that project's own image.
- **Residual risk:** `ct-pull` is trusted with every project's images. To poison one, an attacker needs an exploit in Podman's pull path (manifest and layer handling, before or while digests are checked). Mitigations: it runs nothing, accepts no connections, its only egress is 443/DNS, auditd watches its storage and the archive directories, and the ID check catches any archive that doesn't match what was pulled.
- **Group changes need a user-manager restart.** Membership in `ct-images` is read when the account's user manager starts, so the role restarts `user@<uid>.service` when it adds an account to the group.

### 4.7 Project-admins (P5)

Because the account owns only its project, a project-admin can be given real control of it on production hosts, which isn't safe today:

- `sudo -u ct-<project> podman …` and `sudo -u ct-<project> systemctl --user …` (via `machinectl shell` or `XDG_RUNTIME_DIR` set by a wrapper), scoped to their assigned projects in `sudoers`.
- They can read logs, exec into containers, inspect and rotate the project's `podman secret`s. They still can't change the Compose file outside git, keeping today's review path.
- `unsafe_dev_server` loses most of its reason to exist: the "docker group is root" warning and banner go away for Podman hosts.

### 4.8 Everything else that touches Docker

Ported in Phase 3. Each needs a per-account view, because there's no single daemon to ask:

| Role | Today | With Podman |
|---|---|---|
| `auditd` | watches `docker.sock`, `/usr/bin/docker` | watch `/usr/bin/podman`, `/etc/containers/`, `/etc/subuid`, `/etc/subgid`, each account's Quadlet directory |
| `falco` | container metadata from Docker | Podman support of the container plugin **unverified** (spike) |
| `sbom_scan` | `docker ps` / Trivy on images | loop over project accounts; Trivy's `--image-src podman` per account |
| `backup` | restarts `docker-project-*` | stop/start the account's units; back up named volumes with `podman volume export` |
| `crowdsec` | reads container logs | journald per unit (Quadlet) or Podman's `k8s-file` logs under each home |
| `monitoring_server` | own Compose stack on Docker | **Done** (2026-12-14 to 12-16): three projects, one account each, linked on loopback or over the VPN, or run at an outside site; self-scrape and egress by owner match ([monitoring-podman-plan.md](monitoring-podman-plan.md)) |
| `docker` update/rollback | `docker-update-rollback.sh` | `podman auto-update` (P2-b) or the existing script run per account (P2-a) |
| `container_mode: kubernetes` | Docker CE's containerd | unchanged: keeps containerd; Podman not involved |

## 5. Phased rollout

1. **Phase 0: spike (report only, time-boxed).** On Debian 13, Ubuntu 26.04, Rocky 10 and Leap 16 systemd containers or VMs, measure: source IP through `pasta` with a REDIRECT in front; `host.containers.internal` from `pasta` to a loopback-published backend and the UID netfilter sees; `--uid-owner` egress matching for container traffic; the conntrack-pinned 8443 rule; `docker-compose` against a rootless socket for the repo's own `docs/` example stacks; SELinux (`:Z` on Rocky/Leap) and AppArmor (Ubuntu userns restriction); Falco's container plugin with Podman.
2. **Phase 1: runtime behind a switch.** `container_runtime: docker | podman` (P6). Per-project accounts, subuid allocation, lingering, hardened `containers.conf`, project units, firewall (§4.3, §4.5), project-admin sudo (§4.7), the pull-only account and image hand-off (§4.6), molecule scenario.
3. **Phase 2: BunkerWeb on Podman** with generated configuration (§4.4).
4. **Phase 3: the other roles** (§4.8) and a migration guide for existing Docker hosts (stop project, export volumes, `podman unshare chown`, import).
5. **Phase 4: decide on Docker's future** once Podman has run in production for a while.

## 6. Decisions (2026-10-12)

- **P1: rootless, one service account per project.** Rejected: rootful Podman with `--userns=auto` (root-run, netavark bypasses UFW as Docker does, and project-admins couldn't safely drive it).
- **P2: `docker-compose` against the account's Podman socket** for Phase 1. Quadlet translation is evaluated in Phase 0.
- **P3: UFW REDIRECT 80→8080 / 443→8443**, accepted only as redirected traffic (`--ctstate DNAT --ctorigdstport`), in both `before.rules` and `before6.rules`. Rejected: the `ip_unprivileged_port_start` sysctl.
- **P4: BunkerWeb configuration generated from `docker_projects[].waf`.** Projects no longer self-register by label.
- **P5: project-admins get full Podman control of their own project's account** on production, through scoped `sudo -u ct-<project>`.
- **P6: both runtimes behind `container_runtime: docker | podman`.** Kubernetes mode keeps Docker's containerd.
- **P8: images come from one shared pull-only account** (§4.6). Project accounts get DNS-only egress plus their own `egress_ports`; public images are shared through one content-addressed archive directory, private images through per-project ones. Rejected: opening 443 per project while it pulls.
- **P9: Compose `build:` runs in a per-project builder account** `ct-build-<project>`, with base images from `ct-pull`, egress only during builds (or none with `build_network: false`), and output only to the project's private archive directory (§4.6). Rejected: building as `ct-pull`, which would run project code in the account trusted with every project's images.
- **P7: settled by [bunkerweb-plan.md](bunkerweb-plan.md) (2026-10-12).** Docker hosts don't get BunkerWeb's label autodiscovery behind a read-only Docker socket proxy; their sites come from `waf:` sections, as on Podman hosts.
- **P10 (2026-10-13): Podman is the default runtime.** `container_runtime` resolves to `podman` on `container_mode: compose` hosts and to `docker` where Podman cannot run yet: Kubernetes nodes, `container_mode: none` and the monitoring server (until phase 3). A host that still has `docker-project-<name>` services stops in the playbook's pre_tasks, before any role changes it, until `container_runtime: docker` is set or its projects are migrated. Rejected: a plain `podman` default (Kubernetes, `none` and monitoring hosts would all need a manual override) and a warning only (Podman projects would start beside the running Docker ones, on the same ports). Not yet covered on Podman hosts: `sbom_scan` (§4.8).
- **P11 (2026-11-01): one setting, `container_platform: podman | docker | kubernetes | docker_root`,** replaces `container_mode` and `container_runtime`: of their six combinations only four meant anything, and the engine setting was silently ignored off Compose hosts. The names above are kept as they were decided.

## 7. Phase 1 as built (2026-10-12)

The `podman` role ([roles/projects/README.md](../../roles/projects/README.md)) implements §4.1–4.7. The molecule `podman` scenario passes on Debian 13 and Rocky 10 (CI) and, by hand, on Ubuntu 26.04 and openSUSE Leap 16. Still to check on real VMs before production use: the IPv6 redirect, SELinux enforcing, Ubuntu's AppArmor user-namespace restriction, memory limits on Leap's own kernel, and the start order at boot. Where it differs from the text above, and why:

- **Builders pull their own base images.** P9 planned for `ct-pull` to fetch the `FROM` images. The builder already needs tcp/443 for package installs in `RUN` steps, so fetching bases through `ct-pull` would add a Dockerfile parser without closing anything. `build_network: false` removes network from the `RUN` steps only.
- **Per-project egress is always enforced** on Podman hosts, whatever `egress_filtering_enabled` says (that switch keeps its meaning for the host itself). `egress_ports: [{port: any}]` lifts it for one project.
- **Published ports are not opened automatically** (the docker role opens them with route rules). A rootless published port is an ordinary socket, so it is opened by `public_ports` or `peer_ports` like any host service.
- **The project directory is closed to other accounts** (mode 2770, plus a read ACL for the project's own accounts). Files inside keep `o=rX`, because non-root users inside a rootless container read bind-mounted files through those bits. Docker hosts are unchanged.
- **The redirect jump lives in UFW's `before.init`**, not in `before.rules`: UFW never flushes the built-in nat `PREROUTING` chain, so a jump written there was duplicated on every reload (tested). The filter hooks use `-I` into UFW's own chains, which UFW recreates on reload, and stay single.
- **Host networking, engine-socket mounts and published ports below 1024 are refused** with an explanation.
- **BunkerWeb and the monitoring server are refused** on Podman hosts until phases 2 and 3.

Found and fixed while testing (molecule `podman` scenario):

- **Archive format.** `podman save --format oci-archive` converts an image published with Docker's v2 manifest and rewrites its configuration, so its ID changed and the integrity check refused a genuine image (busybox 1.34). Archives are now written in each image's own format.
- **Files git rewrites.** The docker role's default ACLs on the project directory were copied after it was closed to 2770, so their "other" entry was `---`, and default ACLs override the umask: a Compose file changed by an update became unreadable to its own project. The top directory now has a default "other" entry of `r-x` (new files only); `git pull` also runs with umask 022.
- **IPv6 chain names.** UFW's IPv6 chains are `ufw6-before-*`; hooking `ufw-before-*` made `ufw reload` fail. Because a block UFW cannot load would leave the host without a firewall at the next boot, the block is now rendered to a staging file and loaded into a throwaway network namespace before it is written (`iptables-restore --test` only parses, and accepted the broken block).
- **Failure emails** (also on Docker hosts): systemd expanded `${PROJECT}` in the notifier's `ExecStart=` before bash ran, so the subject was empty. Both notifier units now escape `$` and `%`.
- **Exit status.** `podman-project update` now exits non-zero when any project's update fails, so the timer unit shows as failed.

## 7b. Phase 2 as built: BunkerWeb on Podman (2026-10-12)

The WAF runs as the podman role's internal project `bunkerweb` (account `ct-bunkerweb`), as §4.4 planned; the bunkerweb role validates `docker_projects[].waf` and renders the Compose file and secrets ([roles/bunkerweb/README.md](../../roles/bunkerweb/README.md#on-your-runtime)). Checked before building it: `docker-compose` passes `network_mode: "pasta:-T,<port>"` and `network_mode: "service:<svc>"` through Podman's Docker API (Podman 5.4, Compose 2.26), and BunkerWeb 1.6.15 runs rootless with all capabilities dropped, proxies a loopback upstream, and blocks an XSS probe.

- **Sites from the inventory:** `waf: {server_names, upstream_port, settings}`; multisite settings on the scheduler, `DISABLE_DEFAULT_SERVER`, no container-engine socket anywhere.
- **Networking:** the WAF container on `pasta` (real client addresses) with one `-T` forward per upstream; the scheduler joins its namespace, and the API listens on loopback only.
- **Firewall:** public 80/443 (tcp, and udp for HTTP/3) redirected to 8080/8443, also for connections made on the host (nat OUTPUT, for cloudflared); each upstream's loopback port accepts only the WAF, the project and root; WAF egress is DNS + tcp/443.
- **Images:** pinned by digest (`roles/bunkerweb/vars/main.yml` + `ci/image-digests.lock`).
- **The admin UI** came later, with the database option ([bunkerweb-plan.md](bunkerweb-plan.md)): it needs `bunkerweb_database: mariadb` or `external`.

Found and fixed while testing:

- **Digest-pinned images could not be handed over.** An archive saved by name records the registry digest, which no longer matches the re-encoded manifest, so `podman load` refused it. Archives are now saved by image ID, and root tags each loaded image.
- **Cleanup could delete a rollback target.** `podman image prune` removes every untagged image, and an image whose tag moved to a newer release is untagged while it is still the rollback target. It is no longer used; images are removed by ID only, and an image with several names is untagged first (rmi by ID refuses it without `--force`, which would also remove containers).
- **Shared network namespaces.** Podman refuses to remove a container whose network namespace another container uses, so a change to the WAF's network (a new site) made Compose fail halfway, with the WAF container already removed: the WAF was down. `podman-project` now removes the services inside a namespace (`network_mode: service:<svc>`, like the WAF's scheduler) before every start and before an update recreates their parent, and starts them again inside the new namespace. Recovering after the failure instead is not safe: Compose 2.40 leaves a half-renamed copy of the parent and starts that.
- **Container logs for project-admins.** The project accounts are system accounts, so their containers' journald output is in the system journal, which they cannot read: `podman logs` printed nothing. A root helper, `podman-project-logs <project>`, shows one project's entries (`_UID=<account>`) with a fixed set of options and no pager, through a scoped sudo rule. (Rejected: the `systemd-journal` group, which reads every log on the host; and the `k8s-file` log driver, which takes container logs out of the journal and the central log pipeline.)
- **A project that cannot start no longer passes converge.** `state: started` accepted a unit waiting for its automatic retry; the role now waits until every project unit is active.
- **Archives left by an interrupted run** are replaced by a fresh save if they do not load or match, instead of failing every retry.

## 8. Phase 0 results (2026-10-12)

**Environment:** the four distributions ran as privileged systemd containers on this workstation (WSL2, kernel 6.18), each with three rootless accounts (`ct-bw`, `ct-app`, `ct-other`) and distinct 65,536-ID subordinate ranges. The client was a separate container. Because the kernel is WSL's, nothing here tests each distribution's own kernel, SELinux enforcement or Ubuntu's AppArmor user-namespace restriction (see "Still needs a VM").

| Test | Debian 13 (5.4.2) | Ubuntu 26.04 (5.7.0) | Rocky 10 (5.8.2) | Leap 16 (5.4.2) |
|---|---|---|---|---|
| Listener on `pasta` sees the real client IP | ✅ | ✅ | ✅ | ✅ |
| Listener on a bridge network (`rootlessport`) sees the client IP | ❌ gateway | ❌ gateway | ❌ gateway | ❌ gateway |
| REDIRECT 443→8443 keeps the client IP; direct `:8443` dropped by the `--ctstate DNAT --ctorigdstport 443` pin | ✅ | ✅ | ✅ | ✅ |
| Published ports are sockets owned by the account (`pasta`/`rootlessport`), not root | ✅ | ✅ | ✅ | ✅ |
| `pasta -T` reaches a loopback-bound upstream as the WAF account; owner rules reject other accounts, their containers and root | ✅ | ✅ | ✅ | ✅ |
| `host.containers.internal` reaches the host's loopback | ❌ | ❌ | ❌ | ❌ |
| Per-account egress (`-m owner --uid-owner`): only that account's containers blocked | ✅ | ✅ | ✅ | ✅ |
| Hardened Compose file via `docker-compose` on the account's socket (custom network, health-gated `depends_on`, file secret, named volume, `read_only`, `cap_drop: ALL`, `no-new-privileges`, pids/CPU limits) | ✅ | ✅ | ✅ (upstream binary) | ✅ after delegation drop-in |
| Memory limit applied | ✅ | ✅ | ✅ | ⚠️ not testable: WSL has no swap accounting, which Leap's `runc` requires |
| Container root is the account's UID on the host | ✅ | ✅ | ✅ | ✅ |
| Quadlet unit under the account's lingering user manager | ✅ | ✅ | ✅ | ✅ |
| `podman auto-update` rolls back an image that fails to start | ❌ unit left failed | ✅ | ✅ | ❌ unit left failed |

**Platform requirements Phase 1 must handle:**

- **openSUSE Leap 16 clears cgroup delegation for user managers.** `systemd-default-settings` ships `user@.service.d/20-defaults-SUSE.conf` with an empty `Delegate=`, so rootless containers get only the `pids` controller and any CPU or memory limit fails. The role installs `/etc/systemd/system/user@.service.d/90-podman-delegate.conf` with `Delegate=pids memory cpu`.
- **Leap 16 has no `crun`**, only `runc`, which needs swap accounting (`memory.swap.max`) for memory limits. Real Leap kernels have it; a Leap VM must confirm.
- **`newuidmap`/`newgidmap` need their file capabilities** (Rocky, Leap) or setuid bit (Debian, Ubuntu). In the test container rpm couldn't set them (`rpm -V shadow-utils` showed `P`). The role checks them and fails with an explanation, because rootless Podman can't start without them.
- **Compose packaging** differs per distribution (§4.2), including two packages that would silently install the Docker engine.
- **Falco** supports Podman ≥ 4 and by default reads every user's rootless socket at `/run/user/<uid>/podman/podman.sock` ([plugin docs 🡽](https://github.com/falcosecurity/plugins/tree/main/plugins/container)), so each account keeps its `podman.socket` enabled.

**Still needs a VM (one per distribution) before Phase 1 is merged:** IPv6 redirect in `before6.rules`; SELinux enforcing with `:Z` volume labels (Rocky, Leap); AppArmor's unprivileged user-namespace restriction (Ubuntu); memory limits on Leap's real kernel; lingering accounts starting at boot in the right order.

**Image hand-off (P8), Debian 13 and Rocky 10:** with the project's egress closed except DNS, the project couldn't pull; `ct-pull` pulled by digest, saved an OCI archive, and the project loaded it with the same image ID (`30ecbe150909` on both). A digest-pinned Compose reference did **not** resolve after loading (manifest re-encoded), and the image-ID override file started the service healthy. A tampered archive (another image under the same tag) loaded with a different ID, so the ID check catches it, and the digest-pinned reference failed closed. In the shared directory, two project accounts loaded the same archive with matching IDs, and an account outside `ct-images` couldn't read it; no project account could write, replace or rename an archive.
