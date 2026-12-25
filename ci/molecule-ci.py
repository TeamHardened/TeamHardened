#!/usr/bin/env python3
"""Choose the Molecule scenarios a change needs, and check a runner first.

Used by every CI system's Molecule job (ci/README.md, "Where Molecule
runs"), and by hand:

  python3 ci/molecule-ci.py select all
  python3 ci/molecule-ci.py select "ssh firewall"
  python3 ci/molecule-ci.py select changed               # see "changed" below
  python3 ci/molecule-ci.py select changed --base <commit>
  python3 ci/molecule-ci.py select <spec> --contains ssh  # exit 0 if selected, 1 if not
  python3 ci/molecule-ci.py preflight ssh                 # before `molecule test -s ssh`
  python3 ci/molecule-ci.py diagnose ssh                  # after it failed, containers still up

`select` prints a JSON list of scenario names (what an Actions matrix
reads) and, on stderr, why each was chosen.

WHY ONLY THE CHANGED SCENARIOS:
  All 26 scenarios take about ten hours of runner time and pull about 25 GB
  of images and packages. A change to one role needs only the scenarios
  that run that role. "changed" maps each changed file to them:

  - roles/<role>/...      the scenarios that run <role>, directly or through
                          another role (meta dependencies, include_role)
  - roles/common/...      every scenario (every role depends on it)
  - molecule/<s>/...      <s>, and the scenarios that reuse its files
  - samples/<x>           the scenarios that deploy that sample (a new pin
                          of its submodule: the gitlink is the one path)
  - a file a role reads (ci/image-digests.lock) -> that role's scenarios
  - playbook.yml, tasks/, templates/ -> every scenario (the playbook's
    pre_tasks), as do ansible.cfg, requirements.yml, ci/requirements.txt
    and ci/molecule-run.sh , which every scenario runs on
  - documentation (*.md, *.svg, docs/), other CI checks, packer/, the
    helper scripts and playbooks no scenario runs -> nothing
  - anything else -> every scenario, so an unknown file is tested rather
    than skipped

  Which commits "changed" compares:
  - --base <commit> (a push's previous head) when given and present;
    a missing or all-zero one (a new branch, a force push) selects all
  - otherwise, on a branch other than the default one: the commits since
    it left the default branch (a branch to be merged)
  - otherwise (the default branch, as a scheduled run sees it): the
    commits of the last 24 hours

`preflight` stops a job before it starts containers when Docker is not
usable, or when containers with the scenario's names already exist: on a
runner that is also a workstation, they are someone's own Molecule run,
which `molecule test` would take over and destroy. The exception: containers
claimed by a CI job whose process is gone are its leftovers, and are removed.

`diagnose` (ci/molecule-run.sh, after a failed test) prints what Molecule's
own output leaves out: Ansible reports only that a service failed to start,
not why. For each of the scenario's containers still running: the units
that failed (still failed, or restarted since) with their status and
journal, each project account's user units that failed (rootless Podman and
Docker run there) likewise, and the journal's last lines. Then the runner's user-namespace settings and,
on GitHub's own runners only, the AppArmor refusals its kernel logged (the
containers share that kernel): a runner of your own may be someone's
workstation, and a public repository's logs are public.

`watch` (started by ci/molecule-run.sh) cleans up after a job the runner
killed outright, as forgejo-runner does to a cancelled job: the job's bash
traps cannot catch SIGKILL, and the ansible-playbook Molecule started runs
in a session of its own, so it would go on configuring the containers.

Standard library only: it runs before the Python tools are installed.
"""

import argparse
import json
import os
import re
import shutil
import subprocess
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent

# Files no scenario runs: documentation, the other CI checks, Packer, the
# helper scripts and the playbooks Molecule never calls.
NONE_PATTERNS = [
    r".*\.md$",
    r".*\.svg$",
    r"docs/",
    r"LICENSE$",
    r"\.gitignore$",
    r"\.ansible-lint$",
    r"\.yamllint(\.yml)?$",
    r"\.gitleaks\.toml$",
    r"\.gitleaksignore$",
    r"renovate\.json5$",
    r"\.github/",
    r"\.forgejo/",
    r"\.gitea/",
    r"\.gitlab-ci\.yml$",
    r"bitbucket-pipelines\.yml$",
    r"\.claude/",
    r"packer/",
    r"ci/(?!requirements\.txt$|molecule-run\.sh$|image-digests\.lock$)",
    r"scripts/",
    r"sbom/",
    r"tests/kernel/",
    r"launch\.yml$",
    r"change-ssh-port\.yml$",
    r"emergency-patch\.yml$",
]

