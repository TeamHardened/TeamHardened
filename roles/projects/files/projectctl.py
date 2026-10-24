#!/usr/bin/python3 -I
# /usr/local/sbin/projectctl
# Managed by Ansible (projects role) — do not edit manually.
#
# §doc projects.helper — projectctl: root switches accounts, runs nothing
# Runs, updates, rolls back and cleans up rootless Compose projects, on
# either engine (settings.engine in projects.json): Podman, or Docker, where
# each account runs its own rootless dockerd.
# Runs as root, but never runs a container as root: root only switches
# between unprivileged accounts (runuser), so no account needs any right over
# another one.
#
#   ct-<project>        runs the project's containers. Egress: DNS + its own
#                       egress_ports only. It never pulls or builds.
#   ct-pull             pulls every image from registries (tcp/443) and hands
#                       it over as an OCI archive. Runs no containers.
#   ct-build-<project>  builds the project's `build:` services. Its output
#                       only ever reaches that project.
#
# Integrity: an image reaches a project account only as an archive that root
# checks after loading — the loaded image ID (the hash of the image's
# configuration, which lists the hashes of all its layers) must equal the ID
# of what ct-pull or the builder produced. Archives are written in the
# image's own format (OCI or Docker), so nothing is converted and the ID is
# preserved. The registry digest does not survive `podman save` (the
# manifest is re-encoded), so Compose is pointed at the verified image ID
# through a generated override file instead.
#
# Commands:
#   projectctl subid-ensure <account>   allocate a subordinate ID range
#   projectctl start <project>          start (boot, systemd unit)
#   projectctl stop <project>           stop (shutdown, systemd unit)
#   projectctl update [<project> ...]   pull/build, update, roll back
#   projectctl gc                       remove images no project needs
#
# Python standard library only, -I (isolated mode): no user site-packages or
# environment variables can change which modules this root program loads.

import atexit
import contextlib
import datetime
import fcntl
import grp
import json
import os
import pwd
import shutil
import subprocess
import sys
import tempfile
import time

CONFIG_FILE = "/etc/projects/projects.json"
OVERRIDE_DIR = "/etc/projects/overrides"
SUBID_HIGH_WATER = "/var/lib/projects/subid-next"
LOCK_FILE = "/run/projectctl.lock"
ENV_PATH = "/usr/local/sbin:/usr/local/bin:/usr/sbin:/usr/bin:/sbin:/bin"


def load_config():
    with open(CONFIG_FILE, encoding="utf-8") as f:
        return json.load(f)


CFG = load_config()
S = CFG["settings"]
IMAGES_DIR = S["images_dir"]
STATE_DIR = os.path.join(IMAGES_DIR, "state")
SHARED_DIR = os.path.join(IMAGES_DIR, "shared")
PRIVATE_ROOT = os.path.join(IMAGES_DIR, "projects")
BUILD_ROOT = os.path.join(IMAGES_DIR, "builds")
LOG_FILE = S["log_file"]
ENGINE = S.get("engine", "podman")             # podman | docker
ENGINE_CLI = S.get("engine_cli", "/usr/bin/podman")
ENGINE_SOCKET = S.get("engine_socket", "podman/podman.sock")  # under /run/user/<uid>


class Failure(Exception):
    """A project-level failure: logged, alerted, next project continues."""


# =============================================================================
# Logging and alerts
# =============================================================================

def log(msg):
    line = "[%s] %s" % (datetime.datetime.now().strftime("%Y-%m-%d %H:%M:%S"), msg)
    print(line, flush=True)
    try:
        with open(LOG_FILE, "a", encoding="utf-8") as f:
            f.write(line + "\n")
    except OSError:
        pass


def alert(project, subject, body, severity="warning"):
    """Raise an alert for the security list and the project's project-admins.

    host-alert (base role) records it in syslog, from where it is emailed
    and forwarded off-host; it adds the subject prefix.
    """
    log("  alert raised: %s" % subject)
    with contextlib.suppress(OSError, subprocess.SubprocessError):
        subprocess.run(["/usr/local/sbin/host-alert", "--tag", "projects-update",
                        "--severity", severity, "--subject", subject],
                       input=body.encode(), timeout=60, check=False)
    with contextlib.suppress(OSError, subprocess.SubprocessError):
        subprocess.run(["/usr/local/sbin/notify-project-admins.sh", project, subject, severity],
                       input=body.encode(), timeout=60, check=False)


# =============================================================================
# Running commands as an account
# =============================================================================

def account_env(account):
    pw = pwd.getpwnam(account)
    run = "/run/user/%d" % pw.pw_uid
    return pw, {
        "HOME": pw.pw_dir,
        "USER": account,
        "LOGNAME": account,
        "PATH": ENV_PATH,
        "XDG_RUNTIME_DIR": run,
        "DBUS_SESSION_BUS_ADDRESS": "unix:path=%s/bus" % run,
        # docker-compose (and the docker CLI) talk to the account's own
        # rootless engine: its Podman API socket, or its own dockerd's
        # socket. Only that account can open it.
        "DOCKER_HOST": "unix://%s/%s" % (run, ENGINE_SOCKET),
        "LANG": "C.UTF-8",
    }


def as_account(account, argv, cwd=None, check=True, capture=True, timeout=1800, extra_env=None):
    """Run argv as `account` with a clean environment (no root env leaks)."""
    pw, env = account_env(account)
    env.update(extra_env or {})
    cmd = ["runuser", "-u", account, "--", "env", "-i"]
    cmd += ["%s=%s" % kv for kv in sorted(env.items())]
    cmd += list(argv)
    res = subprocess.run(cmd, cwd=cwd or pw.pw_dir, capture_output=capture,
                         text=True, timeout=timeout, check=False)
    if check and res.returncode != 0:
        detail = (res.stderr or res.stdout or "").strip().splitlines()[-5:]
        raise Failure("%s failed as %s (exit %d): %s"
                      % (" ".join(argv[:3]), account, res.returncode, " | ".join(detail)))
    return res


# §doc projects.engine — Podman or rootless Docker, the same steps
# Docker engine: each account's dockerd must run before its CLI can do
# anything. Project accounts run theirs always (their unit is enabled);
# ct-pull and builders only while this program uses them, so their memory
# (about 200 MB each) is not spent idle: started here on first use, stopped
# when the program ends.
_DAEMON_READY = set()
_IN_USE = {}  # account -> open lock file, held shared while this process uses its daemon


