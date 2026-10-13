# Plan: least-privilege and rootless BunkerWeb

**Status:** draft for review — nothing implemented. Decisions needed are marked **D1–D5**.

## 1. Why — what the current role actually does

The role deploys BunkerWeb **1.6.x** (`bunkerweb_version: "1"`, latest 1.6.15), but its design follows the older **1.4**-era model. Checked against the 1.6.15 source and docs:

| # | Finding | Impact |
|---|---|---|
| F1 | `bw-scheduler` mounts `/var/run/docker.sock`, but the 1.6 scheduler makes **no Docker API calls** (it only reads Docker *secrets* from `/run/secrets`) | Root-equivalent host access granted for zero benefit — a scheduler compromise is a host compromise |
| F2 | There is no `bw-autoconf` container, no `AUTOCONF_MODE`, no `MULTISITE`, no shared database | The label autodiscovery the role's README promises (`bunkerweb.*` labels on `bw-services`) **does not run** in 1.6 |
| F3 | The compose comment says the `:ro` socket mount "prevents starting/stopping Docker resources" | False: `:ro` protects the socket *file*, not the Docker API — any API call, including creating a privileged container, still works |

The [1.4 notes 🡽](https://docs.bunkerweb.io/1.4/integrations/#docker-autoconf) you referenced describe two containers (BunkerWeb + autoconf with a direct socket mount) and the rootless socket path. The [1.6 autoconf docs 🡽](https://docs.bunkerweb.io/latest/integrations/#docker-autoconf) keep the rootless note but change the architecture: a separate scheduler, a shared database, and the Docker socket reached **only through a socket proxy**.

## 2. Goal

1. No BunkerWeb container holds root-equivalent Docker access.
2. Label autodiscovery works, so projects join the WAF by adding `bunkerweb.*` labels.
3. Optionally, the whole web tier runs on a **rootless** Docker daemon, so even the socket proxy and every WAF-fronted container are unprivileged on the host.

These are two independent layers. Layer A is valuable on its own and is a prerequisite for Layer B.

## 3. Layer A — 1.6 autoconf with a read-only socket proxy (works on rootful or rootless Docker)

```mermaid
flowchart LR
    I[Internet / cloudflared] -->|80/443| BW[bunkerweb<br/>UID 101, :8080/:8443]
    BW -->|bw-services| APP[project containers<br/>bunkerweb.* labels]
    SCH[bw-scheduler<br/>no socket] -->|bw-universe| BW
    AC[bw-autoconf] -->|bw-universe| BW
    AC -->|"bw-docker (internal)<br/>tcp:2375, GET only"| PX[bw-docker<br/>socket proxy]
    PX -->|docker.sock| D[(Docker daemon)]
    SCH -->|"bw-db (internal)"| DB[(MariaDB)]
    AC -->|bw-db| DB
    UI[bw-ui<br/>127.0.0.1 only] -->|bw-db| DB
```

Changes:

- **Remove the socket from `bw-scheduler`** (fixes F1).
- **Add `bw-autoconf`** with `AUTOCONF_MODE=yes` and `DOCKER_HOST=tcp://bw-docker:2375`, plus `MULTISITE=yes` on the scheduler and the `bunkerweb.INSTANCE=yes` label on the BunkerWeb container (fixes F2).
- **Add `bw-docker`**, a [`tecnativa/docker-socket-proxy` 🡽](https://github.com/Tecnativa/docker-socket-proxy) container that is the **only** holder of the socket:
  - Only `CONTAINERS=1` is enabled beyond the proxy's defaults (`EVENTS`, `PING`, `VERSION`), and `POST` is off, so the proxy allows `GET`/`HEAD` only. Autoconf can watch and inspect containers but cannot create, start, exec into or delete anything.
  - Pinned to the release **v0.5.0** (BunkerWeb's example uses the mutable `:nightly` tag, which our supply-chain policy forbids) and added to `ci/image-digests.lock`'s scope via the role's version vars.
  - Hardened: `read_only: true`, `cap_drop: [ALL]`, `no-new-privileges`, and attached only to `bw-docker`, which is `internal: true` (no route out, reachable only by `bw-autoconf`).
- **Add `bw-db` (MariaDB)**: autoconf requires a database shared by the scheduler, autoconf and UI. Password in vault (`vault_bunkerweb_db_password`); its own `internal: true` network, never on `bw-universe` or `bw-services`.
- **Correct every comment and README claim** about the socket (fixes F3, REVIEW-FINDINGS High #5).

**Residual risk — must be documented, and decided (D1):** `GET /containers/{id}/json` returns each container's full configuration, **including environment variables**. A compromised `bw-autoconf` (or proxy) can therefore read every other project's env-var secrets, though it can no longer escalate to root. Mitigations: prefer file-based secrets (Docker secrets / mounted files) over environment variables in project compose files, and scope discovery with autoconf's `NAMESPACES` setting where useful.

**D1.** Accept the env-var exposure with documentation, or additionally require WAF-fronted projects to use file-based secrets (enforced by a check in the docker role)?

## 4. Layer B — the web tier on a rootless Docker daemon

The 1.4 and 1.6 docs both note that, in rootless mode, the socket mount becomes `$XDG_RUNTIME_DIR/docker.sock:/var/run/docker.sock:ro`. That one line hides the real design questions, because **autodiscovery only sees containers on the same daemon** and a rootless daemon has its own isolated network namespace.

**D2. Which containers move to rootless?**

| Option | Shape | Autodiscovery | Isolation | Notes |
|---|---|---|---|---|
| **B1 — one rootless web tier** | A dedicated unprivileged user (e.g. `bwdocker`) runs one rootless dockerd hosting BunkerWeb **and every WAF-fronted project** | ✅ works (same daemon) | Web tier ≠ host root; projects within the tier are *not* isolated from each other | Smallest change to how projects are written |
| B2 — per-project rootless daemons | Each project gets its own rootless dockerd | ❌ — BunkerWeb can't see or reach them; each project needs manual `REVERSE_PROXY_HOST` to a loopback-published port | Strongest (per project) | The option discussed earlier and parked |
| B3 — Layer A only | Stay on the rootful daemon | ✅ | Proxy is the only root-equivalent component | Least work; no rootless networking caveats |

Recommendation: **ship Layer A first (B3), then spike B1** before committing to it. B1 is the only rootless shape that keeps autodiscovery, and it fully removes root-equivalent access from the web tier.

**Rootless facts that shape B1** (from [Docker's rootless troubleshooting docs 🡽](https://docs.docker.com/engine/security/rootless/troubleshoot/)):

- **Client source IPs** — essential for a WAF (rate limits, bans, logs). RootlessKit v3's default `builtin` port driver propagates the source IP **only if `userland-proxy` is disabled**, which the docker role already does for the rootful daemon. The rootless daemon has its own `~/.config/docker/daemon.json`, which must get the same hardening. Older RootlessKit needs `slirp4netns` or `pasta` (slower user-space networking). The spike must confirm the RootlessKit version bundled on Debian 13, Ubuntu 26.04 and Rocky 10. (With Cloudflare Tunnel in front, client IPs also come from `CF-Connecting-IP`, which BunkerWeb already trusts.)
- **Ports 80/443 (D3).** An unprivileged daemon can't bind below 1024. Options:
  - `net.ipv4.ip_unprivileged_port_start=80` — simple, but lets *any* local user bind ports ≥ 80 (a classic port-squatting protection is lost system-wide).
  - `setcap cap_net_bind_service+ep` on the `rootlesskit` binary — scoped to RootlessKit, but must be re-applied after every package update (a vendor-package hook can do this).
  - Publish 8080/8443 and redirect 80→8080 / 443→8443 in UFW's `before.rules` — no new privileges at all; one extra NAT rule to maintain.

  Recommendation: the redirect.
- **Egress filtering (D4).** The `DOCKER-USER` chain only exists for the rootful daemon; rootless container traffic leaves through RootlessKit's user-space stack, so the docker role's per-port egress allow-list would not apply. You chose per-namespace egress filtering for rootless earlier. For B1 that means nftables rules inside the rootless daemon's network namespace (entered with `nsenter` via RootlessKit's PID), rebuilt on daemon start. This is the riskiest part and needs the spike. The fallback is to document that the web tier relies on UFW's host-level egress policy only.
- **Resource limits** need cgroup v2 with systemd user-slice delegation (all four targets use cgroup v2).
- **Lifecycle:** `loginctl enable-linger bwdocker`, the daemon as a `systemctl --user` service, and project/BunkerWeb units as user units under that account. The update/rollback script and the project-admin `sudo` rules (`systemctl start docker-project-…`) change to target the user manager (`systemctl --user -M bwdocker@ …`).
- **Project-admins (D5).** Project-admins who operate web-tier projects would need the web-tier socket, which gives control of *all* web-tier containers but not the host. Options: keep today's model (compose changes via git review, lifecycle via scoped `sudo`), or give admins direct socket access because the blast radius is now the tier, not the host.

## 5. Phased rollout

1. **Phase 1 — Layer A** (one agent, small): the autoconf architecture, the socket proxy, MariaDB, socket removed from the scheduler, docs corrected, the pinned proxy image in the digest watch. Tests: a new `molecule/bunkerweb` scenario running Docker inside a privileged systemd container (Docker-in-Docker), verifying: no BunkerWeb container mounts the socket; a labelled test container is autodiscovered and served through the WAF; the proxy refuses `POST /containers/create` (403) and serves `GET /containers/json`; the database is unreachable from `bw-services`.
2. **Phase 2 — B1 spike** (time-boxed, report only): rootless dockerd for a `bwdocker` user on Debian 13 and Rocky 10 VMs or containers; measure source-IP propagation per port driver, the 80/443 redirect, cgroup delegation, and an nftables egress prototype in the RootlessKit namespace.
3. **Phase 3 — B1 implementation** (only after reviewing the spike): web-tier daemon, migration of WAF-fronted `docker_projects` to it, updated sudo/systemd/update machinery, egress per D4, molecule coverage.

## 6. Decisions needed

- **D1** — the env-var exposure through container inspection: document only, or require file-based secrets for WAF-fronted projects?
- **D2** — the rootless scope: B3 now and spike B1 (recommended), B1 directly, B2, or no rootless?
- **D3** — the low-port method: firewall redirect (recommended), `setcap` on RootlessKit, or the sysctl?
- **D4** — rootless egress: build per-namespace nftables (as previously chosen, pending the spike), or rely on host UFW only for the web tier?
- **D5** — project-admin access to the web tier under B1: keep git-reviewed compose and scoped `sudo`, or allow direct socket access?
