#!/usr/bin/env python3
"""Check that playbook.yml's full-run gates open on a full run, and only then.

Some tasks must run only when the whole play ran: the firewall prune
(post_tasks) deletes every [managed] UFW rule no role recorded in this run,
so after a --tags or --skip-tags run it would delete the rules of the roles
that did not run. Such a task's `when` reads ansible_run_tags and
ansible_skip_tags. A `when` that is always false fails silently: the task is
just "skipping", run after run. That happened once: ansible-core 2.21 made
ansible_run_tags a tuple, `ansible_run_tags == ['all']` was false on every
run, and no removed rule was ever deleted.

So this check takes, from every task in playbook.yml whose `when` reads
ansible_run_tags or ansible_skip_tags, the conditions that do, runs them in
a one-task play with the installed ansible-core under each way of starting a
run, and compares the result with what a full-run gate must do:

    (no tag options)       open
    --tags all             open
    --tags firewall        closed
    --skip-tags gui        closed

Run it after upgrading ansible-core (ci/requirements.txt): this is what
breaks when the tag variables change type. Needs ansible-core and PyYAML
(the lint job's install).

Fix a failure by rewriting the condition so it does not depend on the
variables' type: `ansible_run_tags | list == ['all']`,
`ansible_skip_tags | list | length == 0`.
"""

import os
import subprocess
import sys
import tempfile
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parent.parent
TAG_VARS = ("ansible_run_tags", "ansible_skip_tags")
CASES = [
    ([], True),
    (["--tags", "all"], True),
    (["--tags", "firewall"], False),
    (["--skip-tags", "gui"], False),
]
MARKER = "RUN-GATE-OPEN"


def tasks_in(items):
    """Every task in a list of tasks, blocks' tasks included."""
    for task in items or []:
        if not isinstance(task, dict):
            continue
        yield task
        for key in ("block", "rescue", "always"):
            yield from tasks_in(task.get(key))


def gates():
    """(task name, [conditions reading the tag variables]) per gated task."""
    plays = yaml.safe_load((ROOT / "playbook.yml").read_text())
    found = []
    for play in plays:
        for section in ("pre_tasks", "tasks", "post_tasks", "handlers"):
            for task in tasks_in(play.get(section)):
                when = task.get("when")
                if when is None:
                    continue
                conditions = when if isinstance(when, list) else [when]
                tagged = [c for c in conditions if isinstance(c, str) and any(v in c for v in TAG_VARS)]
                if tagged:
                    found.append((task.get("name", "(unnamed)"), tagged))
    return found


def gate_opens(conditions, options, workdir):
    play = [{
        "hosts": "localhost",
        "gather_facts": False,
        "tasks": [{
            "name": "Gate",
            "ansible.builtin.debug": {"msg": MARKER},
            "when": conditions,
            "tags": ["always"],
        }],
    }]
    path = Path(workdir) / "gate.yml"
    path.write_text(yaml.safe_dump(play))
    # Run outside the repository, so its ansible.cfg (become prompt,
    # inventory, callbacks) is not read.
    env = dict(os.environ, ANSIBLE_BECOME_ASK_PASS="False", ANSIBLE_NOCOLOR="1")
    result = subprocess.run(
        ["ansible-playbook", "-i", "localhost,", "-c", "local", str(path), *options],
        cwd=workdir, env=env, capture_output=True, text=True, check=False,
    )
    if result.returncode != 0:
        sys.exit(f"ERROR: ansible-playbook failed ({' '.join(options) or 'no options'}):\n"
                 f"{result.stdout}{result.stderr}")
    return MARKER in result.stdout


def main():
    found = gates()
    if not found:
        sys.exit("ERROR: no task in playbook.yml reads ansible_run_tags or ansible_skip_tags in its "
                 "`when`; the firewall prune's full-run gate should. Update this check if it moved.")
    problems = []
    with tempfile.TemporaryDirectory() as workdir:
        for name, conditions in found:
            for options, expected in CASES:
                opened = gate_opens(conditions, options, workdir)
                if opened != expected:
                    problems.append(
                        f"  {name!r} {'opens' if opened else 'stays closed'} with "
                        f"{' '.join(options) or 'no tag options'}; a full-run gate must "
                        f"{'open' if expected else 'stay closed'}.\n"
                        f"    conditions: {conditions}")
    if problems:
        print(f"FAIL: {len(problems)} full-run gate problem(s) in playbook.yml:")
        print("\n".join(problems))
        print("Compare the tag variables as lists (`ansible_run_tags | list == ['all']`): "
              "their type changes between ansible-core releases.")
        return 1
    print(f"OK: {len(found)} full-run gate(s) open on a full run and only then")
    return 0


if __name__ == "__main__":
    sys.exit(main())
