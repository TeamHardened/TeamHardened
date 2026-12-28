#!/usr/bin/env python3
# Managed by Ansible (projects role) — do not edit manually.
# §doc projects.log-alerts — Alerts from a project's log
"""Raise alerts from the log of projects that ask for them (log_alerts).

Run by projects-log-alerts.timer every minute, as root. For each project in
/etc/projects/projects.json with `log_alerts`, it reads the journal lines its
account wrote since the last run (journalctl --cursor-file, matched on the
account's UID: journald sets _UID itself, so another account cannot write
lines that raise this project's alerts). A line that is a JSON object with
the project's `source_field` (Cowrie's src_ip, OpenCanary's src_host) is one
event from that address.

  mode: immediate   one alert per run for addresses not alerted on in the
                    last 24 hours: a tripwire, where any touch matters
  mode: digest      one summary a day: a public honeypot, touched all day
  mode: report      one alert per line the project writes as its own report:
                    a JSON object with "summary" (the alert's subject) and,
                    if given, "severity" (one of host-alert's: info, notice,
                    warning, err, crit) and "detail"; such as the Headscale
                    sample's watch, on a change to who may reach what. At
                    most MAX_REPORTS a run; the rest in one alert that says
                    how many

Every alert goes through host-alert (the one alert path). The email carries
the summary; the report with the events is kept root-only.
"""

import json
import os
import pwd
import subprocess
import sys
import time

CONFIG = "/etc/projects/projects.json"
STATE_DIR = "/var/lib/project-log-alerts"
QUIET = 24 * 3600  # an address alerted on is not repeated for a day (immediate)
DIGEST = 24 * 3600  # one digest a day
MAX_LINES = 20  # addresses listed in a report
MAX_REPORTS = 10  # report-mode alerts a run: a project cannot flood the mailbox
SEVERITIES = ("info", "notice", "warning", "err", "crit")  # host-alert's


def load(path, default):
    try:
        with open(path, encoding="utf-8") as f:
            return json.load(f)
    except (OSError, ValueError):
        return default


def save(path, data):
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(data, f)
    os.replace(tmp, path)


def json_lines(uid, cursor_file):
    """Each new journal line of the account that is a JSON object.

    --all: without it, JSON output replaces a message over 4 KB with null,
    so an attacker who tried a very long user name raised no alert."""
    res = subprocess.run(
        ["journalctl", "--no-pager", "-q", "--all", "-o", "json", "_UID=%d" % uid,
         "--cursor-file", cursor_file],
        capture_output=True, text=True, check=False)
    for line in res.stdout.splitlines():
        try:
            entry = json.loads(line)
        except ValueError:
            continue
        msg = entry.get("MESSAGE")
        if isinstance(msg, list):  # journald hands text with control characters over as bytes
            msg = bytes(msg).decode("utf-8", "replace")
        if not isinstance(msg, str) or not msg.startswith("{"):
            continue  # not one of the project's JSON events
        try:
            event = json.loads(msg)
        except ValueError:
            continue
        if isinstance(event, dict):
            yield event


def events(uid, cursor_file, field):
    """(address, short description) of each new event of the account."""
    for event in json_lines(uid, cursor_file):
        src = event.get(field)
        if not src or not isinstance(src, str):
            continue
        kind = event.get("eventid") or event.get("logtype") or "event"
        yield src[:64], str(kind)[:64]


def alert(name, severity, subject, lines):
    report = "\n".join(lines) + "\n"
    subprocess.run(
        ["/usr/local/sbin/host-alert", "--tag", "project-" + name,
         "--severity", severity, "--subject", subject],
        input=report, text=True, check=False)


def summary(sources):
    top = sorted(sources.items(), key=lambda kv: -kv[1]["count"])[:MAX_LINES]
    return ["  %-39s %6d events  (%s)" % (src, v["count"], ", ".join(sorted(v["kinds"])[:5]))
            for src, v in top]


