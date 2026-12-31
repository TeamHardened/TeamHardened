#!/usr/bin/python3 -I
# =============================================================================
# monitoring-alert-bridge.py — Alertmanager webhook → syslog + mail job
# Installed by the monitoring_server role (do not edit on the host).
#
# Runs once per connection (systemd socket activation, Accept=yes): the
# connected socket is stdin/stdout. It reads ONE HTTP request from
# Alertmanager's webhook_config, and for a valid notification:
#   1. writes one syslog line per alert with `logger` (program
#      "monitoring-alert", severity from the alert's "severity" label), which
#      the webhook role's syslog-ng drop-in forwards to the webhook targets
#      according to their alert_level;
#   2. drops ONE mail job (subject + body as JSON) into the outbox, which
#      monitoring-alert-mail.service raises with host-alert (base role).
# An alert whose rule has the label notify: <group>, a group named with
# --group (alert_groups), is for that group alone: its mail job names the
# group ("to": "group:<name>", which host-alert looks up), and its syslog
# lines begin with "group=<name> ", which the webhook role posts to that
# group's channels only, never to the admins'. Alertmanager groups by the
# label, so one notification is for one group. A label naming no known
# group is sent as if it had none, with a line saying so.
# Alertmanager sends the always-firing Watchdog alert to POST /heartbeat
# instead: no syslog line, no mail. The bridge records the time it last
# heard from each Prometheus (<state>/watchdog/<name>), and only while its
# own mail path works (no failed job, no job waiting over 10 minutes), for
# monitoring-heartbeat.service, which pings the outside check service.
#
# WHY TWO STEPS FOR MAIL: this process faces the network, so it runs in a
# strict sandbox — and that sandbox implies NoNewPrivileges, which stops
# Postfix's setgid `postdrop` helper (how `sendmail` queues mail) from
# working. The mail service has no network-facing code; it only reads the
# outbox. The mail job carries no addresses: From/To come from host-alert's
# own configuration (/etc/host-alert.conf), so even a compromised bridge
# cannot send mail anywhere but the alert address or an alert group's.
#
# Input handling (everything from the network is untrusted):
#   - request line and headers capped at 16 KiB, body at --max-body bytes,
#     Content-Length required; whole request must arrive within 10 s
#   - only POST /alert or /heartbeat, only with the bearer token
#     (constant-time compare)
#   - a Watchdog record is kept only for the Prometheus names given with
#     --prometheus, so the request cannot choose a file name
#   - JSON must have the Alertmanager webhook shape; every string is
#     stripped of control characters and truncated before it is logged
#   - external programs (logger) get their arguments as a list — never
#     through a shell — and "--" ends option parsing, so alert text can
#     never become an option or a command
# Standard library only; no third-party code to vet.
# =============================================================================
import argparse
import hmac
import json
import os
import re
import secrets
import socket
import subprocess
import sys
import time

MAX_HEADER_BYTES = 16384
READ_TIMEOUT_SECONDS = 10
MAX_ALERTS = 500            # far above Alertmanager's max_alerts (50)
MAX_FIELD = 1000            # characters kept per label/annotation value
MAX_OUTBOX_FILES = 1000     # stop queuing mail when delivery is broken
MAX_OUTBOX_AGE = 600        # seconds a mail job may wait before the mail path counts as stuck
LOGGER = '/usr/bin/logger'

# Alert "severity" label → syslog severity (compared against each webhook
# target's alert_level). Unknown or missing severities count as warnings, so
# a new rule without a label is not silently demoted to "info".
SYSLOG_LEVEL = {
    'critical': 'crit',
    'error': 'err',
    'warning': 'warning',
    'info': 'info',
    'none': 'info',
}

CONTROL = re.compile(r'[\x00-\x1f\x7f]+')


def clean(value, limit=MAX_FIELD):
    """Single-line, printable, bounded text from an untrusted value."""
    if not isinstance(value, str):
        value = '' if value is None else str(value)
    value = CONTROL.sub(' ', value).strip()
    return value if len(value) <= limit else value[:limit - 1] + '…'


def log(level, message, tag):
    """One syslog line through logger(1). Arguments as a list: no shell."""
    subprocess.run([LOGGER, '-t', tag, '-p', 'daemon.' + level, '--', clean(message, 2000)],
                   check=False, timeout=10, stdin=subprocess.DEVNULL,
                   stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)


