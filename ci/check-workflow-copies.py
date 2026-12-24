#!/usr/bin/env python3
"""Check that the Gitea workflows are copies of the Forgejo ones.

Forgejo reads .forgejo/workflows/ and Gitea reads .gitea/workflows/, and both
run the same act_runner syntax, so each Gitea workflow is its Forgejo file
with two differences only:

    a header line saying it is a copy (and of which file)
    "Gitea Actions" where the Forgejo file says "Forgejo Actions"

Kept by hand, the copies drifted: by December 2026 the Gitea lint job had
lost two checks and the samples' checkout, and its Molecule job four
scenarios. This check builds each expected copy from the Forgejo file and
compares; `--fix` writes the copies.

Every file under .forgejo/workflows/ must have its copy, and .gitea/workflows/
must hold nothing else. Standard library only.
"""

import difflib
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
FORGEJO = ROOT / ".forgejo" / "workflows"
GITEA = ROOT / ".gitea" / "workflows"


def gitea_copy(name: str, text: str) -> str:
    """The Gitea workflow made from the Forgejo workflow `name`."""
    lines = text.splitlines(keepends=True)
    # The YAML document marker stays first; the copy notice follows it.
    if not lines or lines[0].rstrip("\n") != "---":
        raise ValueError(f".forgejo/workflows/{name} does not start with ---")
    notice = (
        f"# This file is identical to .forgejo/workflows/{name} "
        "— keep them in sync.\n"
        "# (ci/check-workflow-copies.py checks it; --fix rewrites it.)\n"
        "#\n"
    )
    body = "".join(lines[1:]).replace("Forgejo Actions", "Gitea Actions")
    return lines[0] + notice + body


def main() -> int:
    fix = "--fix" in sys.argv[1:]
    problems = []
    expected = {}
    for path in sorted(FORGEJO.glob("*.yml")):
        expected[path.name] = gitea_copy(path.name, path.read_text())

    for name, want in expected.items():
        target = GITEA / name
        have = target.read_text() if target.exists() else None
        if have == want:
            continue
        if fix:
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_text(want)
            print(f"FIXED: .gitea/workflows/{name}")
            continue
        if have is None:
            problems.append(f".gitea/workflows/{name} is missing")
            continue
        diff = difflib.unified_diff(
            want.splitlines(keepends=True),
            have.splitlines(keepends=True),
            f"expected (from .forgejo/workflows/{name})",
            f".gitea/workflows/{name}",
            n=1,
        )
        problems.append("".join(list(diff)[:40]).rstrip("\n"))

    for path in sorted(GITEA.glob("*")):
        if path.name not in expected:
            problems.append(
                f".gitea/workflows/{path.name} has no .forgejo/workflows/ original"
            )

    if problems:
        for problem in problems:
            print(f"ERROR: {problem}")
        print(
            "Change the Forgejo workflow, then run "
            "`python3 ci/check-workflow-copies.py --fix` to rewrite the Gitea copies."
        )
        return 1
    if not fix:
        print(f"OK: the {len(expected)} Gitea workflows are copies of the Forgejo ones")
    return 0


if __name__ == "__main__":
    sys.exit(main())
