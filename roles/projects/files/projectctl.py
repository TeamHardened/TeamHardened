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
#   projectctl exec <project> <service> <command...>
#                                       run a command in a running service,
#                                       as the project's account (the
#                                       playbook completes a sample's setup
#                                       with it, e.g. WordPress's installer)
#   projectctl check <project> <service> <file> -- <command...>
#                                       check a configuration file in the
#                                       service's verified image, before the
#                                       playbook puts it in place
#   projectctl signal <project> <service> HUP|USR1|USR2
#   projectctl restart <project> <service>
#                                       apply a changed configuration file
#   projectctl device-attached <project> <device>
#   projectctl device-detached <project> <device>
#                                       a host device appeared or went (its
#                                       unit, project-device@, runs these)
#   projectctl device-recheck <project> <device>
#                                       follow a device that came back while
#                                       its unit was stopping (a timer that
#                                       device-detached sets runs this)
#   projectctl devices-apply [--rules-changed]
#                                       apply the devices' udev rules and
#                                       give running projects their devices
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
import re
import shutil
import signal
import stat
import subprocess
import sys
import tempfile
import time
import zlib

CONFIG_FILE = "/etc/projects/projects.json"
OVERRIDE_DIR = "/etc/projects/overrides"
WAF_PROJECT = "bunkerweb"                       # the WAF, an internal project
WAF_SITES_DIR = "/etc/projects/bunkerweb/sites"  # its per-project settings (waf_apply)
WAF_SUMMARY_DIR = "/var/lib/projects-waf"        # what each site's labels set, for project-help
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
# The OOM score (oom_score_adj) a rootless Podman container gets from the
# account's systemd, which starts every unit at 200 (write_override).
PODMAN_OOM_SCORE_ADJ = 200
ENGINE_CLI = S.get("engine_cli", "/usr/bin/podman")
ENGINE_SOCKET = S.get("engine_socket", "podman/podman.sock")  # under /run/user/<uid>


# Where a project's services reach the host's 127.0.0.1 (links between
# projects, connects_to): on Podman the address the account's pasta maps to
# the host's loopback (--map-host-loopback, in the account's own Podman
# settings); on rootless Docker RootlessKit's gateway, which the account's
# daemon maps to the host's loopback.
HOST_LOOPBACK = {"podman": S.get("podman_host_loopback", "169.254.1.3"), "docker": "10.0.2.2"}
# Host devices (the projects role's devices.yml): udev links each listed
# device here as <project>/<name>. What the override last gave each project
# is kept until the next boot (device numbers are a boot's own).
DEVICES_LINK_DIR = S.get("devices_link_dir", "/dev/projects")
DEVICES_RECORD_DIR = "/run/projects-devices"
# How long after a device's unit stopped it is checked again (device-recheck).
DEVICE_RECHECK_SECONDS = 5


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


def compose_files(name):
    """The project's Compose files, merged by Compose in this order (a
    projects entry may list several: a shared file and this host's
    additions)."""
    files = project(name)["compose_file"]
    return [os.path.join(project_dir(name), f) for f in ([files] if isinstance(files, str) else files)]


def override_file(name):
    return os.path.join(OVERRIDE_DIR, name + ".json")


def configs_dir(name, svc=None):
    """The project's configuration files from the host (configs.yml): one
    root-owned directory per service, in the account's home."""
    root = os.path.join(pwd.getpwnam(project(name)["account"]).pw_dir, S["configs_subdir"])
    return os.path.join(root, svc) if svc else root


def compose(name, *args, with_override=True, check=True, timeout=1800):
    p = project(name)
    argv = [S["compose_bin"], "-p", name]
    for f in compose_files(name):
        argv += ["-f", f]
    if with_override and os.path.exists(override_file(name)):
        argv += ["-f", override_file(name)]
    if name == WAF_PROJECT and with_override:
        # Each protected project's WAF settings, from its template.json and
        # labels (waf_apply).
        for f in sorted(os.listdir(WAF_SITES_DIR)) if os.path.isdir(WAF_SITES_DIR) else []:
            if f.endswith(".json"):
                argv += ["-f", os.path.join(WAF_SITES_DIR, f)]
    argv += list(args)
    # The entry's values for the Compose file (env, validate.yml): in
    # Compose's environment, where they win over the project's own .env,
    # but never over the account's own (HOME, DOCKER_HOST, ...), which
    # validate.yml refuses as names anyway.
    own = account_env(p["account"])[1]
    values = {k: v for k, v in (p.get("env") or {}).items() if k not in own}
    return as_account(p["account"], argv, cwd=project_dir(name), check=check, timeout=timeout,
                      extra_env=values or None)


# §doc projects.ignored-services — BunkerWeb's own services: ignored here
# A project's Compose file may include BunkerWeb itself (its documentation's
# examples do), so the same file runs elsewhere with a WAF of its own. On
# this host the host's WAF serves the project: those services are left out
# of the model everything here works from (checks, images, health, labels),
# and the override gives them a profile nothing activates, so they never
# start. A dependency of another service on one of them is dropped.
BUNKERWEB_IMAGE = re.compile(r"(^|/)bunkerity/bunkerweb(-[a-z-]+)?([:@]|$)")
IGNORED_PROFILE = "not-on-this-host"