def respond(out, status, reason, text=''):
    body = (text + '\n').encode()
    out.write(('HTTP/1.1 %d %s\r\nContent-Type: text/plain\r\nContent-Length: %d\r\n'
               'Connection: close\r\n\r\n' % (status, reason, len(body))).encode() + body)
    out.flush()


class Reject(Exception):
    def __init__(self, status, reason, detail):
        super().__init__(detail)
        self.status, self.reason, self.detail = status, reason, detail


def read_request(rfile, max_body):
    head = b''
    while b'\r\n\r\n' not in head:
        chunk = rfile.readline(MAX_HEADER_BYTES + 1)
        if not chunk:
            raise Reject(400, 'Bad Request', 'connection closed before the headers ended')
        head += chunk
        if len(head) > MAX_HEADER_BYTES:
            raise Reject(431, 'Request Header Fields Too Large', 'headers too large')
    lines = head.decode('latin-1').split('\r\n')
    parts = lines[0].split(' ')
    if len(parts) != 3 or not parts[2].startswith('HTTP/1.'):
        raise Reject(400, 'Bad Request', 'malformed request line')
    method, path = parts[0], parts[1]
    headers = {}
    for line in lines[1:]:
        if not line:
            continue
        name, sep, value = line.partition(':')
        if not sep:
            raise Reject(400, 'Bad Request', 'malformed header')
        headers[name.strip().lower()] = value.strip()
    if method != 'POST':
        raise Reject(405, 'Method Not Allowed', 'method %s' % clean(method, 20))
    if path not in ('/alert', '/heartbeat'):
        raise Reject(404, 'Not Found', 'path %s' % clean(path, 100))
    if 'transfer-encoding' in headers:
        raise Reject(411, 'Length Required', 'chunked bodies are not accepted')
    try:
        length = int(headers.get('content-length', ''))
    except ValueError:
        raise Reject(411, 'Length Required', 'no valid Content-Length') from None
    if length < 0 or length > max_body:
        raise Reject(413, 'Payload Too Large', 'body of %d bytes' % length)
    return path, headers, length


def check_token(headers):
    expected = ''
    cred_dir = os.environ.get('CREDENTIALS_DIRECTORY', '')
    try:
        with open(os.path.join(cred_dir, 'bridge_token'), encoding='ascii') as fh:
            expected = fh.read().strip()
    except OSError:
        pass
    if not cred_dir or len(expected) < 32:
        raise Reject(500, 'Internal Server Error', 'bridge token not available (LoadCredential)')
    given = headers.get('authorization', '')
    if not hmac.compare_digest(given.encode(), ('Bearer ' + expected).encode()):
        raise Reject(401, 'Unauthorized', 'missing or wrong bearer token')


def parse_payload(raw):
    try:
        data = json.loads(raw.decode('utf-8'))
    except (UnicodeDecodeError, ValueError):
        raise Reject(400, 'Bad Request', 'body is not JSON') from None
    alerts = data.get('alerts') if isinstance(data, dict) else None
    if not isinstance(alerts, list) or not alerts or len(alerts) > MAX_ALERTS:
        raise Reject(422, 'Unprocessable Entity', 'no valid "alerts" list')
    parsed = []
    for a in alerts:
        if not isinstance(a, dict):
            raise Reject(422, 'Unprocessable Entity', 'alert is not an object')
        labels = a.get('labels') if isinstance(a.get('labels'), dict) else {}
        notes = a.get('annotations') if isinstance(a.get('annotations'), dict) else {}
        status = a.get('status')
        if status not in ('firing', 'resolved'):
            raise Reject(422, 'Unprocessable Entity', 'alert status is neither firing nor resolved')
        parsed.append({
            'status': status,
            'name': clean(labels.get('alertname', 'unnamed'), 200),
            'instance': clean(labels.get('instance', ''), 200),
            'severity': clean(labels.get('severity', 'warning'), 20).lower(),
            'summary': clean(notes.get('summary', '')),
            'description': clean(notes.get('description', '')),
            'labels': {clean(k, 100): clean(v) for k, v in list(labels.items())[:40]},
            'starts': clean(a.get('startsAt', ''), 40),
            'ends': clean(a.get('endsAt', ''), 40),
        })
    truncated = data.get('truncatedAlerts', 0)
    truncated = truncated if isinstance(truncated, int) and truncated > 0 else 0
    return parsed, truncated