# Files every scenario runs.
ALL_PATTERNS = [
    r"roles/common/",
    r"playbook\.yml$",
    r"tasks/",
    r"templates/",
    r"ansible\.cfg$",
    r"requirements\.yml$",
    r"ci/requirements\.txt$",
    r"ci/molecule-run\.sh$",
]

ROLE_WORD = r"([a-z][a-z0-9_]*)"


def git(*args, check=True):
    return subprocess.run(
        ["git", *args], cwd=ROOT, check=check, text=True,
        stdout=subprocess.PIPE, stderr=subprocess.PIPE,
    )


def strip_comments(text):
    """Drop YAML/shell comments, so a role named in prose does not count."""
    out = []
    for line in text.splitlines():
        if line.lstrip().startswith("#"):
            continue
        out.append(re.sub(r"\s+#.*$", "", line))
    return "\n".join(out)


def read_tree(path):
    texts = []
    for f in sorted(path.rglob("*")):
        if f.is_file() and f.suffix in {".yml", ".yaml", ".j2", ".py", ".sh", ".cfg", ".ini", ".toml", ".json"}:
            try:
                texts.append(strip_comments(f.read_text(encoding="utf-8")))
            except UnicodeDecodeError:
                continue
    return "\n".join(texts)


def named_roles(text, roles):
    """Role names used by a playbook or task file: role:, name: under
    include_role/import_role, or an entry of a roles: list."""
    found = set(re.findall(r"(?:role|name):\s*[\"']?" + ROLE_WORD + r"[\"']?\s*$", text, re.M))
    found |= set(re.findall(r"^\s*-\s+[\"']?" + ROLE_WORD + r"[\"']?\s*$", text, re.M))
    return found & roles


