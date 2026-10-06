# Role: webhook

Installs **syslog-ng** and configures it to forward security alerts to HTTP webhook endpoints (Slack, Discord, or generic HTTP POST).

syslog-ng's built-in `http()` destination driver POST log messages directly from within the `syslogd` process — no external helper script or agent is required. The role consumes auditd events (delivered via the `audisp-syslog` plugin on the `local6.*` syslog facility) and alerts from other security tools, then delivers structured JSON payloads to one or more configured webhook URLs.

## What this role does

1. Installs syslog-ng from the appropriate repository for the target distribution:
   - **RHEL/Rocky/AlmaLinux 10** — from EPEL (Extra Packages for Enterprise Linux)
   - **Debian 13 / Ubuntu 26.04 LTS / openSUSE Leap 16** — from the distribution's base repositories

2. Deploys a syslog-ng configuration that:
   - Reads auditd events from the local syslog socket (facility `local6.*`)
   - Reads security tool alerts (fail2ban, AIDE, etc.) from `auth,authpriv.*` and `daemon.warn;daemon.err`
   - Counts Suricata network IDS alerts (facility `local5`, program `suricata`, priority 1–`suricata_email_max_priority`) into one notification per grouping window (or per 100 alerts), and forwards failed Suricata rule updates (`suricata-rules-update`, `daemon.err`)
   - Forwards matching messages to each URL in `webhook_targets` as an HTTP POST with a JSON body
   - Filters by `webhook_min_severity` so low-priority debug messages do not reach webhooks

3. On **RHEL-family hosts only**, resolves the SELinux restriction that prevents `syslogd_t` from making outbound TCP connections. Three approaches are tried in order of preference:
   - Set the `syslogd_can_network_connect` boolean (`setsebool -P`) — only on policy builds that define it; RHEL 10's `selinux-policy-targeted` (42.x) does not, so Rocky/AlmaLinux 10 use the custom module below
   - Label port 443 as `syslogd_port_t` via `semanage port -a` — fallback if the boolean exists but 443 is not covered
   - Install the pre-compiled `syslog-ng-http.pp` policy module — last resort if the boolean is absent entirely

## Variables

All variables are set in `group_vars/all.yml`. This role reads them from there; no defaults are defined in `defaults/` or `vars/`.

| Variable | Type | Description |
|---|---|---|
| `webhook_enabled` | bool | Set `true` to activate this role. When `false`, the role is a no-op (main.yml skips all tasks). |
| `webhook_targets` | list of strings | One or more HTTPS webhook URLs to POST to. Slack incoming webhook URLs, Discord webhook URLs, and generic HTTP POST endpoints are all supported. Example: `["https://hooks.slack.com/services/T.../B.../..."]` |
| `webhook_min_severity` | string | Minimum syslog severity to forward. Accepts standard syslog level names: `emerg`, `alert`, `crit`, `err`, `warning`, `notice`, `info`, `debug`. Default: `warning`. Messages below this level are filtered out before reaching the webhook. |

## SELinux policy module (RHEL/Rocky/AlmaLinux only)

The `selinux.yml` task file resolves the SELinux restriction automatically using a three-tier fallback:

1. **Boolean** (`syslogd_can_network_connect`) — used when the installed policy defines it (it is absent from Rocky/AlmaLinux 10's policy, checked 2026-10-05). Enabled persistently with `setsebool -P`. No manual steps needed.

2. **Port label** (`semanage port -a -t syslogd_port_t -p tcp 443`) — belt-and-suspenders alongside the boolean on older targeted policy versions that ship the boolean but do not cover port 443.

3. **Custom module** — compiled on the target host at run time from `files/syslog-ng-http.te` using `checkmodule` (from `checkpolicy`) and `semodule_package` (from `policycoreutils`), both in the base RHEL 10 repositories and installed automatically. Used whenever the boolean is absent — which is always the case on Rocky/AlmaLinux 10.

The type enforcement source (`files/syslog-ng-http.te`) grants `syslogd_t` the `name_connect` permission to `http_port_t` (port 443) — the minimum permission needed, no broader network access. Auditors can read this file without running `semodule`.

The `files/syslog-ng-http.pp` file in this role is a placeholder and is not used. The `.pp` is compiled on the target host so it is built against the specific kernel policy version installed there.

For background on custom SELinux policy modules, see the [RHEL 10 Using SELinux guide 🡽](https://docs.redhat.com/en/documentation/red_hat_enterprise_linux/10/html/using_selinux/index).

## Security notes

- Webhook URLs often contain authentication tokens (Slack, Discord). Store them in `vault/secrets.yml` and reference them via `{{ vault_webhook_url_slack }}` rather than embedding them plaintext in `group_vars/all.yml`.
- syslog-ng validates the remote server's TLS certificate by default. Do not disable certificate verification (`tls(peer-verify(no))`) in the syslog-ng configuration templates.
- The `webhook_min_severity` filter prevents audit noise from reaching webhook channels. Setting it to `debug` or `info` on a busy server will generate high message volume and may trigger API rate limits on Slack/Discord.

## Security measures in detail

### Webhook alerts to Slack, Discord, or Mattermost

**Delivers real-time security event notifications to team chat alongside email.**

Email is reliable but often slow to notice. Webhook alerts to a dedicated `#security-alerts` channel provide near-instant visibility into critical events — fail2ban bans, CrowdSec detections, Falco runtime alerts, Suricata IDS alerts, and CVE scan findings. syslog-ng routes `daemon.crit` and `daemon.warn` events from security tools to webhook endpoints. Alert grouping batches rapid-fire events (such as a bot surge triggering dozens of bans in seconds) into 2-minute windows to prevent notification fatigue.
