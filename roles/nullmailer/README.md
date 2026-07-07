# Role: nullmailer

Configures nullmailer as the system MTA (Mail Transfer Agent). nullmailer is outbound-only: it accepts mail from local tools (auditd, AIDE, fail2ban, cron, logwatch) and relays it to an external SMTP provider. If the provider is temporarily unreachable, messages are queued to disk at `/var/spool/nullmailer/queue/` and retried automatically.

## Choosing a provider

Set `alert_smtp_provider` in `group_vars/all.yml`:

| Provider | Value | Notes |
|---|---|---|
| Gmail | `gmail` | Requires an App Password — cannot use your Google account password |
| Outlook / Hotmail / M365 | `outlook` | Requires an App Password |
| Fastmail | `fastmail` | Requires an App Password |
| Proton Mail | `protonmail` | Requires the Bridge container — extra setup steps below |
| Any other SMTP relay | `custom` | Set `alert_smtp_host`, `alert_smtp_port`, `alert_smtp_tls` |

---

## Gmail setup

**1. Enable 2-Step Verification** (required before App Passwords are available):
> Google Account → Security → 2-Step Verification → Turn On

**2. Create an App Password:**
> Google Account → Security → 2-Step Verification → App passwords
> https://myaccount.google.com/apppasswords
>
> Choose "Other (Custom name)", name it "Server alerts", and click Generate.
> Copy the 16-character password shown — it will not be displayed again.

**3. Add to `vault/secrets.yml`:**
```yaml
vault_alert_smtp_user: "you@gmail.com"
vault_alert_smtp_password: "abcd efgh ijkl mnop"   # the 16-char App Password
```

**Settings used by this role:** `smtp.gmail.com:587`, STARTTLS.

---

## Outlook / Hotmail / Microsoft 365 setup

**1. Enable two-step verification:**
> Microsoft Account → Security → Advanced security options → Two-step verification
> https://account.microsoft.com/security

**2. Create an App Password:**
> Microsoft Account → Security → Advanced security options → App passwords → Create a new app password
>
> Copy the generated password.

**3. Add to `vault/secrets.yml`:**
```yaml
vault_alert_smtp_user: "you@outlook.com"
vault_alert_smtp_password: "REPLACE_WITH_APP_PASSWORD"
```

**Settings used by this role:** `smtp-mail.outlook.com:587`, STARTTLS.

> **Note for Microsoft 365 (work/school accounts):** Your organisation may block SMTP AUTH. Check with your IT department or use a personal Microsoft account instead.

---

## Fastmail setup

**1. Create an App Password:**
> Fastmail → Settings → Privacy & Security → Integrations → New App Password
> https://app.fastmail.com/settings/security/integrations
>
> Set the scope to **Mail** (read/write). Copy the generated password.

**2. Add to `vault/secrets.yml`:**
```yaml
vault_alert_smtp_user: "you@fastmail.com"
vault_alert_smtp_password: "REPLACE_WITH_APP_PASSWORD"
```

**Settings used by this role:** `smtp.fastmail.com:465`, SSL.

---

## Proton Mail setup

Proton Mail uses end-to-end encryption and does not allow direct SMTP access with a password. The **Proton Mail Bridge** is installed natively on the host as a systemd service — it acts as a local SMTP proxy on `localhost:1025` and handles Proton Mail's encryption transparently. Because it runs independently of Docker, it remains functional even when Docker is stopped or disabled.

### Before you begin — find the right package version

Check the releases page for the current version and verify the filename format:
> https://github.com/ProtonMail/proton-bridge/releases

Update `protonmail_bridge_version` in `group_vars/all.yml` to the version you want to install. The role constructs the download URL from this value, so the version must match an actual release tag exactly.

### Step 1 — Run the playbook to install the bridge

```bash
ansible-playbook playbook.yml --tags nullmailer --ask-vault-pass
```

The bridge is installed and started as the `protonbridge` system user, but cannot relay mail until you complete the one-time login below.

### Step 2 — Complete the one-time interactive login

SSH to the server and enter the bridge CLI running as the `protonbridge` user:

```bash
ssh admin1@server.example.com
sudo -u protonbridge /usr/bin/proton-bridge --cli
```

Inside the CLI:
```
>>> login
Username: you@proton.me
Password: (your Proton Mail account password)
```

After login, the bridge displays a **bridge-generated SMTP password**. This is not your Proton Mail password — the bridge creates a separate credential for local SMTP authentication.

### Step 3 — Save the bridge password to vault

