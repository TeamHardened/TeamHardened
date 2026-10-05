# Role: nullmailer

Configures nullmailer as the system MTA (Mail Transfer Agent). nullmailer is outbound-only: it accepts mail from local tools (auditd, AIDE, fail2ban, cron, logwatch) and relays it to an external SMTP provider. If the provider is temporarily unreachable, messages are queued to disk at `/var/spool/nullmailer/queue/` and retried automatically.

## Distribution availability

| Family | nullmailer + mailutils |
|---|---|
| Debian 13 / Ubuntu 26.04 | yes — distribution archive |
| Rocky Linux / AlmaLinux 10 | **no** — not in BaseOS, AppStream or EPEL 10; the role is skipped with a warning |
| openSUSE Leap 16.0 | **no** — mailutils is packaged but nullmailer is not; the role is skipped with a warning |

On Rocky Linux and AlmaLinux 10 neither package exists in any repository this playbook trusts (Fedora's packages have never had an EPEL branch), and openSUSE Leap 16.0 lacks nullmailer, so `nullmailer_available` is `false` for the RedHat and Suse families in `vars/main.yml`. The play keeps going, but **no alert email leaves the host**: every role that alerts by piping to `mail` is silent. Until a mail relay is available for those families, enable another alert path, for example the [webhook role](../webhook/README.md) (`webhook_enabled: true`), which forwards syslog security events to Slack, Discord or any HTTP endpoint.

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

Proton publishes Bridge packages for **x86_64 only**; the play stops on other architectures.

### Before you begin — choose how the Bridge is updated

The Bridge comes from Proton's [GitHub releases 🡽](https://github.com/ProtonMail/proton-bridge/releases) as a `.deb` or `.rpm` . Which version is installed is set by `standalone_tools_update_policy` in `group_vars/all/advanced.yml` (see [Bridge updates and package verification](#bridge-updates-and-package-verification)):

- `auto` (default): nothing to do. Each playbook run installs the newest release, after verifying Proton's signature.
- `pinned`: the role installs exactly `protonmail_bridge_version` (default `3.27.0`), checked against `protonmail_bridge_checksum_deb` / `protonmail_bridge_checksum_rpm` as well as Proton's signature.

### Step 1 — Run the playbook to install the bridge

```bash
ansible-playbook playbook.yml --tags nullmailer --ask-vault-pass
```

The bridge is installed and started as the `protonbridge` system user, but cannot relay mail until you complete the one-time login below.

### Step 2 — Complete the one-time interactive login

SSH to the server and enter the bridge CLI running as the `protonbridge` user:

```bash
ssh admin1@server.example.com
sudo -u protonbridge /usr/bin/protonmail-bridge --cli
```

Inside the CLI:
```
>>> login
Username: you@proton.me
Password: (your Proton Mail account password)
```

After login, the bridge displays a **bridge-generated SMTP password**. This is not your Proton Mail password — the bridge creates a separate credential for local SMTP authentication.

If you use `standalone_tools_update_policy: pinned` , also run `updates autoupdates disable` in the CLI, so the Bridge's own updater cannot move it past your pin (see [Bridge updates and package verification](#bridge-updates-and-package-verification)).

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
sudo -u protonbridge /usr/bin/protonmail-bridge --cli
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
| `standalone_tools_update_policy` | `auto` | `auto`: install the newest Bridge release on each playbook run (signature-verified). `pinned`: install exactly `protonmail_bridge_version` . Shared with Trivy, kube-bench and cloudflared (openSUSE). |
| `protonmail_bridge_version` | `3.27.0` | Bridge version for pinned mode (and the fallback when GitHub is unreachable on a first install) |
| `protonmail_bridge_checksum_deb` / `protonmail_bridge_checksum_rpm` | (v3.27.0 values) | SHA256 of `protonmail-bridge_<version>-1_amd64.deb` / `protonmail-bridge-<version>-1.x86_64.rpm` for pinned mode |
| `protonmail_bridge_port` | `1025` | Localhost port the bridge listens on |

## Security measures in detail

### Bridge updates and package verification

**Every Bridge package is verified against Proton's signing key, whose fingerprint is pinned, before it is installed.**

The Bridge holds your Proton account session and sees every alert this host sends, so a tampered package would be a credential thief installed by root. Before installing, the role:

1. downloads Proton's key from `https://proton.me/download/bridge/bridge_pubkey.gpg` and stops unless its primary fingerprint is exactly `D51E 64D3 E63E DC3E EF78 64CE E2C7 5D68 E623 4B07` (`nullmailer_bridge_gpg_fingerprints` in `vars/main.yml`; key ID `E2C75D68E6234B07` as listed on [Proton's verification page 🡽](https://proton.me/support/verifying-bridge-package));
2. verifies the package's detached signature (`<package>.sig` , which Proton publishes next to each package) with `gpgv` , using a keyring that contains **only** that key;
3. on RHEL/openSUSE, imports the verified key into the RPM database and checks the RPM's embedded signature with `rpm --checksig` . GPG checking stays **on** for `dnf` and `zypper` (earlier versions of this role installed the RPM with GPG checks disabled).

| | `auto` (default) | `pinned` |
|---|---|---|
| Version | Newest release, looked up through the GitHub API on **each playbook run** | Exactly `protonmail_bridge_version` |
| Verified against | Proton's signature (steps 1 to 3) | Proton's signature **and** the SHA256 committed in `protonmail_bridge_checksum_deb` / `_rpm` |
| Newer release | Installed on the next run; the bridge is restarted (nullmailer queues mail meanwhile) | Not installed; each run prints a ⚠️ notice |
| GitHub unreachable | Keeps the installed version (or installs the pinned one, verified, on a fresh host) | Unaffected |

A signature proves a package came from Proton, not that Proton's release process was uncompromised (the [March 2026 Trivy incident](../sbom_scan/README.md#why-pinned-mode-exists-the-march-2026-trivy-compromise) was correctly signed). Pinned mode adds "only what you reviewed" on top. Versions newer than the pin are never downgraded automatically, since the Bridge migrates its stored data on upgrade.

**The Bridge's built-in updater.** The Bridge can also download updates by itself (signed by the same Proton key). In pinned mode, turn it off during the [one-time login](#step-2--complete-the-one-time-interactive-login) so the pin stays authoritative: in the Bridge CLI run `updates autoupdates disable` .

**Bumping the pin:** read the release notes, then verify and hash both packages yourself (Proton publishes signatures, not checksum files):

```bash
V=3.27.0
B=https://github.com/ProtonMail/proton-bridge/releases/download/v$V
curl -sLO https://proton.me/download/bridge/bridge_pubkey.gpg
gpg --show-keys bridge_pubkey.gpg              # fingerprint must be D51E64D3E63EDC3EEF7864CEE2C75D68E6234B07
gpg --dearmor < bridge_pubkey.gpg > bridge.kbx
for f in protonmail-bridge_${V}-1_amd64.deb protonmail-bridge-${V}-1.x86_64.rpm; do
  curl -sLO "$B/$f"; curl -sLO "$B/$f.sig"
  gpgv --keyring ./bridge.kbx "$f.sig" "$f" && sha256sum "$f"   # "Good signature" first
done
```

Put the two hashes in `protonmail_bridge_checksum_deb` / `protonmail_bridge_checksum_rpm` , set `protonmail_bridge_version` , and re-run with `--tags nullmailer` .

### Nullmailer outbound SMTP relay

**Routes all local alert mail through an external provider so alerts survive a local mail-server compromise or outage.**

Many security tools (auditd, AIDE, fail2ban, cron) deliver alerts by sending local email to root. Without an outbound SMTP relay, this mail never leaves the server. Nullmailer forwards all local mail to a configured SMTP provider (Gmail, Mailgun, Proton Mail Bridge, or any SMTP server), with disk queuing for retry when the provider is temporarily unreachable. Alerts route through an external channel that the compromised host cannot intercept.

**`nullmailer_enabled` (default `true`) — optional, enabled by default.** Unlike most other mandatory measures in this playbook, turning this off is not a direct security *weakening* in the "attacker gains access" sense — nullmailer doesn't close or open any attack surface by itself, it only carries mail off the box. The real cost is operational: it is the delivery mechanism that every other role's alerting depends on. Concretely, `auditd` (audit rule triggers), `ids` (fail2ban ban notifications and digests), `security_scanning` (ClamAV, AIDE integrity violations, Lynis findings, logwatch digests), and `sbom_scan` (CVE findings from `cve-scan.sh`) all pipe their output to the local `mail` command with the expectation that nullmailer relays it out. Set `nullmailer_enabled: false` only if you already have an alternative alerting path in place, such as the `webhook` role (`webhook_enabled: true`) forwarding syslog events to Slack/Discord/HTTP, or your own log-shipping pipeline — otherwise every one of those tools keeps firing but you lose all visibility into it, which delays detection of real incidents.
