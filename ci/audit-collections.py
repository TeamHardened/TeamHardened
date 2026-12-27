#!/usr/bin/env python3
"""audit-collections.py — the installed Ansible collections are the pinned ones.

requirements.yml pins each collection to a commit, and names the collection
and its release in a comment for people and for Renovate. This compares that
comment with what the commit really installed, so a pin whose comment says
one release and whose commit is another is found. Run it after
`ansible-galaxy collection install -r requirements.yml`. Every CI system's
weekly scan runs it too.
"""
import json
import re
import subprocess
import sys

PIN = re.compile(r"^    version: [0-9a-f]{40} # (?P<name>\S+) v?(?P<release>\S+)$", re.M)

with open("requirements.yml", encoding="utf-8") as f:
    text = f.read()
pins = {m["name"]: m["release"] for m in PIN.finditer(text)}
if not pins or len(pins) != len(re.findall(r"^  - ", text, re.M)):
    sys.exit("requirements.yml: every collection needs `version: <commit> # <collection> <release>`")

listed = json.loads(subprocess.check_output(
    ["ansible-galaxy", "collection", "list", "--format", "json"], text=True))
installed = {}
for collections in listed.values():
    for name, info in collections.items():
        # The first path wins, as it does for Ansible itself.
        installed.setdefault(name, info.get("version", "unknown"))

wrong = 0
print(f"{'Collection':<42} {'Pinned':<12} {'Installed':<12} Status")
for name, release in pins.items():
    have = installed.get(name, "-")
    status = "OK" if have == release else "MISSING" if have == "-" else "DIFFERENT"
    wrong += status != "OK"
    print(f"{name:<42} {release:<12} {have:<12} {status}")
if wrong:
    sys.exit("Install the pinned ones: ansible-galaxy collection install --force -r requirements.yml . "
             "If one still differs, its commit and its comment in requirements.yml do not match.")