def user_systemctl(account, *args):
    pw = pwd.getpwnam(account)
    run = "/run/user/%d" % pw.pw_uid
    return subprocess.run(["runuser", "-u", account, "--", "env", "-i", "XDG_RUNTIME_DIR=" + run,
                           "DBUS_SESSION_BUS_ADDRESS=unix:path=%s/bus" % run, "systemctl", "--user", *args],
                          capture_output=True, text=True, timeout=120, check=False, cwd="/")


def ensure_daemon(account):
    if ENGINE != "docker" or account in _DAEMON_READY:
        return
    # Several projectctl processes (two projects starting at boot, an update
    # and a scan) can need ct-pull's daemon at once. Each holds a SHARED lock
    # on the account while it uses the daemon; it is stopped only by a
    # process that can then take the lock EXCLUSIVELY, i.e. the last user
    # (stop_on_demand_daemons). Taken before the daemon is started, so a
    # stop in progress finishes before this process starts it again.
    lock = open("/run/projectctl-daemon-%s.lock" % account, "a")
    fcntl.flock(lock, fcntl.LOCK_SH)
    _IN_USE[account] = lock
    if user_systemctl(account, "is-active", "--quiet", "docker.service").returncode != 0:
        user_systemctl(account, "reset-failed", "docker.service")
        res = user_systemctl(account, "start", "docker.service")
        if res.returncode != 0:
            raise Failure("could not start the rootless Docker daemon of %s: %s"
                          % (account, (res.stderr or res.stdout).strip()[-200:]))
    for _ in range(60):
        if as_account(account, [ENGINE_CLI, "info", "--format", "{{.ID}}"], check=False, timeout=30).returncode == 0:
            _DAEMON_READY.add(account)
            return
        time.sleep(1)
    raise Failure("the rootless Docker daemon of %s does not answer" % account)


@atexit.register
def stop_on_demand_daemons():
    """Stop the daemons of accounts that run no containers (ct-pull,
    builders: their unit is not enabled) once no process uses them."""
    for account, lock in sorted(_IN_USE.items()):
        with contextlib.suppress(Exception):
            fcntl.flock(lock, fcntl.LOCK_UN)
            if user_systemctl(account, "is-enabled", "--quiet", "docker.service").returncode != 0:
                try:
                    fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
                except BlockingIOError:
                    continue  # another process still uses it; it stops it
                user_systemctl(account, "stop", "docker.service")
        lock.close()


def engine(account, *args, check=True, timeout=1800, extra_env=None):
    """The engine's CLI (podman or docker) as `account`."""
    ensure_daemon(account)
    return as_account(account, [ENGINE_CLI, *args], check=check, timeout=timeout, extra_env=extra_env)


def id_ref(image):
    """An image ID as the engine accepts it where an image is named: Docker
    refuses a bare 64-hex string there ("cannot specify 64-byte hexadecimal
    strings", taken for a repository name) and wants "sha256:<id>"."""
    return "sha256:" + bare(image) if ENGINE == "docker" else image


def bare(image):
    """An image ID without its "sha256:" prefix (the engines print both forms)."""
    return image[7:] if image.startswith("sha256:") else image


def image_id(account, ref):
    """Full image ID of `ref` in the account's storage, or None."""
    res = engine(account, "image", "inspect", "--format", "{{.Id}}", ref, check=False)
    out = bare(res.stdout.strip())
    return out if res.returncode == 0 and out else None


# =============================================================================
# Project helpers
# =============================================================================

def project(name):
    try:
        return CFG["projects"][name]
    except KeyError:
        raise SystemExit("unknown project: %s (not in %s)" % (name, CONFIG_FILE))


def project_dir(name):
    """A projects checkout, or (internal projects such as the WAF)
    the directory the role rendered the Compose file into."""
    return project(name).get("dir") or os.path.join(S["projects_dir"], name)


def compose_file(name):
    return os.path.join(project_dir(name), project(name)["compose_file"])


def override_file(name):
    return os.path.join(OVERRIDE_DIR, name + ".json")


def compose(name, *args, with_override=True, check=True, timeout=1800):
    p = project(name)
    argv = [S["compose_bin"], "-p", name, "-f", compose_file(name)]
    if with_override and os.path.exists(override_file(name)):
        argv += ["-f", override_file(name)]
    argv += list(args)
    return as_account(p["account"], argv, cwd=project_dir(name), check=check, timeout=timeout)


def compose_config(name):
    """The normalised Compose model, from the project's own file only.

    `config` needs no network and no running daemon; it resolves variables,
    extends and every short/long syntax into one JSON structure.
    """
    res = compose(name, "config", "--format", "json", with_override=False)
    return json.loads(res.stdout)


def service_order(cfg):
    """Service names, dependencies first (Kahn's algorithm)."""
    services = cfg.get("services", {})
    deps = {}
    for svc, scfg in services.items():
        raw = scfg.get("depends_on") or {}
        deps[svc] = {d for d in (raw if isinstance(raw, (list, dict)) else []) if d in services}
    order, ready = [], sorted(s for s in services if not deps[s])
    while ready:
        node = ready.pop(0)
        order.append(node)
        for svc in sorted(services):
            if node in deps[svc]:
                deps[svc].discard(node)
                if not deps[svc] and svc not in order and svc not in ready:
                    ready.append(svc)
    return order + sorted(s for s in services if s not in order)  # cycles last


# =============================================================================
# State (root-owned, the only source of truth for what may be deleted)
# =============================================================================

def state_path(name):
    return os.path.join(STATE_DIR, name + ".json")


def load_state(name):
    try:
        with open(state_path(name), encoding="utf-8") as f:
            st = json.load(f)
    except (OSError, ValueError):
        st = {}
    st.setdefault("current", {})
    st.setdefault("previous", [])
    st.setdefault("held", {})
    st.setdefault("build_head", None)
    st.setdefault("commit", None)          # the last commit applied and healthy
    st.setdefault("held_commit", None)     # a commit refused or rolled back
    return st


def save_state(name, st):
    tmp = state_path(name) + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(st, f, indent=2, sort_keys=True)
    os.chmod(tmp, 0o600)
    os.replace(tmp, state_path(name))