def compose_config(name):
    """The normalised Compose model, from the project's own files only,
    without the services this host ignores (listed in x-ignored, with the
    dependencies dropped in x-dropped-deps).

    `config` needs no network and no running daemon; it resolves variables,
    extends and every short/long syntax into one JSON structure.
    """
    res = compose(name, "config", "--format", "json", with_override=False)
    cfg = json.loads(res.stdout)
    services = cfg.get("services", {})
    ignored = [] if name == WAF_PROJECT else sorted(  # the host's own WAF runs these images
        s for s, c in services.items() if BUNKERWEB_IMAGE.search(str(c.get("image") or "")))
    cfg["x-ignored"] = ignored
    cfg["x-dropped-deps"] = {}
    for svc in ignored:
        del services[svc]
    for svc, scfg in services.items():
        deps = scfg.get("depends_on")
        if isinstance(deps, dict) and any(d in ignored for d in deps):
            scfg["depends_on"] = {d: v for d, v in deps.items() if d not in ignored}
            cfg["x-dropped-deps"][svc] = scfg["depends_on"]
    return cfg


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

    On Podman, also the OOM score every rootless container starts with.

    The project's Compose file is never modified. This file is root-owned
    and readable by the project account only (root:ct-<project> 0640).
    """
    out = {"services": {}}
    devices_seen = {}
    for svc in cfg.get("x-ignored", []):
        out["services"][svc] = {"profiles": [IGNORED_PROFILE]}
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
        # On Podman, the OOM score rootless containers start with anyway
        # (PODMAN_OOM_SCORE_ADJ), written into the container. Compose sends
        # Podman's Docker API an OOM score of 0 for every container. Podman
        # raises it at start, but copies the 0 into each command run inside
        # the container (podman exec, and so every health check), and
        # crun 1.31 writes it there. Under the account's systemd, which runs
        # at 200 and may not go below 100, the kernel refuses the write:
        # every health check fails and the project never starts (Podman
        # issue 30245, fixed in Podman 6.2.1; EL10.3 ships 6.1.4). Nothing
        # changes for the containers themselves; a higher score in the
        # Compose file is kept.
        own_oom = cfg.get("services", {}).get(svc, {}).get("oom_score_adj")
        if ENGINE == "podman" and not (isinstance(own_oom, int) and own_oom >= PODMAN_OOM_SCORE_ADJ):
            entry["oom_score_adj"] = PODMAN_OOM_SCORE_ADJ
        # Configuration files from the host (configs): their directory,
        # read-only, at the path the project's own files mount theirs
        # (Compose merges volumes by target, so this one replaces it). A
        # directory, not single files: a file renamed into place shows
        # through a mounted directory at once, but not through a single-file
        # mount, which keeps the old file until the container is recreated.
        vols = [{"type": "bind", "source": configs_dir(name, svc), "target": c["mount"], "read_only": True}
                for c in project(name).get("configs") or [] if c["service"] == svc]
        # §doc projects.devices-override — A device mounted where the service expects it
        # Host devices (devices): what the device's link points to now,
        # mounted at the entry's path, and in its place the file's own
        # devices entries (!reset below), which could name any device.
        # Mounted, not passed with `devices`: rootless Docker's runc reads a
        # device from the container's path on the host, so only a mount
        # works on both engines (F6 of docs/design/host-devices-plan.md). A
        # label holds the node's identity, so a node that changed (the
        # device was plugged in again) changes the service's configuration
        # and Compose recreates it; a device that is not there leaves the
        # service without it, and its label says so.
        devs = [d for d in project(name).get("devices") or [] if d["service"] == svc]
        if devs:
            seen = devices_seen.setdefault(svc, {})
            labels = {}
            for d in devs:
                node, ident = device_node(name, d)
                seen[d["name"]] = ident
                labels["projects.device." + d["name"]] = ident
                if node:
                    vols.append({"type": "bind", "source": node, "target": d["path"]})
                else:
                    log("  %s: device %s is not connected; %s starts without it" % (name, d["name"], svc))
            entry["labels"] = labels
        if vols:
            entry["volumes"] = vols
        # A secret the entry mounts into this service (secrets: {name, var,
        # services}) though the project's own file does not name it there:
        # the monitoring server's Grafana gets its databases' passwords this
        # way. Compose adds these to the service's own secrets, once each,
        # at /run/secrets/<name>.
        mounted = sorted(s for s, svcs in (project(name).get("secret_services") or {}).items() if svc in svcs)
        if mounted:
            entry["secrets"] = mounted
        # §doc projects.links — Links between projects on loopback
        # Links (connects_to): each linked project's name, and host-loopback,
        # resolve to where the host's loopback is reached, so a configuration
        # says http://<project>:<port> on either engine, from every service
        # on the project's own networks. The account's pasta (Podman) or
        # RootlessKit (Docker) makes the connection on the host, as this
        # account, which the provider's firewall guard admits. Not for a
        # service that shares another's network (service:, container:) or
        # has none: the engines refuse host entries there.
        # A link to a project on another host (address: its VPN address,
        # F6) resolves to that address instead.
        # A host service an internal project reaches (host_services: the
        # monitoring server's alert bridge, its node_exporter) is reached as
        # host-loopback:<port>, the same way.
        links = project(name).get("links") or []
        host_services = project(name).get("host_services") or []
        mode = str(cfg.get("services", {}).get(svc, {}).get("network_mode") or "")
        if (links or host_services) and mode.split(":")[0] in ("", "bridge", "pasta", "slirp4netns"):
            hosts = {str(lk["project"]): str(lk.get("address") or HOST_LOOPBACK[ENGINE]) for lk in links}
            if host_services or any(not lk.get("address") for lk in links):
                hosts["host-loopback"] = HOST_LOOPBACK[ENGINE]
            entry["extra_hosts"] = ["%s:%s" % (h, hosts[h]) for h in sorted(hosts)]
        # §doc projects.vpn-ports — A port other hosts link to, on the VPN
        # A port that projects on other hosts link to (F6) is published on
        # this host's VPN address too, beside the project's own 127.0.0.1
        # publication, so the project's file stays the same on every host.
        # The firewall admits the linked hosts' VPN addresses to it alone.
        # Compose adds these to the file's own ports.
        vpn = {int(v["port"]): str(v["address"]) for v in project(name).get("vpn_ports") or []}
        extra = []
        for port in cfg.get("services", {}).get(svc, {}).get("ports") or []:
            if not isinstance(port, dict) or str(port.get("host_ip") or "") != "127.0.0.1":
                continue
            pub = str(port.get("published") or "")
            if pub.isdigit() and int(pub) in vpn and str(port.get("protocol") or "tcp") == "tcp":
                extra.append({"target": port.get("target"), "published": pub,
                              "host_ip": vpn[int(pub)], "protocol": "tcp"})
        if extra:
            entry["ports"] = extra
        out["services"][svc] = entry
    dropped = cfg.get("x-dropped-deps", {})

    def service_text(svc):
        text = json.dumps(out["services"][svc], sort_keys=True)
        tags = []
        if svc in dropped:
            # The model's depends_on without the ignored services. Compose
            # merges an override's depends_on with the file's, so the YAML tag
            # !override replaces it instead (Compose reads every file as YAML,
            # JSON included).
            tags.append('"depends_on": !override ' + json.dumps(dropped[svc]))
        if svc in devices_seen:
            # The file's own devices entries go (!reset): the mounts above
            # take their place.
            tags.append('"devices": !reset []')
        if not tags:
            return text
        return text[:-1] + (", " if text != "{}" else "") + ", ".join(tags) + "}"
    text = '{"services": {\n' + ",\n".join("  %s: %s" % (json.dumps(svc), service_text(svc))
                                            for svc in sorted(out["services"])) + "\n}"
    # The project's generated secrets (accounts.yml, "Generated secrets"):
    # each Compose secret of a listed name comes from this host's file,
    # whatever source the project's own files give it.
    secrets = project(name).get("secrets") or []
    if secrets:
        home = pwd.getpwnam(project(name)["account"]).pw_dir
        text += ',\n"secrets": ' + json.dumps({s: {"file": os.path.join(home, S["secrets_subdir"], s)}
                                                 for s in secrets}, sort_keys=True)
    text += "}\n"
    path = override_file(name)
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        f.write(text)
    gid = grp.getgrnam(project(name)["account"]).gr_gid
    os.chown(tmp, 0, gid)
    os.chmod(tmp, 0o640)
    os.replace(tmp, path)
    record_devices(name, devices_seen)


def device_node(name, dev):
    """(the node to mount, its identity), or ("", "absent") when it is not
    there. A device found by its properties is reached through its udev
    link; the node is what the link points to now."""
    path = dev.get("node") or os.path.join(DEVICES_LINK_DIR, name, dev["name"])
    node = os.path.realpath(path)
    try:
        st = os.stat(node)
    except OSError:
        return "", "absent"
    if not (stat.S_ISCHR(st.st_mode) or stat.S_ISBLK(st.st_mode)):
        return "", "absent"
    return node, "%d:%d-%d" % (os.major(st.st_rdev), os.minor(st.st_rdev), st.st_ino)


def device_record_path(name):
    return os.path.join(DEVICES_RECORD_DIR, name + ".json")


def load_device_record(name):
    """What the last override gave each service ({service: {device:
    identity}}), or None when none was written since the last boot."""
    try:
        with open(device_record_path(name), encoding="utf-8") as f:
            return json.load(f)
    except (OSError, ValueError):
        return None


def record_devices(name, seen):
    if not seen and load_device_record(name) is None:
        return
    os.makedirs(DEVICES_RECORD_DIR, mode=0o700, exist_ok=True)
    tmp = device_record_path(name) + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(seen, f, sort_keys=True)
    os.replace(tmp, device_record_path(name))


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
    projects.json, so changing them in `projects` takes effect here.
    With no branch, the repository's default branch (HEAD: main or master,
    whichever it uses); a tag (v1.0.1) stays on that release. ^{commit}:
    an annotated tag names a tag object, not the commit it marks, which
    would never equal HEAD and look like a new commit on every run."""
    p = project(name)
    if p.get("repo"):
        git(name, "remote", "set-url", "origin", p["repo"])
    res = git(name, "fetch", "--quiet", "origin", p.get("branch") or "HEAD")
    if res.returncode != 0:
        log("  WARN: git fetch failed for %s (continuing with the commit it has): %s"
            % (name, res.stderr.strip()[-200:]))
        return None
    return git(name, "rev-parse", "--verify", "--quiet", "FETCH_HEAD^{commit}").stdout.strip() or None


# §doc projects.unlock — Locked files, unlocked only while git moves them
def locked_files(name):
    """The files only git may change (projects.json locked_files): on a
    production host, the Compose files of a project with project-admins and
    the checkout's .git pointer. The playbook locks them (the projects
    role's lock.yml, which explains why)."""
    d = project_dir(name)
    return [os.path.join(d, f) for f in project(name).get("locked_files") or []]


def chattr(flag, paths):
    """Set (+i) or clear (-i) the immutable flag of the plain files among
    `paths`. A symbolic link has none (checked_config refuses one)."""
    plain = [p for p in paths if os.path.isfile(p) and not os.path.islink(p)]
    if plain:
        subprocess.run(["chattr", flag, "--", *plain], check=True,
                       capture_output=True, timeout=60)


@contextlib.contextmanager
def checkout_unlocked(name):
    """Let git rewrite the locked files, and nobody else meanwhile.

    With the flag cleared, the gap it closes is open again: a project-admin
    may write the project directory, so could delete the Compose file and
    write their own, which the lock below would then seal. So the
    directories holding the files are first closed to group writes (on a
    directory with ACLs, the group bits are the ACL mask, which caps the
    project-admins' and superusers' entries), and reopened only after the
    files are root:root 0644 and immutable again. If locking fails, they
    stay closed (the next playbook run reopens them): fail closed."""
    files = locked_files(name)
    if not files:
        yield
        return
    dirs = {d: stat.S_IMODE(os.lstat(d).st_mode) for d in {os.path.dirname(f) for f in files}}
    for d, mode in dirs.items():
        os.chmod(d, mode & ~0o022)
    try:
        chattr("-i", files)
        yield
    finally:
        for f in files:
            if os.path.isfile(f) and not os.path.islink(f):
                os.chown(f, 0, 0, follow_symlinks=False)
                os.chmod(f, 0o644)
        chattr("+i", files)
        for d, mode in dirs.items():
            os.chmod(d, mode)


def move_checkout(name, commit):
    """Point the checkout at `commit`, forward or back. --keep keeps
    uncommitted edits (a dev server's) and refuses, instead of overwriting
    one, when the commit changes the same file. The index is refreshed
    first: the playbook re-owns files (the Compose file root:root), and
    reset would otherwise take the changed metadata for an edit (found in
    testing). Locked files are unlocked for the reset only
    (checkout_unlocked), and the index refreshed after that: clearing the
    flag changes a file's ctime, which git also takes for an edit."""
    with checkout_unlocked(name):
        git(name, "update-index", "-q", "--refresh")
        res = git(name, "reset", "--quiet", "--keep", commit)
    if res.returncode != 0:
        log("  WARN: cannot move the checkout of %s to %s: %s"
            % (name, commit[:12], res.stderr.strip()[-200:]))
        return False
    return True


def published_covers(published, port):
    """True when a Compose published port ("20001", or a range "20000-20010")
    includes `port`. A range published beyond loopback that contains the
    WAF's upstream exposes it as surely as the port alone would."""
    m = re.fullmatch(r"(\d+)(?:-(\d+))?", str(published or ""))
    if not m or not str(port).isdigit():
        return False
    low, high = int(m.group(1)), int(m.group(2) or m.group(1))
    return low <= int(port) <= high


# A network_mode a project may use: none of them with options.
NETWORK_MODE_RE = re.compile(r"^(bridge|none|pasta|slirp4netns|(service|container):[A-Za-z0-9_.-]+)$")
# Nodes under /dev a Compose file may bind-mount (the projects role's
# projects_dev_binds_allowed is the same list): they reach no driver.
DEV_BINDS_ALLOWED = ("/dev/null", "/dev/zero", "/dev/full", "/dev/random", "/dev/urandom")


def compose_device_target(entry):
    """A Compose devices entry's path in the container: {source, target,
    permissions} from newer Compose releases, "source[:target[:permissions]]"
    from older ones."""
    if isinstance(entry, dict):
        return str(entry.get("target") or entry.get("source") or "")
    parts = str(entry).split(":")
    return parts[1] if len(parts) > 1 else parts[0]


