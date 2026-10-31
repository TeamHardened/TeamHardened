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
#   3. Every tracked .svg under docs/ or roles/ is well-formed XML (a stray < in
#      a label stops the drawing there), has role="img", a <title> and a
#      <desc>, no <script>, no external reference (http:, https:, //,
#      @import), and is shown by at least one Markdown file. Its <style>
#      contains docs/diagrams/palette.css unchanged, so every diagram uses
#      the same colours for the same roles (docs/diagrams/README.md).
#      Where a Markdown file shows a diagram, the thing right above the
#      image is the diagram in words: a <details> block whose summary is
#      the image's alt text (the diagram's title), holding the SVG's <desc>
#      word for word. A git host shows a screen reader only the alt text,
#      so this is how such a reader gets the picture, and a desc edited in
#      one place only would tell the two kinds of reader different things.
#      The layer strip at the top of a role README (alt text "Layer: …") is
#      exempt: its alt text says it all.
#   4. Code links. A README hands implementation details to the comments in
#      the code and links straight to them. Such a link names its target
#      twice: a line number for the reader, and a section marker for this
#      check, in the link's title:
#        [Restricted cipher suite](templates/sshd_config.j2#L320 "§doc ssh.ciphers")
#      The code carries the marker in a comment, on the line the link shows:
#        # §doc ssh.ciphers — Restricted cipher suite
#      ("§doc" appears nowhere else, so prose cannot be mistaken for a
#      marker.) Each marker id must exist exactly once in the repository, in
#      the linked file, and the link's #L number must be the marker's line.
#      When code above a marker moves it, --fix rewrites the line numbers,
#      and the path when the marker moved to another file.
#      In a template (.j2) the marker is a Jinja comment at column 0, so it
#      leaves no trace in the rendered file.
#   Code blocks and inline code are skipped: an example link is not a link.
#
# USAGE:
#   python3 ci/check-doc-links.py          (from the repository root)
#   python3 ci/check-doc-links.py --fix    (also correct code-link line numbers)
#   Exit 0: all good. Exit 1: problems, one line each: file:line: message.
# =============================================================================
import html
import os
import re
import subprocess
import sys
import unicodedata
from xml.etree import ElementTree

EXTERNAL = re.compile(r'^(?:[a-z][a-z0-9+.-]*:|//)', re.I)  # http:, mailto:, //host
MD_LINK = re.compile(r'!?\[(?:[^\[\]]|\[[^\]]*\])*\]\(\s*<?([^)\s>]+)>?(?:\s+"[^"]*")?\s*\)')
HTML_LINK = re.compile(r'\b(?:href|src)\s*=\s*"([^"]+)"', re.I)
HTML_ID = re.compile(r'\b(?:id|name)\s*=\s*"([^"]+)"', re.I)
HEADING = re.compile(r'^(#{1,6})\s+(.*?)\s*#*\s*$')
FENCE = re.compile(r'^\s*(```|~~~)')
INLINE_CODE = re.compile(r'(`+)(?:(?!\1).)+?\1')
MARKER_PROBLEMS = []
MARKER = re.compile(r'§doc ([a-z0-9][a-z0-9_.-]*)')
CODE_LINK = re.compile(r'(\]\(\s*<?)([^)\s>#]+)(#L\d+)?(>?\s+"§doc ([a-z0-9][a-z0-9_.-]*)"\s*\))')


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


def svg_desc(svg):
    """The SVG's <desc>, as one line of plain text (None if it has none)."""
    m = re.search(r'<desc[^>]*>(.*?)</desc>', open(svg, encoding='utf-8').read(), re.S)
    return ' '.join(html.unescape(m.group(1)).split()) if m else None


def diagram_words(md_files):
    """Problems with the titled block that must precede each diagram."""
    image = re.compile(r'!\[([^\]]*)\]\(\s*([^)\s]+\.svg)\s*\)')
    problems = []
    for md in md_files:
        with open(md, encoding='utf-8') as f:
            lines = [re.sub(r'^\s*>?\s?', '', l.rstrip('\n')) for l in f]
        in_fence = False
        for i, line in enumerate(lines):
            if FENCE.match(line):
                in_fence = not in_fence
            m = None if in_fence else image.search(line)
            if not m or m.group(1).startswith('Layer:'):
                continue
            svg = os.path.normpath(os.path.join(os.path.dirname(md), m.group(2)))
            if not os.path.isfile(svg) or svg_desc(svg) is None:
                continue   # reported by the link and SVG checks
            before = [l.strip() for l in lines[max(0, i - 40):i]]
            while before and not before[-1]:
                before.pop()
            start = max((k for k, l in enumerate(before) if l == '<details>'), default=None)
            title = f'<summary>{m.group(1)}</summary>'
            if not before or before[-1] != '</details>' or start is None or before[start + 1:start + 2] != [title]:
                problems.append(f'{md}:{i+1}: {m.group(2)} is not preceded by its '
                                f'<details>{title} block (the diagram in words, titled with the alt text)')
                continue
            words = ' '.join(' '.join(before[start + 2:-1]).split())
            if words != svg_desc(svg):
                problems.append(f'{md}:{i+1}: the block above {m.group(2)} differs from the <desc> of {svg}; '
                                'copy the <desc> into it word for word')
    return problems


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