def line_for(a):
    state = 'RESOLVED' if a['status'] == 'resolved' else 'FIRING'
    where = (' on ' + a['instance']) if a['instance'] else ''
    text = a['summary'] or a['description'] or a['name']
    return '[%s] %s%s (%s): %s' % (state, a['name'], where, a['severity'], text)


# §doc mon.bridge-groups — An alert group's notification
def group_of(alerts, known):
    """The alert group of a notification: ('name', '') for a known group,
    ('', note) for a label naming none, ('', '') without the label."""
    name = next((a['labels'].get('notify', '') for a in alerts if a['labels'].get('notify')), '')
    if not name:
        return '', ''
    if name in known:
        return name, ''
    return '', ('These alerts are for the alert group "%s", which alert_groups does not '
                'list: they went to the admins instead.' % clean(name, 40))


def worst_level(alerts):
    """The worst syslog severity among the firing alerts (all, if none fire)."""
    firing = [a for a in alerts if a['status'] == 'firing'] or alerts
    return min((SYSLOG_LEVEL.get(a['severity'], 'warning') for a in firing),
               key=['crit', 'err', 'warning', 'info'].index, default='warning')


def mail_job(alerts, truncated):
    firing = [a for a in alerts if a['status'] == 'firing']
    resolved = [a for a in alerts if a['status'] == 'resolved']
    first = (firing or resolved)[0]
    tag = ('FIRING:%d' % len(firing)) if firing else 'RESOLVED'
    hosts = sorted({a['instance'] for a in alerts if a['instance']})
    host_txt = (' on ' + ', '.join(hosts[:3]) + (' +%d more' % (len(hosts) - 3) if len(hosts) > 3 else '')) if hosts else ''
    subject = '[%s] %s%s (%s)' % (tag, first['name'], host_txt, first['severity'])
    out = []
    for title, group in (('Firing', firing), ('Resolved', resolved)):
        if not group:
            continue
        out.append('%s (%d):' % (title, len(group)))
        for a in group:
            out.append('')
            out.append('* ' + line_for(a))
            if a['description'] and a['description'] != a['summary']:
                out.append('  ' + a['description'])
            out.append('  since: ' + a['starts'] + ('' if a['status'] == 'firing' else '   resolved: ' + a['ends']))
            out.append('  labels: ' + ', '.join('%s=%s' % kv for kv in sorted(a['labels'].items())))
        out.append('')
    if truncated:
        out.append('%d further alert(s) of this group were left out by Alertmanager (max_alerts).' % truncated)
    out.append('Open Grafana (SSH tunnel, see roles/monitoring_server/README.md) for graphs and silences.')
    return {'subject': clean(subject, 250), 'body': '\n'.join(out) + '\n'}


def group_job(job, alerts, group, note):
    """The mail job addressed to the alert group, or with the note first."""
    if group:
        job['to'] = 'group:' + group
        job['severity'] = worst_level(alerts)
    elif note:
        job['body'] = note + '\n\n' + job['body']
    return job


def queue_mail(state_dir, job):
    outbox = os.path.join(state_dir, 'outbox')
    tmpdir = os.path.join(state_dir, 'tmp')
    if len(os.listdir(outbox)) + len(os.listdir(os.path.join(state_dir, 'failed'))) >= MAX_OUTBOX_FILES:
        raise Reject(503, 'Service Unavailable', 'mail outbox full — mail delivery is broken')
    name = '%d-%s.json' % (time.time_ns(), secrets.token_hex(6))
    tmp = os.path.join(tmpdir, name)
    with open(tmp, 'x', encoding='utf-8') as fh:
        json.dump(job, fh)
    # Atomic: the mail service never sees a half-written job.
    os.rename(tmp, os.path.join(outbox, name))


def mail_path_problem(state_dir):
    """Why the bridge's mail path is stuck, or '' while it works."""
    if os.listdir(os.path.join(state_dir, 'failed')):
        return 'jobs in %s/failed could not be raised' % state_dir
    now = time.time()
    outbox = os.path.join(state_dir, 'outbox')
    for name in os.listdir(outbox):
        try:
            if now - os.stat(os.path.join(outbox, name)).st_mtime > MAX_OUTBOX_AGE:
                return 'a mail job has waited in %s over %d s' % (outbox, MAX_OUTBOX_AGE)
        except FileNotFoundError:
            pass  # raised and removed meanwhile
    return ''


