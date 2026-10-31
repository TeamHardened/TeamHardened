#!/usr/bin/env python3
# =============================================================================
# check-profiles.py — the example deployments stay true as the playbook changes
#
# WHY THIS EXISTS:
#   inventories/example/ and the profiles in inventories/profiles/ are what a
#   new admin copies. A setting renamed or retired in a role leaves them
#   naming something that no longer exists: Ansible accepts any variable
#   name, so the copied deployment would run, silently without that choice.
#   The same goes for the commented follow-up steps the profiles list
#   ("# backup_enabled: true"), which the admin uncomments later.
#
# WHAT IT CHECKS, for each deployment's group_vars/all/settings.yml:
#   - every setting it sets, and every commented "# name: value" line at
#     the start of a line, is a setting some role defines (a top-level key
#     of roles/*/defaults/main.yml or roles/common/defaults/main/*.yml);
#   - each value has the type of its default (true/false, a number, text,
#     a list or a map), where the default is a plain value;
#   - a profile's README.md has the sections every profile explains: who it
#     is for, what it protects against, what it costs, what it leaves out,
#     and how to start.
#
# USAGE:
#   python3 ci/check-profiles.py        # run from the repository root
#   Exit 0 = all true; exit 1 = problems (file:line printed).
# =============================================================================
import glob
import os
import re
import sys

import yaml

KEY_RE = re.compile(r'^([a-z_][a-z0-9_]*):')
COMMENTED_RE = re.compile(r'^# ([a-z_][a-z0-9_]*):(?:\s|$)')
README_SECTIONS = ['Who it is for', 'What it protects against', 'What it costs',
                   'What it leaves out', 'How to start']


def defaults():
    """{setting: its default value} from every role's defaults."""
    found = {}
    for path in sorted(glob.glob('roles/*/defaults/main.yml') + glob.glob('roles/common/defaults/main/*.yml')):
        with open(path, encoding='utf-8') as f:
            data = yaml.safe_load(f) or {}
        found.update(data)
    return found


def kind(value):
    for name, types in (('true/false', bool), ('a number', (int, float)), ('text', str),
                        ('a list', list), ('a map', dict)):
        if isinstance(value, types):
            return name
    return None


def main():
    known = defaults()
    problems = []
    deployments = ['inventories/example'] + sorted(glob.glob('inventories/profiles/*'))
    for d in deployments:
        path = os.path.join(d, 'group_vars', 'all', 'settings.yml')
        if not os.path.exists(path):
            problems.append(f'{d}: no group_vars/all/settings.yml')
            continue
        with open(path, encoding='utf-8') as f:
            lines = f.read().split('\n')
        data = yaml.safe_load('\n'.join(lines)) or {}
        for n, line in enumerate(lines, 1):
            m = KEY_RE.match(line) or COMMENTED_RE.match(line)
            if not m:
                continue
            name = m.group(1)
            if name not in known:
                problems.append(f'{path}:{n}: {name} is not a setting any role defines (renamed or retired?)')
                continue
            if not KEY_RE.match(line):
                continue
            default = known[name]
            want = kind(default)
            # A Jinja default ("{{ … }}") is derived: any type may replace it.
            if want is None or (isinstance(default, str) and '{{' in default):
                continue
            got = kind(data.get(name))
            # A number where text is expected is fine ("5" and 5); bools are not numbers here.
            if got != want and not (want == 'text' and got == 'a number'):
                problems.append(f'{path}:{n}: {name} should be {want}, like its default, not {got}')
        if d.startswith('inventories/profiles/'):
            readme = os.path.join(d, 'README.md')
            if not os.path.exists(readme):
                problems.append(f'{d}: no README.md')
                continue
            with open(readme, encoding='utf-8') as f:
                headings = [l[3:].strip() for l in f if l.startswith('## ')]
            for section in README_SECTIONS:
                if not any(h.startswith(section) for h in headings):
                    problems.append(f'{readme}: no "## {section}" section')
    if problems:
        print(f'FAIL: {len(problems)} problem(s) in the example deployments')
        print('\n'.join(problems))
        return 1
    print(f'OK: {len(deployments)} example deployments name only existing settings, with the right types')
    return 0


if __name__ == '__main__':
    sys.exit(main())