def code_markers():
    """{id: [(path, line)]} for every §doc marker outside Markdown."""
    found = {}
    for path in tracked('*'):
        # A symlink shows another file's markers again (the collector example
        # links the logging role's mailer): only the real file counts.
        if path.endswith('.md') or path.startswith('ci/check-doc-links.py') or os.path.islink(path):
            continue
        try:
            with open(path, encoding='utf-8') as f:
                for n, line in enumerate(f, 1):
                    for mid in MARKER.findall(line):
                        found.setdefault(mid, []).append((path, n))
                        # Ansible renders templates with trim_blocks but not
                        # lstrip_blocks: an indented {# #} line leaves its
                        # spaces on the next line and breaks YAML indentation.
                        if path.endswith('.j2') and line[:1].isspace():
                            MARKER_PROBLEMS.append(f'{path}:{n}: put the §doc marker at column 0 '
                                                   '(an indented Jinja comment shifts the next line)')
        except (UnicodeDecodeError, OSError):
            continue   # binary files
    return found


def check_code_links(md, markers, problems, fix):
    """Check (and with fix, correct) the §doc links of one Markdown file."""
    here = os.path.dirname(md)
    with open(md, encoding='utf-8') as f:
        lines = f.readlines()
    changed = False
    in_fence = False
    for i, line in enumerate(lines):
        if FENCE.match(line):
            in_fence = not in_fence
            continue
        if in_fence:
            continue

        def one(m):
            nonlocal changed
            if m.group(0) not in stripped:   # an example inside `inline code`
                return m.group(0)
            target, frag, mid = m.group(2), m.group(3), m.group(5)
            where = markers.get(mid, [])
            if len(where) != 1:
                problems.append(f'{md}:{i+1}: §doc {mid} is ' +
                                ('in no file' if not where else
                                 'in several places: ' + ', '.join(f'{p}:{n}' for p, n in where)))
                return m.group(0)
            mpath, mline = where[0]
            want = f'#L{mline}'
            moved = os.path.normpath(os.path.join(here, target)) != os.path.normpath(mpath)
            if moved and not fix:
                problems.append(f'{md}:{i+1}: §doc {mid} is in {mpath}, not {target} (run with --fix)')
                return m.group(0)
            if frag == want and not moved:
                return m.group(0)
            if fix:
                # The marker's file and line, relative to this Markdown file:
                # code moved to another file is followed too.
                changed = True
                return m.group(1) + os.path.relpath(mpath, here or '.') + want + m.group(4)
            problems.append(f'{md}:{i+1}: link to §doc {mid} says {frag or "no line"}, '
                            f'the marker is on line {mline} (run with --fix)')
            return m.group(0)

        stripped = INLINE_CODE.sub('', line)
        if '§doc' in stripped:
            lines[i] = CODE_LINK.sub(one, line)
            # A §doc title the pattern did not take is a link it cannot read
            # (a space in the path, say), which would otherwise go unchecked.
            if stripped.count('"§doc ') > len(CODE_LINK.findall(stripped)):
                problems.append(f'{md}:{i+1}: a §doc link here is not a valid link '
                                '(a space in its path?)')
    if changed:
        with open(md, 'w', encoding='utf-8') as f:
            f.writelines(lines)
        print(f'fixed: {md}')


def main():
    fix = '--fix' in sys.argv[1:]
    problems = []
    shown = set()   # files that some Markdown file links to or shows
    markers = code_markers()
    problems.extend(MARKER_PROBLEMS)
    for md in tracked('*.md'):
        check_code_links(md, markers, problems, fix)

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
        try:
            ElementTree.fromstring(text)
        except ElementTree.ParseError as err:
            problems.append(f'{svg}:{err.position[0]}: not well-formed XML ({err}); escape < > & in text as &lt; &gt; &amp;')
            continue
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

    problems += diagram_words(tracked("*.md"))

    for p in problems:
        print(p)
    if problems:
        print(f'FAIL: {len(problems)} documentation problem(s)', file=sys.stderr)
        return 1
    print('OK: all in-repo links and anchors resolve; diagrams are accessible and used')
    return 0


if __name__ == '__main__':
    sys.exit(main())
