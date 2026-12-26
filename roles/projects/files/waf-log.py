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
#        waf-log <project> --request ID [-s SINCE]
#   -n LINES   the last LINES lines shown (default 50)
#   -f         follow new lines
#   -s SINCE   from this time on (default -1d): 2026-10-24, -2h, today ...
#   --blocked  only what the WAF stopped or matched: rule matches, blocks,
#              bans, and requests answered 403, 429 or 444
#   --request  one request, by the Request ID its error page shows: what the
#              WAF logged about it, why it was refused (a ban, a rate or
#              connection limit, ModSecurity rules) and what to change
#
# Every argument is checked against a fixed pattern, and journalctl runs
# with --no-pager: a pager started as root (less) can open a root shell.

import datetime
import json
import os
import pwd
import re
import subprocess
import sys

CONFIG = "/etc/projects/projects.json"
WAF_PROJECT = "bunkerweb"
WAF_CONTAINER = "bunkerweb-bunkerweb-1"
USAGE = "usage: waf-log <project> [-n LINES] [-f] [-s SINCE] [--blocked] | waf-log <project> --request ID [-s SINCE]"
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
    opts = {"name": argv[1], "lines": 50, "follow": False, "since": "-1d", "blocked": False, "request": None}
    args = argv[2:]
    while args:
        opt = args.pop(0)
        val = args.pop(0) if opt in ("-n", "-s", "--request") and args else None
        if opt == "-f":
            opts["follow"] = True
        elif opt == "--blocked":
            opts["blocked"] = True
        elif opt == "--request" and val and re.fullmatch(r"[0-9a-f]{32}", val):
            opts["request"] = val
        elif opt == "-n" and val and re.fullmatch(r"[0-9]{1,6}", val):
            opts["lines"] = int(val)
        elif opt == "-s" and val and re.fullmatch(r"[0-9: -]{1,19}|-?[0-9]{1,5}[smhd]|today|yesterday", val):
            opts["since"] = val
        else:
            fail(USAGE)
    return opts


# Colour on a terminal only, and never with NO_COLOR set (no-color.org):
# refused in red, matched or throttled in yellow, served dimmed.
COLOR = sys.stdout.isatty() and "NO_COLOR" not in os.environ
RED, YELLOW, DIM, BOLD, CYAN = "1;31", "33", "2", "1", "36"


def paint(text, code):
    return "\033[%sm%s\033[0m" % (code, text) if COLOR else text


def status_color(status):
    if status in ("403", "444"):
        return RED
    if status.startswith("4") or status.startswith("5"):
        return YELLOW
    return DIM


# The WAF logs what visitors send it (addresses, request lines, headers), and
# a terminal obeys the escape sequences in it: one can rewrite lines already
# shown, change the window's title or fill the clipboard. journalctl's own
# output escapes them, but the JSON read here holds the text as it was
# written. So colours are dropped, and every other control character (and the
# marks that reverse the direction of text) is shown as its code, \x1b for
# example.
SGR = re.compile(r"\x1b\[[0-9;:]*m")
CONTROL = re.compile("[\x00-\x08\x0a-\x1f\x7f-\x9f\u202a-\u202e\u2066-\u2069\ud800-\udfff]")


def printable(text):
    text = SGR.sub("", text.rstrip("\r\n"))
    return CONTROL.sub(lambda m: "\\x%02x" % ord(m.group()) if ord(m.group()) < 256
                       else "\\u%04x" % ord(m.group()), text)


def record(raw):
    """One journal entry as (time, message). The time is journald's own, in
    this server's time zone, the one -s reads: BunkerWeb's logs carry the
    container's (UTC), which would not match it."""
    try:
        entry = json.loads(raw)
        when = datetime.datetime.fromtimestamp(int(entry["__REALTIME_TIMESTAMP"]) / 1e6)
        msg = entry.get("MESSAGE")
    except (ValueError, KeyError, TypeError):
        return None
    if isinstance(msg, list):  # journald hands non-UTF-8 text over as bytes
        msg = bytes(msg).decode("utf-8", "replace")
    elif not isinstance(msg, str):  # no message at all
        msg = ""
    return when, printable(msg)


def stamp(when):
    """2026-10-24 16:39:03, the format -s takes."""
    return when.strftime("%Y-%m-%d %H:%M:%S")