# §doc projects.compose-checks — What no Compose file may do
def compose_problems(name, cfg):
    """The playbook's refusals (the projects role's inspect.yml), checked
    again whenever this program starts or applies a Compose file. A commit
    reaches the host without a playbook run, so these are the checks that
    hold whoever owns the project's repository."""
    waf_port = str(project(name).get("waf_upstream_port") or "")
    problems = []
    for svc, scfg in sorted(cfg.get("services", {}).items()):
        mode = str(scfg.get("network_mode") or "")
        if mode == "host":
            # The host's network namespace: every service on its loopback.
            problems.append("%s: network_mode: host (it would reach every service on the "
                            "host's loopback, other projects' included)" % svc)
        elif mode and name != WAF_PROJECT and not NETWORK_MODE_RE.match(mode):
            # Options to the network program (pasta's -T or
            # --map-host-loopback, slirp4netns's allow_host_loopback) can
            # forward the container to the host's loopback, or another
            # namespace (ns:) can be joined. The firewall would still refuse
            # the account most of that loopback, but no project needs them.
            problems.append("%s: network_mode: %s (only bridge, none, pasta, slirp4netns, "
                            "service:<name> or container:<name>, without options)" % (svc, mode))
        for vol in scfg.get("volumes") or []:
            src = str(vol.get("source") or "") if isinstance(vol, dict) else ""
            if src.endswith(("docker.sock", "podman.sock")):
                problems.append("%s: mounts a container-engine socket (%s)" % (svc, src))
            if (isinstance(vol, dict) and vol.get("type") == "bind" and (src == "/dev" or src.startswith("/dev/"))
                    and src not in DEV_BINDS_ALLOWED):
                # A device mounted as a file would go around the entry's list.
                problems.append("%s: mounts %s from the host (a device comes from the projects "
                                "entry's devices)" % (svc, src))
        if scfg.get("privileged") is True:
            # Every device the account can open, and no seccomp filter or
            # SELinux/AppArmor confinement (the projects role's inspect.yml).
            problems.append("%s: privileged: true (list a device in the projects entry's devices, "
                            "a capability in cap_add)" % svc)
        listed = {d["path"] for d in project(name).get("devices") or [] if d["service"] == svc}
        for dev in scfg.get("devices") or []:
            if compose_device_target(dev) not in listed:
                problems.append("%s: passes the host device %s, which the projects entry does not list "
                                "for it (devices)" % (svc, dev.get("source") if isinstance(dev, dict) else dev))
        for port in scfg.get("ports") or []:
            pub = str(port.get("published") or "") if isinstance(port, dict) else ""
            low = pub.split("-")[0]
            if low.isdigit() and int(low) < 1024:
                problems.append("%s: publishes port %s (below 1024: list it in the project's "
                                "public_ports and publish the redirect target instead)" % (svc, pub))
            if waf_port and published_covers(pub, waf_port) and port.get("host_ip") not in ("127.0.0.1", "::1"):
                problems.append("%s: publishes the WAF's upstream port %s beyond loopback "
                                "(it would be reachable around the WAF)" % (svc, pub))
    return problems


def checked_config(name):
    """(Compose model, problems): a file that cannot be read is a problem too."""
    links = [os.path.relpath(f, project_dir(name)) for f in locked_files(name)
             if os.path.islink(f) or (os.path.lexists(f) and not os.path.isfile(f))]
    if links:
        # A link has no immutable flag, so a project-admin could swap it.
        return None, ["%s is not a plain file: the Compose files of a project with "
                      "project-admins are locked on this host, which needs plain files"
                      % ", ".join(links)]
    try:
        cfg = compose_config(name)
    except (subprocess.SubprocessError, ValueError) as exc:
        return None, ["the Compose file cannot be read: %s"
                      % (getattr(exc, "stderr", "") or str(exc)).strip()[-300:]]
    return cfg, compose_problems(name, cfg)


# §doc projects.waf-labels — A site's WAF settings from its Compose labels
# =============================================================================
# WAF settings from a project's labels
# =============================================================================
#
# A project behind the WAF sets its site's BunkerWeb settings with the
# labels BunkerWeb's own documentation uses (bunkerweb.<SETTING>), on the
# service that publishes the site's upstream (waf.upstream_port on
# 127.0.0.1). One WAF serves every site, holds every site's keys and reaches
# every upstream, and BunkerWeb renders values verbatim into NGINX and Lua,
# so only the settings below are accepted, each value against a grammar of
# its own; ModSecurity text only as rule removals and a paranoia level
# (waf_modsec). A setting the superuser gave the site in the inventory wins
# (projects.json waf_locked); the paranoia level can only be raised above
# the site's minimum (waf_paranoia_min).

YESNO = r"yes|no"
URI_RX = r"\^?/[A-Za-z0-9/_.*+?()|~-]*\$?"   # a path regex: no quotes, backslashes, braces, spaces
HEADER = r"[A-Za-z0-9 !#%&'()*+,./:;<=>?@\[\]^_|~-]{1,1024}"  # no " \ $ { } ` or line breaks
METHODS = r"(GET|HEAD|POST|PUT|PATCH|DELETE|OPTIONS)"


def _range(lo, hi):
    return lambda v: lo <= int(re.match(r"[0-9]+", v).group()) <= hi


def _size(v):
    n = int(v[:-1]) if v[-1:].isalpha() else int(v)
    return n * {"k": 1, "m": 1024, "g": 1048576}.get(v[-1:].lower(), 1 / 1024) <= 10 * 1048576


# (setting name, value grammar, an extra check or None); BunkerWeb 1.6
# names, every one a per-site (multisite) setting.
WAF_SETTINGS = [
    (r"USE_ANTIBOT", r"no|cookie|javascript|captcha", None),
    (r"ANTIBOT_IGNORE_URI", URI_RX + r"( " + URI_RX + r"){0,19}", None),
    (r"USE_BAD_BEHAVIOR", YESNO, None),
    (r"BAD_BEHAVIOR_STATUS_CODES", r"[1-5][0-9]{2}( [1-5][0-9]{2}){0,19}", None),
    (r"BAD_BEHAVIOR_THRESHOLD", r"[0-9]{1,4}", _range(1, 1000)),
    (r"BAD_BEHAVIOR_COUNT_TIME", r"[0-9]{1,5}", _range(1, 86400)),
    (r"BAD_BEHAVIOR_BAN_TIME", r"[0-9]{1,7}", _range(60, 2592000)),
    (r"USE_LIMIT_REQ", YESNO, None),
    (r"LIMIT_REQ_URL(_[1-9][0-9]?)?", URI_RX, None),
    (r"LIMIT_REQ_RATE(_[1-9][0-9]?)?", r"[0-9]{1,5}r/[smhd]", None),
    (r"LIMIT_CONN_MAX_HTTP[123]", r"[0-9]{1,5}", _range(1, 10000)),
    (r"MAX_CLIENT_SIZE", r"[0-9]{1,8}[kKmMgG]?", _size),               # up to 10g
    (r"ALLOWED_METHODS", METHODS + r"(\|" + METHODS + r"){0,6}", None),
    (r"REVERSE_PROXY_WS|REVERSE_PROXY_BUFFERING", YESNO, None),
    (r"REVERSE_PROXY_(CONNECT|READ|SEND)_TIMEOUT", r"[0-9]{1,4}s", _range(1, 3600)),
    (r"CONTENT_SECURITY_POLICY|PERMISSIONS_POLICY", HEADER, None),
    (r"REFERRER_POLICY", r"no-referrer|no-referrer-when-downgrade|origin|origin-when-cross-origin"
                         r"|same-origin|strict-origin|strict-origin-when-cross-origin|unsafe-url", None),
    (r"X_FRAME_OPTIONS", r"DENY|SAMEORIGIN", None),
    (r"STRICT_TRANSPORT_SECURITY", r"max-age=[0-9]{1,9}(; includeSubDomains(; preload)?)?", None),
    # Every plain-HTTP request sent to HTTPS, certificate or not. Only "yes":
    # a label can make its site stricter here, never weaker.
    (r"REDIRECT_HTTP_TO_HTTPS", r"yes", None),
    (r"USE_CORS|CORS_ALLOW_CREDENTIALS", YESNO, None),
    (r"CORS_ALLOW_ORIGIN", r"\*|self|\^?https?://([A-Za-z0-9*:()|?-]|\\\.)+\$?", None),
    (r"CORS_ALLOW_METHODS", r"\*|[A-Z]{3,7}(, ?[A-Z]{3,7}){0,9}", None),
    (r"CORS_ALLOW_HEADERS|CORS_EXPOSE_HEADERS", r"\*|[A-Za-z0-9-]{1,64}(, ?[A-Za-z0-9-]{1,64}){0,29}", None),
    (r"CORS_MAX_AGE", r"[0-9]{1,6}", _range(0, 604800)),
    (r"WHITELIST_COUNTRY|BLACKLIST_COUNTRY", r"[A-Z]{2}( [A-Z]{2}){0,249}", None),
    (r"MODSECURITY_SEC_RULE_ENGINE", r"On|DetectionOnly", None),          # never Off
    (r"USE_GZIP|USE_BROTLI", YESNO, None),
]

# Settings only a superuser gives a site (the inventory's waf: section):
# its names, upstream and certificates, whitelists (they skip every check,
# not one rule), ModSecurity and its rule sets, other custom configurations.
# A label for one of them is ignored, with one notice naming them all.
WAF_SUPERUSER_ONLY = [
    r"SERVER_NAME|USE_REVERSE_PROXY|REVERSE_PROXY_HOST|REVERSE_PROXY_URL.*|AUTO_LETS_ENCRYPT"
    r"|USE_CUSTOM_SSL|CUSTOM_SSL_.*|USE_LETS_ENCRYPT.*|LETS_ENCRYPT_.*",
    r"USE_WHITELIST|WHITELIST_.*",
    r"USE_MODSECURITY|USE_MODSECURITY_CRS|USE_MODSECURITY_CRS_PLUGINS|MODSECURITY_CRS_PLUGINS",
    r"CUSTOM_CONF_.*",
]

# Settings that lower the site's protection: their changes alert as warnings.
WAF_WEAKER = {
    "USE_ANTIBOT": lambda v: v in ("no", "cookie"),
    "USE_BAD_BEHAVIOR": lambda v: v == "no",
    "USE_LIMIT_REQ": lambda v: v == "no",
    "MODSECURITY_SEC_RULE_ENGINE": lambda v: v == "DetectionOnly",
    "ANTIBOT_IGNORE_URI": lambda v: True,
}

# CRS rules that set the CRS up or sum the scores up and block: removing
# one of them would switch the rule set off rather than one false positive.
CRS_KEEP = [(900000, 901999), (949000, 949999), (959000, 959999), (980000, 980999)]
MODSEC_FIELD = (r"(ARGS|ARGS_GET|ARGS_POST|ARGS_NAMES|FILES|FILES_NAMES|REQUEST_HEADERS"
                r"|REQUEST_COOKIES|REQUEST_COOKIES_NAMES):[A-Za-z0-9_.-]{1,64}")
