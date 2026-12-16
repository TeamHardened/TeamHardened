#!/usr/bin/env python3
# =============================================================================
# check-vault-example-sync.py — keep vault/secrets.yml.example in step with the code
#
# WHY THIS EXISTS:
#   vault/secrets.yml is encrypted, so nobody can diff it in review. Users build
#   theirs from vault/secrets.yml.example . Two kinds of drift hurt:
#     - a role references vault_foo but the example never mentions it: users
#       find out from an "undefined variable" error on a live host;
#     - the example lists vault_bar that no code reads any more (the old Docker
#       Swarm block was one): users keep a secret they think is in use.
#
# WHAT IT CHECKS:
#   - every vault_* name referenced anywhere in the repository (roles,
#     playbooks, group_vars, templates, docs) is defined in the example,
#     either live ("vault_x: ...") or as a commented-out example
#     ("# vault_x: ..."), which is how optional secrets are documented;
#   - every vault_* defined in the example (live or commented) is referenced
#     somewhere else.
#   Names in ALLOW_UNDEFINED / ALLOW_UNUSED below are skipped, each with a
#   reason. Keep those lists short.
#
# USAGE:
#   python3 ci/check-vault-example-sync.py   # run from the repository root
#   Exit 0 = in sync; exit 1 = drift (names and where they appear printed).
# =============================================================================
import os
import re
import sys

EXAMPLE = 'vault/secrets.yml.example'
# Not preceded by '/' (URL paths such as .../vault_guide/) and not ending in
# '_' (prose wildcards such as vault_webhook_url_*).
NAME_RE = re.compile(r'(?<![/\w])vault_[a-z0-9_]*[a-z0-9]\b')
DEFINE_RE = re.compile(r'^\s*(?:#\s*)?(vault_[a-z0-9_]+):(?:\s|$)')

# Referenced, but not a secret the user stores in the vault.
ALLOW_UNDEFINED = {
    'vault_password_file': 'ansible.cfg / ansible-vault setting, not a vault variable',
    'vault_path': 'local Python variable in ci/conflict-check/check_conflicts.py',
    'vault_x': 'a placeholder name in a comment of playbook.yml',
    'vault_chat_smtp_password': 'an example name in roles/projects/README.md (the example file shows vault_mattermost_smtp_password)',
}
# Defined in the example, but intentionally not referenced by code.
ALLOW_UNUSED = {}

SKIP_DIRS = {'.git', '.venv', 'collections', '.ansible', '.facts_cache', 'node_modules',
             'design'}  # docs/design: proposals, not live code
# CHANGELOG.md names retired secrets in its rename entries: history, not use.
SKIP_FILES = {EXAMPLE, 'vault/secrets.yml', 'REVIEW-FINDINGS.md', 'CHANGELOG.md',
              'ci/check-vault-example-sync.py'}
TEXT_EXT = {'.yml', '.yaml', '.j2', '.md', '.sh', '.py', '.cfg', '.ini', '.hcl', '.txt', '.example', ''}


def scan_references():
    refs = {}
    for root, dirs, files in os.walk('.'):
        dirs[:] = [d for d in dirs if d not in SKIP_DIRS and not d.startswith('.')]
        for name in files:
            path = os.path.relpath(os.path.join(root, name))
            if path in SKIP_FILES or os.path.splitext(name)[1] not in TEXT_EXT:
                continue
            try:
                with open(path, encoding='utf-8') as fh:
                    for n, line in enumerate(fh, 1):
                        for var in NAME_RE.findall(line):
                            refs.setdefault(var, f'{path}:{n}')
            except (UnicodeDecodeError, OSError):
                continue
    return refs


def main():
    defined = {}
    with open(EXAMPLE, encoding='utf-8') as fh:
        for n, line in enumerate(fh, 1):
            m = DEFINE_RE.match(line)
            if m:
                defined.setdefault(m.group(1), n)

    refs = scan_references()
    missing = sorted(v for v in refs if v not in defined and v not in ALLOW_UNDEFINED)
    unused = sorted(v for v in defined if v not in refs and v not in ALLOW_UNUSED)

    if missing:
        print(f"ERROR: vault variables referenced but not documented in {EXAMPLE}:")
        for v in missing:
            print(f"  {v}  (first seen at {refs[v]})")
        print("  Add each one to the example (commented out if optional), with a comment saying what it is for.\n")
    if unused:
        print(f"ERROR: vault variables in {EXAMPLE} that nothing references:")
        for v in unused:
            print(f"  {v}  ({EXAMPLE}:{defined[v]})")
        print("  Remove them from the example, or add them to ALLOW_UNUSED with a reason.\n")
    if missing or unused:
        return 1
    print(f"OK: {len(defined)} vault variables in {EXAMPLE} match the {len(refs)} referenced")
    return 0


if __name__ == '__main__':
    sys.exit(main())