def describe(rec, names, blocked_only):
    """The line as shown, or None when it is not about the project's sites."""
    when, line = rec
    m = ACCESS.match(line)
    if m:
        host, client, _logged, request, status = m.groups()
        if host not in names or (blocked_only and status not in BLOCKED_STATUS):
            return None
        if status_color(status) == DIM:  # served: the whole line dimmed
            return paint("%s  %-15s %s  %s" % (stamp(when), client, status, request), DIM)
        return "%s  %-15s %s  %s" % (paint(stamp(when), DIM), client, paint(status, status_color(status)), request)
    m = ERROR.match(line)
    if not m:
        return None
    _logged, level, msg = m.groups()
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
            return "%s  %-15s %s %s  by %s  request %s" % (
                paint(stamp(when), DIM), client, paint("BLOCKED " + (code.group(1) if code else ""), RED),
                uri, why, f.get("unique_id", "?"))
        if rid in EVALUATION:
            return None
        # The field the rule matched (ARGS:q, REQUEST_HEADERS:User-Agent):
        # what an exclusion for one field names.
        within = re.search(r"within ([A-Z_]+(?::[^: ]+)?)", f.get("data", ""))
        against = re.search(r"against variable `([A-Z_]+(?::[^' ]+)?)", msg)
        target = (within or against).group(1) if (within or against) else "-"
        return "%s  %-15s %s  %s  %s  \"%s\"  request %s" % (
            paint(stamp(when), DIM), client, paint("rule " + rid, YELLOW), uri, target,
            f.get("msg", ""), f.get("unique_id", "?"))
    if blocked_only and level not in ("warn", "error", "crit", "alert", "emerg"):
        return None
    msg = re.sub(r", client: .*$", "", msg)
    code = RED if re.search(r"is banned|denied access", msg) else YELLOW if level == "warn" else None
    text = "%s: %s" % (level, msg)
    return "%s  %-15s %s" % (paint(stamp(when), DIM), client, paint(text, code) if code else text)


# §doc projects.waf-request — One refused request, explained
# The 403 page shows a Request ID; the access log line carries it, and so do
# ModSecurity's lines (unique_id). The WAF's other reasons (a ban, a rate or
# connection limit) are logged for the same client, request line and second.
# Each reason comes with what to change, in this order of likelihood.
BAN = re.compile(r"IP (\S+) is banned with reason (.+?) \(([0-9.]+)s remaining\)")
BAN_EVENT = re.compile(r"\[BADBEHAVIOR\] IP (\S+) is banned for (\d+)s \((\d+)/(\d+)\) on server (\S+)")
RATE = re.compile(r"is limited for URL (\S+) \(current rate = (\S+) and max rate = (\S+)\)")


