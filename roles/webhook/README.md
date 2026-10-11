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
   - Only those per-source filters decide what is sent, so routine log traffic never reaches a webhook

3. On **SELinux hosts** (Rocky/AlmaLinux 10, openSUSE Leap 16), checks the webhook URLs against what SELinux lets syslog-ng connect to (see [SELinux](#selinux-rockyalmalinux-10-and-opensuse-leap-16) below) and removes a redundant custom policy module installed by older versions of this role.

## Variables

All variables are set under `group_vars/all/` (`webhook_enabled` and `webhook_targets` in `features.yml`, the tuning options in `advanced.yml`). This role reads them from there; no defaults are defined in `defaults/` or `vars/`.

| Variable | Type | Description |
|---|---|---|
| `webhook_enabled` | bool | Set `true` to activate this role. When `false`, the role is a no-op (main.yml skips all tasks). |
| `webhook_targets` | list of dicts | One entry per webhook endpoint (see the fields below). Empty (`[]`) delivers nothing. |
| `webhook_timeout_seconds` | int | Per-attempt HTTP POST timeout (`advanced.yml`). Default: `10`. |
| `webhook_grouping_window_seconds` | int | Window in which high-volume events (sshd fail2ban bans, UFW egress blocks, Suricata alerts) are combined into one notification (`advanced.yml`). Default: `120`. |

Each `webhook_targets` entry:

| Field | Required | Description |
|---|---|---|
| `name` | yes | Label for the target. Shown in the generated config and used in syslog-ng's `persist-name()`, so keep it unique and stable. |
| `url` | yes | The HTTPS webhook URL. Reference a vault variable (`"{{ vault_webhook_url_slack }}"`), because the URL usually contains the access token. |
| `type` | yes | Payload format: `slack` or `mattermost` (`{"text": ...}`), `discord` (`{"content": ...}`), or `generic` (flat JSON with hostname, program, facility, level, message and timestamp). |
| `alert_level` | no | Kept for symmetry with `admin_users[].alert_level`. The role does not read it today: every target receives the same security-alert routes listed under [What this role does](#what-this-role-does). |

```yaml
webhook_targets:
  - name: "Slack #security-alerts"
    url: "{{ vault_webhook_url_slack }}"
    type: slack
```

There is no severity threshold variable: what reaches a webhook is decided by the per-source filters in `templates/syslog-ng-webhook-confd.conf.j2` (auditd keys, scan findings, fail2ban, CrowdSec, Falco, Suricata, UFW egress blocks).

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
- The per-source filters and the grouping window keep audit noise and bot surges from flooding webhook channels or hitting Slack/Discord API rate limits. Widening a filter (for example forwarding every `daemon.warn` message) on a busy server can trigger those rate limits.

## Security measures in detail

### Webhook alerts to Slack, Discord, or Mattermost

**Delivers real-time security event notifications to team chat alongside email.**

Email is reliable but often slow to notice. Webhook alerts to a dedicated `#security-alerts` channel provide near-instant visibility into critical events — fail2ban bans, CrowdSec detections, Falco runtime alerts, Suricata IDS alerts, and CVE scan findings. syslog-ng routes `daemon.crit` and `daemon.warn` events from security tools to webhook endpoints. Alert grouping batches rapid-fire events (such as a bot surge triggering dozens of bans in seconds) into 2-minute windows to prevent notification fatigue.