class Repo:
    def __init__(self):
        self.roles = {p.name for p in (ROOT / "roles").iterdir() if p.is_dir()}
        self.scenarios = sorted(
            p.parent.name for p in (ROOT / "molecule").glob("*/molecule.yml"))
        # Roles each role brings in (meta dependencies, include_role/import_role).
        self.role_uses = {}
        # Files outside roles/ that a role reads through role_path.
        self.role_reads = {}
        for r in self.roles:
            text = ""
            for sub in ("meta", "tasks", "handlers"):
                if (ROOT / "roles" / r / sub).is_dir():
                    text += read_tree(ROOT / "roles" / r / sub) + "\n"
            self.role_uses[r] = named_roles(text, self.roles) - {r}
            reads = set()
            for f in (ROOT / "roles" / r).rglob("*.yml"):
                reads |= set(re.findall(r"role_path[^\n]*?/\.\./\.\./([A-Za-z0-9_][A-Za-z0-9_./-]*)",
                                        f.read_text(encoding="utf-8")))
            self.role_reads[r] = reads
        playbook_roles = named_roles(strip_comments((ROOT / "playbook.yml").read_text(encoding="utf-8")),
                                     self.roles)
        # What each scenario runs and reads.
        self.scenario_roles = {}
        self.scenario_refs = {}
        for s in self.scenarios:
            # Not Molecule's own settings: its driver is also "docker".
            text = re.sub(r"^driver:\n(?:[ \t]+.*\n|\n)*", "", read_tree(ROOT / "molecule" / s), flags=re.M)
            used = named_roles(text, self.roles)
            # A role's files used directly (../../roles/base/vars/...).
            used |= set(re.findall(r"roles/" + ROLE_WORD + r"/", text)) & self.roles
            # A scenario that runs playbook.yml itself (first_site) runs
            # every role the playbook names.
            if re.search(r"^\s*-\s+[\"']?playbook\.yml[\"']?\s*$|import_playbook:.*playbook\.yml"
                         r"|ansible-playbook[^\n]*playbook\.yml", text, re.M):
                used |= playbook_roles
            self.scenario_roles[s] = self.closure(used)
            refs = {f"molecule/{t}/" for t in self.scenarios
                    if t != s and re.search(rf"(?:molecule/|\.\./){re.escape(t)}/", text)}
            refs |= {m.rstrip("/") + "/" for m in re.findall(r"samples/[A-Za-z0-9_-]+", text)}
            self.scenario_refs[s] = refs

    def closure(self, roles):
        seen, todo = set(), list(roles)
        while todo:
            r = todo.pop()
            if r in seen:
                continue
            seen.add(r)
            todo.extend(self.role_uses.get(r, ()))
        return seen

    def for_path(self, path):
        """(scenarios, reason) for one changed file."""
        if re.match(r".*\.(md|svg)$|docs/", path):
            return set(), "documentation"
        if any(re.match(p, path) for p in ALL_PATTERNS):
            return set(self.scenarios), "every scenario runs it"
        m = re.match(r"roles/([^/]+)/", path)
        if m:
            r = m.group(1)
            if r not in self.roles:
                return set(self.scenarios), f"role {r} no longer exists"
            hit = {s for s in self.scenarios if r in self.scenario_roles[s]}
            return hit, f"role {r}"
        m = re.match(r"molecule/([^/]+)/", path)
        if m and not re.match(r".*\.md$", path):
            t = m.group(1)
            if t not in self.scenarios:
                return set(self.scenarios), f"molecule/{t} is not a scenario"
            hit = {t} | {s for s in self.scenarios if f"molecule/{t}/" in self.scenario_refs[s]}
            return hit, f"scenario {t}"
        readers = {r for r, reads in self.role_reads.items() if path in reads}
        if readers:
            hit = {s for s in self.scenarios if self.scenario_roles[s] & readers}
            # A sample's file a role reads too (the Grafana sample's
            # dashboard): the sample's own scenarios as well.
            m = re.match(r"samples/([^/]+)(?:/|$)", path)
            if m:
                hit |= {s for s in self.scenarios if f"samples/{m.group(1)}/" in self.scenario_refs[s]}
            return hit, "read by role " + ", ".join(sorted(readers))
        if any(re.match(p, path) for p in NONE_PATTERNS):
            return set(), "no scenario runs it"
        m = re.match(r"samples/([^/]+)(?:/|$)", path)
        if m:
            hit = {s for s in self.scenarios if f"samples/{m.group(1)}/" in self.scenario_refs[s]}
            return hit, f"sample {m.group(1)}"
        return set(self.scenarios), "not classified, so every scenario"


def default_branch():
    name = os.environ.get("MOLECULE_DEFAULT_BRANCH")
    if name:
        return name
    r = git("symbolic-ref", "--short", "refs/remotes/origin/HEAD", check=False)
    if r.returncode == 0 and r.stdout.strip():
        return r.stdout.strip().split("/", 1)[1]
    for name in ("main", "master"):
        if git("rev-parse", "--verify", "-q", f"refs/remotes/origin/{name}", check=False).returncode == 0:
            return name
    return "main"


def changed_files(base):
    """(files, description), or (None, why) when every scenario must run."""
    if base and set(base) != {"0"}:
        if git("cat-file", "-e", f"{base}^{{commit}}", check=False).returncode != 0:
            return None, f"commit {base} is not in this clone (a force push, or a shallow clone)"
        rng = (base, "HEAD")
        what = f"{base[:12]}..HEAD"
    elif base:
        return None, "a new branch: there is no previous commit to compare with"
    else:
        branch = default_branch()
        head = git("rev-parse", "HEAD").stdout.strip()
        if git("rev-parse", "--verify", "-q", f"refs/remotes/origin/{branch}", check=False).returncode:
            # GitLab and Bitbucket clone only the branch being tested.
            git("fetch", "--quiet", "origin", f"+refs/heads/{branch}:refs/remotes/origin/{branch}",
                check=False)
        mb = git("merge-base", "HEAD", f"refs/remotes/origin/{branch}", check=False)
        if mb.returncode == 0 and mb.stdout.strip() and mb.stdout.strip() != head:
            rng = (mb.stdout.strip(), "HEAD")
            what = f"the commits since this branch left {branch}"
        else:
            day = git("rev-list", "-1", "--before=24 hours ago", "HEAD").stdout.strip()
            if not day:
                return None, "no commit older than 24 hours to compare with"
            rng = (day, "HEAD")
            what = "the commits of the last 24 hours"
    out = git("diff", "--name-only", *rng).stdout.split()
    return out, what