# §doc projects.override — The Compose override: verified IDs, no-new-privileges
def write_override(name, images, services, cfg):
    """Point every service at a verified image ID; add no-new-privileges.

    The project's Compose file is never modified. This file is root-owned
    and readable by the project account only (root:ct-<project> 0640).
    """
    out = {"services": {}}
    for svc in services:
        entry = {}
        if svc in images:
            entry["image"] = id_ref(images[svc])
            entry["pull_policy"] = "never"
        own = cfg.get("services", {}).get(svc, {}).get("security_opt") or []
        if S["no_new_privileges"] and not any(str(o).startswith("no-new-privileges") for o in own):
            # Podman has no host-wide no-new-privileges switch (Docker's
            # daemon.json has one), so it is added per service. It stops a
            # process inside the container from gaining privileges through
            # setuid/setgid binaries or file capabilities. Not added where the
            # Compose file already sets it: Compose merges security_opt lists
            # and rejects a duplicate entry (found in testing).
            entry["security_opt"] = ["no-new-privileges:true"]
        out["services"][svc] = entry
    path = override_file(name)
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(out, f, indent=2, sort_keys=True)
    gid = grp.getgrnam(project(name)["account"]).gr_gid
    os.chown(tmp, 0, gid)
    os.chmod(tmp, 0o640)
    os.replace(tmp, path)


# §doc projects.image-supply — Pull, build, hand over, verify
# =============================================================================
# Image supply: pull (ct-pull) or build (ct-build-<project>), hand over, verify
# =============================================================================

def private_dir(name):
    return os.path.join(PRIVATE_ROOT, name)


def build_dir(name):
    return os.path.join(BUILD_ROOT, name)


# §doc projects.hand-over — The image ID check
def hand_over(name, producer, ref, image, out_dir):
    """Save `ref` (ID `image`) as `producer`, load it into the project
    account, and verify the loaded ID. Skipped when already present."""
    account = project(name)["account"]
    if image_id(account, id_ref(image)) == image:
        return
    final = os.path.join(out_dir, bare(image) + ".tar")
    # An archive left over from an earlier, interrupted run is used if it
    # loads and passes the ID check. If it does not, it is replaced by a
    # fresh one from the producer (the trusted source) and checked again;
    # only a fresh archive that fails is refused.
    for fresh in ([False, True] if os.path.exists(final) else [True]):
        if fresh:
            save_archive(producer, ref, image, final)
        res = engine(account, "load", "--quiet", "--input", final, check=False)
        got = image_id(account, id_ref(image))
        if res.returncode == 0 and got == image:
            break
        if not fresh:
            log("    archive %s from an earlier run did not load or match — saving it again"
                % os.path.basename(final))
            os.unlink(final)
            continue
        if res.returncode != 0:
            raise Failure("%s load of %s failed as %s: %s" % (ENGINE, ref, account,
                          " | ".join(res.stderr.strip().splitlines()[-3:])))
        raise Failure("image ID check FAILED for %s: expected %s, loaded %s — the archive "
                      "was altered or replaced; refusing to use it" % (ref, image, got))
    # A tag per kept image: an untagged ("dangling") image is what any
    # image-prune would delete, and a rollback target must survive one.
    engine(account, "tag", id_ref(image), keep_tag(name, image))


def save_archive(producer, ref, image, final):
    """Write `image` as an archive, atomically (partial file, then rename)."""
    partial = final + ".partial"
    with contextlib.suppress(FileNotFoundError):
        os.unlink(partial)
    # Save in the image's OWN format. `podman save --format oci-archive`
    # converts an image published with Docker's v2 manifest (much of
    # Docker Hub) and rewrites its configuration, so its ID changes and
    # the ID check would refuse a genuine image (found in testing:
    # busybox:1.34). A matching archive format converts nothing.
    if ENGINE == "podman":
        mtype = engine(producer, "image", "inspect", "--format", "{{.ManifestType}}", image).stdout
        fmt = "docker-archive" if "docker" in mtype else "oci-archive"
    # Saved by image ID, not by name: an archive of "name:tag@sha256:<registry
    # digest>" records that digest, and `podman load` refuses it because the
    # saved manifest (re-encoded) no longer matches it (found in testing with
    # the digest-pinned BunkerWeb images). The name is not needed: Compose
    # runs the ID, and hand_over() tags the loaded image.
    if ENGINE == "podman":
        engine(producer, "save", "--quiet", "--format", fmt, "-o", partial, image)
    else:
        # Docker writes one archive format that keeps the image as it is
        # (its ID is unchanged after `docker load`: phase 0 of
        # docs/design/rootless-docker-plan.md).
        engine(producer, "save", "-o", partial, id_ref(image))
    os.chmod(partial, 0o640)  # group: ct-images (shared) or the project's own group
    os.replace(partial, final)


def keep_tag(name, image):
    return "localhost/projects/%s:%s" % (name, bare(image)[:20])


def pull_image(name, ref):
    """Pull `ref` as ct-pull. A digest-pinned reference is verified by the
    pull itself against the registry."""
    acct = S["pull_account"]
    authfile = os.path.join(S["auth_dir"], name + ".json")
    args = ["pull", "--quiet"]
    private = os.path.exists(authfile)
    if "@sha256:" in ref:
        # A digest-pinned reference names fixed content: if ct-pull already
        # holds it there is nothing new to fetch, so the registry is not
        # asked again every update (Docker Hub counts every manifest request
        # against its anonymous pull limit).
        cached = image_id(acct, ref)
        if cached:
            log("    %s: pinned by digest and already pulled — not fetched again" % ref)
            return cached, (private_dir(name) if private else SHARED_DIR)
    extra_env, config_dir = None, None
    if private:
        # Credentials for this project's private registry: the image goes to
        # the project's own directory, never the shared one. Podman reads
        # the file itself; Docker reads config.json in DOCKER_CONFIG (the
        # same JSON format), so it gets a private copy for this pull only.
        if ENGINE == "podman":
            args += ["--authfile", authfile]
        else:
            config_dir = tempfile.mkdtemp(prefix="pull-", dir="/run")
            shutil.copyfile(authfile, os.path.join(config_dir, "config.json"))
            pw = pwd.getpwnam(acct)
            for path in (config_dir, os.path.join(config_dir, "config.json")):
                os.chown(path, pw.pw_uid, pw.pw_gid)
            extra_env = {"DOCKER_CONFIG": config_dir}
    try:
        for attempt in (1, 2, 3):
            res = engine(acct, *args, ref, check=False, timeout=3600, extra_env=extra_env)
            if res.returncode == 0:
                break
            log("    pull of %s failed (attempt %d): %s" % (ref, attempt, res.stderr.strip()[-200:]))
            time.sleep(10 * attempt)
        else:
            raise Failure("could not pull %s" % ref)
    finally:
        if config_dir:
            shutil.rmtree(config_dir, ignore_errors=True)
    image = image_id(acct, ref)
    if not image:
        raise Failure("pulled %s but cannot read its image ID" % ref)
    return image, (private_dir(name) if private else SHARED_DIR)


