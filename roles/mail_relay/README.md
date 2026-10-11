# Role: mail_relay

Installs [Postfix 🡽](https://www.postfix.org/) as a send-only **null client**: the smallest useful mail server, which carries this host's alert email to an external SMTP provider and does nothing else. Every alerting role in the playbook (auditd, fail2ban digests, AIDE, ClamAV/rkhunter scans, sbom_scan, the update scripts, Docker rollback notices) hands its message to the local `/usr/sbin/sendmail` command; Postfix relays it over authenticated, certificate-verified TLS. If the provider is unreachable, messages wait in a durable queue in `/var/spool/postfix` and are retried for up to a week.

What the null client does **not** do:

- **listen on the network.** The SMTP server is disabled in `master.cf` , so no port is open, not even on 127.0.0.1. Mail can only enter through the `sendmail` command.
- **deliver mail locally.** There are no local mailboxes; mail to `root`, `postmaster` or any other local account is redirected to the alert recipients.

The same code path runs on all four supported distributions: Postfix is in every target's base repositories (Debian/Ubuntu main, Rocky/AlmaLinux AppStream, openSUSE Leap OSS), so it receives the distribution's security updates. (This role replaced an earlier nullmailer-based one; nullmailer is not packaged for Rocky/AlmaLinux 10 or openSUSE Leap 16, so those hosts sent no alerts at all. The role removes nullmailer and its configuration if it finds them.)

## How alerts leave the host

Email is one of three paths off the host. This role owns the email path; the [webhook](../webhook/README.md) role (off by default) posts selected security events to chat, and the [logging](../logging/README.md) role forwards security logs to a remote collector when `syslog_remote_host` is set. Email and remote syslog queue on disk while their destination is unreachable; webhook posts are held only in syslog-ng's memory queue, so email stays the path of record.

```mermaid
flowchart LR
    subgraph HOST["This host"]
        SRC["Alert scripts and daemons<br/>auditd, AIDE, rkhunter, ClamAV,<br/>fail2ban / IDS digests, updates"] -->|"sendmail -t -i"| PF["Postfix null client<br/>(no listening port)"]
        PF --> Q[("queue<br/>/var/spool/postfix<br/>retried up to 7 days")]
        Q -->|"protonmail only:<br/>STARTTLS to 127.0.0.1:1025"| BR["Proton Mail Bridge"]
        LOGS["syslog messages<br/>auth, kern, daemon,<br/>local4/5/6 (Samhain, Suricata, auditd)"] --> SNG["syslog-ng"]
        SNG --> DB[("disk buffer<br/>/var/spool/syslog-ng")]
    end
    Q -->|"TLS, certificate verified"| SMTP["SMTP provider"]
    BR --> PROTON["Proton Mail"]
    SMTP --> INBOX["Admins' inboxes<br/>(alert_email)"]
    PROTON --> INBOX
    SNG -->|"webhook role: HTTPS POST of<br/>selected security events"| CHAT["Slack, Discord,<br/>Mattermost or generic"]
    DB -->|"logging role: TLS, port 6514,<br/>when syslog_remote_host is set"| COLL["Remote syslog collector"]
```

## Choosing a provider

Set `alert_smtp_provider` in `group_vars/all/quickstart.yml`:

| Provider | Value | Relay | Notes |
|---|---|---|---|
| Gmail | `gmail` | `smtp.gmail.com:587` , STARTTLS | Requires an App Password; your Google account password does not work |
| Outlook / Hotmail / M365 | `outlook` | `smtp-mail.outlook.com:587` , STARTTLS | Requires an App Password |
| Fastmail | `fastmail` | `smtp.fastmail.com:465` , implicit TLS | Requires an App Password |
| Proton Mail | `protonmail` | `127.0.0.1:1025` , STARTTLS | Installs the Proton Mail Bridge on the host; extra setup steps below |
| Any other SMTP relay | `custom` | `alert_smtp_host:alert_smtp_port` | Set `alert_smtp_host`, `alert_smtp_port`, `alert_smtp_tls` |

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

**Settings used by this role:** `smtp.gmail.com:587` , STARTTLS, certificate verified.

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

**Settings used by this role:** `smtp-mail.outlook.com:587` , STARTTLS, certificate verified.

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

**Settings used by this role:** `smtp.fastmail.com:465` , implicit TLS, certificate verified.

---

## Proton Mail setup

Proton Mail uses end-to-end encryption and does not allow direct SMTP access with a password. The **Proton Mail Bridge** is installed natively on the host as a systemd service. It acts as a local SMTP proxy on `127.0.0.1:1025` (Postfix connects to it with STARTTLS) and handles Proton Mail's encryption transparently. Because it runs independently of Docker, it remains functional even when Docker is stopped or disabled.

Proton publishes Bridge packages for **x86_64 only**; the play stops on other architectures.

### Before you begin — choose how the Bridge is updated

The Bridge comes from Proton's [GitHub releases 🡽](https://github.com/ProtonMail/proton-bridge/releases) as a `.deb` or `.rpm` . Which version is installed is set by `standalone_tools_update_policy` in `group_vars/all/advanced.yml` (see [Bridge updates and package verification](#bridge-updates-and-package-verification)):

- `auto` (default): nothing to do. Each playbook run installs the newest release, after verifying Proton's signature.
- `pinned`: the role installs exactly `protonmail_bridge_version` (default `3.27.0`), checked against `protonmail_bridge_checksum_deb` / `protonmail_bridge_checksum_rpm` as well as Proton's signature.

### Step 1 — Run the playbook to install the bridge

```bash
ansible-playbook playbook.yml --tags mail_relay --ask-vault-pass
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

### Step 4 — Re-run to apply the mail relay configuration

```bash
ansible-playbook playbook.yml --tags mail_relay --ask-vault-pass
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

Update `vault_protonmail_bridge_password` in vault and re-run `--tags mail_relay` .

---

## Custom SMTP relay

Set these in `group_vars/all/quickstart.yml`:
```yaml
alert_smtp_provider: custom
alert_smtp_host: "smtp.your-isp.com"
alert_smtp_port: 587
alert_smtp_tls: starttls    # starttls | ssl | none
```

The certificate of a custom relay is verified like any public provider's. If your relay uses a private CA, add that CA to the system trust store (`update-ca-certificates` on Debian/Ubuntu, `update-ca-trust` on Rocky/AlmaLinux, `update-ca-certificates` on openSUSE) rather than turning verification off. `alert_smtp_tls: none` sends the password and every alert in plaintext; the role prints a warning when it is used.

And in `vault/secrets.yml`:
```yaml
vault_alert_smtp_user: "you@your-isp.com"
vault_alert_smtp_password: "your-smtp-password"
```

---

## Verifying delivery

The role sends a test email to `alert_email` on every run (turn this off with `mail_relay_test_email: false`). If it does not arrive within a minute or two:

```bash
# Is the message still queued, and why? (the reason is shown under each entry)
postqueue -p

# Postfix's log: TLS handshake, certificate verification and AUTH results
journalctl -u 'postfix*' -n 50

# Retry everything in the queue now instead of waiting for the next attempt
postqueue -f

# The relay settings in effect
postconf -n | grep -E 'relayhost|tls_security_level|sasl'
```

Common causes: a wrong or revoked App Password (`535 Authentication failed` in the log), a `from_email` the provider will not send as (`553`/`550` sender rejected), or outbound port 587/465 blocked (`Connection timed out`; with `egress_filtering_enabled: true` the firewall role opens it automatically).

To send a message by hand, write the headers yourself and pipe them to `sendmail -t` , exactly as the alert scripts do:

```bash
printf 'To: root\nSubject: hello from %s\n\ntest\n' "$(hostname)" | /usr/sbin/sendmail -t -i
```

`root` is redirected to the alert recipients and the sender is rewritten to `from_email` .

## Variables

| Variable | Default | Description |
|---|---|---|
| `mail_relay_enabled` | `true` | Master switch for this role. When `false`, Postfix is not installed or configured and every other role's alert email (auditd, fail2ban, ClamAV/AIDE/rkhunter, sbom_scan, etc.) has nowhere to go — see [Postfix null-client outbound SMTP relay](#postfix-null-client-outbound-smtp-relay) before disabling. |
| `mail_relay_tls_verify` | `true` | Verify the relay's certificate (chain and host name). `false` keeps encryption but allows a man-in-the-middle to impersonate the relay; see [Verified TLS to the relay](#verified-tls-to-the-relay) . Not used for `protonmail` . |
| `mail_relay_max_queue_lifetime` | `7d` | How long an undeliverable alert keeps being retried before it is given up. |
| `mail_relay_test_email` | `true` | Send a test email on every run that includes this role. |
| `alert_smtp_provider` | `custom` | SMTP provider: `gmail`, `outlook`, `fastmail`, `protonmail`, `custom` |
| `alert_email` | derived | Alert recipients, built from `admin_users[].email` with `alert_level: security` or `all` (comma-separated). Mail to local accounts is redirected here. |
| `from_email` | — | Sender address of every alert. Must be your SMTP account or an alias the provider lets you send as. |
| `alert_email_subject_prefix` | `[SERVER]` | Prefix added to all alert subject lines |
| `alert_smtp_host` | `""` | Custom relay hostname (custom provider only) |
| `alert_smtp_port` | `587` | Custom relay port (custom provider only) |
| `alert_smtp_tls` | `starttls` | TLS mode for custom provider: `starttls` (port 587), `ssl` (implicit TLS, port 465), `none` (plaintext) |
| `standalone_tools_update_policy` | `auto` | `auto`: install the newest Bridge release on each playbook run (signature-verified). `pinned`: install exactly `protonmail_bridge_version` . Shared with Trivy, kube-bench and cloudflared (openSUSE). |
| `protonmail_bridge_version` | `3.27.0` | Bridge version for pinned mode (and the fallback when GitHub is unreachable on a first install) |
| `protonmail_bridge_checksum_deb` / `protonmail_bridge_checksum_rpm` | (v3.27.0 values) | SHA256 of `protonmail-bridge_<version>-1_amd64.deb` / `protonmail-bridge-<version>-1.x86_64.rpm` for pinned mode |
| `protonmail_bridge_port` | `1025` | Localhost port the bridge listens on |

Credentials live in `vault/secrets.yml` : `vault_alert_smtp_user` / `vault_alert_smtp_password` , or `vault_protonmail_email` / `vault_protonmail_bridge_password` for Proton.

## Security measures in detail

### Postfix null-client outbound SMTP relay

**Routes all local alert mail through an external provider, so alerts leave the host even when nobody logs in to read them.**

Many security tools (auditd, AIDE, fail2ban, cron) deliver alerts by sending mail to root. Without a relay, that mail never leaves the server, and an attacker who gets in can read or delete it. Postfix forwards every message to your provider as soon as it is written, with disk queuing for retry when the provider is temporarily unreachable, so the alert sits in a mailbox the compromised host cannot reach.

**`mail_relay_enabled` (default `true`) — optional, enabled by default.** Turning this off is not a direct security *weakening* in the "attacker gains access" sense: the null client opens no port, so it adds no attack surface. The real cost is operational: it is the delivery mechanism that every other role's alerting depends on. Concretely, `auditd` (disk-space warnings), `ids` (fail2ban ban digests), `security_scanning` (ClamAV, AIDE integrity violations, rkhunter findings, logwatch digests), `sbom_scan` (CVE findings from `cve-scan.sh`) and the automatic-update scripts all hand their reports to `/usr/sbin/sendmail` . Set `mail_relay_enabled: false` only if you already have another alerting path, such as the [webhook role](../webhook/README.md) (`webhook_enabled: true`) forwarding syslog events to Slack/Discord/HTTP, or your own log-shipping pipeline. Otherwise every one of those tools keeps firing but you lose all visibility into it, which delays detection of real incidents.

### No SMTP listener

**Postfix opens no network socket, so the mail system adds nothing for an attacker to connect to.**

A full mail server listens on port 25 and parses whatever the internet sends it, which makes it a classic target (open-relay abuse for spam, parser bugs in the SMTP server). A host that only *sends* alerts needs none of that. The role comments out every `inet` service in `/etc/postfix/master.cf` (by default only `smtpd` on port 25), so Postfix's master process binds no port; mail enters only through `sendmail`, which drops it into the queue directory via the setgid `postdrop` helper. As a second line of defence, `inet_interfaces = loopback-only` keeps any re-enabled listener on 127.0.0.1/::1, and `mydestination` is empty with `local_transport = error:…`, so the host accepts final delivery for no domain at all. Check with `ss -tlnp` : nothing should listen on 25, 465 or 587.

To accept mail from other machines you would need a full MTA configuration, which is out of scope for this role.

### Verified TLS to the relay

**Every connection to a public provider is encrypted, and the provider's certificate is checked, so the SMTP password cannot be intercepted.**

Postfix uses security level `secure` (`smtp_tls_security_level`): TLS is mandatory, the certificate must chain to a CA in the system bundle, and its name must match the relay host. Without the certificate check, anyone able to redirect the connection (a hostile network, spoofed DNS) could present their own certificate, collect your App Password and read every alert. Implicit TLS on port 465 (Fastmail, `alert_smtp_tls: ssl`) uses `smtp_tls_wrappermode = yes` ; STARTTLS on 587 refuses to continue unless the upgrade succeeds. TLS 1.0 and 1.1 are refused.

**Proton Mail Bridge is the one exception.** The Bridge listens on 127.0.0.1 with a self-signed certificate that it generates during setup, so no public CA can vouch for it, and Postfix uses level `encrypt` (TLS required, certificate not verified) for this hop only. The connection never leaves the loopback interface, so there is no network for a man-in-the-middle to sit on; the Bridge itself encrypts everything it sends on to Proton.

`mail_relay_tls_verify: false` downgrades public providers to `encrypt` as well; the role prints a warning when it is set. For a relay with a private CA, add that CA to the system trust store instead.

### SMTP credentials stored root-only

**The SMTP password is readable by root only and never appears in Ansible output.**

The App Password (or Proton Bridge password) comes from `vault/secrets.yml` and is rendered into `/etc/postfix/sasl_passwd` with `no_log: true` , owned `root:root` mode `0600` . `postmap` compiles it into the indexed map Postfix reads (`sasl_passwd.db` on Debian/Ubuntu, `sasl_passwd.lmdb` on Rocky/AlmaLinux 10 and openSUSE Leap 16, whose Postfix supports only LMDB); the compiled map is also forced to `0600` . Postfix opens the map as root before it drops privileges, so the unprivileged `postfix` user never needs to read it. The map type is set explicitly with `default_database_type` and checked against `postconf -m` , so a plain `postmap` and Postfix's lookups always agree. `smtp_sasl_security_options = noanonymous` allows the PLAIN/LOGIN mechanisms every provider uses (protected by the TLS session) but never anonymous login.

An App Password can only send mail. If one leaks, revoke it at the provider and put a new one in the vault; your main account password is not exposed.

### Local mail redirected, senders rewritten

**Mail to root reaches a human, and every alert carries a sender the provider accepts.**

- **Recipients.** `virtual_alias_maps` (`/etc/postfix/recipient_rewrite.regexp`) redirects every address at this host's own name (`root@<server_hostname>`, `postmaster@localhost`, a bare `root`) to `alert_email` . This is what makes auditd's email action, cron output and `sendmail root` arrive in an inbox. Only the envelope is rewritten; the `To:` header still shows the original local name, so you can tell which account an alert was meant for.
- **Senders.** `sender_canonical_maps` (`/etc/postfix/sender_rewrite.regexp`) rewrites local senders such as `root@<server_hostname>` to `from_email` , in the envelope and the `From:` header. Providers reject a sender that is not your account or a verified alias, and receiving servers check the sender domain with SPF, DKIM and DMARC; a made-up host name fails all three and the alert is rejected or filed as spam.

The parent domain of `server_hostname` is deliberately not rewritten: it is usually your real mail domain, and redirecting it would swallow mail to real colleagues. Do not use an address at `server_hostname` itself as an alert recipient; it would be redirected to itself (Postfix detects the loop and refuses the message).

### Durable queue, no bounce loops

**Alerts survive provider outages for a week, and a broken relay cannot create a mail loop.**

Postfix stores each message in its queue on disk (`/var/spool/postfix`) as soon as `sendmail` accepts it, so a restart or reboot loses nothing, and retries failed deliveries with a back-off from 5 minutes to about an hour. `maximal_queue_lifetime` is raised from Postfix's 5 days to `mail_relay_max_queue_lifetime` (7 days), long enough to notice and fix an expired App Password or a provider outage over a long weekend; an alert about a Friday-night break-in still arrives on Monday.

When a message finally expires, the bounce notice goes to `from_email` through the same relay with `bounce_queue_lifetime = 1d` . If the relay is still broken that bounce cannot be delivered either, and Postfix discards it: it never bounces a bounce, so no loop is possible. `notify_classes = resource, software` sends Postfix's own warnings about local problems (disk full, configuration errors) to `postmaster`, which is redirected to `alert_email` like root's mail.

### One way to send alerts: `sendmail -t`

**Every alert script writes complete headers and pipes them to `/usr/sbin/sendmail -t -i` , so alerts behave the same on every distribution.**

`mail(1)` is a different program on each distribution (GNU mailutils, s-nail, bsd-mailx), and the options disagree: `-a` appends a header in one and attaches a file in another. An earlier review of this playbook found alert scripts passing `-a "From: …"` , which made alerts vanish silently on RHEL-family hosts. `sendmail` is part of Postfix itself, takes the recipients from the `To:` header (`-t`), and `-i` stops a line containing only `.` from ending a report early. The scripts converted to this pattern are the fail2ban digest, the firewall's egress digest, the AIDE and rootkit/malware scans, the CVE scanner, the Docker update/rollback and failure notices, the project-admin notifier, the BunkerWeb updater, the vendor-package updater, the openSUSE security-update script and dnf-automatic (which uses its `command_email` emitter, because its plain `email` emitter needs an SMTP listener on localhost). No role installs a `mail` package any more.

### Known limitations

- **Samhain (Debian/Ubuntu)** has its own built-in SMTP client and cannot use `sendmail` . With no SMTP listener to hand its mail to, it tries to deliver directly to the recipient's mail exchanger on port 25, which most providers and cloud networks block. Its events also go to syslog, which the webhook role and remote syslog forward.
- **unattended-upgrades (Debian/Ubuntu)** chooses between `sendmail` and `mail` on its own; both reach Postfix.

### Bridge updates and package verification

**Every Bridge package is verified against Proton's signing key, whose fingerprint is pinned, before it is installed.**

The Bridge holds your Proton account session and sees every alert this host sends, so a tampered package would be a credential thief installed by root. Before installing, the role:

1. downloads Proton's key from `https://proton.me/download/bridge/bridge_pubkey.gpg` and stops unless its primary fingerprint is exactly `D51E 64D3 E63E DC3E EF78 64CE E2C7 5D68 E623 4B07` (`mail_relay_bridge_gpg_fingerprints` in `vars/main.yml`; key ID `E2C75D68E6234B07` as listed on [Proton's verification page 🡽](https://proton.me/support/verifying-bridge-package));
2. verifies the package's detached signature (`<package>.sig` , which Proton publishes next to each package) with `gpgv` , using a keyring that contains **only** that key;
3. on RHEL/openSUSE, imports the verified key into the RPM database and checks the RPM's embedded signature with `rpm --checksig` . GPG checking stays **on** for `dnf` and `zypper` (earlier versions of this role installed the RPM with GPG checks disabled).

| | `auto` (default) | `pinned` |
|---|---|---|
| Version | Newest release, looked up through the GitHub API on **each playbook run** | Exactly `protonmail_bridge_version` |
| Verified against | Proton's signature (steps 1 to 3) | Proton's signature **and** the SHA256 committed in `protonmail_bridge_checksum_deb` / `_rpm` |
| Newer release | Installed on the next run; the bridge is restarted (Postfix queues mail meanwhile) | Not installed; each run prints a ⚠️ notice |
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

Put the two hashes in `protonmail_bridge_checksum_deb` / `protonmail_bridge_checksum_rpm` , set `protonmail_bridge_version` , and re-run with `--tags mail_relay` .

