#!/usr/bin/env python3
# =============================================================================
# check-doc-links.py — fail on broken in-repo documentation links and on
# diagrams that are inaccessible or unused
#
# WHY THIS EXISTS:
#   The documentation is how this project teaches: every README links to the
#   sections that explain a measure (the root README's measure checklist alone
#   holds about 100 such links). Renaming a heading or moving a file breaks
#   those links silently — GitHub just lands the reader at the top of the
#   page — and nothing else in CI reads Markdown. A review on 2026-10-13
#   found references to a docs/ directory that never existed.
#
#   Diagrams are hand-drawn SVG files (docs/design/education-plan.md, E2).
#   An image without a title and description is invisible to a screen reader,
#   one with a <script> or an external font or stylesheet either does not
#   render (git hosts block them) or leaks the reader's address, and a file no
#   README shows is dead weight that drifts.
#
# WHAT IT CHECKS:
#   1. In every tracked Markdown file, every link and image target that
#      points inside the repository — Markdown [text](target) and
#      ![alt](target), and HTML href="target" / src="target" — must exist.
#      Links to the web (http:, https:, mailto:) are not fetched.
#   2. A target with a #anchor in a Markdown file must name a heading of that
#      file (GitHub's anchor rules: lower case, punctuation dropped, spaces to
#      hyphens, -1/-2 for repeats) or an explicit id="" / name="" in it. A
#      bare #anchor is checked against the file it appears in.
#   3. Every tracked .svg under docs/ or roles/ has role="img", a <title> and a
#      <desc>, no <script>, no external reference (http:, https:, //,
#      @import), and is shown by at least one Markdown file. Its <style>
#      contains docs/diagrams/palette.css unchanged, so every diagram uses
#      the same colours for the same roles (docs/diagrams/README.md).
#   Code blocks and inline code are skipped: an example link is not a link.
#
# USAGE:
#   python3 ci/check-doc-links.py      (from the repository root)
#   Exit 0: all good. Exit 1: problems, one line each: file:line: message.
# =============================================================================
import os
import re
import subprocess
import sys
import unicodedata

EXTERNAL = re.compile(r'^(?:[a-z][a-z0-9+.-]*:|//)', re.I)  # http:, mailto:, //host
MD_LINK = re.compile(r'!?\[(?:[^\[\]]|\[[^\]]*\])*\]\(\s*<?([^)\s>]+)>?(?:\s+"[^"]*")?\s*\)')
HTML_LINK = re.compile(r'\b(?:href|src)\s*=\s*"([^"]+)"', re.I)
HTML_ID = re.compile(r'\b(?:id|name)\s*=\s*"([^"]+)"', re.I)
HEADING = re.compile(r'^(#{1,6})\s+(.*?)\s*#*\s*$')
FENCE = re.compile(r'^\s*(```|~~~)')
INLINE_CODE = re.compile(r'(`+)(?:(?!\1).)+?\1')


SKIP_DIRS = {'.git', '.venv', 'collections', 'node_modules', '.claude'}


def tracked(pattern):
    """Tracked files plus new, not-ignored ones (so the check works before a commit).
    Without git (a CI image may lack it), walk the tree minus tool directories."""
    try:
        out = subprocess.run(
            ['git', 'ls-files', '--cached', '--others', '--exclude-standard', '--', pattern],
            capture_output=True, text=True, check=True).stdout
        return sorted({p for p in out.splitlines() if os.path.isfile(p)})
    except (OSError, subprocess.CalledProcessError):
        ext = pattern.lstrip('*')
        found = []
        for root, dirs, files in os.walk('.'):
            dirs[:] = [d for d in dirs if d not in SKIP_DIRS]
            found += [os.path.relpath(os.path.join(root, f)) for f in files if f.endswith(ext)]
        return sorted(found)