def record_watchdog(state_dir, alerts, known):
    """Note the time of each known Prometheus' firing Watchdog."""
    problem = mail_path_problem(state_dir)
    if problem:
        # The heartbeat stops, so the outside check reports it; the journal
        # says why.
        print('Watchdog not recorded: %s' % problem, file=sys.stderr)
        return 0
    done = 0
    for a in alerts:
        name = a['labels'].get('monitoring_server', '')
        if a['status'] != 'firing' or a['name'] != 'Watchdog' or name not in known:
            continue
        path = os.path.join(state_dir, 'watchdog', name)
        with open(path, 'a', encoding='ascii'):
            pass
        os.utime(path)
        done += 1
    return done


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('--max-body', type=int, required=True)
    ap.add_argument('--max-log-lines', type=int, required=True)
    ap.add_argument('--tag', required=True)
    ap.add_argument('--state-dir', required=True)
    ap.add_argument('--prometheus', action='append', default=[],
                    help='a Prometheus whose Watchdog is recorded (its monitoring_server label)')
    ap.add_argument('--group', action='append', default=[],
                    help='an alert group a rule may name with its notify label (alert_groups)')
    args = ap.parse_args()
    groups = {g for g in args.group if re.fullmatch(r'[A-Za-z][A-Za-z0-9_]*', g)}
    # Names that are file names in watchdog/ and nothing else.
    known = {n for n in args.prometheus if n and '/' not in n and not n.startswith('.')}

    sock = socket.socket(fileno=sys.stdin.fileno())
    sock.settimeout(READ_TIMEOUT_SECONDS)
    rfile = sock.makefile('rb')
    wfile = sock.makefile('wb')
    peer = 'unknown'
    try:
        name = sock.getpeername()
        peer = clean(name[0] if isinstance(name, tuple) else name, 64) or peer
    except OSError:
        pass

    try:
        path, headers, length = read_request(rfile, args.max_body)
        check_token(headers)
        raw = rfile.read(length)
        if len(raw) != length:
            raise Reject(400, 'Bad Request', 'body shorter than Content-Length')
        alerts, truncated = parse_payload(raw)

        if path == '/heartbeat':
            done = record_watchdog(args.state_dir, alerts, known)
            respond(wfile, 200, 'OK', 'recorded %d Watchdog(s)' % done)
            return 0

        # Syslog: one line per alert, at the alert's own severity (a
        # resolved alert keeps it, so a target that got the alert also gets
        # its resolution). Long groups are capped, the rest summed up. An
        # alert group's lines carry its name first, for its own channels.
        group, note = group_of(alerts, groups)
        prefix = ('group=%s ' % group) if group else ''
        for a in alerts[:args.max_log_lines]:
            log(SYSLOG_LEVEL.get(a['severity'], 'warning'), prefix + line_for(a), args.tag)
        rest = alerts[args.max_log_lines:]
        if rest or truncated:
            worst = min((SYSLOG_LEVEL.get(a['severity'], 'warning') for a in rest),
                        key=['crit', 'err', 'warning', 'info'].index, default='warning')
            log(worst, prefix + '... and %d more alert(s) in this notification (see the alert email)'
                % (len(rest) + truncated), args.tag)

        queue_mail(args.state_dir, group_job(mail_job(alerts, truncated), alerts, group, note))
        respond(wfile, 200, 'OK', 'accepted %d alert(s)' % len(alerts))
    except Reject as exc:
        # Refusals go to the journal (stderr), not to the alert channel:
        # a stream of bad requests must not turn into a stream of alerts.
        print('refused request from %s: %d %s' % (peer, exc.status, exc.detail), file=sys.stderr)
        try:
            respond(wfile, exc.status, exc.reason)
        except OSError:
            pass
        return 1
    except (OSError, socket.timeout) as exc:
        print('connection from %s failed: %s' % (peer, clean(str(exc), 200)), file=sys.stderr)
        return 1
    return 0


if __name__ == '__main__':
    sys.exit(main())
