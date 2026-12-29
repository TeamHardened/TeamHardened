#!/usr/bin/python3 -I
# =============================================================================
# monitoring-heartbeat.py — tell an outside check service that alerting works
# Installed by the monitoring_server role (do not edit on the host).
#
# Alerting cannot report its own failure: a dead Prometheus, a stopped
# Alertmanager, a broken bridge and a stuck mail queue all look like
# silence. An outside check service (Healthchecks.io, or one self-hosted at
# another provider) notices silence: this script pings it every 5 minutes
# (monitoring-heartbeat.timer), and it tells you on its own channel when
# the pings stop. Two steps, run by monitoring-heartbeat.service:
#
#   check  (ExecCondition=, as root: Postfix's queue is root's to read)
#          passes only when every Prometheus' Watchdog alert has reached
#          the alert bridge within --max-age seconds (the bridge records it
#          only while its own mail path works) and Postfix holds no mail
#          deferred for over --max-deferred seconds. A failed check prints
#          why to the journal and exits 1, which makes systemd skip the
#          ping without marking the unit failed.
#   ping   (ExecStart=, as the monitoring-heartbeat account) sends one bare
#          GET to the URL in the unit's credential: no body, no fleet data.
#
# Standard library only; no third-party code to vet.
# =============================================================================
import argparse
import json
import os
import subprocess
import sys
import time
import urllib.error
import urllib.request

TIMEOUT_SECONDS = 10
ATTEMPTS = 3


def check(args):
    now = time.time()
    problems = []
    for name in args.prometheus:
        path = os.path.join(args.watchdog_dir, name)
        # A Grafana's Watchdog rule is named grafana-<host> (its alerting).
        who = ('Grafana on ' + name[len('grafana-'):]) if name.startswith('grafana-') else ('Prometheus ' + name)
        try:
            age = now - os.stat(path).st_mtime
        except FileNotFoundError:
            problems.append('no Watchdog from %s yet' % who)
            continue
        if age > args.max_age:
            problems.append('last Watchdog from %s %d s ago (limit %d s)'
                            % (who, age, args.max_age))
    if not args.prometheus:
        problems.append('no Prometheus to hear from (--prometheus)')

    # Postfix lists its queue as one JSON object per message. A message
    # deferred for long means the relay refuses or cannot be reached: the
    # alerts are written, but nobody gets them.
    if os.path.exists(args.postqueue):
        try:
            out = subprocess.run([args.postqueue, '-j'], check=True, timeout=60,
                                 capture_output=True, text=True).stdout
            for line in out.splitlines():
                msg = json.loads(line)
                waited = now - float(msg.get('arrival_time', now))
                if msg.get('queue_name') == 'deferred' and waited > args.max_deferred:
                    problems.append('mail deferred in Postfix\'s queue for %d s (limit %d s): %s'
                                    % (waited, args.max_deferred, msg.get('queue_id', '?')))
                    break
        except (OSError, ValueError, subprocess.SubprocessError) as exc:
            problems.append('could not read Postfix\'s queue: %s' % exc)

    if problems:
        print('No heartbeat this time: ' + '; '.join(problems), file=sys.stderr)
        return 1
    return 0


class NoRedirect(urllib.request.HTTPRedirectHandler):
    # A redirect would send the request somewhere the firewall rule and the
    # deployment's settings did not name.
    def redirect_request(self, *args, **kwargs):
        return None


def ping(_args):
    cred_dir = os.environ.get('CREDENTIALS_DIRECTORY', '')
    try:
        with open(os.path.join(cred_dir, 'heartbeat_url'), encoding='utf-8') as fh:
            url = fh.read().strip()
    except OSError:
        url = ''
    if not cred_dir or not url.startswith(('https://', 'http://')):
        print('heartbeat URL not available (LoadCredential)', file=sys.stderr)
        return 1
    opener = urllib.request.build_opener(NoRedirect)
    for attempt in range(1, ATTEMPTS + 1):
        try:
            with opener.open(urllib.request.Request(url, method='GET'), timeout=TIMEOUT_SECONDS) as resp:
                resp.read(1024)
            return 0
        except (urllib.error.URLError, OSError) as exc:
            # The URL holds the check's secret: never print it.
            reason = getattr(exc, 'reason', None) or getattr(exc, 'code', None) or type(exc).__name__
            print('ping attempt %d of %d failed: %s' % (attempt, ATTEMPTS, reason), file=sys.stderr)
            if attempt < ATTEMPTS:
                time.sleep(10)
    return 1


def main():
    ap = argparse.ArgumentParser()
    sub = ap.add_subparsers(dest='step', required=True)
    c = sub.add_parser('check')
    c.add_argument('--watchdog-dir', required=True)
    c.add_argument('--prometheus', action='append', default=[])
    c.add_argument('--max-age', type=int, required=True)
    c.add_argument('--max-deferred', type=int, required=True)
    c.add_argument('--postqueue', default='/usr/sbin/postqueue')
    sub.add_parser('ping')
    args = ap.parse_args()
    return check(args) if args.step == 'check' else ping(args)


if __name__ == '__main__':
    sys.exit(main())
