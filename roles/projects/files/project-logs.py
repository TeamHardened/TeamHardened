#!/usr/bin/python3 -I
# /usr/local/sbin/project-logs
# Managed by Ansible (projects role) — do not edit manually.
#
# §doc projects.logs — Reading a project's logs safely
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
# Usage: project-logs <project> [-n LINES] [-f] [-c CONTAINER] [-s SINCE]
#
# Each line: the time in this server's time zone (the one -s reads, as in
# waf-log), the container (or the program, for the engine's own lines), and
# the message. On a terminal (and without NO_COLOR, no-color.org) it is
# coloured: the time dimmed, the container in cyan, and the message red or
# yellow when it reads like an error or a warning (by the journal's
# priority, or by words such as "error" or "warning": a container's own
# output mostly comes with one priority).
#
# Every argument is checked against a fixed pattern, and journalctl always
# runs with --no-pager: a pager started as root (less) can open a root shell
# with "!sh".

import datetime
import json
import os
import pwd
import re
import subprocess
import sys

CONFIG = "/etc/projects/projects.json"
USAGE = "usage: project-logs <project> [-n LINES] [-f] [-c CONTAINER] [-s SINCE]"


def fail(msg):
    print(msg, file=sys.stderr)
    sys.exit(2)


ERROR_WORDS = re.compile(r"\b(error|err|fatal|critical|crit|emerg|alert|exception|traceback|panic|failed)\b", re.I)
WARN_WORDS = re.compile(r"\b(warn|warning|deprecated|unhealthy)\b", re.I)


COLOR = sys.stdout.isatty() and "NO_COLOR" not in os.environ


def paint(text, code):
    return "\033[%sm%s\033[0m" % (code, text) if COLOR else text


# A container's output is whatever its visitors make it log, and a terminal
# obeys the escape sequences in it: one can rewrite lines already shown,
# change the window's title or fill the clipboard. journalctl's own output
# escapes them, but the JSON read here holds the text as it was written. So
# colours are dropped, and every other control character (and the marks that
# reverse the direction of text) is shown as its code, \x1b for example.
SGR = re.compile(r"\x1b\[[0-9;:]*m")
CONTROL = re.compile("[\x00-\x08\x0a-\x1f\x7f-\x9f\u202a-\u202e\u2066-\u2069\ud800-\udfff]")


def printable(text):
    text = SGR.sub("", text.rstrip("\r\n"))
    return CONTROL.sub(lambda m: "\\x%02x" % ord(m.group()) if ord(m.group()) < 256
                       else "\\u%04x" % ord(m.group()), text)


def show(raw):
    """One journal entry (JSON) as a line, or None."""
    try:
        e = json.loads(raw)
        when = datetime.datetime.fromtimestamp(int(e["__REALTIME_TIMESTAMP"]) / 1e6)
    except (ValueError, KeyError, TypeError):
        return None
    msg = e.get("MESSAGE")
    if isinstance(msg, list):  # journald hands non-UTF-8 text over as bytes
        msg = bytes(msg).decode("utf-8", "replace")
    elif not isinstance(msg, str):  # no message at all
        msg = ""
    msg = printable(msg)
    who = printable(str(e.get("CONTAINER_NAME") or e.get("SYSLOG_IDENTIFIER") or "-"))
    prio = int(e.get("PRIORITY", 6)) if str(e.get("PRIORITY", "6")).isdigit() else 6
    if prio <= 3 or ERROR_WORDS.search(msg):
        msg = paint(msg, "1;31")
    elif prio == 4 or WARN_WORDS.search(msg):
        msg = paint(msg, "33")
    return "%s  %s  %s" % (paint(when.strftime("%Y-%m-%d %H:%M:%S"), "2"), paint(who, "36"), msg)


def main(argv):
    if len(argv) < 2:
        fail(USAGE)
    name = argv[1]
    with open(CONFIG, encoding="utf-8") as f:
        projects = json.load(f)["projects"]
    if name not in projects:
        fail("unknown project: %s" % name)
    uid = pwd.getpwnam(projects[name]["account"]).pw_uid

    # --all: without it, JSON output replaces a message over 4 KB with null.
    cmd = ["journalctl", "--no-pager", "--all", "--output", "json", "_UID=%d" % uid, "--lines", "100"]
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
    proc = subprocess.Popen(cmd, stdout=subprocess.PIPE, text=True, errors="replace", env=env)
    try:
        for raw in proc.stdout:
            line = show(raw)
            if line:
                print(line, flush=True)
    except KeyboardInterrupt:
        proc.terminate()


if __name__ == "__main__":
    main(sys.argv)