MODSEC_TAG = r"(attack|language|platform)-[a-z0-9-]{2,32}"


def modsec_id_ok(rid):
    n = int(rid)
    return 900000 <= n <= 999999 and not any(lo <= n <= hi for lo, hi in CRS_KEEP)


def own_rule_id(seed):
    """A rule ID of the host's own, from 100000000 up: neither the CRS's,
    BunkerWeb's nor the templates' (all below 10000000), and two sites'
    rules never share one (the seed names the project)."""
    return 100000000 + zlib.crc32(seed.encode()) % 800000000


def ctl_problem(a):
    """None for a ctl: action that removes one CRS rule (for one field, or by
    tag), else why it is refused."""
    c = re.fullmatch(r"ctl:ruleRemoveById=([0-9]{6})", a) or \
        re.fullmatch(r"ctl:ruleRemoveTargetById=([0-9]{6});(%s)" % MODSEC_FIELD, a) or \
        re.fullmatch(r"ctl:ruleRemoveByTag=(%s)" % MODSEC_TAG, a)
    if not c:
        return "action %s is not accepted (only pass, nolog and ctl:ruleRemove…)" % a[:80]
    if not c.group(0).startswith("ctl:ruleRemoveByTag") and not modsec_id_ok(c.group(1)):
        return "rule %s is the Core Rule Set's setup or blocking rule" % c.group(1)
    return None


def waf_modsec(name, label, value, minimum):
    """(directive, problem) for one ModSecurity label. The directive is
    rebuilt from what the grammar allows, with an ID of its own (the label's
    is not kept: two sites' rules must never share one)."""
    return modsec_rule(label, value, minimum, label.startswith("CUSTOM_CONF_MODSEC_CRS_"),
                       own_rule_id("%s/%s" % (name, label)))


def modsec_rule(label, value, minimum, crs, own):
    """(directive, problem) for one one-line ModSecurity directive, a label's
    or a template's (where it is, in label): before the Core Rule Set loads
    (crs) only the paranoia level, after it the rule removals below."""
    v = " ".join(value.split())
    if crs:
        m = re.fullmatch(r'SecAction "id:[0-9]+,phase:1,(?:pass,nolog|nolog,pass)(?:,t:none)?,'
                         r'setvar:tx\.blocking_paranoia_level=([1-4])"', v)
        if not m:
            return None, "%s: only a SecAction setting tx.blocking_paranoia_level (1-4) is accepted" % label
        level = int(m.group(1))
        if level < minimum:
            return None, ("%s: paranoia level %d is below this site's minimum, %d (a superuser's "
                          "setting), which the site keeps" % (label, level, minimum))
        return ("PARANOIA", 'SecAction "id:%d,phase:1,pass,nolog,setvar:tx.blocking_paranoia_level=%d"'
                % (own, level)), None
    m = re.fullmatch(r"SecRuleRemoveById((?: [0-9]{6}){1,20})", v)
    if m:
        ids = m.group(1).split()
        if not all(modsec_id_ok(i) for i in ids):
            return None, "%s: only Core Rule Set rules (900000-999999, not its setup or blocking rules) may be removed" % label
        return (label, "SecRuleRemoveById " + " ".join(ids)), None
    m = re.fullmatch(r'SecRuleUpdateTargetById ([0-9]{6}) "!(%s)"' % MODSEC_FIELD, v)
    if m:
        if not modsec_id_ok(m.group(1)):
            return None, "%s: rule %s is the Core Rule Set's setup or blocking rule" % (label, m.group(1))
        return (label, 'SecRuleUpdateTargetById %s "!%s"' % (m.group(1), m.group(2))), None
    m = re.fullmatch(r'SecRule (REQUEST_FILENAME|REQUEST_URI) "@(beginsWith|streq|endsWith) (/[A-Za-z0-9/_.~%-]{0,200})" '
                     r'"id:[0-9]+,phase:([12]),((?:[a-zA-Z:=;_./0-9-]+,?)+)"', v)
    if not m:
        return None, ("%s: not one of the accepted forms: SecRuleRemoveById <ids>, SecRuleUpdateTargetById <id> "
                      '"!ARGS:<name>", or SecRule REQUEST_FILENAME "@beginsWith /path" '
                      '"id:…,phase:1,pass,nolog,ctl:ruleRemoveById=<id>"' % label)
    var, op, path, phase, actions = m.groups()
    ctls = []
    for a in actions.rstrip(",").split(","):
        if a in ("pass", "nolog", "t:none"):
            continue
        problem = ctl_problem(a)
        if problem:
            return None, "%s: %s" % (label, problem)
        ctls.append(a)
    if not ctls:
        return None, "%s: the rule removes nothing (no ctl:ruleRemove… action)" % label
    return (label, 'SecRule %s "@%s %s" "id:%d,phase:%s,pass,nolog,%s"'
            % (var, op, path, own, phase, ",".join(ctls))), None


def waf_setting_problem(key, value):
    """None when a project may give its site this setting with this value;
    "superuser" for a setting only the superuser gives; else the reason it
    is ignored."""
    if any(re.fullmatch(n, key) for n in WAF_SUPERUSER_ONLY):
        return "superuser"
    rule = next((r for r in WAF_SETTINGS if re.fullmatch(r[0], key)), None)
    if rule is None:
        return "not a setting projects set on this host (see roles/projects/README.md)"
    if not re.fullmatch(rule[1], value) or (rule[2] and not rule[2](value)):
        return "%r is not a value this host accepts" % value[:200]
    return None


def waf_settings(name, cfg):
    """(settings, notes) for this project's site: its template.json first
    (waf_template), then the bunkerweb.* labels of the service that
    publishes its upstream, which win over the template. The BunkerWeb
    settings unprefixed, and a note for everything ignored. Something this
    host does not take is never an error: the same files may run elsewhere,
    behind another WAF that does."""
    p = project(name)
    if not p.get("waf_server_names") or not cfg:
        return {}, []
    port = str(p.get("waf_upstream_port") or "")
    locked = set(p.get("waf_locked") or [])
    minimum = int(p.get("waf_paranoia_min") or 1)
    settings, notes, superuser_only = {}, [], []
    for key, value in waf_template(name, minimum, notes, superuser_only).items():
        if key in locked:
            notes.append("template.json %s ignored: the superuser set it for this site" % key)
        else:
            settings[key] = value
    for svc, scfg in sorted(cfg.get("services", {}).items()):
        labels = {k[10:]: str(v) for k, v in (scfg.get("labels") or {}).items() if k.startswith("bunkerweb.")}
        if not labels:
            continue
        site = any(published_covers(pt.get("published"), port) and pt.get("host_ip") in ("127.0.0.1", "::1")
                   for pt in scfg.get("ports") or [] if isinstance(pt, dict))
        if not site:
            notes.append("labels of service %s ignored: only the service publishing the site's "
                         "upstream (127.0.0.1:%s) sets its WAF settings" % (svc, port))
            continue
        for key, value in sorted(labels.items()):
            if "\n" in value or "\r" in value:
                notes.append("bunkerweb.%s ignored: its value is more than one line" % key)
            elif key in locked:
                notes.append("bunkerweb.%s ignored: the superuser set it for this site" % key)
            elif key.startswith("CUSTOM_CONF_MODSEC_") and re.fullmatch(r"CUSTOM_CONF_MODSEC_[A-Za-z0-9_-]{1,40}", key):
                got, problem = waf_modsec(name, key, value, minimum)
                out = None if problem else ("CUSTOM_CONF_MODSEC_CRS_PARANOIA" if got[0] == "PARANOIA" else got[0])
                if problem:
                    notes.append("bunkerweb.%s; ignored" % problem)
                elif out in locked:
                    notes.append("bunkerweb.%s ignored: the superuser set it for this site" % key)
                else:
                    settings[out] = got[1]
            else:
                problem = waf_setting_problem(key, value)
                if problem == "superuser":
                    superuser_only.append("bunkerweb." + key)
                elif problem:
                    notes.append("bunkerweb.%s ignored: %s" % (key, problem))
                else:
                    settings[key] = value
    if superuser_only:
        notes.insert(0, "%s ignored: on this host only the superuser sets a site's routing and host names, "
                        "certificates, whitelists and ModSecurity itself (the inventory's waf: section)"
                     % ", ".join(superuser_only))
    return settings, notes


# §doc projects.waf-template — A site's WAF settings from its template.json
# =============================================================================
# WAF settings from the project's own BunkerWeb template
# =============================================================================
#
# A project may carry a BunkerWeb template at the root of its repository,
# in the format of BunkerWeb's community templates: template.json, whose
# "settings" are its site's settings and whose "configs" name files under
# configs/<type>/. The same directory then also imports into any
# BunkerWeb's web UI. Here it is held to the rules of the labels above, read
# with every commit, and the labels win over it:
#   - settings: those of WAF_SETTINGS. The routing a template carries as a
#     placeholder (SERVER_NAME, REVERSE_PROXY_HOST ...) is the host's and is
#     skipped quietly; other superuser-only settings are ignored with a note.
#   - configs: ModSecurity only (modsec-crs/ before the Core Rule Set loads,
#     modsec/ after it), every directive one of the rule removals the labels
#     take, or a rule that removes rules for one path (below), written as the
#     templates' guide writes them (continued lines, one action per line,
#     chained conditions). Each is rebuilt from what the grammar allows, with
#     an ID of the host's own. NGINX snippets (server-http/) only from a
#     superuser's template (waf.template in the inventory).
# Every file is opened without following a symbolic link, inside the
# checkout only: a link in the repository cannot make root read anything
# else.

