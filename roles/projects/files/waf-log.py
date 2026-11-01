#!/usr/bin/python3 -I
# /usr/local/sbin/waf-log
# Managed by Ansible (projects role) — do not edit manually.
#
# §doc projects.waf-log — What the WAF did with a project's requests
# Shows a project's project-admins (scoped sudo rule, users role) and
# superusers the WAF's lines for that project's sites only: each request
# (the access log), and every ModSecurity rule a request matched, with the
# rule ID, the field and the message a rule exclusion needs, and whether
# the request was blocked.
#
# The WAF (BunkerWeb) serves every site on the host and logs to the system
# journal as its own account, ct-bunkerweb, which project-admins cannot read.
# This helper runs as root, reads only the WAF container's entries written
# by that account (journald sets _UID itself, so no other account can add
# lines), and keeps only lines about the project's own host names
# (waf_server_names in projects.json): an access line that starts with one,
# or an error line nginx tags "server: <name>". ModSecurity's audit-log
# sections (raw request headers and bodies, cookies included) are never
# shown.
#
# Usage: waf-log <project> [-n LINES] [-f] [-s SINCE] [--blocked]
#   -n LINES   the last LINES lines shown (default 50)
#   -f         follow new lines
#   -s SINCE   from this time on (default -1d): 2026-10-24, -2h, today ...
#   --blocked  only what the WAF stopped or matched: rule matches, blocks,
#              bans, and requests answered 403, 429 or 444
#
# Every argument is checked against a fixed pattern, and journalctl runs
# with --no-pager: a pager started as root (less) can open a root shell.

import datetime
import json
import pwd
import re
import subprocess
import sys

CONFIG = "/etc/projects/projects.json"
WAF_PROJECT = "bunkerweb"
WAF_CONTAINER = "bunkerweb-bunkerweb-1"
USAGE = "usage: waf-log <project> [-n LINES] [-f] [-s SINCE] [--blocked]"
ENV = {"PATH": "/usr/bin:/bin", "SYSTEMD_PAGER": "", "PAGER": "cat", "LANG": "C.UTF-8"}

# nginx's error log: "2026/10/24 16:39:03 [warn] 313#313: *1565 <message>"
ERROR = re.compile(r"^(\d{4}/\d\d/\d\d \d\d:\d\d:\d\d) \[(\w+)\] \d+#\d+: (?:\*\d+ )?(.*)$")
# BunkerWeb's access log: "<host> <client> - <id> - [date] "<request>" <status> ..."
ACCESS = re.compile(r'^(\S+) (\S+) \S+ \S+ \S+ \[([^\]]+)\] "([^"]*)" (\d{3}) ')
FIELD = re.compile(r'\[(\w+) "((?:[^"\\]|\\.)*)"\]')
# Rules that sum up, rather than detect: the anomaly-score evaluation.
EVALUATION = {"949110", "959100", "980170", "980130"}
BLOCKED_STATUS = {"403", "429", "444"}


def fail(msg):
    print(msg, file=sys.stderr)
    sys.exit(2)


def parse_args(argv):
    if len(argv) < 2:
        fail(USAGE)
    opts = {"name": argv[1], "lines": 50, "follow": False, "since": "-1d", "blocked": False}
    args = argv[2:]
    while args:
        opt = args.pop(0)
        val = args.pop(0) if opt in ("-n", "-s") and args else None
        if opt == "-f":
            opts["follow"] = True
        elif opt == "--blocked":
            opts["blocked"] = True
        elif opt == "-n" and val and re.fullmatch(r"[0-9]{1,6}", val):
            opts["lines"] = int(val)
        elif opt == "-s" and val and re.fullmatch(r"[0-9: -]{1,19}|-?[0-9]{1,5}[smhd]|today|yesterday", val):
            opts["since"] = val
        else:
            fail(USAGE)
    return opts


def stamp(when):
    """Both logs' times as one format: 2026-10-24 16:39:03."""
    for fmt in ("%Y/%m/%d %H:%M:%S", "%d/%b/%Y:%H:%M:%S %z"):
        try:
            return datetime.datetime.strptime(when, fmt).strftime("%Y-%m-%d %H:%M:%S")
        except ValueError:
            continue
    return when


