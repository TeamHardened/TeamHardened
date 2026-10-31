#!/usr/bin/env python3
# =============================================================================
# check-readme-skeleton.py — fail when a role README leaves the shared layout,
# or a settings section in the role defaults has no working "Learn:" pointer
#
# WHY THIS EXISTS:
#   Every role README follows one skeleton (docs/design/education-plan.md §5),
#   so a reader learns the layout once and finds "Check it yourself" or
#   "Trade-offs" in the same place on every page. Without a check, a README
#   rewritten in a hurry drifts back to its own order, and the runtime
#   differences of a role that depends on the container runtime go unwritten.
#
#   The settings files are where most readers start. Each settings section
#   ends with one "Learn:" pointer to the README section that explains WHY
#   the settings exist, so a reader changing a value is one step from its
#   threat model. A pointer to a renamed heading would silently land them at
#   the top of the page.
#
# WHAT IT CHECKS:
#   1. In every roles/<role>/README.md, the level-2 headings are, in order:
#        In one sentence, Concepts, How this project hardens it,
#        [On your runtime], Check it yourself, Running it,
#        Where it lives in the code, Trade-offs, [Going further]
#      and nothing else. "On your runtime" is required when any file of the
#      role other than its README reads container_runtime or container_mode;
#      other roles may keep one to say what does (not) differ.
#   2. In the role defaults (roles/common/defaults/main/*.yml and
#      roles/<role>/defaults/main.yml), the comment block of every "§doc" settings
#      marker (the unbroken run of comment lines around it) holds exactly one
#      line "# Learn: <path>#<anchor>". The path is a Markdown file of the
#      repository and the anchor one of its headings or id="" attributes,
#      by the same rules as ci/check-doc-links.py. A Learn: line outside such
#      a block is an error too.
#   Code blocks are skipped: a heading in an example is not a heading.
#
# USAGE:
#   python3 ci/check-readme-skeleton.py    (from the repository root)
#   Exit 0: all good. Exit 1: problems, one line each: file:line: message.
# =============================================================================
import glob
import importlib.util
import os
import re
import sys

# The anchor and fence rules live in check-doc-links.py; load them from there
# so the two checks can never disagree on what an anchor is.
_spec = importlib.util.spec_from_file_location(
    'check_doc_links', os.path.join(os.path.dirname(os.path.abspath(__file__)), 'check-doc-links.py'))
links = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(links)

RUNTIME = 'On your runtime'
SKELETON = ['In one sentence', 'Concepts', 'How this project hardens it', RUNTIME,
            'Check it yourself', 'Running it', 'Where it lives in the code', 'Trade-offs',
            'Going further']
OPTIONAL = {'Going further'}
RUNTIME_VARS = re.compile(r'\bcontainer_(?:runtime|mode)\b')
LEARN = re.compile(r'^# Learn: (\S+)\s*$')
MARKER = re.compile(r'§doc [a-z0-9]')


def reads_runtime(role_dir):
    for path in glob.glob(os.path.join(role_dir, '**', '*'), recursive=True):
        if not os.path.isfile(path) or os.path.basename(path) == 'README.md':
            continue
        try:
            with open(path, encoding='utf-8') as f:
                if RUNTIME_VARS.search(f.read()):
                    return True
        except UnicodeDecodeError:
            continue   # binary files
    return False


def check_readme(readme, problems):
    role_dir = os.path.dirname(readme)
    headings = []
    for n, raw, _ in links.prose_lines(readme):
        m = links.HEADING.match(raw)
        if m and len(m.group(1)) == 2:
            headings.append((n, m.group(2)))
    needs_runtime = reads_runtime(role_dir)
    want = [h for h in SKELETON if h != RUNTIME or needs_runtime
            or any(t == RUNTIME for _, t in headings)]
    got = [t for _, t in headings]
    missing = [h for h in want if h not in got and h not in OPTIONAL]
    for h in missing:
        why = ' (the role reads container_runtime or container_mode)' if h == RUNTIME else ''
        problems.append(f'{readme}:1: missing section "## {h}"{why}')
    for n, t in headings:
        if t not in SKELETON:
            problems.append(f'{readme}:{n}: "## {t}" is not a skeleton section; make it a ### under one '
                            f'(docs/design/education-plan.md §5)')
    order = [t for t in got if t in SKELETON]
    if order != sorted(order, key=SKELETON.index) or len(order) != len(set(order)):
        problems.append(f'{readme}:1: sections out of order or repeated: {", ".join(order)}; '
                        f'expected {", ".join(want)}')


def check_learn(settings, problems):
    with open(settings, encoding='utf-8') as f:
        lines = f.read().split('\n')
    in_block = [False] * len(lines)
    for i, line in enumerate(lines):
        if not MARKER.search(line):
            continue
        start = end = i
        # Comment lines at any indentation: a section inside a map (one
        # setting of bunkerweb_settings) is indented like the map's keys.
        while start > 0 and lines[start - 1].lstrip().startswith('#'):
            start -= 1
        while end + 1 < len(lines) and lines[end + 1].lstrip().startswith('#'):
            end += 1
        for k in range(start, end + 1):
            in_block[k] = True
        pointers = [(k, LEARN.match(lines[k].lstrip())) for k in range(start, end + 1)
                    if lines[k].lstrip().startswith('# Learn:')]
        if len(pointers) != 1:
            problems.append(f'{settings}:{i + 1}: settings section needs exactly one "# Learn: '
                            f'roles/<role>/README.md#<anchor>" line in its comment block, has {len(pointers)}')
            continue
        k, m = pointers[0]
        if not m:
            problems.append(f'{settings}:{k + 1}: write the pointer as "# Learn: <path>#<anchor>"')
            continue
        path, _, anchor = m.group(1).partition('#')
        if not path.endswith('.md') or not os.path.isfile(path):
            problems.append(f'{settings}:{k + 1}: Learn: {path} is not a Markdown file of the repository')
        elif not anchor:
            problems.append(f'{settings}:{k + 1}: Learn: needs a #anchor naming the section that explains why')
        elif anchor not in links.anchors(path):
            problems.append(f'{settings}:{k + 1}: no anchor #{anchor} in {path}')
    for i, line in enumerate(lines):
        if line.lstrip().startswith('# Learn:') and not in_block[i]:
            problems.append(f'{settings}:{i + 1}: Learn: pointer outside a "§doc" settings section')


def main():
    problems = []
    for readme in sorted(glob.glob('roles/*/README.md')):
        check_readme(readme, problems)
    for settings in sorted(glob.glob('roles/common/defaults/main/*.yml')) + sorted(glob.glob('roles/*/defaults/main.yml')):
        check_learn(settings, problems)
    for p in problems:
        print(p)
    if problems:
        print(f'FAIL: {len(problems)} skeleton problem(s)', file=sys.stderr)
        return 1
    print('OK: every role README follows the skeleton; every settings section has a working Learn: pointer')
    return 0


if __name__ == '__main__':
    sys.exit(main())
