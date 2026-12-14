#!/usr/bin/env python3
"""Check that each golden-image installer and its -cis twin differ only in storage.

storage_layout: cis needs the installers to lay out /var, /var/tmp,
/var/log, /var/log/audit and /home as volumes of their own, which only the
installer can do. Each installer in packer/http/ therefore has a twin
(rocky10-ks.cfg and rocky10-ks-cis.cfg, ...) that the Packer builds serve
instead when the deployment's settings ask for cis. Everything but the
partitioning must stay the same in both: a fix made in one and forgotten
in the other would only show when someone builds that layout.

So each file marks its partitioning with two comment lines, containing
">>> storage layout" and "<<< storage layout". Outside them, the twins must
be the same, once the cis file's own name is read as the base file's.

  python3 ci/check-installer-pairs.py          # report differences
  python3 ci/check-installer-pairs.py --fix    # rewrite each -cis file from
                                               # its base, keeping its own block
"""
import pathlib
import sys

ROOT = pathlib.Path(__file__).resolve().parent.parent
HTTP = ROOT / "packer" / "http"

# (base, cis): file paths relative to packer/http/, and the names that are
# allowed to differ (the cis file's name for itself and its folder).
PAIRS = [
    ("rocky10-ks.cfg", "rocky10-ks-cis.cfg"),
    ("debian13-preseed.cfg", "debian13-preseed-cis.cfg"),
    ("ubuntu26-cloud-init/user-data", "ubuntu26-cloud-init-cis/user-data"),
    ("ubuntu26-cloud-init/meta-data", "ubuntu26-cloud-init-cis/meta-data"),
    ("opensuse16-agama.jsonnet", "opensuse16-agama-cis.jsonnet"),
]
BEGIN = ">>> storage layout"
END = "<<< storage layout"


def split(text, name):
    """(outside parts, blocks): the text around and inside each marked block."""
    outside, blocks, cur, inside = [], [], [], False
    for line in text.splitlines(keepends=True):
        if BEGIN in line:
            if inside:
                raise SystemExit(f"{name}: '{BEGIN}' twice without '{END}'")
            cur.append(line)
            outside.append("".join(cur))
            cur, inside = [], True
        elif END in line:
            if not inside:
                raise SystemExit(f"{name}: '{END}' without '{BEGIN}'")
            blocks.append("".join(cur))
            cur, inside = [line], False
        else:
            cur.append(line)
    if inside:
        raise SystemExit(f"{name}: '{BEGIN}' never closed")
    outside.append("".join(cur))
    return outside, blocks


def names(base, cis):
    """Pairs of (cis spelling, base spelling) to treat as the same."""
    out = [(cis, base)]
    b, c = base.split("/")[0], cis.split("/")[0]
    if b != c:
        out.append((c, b))
    return out


def main():
    fix = "--fix" in sys.argv[1:]
    problems = []
    for base, cis in PAIRS:
        bpath, cpath = HTTP / base, HTTP / cis
        btext = bpath.read_text()
        bout, bblocks = split(btext, base)
        if not cpath.exists():
            problems.append(f"packer/http/{cis} is missing (--fix makes it from {base})")
            if fix:
                cpath.parent.mkdir(parents=True, exist_ok=True)
                text = btext
                for c, b in names(base, cis):
                    text = text.replace(b, c) if b in text and c not in text else text
                cpath.write_text(text)
            continue
        ctext = cpath.read_text()
        cout, cblocks = split(ctext, cis)
        if len(bblocks) != len(cblocks):
            problems.append(f"{base} has {len(bblocks)} storage block(s), {cis} {len(cblocks)}")
            continue
        normal = ctext
        for c, b in names(base, cis):
            normal = normal.replace(c, b)
        nout, _ = split(normal, cis)
        if nout != bout:
            problems.append(f"packer/http/{cis} differs from {base} outside its storage block"
                            " (run with --fix to copy the rest from the base file)")
            if fix:
                parts = []
                for i, o in enumerate(bout):
                    for c, b in names(base, cis):
                        o = o.replace(b, c)
                    parts.append(o)
                    if i < len(cblocks):
                        parts.append(cblocks[i])
                cpath.write_text("".join(parts))
    if problems and not fix:
        print("\n".join(problems))
        return 1
    if problems:
        print("fixed:\n  " + "\n  ".join(problems))
    else:
        print("OK: each installer and its -cis twin differ only in their storage blocks")
    return 0


if __name__ == "__main__":
    sys.exit(main())
