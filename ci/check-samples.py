#!/usr/bin/env python3
"""check-samples.py — each sample is pinned to a released version, and the
syslog collector's mailer matches the hosts'.

WHY THIS EXISTS:
  Each sample under samples/ is a git submodule: a repository of its own
  (TeamHardened/<name> on Codefloe), which this repository pins to one
  commit. A bump should move that pin to a version the sample's repository
  released, an annotated tag vX.Y.Z with its CHANGELOG entry, never to a
  commit in between that nobody released (docs/design/sample-repos-plan.md
  §4).

  Hosts clone the samples from their repositories, and the playbook names
  the release each submodule is pinned to in samples_pinned
  (roles/common/vars/main.yml): the monitoring server stays on it, and runs
  warn about a projects entry holding an older one. A bump must move both.

  The syslog collector sample mails alerts with the same script the hosts
  run, roles/logging/files/host-alert-mail.py. The sample's repository holds
  a copy, so a fix to one must reach the other: the two must be identical.

Run from the repository's root, after `git submodule update --init`.
Exit 0 when every check passes, 1 otherwise.
"""
import configparser
import filecmp
import os
import subprocess
import sys

import yaml

MAILER_ROLE = 'roles/logging/files/host-alert-mail.py'
MAILER_SAMPLE = 'samples/syslog-collector/host-alert-mail.py'
PINNED_VARS = 'roles/common/vars/main.yml'


def git(path, *args):
    return subprocess.run(['git', '-C', path, *args], capture_output=True, text=True)


def main():
    failed = []
    with open(PINNED_VARS) as f:
        pinned = yaml.safe_load(f).get('samples_pinned') or {}
    seen = set()
    modules = configparser.ConfigParser()
    if not modules.read('.gitmodules'):
        print('check-samples: no .gitmodules here (run from the repository root)')
        return 1
    for section in modules.sections():
        path = modules[section].get('path', '')
        if not path.startswith('samples/'):
            continue
        if not os.path.isfile(os.path.join(path, 'README.md')):
            failed.append(f'{path}: not checked out (git submodule update --init {path})')
            continue
        # The tags may not have come with the submodule's checkout.
        git(path, 'fetch', '--quiet', '--tags', 'origin')
        tags = git(path, 'tag', '--points-at', 'HEAD', '--list', 'v*').stdout.split()
        annotated = [t for t in tags if git(path, 'cat-file', '-t', f'refs/tags/{t}').stdout.strip() == 'tag']
        if not annotated:
            commit = git(path, 'rev-parse', '--short', 'HEAD').stdout.strip()
            failed.append(f'{path}: pinned at {commit}, which is no released version (an annotated v* tag)')
        else:
            name = path.split('/', 1)[1]
            seen.add(name)
            if pinned.get(name) not in annotated:
                failed.append(f'{path} is pinned at {sorted(annotated)[-1]}, but samples_pinned in '
                              f'{PINNED_VARS} says {pinned.get(name)}: set it to the pin')
            else:
                print(f'ok: {path} at {sorted(annotated)[-1]}')
    for name in sorted(set(pinned) - seen):
        failed.append(f'samples_pinned in {PINNED_VARS} names {name}, which is no sample submodule')
    if os.path.isfile(MAILER_SAMPLE):
        if filecmp.cmp(MAILER_ROLE, MAILER_SAMPLE, shallow=False):
            print(f'ok: {MAILER_SAMPLE} matches {MAILER_ROLE}')
        else:
            failed.append(f'{MAILER_SAMPLE} differs from {MAILER_ROLE}: carry the change to the other, '
                          'in a new version of the syslog-collector sample')
    for f in failed:
        print(f'FAILED: {f}')
    return 1 if failed else 0


if __name__ == '__main__':
    sys.exit(main())