def prose_lines(path):
    """(line number, raw text, text without inline code) for lines outside fenced code."""
    in_fence = False
    with open(path, encoding='utf-8') as f:
        for n, line in enumerate(f, 1):
            if FENCE.match(line):
                in_fence = not in_fence
                continue
            if not in_fence:
                raw = line.rstrip('\n')
                yield n, raw, INLINE_CODE.sub('', raw)


def slug(text):
    """GitHub's heading anchor: lower case, keep letters, digits, - and _, spaces to -."""
    text = re.sub(r'!?\[([^\]]*)\]\([^)]*\)', r'\1', text)   # links -> their text
    text = re.sub(r'<[^>]+>', '', text)                         # inline HTML tags
    text = text.replace('`', '').lower()
    kept = []
    for ch in text:
        cat = unicodedata.category(ch)
        if ch in '-_ ' or cat[0] in ('L', 'N') or cat == 'Mn':
            kept.append('-' if ch == ' ' else ch)
    return ''.join(kept)


ANCHORS = {}


def anchors(path):
    if path not in ANCHORS:
        found, seen = set(), {}
        for _, raw, line in prose_lines(path):
            m = HEADING.match(raw)   # headings keep their `code` in the anchor
            if m:
                base = slug(m.group(2))
                count = seen.get(base, 0)
                seen[base] = count + 1
                found.add(base if count == 0 else f'{base}-{count}')
            found.update(HTML_ID.findall(line))
        ANCHORS[path] = found
    return ANCHORS[path]


def main():
    problems = []
    shown = set()   # files that some Markdown file links to or shows

    for md in tracked('*.md'):
        here = os.path.dirname(md)
        for n, _, line in prose_lines(md):
            targets = MD_LINK.findall(line) + HTML_LINK.findall(line)
            for target in targets:
                if EXTERNAL.match(target):
                    continue
                path_part, _, anchor = target.partition('#')
                if path_part:
                    resolved = os.path.normpath(os.path.join(here, path_part.split('?')[0]))
                    if not os.path.exists(resolved):
                        problems.append(f'{md}:{n}: missing target {target}')
                        continue
                    shown.add(resolved)
                else:
                    resolved = md
                if anchor and resolved.endswith('.md') and os.path.isfile(resolved):
                    if anchor not in anchors(resolved):
                        problems.append(f'{md}:{n}: no anchor #{anchor} in {resolved}')

    palette_file = os.path.join('docs', 'diagrams', 'palette.css')
    palette = open(palette_file, encoding='utf-8').read() if os.path.isfile(palette_file) else None

    for svg in tracked('*.svg'):
        if not svg.startswith(('docs/', 'roles/')):
            continue
        with open(svg, encoding='utf-8') as f:
            text = f.read()
        head = text[:text.find('>', text.find('<svg')) + 1] if '<svg' in text else ''
        if 'role="img"' not in head:
            problems.append(f'{svg}:1: <svg> needs role="img"')
        if not re.search(r'<title[^>]*>\s*\S', text):
            problems.append(f'{svg}:1: needs a non-empty <title> (what the diagram shows)')
        if not re.search(r'<desc[^>]*>\s*\S', text):
            problems.append(f'{svg}:1: needs a non-empty <desc> (the diagram in words)')
        if re.search(r'<script', text, re.I):
            problems.append(f'{svg}:1: must not contain <script>')
        if re.search(r'(?:href\s*=\s*"|url\(\s*[\'"]?|@import\s+[\'"]?)(?:https?:|//)', text, re.I):
            problems.append(f'{svg}:1: must not load anything external (fonts, styles, images)')
        if palette is not None and palette not in text:
            problems.append(f'{svg}:1: <style> must contain {palette_file} unchanged')
        if os.path.normpath(svg) not in shown:
            problems.append(f'{svg}:1: not shown by any Markdown file')

    for p in problems:
        print(p)
    if problems:
        print(f'FAIL: {len(problems)} documentation problem(s)', file=sys.stderr)
        return 1
    print('OK: all in-repo links and anchors resolve; diagrams are accessible and used')
    return 0


if __name__ == '__main__':
    sys.exit(main())
