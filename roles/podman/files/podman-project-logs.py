#!/usr/bin/python3 -I
# /usr/local/sbin/podman-project-logs
# Managed by Ansible (podman role) — do not edit manually.
#
# §doc podman.logs — Reading a project's logs safely
# Shows a project's container logs to its project-admins (scoped sudo rule,
# users role) and superusers.
#
# Why not `sudo -u ct-<project> podman logs`: container output goes to the
# systemd journal (log_driver journald), and the project accounts are system
# accounts, whose entries land in the SYSTEM journal, which only root and
# the systemd-journal group may read. Adding the accounts to that group
# would let every project read every log on the host. This helper runs as
# root and shows only the entries written by ONE project's account
# (_UID=<account>).
#
# Usage: podman-project-logs <project> [-n LINES] [-f] [-c CONTAINER] [-s SINCE]
#
# Every argument is checked against a fixed pattern, and journalctl always
# runs with --no-pager: a pager started as root (less) can open a root shell
# with "!sh".

import json
import os
import pwd
import re
import sys

CONFIG = "/etc/podman-host/projects.json"
USAGE = "usage: podman-project-logs <project> [-n LINES] [-f] [-c CONTAINER] [-s SINCE]"


def fail(msg):
    print(msg, file=sys.stderr)
    sys.exit(2)


def main(argv):
    if len(argv) < 2:
        fail(USAGE)
    name = argv[1]
    with open(CONFIG, encoding="utf-8") as f:
        projects = json.load(f)["projects"]
    if name not in projects:
        fail("unknown project: %s" % name)
    uid = pwd.getpwnam(projects[name]["account"]).pw_uid

    cmd = ["journalctl", "--no-pager", "--output", "short-iso", "_UID=%d" % uid, "--lines", "100"]
    args = argv[2:]
    while args:
        opt = args.pop(0)
        val = args.pop(0) if opt in ("-n", "-c", "-s") and args else None
        if opt == "-f":
            cmd.append("--follow")
        elif opt == "-n" and val and re.fullmatch(r"[0-9]{1,6}", val):
            cmd[cmd.index("--lines") + 1] = val
        elif opt == "-c" and val and re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_.-]{0,127}", val):
            cmd.append("CONTAINER_NAME=" + val)
        elif opt == "-s" and val and re.fullmatch(r"[0-9: -]{1,19}|-?[0-9]{1,5}[smhd]|today|yesterday", val):
            cmd += ["--since", val]
        else:
            fail(USAGE)
    env = {"PATH": "/usr/bin:/bin", "SYSTEMD_PAGER": "", "PAGER": "cat", "LANG": "C.UTF-8"}
    os.execve("/usr/bin/journalctl", cmd, env)


if __name__ == "__main__":
    main(sys.argv)