def printable(text, limit):
    """A project's own text, without control characters, for a subject."""
    return "".join(c if c.isprintable() else " " for c in str(text))[:limit]


def run_reports(name, uid):
    """mode: report — each report line is an alert, up to MAX_REPORTS."""
    reports = [e for e in json_lines(uid, os.path.join(STATE_DIR, name + ".cursor"))
               if isinstance(e.get("summary"), str) and e["summary"].strip()]
    for e in reports[:MAX_REPORTS]:
        severity = e.get("severity") if e.get("severity") in SEVERITIES else "warning"
        detail = json.dumps(e.get("detail"), indent=2, sort_keys=True, default=str)[:4000]
        alert(name, severity, printable(name + ": " + e["summary"], 120),
              ["Project %s reported:" % name, "", "  " + printable(e["summary"], 300), "",
               printable(detail, 4000) if e.get("detail") is not None else "(no detail)",
               "", "Its log: sudo project-logs %s" % name])
    if len(reports) > MAX_REPORTS:
        alert(name, "warning", "%s: %d more reports" % (name, len(reports) - MAX_REPORTS),
              ["Project %s reported %d more changes in one minute than are sent one by one." % (name, len(reports) - MAX_REPORTS),
               "", "Every one: sudo project-logs %s" % name])


def run_project(name, project, now):
    cfg = project.get("log_alerts") or {}
    mode = cfg.get("mode")
    field = cfg.get("source_field")
    if mode not in ("immediate", "digest", "report") or (mode != "report" and not field):
        return
    try:
        uid = pwd.getpwnam(project["account"]).pw_uid
    except KeyError:
        return  # the account is not created yet
    if mode == "report":
        run_reports(name, uid)
        return
    state_path = os.path.join(STATE_DIR, name + ".json")
    state = load(state_path, {})
    seen = {}
    for src, kind in events(uid, os.path.join(STATE_DIR, name + ".cursor"), field):
        v = seen.setdefault(src, {"count": 0, "kinds": set()})
        v["count"] += 1
        v["kinds"].add(kind)

    if mode == "immediate":
        alerted = {s: t for s, t in state.get("alerted", {}).items() if now - t < QUIET}
        new = {s: v for s, v in seen.items() if s not in alerted}
        if new:
            alert(name, "warning",
                  "%s touched by %d new address%s" % (name, len(new), "" if len(new) == 1 else "es"),
                  ["Project %s (a honeypot: nobody legitimate uses it) was touched by:" % name, ""]
                  + summary(new)
                  + ["", "Every event: sudo project-logs %s" % name])
            for s in new:
                alerted[s] = now
        state["alerted"] = alerted
    else:
        digest = state.setdefault("digest", {"since": now, "sources": {}})
        for src, v in seen.items():
            d = digest["sources"].setdefault(src, {"count": 0, "kinds": []})
            d["count"] += v["count"]
            d["kinds"] = sorted(set(d["kinds"]) | v["kinds"])
        if now - digest["since"] >= DIGEST:
            if digest["sources"]:
                total = sum(v["count"] for v in digest["sources"].values())
                alert(name, "notice",
                      "%s: %d events from %d addresses today" % (name, total, len(digest["sources"])),
                      ["Project %s, the last 24 hours. The busiest addresses:" % name, ""]
                      + summary({s: {"count": v["count"], "kinds": set(v["kinds"])}
                                 for s, v in digest["sources"].items()})
                      + ["", "Every event: sudo project-logs %s" % name])
            state["digest"] = {"since": now, "sources": {}}
    save(state_path, state)


def main():
    os.umask(0o077)
    os.makedirs(STATE_DIR, mode=0o700, exist_ok=True)
    config = load(CONFIG, {})
    now = int(time.time())
    for name, project in sorted(config.get("projects", {}).items()):
        try:
            run_project(name, project, now)
        except Exception as exc:  # one project's failure must not stop the others
            print("project-log-alerts: %s: %s" % (name, exc), file=sys.stderr)
    return 0


if __name__ == "__main__":
    sys.exit(main())
