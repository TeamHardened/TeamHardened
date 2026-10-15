#!/usr/bin/python3 -I
# Managed by Ansible — do not edit manually.
# Role: logging | File: host-alert-mail.py
# Deployed to: /usr/local/sbin/host-alert-mail
#
# §doc logging.alert-mailer — The alert mailer
# Emails the alerts syslog-ng collects in /var/log/host-alerts.log .
#
# Alert scripts raise alerts with host-alert (base role), which logs each
# one on facility local3 as a header, the report's lines and a trailer, all
# carrying the alert's id:
#
#   ALERT id=<id> to=<to> [mailed=yes] summary=<n> [saved=yes] subject="<subject>"
#   id=<id> | <report line>
#   ALERT-END id=<id> lines=<n>
#
# syslog-ng writes every local3 line to /var/log/host-alerts.log
# (conf.d/80-host-alerts.conf), one per line:
#
#   <ISO date> <host> <program>[<severity>]: <message>
#
# This program follows that file, puts each alert back together and hands
# its SUMMARY to sendmail: the first <n> report lines and where the full
# report is (host-alert explains why the report itself is never emailed). An alert is sent when its trailer arrives, or after WAIT
# seconds without it (marked incomplete), so a lost line cannot hold an
# alert back for ever. An alert marked mailed=yes was already emailed by
# host-alert itself (--direct) and is not sent again.
#
# An alert sendmail refuses (Postfix's queue unwritable, say) is tried again
# every RETRY seconds until it goes through.
#
# Nothing is lost when this program stops: it records how far it has read
# (STATE), never past the first line of an alert it has not sent yet, and
# continues from there. An alert that was being collected at that moment
# may be sent twice; none is skipped.
#
# --max-per-hour caps the email: a script that goes wrong, or an intruder
# trying to bury one alert under thousands, could otherwise flood the
# inboxes (and the provider's sending limit, which would then block the
# alerts that matter). Alerts over the cap are not mailed but stay in the
# log and on the remote collector; one summary email lists them.

import argparse
import os
import re
import select
import shlex
import socket
import subprocess
import sys
import time

LOG = "/var/log/host-alerts.log"
STATE = "/var/lib/host-alert-mail/position"
CONF = "/etc/host-alert.conf"
SENDMAIL = "/usr/sbin/sendmail"
WAIT = 120          # seconds an alert waits for its remaining lines
RETRY = 60          # seconds between attempts at an alert sendmail refused
POLL = 2            # seconds between checks of the log file

LINE = re.compile(r"^(\S+) (\S+) ([A-Za-z0-9._-]+)\[([a-z]+)\]: (.*)$")
HEADER = re.compile(r'^ALERT id=(\S+) to=(\S+)( mailed=yes)?(?: summary=(\d+))?'
                    r'( saved=yes)? subject="(.*)"$')
REPORT_DIR = "/var/lib/host-alert/reports"
SUMMARY_MAX = 10    # summary lines when the header did not say (lost header)
BODY = re.compile(r"^id=(\S+) \|(?: (.*))?$")
TRAILER = re.compile(r"^ALERT-END id=(\S+) lines=(\d+)$")
ADDRESSES = re.compile(r"^[A-Za-z0-9.@_%+,-]+$")


def say(text):
    """Report to the journal (stderr of a systemd service)."""
    print(text, file=sys.stderr, flush=True)


def read_conf():
    conf = {}
    try:
        with open(CONF, encoding="utf-8") as f:
            for raw in f:
                raw = raw.strip()
                if not raw or raw.startswith("#") or "=" not in raw:
                    continue
                key, value = raw.split("=", 1)
                words = shlex.split(value)
                conf[key] = words[0] if words else ""
    except OSError as e:
        say(f"cannot read {CONF}: {e}")
    return conf


