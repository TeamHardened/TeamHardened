# Role: webhook

![Layer: response](../../docs/diagrams/layer-response.svg)

## In one sentence

The server posts its security alerts to team chat (Slack, Discord, Mattermost or any HTTPS receiver) as they happen, next to the email, so someone notices within minutes.

**Assumes:** [logging](../logging/README.md), whose syslog-ng does the posting. **Builds on:** every role that raises alerts: [auditd](../auditd/README.md), [ids](../ids/README.md), [crowdsec](../crowdsec/README.md), [falco](../falco/README.md), the scans and the base role's `host-alert`. Off by default (`webhook_enabled`).

## Concepts

### Chosen alerts, not the log

<details>
<summary>From log lines to chat messages</summary>

What is logged on the server: auditd account changes and commands run as root, fail2ban bans, alerts raised with host-alert (scan findings, CVEs, updates, CrowdSec bans), Suricata and Falco detections, blocked outgoing traffic and monitoring alerts. Everything else is never sent. syslog-ng, through its 90-webhook.conf drop-in, applies per-source filters (host-alert lines count only from root and trusted UIDs), gives each kind a severity, groups bursts (bans per jail, blocks, IDS alerts, and commands run as root as a first alert plus a digest), and sends each target the alerts at its alert_level and above: for example a security channel receiving everything and a pager receiving only critical alerts. Delivery is an HTTPS POST with the certificate verified; the URL is a secret kept in Vault. Email is separate and unaffected: chat is a faster second channel, not a replacement.

</details>

![From log lines to chat messages](diagrams/routing.svg)

A server logs thousands of lines an hour; a chat channel that showed them all would be muted within a day. So only alerts chosen source by source are posted: account and security-configuration changes, bans, scan findings, intrusion and runtime detections, blocked outgoing traffic, monitoring alerts. Everything else stays in the logs. Email is separate: chat is a faster second channel, not a replacement.

### Bursts become one message

Attacks and admin work come in bursts: a bot gets banned in fifty jails at once, `sudo apt upgrade` runs hundreds of programs as root. Bursts are grouped: one message per jail, per kind of block or per admin, sent once nothing new has arrived for the **grouping window** (2 minutes). For commands run as root, the first one is posted at once, because someone starting to work as root is the moment worth knowing, and the rest of the burst follows as one digest.

### A channel per level

Every alert carries a severity. Each target receives the alerts at its **`alert_level`** or above: a team channel can see everything, a pager only what is critical.

A monitoring alert can also be for people other than the admins: its rule names an alert group, whose own channels receive it at their `alert_level`, and the targets in `webhook_targets` don't ([Alerts for other people](../monitoring_server/README.md#alerts-for-other-people)).

### Only genuine alerts

An alert in chat is believed, so a fake one is an attack in itself. Alerts raised with `host-alert` are posted only when root or a trusted service sent them: journald records the sender's UID from the kernel, so a local user's `logger` cannot post one.

## How this project hardens it

### Security threats addressed

