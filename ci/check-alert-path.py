#!/usr/bin/env python3
# =============================================================================
# check-alert-path.py — fail if code sends mail or writes alerts on its own
#
# WHY THIS EXISTS:
#   Every alert on a host takes one path (roles/mail_relay/README.md, "How
#   alerts leave the host"; roles/base/templates/host-alert.j2): a script
#   hands it to host-alert, which records it in syslog (facility local3),
#   saves the report, and has a summary emailed. An alert sent with sendmail or mail(1) instead is missing
#   from the logs and the remote collector, carries its full report in plain
#   text, and skips the rate cap. A script that writes local3 lines itself
#   bypasses host-alert's checks on subjects and recipients. Both are easy to
#   add by copying an old script, and nothing else would notice.
#
# WHAT IT CHECKS:
#   In roles/, playbook.yml and change-ssh-port.yml (*.yml, *.yaml, *.j2,
#   *.sh, *.py, *.service, *.conf), every line that is not a comment must not
#     - run a mail program: sendmail, mail -s, mailx, /usr/bin/mail;
#     - log to local3 with logger (the facility host-alert reserves).
#   Files in ALLOWED below are skipped, each with a reason.
#
# USAGE:
#   python3 ci/check-alert-path.py        # run from the repository root
#   Exit 0 = every alert takes the one path; exit 1 = offending lines printed.
# =============================================================================
import glob
import os
import re
import sys

CODE_EXT = ('.yml', '.yaml', '.j2', '.sh', '.py', '.service', '.conf')
ROOTS = ['roles', 'playbook.yml', 'change-ssh-port.yml']

# Paths (files, or directories ending in '/') that may do this, with why.
ALLOWED = {
    'roles/base/templates/host-alert.j2': 'the helper itself: logs on local3, mails with --direct',
    'roles/logging/files/host-alert-mail.py': 'the mailer that sends what syslog-ng collected',
    'roles/mail_relay/': 'the mail relay: Postfix settings and its test email of the relay itself',
}

MAIL = re.compile(r'(?<![\w/-])(?:/usr/s?bin/)?sendmail\b|\bmailx\b|(?<![\w.-])mail\s+-s\b|/usr/bin/mail\b')
LOCAL3 = re.compile(r'\blogger\b.*\blocal3\b')
COMMENT = re.compile(r'^\s*(#|//|\{#|;|\*|--)')
# Text that names a mail program without running it: an Ansible task name,
# a description, a quoted message.
PROSE = re.compile(r'^\s*(-\s*)?(name|description|msg|fail_msg|success_msg|Description)\s*[:=]')


def files():
    for root in ROOTS:
        if os.path.isfile(root):
            yield root
            continue
        for path in glob.glob(os.path.join(root, '**', '*'), recursive=True):
            if os.path.isfile(path) and path.endswith(CODE_EXT):
                yield path


def allowed(path):
    return any(path == a or (a.endswith('/') and path.startswith(a)) for a in ALLOWED)


def main():
    problems = []
    for path in sorted(files()):
        if allowed(path):
            continue
        try:
            with open(path, encoding='utf-8') as f:
                lines = f.readlines()
        except (OSError, UnicodeDecodeError):
            continue
        for n, line in enumerate(lines, 1):
            if COMMENT.match(line) or PROSE.match(line):
                continue
            # Python docstrings and the text after an inline comment are prose.
            code = re.sub(r'\s#\s.*$', '', line)
            if MAIL.search(code):
                problems.append(f'{path}:{n}: sends mail itself: {line.strip()[:120]}')
            elif LOCAL3.search(code):
                problems.append(f'{path}:{n}: writes local3 itself: {line.strip()[:120]}')
    if problems:
        print(f'FAIL: {len(problems)} line(s) bypass host-alert:')
        for p in problems:
            print('  ' + p)
        print('Raise the alert with host-alert instead (roles/base/templates/host-alert.j2):\n'
              '  <report> | host-alert --tag <program> --severity <level> --subject "<text>"')
        return 1
    print('OK: every alert goes through host-alert')
    return 0


if __name__ == '__main__':
    sys.exit(main())
