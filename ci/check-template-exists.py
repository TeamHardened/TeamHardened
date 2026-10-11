#!/usr/bin/env python3
# =============================================================================
# check-template-exists.py — fail if a template/copy task points at a missing file
#
# WHY THIS EXISTS:
#   ansible-lint and --syntax-check do not look at the files a task deploys.
#   A `template: src: foo.j2` whose foo.j2 was never committed passes every
#   lint and only fails on a real host, at the moment that task runs, and
#   only on the code path that reaches it. That is how the old tigervnc
#   remote-access option shipped broken: two of its templates did not exist,
#   and nobody noticed until a user picked that option.
#
# WHAT IT CHECKS:
#   Every `template:` / `copy:` task (any spelling: template, ansible.builtin.template,
#   ansible.legacy.copy, ...) under roles/*/tasks/ and roles/*/handlers/, plus
#   playbook.yml and change-ssh-port.yml. Its `src:` must resolve the way
#   Ansible resolves it:
#     - in a role: <role>/templates/ (template) or <role>/files/ (copy),
#       then the role directory itself;
#     - at the top level: ./templates/ or ./files/, then the repository root.
#
#   Jinja in src is handled conservatively:
#     - {{ playbook_dir }} and {{ role_path }} are replaced by their real paths;
#     - src that is entirely an expression (e.g. "{{ item.src }}") is skipped;
#     - src with a literal part (e.g. "sshd_{{ x }}.j2") is turned into a glob
#       ("sshd_*.j2"), and at least one file must match it.
#   copy tasks with `remote_src: true` copy a file already on the host and are
#   skipped, as are copy tasks that use `content:` instead of `src:`.
#
#   The parser is deliberately simple (stdlib only, no PyYAML): it reads the
#   indented block under each module key. It understands the block style this
#   repository uses; a flow-style `template: { src: x }` would not be checked.
#
# USAGE:
#   python3 ci/check-template-exists.py      # run from the repository root
#   Exit 0 = every src resolves; exit 1 = missing files (file:line printed).
# =============================================================================
import glob
import os
import re
import sys

MODULE_RE = re.compile(
    r'^(?P<indent>\s*)(?:-\s+)?(?:ansible\.(?:builtin|legacy)\.)?(?P<module>template|copy):\s*$'
)
KEY_RE = re.compile(r'^\s*(?P<key>[A-Za-z_]+):\s*(?P<value>.*?)\s*$')


def unquote(value):
    value = value.split(' #')[0].strip()
    if len(value) >= 2 and value[0] == value[-1] and value[0] in '"\'':
        return value[1:-1]
    return value


def module_blocks(lines):
    """Yield (line_no, module, {key: value}) for each template/copy block."""
    for i, line in enumerate(lines):
        m = MODULE_RE.match(line)
        if not m:
            continue
        # A "- template:" list item puts the keys 2 columns deeper than "-".
        base = len(m.group('indent')) + (2 if line.lstrip().startswith('-') else 0)
        params = {}
        child_indent = None
        for j in range(i + 1, len(lines)):
            sub = lines[j]
            if not sub.strip() or sub.lstrip().startswith('#'):
                continue
            indent = len(sub) - len(sub.lstrip())
            if indent <= base:
                break
            if child_indent is None:
                child_indent = indent  # the module's own parameters live here
            km = KEY_RE.match(sub)
            if km and indent == child_indent:
                params.setdefault(km.group('key'), (j + 1, unquote(km.group('value'))))
        yield i + 1, m.group('module'), params


def candidates(module, src, role_dir):
    if role_dir:
        sub = 'templates' if module == 'template' else 'files'
        return [os.path.join(role_dir, sub, src), os.path.join(role_dir, src)]
    sub = 'templates' if module == 'template' else 'files'
    return [os.path.join(sub, src), src]


def resolves(module, src, role_dir):
    # Magic variables with a known value: the repository root and the role dir.
    src = re.sub(r'\{\{\s*playbook_dir\s*\}\}', '.', src)
    if role_dir:
        src = re.sub(r'\{\{\s*role_path\s*\}\}', role_dir, src)
    if src.startswith('./'):
        src = src[2:]
        return bool(glob.glob(re.sub(r'\{\{.*?\}\}', '*', src)))
    if '{{' in src:
        literal = re.sub(r'\{\{.*?\}\}', '*', src)
        if literal.strip('*/ ') == '':
            return True  # entirely dynamic: cannot be checked statically
        return any(glob.glob(c) for c in candidates(module, literal, role_dir))
    if os.path.isabs(src):
        return os.path.exists(src)
    return any(os.path.exists(c) for c in candidates(module, src, role_dir))


def main():
    files = []
    for role_dir in sorted(glob.glob('roles/*/')):
        role_dir = role_dir.rstrip('/')
        for sub in ('tasks', 'handlers'):
            for f in sorted(glob.glob(os.path.join(role_dir, sub, '**', '*.yml'), recursive=True)):
                files.append((f, role_dir))
    for f in ('playbook.yml', 'change-ssh-port.yml'):
        if os.path.exists(f):
            files.append((f, None))

    errors = []
    checked = 0
    for path, role_dir in files:
        with open(path, encoding='utf-8') as fh:
            lines = fh.read().split('\n')
        for line_no, module, params in module_blocks(lines):
            if 'src' not in params:
                continue  # copy with content:
            if module == 'copy' and params.get('remote_src', (0, ''))[1].lower() in ('true', 'yes'):
                continue
            src_line, src = params['src']
            checked += 1
            if not resolves(module, src, role_dir):
                where = f"{role_dir}/{'templates' if module == 'template' else 'files'}/" if role_dir \
                    else f"{'templates' if module == 'template' else 'files'}/"
                errors.append(f"{path}:{src_line}: {module} src '{src}' not found (looked in {where})")

    if errors:
        print("ERROR: template/copy src files that do not exist:")
        print('\n'.join(errors))
        print("\nCommit the missing file, fix the src path, or remove the task.")
        return 1
    print(f"OK: all {checked} template/copy src paths resolve")
    return 0


if __name__ == '__main__':
    sys.exit(main())