def explain(records, names, request_id, project):
    access = None
    for when, line in records:
        m = ACCESS.match(line)
        if m and m.group(1) in names and line.split(" ", 4)[3] == request_id:
            access, at_time = m, when
            break
    if not access:
        print("No request %s on this project's sites in that time (try -s -7d)." % request_id)
        return
    host, client, _logged, request, status = access.groups()
    path = request.split(" ")[1].split("?")[0] if " " in request else "/"
    at = stamp(at_time)
    print("Request %s\n  %s  %s  %s  answered %s\n" % (request_id, at, client, request, status))
    related, ban_event = [], None
    for when, line in records:
        m = ERROR.match(line)
        if not m:
            continue
        msg = m.group(3)
        e = BAN_EVENT.search(msg)
        if e and e.group(1) == client and e.group(5) in names and when <= at_time:
            ban_event = (when, e)
        # ModSecurity's lines carry its own transaction ID, which need not be
        # the Request ID the error page shows: they are matched by client,
        # path and time too, like the WAF's other lines, logged as the request
        # was handled, a moment before its access line.
        near = abs((when - at_time).total_seconds()) <= 2
        from_client = ("client: %s," % client) in msg or ("[client %s]" % client) in msg
        if ("unique_id \"%s\"" % request_id) in msg:
            related.append(msg)
        elif near and from_client and ('request: "%s"' % request) in msg:
            related.append(msg)
        elif near and from_client and "ModSecurity:" in msg and ('[uri "%s"]' % path) in msg:
            related.append(msg)
    reasons = 0
    for msg in related:
        b = BAN.search(msg)
        if b:
            reasons += 1
            hours = float(b.group(3)) / 3600
            print(paint("Why:", RED) + (" the address %s is BANNED on this site (%s), %.1f more hours." % (client, b.group(2), hours)))
            if ban_event:
                t, e = ban_event
                print("  The ban began %s: %s error answers in a minute, the limit being %s." % (
                    stamp(t), e.group(3), e.group(4)))
                # From a little before: the errors that led to it came first.
                print("  See which: " + paint("sudo waf-log %s --blocked -s \"%s\"" % (
                    project, stamp(t - datetime.timedelta(minutes=3))[:16]), CYAN))
            print("  Lift it:   " + paint("sudo waf-unban %s %s" % (project, client), CYAN))
            print("  It comes back unless the errors stop: a page loading many files at once can")
            print("  trip the rate limit (its 429 answers count as errors), a broken link 404s.")
            break
    for msg in related:
        r = RATE.search(msg)
        if r:
            reasons += 1
            print(paint("Why:", RED) + (" the RATE LIMIT for %s: %s from this address, %s allowed." % (r.group(1), r.group(2), r.group(3))))
            print("  Raise it for the site (its waf.settings, or the project's labels):")
            print("    LIMIT_REQ_RATE: \"20r/s\"            # every URL")
            print("    LIMIT_REQ_URL_1: \"^/the/path$\"     # or one path, with its own")
            print("    LIMIT_REQ_RATE_1: \"5r/s\"")
            break
    for msg in related:
        if "limiting connections by zone" in msg:
            reasons += 1
            zone = "LIMIT_CONN_MAX_HTTP2" if "v2" in msg else "LIMIT_CONN_MAX_HTTP1"
            print(paint("Why:", RED) + (" too many REQUESTS AT ONCE from this address (%s)." % zone))
            print("  Raise it for the site: %s: \"200\" (in its waf.settings or labels)." % zone)
            break
    rules = []
    for msg in related:
        if "ModSecurity:" not in msg:
            continue
        f = dict(FIELD.findall(msg))
        rid = f.get("id", "?")
        if rid in EVALUATION:
            continue
        within = re.search(r"within ([A-Z_]+(?::[^: ]+)?)", f.get("data", ""))
        against = re.search(r"against variable `([A-Z_]+(?::[^' ]+)?)", msg)
        target = (within or against).group(1) if (within or against) else ""
        rules.append((rid, target, f.get("msg", ""), f.get("uri", request.split(" ")[1] if " " in request else "/")))
    if rules:
        reasons += 1
        print(paint("Why:", RED) + (" MODSECURITY rules matched this request (the Core Rule Set blocks on their"))
        print("  sum, so each one listed adds to it):")
        for rid, target, text, _uri in rules:
            print("    rule %s  %s  \"%s\"" % (rid, target or "-", text))
        uri = rules[0][3].split("?")[0]
        ids = " ".join(sorted({r[0] for r in rules}))
        print("  If the request was a real visitor's (a false positive), exclude those rules for")
        print("  this path only, in the site's waf.settings (a superuser) or the project's")
        print("  bunkerweb.CUSTOM_CONF_MODSEC_<name> label; the id 1000001 must be unique:")
        print("    CUSTOM_CONF_MODSEC_EXCEPTION1: >-")
        print("      SecRule REQUEST_FILENAME \"@beginsWith %s\"" % uri)
        print("      \"id:1000001,phase:1,pass,nolog,%s\"" % ",".join("ctl:ruleRemoveById=" + i for i in ids.split()))
        if all(r[1] for r in rules):
            print("  Narrower, the one field only (rule;field):")
            print("      \"id:1000001,phase:1,pass,nolog,%s\"" % ",".join(
                "ctl:ruleRemoveTargetById=%s;%s" % (r[0], r[1]) for r in rules))
        print("  If it was an attack, leave it: the WAF did its job.")
    if not reasons:
        if status in ("302", "303") and "/challenge" in request:
            print(paint("Why:", RED) + (" the antibot CHALLENGE (USE_ANTIBOT): a browser passes it by itself."))
        elif status in BLOCKED_STATUS:
            print(paint("Why:", RED) + (" the WAF refused it without a reason this tool recognises. Its lines:"))
            for msg in related:
                print("  " + re.sub(r", client: .*$", "", msg))
            if not related:
                print("  (none: the application itself may have answered %s)" % status)
        else:
            print("Not refused by the WAF: the site answered %s." % status)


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

    # --all: without it, JSON output replaces a message over 4 KB with null,
    # and ModSecurity's lines about a long request are longer than that.
    cmd = ["/usr/bin/journalctl", "--no-pager", "--all", "--output", "json",
           "--output-fields", "MESSAGE",
           "_UID=%d" % uid, "CONTAINER_NAME=" + WAF_CONTAINER]
    if not opts["request"]:
        print("WAF lines for %s (%s):" % (opts["name"], " ".join(sorted(names))), flush=True)
    if opts["follow"]:
        proc = subprocess.Popen(cmd + ["--follow", "--lines", "0"], stdout=subprocess.PIPE,
                                text=True, errors="replace", env=ENV)
        try:
            for raw in proc.stdout:
                rec = record(raw)
                out = describe(rec, names, opts["blocked"]) if rec else None
                if out:
                    print(out, flush=True)
        except KeyboardInterrupt:
            proc.terminate()
        return
    res = subprocess.run(cmd + ["--since", opts["since"]], capture_output=True, text=True,
                         errors="replace", env=ENV, check=False)
    records = [r for r in (record(raw) for raw in res.stdout.splitlines()) if r]
    if opts["request"]:
        explain(records, names, opts["request"], opts["name"])
        return
    shown = [o for o in (describe(rec, names, opts["blocked"]) for rec in records) if o]
    for out in shown[-opts["lines"]:]:
        print(out)
    if not shown:
        print("  (nothing since %s)" % opts["since"])


if __name__ == "__main__":
    main(sys.argv)
