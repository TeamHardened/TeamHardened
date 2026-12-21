#!/usr/bin/env python3
"""A --check --diff run of playbook.yml on provisioned hosts must pass, and
must reach the checks it is run for.

An admin previews a run with --check --diff before a full one (the
CHANGELOG asks for it before the first firewall prune). Ansible's command
and shell modules are skipped in check mode, so a read-only command whose
answer a later assert reads gives that assert nothing, and the preview
fails on every host though every real run passes (field report 21: the
base role's module loader check named every refused module). A container
cannot show this for the base role's kernel measures, so this test runs
the preview on the same throwaway VMs as the other tests here, after
playbook.yml provisioned them.

It runs, from the repository root:

    ansible-playbook playbook.yml --check --diff <your arguments>

shows the run as it goes, then fails when:
  - the run failed, or a host failed or was unreachable;
  - "Stop if one would still load" (roles/base/tasks/modprobe.yml) did not
    run on a host: on a provisioned host the blocklist is already written,
    so the check must answer, not wait for a real run;
  - the firewall prune (playbook.yml post_tasks) was skipped on a host:
    its preview of the rules a full run deletes is what the check run is
    for (field report 20: the gate stayed shut on ansible-core 2.21).
It also lists, per host, the tasks that say they would change something:
on a host the playbook just provisioned, each is a task whose check mode
predicts a change the real run does not make (or a real change waiting).

Usage (after scripts/ansible-connect.py, as for a real run):
    tests/kernel/check-run.py -i <inventory> -l <test host> --ask-vault-pass
"""

import re
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent.parent

MODULE_CHECK = "base : Stop if one would still load"
MODULE_WAITS = "base : Say the loader check waits for a real run"
PRUNE = "Delete playbook-created firewall rules that are no longer configured"

TASK_RE = re.compile(r"^TASK \[(.+)\]")
# "ok: [web1]", "changed: [web1] => (item=x)", "fatal: [web1]: FAILED!",
# "skipping: [web1]"; "included: <file> for web1, web2".
RESULT_RE = re.compile(r"^(ok|changed|skipping|fatal|failed): \[([^\]\s]+)\]")
# A loop's include ends with " => (item=...)", whose label may run on.
INCLUDED_RE = re.compile(r"^included: \S+ for (.+?)(?: => \(item=.*)?$")
RECAP_RE = re.compile(r"^(\S+)\s+: ok=\d+\s+changed=(\d+)\s+unreachable=(\d+)\s+failed=(\d+)")
# The default callback colours its lines when told to (ANSIBLE_FORCE_COLOR).
ANSI_RE = re.compile(r"\x1b\[[0-9;]*m")


def parse(lines):
    """Return {task: {host: set(statuses)}} and the recap {host: (changed, unreachable, failed)}."""
    tasks, recap, task, in_recap = {}, {}, None, False
    for raw in lines:
        line = ANSI_RE.sub("", raw).rstrip()
        if line.startswith("PLAY RECAP"):
            in_recap = True
            continue
        if in_recap:
            m = RECAP_RE.match(line)
            if m:
                recap[m[1]] = tuple(int(x) for x in m.groups()[1:])
            continue
        m = TASK_RE.match(line)
        if m:
            task = m[1]
            tasks.setdefault(task, {})
            continue
        if task is None:
            continue
        m = RESULT_RE.match(line)
        if m:
            status = "failed" if m[1] == "fatal" else m[1]
            tasks[task].setdefault(m[2], set()).add(status)
            continue
        m = INCLUDED_RE.match(line)
        if m:
            for host in (h.strip() for h in m[1].split(",")):
                tasks[task].setdefault(host, set()).add("included")
    return tasks, recap


def problems(tasks, recap, rc):
    found = []
    if rc != 0:
        found.append(f"ansible-playbook exited with {rc}")
    if not recap:
        found.append("no PLAY RECAP: the run stopped before any host finished")
    for host, (_, unreachable, failed) in sorted(recap.items()):
        if unreachable or failed:
            found.append(f"{host}: {failed} failed, {unreachable} unreachable")
    # Only hosts the play ran on (the recap): localhost plays have no base role.
    base_hosts = {h for t, hs in tasks.items() if t.startswith("base : ") for h in hs}
    for host in sorted(base_hosts):
        ran = tasks.get(MODULE_CHECK, {}).get(host, set())
        if "ok" in ran or "failed" in ran:
            continue
        if "ok" in tasks.get(MODULE_WAITS, {}).get(host, set()):
            found.append(
                f"{host}: the module check waited for a real run, as on a first run:"
                " run playbook.yml for real first, then this test")
        else:
            found.append(f"{host}: '{MODULE_CHECK}' did not run (statuses: {sorted(ran) or 'none'})")
    # A host that failed stopped there: the prune never came, and saying so adds nothing.
    for host in sorted(h for h in recap if h in base_hosts and not any(recap[h][1:])):
        ran = tasks.get(PRUNE, {}).get(host, set())
        if "included" not in ran:
            found.append(
                f"{host}: the firewall prune did not run (statuses: {sorted(ran) or 'none'});"
                " with --tags, --skip-tags or firewall_prune_enabled: false it never does")
    return found


def would_change(tasks):
    by_host = {}
    for task, hosts in tasks.items():
        for host, statuses in hosts.items():
            if "changed" in statuses:
                by_host.setdefault(host, []).append(task)
    return by_host


def main():
    args = sys.argv[1:]
    if "-i" not in args and not any(a.startswith(("-i", "--inventory")) for a in args):
        sys.exit("Usage" + __doc__.split("Usage", 1)[1].rstrip())
    if any(a in ("-t", "--tags", "--skip-tags") or a.startswith(("--tags=", "--skip-tags="))
           for a in args):
        sys.exit("No --tags or --skip-tags: the firewall prune runs only on a full run.")
    cmd = ["ansible-playbook", "playbook.yml", "--check", "--diff", *args]
    print("Running:", " ".join(cmd), flush=True)
    lines = []
    with subprocess.Popen(cmd, cwd=ROOT, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                          text=True, bufsize=1) as proc:
        for line in proc.stdout:
            sys.stdout.write(line)
            lines.append(line)
    tasks, recap = parse(lines)

    print("\n==== check-run.py ====")
    for host, names in sorted(would_change(tasks).items()):
        print(f"{host}: {len(names)} task(s) say they would change something:")
        for name in names:
            print(f"  - {name}")
    found = problems(tasks, recap, proc.returncode)
    if found:
        print("FAILED:")
        for p in found:
            print(f"  - {p}")
        return 1
    print(f"OK: the check run passed on {', '.join(sorted(recap))}, "
          "and reached the module check and the firewall prune.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