def git(name, *args):
    # umask 022 for git only: this program runs with 027, and files git
    # rewrites would then become unreadable to the project's own account
    # (the checkout keeps o=rX on files; see the projects role's
    # project_repos.yml). Found by the molecule side_effect test.
    return subprocess.run(["git", "-C", project_dir(name), *args],
                          capture_output=True, text=True, check=False, timeout=600,
                          preexec_fn=lambda: os.umask(0o022))


def is_checkout(name):
    """False for an internal project (the WAF), which Ansible renders."""
    return os.path.exists(os.path.join(project_dir(name), ".git"))


def git_head(name):
    return git(name, "rev-parse", "HEAD").stdout.strip() or None


# §doc projects.commits — New commits: fetched, checked, then applied
def fetch(name):
    """The newest commit of the project's branch, or None.

    Only this program moves a checkout after its first clone (the playbook
    clones, and leaves it), so every commit takes the same path: checked,
    backed up, applied, rolled back. The repository and branch come from
    projects.json, so changing them in `projects` takes effect here."""
    p = project(name)
    if p.get("repo"):
        git(name, "remote", "set-url", "origin", p["repo"])
    res = git(name, "fetch", "--quiet", "origin", p.get("branch") or "main")
    if res.returncode != 0:
        log("  WARN: git fetch failed for %s (continuing with the commit it has): %s"
            % (name, res.stderr.strip()[-200:]))
        return None
    return git(name, "rev-parse", "FETCH_HEAD").stdout.strip() or None


def move_checkout(name, commit):
    """Point the checkout at `commit`, forward or back. --keep keeps
    uncommitted edits (a dev server's) and refuses, instead of overwriting
    one, when the commit changes the same file. The index is refreshed
    first: the playbook re-owns files (the Compose file root:root), and
    reset would otherwise take the changed metadata for an edit (found in
    testing)."""
    git(name, "update-index", "-q", "--refresh")
    res = git(name, "reset", "--quiet", "--keep", commit)
    if res.returncode != 0:
        log("  WARN: cannot move the checkout of %s to %s: %s"
            % (name, commit[:12], res.stderr.strip()[-200:]))
        return False
    return True


# §doc projects.compose-checks — What no Compose file may do
def compose_problems(name, cfg):
    """The playbook's refusals (the projects role's inspect.yml), checked
    again whenever this program starts or applies a Compose file. A commit
    reaches the host without a playbook run, so these are the checks that
    hold whoever owns the project's repository."""
    waf_port = str(project(name).get("waf_upstream_port") or "")
    problems = []
    for svc, scfg in sorted(cfg.get("services", {}).items()):
        if scfg.get("network_mode") == "host":
            # The host's network namespace: every service on its loopback.
            problems.append("%s: network_mode: host (it would reach every service on the "
                            "host's loopback, other projects' included)" % svc)
        for vol in scfg.get("volumes") or []:
            src = str(vol.get("source") or "") if isinstance(vol, dict) else ""
            if src.endswith(("docker.sock", "podman.sock")):
                problems.append("%s: mounts a container-engine socket (%s)" % (svc, src))
        for port in scfg.get("ports") or []:
            pub = str(port.get("published") or "") if isinstance(port, dict) else ""
            low = pub.split("-")[0]
            if low.isdigit() and int(low) < 1024:
                problems.append("%s: publishes port %s (below 1024: list it in the project's "
                                "public_ports and publish the redirect target instead)" % (svc, pub))
            if waf_port and pub == waf_port and port.get("host_ip") not in ("127.0.0.1", "::1"):
                problems.append("%s: publishes the WAF's upstream port %s beyond loopback "
                                "(it would be reachable around the WAF)" % (svc, pub))
    return problems


def checked_config(name):
    """(Compose model, problems): a file that cannot be read is a problem too."""
    try:
        cfg = compose_config(name)
    except (subprocess.SubprocessError, ValueError) as exc:
        return None, ["the Compose file cannot be read: %s"
                      % (getattr(exc, "stderr", "") or str(exc)).strip()[-300:]]
    return cfg, compose_problems(name, cfg)


# §doc projects.pre-update-backup — A fresh backup before every update
def backup_project(name):
    """Snapshot the project's data with restic before an update changes
    anything (backup_enabled): its checkout, its git data and, with
    backup_include_container_volumes, its account's volumes. Tagged
    `pre-update` and `project-<name>`, so it is easy to find and restic's
    retention keeps it apart from the nightly snapshots (they differ in
    paths). With backup_stop_compose the project is stopped during the copy,
    as for the nightly backup. Raises Failure: no backup, no update."""
    b = S.get("backup") or {}
    if not b.get("enabled"):
        return
    p = project(name)
    paths = [project_dir(name)]
    if is_checkout(name) and os.path.isdir(os.path.join(S["git_dir"], name)):
        paths.append(os.path.join(S["git_dir"], name))
    if b.get("volumes_dir"):
        vols = os.path.join(pwd.getpwnam(p["account"]).pw_dir, b["volumes_dir"])
        if os.path.isdir(vols):
            paths.append(vols)
    env = {"PATH": ENV_PATH, "HOME": "/root", "RESTIC_CACHE_DIR": b["cache_dir"]}
    try:
        with open(b["env_file"], encoding="utf-8") as f:
            for line in f:
                line = line.strip()
                if line and not line.startswith("#") and "=" in line:
                    k, v = line.split("=", 1)
                    env[k.strip()] = v.strip().strip('"').strip("'")
    except OSError as exc:
        raise Failure("backups are on (backup_enabled) but the repository settings cannot "
                      "be read (%s): run the playbook (backup role)" % exc) from exc
    argv = ["restic", "backup", "--quiet", "--retry-lock", "10m",
            "--tag", "pre-update", "--tag", "project-" + name,
            "--compression", b.get("compression") or "auto"]
    argv += ["--exclude=" + e for e in b.get("excludes") or []]
    log("  backing up %s before the update: %s" % (name, " ".join(paths)))
    if b.get("stop"):
        log("    stopping %s for a consistent copy (backup_stop_compose)" % name)
        compose(name, "stop", check=False)
    try:
        res = subprocess.run(argv + paths, env=env, capture_output=True, text=True,
                             timeout=14400, check=False)
    except (OSError, subprocess.SubprocessError) as exc:
        raise Failure("the backup before the update could not run: %s" % exc) from exc
    finally:
        if b.get("stop"):
            compose(name, "start", check=False)
    if res.returncode != 0:
        raise Failure("the backup before the update failed (restic exit %d): %s"
                      % (res.returncode, " | ".join(res.stderr.strip().splitlines()[-3:])))
    log("    backed up (restic snapshot tagged pre-update, project-%s)" % name)