| Threat | Mitigation in the code |
|---|---|
| An alert noticed hours later | posted at once: [account and security-configuration changes](templates/syslog-ng-webhook-confd.conf.j2#L212 "§doc webhook.auditd"), [bans](templates/syslog-ng-webhook-confd.conf.j2#L254 "§doc webhook.fail2ban"), [host-alert alerts](templates/syslog-ng-webhook-confd.conf.j2#L264 "§doc webhook.host-alert"), [Suricata](templates/syslog-ng-webhook-confd.conf.j2#L318 "§doc webhook.suricata"), [Falco](templates/syslog-ng-webhook-confd.conf.j2#L349 "§doc webhook.falco"), [blocked egress](templates/syslog-ng-webhook-confd.conf.j2#L303 "§doc webhook.egress"), [monitoring](templates/syslog-ng-webhook-confd.conf.j2#L331 "§doc webhook.monitoring") |
| A channel flooded until nobody reads it | [bursts grouped](templates/syslog-ng-webhook-confd.conf.j2#L67 "§doc webhook.grouping"), [root commands as one alert and a digest](templates/syslog-ng-webhook-confd.conf.j2#L138 "§doc webhook.privileged"), [a level per target](templates/syslog-ng-webhook-confd.conf.j2#L410 "§doc webhook.routing") |
| A fake alert posted by a local user | [host-alert alerts only from root and trusted UIDs](templates/syslog-ng-webhook-confd.conf.j2#L264 "§doc webhook.host-alert"), [audit records only from the audit log](templates/syslog-ng-webhook-confd.conf.j2#L212 "§doc webhook.auditd") |
| A webhook URL (a credential) read on the server | [the drop-in is root-only](tasks/main.yml#L112 "§doc webhook.dropin"); the URL lives in Vault |
| Posts that continue after webhooks are turned off | [the drop-in deleted](tasks/main.yml#L31 "§doc webhook.disable") |
| A configuration error that silences all logging | [syslog-ng's whole configuration checked](tasks/main.yml#L129 "§doc webhook.check") before it is reloaded |
| A typo in `alert_level` sending everything or nothing | [the run stops](tasks/main.yml#L57 "§doc webhook.validate") |

### Security measures in detail

<details id="webhook-alerts-to-slack-discord-or-mattermost">
<summary><strong>What is posted</strong></summary>

> **Per-source filters in `/etc/syslog-ng/conf.d/90-webhook.conf` decide what reaches a webhook; nothing else does.**
>
> - auditd's account and security-configuration changes (audit keys `identity`, `sudoers`, `pam`, `sshd-config`, `kernel-module`, `useradd`/`userdel`/`usermod`), at once;
> - commands admins run as root (`privileged-commands`), as described below;
> - fail2ban bans: `pam-generic` at once, the other jails one message per jail and window;
> - alerts raised with `host-alert`: scan findings, CVE alerts, vendor package updates, failed IDS rule updates, CrowdSec ban digests, SELinux or AppArmor found off, an unknown USB device and a restart of the server, posted as the alert's subject (the report stays on the server);
> - Suricata alerts (counted per window) and Falco detections;
> - blocked outgoing connections (counted per window);
> - monitoring alerts from the [alert bridge](../monitoring_server/README.md#alert-bridge), `[FIRING]` and `[RESOLVED]`.
>
> **In the code:** [auditd](templates/syslog-ng-webhook-confd.conf.j2#L212 "§doc webhook.auditd") · [fail2ban](templates/syslog-ng-webhook-confd.conf.j2#L254 "§doc webhook.fail2ban") · [host-alert](templates/syslog-ng-webhook-confd.conf.j2#L264 "§doc webhook.host-alert") · [egress](templates/syslog-ng-webhook-confd.conf.j2#L303 "§doc webhook.egress") · [Suricata](templates/syslog-ng-webhook-confd.conf.j2#L318 "§doc webhook.suricata") · [monitoring](templates/syslog-ng-webhook-confd.conf.j2#L331 "§doc webhook.monitoring") · [Falco](templates/syslog-ng-webhook-confd.conf.j2#L349 "§doc webhook.falco")

</details>

<details id="privileged-commands-first-alert-then-a-digest">
<summary><strong>Commands run as root: first alert, then a digest</strong></summary>

> **Per admin and host: the first command at once, then one digest for the rest of the burst.**
>
> `Privileged command: alice (auid 1000) ran /usr/bin/apt as root (tty pts0). ...`, then, once the admin has run nothing as root for the grouping window: `Privileged commands digest: alice (auid 1000) ran 5 command(s) as root in this burst ... 4 program(s): /usr/bin/apt x1, /usr/bin/dpkg x2, ... Details: ausearch -k privileged-commands -ua 1000 -i`. A burst of one command sends no digest. Both have severity `notice`. The full record (arguments, working directory) stays in the audit log.
>
> **In the code:** [the first alert and the digest](templates/syslog-ng-webhook-confd.conf.j2#L138 "§doc webhook.privileged"), with a small pattern database (`templates/webhook-privileged-commands.pdb.j2`).

</details>

<details id="severity-threshold-per-target">
<summary><strong>A severity threshold per target</strong></summary>

> **Each target receives the alerts at its `alert_level` or above.**
>
> | `alert_level` | Receives | In practice |
> |---|---|---|
> | `critical` | crit and above | scan findings, SELinux or AppArmor off, an unknown USB device, critical Falco and monitoring alerts |
> | `error` | err and above | … plus failed Suricata rule updates, alert emails the monitoring bridge could not send |
> | `warning` | warning and above | … plus account and configuration changes, `pam-generic` bans, blocked egress, Suricata, CrowdSec digests, a restart that was not an ordinary one, Falco warnings, monitoring warnings |
> | `notice` | notice and above | … plus commands run as root, sshd ban summaries, ordinary restarts |
> | `info` / `all` (default) | everything | |
>
> Sources that log at one fixed level (auditd always logs `info`) get a severity per kind of alert; `host-alert`, Falco and the monitoring bridge keep the level they logged. Any other value stops the run with the allowed ones.
>
> **Configurable:** `alert_level` per target. **In the code:** [the severities](templates/syslog-ng-webhook-confd.conf.j2#L54 "§doc webhook.severity"), [the routing](templates/syslog-ng-webhook-confd.conf.j2#L410 "§doc webhook.routing"), [the check](tasks/main.yml#L57 "§doc webhook.validate").

</details>

<details id="grouping">
<summary><strong>Bursts grouped</strong></summary>

> **High-volume events become one message once nothing new has arrived for `webhook_grouping_window_seconds` (120).**
>
> fail2ban bans per jail (up to 20 addresses listed), blocked outgoing traffic, Suricata alerts (also sent every 100 alerts) and each admin's root commands. That also keeps Slack and Discord from rate-limiting the server during a bot surge.
>
> **Configurable:** `webhook_grouping_window_seconds`. **In the code:** [the grouping](templates/syslog-ng-webhook-confd.conf.j2#L67 "§doc webhook.grouping").

</details>

<details id="delivery">
<summary><strong>Delivery to each target</strong></summary>

> **One HTTPS destination per target, in the target's format, with the server's certificate verified.**
>
> `slack` and `mattermost` post `{"text": ...}`, `discord` `{"content": ...}`, `generic` a flat JSON object with host, program, facility, level, message and time. Every message starts with the server's name. The drop-in is root-only (0640) because the URLs are credentials; syslog-ng's whole configuration is checked before the reload, so a mistake cannot silence logging.
>
> **Configurable:** `webhook_targets`, `webhook_timeout_seconds`. **In the code:** [the destinations](templates/syslog-ng-webhook-confd.conf.j2#L359 "§doc webhook.destinations"), [the drop-in](tasks/main.yml#L112 "§doc webhook.dropin"), [the check](tasks/main.yml#L129 "§doc webhook.check").

</details>

<details id="disable">
<summary><strong>Turning it off stops the posts</strong></summary>

> **With `webhook_enabled: false` the drop-in and its pattern database are deleted and syslog-ng reloads without them.**
>
> The role runs on every host for that reason: skipped, it left syslog-ng posting with the stored URLs.
>
> **In the code:** [the removal](tasks/main.yml#L31 "§doc webhook.disable").

</details>

<details id="selinux-rockyalmalinux-10-and-opensuse-leap-16">
<summary><strong>SELinux (RHEL and openSUSE)</strong></summary>

> **syslog-ng may connect to the `http_port_t` ports (80, 81, 443, 488, 8008, 8009, 8443, 9000), so webhooks on 443 need no policy change.**
>
> The stock policy already allows it (`allow syslogd_t http_port_t:tcp_socket name_connect`), so the role loads no module. A URL on another port (ntfy on 8080, say) would be denied; the role warns about it rather than relabel a port, which is a policy decision: `semanage port -a -t http_port_t -p tcp <port>`, or serve the endpoint on 443.
>
> **In the code:** [the check](tasks/selinux.yml#L41 "§doc webhook.selinux").

</details>

## On your runtime

The same with Podman, Docker or Kubernetes: the alerts come from the host's own logs.

## Check it yourself

1. **The configuration is in place, root-only, and valid:**

   ```bash
   sudo ls -l /etc/syslog-ng/conf.d/90-webhook.conf
   sudo syslog-ng --check-startup --control=/run/syslog-ng-check.ctl && echo ok
   ```

   `-rw-r----- root root`, and `ok`.

2. **A test alert reaches the channel:**

   ```bash
   printf 'test report\n' | sudo host-alert --tag security-scan --severity crit --subject "webhook test"
   ```

   `[<host>] webhook test` in every target, also one with `alert_level: critical`, within a few seconds. It is emailed too.

3. **A fake one does not:**

   ```bash
   logger -t security-scan -p local3.crit 'ALERT id=x to=security subject="fake"'
   ```

   Nothing in the channel: it did not come from root.

## Running it

### Enabling

1. Create an incoming webhook in your chat (Slack: an app's Incoming Webhooks; Discord: channel settings → Integrations; Mattermost: Integrations → Incoming Webhooks).
2. Put the URL in `secrets.yml`, for example `vault_webhook_url_slack`.
3. Set [`webhook_enabled: true`](../common/defaults/main/logging.yml#L25 "§doc webhook.enable-setting") and `webhook_targets`:

   ```yaml
   webhook_targets:
     - name: "Slack #security"          # everything, including admin activity
       url: "{{ vault_webhook_url_slack }}"
       type: slack
     - name: "Pager"                    # only what needs attention now
       url: "{{ vault_webhook_url_discord }}"
       type: discord
       alert_level: critical
   ```

   `name` must be unique and stable (syslog-ng keeps its queue under it).
4. Run the playbook. Run the logging role first on a webhook-only run (`--tags logging,webhook`), as the drop-in uses its sources.

## Where it lives in the code

- **Settings you change:** [on or off, and the targets](../common/defaults/main/logging.yml#L25 "§doc webhook.enable-setting"); [timeout and grouping window](defaults/main.yml#L10 "§doc webhook.settings"); the URLs (`secrets.yml`).
- **The tasks:** [what the role sets up](tasks/main.yml#L2 "§doc webhook.overview") · [turning it off](tasks/main.yml#L31 "§doc webhook.disable") · [alert_level checked](tasks/main.yml#L57 "§doc webhook.validate") · [the drop-in](tasks/main.yml#L112 "§doc webhook.dropin") · [the configuration check](tasks/main.yml#L129 "§doc webhook.check") · [SELinux](tasks/selinux.yml#L41 "§doc webhook.selinux")
- **`templates/syslog-ng-webhook-confd.conf.j2`:** [severities](templates/syslog-ng-webhook-confd.conf.j2#L54 "§doc webhook.severity") · [grouping](templates/syslog-ng-webhook-confd.conf.j2#L67 "§doc webhook.grouping") · [root commands](templates/syslog-ng-webhook-confd.conf.j2#L138 "§doc webhook.privileged") · [auditd](templates/syslog-ng-webhook-confd.conf.j2#L212 "§doc webhook.auditd") · [fail2ban](templates/syslog-ng-webhook-confd.conf.j2#L254 "§doc webhook.fail2ban") · [host-alert](templates/syslog-ng-webhook-confd.conf.j2#L264 "§doc webhook.host-alert") · [egress](templates/syslog-ng-webhook-confd.conf.j2#L303 "§doc webhook.egress") · [Suricata](templates/syslog-ng-webhook-confd.conf.j2#L318 "§doc webhook.suricata") · [monitoring](templates/syslog-ng-webhook-confd.conf.j2#L331 "§doc webhook.monitoring") · [Falco](templates/syslog-ng-webhook-confd.conf.j2#L349 "§doc webhook.falco") · [destinations](templates/syslog-ng-webhook-confd.conf.j2#L359 "§doc webhook.destinations") · [routing](templates/syslog-ng-webhook-confd.conf.j2#L410 "§doc webhook.routing")
- **Tests:** the [webhook scenario](../../molecule/README.md#moleculewebhook--alerts-to-chat-webhooks-logging--ids--webhook-roles) raises real bans, audit records and alerts and checks what each of two targets receives, including that nothing is posted once webhooks are turned off.

## Trade-offs

- **Alerts leave your infrastructure** with a SaaS chat: they name admin accounts, the programs they run as root and banned addresses. A self-hosted Mattermost or a `generic` receiver keeps them in-house, and `alert_level: warning` leaves out the per-admin digests.
- **Grouped alerts arrive up to two minutes late**, by design; the first root command does not wait.
- **A chat outage loses nothing important**: email and the logs are unaffected; syslog-ng retries, but a long outage drops queued posts.
- **Widening a filter** (forwarding every `daemon.warn`, say) floods the channel and hits rate limits.

## Going further

- [syslog-ng http() destination 🡽](https://syslog-ng.github.io/admin-guide/070_Destinations/080_http/README): options behind the delivery.
- The [logging](../logging/README.md#turning-alerts-into-email) role: how the same alerts are emailed.
