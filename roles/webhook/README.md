# Role: webhook

Configures the system's **syslog-ng** (installed by the [logging role](../logging/README.md)) to forward security alerts to HTTP webhook endpoints (Slack, Discord, Mattermost, or generic HTTP POST).

syslog-ng's `http()` destination driver POSTs log messages directly from within the `syslogd` process — no external helper script or agent is required. The role consumes auditd events (delivered via the `audisp-syslog` plugin on the `local6.*` syslog facility), fail2ban's ban log and alerts from other security tools, then delivers JSON payloads to one or more configured webhook URLs.

## What this role does

1. Installs syslog-ng's HTTP destination module, which every supported distribution packages separately from syslog-ng: `syslog-ng-mod-http` on Debian/Ubuntu, `syslog-ng-http` on Rocky/AlmaLinux 10 (EPEL) and openSUSE Leap 16.

2. Deploys a syslog-ng configuration (`/etc/syslog-ng/conf.d/90-webhook.conf`) that:
   - Reads auditd events from the system log (facility `local6`, program `audispd`, written by the auditd role's `audisp-syslog` plugin) and forwards account and security-configuration changes (audit keys `identity`, `sudoers`, `pam`, `sshd-config`, `kernel-module`, `useradd`/`userdel`/`usermod`) at once
   - Reports commands admins run as root (audit key `privileged-commands`) as one immediate alert plus one digest per burst — see [Privileged commands: first alert, then a digest](#privileged-commands-first-alert-then-a-digest)
   - Reads fail2ban bans from `/var/log/fail2ban.log` (source `s_fail2ban`, defined by the [logging role](../logging/README.md)): `pam-generic` bans are sent at once, bans from every other jail (`sshd`, `sshd-ddos`, …) are combined into one notification per jail and grouping window
   - Forwards scan findings, CVE alerts, vendor package updates, failed IDS rule updates and CrowdSec ban digests (the alerts those scripts raise with `host-alert`, as the alert's subject; only alerts from root and trusted accounts count, so a local user cannot post a fake one), and Falco alerts
   - Forwards monitoring alerts from the [monitoring_server](../monitoring_server/README.md#alert-bridge) role's alert bridge (program `monitoring-alert`, one line per alert, `[FIRING]` / `[RESOLVED]`), at the severity mapped from the alert's `severity` label; Alertmanager already groups and rate-limits them
   - Counts Suricata network IDS alerts (facility `local5`, program `suricata`, priority 1–`suricata_email_max_priority`) into one notification per grouping window (or per 100 alerts), and forwards failed Suricata rule updates (`suricata-rules-update`, `daemon.err`)
   - Counts UFW egress blocks into one notification per grouping window
   - Sends each target only the events at or above its `alert_level` — see [Severity threshold per target](#severity-threshold-per-target)
   - POSTs the result to each URL in `webhook_targets` with a JSON body
   - Only those per-source filters decide what is sent, so routine log traffic never reaches a webhook

3. On **SELinux hosts** (Rocky/AlmaLinux 10, openSUSE Leap 16), checks the webhook URLs against what SELinux lets syslog-ng connect to (see [SELinux](#selinux-rockyalmalinux-10-and-opensuse-leap-16) below) and removes a redundant custom policy module installed by older versions of this role.

## Variables

All variables are set under `group_vars/all/` (`webhook_enabled` and `webhook_targets` in `features.yml`, the tuning options in `advanced.yml`). This role reads them from there; no defaults are defined in `defaults/` or `vars/`.

| Variable | Type | Description |
|---|---|---|
| `webhook_enabled` | bool | Set `true` to activate this role. When `false`, the role is a no-op (main.yml skips all tasks). |
| `webhook_targets` | list of dicts | One entry per webhook endpoint (see the fields below). Empty (`[]`) delivers nothing. |
| `webhook_timeout_seconds` | int | Per-attempt HTTP POST timeout (`advanced.yml`). Default: `10`. |
| `webhook_grouping_window_seconds` | int | Quiet period that closes a group of high-volume events (fail2ban bans per jail, UFW egress blocks, Suricata alerts, an admin's privileged commands): the group is sent as one notification once no new event has arrived for this many seconds (`advanced.yml`). Default: `120`. |

Each `webhook_targets` entry:

| Field | Required | Description |
|---|---|---|
| `name` | yes | Label for the target. Shown in the generated config and used in syslog-ng's `persist-name()`, so keep it unique and stable. |
| `url` | yes | The HTTPS webhook URL. Reference a vault variable (`"{{ vault_webhook_url_slack }}"`), because the URL usually contains the access token. |
| `type` | yes | Payload format: `slack` or `mattermost` (`{"text": ...}`), `discord` (`{"content": ...}`), or `generic` (flat JSON with hostname, program, facility, level, message and timestamp). |
| `alert_level` | no | Lowest severity this target receives: `critical`, `error`, `warning`, `notice`, `info` or `all` (default: `all`, every alert). See [Severity threshold per target](#severity-threshold-per-target). Any other value stops the run with an explanation. |

```yaml
webhook_targets:
  - name: "Slack #security-alerts"      # everything, including admin sudo activity
    url: "{{ vault_webhook_url_slack }}"
    type: slack
  - name: "Pager channel"               # only what needs attention now
    url: "{{ vault_webhook_url_discord }}"
    type: discord
    alert_level: critical
```

What reaches a webhook at all is decided by the per-source filters in `templates/syslog-ng-webhook-confd.conf.j2` (auditd keys, scan findings, fail2ban, CrowdSec, Falco, monitoring alerts, Suricata, UFW egress blocks); `alert_level` then narrows it per target.

## Severity threshold per target

Every alert carries a syslog severity. A target with `alert_level` receives the alerts at that severity **or higher**; without it (or with `all`) it receives every alert, as before this option existed.

| `alert_level` | Receives syslog severities | In practice |
|---|---|---|
| `critical` | crit, alert, emerg | Scan findings (rootkit/malware scan, CVE scan), Falco alerts at `critical` and above, critical monitoring alerts (host down, disk full, failing disk, ...) |
| `error` | err and above | … plus failed Suricata rule updates, alert emails the monitoring alert bridge could not send |
| `warning` | warning and above | … plus auditd account/configuration changes, `pam-generic` bans, UFW egress blocks, Suricata alerts, CrowdSec digests, Falco warnings, monitoring warnings |
| `notice` | notice and above | … plus privileged-commands alerts and digests, sshd/sshd-ddos ban summaries |
| `info` / `all` (default) | everything | Everything above |

Several sources log every event at one fixed level (the auditd plugin always logs `info`), so the webhook configuration sets the severity of each kind of alert as listed in the table; scan scripts, Falco, CrowdSec and the monitoring alert bridge keep the level they logged. `type: generic` targets receive it as the `level` field.

A common split: one channel with the default `all`, where the team sees everything including routine admin activity, and a second, louder channel (or a pager) with `warning` or `critical`.

## Privileged commands: first alert, then a digest

The auditd role records every program an admin runs as root (`sudo …`, and setuid-root programs such as `passwd`) under the audit key `privileged-commands`. Forwarding each one would bury the channel: a single `sudo apt upgrade` runs hundreds of programs, a playbook run thousands. Per admin (audit UID) and host, the webhook therefore sends:

1. **The first command at once** — someone just started working as root, which is the moment worth knowing about:
   `Privileged command: alice (auid 1000) ran /usr/bin/apt as root (tty pts0). Further commands by this admin are summarised in one digest after 120s without a new one. …`
2. **One digest for the rest of the burst**, posted once the admin has run nothing as root for `webhook_grouping_window_seconds`: how many commands, how many different programs, and up to 15 programs with their counts:
   `Privileged commands digest: alice (auid 1000) ran 5 command(s) as root in this burst, including the one already alerted. 4 program(s): /usr/bin/apt x1, /usr/bin/dpkg x2, /usr/bin/systemctl x1, my tool x1. Details: ausearch -k privileged-commands -ua 1000 -i`

A burst of a single command sends no digest. After a quiet period the next command is a "first" again. Both messages have severity `notice`, so a target with `alert_level: warning` or higher does not receive them. The full record (arguments, working directory, parent process) stays in the audit log; the `ausearch` command in each message shows it.

How it is built: a small syslog-ng pattern database (`templates/webhook-privileged-commands.pdb.j2`, deployed to `/etc/syslog-ng/webhook-privileged-commands.pdb`) emits the first alert when an admin's context opens, and two `grouping-by()` parsers count the burst per program and then per admin. The name shown is the executable path, or the command name when auditd hex-encoded the path (it contains a space or other special character); `linux-audit-parser` decodes those fields.

## SELinux (Rocky/AlmaLinux 10 and openSUSE Leap 16)

syslog-ng runs confined in the `syslogd_t` SELinux domain, and SELinux decides which TCP ports that domain may connect to. The stock targeted policy on both supported SELinux distributions already contains the rule the `http()` destination needs, unconditionally (no boolean to switch on):

```
$ sesearch -A -s syslogd_t -t http_port_t -c tcp_socket -p name_connect
allow syslogd_t http_port_t:tcp_socket name_connect;
$ semanage port -l | grep '^http_port_t *tcp'
http_port_t    tcp    80, 81, 443, 488, 8008, 8009, 8443, 9000
```

(Checked 2026-10-05 on Rocky 10 with `selinux-policy-targeted` 42.1.18 and on Leap 16.0 with `selinux-policy-targeted` 20250627. `sesearch` comes from the `setools-console` package, `semanage` from `policycoreutils-python-utils`.)

So webhooks on port 443 (every SaaS endpoint, and any self-hosted one behind a normal reverse proxy) work with no policy change. The role deliberately does **not**:

- relabel port 443 — it belongs to `http_port_t`, so `semanage port -a` fails with "already defined", and moving it to another type would break web servers on the host;
- load a custom module — older versions compiled `syslog-ng-http.pp`, which granted exactly the rule above. The role now removes it (`semodule -r syslog-ng-http`) so there is no local policy to audit.

**Self-hosted endpoints on other ports.** A webhook URL with an explicit port outside the list above (for example ntfy on `:8080`, which is `http_cache_port_t`) is denied by SELinux: syslog-ng logs a connection error and the denial appears in `ausearch -m avc -c syslog-ng`. The role prints a warning for such URLs instead of relabelling the port, because changing a port's type is a policy decision that can affect other services. Either publish the endpoint on 443 (preferred) or, if `semanage port -l | grep -w <port>` shows the port is unlabelled, allow it with `semanage port -a -t http_port_t -p tcp <port>`.

For background, see the [RHEL 10 Using SELinux guide 🡽](https://docs.redhat.com/en/documentation/red_hat_enterprise_linux/10/html/using_selinux/index).

## Security notes

- Webhook URLs often contain authentication tokens (Slack, Discord). Store them in `vault/secrets.yml` and reference them via `{{ vault_webhook_url_slack }}` rather than embedding them plaintext in `group_vars/all/features.yml` .
- syslog-ng validates the remote server's TLS certificate by default. Do not disable certificate verification (`tls(peer-verify(no))`) in the syslog-ng configuration templates.
- Alerts tell the chat service which admin accounts exist, which programs they run as root, and which addresses were banned. With a SaaS chat (Slack, Discord) that information leaves your infrastructure; a self-hosted Mattermost or a `generic` receiver keeps it in-house, and `alert_level: warning` leaves out the per-admin command digests.
- The per-source filters and the grouping window keep audit noise and bot surges from flooding webhook channels or hitting Slack/Discord API rate limits. Widening a filter (for example forwarding every `daemon.warn` message) on a busy server can trigger those rate limits.

## Security measures in detail

### Webhook alerts to Slack, Discord, or Mattermost

**Delivers real-time security event notifications to team chat alongside email.**

Email is reliable but often slow to notice. Webhook alerts to a dedicated `#security-alerts` channel provide near-instant visibility into critical events — fail2ban bans, CrowdSec detections, Falco runtime alerts, Suricata IDS alerts, account and security-configuration changes, admins acting as root, and CVE scan findings. Alert grouping batches rapid-fire events (such as a bot surge triggering dozens of bans in seconds, or an admin's `sudo apt upgrade`) into one message per quiet period of `webhook_grouping_window_seconds` (2 minutes by default) to prevent notification fatigue, and `alert_level` keeps routine notices out of channels meant for urgent alerts only.