def select(spec, base, log):
    repo = Repo()
    words = spec.replace(",", " ").split()
    if not words:
        sys.exit("No scenarios named: give 'all', 'changed', or scenario names "
                 "(molecule/README.md lists them).")
    if words == ["all"]:
        log("All scenarios.")
        return repo.scenarios
    if words == ["changed"]:
        files, what = changed_files(base)
        if files is None:
            log(f"All scenarios: {what}.")
            return repo.scenarios
        log(f"Scenarios for {what} ({len(files)} files changed):")
        chosen = set()
        for f in files:
            hit, why = repo.for_path(f)
            chosen |= hit
            log(f"  {f}: {why} -> {', '.join(sorted(hit)) or 'none'}")
        return [s for s in repo.scenarios if s in chosen]
    unknown = [w for w in words if w not in repo.scenarios]
    if unknown:
        sys.exit(f"Not a Molecule scenario: {', '.join(unknown)}. "
                 f"The scenarios are: {' '.join(repo.scenarios)}")
    log("The scenarios named.")
    return [s for s in repo.scenarios if s in words]


def pid_alive(pid):
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except PermissionError:
        return True
    return True


def owner_path(scenario):
    """Where ci/molecule-run.sh records the job running a scenario here:
    "<its process id> <its work directory>"."""
    return (Path(os.environ.get("XDG_CACHE_HOME") or Path.home() / ".cache")
            / "molecule-ci" / f"{scenario}.owner")


def read_owner(scenario):
    try:
        pid, work = owner_path(scenario).read_text().split()[:2]
        return int(pid), work
    except (OSError, ValueError):
        return None, None


def scenario_resources(root, scenario):
    """The container names (platforms) and the Docker networks
    (docker_networks) of a scenario's molecule.yml."""
    text = (root / "molecule" / scenario / "molecule.yml").read_text(encoding="utf-8")
    platforms = text.split("\nplatforms:", 1)[1] if "\nplatforms:" in text else ""
    platforms = re.split(r"\n[a-z_]+:", platforms, maxsplit=1)[0]
    names = re.findall(r"^  - name:\s*[\"']?([A-Za-z0-9_.-]+)", platforms, re.M)
    networks = set()
    for block in re.findall(r"^    docker_networks:\n((?:      .*\n)+)", platforms, re.M):
        networks |= set(re.findall(r"^      - name:\s*[\"']?([A-Za-z0-9_.-]+)", block, re.M))
    return names, sorted(networks)


def reap(work):
    """End every process still running from a job's work directory: its
    Molecule and the ansible-playbook it started, which runs in a session of
    its own and so outlives a job whose process group was killed. Matched by
    that directory's unique random name in the command line, nothing wider."""
    import signal
    mine = {os.getpid(), os.getppid()}
    def matching():
        found = []
        for p in Path("/proc").iterdir():
            if not p.name.isdigit() or int(p.name) in mine:
                continue
            try:
                if work.encode() in (p / "cmdline").read_bytes():
                    found.append(int(p.name))
            except OSError:
                continue
        return found
    for sig in (signal.SIGTERM, signal.SIGKILL):
        pids = matching()
        if not pids:
            return
        print(f"Ending {len(pids)} process(es) of the stopped job: {' '.join(map(str, pids))}")
        for pid in pids:
            try:
                os.kill(pid, sig)
            except OSError:
                pass
        time.sleep(5)


def remove_leftovers(names, networks):
    """docker rm the scenario's containers (with their anonymous volumes)
    and its networks; ones that are not there are skipped."""
    ps = subprocess.run(["docker", "ps", "-a", "--format", "{{.Names}}"],
                        text=True, stdout=subprocess.PIPE, check=True)
    there = sorted(set(names) & set(ps.stdout.split()))
    if there:
        print(f"Removing the containers {', '.join(there)}")
        subprocess.run(["docker", "rm", "--force", "--volumes", *there], check=False,
                       stdout=subprocess.DEVNULL)
    for net in networks:
        subprocess.run(["docker", "network", "rm", net], check=False,
                       stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)