class Mailer:
    def __init__(self, max_per_hour):
        self.max_per_hour = max_per_hour
        self.sent = []          # send times within the last hour
        self.held = []          # (host, subject) of alerts over the cap

    def recipients(self, conf, to):
        if to == "security":
            return conf.get("ALERT_TO_SECURITY") or "root"
        if to == "ops":
            return conf.get("ALERT_TO_OPS") or "root"
        if ADDRESSES.match(to):
            return to.replace(",", ", ")
        say(f"refusing malformed recipients {to!r}; sending to the security list")
        return conf.get("ALERT_TO_SECURITY") or "root"

    def send(self, to, subject, body, alert_id=None, capped=True):
        """Mail one alert. False only if sendmail failed and a retry may help."""
        now = time.time()
        self.sent = [t for t in self.sent if now - t < 3600]
        if capped and len(self.sent) >= self.max_per_hour:
            self.held.append(subject)
            return True
        conf = read_conf()
        prefix = conf.get("ALERT_SUBJECT_PREFIX", "")
        headers = [
            f"From: {conf.get('ALERT_FROM') or 'root'}",
            f"To: {self.recipients(conf, to)}",
            f"Subject: {prefix + ' ' if prefix else ''}{subject}",
            "Auto-Submitted: auto-generated",
            "Content-Type: text/plain; charset=UTF-8",
        ]
        if alert_id:
            headers.append(f"X-Host-Alert-Id: {alert_id}")
        message = "\n".join(headers) + "\n\n" + body
        if not os.access(SENDMAIL, os.X_OK):
            # No mail relay on this host (mail_relay_enabled: false).
            say(f"no {SENDMAIL}; alert {alert_id or subject!r} is in {LOG} only")
            return True
        try:
            subprocess.run([SENDMAIL, "-t", "-i"], input=message.encode(),
                           check=True, timeout=60)
            self.sent.append(now)
            return True
        except (OSError, subprocess.SubprocessError) as e:
            say(f"sendmail failed for alert {alert_id or subject!r}, "
                f"trying again in {RETRY}s: {e}")
            return False

    def release_held(self):
        """Once the hour has room again, list what was held back."""
        if not self.held:
            return
        now = time.time()
        self.sent = [t for t in self.sent if now - t < 3600]
        if len(self.sent) >= self.max_per_hour:
            return
        held, self.held = self.held, []
        body = (f"{len(held)} alert(s) were not emailed because more than "
                f"{self.max_per_hour} were raised within an hour. They are in "
                f"{LOG} on this host and on the remote collector, if one is "
                "configured. Subjects:\n\n"
                + "\n".join(f"- {s}" for s in held[:100])
                + (f"\n- ... and {len(held) - 100} more" if len(held) > 100 else "")
                + "\n")
        self.send("security", f"{len(held)} alert(s) held back: too many alerts",
                  body, capped=False)


class Collector:
    """Puts alerts back together from their lines."""

    def __init__(self, mailer):
        self.mailer = mailer
        self.pending = {}       # (host, id) -> alert being collected
        self.unsent = {}        # (host, id) -> alert sendmail refused

    def add(self, offset, line):
        m = LINE.match(line)
        if not m:
            return
        date, host, program, severity, message = m.groups()
        now = time.monotonic()
        if h := HEADER.match(message):
            key = (host, h.group(1))
            self.pending[key] = {
                "start": offset, "seen": now, "to": h.group(2),
                "mailed": bool(h.group(3)),
                "summary": int(h.group(4)) if h.group(4) else None,
                "saved": bool(h.group(5)),
                "subject": h.group(6), "program": program,
                "severity": severity, "date": date, "lines": [],
            }
        elif b := BODY.match(message):
            alert = self._alert((host, b.group(1)), offset, now, program, severity, date)
            alert["lines"].append(b.group(2) or "")
            alert["seen"] = now
        elif t := TRAILER.match(message):
            key = (host, t.group(1))
            alert = self._alert(key, offset, now, program, severity, date)
            self._finish(key, alert, int(t.group(2)))

    def _alert(self, key, offset, now, program, severity, date):
        # A line whose header was lost (or rotated away) still starts an
        # alert: better a report without its subject than no report.
        return self.pending.setdefault(key, {
            "start": offset, "seen": now, "to": "security", "mailed": False,
            "summary": None, "saved": False,
            "subject": f"alert from {program} (header line missing)",
            "program": program, "severity": severity, "date": date,
            "lines": [],
        })

    def _finish(self, key, alert, expected=None):
        del self.pending[key]
        if alert["mailed"]:
            return
        host, alert_id = key
        lines = alert["lines"]
        count = alert["summary"]
        if count is None:
            # Header lost: the first paragraph, as host-alert would choose.
            count = next((i for i, l in enumerate(lines) if not l.strip()), len(lines))
            count = min(count, SUMMARY_MAX)
        summary = lines[:count]
        total = expected if expected is not None else len(lines)
        body = "\n".join(summary) + "\n\n" if summary else ""
        if total > len(summary):
            body += (f"The full report ({total} lines) is not emailed. "
                     f"Read it on {host}:\n")
            if alert["saved"]:
                body += f"  sudo less {REPORT_DIR}/{alert_id}.txt\n"
            body += f'  sudo grep -F "id={alert_id}" {LOG}\n'
        if expected is None:
            body += ("\n[Incomplete: the end of this alert did not reach the "
                     f"log within {WAIT}s; see {LOG}.]\n")
        body += (f"\n-- \nAlert {alert_id} from {host} ({alert['program']}, "
                 f"{alert['severity']}), {alert['date']}.\n"
                 f"Recorded in {LOG} and syslog facility local3.\n")
        alert["body"] = body
        self._send(key, alert)

    def _send(self, key, alert):
        if self.mailer.send(alert["to"], alert["subject"], alert["body"], key[1]):
            self.unsent.pop(key, None)
        else:
            alert["retry"] = time.monotonic() + RETRY
            self.unsent[key] = alert

    def expire(self):
        now = time.monotonic()
        for key, alert in list(self.pending.items()):
            if now - alert["seen"] > WAIT:
                self._finish(key, alert)
        for key, alert in list(self.unsent.items()):
            if now >= alert["retry"]:
                self._send(key, alert)

    def safe_offset(self, offset):
        """Where to resume after a restart: no pending alert is skipped."""
        starts = [a["start"] for a in
                  list(self.pending.values()) + list(self.unsent.values())]
        return min(starts + [offset])