TEMPLATE_FILE = "template.json"
TEMPLATE_MAX_BYTES = 256 * 1024
TEMPLATE_CONFIG = re.compile(r"(modsec-crs|modsec|server-http)/([A-Za-z0-9_.-]{1,64})\.conf")
# What the host decides for every site; templates carry placeholders for it.
TEMPLATE_HOST_OWNED = re.compile(r"SERVER_NAME|USE_REVERSE_PROXY|REVERSE_PROXY_HOST|REVERSE_PROXY_URL|AUTO_LETS_ENCRYPT")
SECRULE = re.compile(r'SecRule (\S+) "([^"]*)"(?: "([^"]*)")?')
T_ACTION = r"t:(none|normalizePath|normalisePath|lowercase|urlDecodeUni)"
RULE_START = re.compile(r"(REQUEST_FILENAME|REQUEST_URI)")
RULE_START_OP = re.compile(r"@(beginsWith|streq|endsWith) (/[A-Za-z0-9/_.~%-]{0,200})")
RULE_LINK = re.compile(r"&?(ARGS|ARGS_GET|ARGS_POST):[A-Za-z0-9_.-]{1,64}"
                       r"|ARGS_NAMES|ARGS_GET_NAMES|ARGS_POST_NAMES|REQUEST_METHOD|REQUEST_FILENAME")
RULE_LINK_OP = re.compile(r"@(beginsWith|streq|endsWith|eq) ([A-Za-z0-9/_.~%:-]{1,200})")


