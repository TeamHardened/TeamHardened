#!/usr/bin/env python3
# =============================================================================
# check-jinja-backslashes.py — fail on a doubled backslash inside {{ }} in YAML
#
# WHY THIS EXISTS:
#   In a YAML value that Ansible templates ("{{ ... }}"), ansible-core 2.21
#   hands a string literal's backslashes to the filter as they are: '\\.'
#   reaches a regular expression as two backslashes and a dot, which matches
#   a literal backslash, not a dot. The filter then quietly matches nothing.
#   (In double-quoted YAML, YAML itself turns "\\" into one backslash first;
#   conditions such as when: and that:, and {% set %} statements, unescape
#   it; .j2 files are not affected.) It switched Samhain's port check on while
#   the audit rules still recorded every bind() it makes, flooding the audit
#   log, and hid fail2ban's warnings; nothing failed to show it.
#
# WHAT IT CHECKS:
#   Every string value in the YAML files of roles/, molecule/, tests/ and
#   the top-level playbooks, AFTER YAML has read it (so the quoting style
#   no longer matters): inside each {{ ... }} it must not hold two
#   backslashes in a row. Write one: '\.' , '\s' , '\1' (or, in
#   double-quoted YAML, "\\." as before, which YAML reads as one).
#
# USAGE:
#   python3 ci/check-jinja-backslashes.py   # run from the repository root
#   Exit 0 = none found; exit 1 = each offending value printed.
# =============================================================================
import glob
import re
import sys

import yaml


class _Loader(yaml.SafeLoader):
    """Reads Ansible's !vault and !unsafe tags as plain values."""


_Loader.add_multi_constructor('!', lambda loader, suffix, node: None)

EXPR = re.compile(r'\{\{(.*?)\}\}', re.S)
FILES = sorted(set(
    glob.glob('roles/**/*.yml', recursive=True)
    + glob.glob('molecule/**/*.yml', recursive=True)
    + glob.glob('tests/**/*.yml', recursive=True)
    + glob.glob('*.yml')
))


def walk(value, path):
    if isinstance(value, dict):
        for key, item in value.items():
            yield from walk(item, f'{path}.{key}')
    elif isinstance(value, list):
        for index, item in enumerate(value):
            yield from walk(item, f'{path}[{index}]')
    elif isinstance(value, str):
        for expr in EXPR.findall(value):
            if '\\\\' in expr:
                yield path, expr.strip()


def main():
    bad = []
    for name in FILES:
        try:
            with open(name, encoding='utf-8') as fh:
                docs = list(yaml.load_all(fh, Loader=_Loader))
        except yaml.YAMLError:
            continue  # not plain YAML (a Jinja-templated file); ansible-lint reads those
        for doc in docs:
            for path, expr in walk(doc, ''):
                bad.append(f'{name}: {path.lstrip(".")}: {{{{ {expr[:120]} }}}}')
    if bad:
        print('Two backslashes inside {{ }} reach the filter as two (one is meant):')
        print('\n'.join(bad))
        return 1
    print('OK: no doubled backslash inside {{ }} in YAML')
    return 0


if __name__ == '__main__':
    sys.exit(main())
