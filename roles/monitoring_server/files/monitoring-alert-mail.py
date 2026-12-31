#!/usr/bin/python3 -I
# =============================================================================
# monitoring-alert-mail.py — raise the queued alert mails with host-alert
# Installed by the monitoring_server role (do not edit on the host).
#
# Started by monitoring-alert-mail.path whenever the alert bridge has put a
# mail job into <state>/outbox/. Each job is a small JSON file with a subject
# and a body — no addresses. This script raises each one with host-alert
# (base role), the project's single alert path: recorded in syslog, then
# emailed to the security list (the recipients and the subject prefix come
# from host-alert's own configuration) and forwarded off-host. A job for an
# alert group names the group, never an address ("to": "group:<name>", with
# its worst "severity", which the group's alert_level is compared with):
# host-alert looks up its addresses.
# A job that cannot be raised is moved to <state>/failed/ (and logged), so a
# broken alert path cannot make the path unit restart this in a loop.
#
# Testing: HOST_ALERT_DRY_RUN=1 makes host-alert print each email to the
# journal instead of raising it.
# =============================================================================
import json
import os
import re
import subprocess
import sys

MAX_JOB_BYTES = 1048576
CONTROL = re.compile(r'[\x00-\x1f\x7f]+')
GROUP = re.compile(r'group:[A-Za-z][A-Za-z0-9_]*')
SEVERITIES = ('crit', 'err', 'warning', 'notice', 'info')


def main():
    if len(sys.argv) != 2:
        print('usage: monitoring-alert-mail.py <state dir>', file=sys.stderr)
        return 2
    state = sys.argv[1]
    outbox = os.path.join(state, 'outbox')
    failed = os.path.join(state, 'failed')

    status = 0
    for name in sorted(os.listdir(outbox)):
        path = os.path.join(outbox, name)
        if not name.endswith('.json') or not os.path.isfile(path):
            continue
        try:
            if os.path.getsize(path) > MAX_JOB_BYTES:
                raise ValueError('job too large')
            with open(path, encoding='utf-8') as fh:
                job = json.load(fh)
            subject = CONTROL.sub(' ', str(job['subject']))[:250]
            body = str(job['body']).replace('\r', '')
            # Anything else in "to" or "severity" is ignored: the admins,
            # at warning, as every job without a group.
            to = str(job.get('to', ''))
            to = to if GROUP.fullmatch(to) else 'security'
            severity = str(job.get('severity', ''))
            severity = severity if to != 'security' and severity in SEVERITIES else 'warning'
            subprocess.run(['/usr/local/sbin/host-alert', '--tag', 'monitoring-alert-mail',
                            '--severity', severity, '--to', to, '--subject', subject],
                           input=body.encode('utf-8'), check=True, timeout=60)
            os.unlink(path)
        except (OSError, ValueError, KeyError, subprocess.SubprocessError) as exc:
            print('could not raise %s: %s — moved to %s' % (name, exc, failed), file=sys.stderr)
            subprocess.run(['/usr/bin/logger', '-t', 'monitoring-alert', '-p', 'daemon.err', '--',
                            'alert bridge could not raise an alert email (%s); job kept in %s'
                            % (CONTROL.sub(' ', str(exc))[:200], failed)], check=False, timeout=10)
            try:
                os.rename(path, os.path.join(failed, name))
            except OSError:
                pass
            status = 1
    return status


if __name__ == '__main__':
    sys.exit(main())
