# Design: one alert pipeline through syslog-ng

Status: **decided** (2026-10-15), phases 1–5 built. Delete this note once the work is done and the role READMEs describe the result.

## Goal

Every alert is recorded in syslog, so it reaches the remote collector as evidence even when the email is lost, and is visible in one place. Email is *sent by syslog-ng* (or, opt-in, by the collector) after filtering, grouping and rate-limiting, instead of by each script. A few alerts about conditions that can stop syslog-ng itself are **also** mailed directly.

## Decisions

| # | Question | Decision |
|---|---|---|
| A1 | Where email is sent from with a collector | The host's syslog-ng by default. `alert_email_source: collector` (opt-in) stops the host from mailing (direct mail stays) and the collector example sends the mail. |
| A2 | Multi-line reports (AIDE, scans, CVEs, digests) | The full report goes to syslog, line by line under one run ID, capped; syslog-ng groups it back into one email. |
| A3 | Mailed directly as well (sendmail, not only syslog) | Disk space/disk full (auditd's `space_left_action`, plus a new check on `/var/log` and `/var/spool`), syslog-ng failing (systemd `OnFailure=`), Postfix's own warnings (`notify_classes`). Backup failures go through syslog-ng only. |
| A4 | What alert emails contain | A summary only (the report's first paragraph or `--summary`) and where to read the rest. The full report is saved root-only in `/var/lib/host-alert/reports` (`alert_report_keep_days`) and logged up to `alert_report_max_lines`. Routine reports go to the security list; `alert_level` and the ops list stay until reviewed against real alert volume. |

## Design

### 1. Emitting: `host-alert`

One small helper, installed by the **base** role (it runs first, so every later role can use it):

```
host-alert --tag <program> --severity <crit|err|warning|notice|info>
           --subject "<text>" [--to security|ops|<addresses>] [--direct] < report
```

- Logs to facility **`local3`** (unused so far; reserved for alerts) with the given tag and severity:
  - a header line `ALERT id=<run-id> to=<to> subject="<subject>"`;
  - each report line as `id=<run-id> | <line>`, capped at `alert_report_max_lines` (default 200) with a final "… N more lines in <path>" note;
  - a trailer `ALERT-END id=<run-id> lines=<n>`.
- `--to` defaults to `security` (`alert_email`); `ops` is `alert_email_ops`; project notices pass the project admins' addresses.
- `--direct` *also* pipes the complete message to `/usr/sbin/sendmail -t -i` (A3 cases only).
- Scripts never call `sendmail` themselves any more; CI greps for it outside `host-alert` and the A3 cases.

`local3` is added to the remote forwarding filter, so every alert, with its full report, reaches the collector.

### 2. Routing: syslog-ng collects, a mailer service sends (built)

- `conf.d/80-host-alerts.conf` (logging role) writes every `local3` line to `/var/log/host-alerts.log`, kept for a year like the other security logs.
- `host-alert-mail.service` follows that file, reassembles each alert by id (sent on its trailer, or marked incomplete after 120 s), and calls `sendmail -t -i`. An alert sendmail refuses is retried every minute. It records how far it has read and never past an unsent alert, so a restart or a log rotation loses nothing (a rare duplicate at worst). `alert_mail_max_per_hour` (default 30) caps the mail; the excess stays in the log and one summary lists it.
- Not a `program()` destination: the mailer would then run inside syslog-ng's SELinux domain, which may not run sendmail.
- `host-alert` writes `ALERT_MAIL=syslog` when the logging role runs and only logs; alerts it mails itself (`--direct`, or hosts without the logging role) carry `mailed=yes` and are not mailed twice.
- The webhook filters stay in the webhook role: email carries the reports and digests, chat the individual events, as before. Moving the filters only becomes useful if email should also carry events.

### 3. Collector opt-in (A1)

`alert_email_source: host | collector` (features.yml, default `host`; `collector` requires `syslog_remote_host`). With `collector`, the host renders the pipeline without `d_alert_mail`. `docs/syslog-collector/` gains the same filters and a mail destination; its image is pinned by digest (it is `:latest` today, against the supply-chain policy).

### 4. Direct mail (A3)

- auditd: `space_left_action = email` stays; it also logs to syslog itself.
- New `disk-space-alert.timer` (base role): `host-alert --direct` when `/var/log`, `/var/spool` or `/` passes a threshold.
- `syslog-ng.service` drop-in `OnFailure=alert-direct@%n.service`, which sends a fixed message with `host-alert --direct`. (The syslog part may be lost then; the email is what matters.)
- Postfix `notify_classes` unchanged.

## Senders to convert

| Role | Sender | To |
|---|---|---|
| auditd | `space_left_action` (direct, A3) | security |
| base | dnf-automatic `command_email`, unattended-upgrades `Mail`, openSUSE patch script, vendor-package-update | ops / security |
| backup | restic-alert | security |
| docker, podman | project notify@ units, update/rollback | project admins |
| firewall | smtp-egress-refresh | security |
| ids | fail2ban digest and mail-digest action, Suricata digest and rule update, Samhain digest, log-digest-common | security |
| logging | ufw-egress-alert digest | security |
| monitoring_server | alertmanager → bridge mail | security |
| sbom_scan | cve-scan | security |
| security_scanning | aide-check, security-scan (rkhunter, ClamAV) | security |
| users | notify-project-admins | project admins |

Daily digests whose only job was to summarise syslog lines (fail2ban, Suricata, egress) can later be replaced by the pipeline's own grouping; at first they keep running and emit through `host-alert`, so behaviour stays the same while the plumbing changes.

## Phases (one commit each, each verified in Molecule)

1. `host-alert` helper (base) and the `local3` forwarding (logging) (done).
2. Alert collection and the mailer service in the logging role (done, see §2).
3. Convert the senders (done). Tools that write their own email (logwatch, dnf-automatic) point their mailer at `host-alert --message`; unattended-upgrades, which cannot, has its mail off and a report step after each run. Scripts raising chat-worthy alerts no longer log a separate `daemon` line; the webhook matches the alert header on `local3`. Tests use `HOST_ALERT_DRY_RUN=1`.
4. Direct mail (A3) (done): `disk-space-alert.timer` (blocks and inodes, alert, daily reminder, recovery notice) and `service-failure-alert@` named in syslog-ng's `OnFailure=`. auditd keeps its built-in `email` action: an `exec` script would run in auditd's SELinux domain, untested here.
5. Collector opt-in (A1) (done): `alert_email_source`; the collector example's daily alert file and `alert-mailer` (SMTP over verified TLS, `ALERT_TO_ALLOWED`); pinned images. Found and fixed on the way: forged `local3` alerts from unprivileged accounts (now `f_host_alert`: UID 0 or a UID in `/etc/syslog-ng/host-alert-trusted-uids`; not by unit, which journald often cannot resolve for short-lived `logger` processes), and the collector's `network()` source garbling RFC 5425 messages.
6. CI check: no `sendmail` outside the allowed places. READMEs (mail_relay, logging, webhook, alert diagram) and CHANGELOG.