def build_image(name, svc, scfg, st):
    """Build a `build:` service as the project's builder account."""
    p = project(name)
    acct = p["build_account"]
    if not acct:
        raise Failure("service %s has a build: section but no builder account exists "
                      "(re-run the playbook)" % svc)
    tag = "localhost/%s/%s:build" % (name, svc)
    existing = image_id(acct, tag)
    if existing and st.get("build_head") == git_head(name):
        return existing  # repository unchanged since the last build
    b = scfg["build"]
    if "dockerfile_inline" in b:
        raise Failure("service %s: dockerfile_inline is not supported; commit a Dockerfile" % svc)
    context = b.get("context") or project_dir(name)
    if not os.path.realpath(context).startswith(os.path.realpath(project_dir(name)) + os.sep) \
            and os.path.realpath(context) != os.path.realpath(project_dir(name)):
        raise Failure("service %s: build context %s is outside the project directory" % (svc, context))
    # --pull: fetch a newer base image if there is one (Podman: =newer).
    args = ["build", "--quiet", "--pull=newer" if ENGINE == "podman" else "--pull", "-t", tag,
            "-f", os.path.join(context, b.get("dockerfile", "Dockerfile"))]
    if ENGINE == "docker":
        # No provenance or SBOM attestations: they record the build's time,
        # and Docker's image ID (the image index's digest) covers them, so
        # every rebuild of an unchanged project would get a new ID and count
        # as an update. The CVE scan makes its own SBOMs (sbom_scan role).
        args += ["--provenance=false", "--sbom=false"]
    if not p["build_network"]:
        # RUN steps get no network at all (build_network: false).
        args.append("--network=none")
    for k, v in sorted((b.get("args") or {}).items()):
        if v is not None:
            args += ["--build-arg", "%s=%s" % (k, v)]
    if b.get("target"):
        args += ["--target", b["target"]]
    log("    building %s as %s" % (svc, acct))
    ensure_daemon(acct)
    as_account(acct, [ENGINE_CLI, *args, context], cwd=context, timeout=3600)
    image = image_id(acct, tag)
    if not image:
        raise Failure("built %s but cannot read its image ID" % svc)
    return image


def supply(name, st):
    """Pull or build every service's image (nothing is handed over yet).

    Returns (model, {service: ID}, {service: (producer, ref, out_dir)}); call
    hand_over_all() for the services that will actually run, so a held
    (known-bad) image is never copied into the project account again."""
    cfg = compose_config(name)
    images, sources = {}, {}
    built = False
    for svc in service_order(cfg):
        scfg = cfg["services"][svc]
        if "build" in scfg:
            image = build_image(name, svc, scfg, st)
            sources[svc] = (project(name)["build_account"],
                            "localhost/%s/%s:build" % (name, svc), build_dir(name))
            built = True
        elif scfg.get("image"):
            image, out_dir = pull_image(name, scfg["image"])
            sources[svc] = (S["pull_account"], scfg["image"], out_dir)
        else:
            raise Failure("service %s has neither image: nor build:" % svc)
        images[svc] = image
    if built:
        st["build_head"] = git_head(name)
    return cfg, images, sources


def hand_over_all(name, images, sources, services):
    for svc in services:
        producer, ref, out_dir = sources[svc]
        hand_over(name, producer, ref, images[svc], out_dir)


# =============================================================================
# Health
# =============================================================================

def service_status(name, svc):
    """(state, health, exit code) of the service's container, or None."""
    res = compose(name, "ps", "--all", "--format", "json", svc, check=False)
    text = res.stdout.strip()
    if not text:
        return None
    try:
        rows = json.loads(text)
        rows = rows if isinstance(rows, list) else [rows]
    except ValueError:  # one JSON object per line (Compose >= 2.21)
        rows = [json.loads(line) for line in text.splitlines() if line.strip()]
    for row in rows:
        if row.get("Service") == svc:
            return row.get("State", ""), row.get("Health", ""), row.get("ExitCode", 0)
    return None


def netns_dependents(cfg, svc):
    """Services that run inside `svc`'s network namespace
    (network_mode: service:<svc>), such as the WAF's scheduler."""
    return [d for d, dcfg in cfg.get("services", {}).items()
            if dcfg.get("network_mode") == "service:" + svc]


def compose_up(name, *args):
    """`compose up`, retried when a port is still held.

    A recreated container on pasta networking binds its published ports in
    a new pasta process while the old container's pasta may still be
    exiting: "Address already in use" for a few seconds (found in testing
    when the WAF was recreated twice in a row)."""
    for attempt in range(1, 5):
        res = compose(name, "up", "-d", "--no-build", "--pull", "never", *args, check=False)
        if res.returncode == 0 or "Address already in use" not in res.stderr or attempt == 4:
            return res
        log("    a published port is still held by the old container; retrying in %ds" % (3 * attempt))
        time.sleep(3 * attempt)
    return res


def remove_netns_dependents(name, cfg, svcs):
    """Stop and remove the services inside the network namespaces of `svcs`.

    Podman refuses to remove a container whose network namespace another
    container uses ("has dependent containers"), so Compose cannot recreate
    such a service while they exist — and fails halfway, with the service
    already gone (found in testing with the WAF and its scheduler)."""
    deps = sorted({d for svc in svcs for d in netns_dependents(cfg, svc)})
    if deps:
        log("    removing %s first (they share the network namespace of %s)"
            % (", ".join(deps), ", ".join(svcs)))
        compose(name, "rm", "--stop", "--force", *deps, check=False)
    return deps


def start_service(name, svc, timeout, cfg=None):
    """`up` one service and wait until it is healthy. A failed `up` (the
    container could not even start) fails at once instead of waiting.

    Recreating a container gives it a new network namespace, so the services
    that share it (network_mode: service:<svc>) are removed first and
    started again afterwards, inside the new namespace."""
    deps = remove_netns_dependents(name, cfg or {}, [svc])
    res = compose_up(name, "--no-deps", svc)
    ok = res.returncode == 0
    if not ok:
        log("    %s failed to start: %s" % (svc, " | ".join(res.stderr.strip().splitlines()[-3:])))
    for dep in deps:
        compose_up(name, "--no-deps", dep)
    return ok and wait_healthy(name, svc, timeout)