def load_state():
    try:
        with open(STATE, encoding="ascii") as f:
            inode, offset = f.read().split()
            return int(inode), int(offset)
    except (OSError, ValueError):
        return None, 0


def save_state(inode, offset):
    tmp = STATE + ".tmp"
    with open(tmp, "w", encoding="ascii") as f:
        f.write(f"{inode} {offset}\n")
    os.replace(tmp, STATE)


def open_log(inode=None, offset=0):
    """Open the log; resume at offset if it is still the same file."""
    while True:
        try:
            f = open(LOG, "rb")
            break
        except FileNotFoundError:
            time.sleep(POLL)
    st = os.fstat(f.fileno())
    if inode == st.st_ino and offset <= st.st_size:
        f.seek(offset)
    return f


def main():
    parser = argparse.ArgumentParser(description="Email the alerts in " + LOG)
    parser.add_argument("--max-per-hour", type=int, default=30)
    args = parser.parse_args()

    mailer = Mailer(max(1, args.max_per_hour))
    collector = Collector(mailer)
    inode, offset = load_state()
    f = open_log(inode, offset)
    buf = b""
    saved = (inode, offset)
    say(f"following {LOG} (hostname {socket.gethostname()}, "
        f"at most {mailer.max_per_hour} alert email(s) an hour)")

    while True:
        chunk = f.read(65536)
        if chunk:
            buf += chunk
            while b"\n" in buf:
                raw, buf = buf.split(b"\n", 1)
                start = f.tell() - len(buf) - len(raw) - 1
                collector.add(start, raw.decode("utf-8", "replace"))
        else:
            # At the end of the file: has it been rotated?
            try:
                rotated = os.stat(LOG).st_ino != os.fstat(f.fileno()).st_ino
            except FileNotFoundError:
                rotated = False
            if rotated:
                f.close()
                f, buf = open_log(), b""
                # Alerts still being collected began in the old file; if
                # this program restarts, the new file is read from its
                # start, which is as far back as it can go.
                for alert in (list(collector.pending.values())
                              + list(collector.unsent.values())):
                    alert["start"] = 0
                continue
            collector.expire()
            mailer.release_held()
        # Saved before any pause: an alert just sent must not be sent again
        # if this program is stopped during the pause.
        position = (os.fstat(f.fileno()).st_ino,
                    collector.safe_offset(f.tell() - len(buf)))
        if position != saved:
            save_state(*position)
            saved = position
        if not chunk:
            select.select([], [], [], POLL)


if __name__ == "__main__":
    try:
        main()
    except KeyboardInterrupt:
        pass
