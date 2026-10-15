# Design: one alert pipeline through syslog-ng

Status: **decided** (2026-10-15), not yet implemented. Delete this note once the work is done and the role READMEs describe the result.

## Goal

Every alert is recorded in syslog, so it reaches the remote collector as evidence even when the email is lost, and is visible in one place. Email is *sent by syslog-ng* (or, opt-in, by the collector) after filtering, grouping and rate-limiting, instead of by each script. A few alerts about conditions that can stop syslog-ng itself are **also** mailed directly.

## Decisions

| # | Question | Decision |
|---|---|---|
| A1 | Where email is sent from with a collector | The host's syslog-ng by default. `alert_email_source: collector` (opt-in) stops the host from mailing (direct mail stays) and the collector example sends the mail. |
| A2 | Multi-line reports (AIDE, scans, CVEs, digests) | The full report goes to syslog, line by line under one run ID, capped; syslog-ng groups it back into one email. |
| A3 | Mailed directly as well (sendmail, not only syslog) | Disk space/disk full (auditd's `space_left_action`, plus a new check on `/var/log` and `/var/spool`), syslog-ng failing (systemd `OnFailure=`), Postfix's own warnings (`notify_classes`). Backup failures go through syslog-ng only. |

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

### 2. Routing: a shared alert pipeline in the logging role

The webhook role's channels (auditd changes, privileged-command first alert plus digest, fail2ban, UFW egress, Suricata, CrowdSec, Falco, scans, monitoring) move to the **logging** role as one `alerts` pipeline, with `host-alert` reports as one more channel. Its outputs:

- **email** (`d_alert_mail`): a `grouping-by(key(run-id))` that closes on `ALERT-END` or a timeout reassembles each report; event channels are grouped per window as the webhook does today. A `program()` destination, `/usr/local/sbin/syslog-alert-mail`, reads one alert per line, writes the headers (`From: from_email`, `To:` resolved from `to=`, `Subject: <prefix> <subject>`) and calls `sendmail -t -i`. It also enforces a per-hour mail cap and turns the excess into one "N alerts suppressed, see the logs" message.
- **webhook** (when `webhook_targets` is set): the existing per-target branches, unchanged in behaviour.

`flags(flow-control)` and a disk buffer on the mail destination keep alerts queued while Postfix is down.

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

1. `host-alert` helper (base) and the `local3` forwarding (logging). Nothing is converted yet.
2. Alert pipeline in the logging role with the mail destination; the webhook role becomes the per-target branches only. Verify: the same webhook payloads as before, plus a `host-alert` report arriving by email on the mail sink.
3. Convert the senders, role by role, in the order of the table.
4. Direct mail (A3): disk check timer, syslog-ng `OnFailure`.
5. Collector opt-in (A1): `alert_email_source`, the collector example, pinned image.
6. CI check: no `sendmail` outside the allowed places. READMEs (mail_relay, logging, webhook, alert diagram) and CHANGELOG.