def read_in_checkout(name, rel):
    """The text of a file in the project's checkout, None when it is not
    there. Each directory on the way and the file itself are opened without
    following a symbolic link (ValueError), so nothing outside the checkout
    is read; also ValueError for anything but a regular UTF-8 file of at
    most TEMPLATE_MAX_BYTES."""
    parts = rel.split("/")
    fd = os.open(project_dir(name), os.O_RDONLY | os.O_DIRECTORY)
    try:
        for part in parts[:-1]:
            nfd = os.open(part, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW, dir_fd=fd)
            os.close(fd)
            fd = nfd
        ffd = os.open(parts[-1], os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK, dir_fd=fd)
    except FileNotFoundError:
        return None
    except OSError as exc:  # ELOOP (a symbolic link), ENOTDIR
        raise ValueError("%s is not a plain file in the checkout" % rel) from exc
    finally:
        os.close(fd)
    with os.fdopen(ffd, "rb") as f:
        st = os.fstat(f.fileno())
        if not stat.S_ISREG(st.st_mode):
            raise ValueError("%s is not a plain file" % rel)
        data = f.read(TEMPLATE_MAX_BYTES + 1)
    if len(data) > TEMPLATE_MAX_BYTES:
        raise ValueError("%s is larger than %d KB" % (rel, TEMPLATE_MAX_BYTES // 1024))
    try:
        return data.decode("utf-8")
    except UnicodeDecodeError as exc:
        raise ValueError("%s is not UTF-8 text" % rel) from exc


def modsec_directives(text):
    """[(line, directive)]: a ModSecurity file's directives, each joined
    across its continued lines (a backslash at the end) with its whitespace
    collapsed, comments left out. A comment inside a continued directive
    (the templates' guide forbids it: ModSecurity does not read it as a
    comment) gives (line, None), and the rest of that directive is skipped."""
    out, cur, start, broken = [], [], 0, False
    for no, raw in enumerate(text.splitlines(), 1):
        line = raw.strip()
        if broken:
            broken = line.endswith("\\")
            continue
        if not cur:
            if not line or line.startswith("#"):
                continue
            start = no
        elif line.startswith("#"):
            out.append((start, None))
            cur, broken = [], True
            continue
        more = line.endswith("\\")
        cur.append(line[:-1] if more else line)
        if not more:
            out.append((start, " ".join(" ".join(cur).split())))
            cur = []
    if cur:
        out.append((start, None))
    return out


def rule_actions(text):
    return [a.strip() for a in (text or "").split(",") if a.strip()]


def template_secrule(group, own):
    """(directive, problem) for a rule that removes rules where its
    conditions hold: a first condition on the path (REQUEST_FILENAME or
    REQUEST_URI, @streq, @beginsWith or @endsWith), then optionally chained
    ones on a query or form field, its name, or the method, with literal
    values; actions only an id, phase 1 or 2, pass, nolog, transformations
    and ctl: removals (on the first rule)."""
    m = SECRULE.fullmatch(group[0])
    if not m or not RULE_START.fullmatch(m.group(1)) or not RULE_START_OP.fullmatch(m.group(2)):
        return None, ("not one of the accepted forms: a rule removal (SecRuleRemoveById, "
                      "SecRuleUpdateTargetById), or SecRule REQUEST_FILENAME \"@streq /path\" with "
                      "ctl:ruleRemove… actions")
    phase, ts, ctls, chain = None, [], [], False
    for a in rule_actions(m.group(3)):
        if re.fullmatch(r"id:[0-9]{1,9}|pass|nolog", a):
            continue
        if re.fullmatch(r"phase:[12]", a):
            phase = a[6:]
        elif re.fullmatch(T_ACTION, a):
            ts.append(a)
        elif a == "chain":
            chain = True
        else:
            problem = ctl_problem(a)
            if problem:
                return None, problem
            ctls.append(a)
    if not phase:
        return None, "the rule has no phase:1 or phase:2"
    if not ctls:
        return None, "the rule removes nothing (no ctl:ruleRemove… action)"
    lines = ['SecRule %s "%s" "%s"' % (m.group(1), m.group(2), ",".join(
        ["id:%d" % own, "phase:" + phase, "pass"] + ts + ["nolog"] + ctls + (["chain"] if chain else [])))]
    for link in group[1:]:
        if not chain:
            break
        lm = SECRULE.fullmatch(link or "")
        if not lm or not RULE_LINK.fullmatch(lm.group(1)) or not RULE_LINK_OP.fullmatch(lm.group(2)):
            return None, ("a chained condition is not one this host takes (a query or form field, "
                          "its name or the method, with @streq, @beginsWith, @endsWith or @eq and a plain value)")
        acts = rule_actions(lm.group(3))
        if any(a != "chain" and not re.fullmatch(T_ACTION, a) for a in acts):
            return None, "a chained condition may only have transformations (t:) and chain"
        chain = "chain" in acts
        lines.append('SecRule %s "%s"%s' % (lm.group(1), lm.group(2), (' "%s"' % ",".join(acts)) if acts else ""))
    if chain:
        return None, "the last rule of the chain says chain"
    return "\n".join(lines), None


def template_config(name, path, text, minimum):
    """(directives, paranoia directive or None, problems) for one ModSecurity
    file of the template."""
    crs = path.startswith("modsec-crs/")
    kept, paranoia, problems = [], None, []
    dirs = modsec_directives(text)
    i = 0
    while i < len(dirs):
        line, d = dirs[i]
        i += 1
        where = "configs/%s line %d" % (path, line)
        if d is None:
            problems.append("%s: a comment inside a continued directive" % where)
            continue
        group = [d]
        while True:
            m = SECRULE.fullmatch(group[-1] or "")
            if not m or "chain" not in rule_actions(m.group(3)):
                break
            group.append(dirs[i][1] if i < len(dirs) else None)
            i += 1
        seed = re.search(r"\bid:([0-9]+)", d)
        own = own_rule_id("%s/template/%s/%s" % (name, path, seed.group(1) if seed else line))
        if d.startswith("SecRule "):
            got, problem = template_secrule(group, own)
        elif crs and not d.startswith("SecAction "):
            got, problem = None, ("only rules for one path (SecRule … ctl:ruleRemove…) and the paranoia "
                                  "level take effect before the Core Rule Set loads; removals belong in configs/modsec/")
        elif not crs and d.startswith("SecAction "):
            got, problem = None, "the paranoia level belongs in configs/modsec-crs/"
        else:
            got, problem = modsec_rule(where, d, minimum, crs, own)
            if problem:
                problem = problem[len(where) + 2:]
            elif got[0] == "PARANOIA":
                paranoia, got = got[1], None
            else:
                got = got[1]
        if problem:
            problems.append("%s: %s" % (where, problem))
        elif got:
            kept.append(got)
    return kept, paranoia, problems


def waf_template(name, minimum, notes, superuser_only):
    """The settings the project's template.json gives its site, filtered as
    labels are; what is ignored goes to notes (superuser-only settings to
    superuser_only)."""
    try:
        text = read_in_checkout(name, TEMPLATE_FILE)
    except ValueError as exc:
        notes.append("template ignored: %s" % exc)
        return {}
    if text is None:
        return {}
    try:
        tpl = json.loads(text)
    except ValueError as exc:
        notes.append("template.json ignored: not valid JSON (%s)" % str(exc)[:120])
        return {}
    if not isinstance(tpl, dict):
        notes.append("template.json ignored: not a JSON object")
        return {}
    out = {}
    tset = tpl.get("settings") or {}
    for key, value in sorted(tset.items() if isinstance(tset, dict) else []):
        if not isinstance(key, str) or not re.fullmatch(r"[A-Z][A-Z0-9_]{0,99}", key):
            notes.append("template.json setting %r ignored: not a BunkerWeb setting name" % str(key)[:60])
        elif TEMPLATE_HOST_OWNED.fullmatch(key):
            continue  # a placeholder: the host routes the site
        elif not isinstance(value, str) or "\n" in value or "\r" in value:
            notes.append("template.json %s ignored: its value is not one line of text" % key)
        else:
            problem = waf_setting_problem(key, value)
            if problem == "superuser":
                superuser_only.append("template.json " + key)
            elif problem:
                notes.append("template.json %s ignored: %s" % (key, problem))
            else:
                out[key] = value
    configs = tpl.get("configs") or []
    for path in configs if isinstance(configs, list) else []:
        m = TEMPLATE_CONFIG.fullmatch(path) if isinstance(path, str) else None
        if not m:
            notes.append("template.json config %r ignored: not configs/<modsec-crs|modsec|server-http>/<name>.conf"
                         % str(path)[:80])
            continue
        if m.group(1) == "server-http":
            superuser_only.append("template.json configs/" + path)
            continue
        try:
            body = read_in_checkout(name, "configs/" + path)
        except ValueError as exc:
            notes.append("template.json config ignored: %s" % exc)
            continue
        if body is None:
            notes.append("template.json config configs/%s ignored: the file is missing" % path)
            continue
        kept, paranoia, problems = template_config(name, path, body, minimum)
        notes.extend("%s; ignored" % pr for pr in problems)
        if paranoia:
            out["CUSTOM_CONF_MODSEC_CRS_PARANOIA"] = paranoia
        if kept:
            key = "CUSTOM_CONF_%s_%s" % ("MODSEC_CRS" if m.group(1) == "modsec-crs" else "MODSEC",
                                         re.sub(r"[^A-Za-z0-9_-]", "_", m.group(2))[:40])
            out[key] = "\n".join(kept)
    return out


def waf_site_file(name):
    return os.path.join(WAF_SITES_DIR, name + ".json")


def waf_summary(name):
    """(settings, notes) as last applied."""
    try:
        with open(os.path.join(WAF_SUMMARY_DIR, name + ".json"), encoding="utf-8") as f:
            data = json.load(f)
        return data.get("settings", {}), data.get("ignored", [])
    except (OSError, ValueError):
        return {}, []


def waf_running():
    res = subprocess.run(["systemctl", "is-active", "--quiet", "project-%s.service" % WAF_PROJECT], check=False)
    return WAF_PROJECT in CFG["projects"] and res.returncode == 0


def waf_serves(name, timeout):
    """True once the WAF answers the site's first host name with anything
    but a gateway error (the upstream's own 404 or 403 is an answer)."""
    host = project(name)["waf_server_names"][0]
    deadline = time.monotonic() + timeout
    while True:
        res = subprocess.run(["curl", "-s", "-m", "5", "-o", "/dev/null", "-w", "%{http_code}",
                              "-H", "Host: " + host, "http://127.0.0.1:80/"],
                             capture_output=True, text=True, check=False)
        if res.stdout.strip() not in ("", "000", "502", "503", "504"):
            return True
        if time.monotonic() >= deadline:
            log("    TIMEOUT: the WAF does not serve %s (last answer %s)" % (host, res.stdout.strip() or "none"))
            return False
        time.sleep(3)


def waf_write(name, settings, notes):
    """Write the project's site file and summary; the previous site file's
    text (None if there was none) is returned for a rollback."""
    path = waf_site_file(name)
    try:
        with open(path, encoding="utf-8") as f:
            before = f.read()
    except OSError:
        before = None
    site = project(name)["waf_server_names"][0]
    # Compose interpolates $ in its files: $$ is a literal one.
    env = {"%s_%s" % (site, k): v.replace("$", "$$") for k, v in sorted(settings.items())}
    text = json.dumps({"services": {"bw-scheduler": {"environment": env}}}, indent=2, sort_keys=True) + "\n"
    if settings and text != before:
        os.makedirs(WAF_SITES_DIR, mode=0o750, exist_ok=True)
        gid = grp.getgrnam(project(WAF_PROJECT)["account"]).gr_gid
        os.chown(WAF_SITES_DIR, 0, gid)
        tmp = path + ".tmp"
        with open(tmp, "w", encoding="utf-8") as f:
            f.write(text)
        os.chown(tmp, 0, gid)
        os.chmod(tmp, 0o640)
        os.replace(tmp, path)
    elif not settings and before is not None:
        os.unlink(path)
    waf_write_summary(name, settings, notes)
    return before, (text if settings else None)


def waf_restore(name, before):
    path = waf_site_file(name)
    if before is None:
        with contextlib.suppress(FileNotFoundError):
            os.unlink(path)
    else:
        with open(path, "w", encoding="utf-8") as f:
            f.write(before)


# §doc projects.waf-apply — A site's labels applied, rolled back if the WAF breaks
def waf_apply(name, cfg):
    """Apply the project's site settings (its template.json and labels) to
    the WAF; False (and the previous settings back) if the WAF stops serving
    the site. Every change alerts
    the security list and the project's admins, as a warning when it lowers
    the site's protection."""
    if not project(name).get("waf_server_names") or name == WAF_PROJECT:
        return True
    settings, notes = waf_settings(name, cfg)
    for n in notes:
        log("    %s" % n)
    old, old_notes = waf_summary(name)
    before, after = waf_write(name, settings, notes)
    if before == after:
        if notes != old_notes:
            alert(name, "WAF settings ignored: %s on %s" % (name, S["hostname"]),
                  "Project %s has WAF settings (template.json, labels) this host's WAF does not take\n"
                  "(they may be meant for another WAF); its site's settings did not change:\n\n%s\n\nServer: %s\n"
                  % (name, "\n".join("  " + n for n in notes), S["hostname"]), "notice")
        return True
    changes = ["  %s: %s -> %s" % (k, old.get(k, "(default)"), settings.get(k, "(default)"))
               for k in sorted(set(old) | set(settings)) if old.get(k) != settings.get(k)]
    log("  WAF settings of %s changed:\n%s" % (name, "\n".join("  " + c for c in changes)))
    if not waf_running():
        return True  # applied when the WAF starts (its Compose files include the site file)
    ok = False
    try:
        apply_project(WAF_PROJECT)
        ok = waf_serves(name, int(project(WAF_PROJECT)["rollback_wait_seconds"]))
    except (Failure, subprocess.SubprocessError, OSError, ValueError) as exc:
        log("    %s" % exc)
    if not ok:
        log("  WAF settings of %s rolled back: the WAF stopped serving the site" % name)
        waf_restore(name, before)
        waf_write_summary(name, old, old_notes)
        with contextlib.suppress(Failure, subprocess.SubprocessError, OSError, ValueError):
            apply_project(WAF_PROJECT)
        return False
    weaker = [k for k in settings if old.get(k) != settings[k] and waf_weakens(k, settings[k])]
    alert(name, "WAF settings changed: %s on %s" % (name, S["hostname"]),
          "Project %s changed its site's WAF settings (its template.json and Compose labels):\n\n%s\n\n%s%s"
          "Server: %s\nEvery request: sudo waf-log %s\n"
          % (name, "\n".join(changes),
             ("These lower the site's protection: %s\n\n" % ", ".join(weaker)) if weaker else "",
             ("Ignored:\n%s\n\n" % "\n".join("  " + n for n in notes)) if notes else "",
             S["hostname"], name), "warning" if weaker else "notice")
    return True


def waf_weakens(key, value):
    """A rule removal, or a setting in WAF_WEAKER at a weaker value."""
    if key.startswith("CUSTOM_CONF_MODSEC_"):
        return key != "CUSTOM_CONF_MODSEC_CRS_PARANOIA"
    return key in WAF_WEAKER and WAF_WEAKER[key](value)


def waf_write_summary(name, settings, notes):
    os.makedirs(WAF_SUMMARY_DIR, exist_ok=True)
    os.chmod(WAF_SUMMARY_DIR, 0o755)  # this program's umask (027) would close it to project-help
    tmp = os.path.join(WAF_SUMMARY_DIR, name + ".json.tmp")
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump({"settings": settings, "ignored": notes}, f, indent=2, sort_keys=True)
    os.chmod(tmp, 0o644)  # project-help reads it, unprivileged; nothing in it is secret
    os.replace(tmp, os.path.join(WAF_SUMMARY_DIR, name + ".json"))


# §doc projects.pre-update-backup — A fresh backup before every update
def backup_project(name):
    """Snapshot the project's data with restic before an update changes
    anything (backup_enabled): its checkout, its git data and, with
    backup_container_volumes_enabled, its account's volumes and generated
    secrets. Tagged
    `pre-update` and `project-<name>`, so it is easy to find and restic's
    retention keeps it apart from the nightly snapshots (they differ in
    paths). With backup_stop_projects_enabled the project is stopped during the copy,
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
        # Its generated secrets: a database restored without its password
        # would be locked out.
        secrets = os.path.join(pwd.getpwnam(p["account"]).pw_dir, S["secrets_subdir"])
        if os.path.isdir(secrets):
            paths.append(secrets)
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
        log("    stopping %s for a consistent copy (backup_stop_projects_enabled)" % name)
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


def pasta_hint(stderr):
    """A pointer to the fix when Podman could not stop pasta (the projects
    role's tasks/apparmor.yml): the profile lost the rule that lets it."""
    if "rootless netns: kill network process: permission denied" in (stderr or ""):
        return (" (AppArmor refused Podman's signal to pasta: run the playbook, whose"
                " projects role allows it; roles/projects/README.md#pasta-signal)")
    return ""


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
    started again afterwards, inside the new namespace.

    An engine that gives no answer (a command that reached its time limit)
    is a failed start too, so the caller rolls back as for any other."""
    try:
        deps = remove_netns_dependents(name, cfg or {}, [svc])
        res = compose_up(name, "--no-deps", svc)
        ok = res.returncode == 0
        if not ok:
            log("    %s failed to start: %s%s" % (svc, " | ".join(res.stderr.strip().splitlines()[-3:]),
                                                pasta_hint(res.stderr)))
        for dep in deps:
            compose_up(name, "--no-deps", dep)
        return ok and wait_healthy(name, svc, timeout)
    except (Failure, subprocess.SubprocessError) as exc:
        log("    %s failed to start: %s" % (svc, exc))
        return False


# §doc projects.health-wait — Waiting for the health check's own verdict
# A service with a health check is judged by the engine: healthy at its first
# passing check, unhealthy after `retries` failures in a row once its
# start_period is over. The first check runs only one interval after the
# start (30 seconds unless the file says otherwise), so a wait shorter than
# that ended before any check, and a healthy release was rolled back as
# "not healthy". The wait is therefore at least as long as the check needs to
# reach a verdict: start_period, then one more check than `retries`, each an
# interval plus its timeout (Docker's and Podman's defaults where the file
# sets none: 30 s, 30 s, 3 retries). rollback_wait_seconds stays the
# minimum. A healthy service still ends the wait at its first passing check;
# only a broken one takes the whole time to be rolled back.
HEALTH_DEFAULTS = {"Interval": 30, "Timeout": 30, "Retries": 3, "StartPeriod": 0}


def health_budget(name, svc):
    """Seconds the service's health check may take to reach a verdict, or 0
    (no health check, or its settings could not be read)."""
    res = compose(name, "ps", "--all", "--quiet", svc, check=False)
    ids = res.stdout.split()
    if not ids:
        return 0
    out = engine(project(name)["account"], "inspect", "--format", "{{json .Config.Healthcheck}}",
                 ids[0], check=False)
    try:
        hc = json.loads(out.stdout.strip() or "null")
    except ValueError:
        return 0
    if not isinstance(hc, dict) or not hc.get("Test") or hc["Test"][0] == "NONE":
        return 0

    def value(key):
        v = hc.get(key) or 0
        # Durations are nanoseconds; 0 or missing means the engine's default.
        v = v / 1e9 if key != "Retries" else v
        return v if v > 0 else HEALTH_DEFAULTS[key]

    return int(value("StartPeriod")
               + (value("Retries") + 1) * (value("Interval") + value("Timeout")))


# A service without a health check counts as up once the same container has
# run for this long without a restart. Its restart policy restarts a program
# that exits at once in place, and between restarts the engine reports it
# "running": one look at it would pass a service that never starts.
STEADY_SECONDS = 10
# More restarts than this while it is waited for, and the service is failing:
# a program that waits for its database may exit and be restarted once or
# twice, one that cannot start is restarted every second (with or without a
# health check, which then never reaches a verdict).
MAX_RESTARTS = 3


def container_run(name, svc):
    """(restart count, start time) of the service's container, or None: the
    same pair twice means it ran without a restart in between."""
    ids = compose(name, "ps", "--all", "--quiet", svc, check=False).stdout.split()
    if not ids:
        return None
    out = engine(project(name)["account"], "inspect", "--format",
                 "{{.RestartCount}} {{.State.StartedAt}}", ids[0], check=False)
    parts = out.stdout.strip().split(" ", 1)
    if len(parts) != 2 or not parts[0].isdigit():
        return None
    return int(parts[0]), parts[1]


def wait_healthy(name, svc, timeout):
    """True once healthy (with a health check), or running steadily (without
    one); False otherwise. Waits `timeout` seconds, or longer when the health
    check needs it.

    A service with a health check must report "healthy": while its container
    restarts, the engine can report it "running" with no health at all (Podman,
    between two restarts of a program that exits at once), which is no verdict."""
    start = time.monotonic()
    deadline = start + timeout
    has_check = None
    steady = None   # (container_run, since) while running without a health check
    first = None    # the restart count when first seen
    while True:
        st = service_status(name, svc)
        run = container_run(name, svc)
        if run is not None:
            first = run[0] if first is None else first
            if run[0] - first > MAX_RESTARTS:
                log("    %s keeps restarting (%d restarts while waited for)" % (svc, run[0] - first))
                return False
        if st:
            state, health, code = st
            if health == "healthy":
                return True
            if health == "unhealthy":
                log("    %s is UNHEALTHY" % svc)
                return False
            if state in ("exited", "dead"):
                log("    %s exited (code %s)" % (svc, code))
                return False
            if has_check is None and (health or state == "running"):
                budget = health_budget(name, svc)
                has_check = budget > 0
                if budget > timeout:
                    deadline = start + budget
                    log("    waiting up to %ds for %s's health check (start_period, interval,"
                        " timeout, retries)" % (budget, svc))
            if has_check is False and state == "running":
                if steady is None or steady[0] != run:
                    if steady is not None:
                        log("    %s restarted" % svc)
                    steady = (run, time.monotonic())
                elif time.monotonic() - steady[1] >= STEADY_SECONDS:
                    return True
        if time.monotonic() >= deadline:
            log("    TIMEOUT: %s not healthy within %ds" % (svc, int(deadline - start)))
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
        raise Failure("compose up failed for %s: %s%s"
                      % (name, " | ".join(res.stderr.strip().splitlines()[-3:]), pasta_hint(res.stderr)))
    log("%s started" % name)
    if not waf_apply(name, cfg):
        raise Failure("the WAF stopped serving %s with its template's and labels' settings; they were rolled back"
                      % name)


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
            log("  commit %s changes no service" % target[:12])
            # ... but maybe its site's WAF labels.
            if waf_apply(name, cfg):
                st["commit"] = target
            else:
                rollback_commit(name, st, "WAF settings", prev, target)
                return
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
    try:
        hand_over_all(name, new, sources, image_changed)
    except Exception:
        # A full disk, say. Left at the new commit, the checkout would have
        # nothing new for the next update, which would never apply the rest
        # of the commit; a reboot would, without the health check.
        if moved:
            move_checkout(name, prev)
        raise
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
            if waf_apply(name, cfg):
                st["commit"] = target
            else:
                rollback_commit(name, st, "WAF settings", prev, target)
                applied = old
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
    def plain(scfg):
        # The site's WAF labels change the WAF, not the service (waf_apply).
        labels = {k: v for k, v in (scfg.get("labels") or {}).items() if not k.startswith("bunkerweb.")}
        return dict(scfg, labels=labels)
    old_s = {s: plain(c) for s, c in old_cfg.get("services", {}).items()}
    new_s = {s: plain(c) for s, c in cfg.get("services", {}).items()}

    def rest(c):
        return {k: v for k, v in c.items() if k not in ("services", "name") and not k.startswith("x-")}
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
          "Health check FAILED (%s) in project %s after commit %s.\n"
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


def cmd_exec(name, svc, argv):
    """Run argv inside the project's running service `svc`, as the
    project's own account, and exit with its status. The account could run
    this itself; root only switches to it, as for every other command."""
    project(name)
    res = compose(name, "exec", "-T", svc, *argv, check=False)
    sys.stdout.write(res.stdout or "")
    sys.stderr.write(res.stderr or "")
    sys.exit(res.returncode)


# §doc projects.config-check — A configuration file checked in its service's image
def cmd_check(name, svc, path, argv):
    """Run `argv` (a checker such as promtool) in the service's verified
    image, as the project's account, against a copy of `path` mounted
    read-only at /check/file; exit with its status. Without a network,
    with a read-only root and no capabilities: the checker reads the file
    and nothing else. The playbook writes a file only once this passes.

    A project not started yet has no image in its account: the images it
    would fetch at its first start are fetched now (pulled by ct-pull,
    built, handed over and their IDs checked, as always)."""
    acct = project(name)["account"]
    st = load_state(name)
    image = st["current"].get(svc)
    if not image or image_id(acct, image) != bare(image):
        with locked():
            st = load_state(name)
            cfg, images, sources = supply(name, st)
            if svc not in images:
                raise Failure("project %s has no service %s" % (name, svc))
            if not st["current"]:
                hand_over_all(name, images, sources, list(images))
                st["current"] = images
                save_state(name, st)
            else:
                hand_over_all(name, images, sources, [svc])
            image = images[svc]
    stage = tempfile.mkdtemp(prefix=".check-", dir=configs_dir(name))
    try:
        os.chmod(stage, 0o755)
        copy = os.path.join(stage, "file")
        shutil.copyfile(path, copy)
        os.chmod(copy, 0o644)
        res = engine(acct, "run", "--rm", "--pull", "never", "--network", "none", "--read-only",
                     "--cap-drop", "ALL", "--security-opt", "no-new-privileges",
                     "--entrypoint", argv[0], "-v", "%s:/check/file:ro" % copy,
                     id_ref(image), *argv[1:], check=False, timeout=300)
    finally:
        shutil.rmtree(stage, ignore_errors=True)
    log("%s/%s: a configuration file checked with %s: %s"
        % (name, svc, os.path.basename(argv[0]), "passed" if res.returncode == 0 else "FAILED"))
    sys.stdout.write(res.stdout or "")
    sys.stderr.write(res.stderr or "")
    sys.exit(res.returncode)


def cmd_signal(name, svc, sig):
    """Send a running service a signal (HUP: reload its configuration)."""
    if sig not in ("HUP", "USR1", "USR2"):
        raise SystemExit("signal: HUP, USR1 or USR2")
    res = compose(name, "kill", "-s", sig, svc, check=False)
    if res.returncode != 0:
        raise Failure("could not signal %s of %s: %s" % (svc, name, (res.stderr or "").strip()[-200:]))
    log("%s: sent %s to %s" % (name, sig, svc))


def cmd_restart(name, svc):
    """Restart a running service and wait until it is healthy."""
    with locked():
        res = compose(name, "restart", svc, check=False)
        if res.returncode != 0:
            raise Failure("could not restart %s of %s: %s%s"
                          % (svc, name, (res.stderr or "").strip()[-200:], pasta_hint(res.stderr)))
        if not wait_healthy(name, svc, project(name)["rollback_wait_seconds"]):
            raise Failure("%s of %s is not healthy after its restart" % (svc, name))
    log("%s: restarted %s" % (name, svc))


# §doc projects.devices-follow — A device plugged in, unplugged, and the rules applied
# =============================================================================
# Host devices: each device's unit (project-device@<project>:<name>) runs
# device-attached when udev sees the device appear and device-detached when
# it goes; the playbook runs devices-apply after it changed the rules.
# =============================================================================

def unit_active(name):
    return subprocess.run(["systemctl", "is-active", "--quiet", "project-%s.service" % name],
                          check=False).returncode == 0


def project_device(name, dev_name):
    """The entry's device, or None: no longer listed (the playbook is
    stopping its unit)."""
    entry = CFG["projects"].get(name) or {}
    return next((d for d in entry.get("devices") or [] if d["name"] == dev_name), None)


def recreate_service(name, svc, cfg):
    """Recreate one service for its devices. A container whose device was
    unplugged may fail to stop cleanly, though it does stop (Podman:
    "conmon exited prematurely", found in testing), so it is stopped and
    removed first, and the services in its network namespace before it
    (Podman refuses to remove it while they exist)."""
    log("  %s: recreating %s for its devices" % (name, svc))
    deps = remove_netns_dependents(name, cfg, [svc])
    compose(name, "stop", svc, check=False)
    compose(name, "rm", "--force", "--stop", svc, check=False)
    res = compose_up(name, "--no-deps", svc)
    if res.returncode != 0:
        log("    %s failed to start: %s%s" % (svc, " | ".join(res.stderr.strip().splitlines()[-3:]),
                                            pasta_hint(res.stderr)))
    for dep in deps:
        compose_up(name, "--no-deps", dep)
    return res.returncode == 0 and wait_healthy(name, svc, project(name)["rollback_wait_seconds"])


def give_devices(name):
    """A running project's override written again, and the services whose
    devices changed since the last one recreated. True if any was."""
    if not unit_active(name):
        return False
    st = load_state(name)
    if not st["current"]:
        return False
    before = load_device_record(name) or {}
    cfg, problems = checked_config(name)
    if problems:
        raise Failure("%s was not given its devices: its Compose file is refused: %s"
                      % (name, "; ".join(problems)))
    write_override(name, st["current"], list(cfg["services"]), cfg)
    after = load_device_record(name) or {}
    changed = [s for s in service_order(cfg) if before.get(s) != after.get(s)]
    failed = [svc for svc in changed if not recreate_service(name, svc, cfg)]
    if failed:
        raise Failure("%s: %s did not come back after being recreated for its devices"
                      % (name, ", ".join(failed)))
    return bool(changed)


def cmd_device_attached(name, dev_name):
    # Unplugged while this runs, systemd stops the unit (SIGTERM). A
    # service recreated halfway would be left stopped, so this finishes
    # first; device-detached runs after it (ExecStopPost). The handler
    # does nothing: one that wrote the log could interrupt a write.
    signal.signal(signal.SIGTERM, lambda *_: None)
    dev = project_device(name, dev_name)
    if dev is None:
        log("%s: device %s connected, but the project no longer lists it" % (name, dev_name))
        return
    node, _ = device_node(name, dev)
    log("%s: device %s connected (%s)" % (name, dev_name, node or "gone again"))
    with locked():
        if not unit_active(name):
            log("  %s is not running; it gets the device when it starts" % name)
            return
        try:
            give_devices(name)
        except Failure as exc:
            alert(name, "%s: device %s connected, but not given to %s" % (name, dev_name, dev["service"]),
                  "%s\n\nSee: journalctl -u project-device@%s:%s\n" % (exc, name, dev_name))
            raise


def recheck_device_later(name, dev_name):
    """systemd drops udev's request to start a device's unit while the
    unit's stop is still queued ("Transaction ... is destructive", found
    on Ubuntu with a device replugged at once), and the device would not
    be followed again until the next run of the playbook. So when the unit
    stops, a timer checks again a few seconds later (device-recheck). It
    is unloaded once it ran, so the next unplug can set it again."""
    subprocess.run(["systemd-run", "--quiet", "--collect", "--on-active=%d" % DEVICE_RECHECK_SECONDS,
                    "--timer-property=AccuracySec=1s", "--timer-property=RemainAfterElapse=no",
                    "--unit=project-device-recheck-%s-%s" % (name, dev_name),
                    os.path.realpath(__file__), "device-recheck", name, dev_name],
                   check=False, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)


def cmd_device_recheck(name, dev_name):
    """The device's unit started again if systemd sees the device and the
    unit is not running: it then gives the device to the service."""
    if project_device(name, dev_name) is None:
        return
    link = os.path.join(DEVICES_LINK_DIR, name, dev_name)
    dev_unit = subprocess.run(["systemd-escape", "--path", "--suffix=device", link],
                              capture_output=True, text=True, check=False).stdout.strip()
    plugged = subprocess.run(["systemctl", "show", "-p", "SubState", "--value", dev_unit],
                             capture_output=True, text=True, check=False).stdout.strip() == "plugged"
    unit = "project-device@%s:%s.service" % (name, dev_name)
    if plugged and subprocess.run(["systemctl", "is-active", "--quiet", unit], check=False).returncode != 0:
        log("%s: device %s is connected again; following it" % (name, dev_name))
        subprocess.run(["systemctl", "--no-block", "start", unit], check=False)


def cmd_device_detached(name, dev_name):
    dev = project_device(name, dev_name)
    if dev is None:
        return
    result = os.environ.get("SERVICE_RESULT", "success")
    if result != "success":
        # device-attached failed (it raised its own alert): checking again
        # would only fail again.
        log("%s: device %s is not followed: its unit failed (%s)" % (name, dev_name, result))
        return
    if os.path.lexists(os.path.join(DEVICES_LINK_DIR, name, dev_name)):
        # The link is there: either its unit was stopped (shutdown, the
        # playbook) with the device still connected, or the device came
        # back before systemd stopped its unit (a quick replug, or a loose
        # cable: found in testing), under a node other than the service's.
        _, now = device_node(name, dev)
        given = ((load_device_record(name) or {}).get(dev["service"]) or {}).get(dev_name)
        if given in (None, "absent", now):
            log("%s: device %s is no longer followed" % (name, dev_name))
            return
        log("%s: device %s disconnected and connected again" % (name, dev_name))
        recheck_device_later(name, dev_name)
        alert(name, "%s: device %s disconnected and connected again" % (name, dev_name),
              "Device %s of project %s (service %s, %s in the container) was disconnected\n"
              "from %s and connected again at once, at %s.\n\n"
              "The service is recreated with it. If nobody replugged it, look at its cable\n"
              "and hub (a loose connection does this), and at the kernel's messages:\n"
              "journalctl -k | grep -i usb\n"
              % (dev_name, name, dev["service"], dev["path"], S.get("hostname", ""),
                 datetime.datetime.now().strftime("%Y-%m-%d %H:%M:%S")))
        return
    log("%s: device %s disconnected" % (name, dev_name))
    recheck_device_later(name, dev_name)
    alert(name, "%s: device %s disconnected" % (name, dev_name),
          "Device %s of project %s (service %s, %s in the container) was disconnected\n"
          "from %s at %s.\n\n"
          "The service keeps running without it. When the device is connected again,\n"
          "the service is recreated with it. If nobody unplugged it, look at its cable\n"
          "and hub, and at the kernel's messages: journalctl -k | grep -i usb\n"
          % (dev_name, name, dev["service"], dev["path"], S.get("hostname", ""),
             datetime.datetime.now().strftime("%Y-%m-%d %H:%M:%S")))


def held_nodes():
    """{node: ["project/name", ...]}: what udev's links point to now."""
    out = {}
    if not os.path.isdir(DEVICES_LINK_DIR):
        return out
    for proj in sorted(os.listdir(DEVICES_LINK_DIR)):
        pdir = os.path.join(DEVICES_LINK_DIR, proj)
        if os.path.islink(pdir) or not os.path.isdir(pdir):
            continue
        for dev in sorted(os.listdir(pdir)):
            link = os.path.join(pdir, dev)
            if os.path.islink(link):
                out.setdefault(os.path.realpath(link), []).append("%s/%s" % (proj, dev))
    return out


def apply_device_rules():
    """udev applies the changed rules to the devices they name and to those
    the projects held before; a node no rule gives a project any more goes
    back to root. True if any node changed hands."""
    before = held_nodes()
    subprocess.run(["udevadm", "control", "--reload"], check=True)
    # `add` runs every rule for the device again, the distribution's too:
    # the group, mode and label come back, but not the owner, which no rule
    # of the distribution's sets (found in testing), so it is given back
    # below. A device is triggered by each of its entry's properties: one
    # that more devices share only has their rules run again.
    for entry in CFG["projects"].values():
        for d in entry.get("devices") or []:
            for key, value in sorted((d.get("match") or {}).items()):
                subprocess.run(["udevadm", "trigger", "--action=add",
                                "--subsystem-match=" + (d.get("subsystem") or "tty"),
                                "--property-match=%s=%s" % (key, value)], check=False)
    if before:
        subprocess.run(["udevadm", "trigger", "--action=add"] + sorted(before), check=False)
    subprocess.run(["udevadm", "settle", "--timeout=60"], check=False)
    after = held_nodes()
    for node in sorted(set(before) - set(after)):
        with contextlib.suppress(OSError):
            os.chown(node, 0, -1)
            log("device %s (%s until now) is root's again" % (node, ", ".join(before[node])))
    doubles = sorted((node, links) for node, links in after.items() if len(links) > 1)
    if doubles:
        raise Failure("these devices are matched by more than one devices entry: %s. Give each "
                      "entry a match of its own (ID_SERIAL tells devices of one model apart)"
                      % "; ".join("%s: %s" % (node, ", ".join(links)) for node, links in doubles))
    return before != after


def cmd_devices_apply(rules_changed):
    changed, failed = False, []
    with locked():
        if rules_changed and subprocess.run(["systemctl", "is-active", "--quiet", "systemd-udevd.service"],
                                            check=False).returncode == 0:
            changed = apply_device_rules()
        for name in sorted(CFG["projects"]):
            if not CFG["projects"][name].get("devices") and load_device_record(name) is None:
                continue
            try:
                changed = give_devices(name) or changed
            except Failure as exc:
                log("ERROR: %s" % exc)
                failed.append(name)
        # Projects removed since: their records go.
        for f in os.listdir(DEVICES_RECORD_DIR) if os.path.isdir(DEVICES_RECORD_DIR) else []:
            if f.endswith(".json") and f[:-5] not in CFG["projects"]:
                os.unlink(os.path.join(DEVICES_RECORD_DIR, f))
    if changed:
        print("changed")
    if failed:
        raise Failure("the devices of %s were not given to them (above)" % ", ".join(failed))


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
    elif cmd == "exec" and len(args) >= 3:
        cmd_exec(args[0], args[1], args[2:])
    elif cmd == "check" and len(args) >= 5 and args[3] == "--":
        cmd_check(args[0], args[1], args[2], args[4:])
    elif cmd == "signal" and len(args) == 3:
        cmd_signal(*args)
    elif cmd == "restart" and len(args) == 2:
        cmd_restart(*args)
    elif cmd == "device-attached" and len(args) == 2:
        cmd_device_attached(*args)
    elif cmd == "device-detached" and len(args) == 2:
        cmd_device_detached(*args)
    elif cmd == "device-recheck" and len(args) == 2:
        cmd_device_recheck(*args)
    elif cmd == "devices-apply" and args in ([], ["--rules-changed"]):
        cmd_devices_apply(bool(args))
    else:
        raise SystemExit("usage: projectctl {start NAME|stop NAME|update [NAME...]|gc"
                         "|subid-ensure ACCOUNT|exec NAME SERVICE COMMAND..."
                         "|check NAME SERVICE FILE -- COMMAND...|signal NAME SERVICE SIG"
                         "|restart NAME SERVICE|device-attached NAME DEVICE"
                         "|device-detached NAME DEVICE|device-recheck NAME DEVICE"
                         "|devices-apply [--rules-changed]}")


if __name__ == "__main__":
    try:
        main(sys.argv)
    except Failure as exc:
        log("ERROR: %s" % exc)
        sys.exit(1)