def wait_healthy(name, svc, timeout):
    """True once healthy (HEALTHCHECK) or running (none); False otherwise."""
    deadline = time.monotonic() + timeout
    while True:
        st = service_status(name, svc)
        if st:
            state, health, code = st
            if health == "healthy":
                return True
            if health == "unhealthy":
                log("    %s is UNHEALTHY" % svc)
                return False
            if not health and state == "running":
                return True
            if state in ("exited", "dead"):
                log("    %s exited (code %s)" % (svc, code))
                return False
        if time.monotonic() >= deadline:
            log("    TIMEOUT: %s not healthy within %ds" % (svc, timeout))
            return False
        time.sleep(3)


# =============================================================================
# Commands
# =============================================================================

@contextlib.contextmanager
def locked():
    """One update/start/gc at a time. The image sweep relies on this: while
    it holds the lock, no update can be between "saved" and "recorded"."""
    with open(LOCK_FILE, "w", encoding="utf-8") as f:
        fcntl.flock(f, fcntl.LOCK_EX)
        yield


def images_present(name, images):
    acct = project(name)["account"]
    return images and all(image_id(acct, i) == i for i in images.values())


def cmd_start(name):
    with locked():
        apply_project(name)


def apply_project(name):
    """Bring the project to its Compose file as checked out: `up` recreates
    exactly the services whose definition changed and leaves the others
    running. Used at start (boot, or a project-admin's restart) and by a
    rollback. A Compose file the checks refuse is not started."""
    st = load_state(name)
    cfg, problems = checked_config(name)
    if problems:
        raise Failure("refusing to start %s: %s" % (name, "; ".join(problems)))
    if is_checkout(name) and not st["commit"]:
        st["commit"] = git_head(name)
        save_state(name, st)
    if set(st["current"]) == set(cfg["services"]) and images_present(name, st["current"]):
        images = st["current"]
    else:
        log("=== %s: new services or missing images — fetching images ===" % name)
        cfg, images, sources = supply(name, st)
        hand_over_all(name, images, sources, list(images))
        st["current"] = images
        save_state(name, st)
    write_override(name, images, list(cfg["services"]), cfg)
    # Services inside another service's network namespace (the WAF's
    # scheduler) are removed BEFORE `up`: if their parent has to be
    # recreated (a new WAF site changes its network), Podman refuses
    # while they exist, and Compose then fails halfway. Retrying after
    # the failure is not safe either: Compose 2.40 leaves a half-renamed
    # copy of the parent behind and starts that (found in testing). The
    # cost is a restart of those services, not of the parent.
    parents = [s for s in cfg["services"] if netns_dependents(cfg, s)]
    remove_netns_dependents(name, cfg, parents)
    res = compose_up(name, "--remove-orphans")
    if res.returncode != 0:
        raise Failure("compose up failed for %s: %s"
                      % (name, " | ".join(res.stderr.strip().splitlines()[-3:])))
    log("%s started" % name)


def cmd_stop(name):
    compose(name, "down", check=False)
    log("%s stopped" % name)


# §doc projects.cleanup — What cleanup keeps
def keep_set(st, generations):
    keep = set(st["current"].values())
    for gen in st["previous"][:generations]:
        keep |= set(gen.values())
    return keep


def prune_account(account, keep):
    """Remove every image in `account` not in `keep` (never --force: an
    image a container still uses stays, and is logged)."""
    keep = {bare(i) for i in keep}
    res = engine(account, "images", "--quiet", "--no-trunc", check=False)
    for image in sorted({bare(i) for i in res.stdout.split()}):
        if image in keep:
            continue
        r = engine(account, "rmi", id_ref(image), check=False)
        if r.returncode != 0 and ("more than one tag" in r.stderr
                                  or "referenced in multiple repositories" in r.stderr):
            # Several names (its tag plus the keep tag): rmi by ID refuses
            # without --force, and --force would also remove containers.
            # Drop the names, then remove it — still refused if in use.
            if ENGINE == "podman":
                engine(account, "untag", image, check=False)
            else:
                tags = engine(account, "image", "inspect", "--format",
                              "{{range .RepoTags}}{{.}} {{end}}", id_ref(image), check=False).stdout.split()
                for tag in tags:
                    engine(account, "rmi", "--no-prune", tag, check=False)
            r = engine(account, "rmi", id_ref(image), check=False)
        if r.returncode == 0:
            log("    removed image %s from %s" % (image[:19], account))
        else:
            log("    WARNING: could not remove %s from %s: %s"
                % (image[:19], account, r.stderr.strip()[-160:]))
    # Deliberately no `podman image prune`: it deletes every untagged image,
    # and an image whose tag moved to a newer release (nginx:1.27 rebuilt)
    # becomes untagged while it is still the rollback target. Only the image
    # IDs above, which no state file keeps, are ever removed.