def watch(parent, work, scenario):
    """Started by ci/molecule-run.sh in a session of its own. When that
    script's process is gone without having cleaned up (its work directory
    is still there), the runner killed it outright (forgejo-runner does
    this to a cancelled job): end what it left running, remove the
    scenario's containers and networks, then its work directory."""
    try:
        os.setsid()
    except OSError:
        pass
    names, networks = scenario_resources(ROOT, scenario)
    while pid_alive(parent):
        time.sleep(3)
    if not os.path.isdir(work):
        return  # the script cleaned up after itself
    print(f"The job running '{scenario}' (process {parent}) was stopped before it "
          f"cleaned up.")
    reap(work)
    remove_leftovers(names, networks)
    pid, _ = read_owner(scenario)
    if pid == parent:
        owner_path(scenario).unlink(missing_ok=True)
    shutil.rmtree(work, ignore_errors=True)


def preflight(scenario):
    if shutil.which("docker") is None and os.environ.get("DOCKER_HOST"):
        # A hosted job's own Docker-in-Docker service (GitLab): Molecule
        # talks to it through DOCKER_HOST, and nothing else uses it.
        print(f"No docker command; Molecule uses DOCKER_HOST={os.environ['DOCKER_HOST']}.")
        return
    if shutil.which("docker") is None:
        sys.exit("No docker command on this runner. Molecule starts its test "
                 "machines as Docker containers: run it on a runner with Docker "
                 "(ci/README.md, \"Where Molecule runs\").")
    info = subprocess.run(["docker", "info", "--format", "{{.ServerVersion}}"],
                          text=True, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
    if info.returncode != 0:
        sys.exit("Docker is not reachable from this runner:\n" + info.stderr.strip())
    names, networks = scenario_resources(ROOT, scenario)
    ps = subprocess.run(["docker", "ps", "-a", "--format", "{{.Names}}"],
                        text=True, stdout=subprocess.PIPE, check=True)
    busy = sorted(set(names) & set(ps.stdout.split()))
    # The CI job that last claimed this scenario here (ci/molecule-run.sh).
    owner, work = read_owner(scenario)
    if owner is not None and pid_alive(owner):
        sys.exit(f"A CI job (process {owner}) is running '{scenario}' on this machine; "
                 f"this job would take over its containers. Wait for it to finish.")
    if owner is not None:
        # Its job is gone without cleaning up, and its watcher too (the
        # machine restarted, say): what is left is its, not anyone's run.
        if work and os.path.isdir(work):
            reap(work)
            shutil.rmtree(work, ignore_errors=True)
        if busy:
            print(f"Left by a CI job (process {owner}) that was stopped before it "
                  f"could clean up:")
            remove_leftovers(names, networks)
            busy = []
        owner_path(scenario).unlink(missing_ok=True)
    if busy:
        sys.exit(
            f"Containers named {', '.join(busy)} already exist on this Docker daemon. "
            f"Another Molecule run of '{scenario}' is using them (a CI job, or someone's "
            f"own test on this machine); `molecule test` would take them over and "
            f"destroy them. Wait for it to finish, or remove them if they are left over "
            f"(molecule destroy -s {scenario}).")
    print(f"Docker {info.stdout.strip()} is reachable; no container of '{scenario}' exists yet.")


class LogGroup:
    """A collapsed section of the job log where the CI system has one
    (::group:: on GitHub, Forgejo and Gitea; section_start on GitLab), a
    plain heading elsewhere."""
    count = 0

    def __init__(self, title):
        self.title = title
        LogGroup.count += 1
        self.name = f"diagnose_{LogGroup.count}"

    def __enter__(self):
        if os.environ.get("GITHUB_ACTIONS"):
            print(f"::group::{self.title}", flush=True)
        elif os.environ.get("GITLAB_CI"):
            print(f"\x1b[0Ksection_start:{int(time.time())}:{self.name}[collapsed=true]"
                  f"\r\x1b[0K{self.title}", flush=True)
        else:
            print(f"===== {self.title}", flush=True)

    def __exit__(self, *exc):
        if os.environ.get("GITHUB_ACTIONS"):
            print("::endgroup::", flush=True)
        elif os.environ.get("GITLAB_CI"):
            print(f"\x1b[0Ksection_end:{int(time.time())}:{self.name}\r\x1b[0K", flush=True)


def run_text(argv, timeout=60):
    """A command's output (stdout and stderr together), never an exception:
    a diagnosis must go on when one of its commands fails."""
    try:
        r = subprocess.run(argv, text=True, stdout=subprocess.PIPE,
                           stderr=subprocess.STDOUT, timeout=timeout)
        return r.stdout
    except (OSError, subprocess.TimeoutExpired) as e:
        return f"({' '.join(argv[:4])}...: {e})\n"


# Ansible logs every module it runs, with its arguments, to the target's
# journal: thousands of lines that say nothing Molecule's own output did not.
ANSIBLE_LINE = re.compile(r"\sansible-[\w.]+\[\d+\]: ")

# What the container's own processes logged. A privileged container's
# journal also reads the kernel log, which is the RUNNER's: the kernel's
# messages and whatever other containers on that machine wrote to it. On a
# runner of your own, someone's workstation, that would go into the job
# log, so the whole-journal tail reads only these transports. The kernel's
# AppArmor refusals have a section of their own, on GitHub's own runners
# only (diagnose).
OWN_TRANSPORTS = ("_TRANSPORT=journal", "_TRANSPORT=stdout", "_TRANSPORT=syslog",
                  "_TRANSPORT=driver")


UNIT_NAME = re.compile(r"^[\w@:.\\-]+\.(service|socket|mount|timer|path|target|scope|swap)$")


def first_words(listing):
    """The unit names of a `systemctl --plain --no-legend` listing: each
    line's first word, when it is one."""
    return [line.split()[0] for line in listing.splitlines()
            if line.strip() and UNIT_NAME.match(line.split()[0])]


def journal_tail(container, *match, lines=150):
    out = run_text(["docker", "exec", container, "journalctl", "-b", "--no-pager",
                    "-o", "short-monotonic", "-n", str(lines * 4), *match])
    kept, in_ansible = [], False
    for line in out.splitlines():
        if ANSIBLE_LINE.search(line):
            in_ansible = True  # and its continuation lines, indented
        elif not (in_ansible and line.startswith(" ")):
            in_ansible = False
            kept.append(line)
    return "\n".join(kept[-lines:])


# systemd's "<unit>: Failed with result ..." (SD_MESSAGE_UNIT_FAILURE_RESULT
# in sd-messages.h), logged by the system manager with UNIT= and by each
# account's user manager with USER_UNIT=: every unit that failed during the
# run, a unit restarted since (and so no longer "failed") included.
FAILURE_RESULT = "MESSAGE_ID=d9b373ed55a64feb8242e02dbe79a49c"


def failed_during_run(container):
    """The system units and the (UID, user unit) pairs that failed at any
    time since the container started, in order of first failure."""
    out = run_text(["docker", "exec", container, "journalctl", "-b", "--no-pager",
                    "-o", "json", FAILURE_RESULT])
    system, user = [], []
    for line in out.splitlines():
        try:
            entry = json.loads(line)
        except ValueError:
            continue
        if entry.get("USER_UNIT") and entry.get("_UID"):
            pair = (entry["_UID"], entry["USER_UNIT"])
            if pair not in user:
                user.append(pair)
        elif entry.get("UNIT") and entry["UNIT"] not in system:
            system.append(entry["UNIT"])
    return system, user


def diagnose_container(c):
    def sh(*argv, user=None):
        pre = ["docker", "exec"]
        if user is not None:
            pre += ["-u", str(user), "-e", f"XDG_RUNTIME_DIR=/run/user/{user}"]
        return run_text(pre + [c, *argv])

    failed_now = first_words(sh("systemctl", "--failed", "--plain", "--no-legend", "--no-pager"))
    failed_system, failed_user = failed_during_run(c)
    system = failed_now + [u for u in failed_system if u not in failed_now]
    with LogGroup(f"{c}: units that failed ({len(failed_now)} still failed, "
                  f"{len(system) - len(failed_now)} restarted since)"):
        for u in system:
            print(sh("systemctl", "status", "--no-pager", "-l", "-n", "0", u))
            print(journal_tail(c, "-u", u, lines=100))
            print()

    # Each account's user units (rootless Podman and Docker run there): the
    # ones failed now, which only its own user manager can list, and the
    # ones that failed during the run.
    managers = sh("systemctl", "list-units", "user@*.service", "--state=running",
                  "--plain", "--no-legend", "--no-pager")
    by_uid = {}
    for uid in re.findall(r"^user@(\d+)\.service", managers, re.M):
        if uid != "0":
            listing = sh("systemctl", "--user", "--failed", "--plain", "--no-legend",
                         "--no-pager", user=uid)
            by_uid[uid] = first_words(listing)
    for uid, unit in failed_user:
        if uid != "0":
            units = by_uid.setdefault(uid, [])
            if unit not in units:
                units.append(unit)
    for uid, units in by_uid.items():
        if not units:
            continue
        name = sh("id", "-nu", uid).strip() or uid
        with LogGroup(f"{c}: {name}'s user units that failed ({len(units)})"):
            print(sh("systemctl", "--user", "status", "--no-pager", "-l", "-n", "0", *units,
                     user=uid))
            for u in units:
                # What the unit's processes wrote, and what the account's
                # user manager said about it.
                print(f"--- {u} (UID {uid}), its journal")
                print(journal_tail(c, f"_UID={uid}", f"_SYSTEMD_USER_UNIT={u}", "+",
                                   f"_UID={uid}", f"USER_UNIT={u}", lines=100))
                print()

    with LogGroup(f"{c}: the journal's last lines"):
        print(journal_tail(c, *OWN_TRANSPORTS, lines=150))


def diagnose(scenario):
    names, _ = scenario_resources(ROOT, scenario)
    running = []
    for c in names:
        state = run_text(["docker", "inspect", "-f", "{{.State.Running}}", c]).strip()
        if state == "true":
            running.append(c)
    print(f"Diagnosing the failed '{scenario}': containers still running: "
          f"{', '.join(running) or 'none'}", flush=True)
    for c in running:
        diagnose_container(c)

    with LogGroup("The runner's kernel (the containers share it)"):
        print(run_text(["uname", "-r"]).strip())
        # The pipe limits: a user over fs.pipe-user-pages-soft gets one-page
        # pipes, which some container runtimes cannot pass a seccomp filter
        # through. Containers without a user namespace of their own share
        # the runner's UIDs, so test hosts' project accounts add up.
        for key in ("kernel.apparmor_restrict_unprivileged_userns",
                    "kernel.unprivileged_userns_clone", "user.max_user_namespaces",
                    "fs.pipe-user-pages-soft", "fs.pipe-user-pages-hard",
                    "fs.pipe-max-size"):
            path = Path("/proc/sys") / key.replace(".", "/")
            try:
                print(f"{key} = {path.read_text().strip()}")
            except OSError:
                print(f"{key}: not in this kernel")
        if os.environ.get("RUNNER_ENVIRONMENT") == "github-hosted":
            log = run_text(["sudo", "-n", "dmesg"])
            refused = [line for line in log.splitlines() if 'apparmor="DENIED"' in line]
            print(f"AppArmor refusals in the kernel log: {len(refused)}, the last ones:")
            print("\n".join(refused[-60:]) or "(none)")
        else:
            print("The kernel log is shown on GitHub's own runners only: a runner of "
                  "your own may be someone's workstation, and a public repository's "
                  "logs are public.")


def main():
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    sub = ap.add_subparsers(dest="cmd", required=True)
    s = sub.add_parser("select", help="print the scenarios to run, as a JSON list")
    s.add_argument("spec", help="'all', 'changed', or scenario names separated by spaces or commas")
    s.add_argument("--base", default="", help="with 'changed': the commit to compare HEAD with")
    s.add_argument("--contains", metavar="SCENARIO",
                   help="print nothing; exit 0 if SCENARIO is selected, 1 if not")
    p = sub.add_parser("preflight", help="check Docker and the scenario's container names")
    p.add_argument("scenario")
    d = sub.add_parser("diagnose", help="(ci/molecule-run.sh) after a failed test: why units failed")
    d.add_argument("scenario")
    w = sub.add_parser("watch", help="(ci/molecule-run.sh) clean up after a killed job")
    w.add_argument("parent", type=int)
    w.add_argument("work")
    w.add_argument("scenario")
    a = ap.parse_args()
    os.chdir(ROOT)
    if a.cmd == "select":
        chosen = select(a.spec, a.base, lambda m: print(m, file=sys.stderr))
        if a.contains:
            sys.exit(0 if a.contains in chosen else 1)
        print(json.dumps(chosen))
    elif a.cmd == "watch":
        watch(a.parent, a.work, a.scenario)
    elif a.cmd == "diagnose":
        diagnose(a.scenario)
    else:
        preflight(a.scenario)


if __name__ == "__main__":
    main()
