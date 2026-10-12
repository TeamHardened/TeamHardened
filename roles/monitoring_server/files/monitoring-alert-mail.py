#!/usr/bin/python3 -I
# =============================================================================
# monitoring-alert-mail.py — hand queued alert mails to the local mail relay
# Installed by the monitoring_server role (do not edit on the host).
#
# Started by monitoring-alert-mail.path whenever the alert bridge has put a
# mail job into <state>/outbox/. Each job is a small JSON file with a subject
# and a body — no addresses. This script adds From/To/Subject (from its own
# configuration file, written by Ansible) and pipes the complete message to
# `/usr/sbin/sendmail -t -i`, the project's single mail path (Postfix null
# client, mail_relay role):
#   -t  recipients come from the To: header written here
#   -i  a line consisting of a single "." does not end the message early
# A job that cannot be sent is moved to <state>/failed/ (and logged), so a
# broken mail relay cannot make the path unit restart this in a loop.
#
# Testing: MONITORING_ALERT_SENDMAIL="cat" prints each message to the
# journal instead of sending it (the same pattern as VPU_SENDMAIL_CMD in
# the base role's vendor-package-update.sh).
# =============================================================================
import json
import os
import re
import shlex
import subprocess
import sys
from email.utils import formatdate, make_msgid

MAX_JOB_BYTES = 1048576
CONTROL = re.compile(r'[\x00-\x1f\x7f]+')


def main():
    if len(sys.argv) != 3:
        print('usage: monitoring-alert-mail.py <config.json> <state dir>', file=sys.stderr)
        return 2
    with open(sys.argv[1], encoding='utf-8') as fh:
        cfg = json.load(fh)
    state = sys.argv[2]
    outbox = os.path.join(state, 'outbox')
    failed = os.path.join(state, 'failed')
    sendmail = shlex.split(os.environ.get('MONITORING_ALERT_SENDMAIL', '/usr/sbin/sendmail -t -i'))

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
            message = (
                'From: %s\nTo: %s\nSubject: %s %s\nDate: %s\nMessage-ID: %s\n'
                'MIME-Version: 1.0\nContent-Type: text/plain; charset=UTF-8\n'
                'Content-Transfer-Encoding: 8bit\n'
                # RFC 3834: no vacation auto-replies to automated mail.
                'Auto-Submitted: auto-generated\n\n%s'
                % (cfg['from'], cfg['to'], cfg['subject_prefix'], subject,
                   formatdate(localtime=True), make_msgid(domain=cfg['domain']), body))
            subprocess.run(sendmail, input=message.encode('utf-8'), check=True, timeout=60)
            os.unlink(path)
        except (OSError, ValueError, KeyError, subprocess.SubprocessError) as exc:
            print('could not send %s: %s — moved to %s' % (name, exc, failed), file=sys.stderr)
            subprocess.run(['/usr/bin/logger', '-t', 'monitoring-alert', '-p', 'daemon.err', '--',
                            'alert bridge could not send an alert email (%s); job kept in %s'
                            % (CONTROL.sub(' ', str(exc))[:200], failed)], check=False, timeout=10)
            try:
                os.rename(path, os.path.join(failed, name))
            except OSError:
                pass
            status = 1
    return status


if __name__ == '__main__':
    sys.exit(main())