def describe(line, names, blocked_only):
    """The line as shown, or None when it is not about the project's sites."""
    m = ACCESS.match(line)
    if m:
        host, client, when, request, status = m.groups()
        if host not in names or (blocked_only and status not in BLOCKED_STATUS):
            return None
        return "%s  %-15s %s  %s" % (stamp(when), client, status, request)
    m = ERROR.match(line)
    if not m:
        return None
    when, level, msg = m.groups()
    server = re.search(r", server: ([^,]+)", msg)
    if not server or server.group(1) not in names:
        return None
    client = (re.search(r", client: ([^,]+)", msg) or re.search(r"\[client ([^\]]+)\]", msg))
    client = client.group(1) if client else "-"
    if "ModSecurity:" in msg:
        f = dict(FIELD.findall(msg))
        rid, uri = f.get("id", "?"), f.get("uri", "?")
        if "Access denied" in msg:
            # The CRS blocks on the sum of the rules a request matched (the
            # anomaly score); the rule lines with the same request ID above
            # are the ones to look at.
            code = re.search(r"Access denied with code (\d+)", msg)
            why = ("the rules above together" if rid in EVALUATION else "rule " + rid)
            return "%s  %-15s BLOCKED %s %s  by %s  request %s" % (
                stamp(when), client, code.group(1) if code else "", uri, why, f.get("unique_id", "?"))
        if rid in EVALUATION:
            return None
        # The field the rule matched (ARGS:q, REQUEST_HEADERS:User-Agent):
        # what an exclusion for one field names.
        within = re.search(r"within ([A-Z_]+(?::[^: ]+)?)", f.get("data", ""))
        against = re.search(r"against variable `([A-Z_]+(?::[^' ]+)?)", msg)
        target = (within or against).group(1) if (within or against) else "-"
        return "%s  %-15s rule %s  %s  %s  \"%s\"  request %s" % (
            stamp(when), client, rid, uri, target, f.get("msg", ""), f.get("unique_id", "?"))
    if blocked_only and level not in ("warn", "error", "crit", "alert", "emerg"):
        return None
    msg = re.sub(r", client: .*$", "", msg)
    return "%s  %-15s %s: %s" % (stamp(when), client, level, msg)


def main(argv):
    opts = parse_args(argv)
    try:
        with open(CONFIG, encoding="utf-8") as f:
            projects = json.load(f)["projects"]
    except (OSError, ValueError):
        fail("no projects on this host")
    if WAF_PROJECT not in projects:
        fail("this host runs no WAF (no projects entry has a waf: section)")
    p = projects.get(opts["name"])
    if p is None:
        fail("unknown project: %s" % opts["name"])
    names = set(p.get("waf_server_names") or [])
    if not names:
        fail("project %s has no WAF site (no waf: section)" % opts["name"])
    uid = pwd.getpwnam(projects[WAF_PROJECT]["account"]).pw_uid

    cmd = ["/usr/bin/journalctl", "--no-pager", "--output", "cat",
           "_UID=%d" % uid, "CONTAINER_NAME=" + WAF_CONTAINER]
    print("WAF lines for %s (%s):" % (opts["name"], " ".join(sorted(names))), flush=True)
    if opts["follow"]:
        proc = subprocess.Popen(cmd + ["--follow", "--lines", "0"], stdout=subprocess.PIPE,
                                text=True, errors="replace", env=ENV)
        try:
            for line in proc.stdout:
                out = describe(line.rstrip("\n"), names, opts["blocked"])
                if out:
                    print(out, flush=True)
        except KeyboardInterrupt:
            proc.terminate()
        return
    res = subprocess.run(cmd + ["--since", opts["since"]], capture_output=True, text=True,
                         errors="replace", env=ENV, check=False)
    shown = [o for o in (describe(line, names, opts["blocked"]) for line in res.stdout.splitlines()) if o]
    for out in shown[-opts["lines"]:]:
        print(out)
    if not shown:
        print("  (nothing since %s)" % opts["since"])


if __name__ == "__main__":
    main(sys.argv)