On your workstation:
```bash
ansible-vault edit vault/secrets.yml
```

Add or update:
```yaml
vault_protonmail_email: "you@proton.me"
vault_protonmail_bridge_password: "<bridge-generated-password>"
```

### Step 4 — Re-run to apply nullmailer configuration

```bash
ansible-playbook playbook.yml --tags nullmailer --ask-vault-pass
```

### Checking bridge status and logs

```bash
systemctl status protonmail-bridge
journalctl -u protonmail-bridge -n 50
```

### If the bridge password changes

The bridge password is stable across restarts. It changes only if you explicitly reset it inside the CLI. If mail stops delivering:

```bash
sudo -u protonbridge /usr/bin/proton-bridge --cli
>>> info    # shows current SMTP password
```

Update `vault_protonmail_bridge_password` in vault and re-run `--tags nullmailer`.

---

## Custom SMTP relay

Set these in `group_vars/all.yml`:
```yaml
alert_smtp_provider: custom
alert_smtp_host: "smtp.your-isp.com"
alert_smtp_port: 587
alert_smtp_tls: starttls    # starttls | ssl | none
```

And in `vault/secrets.yml`:
```yaml
vault_alert_smtp_user: "you@your-isp.com"
vault_alert_smtp_password: "your-smtp-password"
```

---

## Verifying delivery

The role sends a test email on every run. If it does not arrive:

```bash
# Check the queue for stuck messages
ls -la /var/spool/nullmailer/queue/

# Check the nullmailer log
journalctl -u nullmailer -n 50

# Force a delivery attempt
systemctl restart nullmailer

# Check /etc/nullmailer/remotes has the right config (credentials redacted by Ansible)
cat /etc/nullmailer/remotes
```

## Variables

| Variable | Default | Description |
|---|---|---|
| `nullmailer_enabled` | `true` | Master switch for this role. When `false`, nullmailer is not installed/configured and every other role's alert email (auditd, fail2ban, ClamAV/AIDE/Lynis, sbom_scan, etc.) silently has nowhere to go — see [Security measures in detail](#security-measures-in-detail) below before disabling. |
| `alert_smtp_provider` | `gmail` | SMTP provider: `gmail`, `outlook`, `fastmail`, `protonmail`, `custom` |
| `alert_email` | — | Destination address for all alerts |
| `from_email` | — | Sender address in outgoing mail headers |
| `alert_email_subject_prefix` | `[SERVER]` | Prefix added to all alert subject lines |
| `alert_smtp_host` | `""` | Custom relay hostname (custom provider only) |
| `alert_smtp_port` | `587` | Custom relay port (custom provider only) |
| `alert_smtp_tls` | `starttls` | TLS mode for custom provider: `starttls`, `ssl`, `none` |
| `protonmail_bridge_version` | `3.12.0` | Bridge package version to install — check [releases 🡽](https://github.com/ProtonMail/proton-bridge/releases) |
| `protonmail_bridge_port` | `1025` | Localhost port the bridge listens on |

## Security measures in detail

### Nullmailer outbound SMTP relay

**Routes all local alert mail through an external provider so alerts survive a local mail-server compromise or outage.**

Many security tools (auditd, AIDE, fail2ban, cron) deliver alerts by sending local email to root. Without an outbound SMTP relay, this mail never leaves the server. Nullmailer forwards all local mail to a configured SMTP provider (Gmail, Mailgun, Proton Mail Bridge, or any SMTP server), with disk queuing for retry when the provider is temporarily unreachable. Alerts route through an external channel that the compromised host cannot intercept.

**`nullmailer_enabled` (default `true`) — optional, enabled by default.** Unlike most other mandatory measures in this playbook, turning this off is not a direct security *weakening* in the "attacker gains access" sense — nullmailer doesn't close or open any attack surface by itself, it only carries mail off the box. The real cost is operational: it is the delivery mechanism that every other role's alerting depends on. Concretely, `auditd` (audit rule triggers), `ids` (fail2ban ban notifications and digests), `security_scanning` (ClamAV, AIDE integrity violations, Lynis findings, logwatch digests), and `sbom_scan` (CVE findings from `cve-scan.sh`) all pipe their output to the local `mail` command with the expectation that nullmailer relays it out. Set `nullmailer_enabled: false` only if you already have an alternative alerting path in place, such as the `webhook` role (`webhook_enabled: true`) forwarding syslog events to Slack/Discord/HTTP, or your own log-shipping pipeline — otherwise every one of those tools keeps firing but you lose all visibility into it, which delays detection of real incidents.