# §doc projects.update — Updates, health checks, rollback and holds
def update_project(name):
    """Bring the project to its branch's newest commit and newest images.

    A new commit is fetched and checked (compose_problems) before anything
    runs it; the project's data is backed up (backup_project); then each
    service whose image or definition changed is recreated, one at a time in
    dependency order, and must pass its health check. A failure rolls back:
    a commit as a whole (the checkout goes back to the last commit applied,
    and the failing commit is held until the branch moves on), an image
    alone (the service goes back to its previous image, which is held until
    a different one is published)."""
    p = project(name)
    gens = int(S["rollback_generations"])
    host = S["hostname"]
    wait = int(p["rollback_wait_seconds"])
    log("=== Checking %s ===" % name)
    st = load_state(name)
    old = dict(st["current"])
    old_cfg = compose_config(name)
    prev = git_head(name) if is_checkout(name) else None
    target = fetch(name) if prev else None
    moved = False
    if target and target != prev:
        if target == st["held_commit"]:
            log("  commit %s is held (it failed before): waiting for a newer one" % target[:12])
        else:
            if st["held_commit"]:
                log("  HOLD cleared for commit %s: the branch moved on" % st["held_commit"][:12])
                st["held_commit"] = None
            moved = move_checkout(name, target)
            if moved:
                log("  new commit %s" % target[:12])
                cfg, problems = checked_config(name)
                if problems:
                    refuse_commit(name, st, prev, target, problems)
                    moved = False
    try:
        cfg, new, sources = supply(name, st)
    except Exception:
        if moved:
            move_checkout(name, prev)  # not held: a registry may be down
        raise
    services = list(cfg["services"])
    for svc, held in list(st["held"].items()):
        if new.get(svc) != held:
            log("  HOLD cleared for %s: a new image is available" % svc)
            del st["held"][svc]
    image_changed = [s for s in service_order(cfg)
                     if new[s] != old.get(s) and st["held"].get(s) != new[s]]
    config_changed = changed_services(old_cfg, cfg) if moved else set()
    to_update = [s for s in service_order(cfg) if s in image_changed or s in config_changed]
    removed = sorted(set(old_cfg.get("services", {})) - set(services)) if moved else []
    if not to_update and not removed:
        if moved:
            st["commit"] = target
            log("  commit %s changes no service" % target[:12])
        log("  %s is up to date" % name)
        save_state(name, st)
        return
    try:
        backup_project(name)
    except Failure as exc:
        if moved:
            move_checkout(name, prev)  # restarts and reboots keep running the applied commit
        backup_failed(name, st, exc)
        return
    st.pop("backup_alerted", None)
    hand_over_all(name, new, sources, image_changed)
    applied = {s: old.get(s, new[s]) for s in services}
    updated = []
    for svc in to_update:
        if svc in image_changed:
            applied[svc] = new[svc]
        write_override(name, applied, services, cfg)
        log("  updating %s%s" % (svc, (" -> " + new[svc][:19]) if svc in image_changed
                                   else " (its Compose definition changed)"))
        if start_service(name, svc, wait, cfg):
            updated.append(svc)
            continue
        if moved:
            rollback_commit(name, st, svc, prev, target)
            applied = old
            break
        # Roll back this service only, hold the failing image, stop here so
        # no dependant is updated on top of a broken service.
        body = ("Health check FAILED for service %s in project %s after an image update.\n"
                "Failed image: %s\nRolling back this service to %s.\n"
                "Updates of this service pause until a different image is published.\n"
                "Server: %s\nLog: %s\n" % (svc, name, new[svc], old.get(svc), host, LOG_FILE))
        log("  ROLLBACK of %s to %s; holding %s" % (svc, (old.get(svc) or "nothing")[:19], new[svc][:19]))
        alert(name, "ROLLBACK triggered: %s/%s on %s" % (name, svc, host), body, "warning")
        st["held"][svc] = new[svc]
        if svc in old:
            applied[svc] = old[svc]
            write_override(name, applied, services, cfg)
            ok = start_service(name, svc, wait, cfg)
        else:
            ok = False
        log("  rollback of %s %s" % (svc, "succeeded" if ok else "FAILED — manual intervention required"))
        alert(name, "Rollback %s: %s/%s on %s" % ("SUCCESS" if ok else "FAILED", name, svc, host),
              "Rollback of %s in %s %s.\nServer: %s\n"
              % (svc, name, "restored the previous image" if ok
                 else "did NOT bring the service back — manual intervention required", host),
              "notice" if ok else "crit")
        break
    else:
        if moved:
            if removed:
                log("  removing services the commit dropped: %s" % ", ".join(removed))
                compose_up(name, "--remove-orphans")
            st["commit"] = target
    if applied != old:
        st["previous"].insert(0, old)
        st["previous"] = [g for g in st["previous"] if g][:gens]
        st["current"] = applied
    save_state(name, st)
    prune_account(p["account"], keep_set(st, gens))
    if updated and len(updated) == len(to_update):
        alert(name, "Project update: %s on %s" % (name, host),
              "Project %s updated and healthy.\nServices: %s\nServer: %s\n"
              % (name, ", ".join(updated), host), "info")


def changed_services(old_cfg, cfg):
    """Services whose Compose definition differs between two models, added
    ones included. A change outside `services` (a network, a named volume)
    counts for every service. Files a service reads through a bind mount are
    not part of the model: Compose does not recreate a service for them, and
    neither does this."""
    old_s, new_s = old_cfg.get("services", {}), cfg.get("services", {})

    def rest(c):
        return {k: v for k, v in c.items() if k not in ("services", "name")}
    if rest(old_cfg) != rest(cfg):
        return set(new_s)
    return {s for s in new_s if new_s[s] != old_s.get(s)}


def refuse_commit(name, st, prev, target, problems):
    """A commit the checks refuse: never run, the checkout goes back to the
    commit applied before, and the commit is held until the branch moves on."""
    move_checkout(name, prev)
    st["held_commit"] = target
    save_state(name, st)
    log("  REFUSED commit %s; holding it: %s" % (target[:12], "; ".join(problems)))
    alert(name, "Project update REFUSED: %s on %s" % (name, S["hostname"]),
          "A new commit of project %s was not applied: its Compose file does what\n"
          "no project on this host may do.\n\n  %s\n\n"
          "Commit: %s\nThe running containers were not changed, and the checkout is back at %s.\n"
          "Nothing more is tried until the branch gets a newer commit.\nServer: %s\n"
          % (name, "\n  ".join(problems), target, (prev or "?")[:12], S["hostname"]), "err")


def rollback_commit(name, st, svc, prev, target):
    """A commit whose service failed its health check: the checkout goes
    back to the commit applied before and the whole project is brought back
    to it (with its images), and the commit is held."""
    host = S["hostname"]
    log("  ROLLBACK of %s: commit %s goes back to %s; holding it" % (svc, target[:12], (prev or "?")[:12]))
    alert(name, "ROLLBACK triggered: %s/%s on %s" % (name, svc, host),
          "Health check FAILED for service %s in project %s after commit %s.\n"
          "Rolling the project back to commit %s.\n"
          "Nothing more is tried until the branch gets a newer commit.\nServer: %s\nLog: %s\n"
          % (svc, name, target, prev, host, LOG_FILE), "warning")
    st["held_commit"] = target
    save_state(name, st)  # "current" is still the image set from before
    ok = move_checkout(name, prev)
    if ok:
        try:
            apply_project(name)
            cfg = compose_config(name)
            ok = all(wait_healthy(name, s, int(project(name)["rollback_wait_seconds"]))
                     for s in service_order(cfg))
        except (Failure, subprocess.SubprocessError, OSError, ValueError) as exc:
            log("    %s" % exc)
            ok = False
    log("  rollback of %s %s" % (svc, "succeeded" if ok else "FAILED — manual intervention required"))
    alert(name, "Rollback %s: %s/%s on %s" % ("SUCCESS" if ok else "FAILED", name, svc, host),
          "Rollback of %s to commit %s %s.\nServer: %s\n"
          % (name, (prev or "?")[:12], "restored the project" if ok
             else "did NOT bring the project back — manual intervention required", host),
          "notice" if ok else "crit")


