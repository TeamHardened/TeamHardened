#!/usr/bin/env python3
# =============================================================================
# check-vars-consumed.py — fail if a user-facing setting is read by nothing
#
# WHY THIS EXISTS:
#   Every top-level key in the role defaults (roles/common/defaults/main/*.yml,
#   roles/<role>/defaults/main.yml) looks like a working setting
#   to the person editing it. A key that no role, playbook or template reads
#   is a silent no-op: the user changes it, re-runs the playbook, and nothing
#   happens. That happens when a feature is removed or renamed but its
#   setting is left behind (the old Netdata monitoring_* block was one).
#
# WHAT IT CHECKS:
#   Each top-level key in those defaults must appear as a whole word in
#   at least one code file outside the defaults (roles/, playbook.yml,
#   change-ssh-port.yml, launch.yml, templates/, tasks/; *.yml, *.yaml, *.j2, *.sh, *.py), or
#   inside a "{{ ... }}" expression of another default (a setting
#   that only feeds another setting is still used). READMEs and molecule/
#   do not count: they describe or set variables, they do not
#   consume them.
#
#   Keys in ALLOWED below are skipped, each with a reason. Keep it short.
#
# USAGE:
#   python3 ci/check-vars-consumed.py        # run from the repository root
#   Exit 0 = every key is consumed; exit 1 = orphaned keys (file:line printed).
# =============================================================================
import glob
import os
import re
import sys

KEY_RE = re.compile(r'^([a-z_][a-z0-9_]*):')
CODE_EXT = ('.yml', '.yaml', '.j2', '.sh', '.py')

# Exact key names, or prefixes ending in '*'.
# Empty: every setting must be read by something. Add an entry only for a
# setting that is deliberately read by nothing, with the reason.
ALLOWED = {}


def allowed(key):
    for pattern in ALLOWED:
        if pattern.endswith('*') and key.startswith(pattern[:-1]):
            return True
        if key == pattern:
            return True
    return False


def code_files():
    paths = ['playbook.yml', 'change-ssh-port.yml', 'launch.yml']
    for top in ('roles', 'templates', 'tasks'):
        for root, _dirs, files in os.walk(top):
            # Not the defaults themselves: a setting's own definition is
            # not a use of it.
            if root.split(os.sep)[2:3] == ['defaults']:
                continue
            paths += [os.path.join(root, f) for f in files if f.endswith(CODE_EXT)]
    return [p for p in paths if os.path.exists(p)]


def main():
    keys = {}
    gv_jinja = []  # text inside {{ }} in the defaults, with the key that holds it
    # Every setting's default: the shared ones (roles/common, one file per
    # subject) and each role's own.
    for path in sorted(glob.glob('roles/common/defaults/main/*.yml')) + sorted(glob.glob('roles/*/defaults/main.yml')):
        current = None
        with open(path, encoding='utf-8') as fh:
            for n, line in enumerate(fh, 1):
                m = KEY_RE.match(line)
                if m:
                    current = m.group(1)
                    keys.setdefault(current, f'{path}:{n}')
                if line.lstrip().startswith('#'):
                    continue
                for expr in re.findall(r'\{\{(.*?)\}\}', line):
                    gv_jinja.append((current, expr))

    corpus = []
    for path in code_files():
        try:
            with open(path, encoding='utf-8') as fh:
                corpus.append(fh.read())
        except (UnicodeDecodeError, OSError):
            continue
    corpus = '\n'.join(corpus)
    words = set(re.findall(r'[a-z_][a-z0-9_]*', corpus))

    orphans = []
    for key, where in keys.items():
        if allowed(key) or key in words:
            continue
        if any(owner != key and re.search(rf'\b{re.escape(key)}\b', expr) for owner, expr in gv_jinja):
            continue
        orphans.append((key, where))

    if orphans:
        print("ERROR: settings (role defaults) that no role, playbook or template reads:")
        for key, where in sorted(orphans, key=lambda x: x[1]):
            print(f"  {where}: {key}")
        print("\nRemove the setting (and its README rows), wire it up, or add it to")
        print("ALLOWED in ci/check-vars-consumed.py with a reason.")
        return 1
    print(f"OK: all {len(keys)} settings are consumed "
          f"({sum(1 for k in keys if allowed(k))} allow-listed)")
    return 0


if __name__ == '__main__':
    sys.exit(main())
