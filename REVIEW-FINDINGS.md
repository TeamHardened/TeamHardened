# Security & Quality Review — Findings (2026-07-08)

Working document from a full role-by-role review of the playbook by five parallel
subagents (bootstrap, container/workload, detection/monitoring, network/access,
support + repo-wide). Each finding was re-verified against the code before being
recorded here. **This is a triage document — relocate or delete it once worked through.**

Legend for status:
- ✅ **FIXED** — applied and lint-clean this session (see [Applied fixes](#applied-fixes)).
- 🔧 **Recommended** — clear fix, not yet applied (usually because it needs a judgment call or touches many files).
- 🧪 **Verify-on-target** — logic confirmed by reading code, but the concrete behavior depends on a distro/package I could not execute here (RHEL/openSUSE, live auditd, trivy version). Confirm on a real host before/after applying.

---

## Applied fixes

All verified against code, logic-tested where it was access-control-sensitive, and
`ansible-lint` passes the **production** profile afterward.

| Sev | Role | Finding | File |
|---|---|---|---|
| 🔴 Critical | ssh | TOTP PAM stack used `auth required pam_google_authenticator` + `required pam_deny` → `required` does not short-circuit, so `pam_deny` failed **every** login even with a correct code (total lockout when TOTP enabled). Changed to `sufficient`. | [pam_sshd.j2](roles/ssh/templates/pam_sshd.j2) |
| 🔴 Critical | docker | Egress **Mode B** had no `ESTABLISHED,RELATED` return rule before the catch-all `DROP`; DOCKER-USER is bidirectional, so reply packets were blackholed — breaking published-port inbound *and* allowed egress. Added a conntrack RETURN. (Since moved into UFW's `after.rules`, see #19.) | [ufw-docker-after.rules.j2](roles/docker/templates/ufw-docker-after.rules.j2) |
| 🟠 High | docker | `users_superusers \| default(admin_users)` added project-admins **and** suspended users to the root-equivalent `docker` group on `--tags docker` runs. Replaced with a defensive recompute of active superusers only. | [main.yml](roles/docker/tasks/main.yml) |
| 🟠 High | users | Documented `suspended: "<date>"` did **not** suspend (code matched only boolean `true`) — a departing admin stayed a full superuser. Switched to truthiness-based categorization. | [main.yml](roles/users/tasks/main.yml) |
| 🟠 High | users | `systemctl status` in the project-admin sudoers is a pager→root-shell escape (`!sh` in `less`). Removed `status` (it needs no root). | [sudoers_admins.j2](roles/users/templates/sudoers_admins.j2) |
| 🟠 High | nullmailer | Root-mail redirect used `/etc/aliases` + `newaliases`, which nullmailer ignores (and `newaliases` may not exist) → root alerts bounced at the relay. Switched to `/etc/nullmailer/adminaddr`. (The role has since been replaced by the Postfix-based `mail_relay` role.) | [main.yml](roles/mail_relay/tasks/main.yml) |
| 🟠 High | knockd | Public SSH UFW rules were deleted **before** knockd was confirmed running → lockout window if knockd failed to start. Reordered: start + assert active, then delete. Also removed a duplicate `when:` key. | [main.yml](roles/knockd/tasks/main.yml) |
| 🟠 High | security_scanning | `set -euo pipefail` + `aide --check` (exit 1 on violations) aborted the script **before** the exit code was captured → AIDE alerts never fired. Also `2>&1 >>` misordered stderr. Fixed capture + redirect (also in `security-scan.sh.j2`). | [aide-check.sh.j2](roles/security_scanning/templates/aide-check.sh.j2) |
| 🟠 High | logging | `meta: end_host` on `logging_enabled: false` ended the **whole play**, silently skipping docker, nullmailer, ids, backup, etc. Moved the gate to a play-level `when:`. | [main.yml](roles/logging/tasks/main.yml), [playbook.yml](playbook.yml) |
| 🟠 High | ids | `[sshd-ddos]` jail referenced the `sshd-ddos` filter removed in fail2ban ≥0.10 → jail fails to load. Changed to `filter = sshd[mode=ddos]`. | [fail2ban-jail.local.j2](roles/ids/templates/fail2ban-jail.local.j2) |
| 🧪 High | auditd | `augenrules --load` ran unconditionally; after `-e 2` + reboot the kernel is immutable and the load errors, breaking **every** later run. Added an immutable-mode check that skips the load with a "reboot required" note. | [configure.yml](roles/auditd/tasks/configure.yml) |
| 🧪 High | auditd | `Restart auditd` used systemd, but RHEL `auditd.service` sets `RefuseManualStop=yes` → restart refused. Split handler: legacy `service auditd restart` on RHEL, systemd elsewhere. | [handlers/main.yml](roles/auditd/handlers/main.yml) |

**Tests added** (deterministic regression guards):
- `molecule/ssh/verify.yml` — `sshd -T` effective-config block + a PAM control-flag assertion that fails if `pam_google_authenticator` ever regresses from `sufficient` to `required` (directly guards the lockout bug).
- `molecule/firewall/verify.yml` — asserts the SSH port carries a `LIMIT` rule (guards the LIMIT-vs-ALLOW collision fix).

**Diagrams added:** SSH auth decision flow ([ssh README](roles/ssh/README.md#two-factor-authentication-flow)); UFW rule-ownership model ([firewall README](roles/firewall/README.md#three-paths-through-the-server)).

### Supply-chain hardening (2026-10-04/05)

Prompted by the March 2026 Trivy compromise (CVE-2026-33634). All ✅ **FIXED**; lint clean at the production profile, both molecule scenarios green.

| Area | Change |
|---|---|
| Control node | ansible-core 2.21 in a project `.venv/` from exact pins in `ci/requirements.txt`; collections pinned exactly in `requirements.yml` and installed to `./collections`; `ansible.cfg` callback fixed (old `yaml` callback was removed upstream); molecule scenarios fixed for Docker Desktop's containerized engine (private cgroup namespace) |
| Repo signing keys | All 7 vendor repos verify the key's full fingerprint (exact match of all primary keys) before trusting it; RHEL repos use local verified key files; CrowdSec's separate RPM-signing key added |
| Vendor packages | `vendor_packages_update_policy: auto` (daily upgrades + email) or `pinned` (exact version + hold, weekly "update available" email); previously these were never updated after provisioning. Wazuh agent always pinned to `wazuh_agent_version` (manager ≥ agent rule); defaults bumped to 4.14.8 |
| Standalone tools | `standalone_tools_update_policy: auto\|pinned` for Trivy (repo), kube-bench, Proton Bridge, cloudflared (openSUSE) — every download verified against a vendor checksum or signature; Proton RPM GPG checks re-enabled |
| maldet | Opt-in (`maldet_enabled: false`), tarball sha256-pinned, code self-update disabled |
| CI | Actions pinned to commit SHAs + Dependabot (7-day cooldown); images pinned to exact tags; image digest-change watch (lockfile + scheduled check) |
| Pre-existing bugs found on the way | Trivy's first run always failed (`trivy db update`); Proton Bridge service never started (wrong binary path); cloudflared self-updater bypassed pins on openSUSE; Trivy's RHEL `.repo` URL 404'd; `docs/wazuh-server` cert generation referenced a nonexistent image tag; gitleaks-action `config` input silently ignored |

Calendar: Wazuh repo key expires 2027-05-15; CrowdSec RPM key 2027-05-12.

---

## Remaining — High

1. ✅ **SUPERSEDED (2026-10-19)** — projects no longer run on a root daemon: both engines run them rootless, as the project's account (projects role), so a replaced Compose file runs with that account's rights, not root's. It still skips the playbook's Compose checks until the next run. ~~**docker — compose-file lockdown is bypassable (privilege escalation).** Scoped
   project dirs are `02775` group-writable with **no sticky bit**; POSIX unlink permission
   comes from the *directory*, so a project-admin can `rm docker-compose.yml && cp own one`
   and replace the root-owned file, which the per-project systemd unit then runs **as root**
   (`volumes: [/:/host]`, `privileged: true`, …). *Fix:* run compose from a root-only copy
   (e.g. `/etc/docker-projects/<name>/docker-compose.yml`) instead of the admin-writable git
   checkout, or set the sticky bit + a root-owned non-writable parent for the compose file.
   [project_repos.yml](roles/projects/tasks/project_repos.yml)~~
2. ✅ **FIXED (2026-10-19)** — the finding carried over to projectctl's root `git pull`; `.git` is now root:root and not group-writable on every host (projects role, project_repos.yml), and git's own ownership check refuses a replaced `.git`. ~~**docker — root `git pull` in an admin-writable repo → git-hook RCE as root.** The
   auto-update service (root) runs `git pull` in the group-writable tree; a planted
   `.git/hooks/post-merge` executes as root. Same fix as #1 (run as a per-project non-root
   user, or `core.hooksPath=/dev/null` + root-owned `.git`).
   (the retired docker-update-rollback.sh.j2)~~
3. 🔧 **Reduced (2026-10-19)**: projects run rootless now, so a `.env` change reaches only what the project's account may, and `image:` is replaced by the override's verified IDs; host paths still change without review. **docker — `.env` interpolation bypasses the compose lockdown.** `.env` stays
   admin-writable and Compose interpolates it into `image:`/`volumes:` — a project-admin can
   point `IMAGE=` or a `${DATA}` host path anywhere even with a locked compose file. Document
   the constraint and/or lock `.env` with a separate non-interpolating overrides mechanism.
4. ✅ **RESOLVED** — ~~**webhook — `semanage port -a … 443` aborts the play on stock RHEL 9** (443 is already
   owned by `http_port_t` → "Port already defined", no `failed_when: false`).~~ `sesearch` on
   Rocky 10 (selinux-policy 42.1.18) and Leap 16 shows stock policy already has an
   unconditional `allow syslogd_t http_port_t:tcp_socket name_connect` (443 ∈ `http_port_t`),
   and `syslogd_can_network_connect` exists in neither. The boolean, port-label and
   custom-module tiers (and `files/syslog-ng-http.{te,pp}`) are gone; `selinux.yml` now runs
   on RedHat and Suse, removes the redundant `syslog-ng-http` module from older hosts, and
   warns about webhook URLs on ports outside `http_port_t` instead of relabelling ports.
5. ✅ **RESOLVED (eb468e1)** — ~~**bunkerweb — `:ro` docker-socket comment is false.**~~ Read-only on the socket *inode*
   does not restrict Docker API verbs; bw-scheduler socket access is root-equivalent. Correct
   the comment and recommend a socket-proxy (restrict to needed verbs).
   (`roles/bunkerweb/templates/docker-compose.yml.j2:156-163`). The BunkerWeb rewrite removed
   the socket from every container: sites now come from `docker_projects[].waf`, so no
   container needs the Docker API (docs/design/bunkerweb-plan.md, B1).
6. ✅ **RESOLVED (88d3b24)** — ~~**cross-cutting — `--tags <role>` / `--tags bootstrap` break:~~ `pre_tasks` derive
   `alert_email`/`alert_email_ops` but carry no `tags: always`,** so targeted runs hit
   undefined-var failures (dnf-automatic, unattended-upgrades). *Fix:* `tags: always` on the
   fact-derivation pre_tasks (leave the interactive prompts guarded by their `when:`s).
   Two reviewers found this independently. [playbook.yml:31](playbook.yml)
7. ✅ **RESOLVED** — ~~**repo-wide — `meta: end_host` misuse in crowdsec/falco/wazuh_agent.** On openSUSE
   (`*_available: false`) with the feature enabled, `end_host` ends the play mid-run, silently
   dropping fail2ban, AIDE, ClamAV, backups, SBOM.~~ falco and wazuh_agent now use
   `meta: end_role` (like crowdsec); the flag-only `end_host` self-skips in tailscale,
   k8s_storage, ids, security_scanning, backup, bunkerweb and sbom_scan were removed (the
   playbook already gates them); cloudflared runs unconditionally again so its removal path is
   reachable, branching on two `block:`s. `ci/check-no-end-host.sh` (lint job) bans the pattern.
8. ✅ **RESOLVED** — ~~**gui — `gui_remote_access: tigervnc` is broken:** `tigervnc.yml` templates
   `vncserver.users.j2` and `vnc-xstartup.j2`, **neither exists** → runtime failure; and
   removal stops `tigervncserver@` while start uses `vncserver@`.~~ TigerVNC was dropped
   (decision): `tasks/tigervnc.yml`, its package lists, UFW/fail2ban/removal branches and
   `gui_vnc_port` are gone; remote desktop is RDP everywhere (xrdp, or gnome-remote-desktop
   on EL10). `gui_remote_access: tigervnc` now fails validation with directions for
   tunnelling a self-managed VNC server over SSH; the gui README documents manual cleanup
   of a hand-installed TigerVNC.
9. ✅ **RESOLVED** — ~~**tailscale — `tailscale_ssh: true` by default bypasses mandatory TOTP 2FA**
   over the tailnet, and the README documents the default as `false`.~~ Default is now
   `false` (escape-hatch comment in `advanced.yml`), a 🚨 DANGER warning prints while it is
   `true`, and `tasks/configure.yml` converges `--ssh`/`--accept-routes`/
   `--advertise-exit-node`/`--hostname` on enrolled hosts with `tailscale set` (compared
   against `tailscale debug prefs`), so switching it back to `false` really turns Tailscale
   SSH off. `tailscale_tags`/`tailscale_login_server` still apply only at enrollment
   (documented in the README). README port-22 explanation corrected.
10. ✅ **RESOLVED** — ~~**cloudflared — token-run tunnels are remotely managed**, so the local
    `config.yml` ingress (incl. BunkerWeb routing) is ignored; also the tunnel **token lands
    in a world-readable systemd unit**.~~ Routing is documented as dashboard-managed (README
    "Routing is configured in the Cloudflare dashboard", BunkerWeb → `http://localhost:80`,
    WAF-bypass warning); the ingress template and `cloudflared_ingress` were removed. The
    role no longer uses `cloudflared service install`: the token lives in
    `/etc/cloudflared/token` (root 0600, `no_log`) and a role-owned unit runs
    `tunnel run --token-file` (cloudflared ≥ 2025.4.0, asserted), so neither the unit nor
    `ps` shows it; a token change restarts the connector; removal deletes the token file
    and legacy update units. Tunnel status comes from the loopback `/ready` endpoint.
11. ✅ **RESOLVED** — ~~**detection — kern-facility consumers read a file that is never written.**~~
    syslog-ng (logging role) now also writes `facility(kern)` to `/var/log/kern.log` on every
    family, so CrowdSec's `acquis.yaml`, PSAD and Wazuh read a real file; Wazuh's general-log
    path is per family (`/var/log/syslog` vs `/var/log/messages`). Rotation: the
    `security` logrotate drop-in now lists only syslog files the distro's own logrotate file
    does not cover (`logging_logrotate_syslog_paths`) — the old auth-log stanza duplicated
    Debian's/EL's and made logrotate skip the *whole* distro file, so `/var/log/syslog`
    and `/var/log/messages` never rotated. Checked on Debian 13, Ubuntu 26.04, Rocky 10 and
    Leap 16 containers (`logrotate -d`: no duplicates, kern.log covered). *Superseded
    2026-10-06:* the logging role now owns the distro's syslog logrotate file itself (52 weeks
    restored) — see the duplicate-logrotate entry under Medium.
12. ✅ **RESOLVED** — ~~**detection — fail2ban `banaction = iptables-multiport` likely no-ops on RHEL/openSUSE**~~
    — it doesn't: UFW depends on (nftables-backed) iptables on all four families, fail2ban's
    `f2b-<jail>` jump lands first in `INPUT` ahead of UFW's chains and survives `ufw reload`
    (container-tested on all four; `molecule/ids` verify now bans 192.0.2.1 under UFW and
    checks the rule). `iptables-multiport` kept (rationale in `jail.local`; `banaction =
    ufw` rejected) and iptables named explicitly in the package list. Real bug found: EL10's
    `fail2ban` meta-package pulls `fail2ban-firewalld` + firewalld (preset-enabled → starts
    at boot next to UFW, rejecting a non-22 SSH port). The role now installs
    `fail2ban-server` and removes the meta/firewalld packages; the firewall role masks
    firewalld on RedHat/Suse after enabling UFW.
13. ✅ **RESOLVED** — ~~**detection — AIDE post-update hook on openSUSE targets `yast2-trans.service`**~~
    — and the RHEL hook targeted `dnf-automatic.service`, which the base role's
    `dnf-automatic-install.timer` never starts. All four families now use the same
    `ExecStartPost=-` drop-in on the units that really install updates
    (`apt-daily-upgrade`, `dnf-automatic-install`, `zypper-security-update`, plus
    `vendor-package-update` everywhere); the Debian `DPkg::Post-Invoke` hook (ran after
    every dpkg call) and the dead drop-ins are removed. `aide-post-update.sh` skips unless
    the package DB changed, takes `--force`, and treats `aide` exit 1–7 (bit mask) as
    success — it previously rejected the normal post-update result (4). Also fixed on the
    way: Debian/Ubuntu `aideinit` failed (exit 18) against the root-only `/var/lib/aide`,
    and Debian's `aide` has no default config, so every call now passes `--config`.
14. ✅ **RESOLVED** (2026-10-09) — ~~**openSUSE — three vendor repos appear broken**~~ (found
    2026-10-04 while pinning signing keys). Confirmed in an `opensuse/leap:16.0` container:
    `download.docker.com/linux/sles/15/` lists only `s390x/`; Tailscale's metadata lives under
    `.../leap/16.0/$basearch/`; Aqua's RPM repo is unusable by zypper even with `$basearch`
    (unsigned `repomd.xml`, and package locations use an `xml:base` redirect to `get.trivy.dev`
    that zypper ignores → 404). Now: **Docker** comes from openSUSE's own `docker` +
    `docker-compose` (Compose v2 CLI plugin) + `docker-buildx` (`docker_from_vendor_repo: false`
    skips the key/repo steps; the stale `docker-ce-stable` repo, Docker CE packages and
    `/etc/vendor-packages.d/docker.list` are removed; `daemon.json` keeps the package default
    `"selinux-enabled": true`); **Trivy** comes from openSUSE's `trivy` package
    (`standalone_tools_update_policy`/`trivy_version` do not apply there; the broken `trivy` repo
    is removed); **Tailscale** keeps its vendor repo with the fingerprint-verified key, URL fixed
    to `.../leap/<ver>/$basearch`. Proven on Leap 16 (x86_64): firewall + docker + Tailscale and
    Trivy installs converge, `docker run`/`docker compose up` work, `tailscale 1.104.1` (signed
    by the pinned key `458CA832957F5868`), `trivy 0.74.0`, `docker 29.4.0-ce`, Compose 2.33.1;
    planted legacy repos are migrated; third run reports `changed=0`.
15. ✅ **RESOLVED** (2026-10-10) — ~~**ansible-core deprecations ahead of 2.24/2.25:** `ansible_os_family` (and other top-level
    `ansible_*` fact variables, used project-wide) stop working in 2.24, so switch to
    `ansible_facts['os_family']`; `ansible.builtin.apt_repository` is removed in 2.25, so use
    `deb822_repository`.~~ All 377 top-level fact references (16 facts, list taken from
    `setup` output on Debian 13 / Ubuntu 26.04 / Rocky 10 containers) now read `ansible_facts.<fact>`
    in roles, playbooks, Molecule and docs; connection/magic variables are untouched.
    `ansible.cfg` sets `inject_facts_as_vars = False` and every Molecule scenario sets
    `ANSIBLE_INJECT_FACT_VARS: "False"`, so a stray top-level fact fails now. The seven vendor APT
    repositories (docker, tailscale, crowdsec, falco, cloudflared, wazuh, trivy) go through the
    shared `roles/base/tasks/apt_vendor_repo.yml`: a deb822 `<name>.sources` whose `Signed-By:` is
    the already fingerprint-verified keyring file (never a URL), removal of the old `<name>.list`,
    and an index refresh on change; `python3-debian` joins the Debian essential packages. Proven:
    all six Molecule scenarios pass with injection off; Tailscale converged on Debian 13 and
    Ubuntu 26.04 over a planted legacy `tailscale.list` (removed, clean `apt-get update`, second
    run `changed=0`); `--syntax-check` shows no deprecation warnings.
16. ✅ **RESOLVED** (2026-10-09) — ~~**pre_tasks — three prompts re-ask on configured setups**~~
    (found 2026-10-05): the fail2ban `ignoreip` prompt fired on every run whenever the
    controller IP wasn't a *substring* of `fail2ban_ignoreip` — so a configured CIDR
    (`10.0.0.0/8`, Tailscale `100.64.0.0/10`) never matched and `10.0.0.1` falsely matched
    `10.0.0.10` — its answer wasn't saved to `z_saved.yml`, and it fired even with fail2ban
    disabled; `alert_email_subject_prefix` re-prompted while it equalled the shipped default
    `"[SERVER]"` because the accepted answer wasn't saved; and the SSH-key placeholder test
    (`search('@workstation')`) treated a real key commented `user@workstation…` as a placeholder.
    Now: membership is computed on the controller with Python's stdlib `ipaddress` (IPv4/IPv6,
    networks, host names never match; no new collection or `netaddr` pin), the check runs only
    with `ids_enabled` and `fail2ban_enabled`, and the prompt runs before the save so
    `fail2ban_ignoreip` is persisted; a "skip" answer is saved as `fail2ban_ignoreip_declined`
    so it is not asked again. The prefix is persisted. Placeholder keys are recognised by their
    truncated `AAAA...` body (no real key contains `.`), shared with `z_saved.yml.j2`. Tested
    against a Debian 13 container: 10.0.0.5 / 100.101.102.103 covered → no prompt; 10.0.0.1 vs
    `10.0.0.10` → prompts, "skip" saved and not re-asked; IPv6 prompt → answer saved; fail2ban or
    ids disabled → check skipped; `[WEB01]` prefix saved and not re-asked; a real key commented
    `alice@workstation-laptop` is kept, the shipped key still prompts.
17. ✅ **MOOT after the distro migration** (EL10 ships full `curl`, no `curl-minimal`) — ~~**base — `curl` install fails on Rocky**~~ (`roles/base/vars/RedHat.yml`): Rocky ships
    `curl-minimal`, and `package: name=curl` can't replace it without `allowerasing` (depsolve
    conflict), so the base role stops on a stock Rocky host.
18. ✅ **RESOLVED, then SUPERSEDED** (2026-10-06: psad was removed entirely, see the PSAD
    item under Medium) — ~~**ids — PSAD never ran on Debian/Ubuntu, and its prerequisites would have removed UFW.**~~
    (found 2026-10-06) `psad.yml` used `ansible.posix.iptables`, a module that does not exist,
    so with the shipped defaults (`ids_enabled`, `psad_enabled: true`) the ids role failed on
    Debian/Ubuntu as soon as it included `psad.yml`. Behind that: `psad.conf.j2` replaced the
    whole file but lacked required variables (`CHECK_INTERVAL`, `FW_DATA_FILE`, …), so psad
    exits at start (confirmed on Debian 13); and the role installed `iptables-persistent`,
    which UFW declares `Breaks:` — installing it **removes the firewall**. Now: only the needed
    keys are edited in the package's `psad.conf` (`lineinfile`, `validate: psad -c %s -D`;
    an old template-written file is detected and restored from the package first), no raw LOG
    rules / `iptables-persistent` (UFW's logging feeds psad), `IPT_SYSLOG_FILE
    /var/log/kern.log`, `SYSLOG_DAEMON syslog-ng`, level-5 blocks expire with
    `psad_block_timeout`, the false start-up "firewall setup warning" check is off. Mail goes
    `mail -s` → `/usr/sbin/sendmail` → the Postfix relay (sender rewritten to `from_email`),
    subjects carry `alert_email_subject_prefix`. `molecule/ids` now converges with psad and
    asserts it runs, its effective config, and that UFW survives.
    Found on the way: the Suricata "wait for Engine started" task piped `journalctl` into
    `grep -q` under `pipefail` — a false rc 141 (SIGPIPE) once the journal holds more output;
    now `grep … >/dev/null`.
19. ✅ **RESOLVED** (2026-10-06) — ~~**docker — `egress.yml` installs `iptables-persistent`, which removes UFW on Debian/Ubuntu.**~~
    `ufw` declares `Breaks: iptables-persistent, netfilter-persistent`, so the DOCKER-USER
    persistence tasks uninstalled the host firewall; on RHEL `iptables-nft-services` conflicts
    with EPEL's `ufw.service` (whichever starts second stops the other, and stopping
    iptables.service flushes every table). Now the ufw-docker approach on all four distros:
    the docker role writes a managed block into `/etc/ufw/after.rules`/`after6.rules` that
    declares and fills `DOCKER-USER`, so UFW restores it at boot and on `ufw reload` (the
    declaration flushes the chain first, no duplicates) and dockerd leaves it alone. Published
    ports (conntrack state `DNAT`) are handed to `ufw-user-forward`; the compose port discovery
    and bunkerweb create `ufw route allow … port <container port>` rules, `ufw_blocked_ports`
    gets none, everything else is logged and dropped. Container egress Mode B (allow-list) lives
    in the same block. No private-source RETURNs (unlike upstream). The firewall role removes
    the old persistence (`iptables-persistent` purge; `iptables-nft-services` removed with its
    flushing stop action neutralised by a runtime drop-in; the openSUSE restore unit). New
    `molecule/docker` scenario (Docker in Docker, Debian 13 + Rocky 10; Leap 16 checked by
    hand) proves inbound/blocked/loopback/egress behaviour across `ufw reload`, Docker and UFW
    restarts and both boot orders. [ufw_docker.yml](roles/docker/tasks/ufw_docker.yml),
    [docker README](roles/docker/README.md#container-traffic-and-ufw)
    Found on the way (fixed): the compose auto-update script template contained bash's
    array-length expansion, whose `{#` opens a Jinja2 comment, so compose mode failed to deploy;
    the recursive `mode: "02775"` on project directories made every file executable, which git
    reports as a local modification, so the second run's clone/update step failed (now
    `u=rwX,g=rwXs,o=rX`); the firewall role tried to mask a `firewalld.service` that systemd
    only lists as `not-found` (referenced by iptables.service's `Conflicts=`) and failed.
20. ✅ ~~**ssh — key + TOTP login fails for EVERY admin (found 2026-10-10).** The new login round-trip in `molecule/ssh` fails on Debian 13, Ubuntu 26.04
    and Rocky 10 (and Leap 16 by hand), "Permission denied (keyboard-interactive)", on both
    paths: (a) **not enrolled** — with `nullok` and no secret file pam_google_authenticator
    returns `PAM_IGNORE`, not success (documented upstream: "nullok causes this module to say
    IGNORE … at least one other module must have said SUCCESS"); `sufficient` ignores it and
    `pam_deny` fails the stack, so fresh admins cannot log in; (b) **enrolled** —
    `user=root` makes the module require the secret file to be owned by root ("Secret file …
    must be owned by user id 0"), but `setup-totp.sh` creates it owned by the admin, so
    enrolled admins are rejected too. Tested fix (all four distros, `/proc/self/loginuid`
    correct): drop `user=root` (the module then reads the file as the user, its default) and
    use upstream's documented stack `auth required pam_google_authenticator.so nullok` +
    `auth required pam_permit.so` (wrong code → fail, correct code → success, not enrolled
    → success via nullok). Dropping only `user=root` (keeping `sufficient` + `pam_deny`)
    fixes enrolled admins but still locks out unenrolled ones. Not applied: the
    `sufficient` + `pam_deny` structure is pinned by an earlier lockout fix and the
    verify assertion. Until decided, `molecule test -s ssh` fails at the login step.~~
    Resolved 2026-10-10 (user decision): `auth required pam_google_authenticator.so nullok` +
    `auth required pam_permit.so`, no `user=root`, no `secret=` (default `~/.google_authenticator`
    from passwd); secrets stay owned by the admin (mode 0400, upstream default — trade-off
    documented). The earlier High fix (commit c94bc90, `required` → `sufficient` + `pam_deny`)
    was itself incorrect: it only moved the lockout from everyone to unenrolled admins, and
    `user=root` locked out the enrolled ones. `nullok` is now `ssh_totp_allow_unenrolled`
    (advanced.yml, default true) instead of a template edit; `setup-totp.sh` writes the file
    in the passwd home and forces 0400. `molecule/ssh` enrolls with the real `setup-totp.sh`
    and logs in over SSH: correct code accepted, wrong code refused, not enrolled accepted
    (nullok), loginuid set — passes on Debian 13, Ubuntu 26.04, Rocky 10; Leap 16 checked by
    hand with the same playbooks.

## Remaining — Medium (condensed)

- ✅ ~~**users — group membership never revoked** for non-suspended users (`append: true`);
  demoting a superuser leaves stale sudo/docker groups. Document or compute exact `groups:`.~~
  Resolved 2026-10-10: the users role computes each active admin's full supplementary group
  list (admins; superuser: sudo/wheel, docker-projects, docker; project-admin: their
  `docker-project-<name>` groups, + docker on `unsafe_dev_server`) and applies it with
  `append: false`. It is now the single owner of memberships: it creates the `docker` group
  (and `wheel` where minimal Leap lacks it) and the docker role no longer adds members.
  Out-of-band groups survive only via `users_preserved_groups` / per-admin `preserved_groups`
  (kept if already a member, never granted; playbook-managed groups are rejected there).
  Checked on Debian 13, Rocky 10 and Leap 16: superuser → project-admin and removal from a
  project shrink the groups, an allow-listed manual group survives, an unlisted one is
  removed, a third run reports no change.
- ✅ ~~**users — `/etc/project-admins.json` is world-readable 0644** (leaks admin/project map); 0640 suffices.~~
  Resolved 2026-10-10: `0640 root:root`; its only reader, `notify-project-admins.sh`, runs as
  root (root systemd units / root scripts).
- ✅ ~~**ssh — SUSE PAM breakage:** `account/session include system-auth` doesn't exist on openSUSE
  (uses `common-account`/`common-session`); and `pam_loginuid.so` was dropped from the session
  stack → breaks auditd per-admin attribution. Add a Suse branch + restore `pam_loginuid`.~~
  Resolved 2026-10-10: account/session phases of `pam_sshd.j2` now mirror each family's stock
  `/etc/pam.d/sshd` (Debian/Ubuntu common-*; RHEL `password-auth` + `postlogin` with
  `pam_sepermit`, `pam_selinux` close/open, `pam_namespace`; openSUSE common-* + `postlogin-*`),
  with `pam_loginuid`, `pam_keyinit` and `pam_motd` restored everywhere; the auth phase is
  unchanged. `molecule/ssh` gained a pam_loginuid assertion, `sshd -t`, and a real SSH login
  round-trip (throwaway keypair; enrolled-TOTP and nullok paths). With the auth phase
  temporarily patched (see High 20), logins on all four
  distributions succeed with `/proc/self/loginuid` = the admin's UID.
- ✅ ~~**users — openSUSE `Defaults targetpw` + locked root password** can make sudo unusable;
  add `Defaults:%<sudo_group> !targetpw`.~~ Resolved 2026-10-10: Leap 16 still ships
  `Defaults targetpw` + `ALL ALL=(ALL) ALL` in `/usr/etc/sudoers`; the sudoers fragment adds
  `Defaults:%wheel !targetpw` on Suse. Verified on Leap 16: without it a superuser's sudo
  fails (root password asked, root locked), with it sudo works with the admin's own password.
- ✅ ~~**firewall — no rule reconciliation:** removing a port from config leaves the old ALLOW live
  (rules only ever added). Document the `ufw delete` procedure or add an opt-in prune.~~
  Resolved 2026-10-10: every playbook-created rule comment ends in `[managed]`
  (firewall, tailscale, wireguard, gui, docker compose route rules) and each role records its
  rules in `<role>_ufw_managed_rules`; `playbook.yml` post_tasks run `firewall/tasks/prune.yml`
  on full runs only (no `--tags`/`--skip-tags`), which deletes `[managed]` rules from
  `ufw show added` that nobody recorded. Unmarked rules (manual, fail2ban, knockd, BunkerWeb,
  the SSH rule) are never touched. `firewall_prune_enabled` (default true) opts out.
  `molecule/firewall` side_effect: removed port pruned, manual and still-recorded rules
  kept, second prune a no-op; `molecule/docker` runs the prune in converge (idempotence
  proves nothing wanted is pruned).
- ✅ ~~**firewall — egress alerting on first run:** templates into `/etc/syslog-ng/conf.d/` before
  the logging role installs syslog-ng → fails on a fresh host if `egress_filtering_enabled: true`.
  Confirmed 2026-10-06 in `molecule/docker` (also `/etc/cron.daily` missing on a minimal Rocky
  without cronie), and the drop-in reads `source(s_system)`, which only the logging role's
  `syslog-ng.conf` defines, so the reload fails before the logging role has run. The scenario
  pre-installs syslog-ng and cron and defines `s_system` to work around it.~~ Resolved
  2026-10-09: the drop-in, the block log and the digest moved to the logging role
  (`tasks/egress_alert.yml`, gated on `egress_filtering_enabled`, right after syslog-ng is
  configured); the digest is now a systemd timer (`ufw-egress-alert.timer`, daily,
  `Persistent=true`) instead of `/etc/cron.daily` (no cron daemon on minimal hosts — the old
  script is removed so digests aren't doubled); the firewall role warns when egress filtering is
  on but `logging_enabled: false`. `molecule/docker` now converges firewall → logging → docker
  on hosts without syslog-ng or cron (workaround removed).
- ✅ ~~**firewall — egress auto-rules are not idempotent:** `package_repos`, `clamav_updates` and
  `rkhunter_updates` (and others on tcp/443) are the same UFW rule (`allow out 443/tcp`) with
  different comments, so each run rewrites the comment back and forth (always "changed").
  Deduplicate by port/proto/dest before applying, merging comments.~~ Resolved 2026-10-09:
  `egress.yml` collects candidates, merges them by (proto, port, dest) with `groupby` (stable
  order, comments joined, `[auto:a,b]` tags) and applies each distinct rule once.
  `molecule/docker` runs with `scanning_enabled` at its default and an idempotence step.
- ✅ ~~**docker — "Set group ownership on standard project directories" always reports changed:**
  the git update rewrites `.git/FETCH_HEAD` each run, so the recursive mode/group fix-up changes
  it again. Blocks an idempotence step in `molecule/docker`. Exclude `.git` or fix modes only
  on clone/change.~~ Resolved 2026-10-09. Root cause: the symbolic mode `g=rwXs` put setgid on
  every FILE, and git rewrites FETCH_HEAD without it. Now one `find`/`chown -c -h`/`chmod -c`
  pass per project: directories 2775, files `u=rwX,g=rwX,o=rX,g-s`, `changed_when` on actual
  changes. Also fixed on the way: `file` with `recurse` followed symlinks (a committed link to
  e.g. `/etc/sudoers` would have had its target re-owned and made group-writable), and for
  projects with `project_admins` the recursive pass and the "compose file root-owned" task
  flipped the compose file's group/mode every run (it is now left out of the recursive pass on
  production hosts). `.git` keeps the same group-writable treatment as before.
- ✅ ~~**firewall — webhook egress derivation misses `mattermost`/other types** → those targets get
  no egress rule and are silently blocked under egress filtering.~~ Resolved 2026-10-10: the
  rule is derived from each target's URL for every type (port: explicit, else 443/80 by
  scheme; dest: the host if it is an IP literal, else `any`). Also fixed: Slack/Discord rules
  named a hostname, which UFW rejects ("Bad destination address") — the run failed. Checked on
  Leap 16 with slack/discord/mattermost:8065/generic IP:8080/IPv6 targets.
- ✅ ~~**firewall — SMTP relay egress rule names a hostname** (found 2026-10-10): for
  `alert_smtp_provider` gmail/outlook/fastmail (and `custom` with a hostname) `egress.yml` passes
  `smtp.gmail.com` etc. as `to_ip`; UFW rejects hostnames ("Bad destination address"), so the
  run fails whenever `egress_filtering_enabled: true`. The `firewall_egress_allow` example in
  advanced.yml used a hostname too (now an IP). **Partly resolved 2026-10-10:** `gmail` and
  `outlook` now get rules for the provider-published ranges (goog.json minus any prefix
  overlapping cloud.json, ~95 prefixes; Microsoft 365 endpoints Exchange rows with port 587,
  27 prefixes), refreshed each run on the controller, validated, size-checked, last-good
  rules kept on download failure (see firewall README "SMTP relay"). `custom` with an IP was
  already exact. **Still open:** `fastmail` (no published submission-host list — its SPF
  `spf.messagingengine.com` lists outbound MTAs 103.168.172.128/27 etc., not
  smtp.fastmail.com's 103.168.172.45/.60) and `custom` with a hostname. Options: SMTP port to
  `any`, or deploy-time DNS resolution (pins addresses that may change).~~
  Resolved 2026-10-10 (fastmail, custom hostname: "resolve + port fallback"): one script,
  `/usr/local/sbin/smtp-egress-refresh.sh` (firewall `tasks/smtp_resolved.yml`), resolves
  the host (A + AAAA, `getent ahosts`) on the managed host and allows exactly those
  addresses on the relay port, with the comment `Egress: mail relay SMTP (<host>, resolved)
  [managed]`; every playbook run executes it after the DNS egress rule is in place, and
  `smtp-egress-refresh.timer` (daily + 2 min after boot) runs it between playbook runs. It
  adds new addresses before deleting stale ones, touches only rules with that exact comment,
  validates every answer as an IP literal, keeps the old rules when the name does not
  resolve (exit 3, playbook warns) and fails a first run with no rules (exit 4, playbook
  stops with an explanation); changes go to the journal/syslog and, from the timer, to
  `alert_email`. The playbook records whatever rules carry the comment, so prune keeps
  them; timer, unit and script are removed when the provider changes, egress filtering is
  off or a manual `smtp_relay` entry exists, and prune deletes the rules. IP-literal custom
  hosts keep the exact rule, no timer. Checked on Debian 13, Ubuntu 26.04, Rocky 10 and
  Leap 16 containers with egress filtering on: fastmail renders 103.168.172.45/.60 on 465,
  second run unchanged; the script run by hand added a planted address (hosts file) and
  deleted a planted stale rule and a rule on an old port, left an unrelated rule alone,
  handled an AAAA answer; with resolution disabled it kept both rules (rc 3) and with no
  rules failed (rc 4); custom hostname → custom IP → fastmail → egress off switched rules
  and timer correctly; shellcheck clean.
- ✅ ~~**ssh — `PrintLastLog` is unsupported on openSUSE Leap 16's sshd** (found 2026-10-10):
  `sshd -t` warns "Unsupported option PrintLastLog" (built without lastlog); harmless but noisy.~~
  Resolved 2026-10-10: a read-only probe (`sshd -T -f /dev/null -o HostKey=…`) shows whether the
  build knows `printlastlog`; the template renders it only then (fallback: render it). Same probe
  drives post-quantum key exchange: `KexAlgorithms` now starts with `mlkem768x25519-sha256`,
  `sntrup761x25519-sha512`(+`@openssh.com`), keeping curve25519/DH16/DH18 as classical fallback;
  only hybrids the build lists are rendered. OpenSSH: Debian 13 10.0p2, Ubuntu 26.04 10.2p1,
  Rocky 10 9.9p1 (ML-KEM backported), Leap 16 10.0p2; all have both hybrids. The template has no
  `Include`, so Rocky's crypto-policies drop-in is not read. molecule `ssh` now asserts `sshd -t`
  prints nothing, the server lists mlkem first, a default client negotiates a PQ hybrid (mlkem on
  Debian/Ubuntu/Rocky; Leap's client prefers sntrup761) and a curve25519-only client still
  connects. Passed on the three molecule platforms and in a Leap 16 systemd container (converge,
  idempotence, the full verify incl. TOTP logins). That Leap run also found the RSA host key
  being recreated by `sshd-gen-keys-start` (`ssh-keygen -A`) on every sshd start, so each run
  deleted it again (not idempotent); the role now sets `SSHD_AUTO_KEYGEN` in
  `/etc/sysconfig/ssh` on openSUSE, like the masked `sshd-keygen@rsa` on RHEL.
- ✅ ~~**auditd — `open`-only unauthorized-access rules are dead** (modern libc uses `openat`); and
  `privileged-commands` key is shadowed by an earlier `root-commands` rule. Update to CIS-style
  `creat,open,openat,truncate` and reorder.~~ Resolved 2026-10-10: CIS-style
  `creat,open,openat,openat2,truncate,ftruncate` with `exit=-EACCES` / `exit=-EPERM`, b64 and
  b32, `auid>=1000 auid!=unset` (key `unauth-access`); the audit-log variant (any process,
  key `unauth-access-audit`) moved ahead of the `/var/log/audit` watch, which would
  otherwise take the event first. `privileged-commands` now precedes `root-commands` and gained
  `auid!=unset` (boot-time daemons have auid 4294967295, which is >= 1000). Verified: every
  rule of the rendered file parses with `auditctl` 4.0.2/4.1.2/4.0.3/4.0 on Debian 13, Ubuntu
  26.04, Rocky 10 and Leap 16 (a bogus syscall is reported, so the check is real); `openat2`
  is known on x86_64 and i386. Loading into a kernel was not possible (containers get EPERM
  on the audit netlink socket), so event matching itself is untested.
- ✅ ~~**auditd — `disp_qos`/`dispatcher` keywords** may be rejected by auditd ≥3.0 (all targets);
  verify and likely delete; add a pre-restart config check.~~ Resolved 2026-10-10: auditd 4.x
  accepts both but prints "option is deprecated" and ignores them (unknown keywords are fatal,
  so the parse check is meaningful). `disp_qos` replaced by its successors `q_depth = 2000` /
  `overflow_action = SYSLOG`. The rendered auditd.conf parses without warnings on all four
  distributions (`auditd -f` reaches the netlink step). No pre-restart check added: auditd
  has no config-test mode, and `auditd -f` on a live host would start a second daemon.
- ✅ ~~**logging — no `validate:` before syslog-ng restart** (a bad template kills all logging);
  add `validate: 'syslog-ng -s -f %s'`.~~ Resolved 2026-10-10 with `--check-startup` instead
  of `--syntax-only`: the latter accepted a drop-in with an undefined source that the restart
  then refused. `syslog-ng.conf` is validated with `syslog-ng --check-startup --cfgfile=%s`
  (includes the conf.d drop-ins); after all drop-ins are placed the logging role (and the
  webhook role after its drop-in) runs `syslog-ng --check-startup`, so the play fails before
  the restart/reload handler. syslog-ng 4.8–4.9 on all four distributions; a broken drop-in
  failed the run with syslog-ng still active; a valid config passed; the check did not touch
  a live disk-buffer. It takes ~15 s per check.
- ✅ ~~**logging — duplicate logrotate stanzas** make logrotate *skip* whole files (it errors on
  duplicates, contrary to the "last wins" comment) — drop the role-local stubs.~~ Resolved
  2026-10-06. On a host with the packages installed, `/etc/logrotate.d/security` was being
  skipped entirely (duplicates of fail2ban's file everywhere, ClamAV's `freshclam.log` on
  Debian/Ubuntu, Rocky's aide glob), so audit/sudo/lynis/… logs never rotated. One owner per
  file now (rule in [logging README](roles/logging/README.md#a-year-of-history)): package
  files are replaced in place by the role that installs the package (syslog-ng → logging,
  fail2ban/Suricata → ids, aide → security_scanning), the `aide-check`/`security-scan` stubs
  are removed, playbook-only logs stay in `security`. The logging role now owns the distro's
  syslog logrotate file so auth/syslog/messages/kern keep 52 weeks again; syslog-ng reopens
  via `syslog-ng-ctl reopen` (the egress log's stanza never signalled syslog-ng — fixed);
  rsyslog is purged on Debian/Ubuntu. unattended-upgrades now runs dpkg with
  `--force-confdef --force-confold` — without it, any package whose conffile the playbook
  edits (`syslog-ng-core`, `fail2ban`, `suricata`, `psad`) was *held back* from security
  updates whenever it shipped a new default. `post_tasks` dry-run logrotate (`-d`, openSUSE:
  `logrotate-all`'s file list) and fail the play on any config error. Checked on Debian 13,
  Ubuntu 26.04, Rocky 10 and Leap 16 containers: dry run clean, `logrotate -f` rotates
  auth/secure + syslog/messages and syslog-ng writes to the new files.
- ✅ ~~**security_scanning — Debian's `dailyaidecheck.timer` fails nightly**~~ (found
  2026-10-06): the aide package enables it; it runs as `_aide` against the root-only
  `/var/lib/aide` (`mkdir … Permission denied`, confirmed on Debian 13/Ubuntu 26.04) and would
  duplicate the role's check via `mail(1)`. The role now stops and masks it.
- ✅ **RESOLVED** (2026-10-06: auditd is the only rotator — the logrotate stanza is gone from the
  template and removed from existing hosts; `num_logs` defaults to 75 × 50 MiB ≈ 52 weeks at an
  assumed ~10 MiB/day, documented in the [auditd README](roles/auditd/README.md#keeping-a-year-of-history);
  `space_left` 1024 MiB emails via Postfix's local sendmail, `admin_space_left` 256 MiB suspends)
  — ~~**auditd — two rotation mechanisms on `audit.log`:** auditd rotates it itself
  (`max_log_file_action = ROTATE`, `num_logs = 5`) *and* `/etc/logrotate.d/security` rotates it
  weekly with a SIGHUP, which makes auditd reload its config but not necessarily reopen the
  file; both rename to `audit.log.1`. Pick one (RHEL guidance: `max_log_file_action = IGNORE`
  + logrotate postrotate `kill -USR1 auditd`/`service auditd rotate`, or drop the logrotate
  stanza and size `num_logs` for a year).~~
- ✅ **RESOLVED** (2026-10-06: psad removed — tasks, variables, docs, molecule; existing hosts
  get its blocks flushed, the service stopped and the package purged; leftover `psad_*`
  variables warn. Port scans: CrowdSec's `crowdsecurity/iptables` collection (when
  `crowdsec_enabled`), Suricata when enabled) — ~~**ids — PSAD sees few packets through UFW's rate-limited logging.** UFW `low` logging is
  limited to ~3 lines/min (burst 10), while psad's danger levels count packets (DL4 = 1 500,
  DL5 = 10 000), so auto-block at the default level 5 and mail at level 4 will rarely fire.
  Options: lower `psad_auto_block_danger_level`/`psad_email_alert_danger_level`, lower psad's
  DANGER_LEVEL1..5 packet thresholds, or add a higher-rate LOG rule in UFW's `after.rules`
  (more kernel-log volume). Judgment call, not changed.~~
- ✅ ~~**security_scanning — rkhunter `--propupd` re-baselines every run** (the "stat check" it
  claims doesn't exist) → would whitewash a compromise. Guard on the db file timestamp/marker.~~
  Resolved 2026-10-10: the playbook builds the baseline only when `rkhunter.dat` has no
  `File:` entries (Debian/Ubuntu's package builds it at install); afterwards only
  `rkhunter-post-update.sh`, hooked as `ExecStartPost=` drop-ins on the same updater units as
  the AIDE refresh, rebuilds it, and only when a fingerprint of the installed package set
  changed. (File timestamps don't work: on Rocky a plain `rpm -q` touches
  `rpmdb.sqlite-shm`, and dpkg rewrites its status file after postinst.) Checked on Debian
  13, Rocky 10 and Leap 16: second playbook run changed=0, hook untouched without a package
  change, rebuilt after installing one, untouched again after.
- ✅ ~~**nullmailer — `remotes` group `mail`** is Debian-specific; on RHEL/openSUSE nullmailer runs
  as `nullmail` and can't read `root:mail 0640` → delivery silently queues forever.~~ Superseded:
  nullmailer was replaced by a Postfix null client (`mail_relay` role) on all four distros; its
  credentials file is `root:root 0600` and opened by Postfix as root. Alert scripts now send with
  `sendmail -t -i` instead of `mail(1)`.
- ✅ ~~**tailscale/wireguard — no disable path:** `*_enabled: false` skips the role entirely, leaving
  the daemon running and UFW rules in place. Mirror cloudflared's removal block.~~ Resolved
  2026-10-10: both roles always run (playbook `when:` dropped) and branch internally.
  Tailscale (`tasks/remove.yml`): `tailscale logout`, stop/disable, release hold, remove
  package, `/var/lib/tailscale`, repo, keyring/RPM key, vendor list. WireGuard
  (`tasks/remove.yml`): stop/disable `wg-quick@wg0`, delete wg0.conf/.key/.pub,
  remove wireguard-tools unless another tunnel's .conf exists. Both refuse to run while
  Ansible connects over that VPN. UFW rules are left to the prune step (they are `[managed]`
  and no longer recorded). Checked: Tailscale installed then removed on Debian 13, Rocky 10,
  Leap 16 (second run changed=0); WireGuard up on Debian 13, removed, prune deleted both
  rules, lockout guard fired with `ansible_host` = `wireguard_ip`; no-op on hosts without
  them. `tailscale logout` against a real tailnet was not exercised.
- ✅ ~~**wireguard — umask race on key gen** (`wg genkey >` before the 0600 chmod; mitigated by the
  0700 dir). One-liner: `umask 077 && wg genkey …`.~~ Resolved 2026-10-10 as suggested.
- ✅ ~~**backup — no failure alerting** despite the README claim; add `OnFailure=` + notify unit
  (docker role has the reusable pattern). And restic secret prints under `--check --diff` (add `no_log`).~~
  Resolved 2026-10-10: backup/prune/check have `OnFailure=restic-notify@%n.service`
  (journal tail via `sendmail -t -i`); `restic-backup.sh` touches
  `/var/lib/restic/last-success` on success and `restic-stale-check.timer` (daily 09:00)
  mails when it is older than `backup_max_age_hours` (36, advanced.yml), so a backup that
  never runs is reported too. The env file task has `diff: false` + `no_log` (sentinel keys
  absent from `--check --diff` output). Found on the way: `restic-backup.sh.j2` never
  rendered (`${#STOPPED_SERVICES[@]}` opened a Jinja comment) so the role always failed, and
  restic on Rocky/Leap refused to run without `$HOME` (`CacheDirectory=restic` +
  `RESTIC_CACHE_DIR` added); `TimeoutStartSec=14400    # 4 hours` was an invalid value.
  Checked on Debian 13, Rocky 10, Leap 16: all three services succeed, `systemd-analyze
  verify` clean, a failing backup mailed its journal, the stale check mailed at 40 h and for
  "never" at 37 h and stayed quiet when fresh.
- 🔧 **repo-wide — phantom `monitoring` role:** 16 `monitoring_*` vars + `vault_netdata_claim_token`
  defined and documented, but no role/playbook entry exists. Add the role or strip the vars.
- ✅ ~~**repo-wide — dead `vault_swarm_*` block** in `secrets.yml.example` (swarm mode is rejected by
  the validator)~~ Resolved 2026-10-10 (block removed; `ci/test-vault/secrets.yml` had none).
  `community.docker` in requirements.yml stays: Molecule's docker driver and the container
  smoke tests need it (CLAUDE.md).

- ✅ ~~**security_scanning — AIDE post-update refresh fires on every updater run on Rocky/Alma**
  (found 2026-10-10)~~ Resolved 2026-10-10: `aide-post-update.sh` skipped unless
  `find <rpm dbpath> -newer <db>` matched, but on Rocky 10 a plain `rpm -q` updates
  `rpmdb.sqlite-shm`, so AIDE re-baselined after every daily `dnf-automatic-install` run.
  Both hooks now call one shared helper, `/usr/local/sbin/package-set-state`
  ([files/package-set-state.sh](roles/security_scanning/files/package-set-state.sh)), which
  compares a fingerprint of the installed-package list with a per-tool state file
  (`/var/lib/aide/package-set.sha256`, `/var/lib/rkhunter/db/package-set.sha256`); the
  fingerprint taken before a rebuild is committed only after it succeeds, and the playbook
  records it right after the first `aide --init`. Checked on Debian 13, Rocky 10 and Leap 16
  with a test updater unit carrying both drop-ins: `rpm -q`/`dpkg -l` plus repeated runs left
  both baselines untouched; installing a package rebuilt both, once.
- ✅ ~~**firewall — UFW on a minimal openSUSE Leap 16 has no iptables** (found 2026-10-10)~~
  Resolved 2026-10-10: openSUSE's `ufw` package declares no iptables dependency at all
  (`zypper info --requires ufw`: python3, systemd, bash-completion), so `ufw status` failed
  "Couldn't determine iptables version" wherever iptables was not already installed. The
  firewall role now installs `iptables` (nf_tables build) with UFW on openSUSE. A fresh Leap 16
  systemd container converges, is idempotent, and passes the firewall scenario's side_effect
  and verify playbooks. Debian/Ubuntu (`Depends: iptables`) and EPEL's ufw (`Requires:
  iptables`, provided by `iptables-nft`) already pull it in.

## Remaining — Low (condensed)

✅ Resolved 2026-10-10 (re-verified against the tree first):

- ~~Stale `group_vars/all.yml` path references~~ — every live reference in roles, playbook,
  packer and READMEs now names `quickstart.yml`, `features.yml` or `advanced.yml`. Left on
  purpose: `CLAUDE.md` (project instructions — owner to update), `roles/bunkerweb/` tasks and
  templates (out of scope this round) and `docs/monitoring-server/` (pending monitoring design).
- ~~Ubuntu "24.04" drift~~ — already fixed in `docker/main.yml` and `playbook.yml`; the
  remaining 24.04 mentions are about the control node and correct.
- ~~README/variable-table mismatches~~ — webhook README documents the real `webhook_targets`
  dict schema (`name`, `url`, `type`, `alert_level`) and drops the nonexistent
  `webhook_min_severity`; wireguard README drops `wireguard_persistent_keepalive` (fixed at 25
  in the templates), adds `wireguard_mtu` / `wireguard_client_configs_dir`, fixes the
  admin-peers file; bunkerweb README default `"1"` (was `1.6.1`); tailscale
  `headscale_control_url` was already gone.
- ~~`MaxAuthTries 3` self-lockout~~ — note + `IdentitiesOnly yes` example in sshd_config.j2 and
  the ssh README.
- ~~Dead handlers~~ — `Reload sysctl settings` (base), `Restart tailscaled` (tailscale; file
  removed) and `Update ClamAV signatures` (security_scanning) were never notified; removed.
- ~~Misleading `ignore_errors` comments~~ — base `banner.yml` (state: absent never errors; flag
  removed); base `services.yml` claimed real failures still surface, but `ignore_errors` hid all
  of them: now loops only over units `service_facts` finds, without `ignore_errors`. That also
  exposed wrong openSUSE unit names (`avahi`, `nfsd` → `avahi-daemon`, `nfs-server`), so those
  two were never disabled on Leap.
- ~~rsyslog / disp_qos leftovers~~ — auditd tasks, templates, vars and README, logging README
  (queue dir, drop-in path) and playbook comments now say syslog-ng; `disp_qos` was already fixed.
- ~~TOTP `-w 3` comment~~ — now "current code ±1 step (≈ ±30 s)".
- Repo-wide sweep for nullmailer, snort, psad, tigervnc, iptables-persistent, Debian 12 /
  bookworm, Rocky 9 / el9, top-level `ansible_os_family`, `apt_repository`: every hit is an
  intentional migration/removal path or history note; nothing live was stale.

Open (found during this pass — trade-offs, not fixed):

- ✅ ~~**webhook — fail2ban filters never fire.**~~ — the logging role's `syslog-ng.conf` now
  defines `s_fail2ban`, a file source following `/var/log/fail2ban.log` (program `fail2ban`,
  facility `auth`, fail2ban's level as severity, line time via date-parser, rotation followed
  after `flushlogs`). Defined unconditionally so 90-webhook/50-remote never reference a missing
  source whatever `fail2ban_enabled` is; `--check-startup` checked with webhook on/off × log
  present/absent. Forwarded to the remote collector too. The webhook alerts `pam-generic` bans at
  once and summarises every other jail per window; only `Ban <ip>` lines (not "Restore Ban") and
  only lines < 10 min old (first read of an existing file starts at the top). fail2ban's own log
  and logrotate are unchanged. Found while fixing: the old 90-webhook.conf did not load at all
  with any target (`$(extract-content)` is no syslog-ng template function), Slack/Discord bodies
  posted only `[host]` (unquoted `--pair`), the http() module package was never installed
  (Rocky/Leap ship it separately), and the auditd plugin config (`path = syslog`,
  `type = builtin`) was rejected by audit 4 so no audit record reached syslog at all — all fixed.
- ✅ ~~**webhook — `key="privileged"` matches no audit rule**~~ — decision: forward
  `privileged-commands` for everyone, digested. Per admin (auid) and host, a patterndb rule
  (`/etc/syslog-ng/webhook-privileged-commands.pdb`) posts the first command at once; two
  grouping-by stages count the burst per program, then per admin, and post one digest (total,
  distinct programs with counts, max 15) after `webhook_grouping_window_seconds` without a new
  command; no digest for a single command. Fields come from `linux-audit-parser` (decodes hex
  `comm`). Other keys cross-checked against audit.rules.j2: all exist; `useradd`/`userdel`/
  `usermod` are shadowed by the earlier `privileged-commands`/`root-commands` exec rules when run
  with sudo (documented in the filter; the account change still alerts via `identity`). Also
  fixed the grouping-by off-by-one (the aggregate counts its own synthetic copy of the last
  message) in the existing fail2ban/UFW/Suricata summaries.
- ✅ ~~**webhook — per-target `alert_level` is not implemented**~~ — implemented as a syslog
  severity threshold per target (`critical`/`error`/`warning`/`notice`/`info`/`all`, default
  `all` = previous behaviour), asserted in the webhook role. Each route sets a severity
  (auditd changes/pam-generic/UFW/Suricata warning; privileged-commands and sshd summaries
  notice; scans keep crit). Covered by the new `molecule/webhook` scenario (Debian 13, Rocky 10;
  Leap 16 run by hand), added to all CI matrices.
- **backup — `vault_backup_sftp_key` is not deployed** by any role; docs/sftp-backup asks users
  to keep it in the vault and install it by hand (documented in secrets.yml.example).

## Suggested diagrams

GitHub renders ```mermaid``` blocks natively. All added ones were rendered with mermaid-cli
11.4.2 to check the syntax.

- ✅ ~~**Role pipeline + bootstrap boundary** (main README, "Architecture")~~ — added; `*` marks
  off-by-default roles. (No "gated on firewall+mail" edge: the playbook does not gate on that.)
- ✅ ~~**Defense-in-depth funnel for one SSH connection** (main README)~~ — added under
  "Defence in depth", in the order a connection meets the layers (fail2ban/CrowdSec chains
  before UFW; knockd replaces the UFW limit rule when enabled).
- ✅ ~~**DOCKER-USER Mode A vs Mode B packet flow** (docker README)~~ — added as the
  [Container traffic and UFW](roles/docker/README.md#container-traffic-and-ufw) diagram.
- ✅ ~~SSH auth flow (ssh README) and firewall rule ownership (firewall README)~~ — already present.
- **project-admin vs superuser access matrix** over project dirs (docker README) — not added
  (privilege model out of scope this round).
- ✅ ~~**Remote-access decision tree**~~ — [docs/remote-access.md](docs/remote-access.md) ,
  linked from the knockd, tailscale, wireguard and cloudflared READMEs and the main README.
- ✅ ~~**Alert path**~~ — mail_relay README "How alerts leave the host" (Postfix null client,
  disk queue, Proton Bridge lane, webhook and remote-syslog lanes).
- ✅ ~~**auditd event lifecycle**, **fail2ban ban pipeline**~~ — auditd and ids READMEs.
  **agent→manager flow** (wazuh) — not added.

## Test & CI expansion plan

- **Own molecule scenario next (highest value):** `users` (lockout-critical; suspension/sudoers/
  project-admin logic; fully container-testable), `backup` (end-to-end with a local restic repo),
  `knockd` (same UFW machinery as the passing firewall scenario).
- **Combined `hardening` scenario:** auditd (`augenrules --check`) + logging + ids (fail2ban) +
  mail_relay + webhook converged together — exercises the inter-role alert plumbing and would have
  caught the `logging_enabled: false` end_host bug. *Partly done:* `molecule/webhook` converges
  logging + ids (fail2ban) + webhook; auditd and mail_relay are still missing from it.
- **Smoke-test only in containers** (render + config-validate; no live service): falco, wazuh_agent,
  tailscale/cloudflared/wireguard, docker/bunkerweb (DinD), gui.
- **Cheap repo-level CI checks** (add alongside the existing conflict-check):
  - ~~`template-exists`, `vault-example-sync`, `vars-consumed`, `role-parity`~~ Done 2026-10-10:
    `ci/check-template-exists.py`, `ci/check-vault-example-sync.py`, `ci/check-vars-consumed.py`,
    `ci/check-role-parity.sh` (stdlib/bash only), wired into the lint job on GitHub, Gitea,
    Forgejo, GitLab and Bitbucket and documented in ci/README.md . First run found: a dead
    `vault_storage_tls_key` (GlusterFS placeholder, removed), an undocumented
    `vault_backup_sftp_key` (added to the example), `wazuh_manager_enrollment_port` never used
    (now rendered into ossec.conf's `<enrollment><port>`), `k8s_storage_volumes` (reserved,
    allow-listed). `monitoring_*` and the informational `syslog_remote_facilities` are
    allow-listed with reasons. Each check was negative-tested with a planted fault.
  - ~~lint ban on `meta: end_host` inside `roles/`.~~ Done: `ci/check-no-end-host.sh` .
- **A real SSH login round-trip** in `molecule/ssh` (generate a keypair in prepare, install for
  testadmin, `ssh -o BatchMode=yes … true`) is the gold-standard guard for the PAM lockout — it
  needs a real keypair in the harness (the current converge uses a synthetic key), so it's left as
  a follow-up; the PAM control-flag assertion added this session is the deterministic stand-in.

## Notes / environment

- The two auditd fixes and the RHEL/openSUSE-specific items are marked 🧪 — I could not execute
  those distros here; confirm on a real RHEL 9 / Leap 16 host.
- Five leftover `.claude/worktrees/` agent worktrees still exist (some with unmerged commits like
  "fix Cloudflare egress firewall rules") — untouched, flagged for your triage.
- WSL2: the host `modprobe ip6table_filter` used for the firewall molecule scenario does not
  survive a WSL restart (noted in `molecule/firewall/prepare.yml`).
- The claude.ai Gmail/Calendar/Drive MCP connectors reported as needing authorization this session
  (irrelevant to this work; authorize via claude.ai connector settings if you want them).

Full per-role subagent reports are saved under
`scratchpad/reviews/{bootstrap,container-workload,detection,network-access,repo-wide}.md`.