def backup_failed(name, st, exc):
    """The pre-update backup failed: nothing was changed, the update is
    tried again at the next run. One alert a day while it keeps failing."""
    log("  ERROR: %s — update deferred, the running containers were not changed" % exc)
    now = int(time.time())
    if now - int(st.get("backup_alerted", 0)) >= 86400:
        alert(name, "Project update DEFERRED: %s on %s (no backup)" % (name, S["hostname"]),
              "Project %s has an update to apply, but the backup taken before every\n"
              "update failed, so nothing was changed. The update is tried again at\n"
              "each run; this alert repeats once a day while the backup fails.\n\n%s\n"
              "Server: %s\nLog: %s\n" % (name, exc, S["hostname"], LOG_FILE), "err")
        st["backup_alerted"] = now
    save_state(name, st)


def cmd_update(names):
    names = names or [n for n, p in CFG["projects"].items() if p["update_enabled"]]
    log("====== Project update started (%s) ======" % ENGINE)
    failed = []
    with locked():
        for name in names:
            try:
                update_project(name)
            except (Failure, subprocess.SubprocessError, OSError, ValueError, KeyError) as exc:
                # One project's failure (including a hung command hitting its
                # timeout) must not stop the others from being updated.
                failed.append(name)
                log("  ERROR (%s): %s" % (name, exc))
                alert(name, "Project update FAILED: %s on %s" % (name, S["hostname"]),
                      "%s\nThe running containers were not changed.\n" % exc, "err")
        sweep()
    log("====== Project update complete ======")
    if failed:
        # Non-zero, so projects-update.service shows as failed in
        # `systemctl --failed` and monitoring (failed-unit alert) sees it.
        raise SystemExit("update failed for: %s" % ", ".join(failed))


def sweep():
    """Remove what no project can still need (caller holds the lock).

    Archives are a hand-off area: every load has finished, and a rollback
    restarts images already in the project account's storage, so all
    archives go. ct-pull keeps every image some project currently runs (its
    download cache); builders keep their project's current builds."""
    gens = int(S["rollback_generations"])
    current = set()
    for name in CFG["projects"]:
        st = load_state(name)
        current |= set(st["current"].values())
    for d in [SHARED_DIR] + [os.path.join(r, n) for r in (PRIVATE_ROOT, BUILD_ROOT)
                             for n in (os.listdir(r) if os.path.isdir(r) else [])]:
        for f in os.listdir(d):
            if f.endswith((".tar", ".partial")):
                with contextlib.suppress(FileNotFoundError):
                    os.unlink(os.path.join(d, f))
    # Directories and state of projects removed from projects.
    for root in (PRIVATE_ROOT, BUILD_ROOT):
        for n in (os.listdir(root) if os.path.isdir(root) else []):
            if n not in CFG["projects"]:
                shutil.rmtree(os.path.join(root, n), ignore_errors=True)
                log("  removed hand-off directory of removed project %s" % n)
    for f in os.listdir(STATE_DIR):
        if f.endswith(".json") and f[:-5] not in CFG["projects"]:
            os.unlink(os.path.join(STATE_DIR, f))
            log("  removed state of removed project %s" % f[:-5])
    prune_account(S["pull_account"], current)
    for name, p in CFG["projects"].items():
        st = load_state(name)
        prune_account(p["account"], keep_set(st, gens))
        if p["build_account"]:
            prune_account(p["build_account"], current)


def cmd_gc():
    with locked():
        sweep()


def cmd_subid_ensure(account):
    """Give `account` its own subordinate UID/GID range (idempotent).

    Ranges come from a high-water mark that only ever grows, so a range is
    never handed out twice — not even after its account was deleted, when
    files it owned may still exist on disk (a reused range would give them
    to the new account)."""
    base, count = int(S["subid_base"]), int(S["subid_count"])

    def ranges(path):
        out = {}
        with contextlib.suppress(FileNotFoundError), open(path, encoding="utf-8") as f:
            for line in f:
                parts = line.strip().split(":")
                if len(parts) == 3 and parts[1].isdigit() and parts[2].isdigit():
                    out.setdefault(parts[0], []).append((int(parts[1]), int(parts[2])))
        return out

    with locked():
        uids, gids = ranges("/etc/subuid"), ranges("/etc/subgid")
        if account in uids and account in gids:
            return
        if account in uids or account in gids:
            raise SystemExit("%s has a subuid or a subgid range but not both — fix "
                             "/etc/subuid and /etc/subgid by hand" % account)
        try:
            with open(SUBID_HIGH_WATER, encoding="utf-8") as f:
                start = int(f.read().strip())
        except (OSError, ValueError):
            start = base
        start = max(start, base)
        used = [r for rs in list(uids.values()) + list(gids.values()) for r in rs]
        while any(s < start + count and start < s + n for s, n in used):
            start = max(s + n for s, n in used if s < start + count and start < s + n)
        end = start + count - 1
        if end > 4294967294:
            raise SystemExit("subordinate ID space exhausted")
        subprocess.run(["usermod", "--add-subuids", "%d-%d" % (start, end),
                        "--add-subgids", "%d-%d" % (start, end), account], check=True)
        os.makedirs(os.path.dirname(SUBID_HIGH_WATER), mode=0o700, exist_ok=True)
        with open(SUBID_HIGH_WATER, "w", encoding="utf-8") as f:
            f.write("%d\n" % (end + 1))
        print("allocated %d-%d" % (start, end))


def main(argv):
    if os.geteuid() != 0:
        raise SystemExit("projectctl must run as root")
    os.umask(0o027)
    if len(argv) < 2:
        raise SystemExit(__doc__ or "usage: projectctl {start|stop|update|gc|subid-ensure}")
    cmd, args = argv[1], argv[2:]
    if cmd == "subid-ensure" and len(args) == 1:
        cmd_subid_ensure(args[0])
    elif cmd == "start" and len(args) == 1:
        cmd_start(args[0])
    elif cmd == "stop" and len(args) == 1:
        cmd_stop(args[0])
    elif cmd == "update":
        cmd_update(args)
    elif cmd == "gc" and not args:
        cmd_gc()
    else:
        raise SystemExit("usage: projectctl {start NAME|stop NAME|update [NAME...]|gc|subid-ensure ACCOUNT}")


if __name__ == "__main__":
    try:
        main(sys.argv)
    except Failure as exc:
        log("ERROR: %s" % exc)
        sys.exit(1)
