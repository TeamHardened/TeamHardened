# Role: mail_relay

![Layer: response](../../docs/diagrams/layer-response.svg)

## In one sentence

An alert is only useful if it reaches a person; this role lets the server send email, and nothing else, so every warning the other roles raise lands in the admins' inboxes, off the server, where an intruder cannot delete it.

**Assumes:** [audit trails](../../README.md#monitoring-audit-trails-and-accountability). **Builds on:** nothing. Every alert reaches it through the [base](../base/README.md) role's `host-alert` and the [logging](../logging/README.md) role's alert mailer; [auditd](../auditd/README.md) hands it its low-disk warning directly.

## Concepts

### How alerts leave the host

<details>
<summary>How alerts leave the host</summary>

Every alert takes one path. Alert scripts (scans, digests, update and backup reports) hand their alert to host-alert, which logs it on syslog facility local3 and saves the full report on the server, readable by root only for 90 days. syslog-ng accepts alerts only from root and trusted senders, and passes them to the alert mailer, which sends a summary email, capped per hour and retried until it goes through, to Postfix, the null client with no listening port that queues mail for up to seven days. Postfix sends it over TLS, with the certificate verified, to the SMTP provider, which delivers to the admins' inboxes: the summary and where to read the report. syslog-ng also sends every alert to the remote collector over TLS, buffered on disk, which can send the email instead, and posts selected events to a chat webhook. Only alerts about conditions that stop the logging path, a full disk or a failed syslog-ng, go from host-alert straight to Postfix.

</details>

![How alerts leave the host](diagrams/alert-paths.svg)

Each step belongs to a role: `host-alert` to [base](../base/README.md), syslog-ng and the alert mailer to [logging](../logging/README.md), chat to [webhook](../webhook/README.md), and Postfix to this one. Everything is logged before anything is sent, so the record exists even when an email is lost.

### A summary, not the report

A report can list unpatched vulnerabilities, changed system files and banned addresses. In an email it would sit in plain text at your provider and in every inbox, where one compromised mail account gives it away. So an alert email carries a **summary**, a few lines, and where to read the rest: the full report stays on the server, readable by root only, and you read it over SSH, which already asks for a key and a second factor.

### A null client

A mail server normally does two jobs: it accepts mail from the internet on port 25, and it delivers mail into local mailboxes. A server that only *sends* alerts needs neither, and both are risky: anything listening on port 25 parses whatever strangers send it, and mail delivered to a local mailbox sits on the very machine an intruder controls. A **null client** is a mail server with both jobs removed. Programs hand it a message with the `sendmail` command; it passes the message to your email provider and keeps nothing. This role sets up [Postfix 🡽](https://www.postfix.org/) that way, from each distribution's own repositories, so it gets the distribution's security updates.

### Verified TLS

The server logs in to your provider with a password, so the connection must be private. Encryption alone is not enough: an attacker who can redirect the connection (a hostile network, forged DNS) could answer with their own encrypted connection and collect the password. The server therefore checks the provider's **certificate**, which proves, through a certificate authority both sides trust, that it is really talking to the provider. Only then does it send the password and the alerts.

### Mail for root reaches a person

Many tools send their reports to `root`. On a null client there is no mailbox for root, so those messages are **redirected** to the admins' alert addresses. Outgoing messages also get a real sender: providers refuse mail from an address that is not yours, and receiving servers file mail from made-up host names as spam.

### A queue that waits

Alerts matter most when something is wrong, which is also when a provider outage or an expired password is most likely to go unnoticed. Postfix writes each message to disk the moment it is handed over and retries for up to a week, so an alert about a Friday-night break-in still arrives on Monday once the problem is fixed.

## How this project hardens it

### Security threats addressed

| Threat | Mitigation in the code |
|---|---|
| Alerts read or deleted on the compromised host | [no local delivery](templates/main.cf.j2#L56 "§doc mail.no-local"): every message goes to [the provider](templates/main.cf.j2#L101 "§doc mail.relay") |
| A mail port for attackers to connect to | [every listener disabled](tasks/main.yml#L223 "§doc mail.master-cf"), [loopback only](templates/main.cf.j2#L31 "§doc mail.no-listener") as a second line, whose greeting would name the host but not the mail software or the operating system |
| The SMTP password intercepted on the way to the provider | [TLS with a verified certificate](templates/main.cf.j2#L116 "§doc mail.tls") |
| The SMTP password read from disk or from Ansible output | [root-only credential files](tasks/main.yml#L267 "§doc mail.credentials"), [kept in the vault](../../vault/secrets.yml.example#L28 "§doc mail.vault") |
| Alerts lost during a provider outage | [a week-long disk queue](templates/main.cf.j2#L186 "§doc mail.queue") |
| Alerts rejected or filed as spam | [senders rewritten](templates/sender_rewrite.regexp.j2#L4 "§doc mail.sender-map") to your address |
| Mail to root never read | [redirected to the alert addresses](templates/recipient_rewrite.regexp.j2#L4 "§doc mail.recipient-map") |
| A broken configuration silently stopping all alerts | [checked on every run](tasks/main.yml#L305 "§doc mail.check"), [a test email](tasks/main.yml#L359 "§doc mail.test-email") |
| A tampered Proton Mail Bridge stealing the account | [signature checked](tasks/protonmail_bridge.yml#L236 "§doc mail.bridge-signature") against [a pinned key](tasks/protonmail_bridge.yml#L187 "§doc mail.bridge-key") |

### Security measures in detail

<details id="postfix-null-client-outbound-smtp-relay">
<summary><strong>Postfix null-client outbound SMTP relay</strong></summary>

> **Routes all local alert mail through an external provider, so alerts leave the host even when nobody logs in to read them.**
>
> Without a relay, mail to root never leaves the server, and an attacker who gets in can read or delete it. Postfix forwards every message to your provider as soon as it is written, so the alert sits in a mailbox the compromised host cannot reach. The null client opens no port, so it adds no attack surface; turning it off removes the delivery path that auditd, the ban digests, the integrity and malware scans, the CVE scanner and the update scripts all depend on. Turn it off only if you already have another alerting path, such as the [webhook role](../webhook/README.md) or your own log pipeline.
>
> **Configurable:** [`mail_relay_enabled`](defaults/main.yml#L11 "§doc mail.settings"). **In the code:** [the relay](templates/main.cf.j2#L101 "§doc mail.relay").

</details>

<details id="no-smtp-listener">
<summary><strong>No SMTP listener</strong></summary>

> **Postfix opens no network socket, so the mail system adds nothing for an attacker to connect to.**
>
> A full mail server listening on port 25 is a classic target: open-relay abuse for spam, and bugs in the code that parses what strangers send. The role disables every network service in Postfix's `master.cf`, so mail enters only through `sendmail`. In case a listener is ever re-enabled, Postfix binds to loopback only, and it accepts final delivery for no domain at all.
>
> **In the code:** [every listener disabled](tasks/main.yml#L223 "§doc mail.master-cf"), [loopback only](templates/main.cf.j2#L31 "§doc mail.no-listener"), [no local delivery](templates/main.cf.j2#L56 "§doc mail.no-local").

</details>

<details id="verified-tls-to-the-relay">
<summary><strong>Verified TLS to the relay</strong></summary>

> **Every connection to a public provider is encrypted, and the provider's certificate is checked, so the SMTP password cannot be intercepted.**
>
> TLS is mandatory, the certificate must chain to a certificate authority the system trusts, and its name must match the relay; TLS older than 1.2 is refused. The one exception is the Proton Mail Bridge, which runs on the server itself with a certificate it made for itself: that hop is encrypted but not verified, and it never leaves the loopback interface. For a relay with a private certificate authority, add the authority to the system trust store rather than turning verification off.
>
> **Configurable:** `mail_relay_tls_verify_enabled` (warns when off). **In the code:** [TLS to the relay](templates/main.cf.j2#L116 "§doc mail.tls").

</details>

<details id="smtp-credentials-stored-root-only">
<summary><strong>SMTP credentials stored root-only</strong></summary>

> **The SMTP password is readable by root only and never appears in Ansible output.**
>
> The App Password (or Proton Bridge password) comes from the vault and is written to `/etc/postfix/sasl_passwd` and its compiled map, both owned by root with mode `0600`, without being logged. Postfix reads the map as root before it drops privileges. Anonymous login is never offered. An App Password can only send mail: if one leaks, revoke it at the provider and put a new one in the vault; your account password is not exposed.
>
> **In the code:** [the credential files](tasks/main.yml#L267 "§doc mail.credentials"), [authentication](templates/main.cf.j2#L168 "§doc mail.sasl"), [the vault entries](../../vault/secrets.yml.example#L28 "§doc mail.vault").

</details>

<details id="local-mail-redirected-senders-rewritten">
<summary><strong>Local mail redirected, senders rewritten</strong></summary>

> **Mail to root reaches a human, and every alert carries a sender the provider accepts.**
>
> Every address at this host's own name (`root`, `root@<server_hostname>`, `postmaster@localhost`) is redirected to the alert addresses; the `To:` header keeps the original name, so you can tell which account an alert was meant for. Local senders are rewritten to `alert_email_from`, which passes the provider's sender check and the receiving server's SPF, DKIM and DMARC checks. The parent domain of `server_hostname` is left alone, because it is usually your real mail domain.
>
> **In the code:** [the recipient map](templates/recipient_rewrite.regexp.j2#L4 "§doc mail.recipient-map"), [the sender map](templates/sender_rewrite.regexp.j2#L4 "§doc mail.sender-map"), [where they are applied](templates/main.cf.j2#L81 "§doc mail.rewrite").

</details>

<details id="durable-queue-no-bounce-loops">
<summary><strong>Durable queue, no bounce loops</strong></summary>

> **Alerts survive provider outages for a week, and a broken relay cannot create a mail loop.**
>
> Each message is on disk in `/var/spool/postfix` from the moment `sendmail` accepts it, so a restart or reboot loses nothing. A message that still cannot be delivered after `mail_relay_max_queue_lifetime` bounces to `alert_email_from`; if that bounce cannot be delivered either, Postfix discards it, since it never bounces a bounce. Postfix's own warnings about local problems (disk full, configuration errors) go to the alert addresses.
>
> **Configurable:** `maximal_queue_lifetime` and `bounce_queue_lifetime` in `postfix_main_cf`, Postfix's own names ([the setting](defaults/main.yml#L35 "§doc mail.main-cf")). **In the code:** [queue lifetime and bounces](templates/main.cf.j2#L186 "§doc mail.queue").

</details>

<details id="one-way-to-raise-alerts">
<summary><strong>One way to raise alerts: <code>host-alert</code></strong></summary>

> **No script talks to this role directly: each hands its alert to `host-alert`, which logs it, saves the report and has a summary mailed.**
>
> An alert sent straight to `sendmail` would be missing from the logs and the remote collector, would carry its whole report in plain text, and would skip the hourly cap; `mail(1)` is also a different program on each distribution, with options that disagree. So the only programs that hand mail to Postfix are the alert mailer, `host-alert --direct` for a full disk or a failed syslog-ng, auditd's low-disk warning, and this role's test email. CI fails on any other ([ci/check-alert-path.py](../../ci/check-alert-path.py)). No role installs a `mail` package.
>
> **In the code:** [host-alert](../base/templates/host-alert.j2#L6 "§doc base.host-alert"), [the alert mailer](../logging/files/host-alert-mail.py#L7 "§doc logging.alert-mailer").

</details>

<details id="bridge-updates-and-package-verification">
<summary><strong>Proton Mail Bridge package verification</strong></summary>

> **Every Bridge package is verified against Proton's signing key, whose fingerprint is pinned, before it is installed.**
>
> The Bridge holds your Proton account session and sees every alert, so a tampered package would be a credential thief installed by root. The role downloads Proton's key and stops unless its fingerprint matches the one pinned in the role; checks the package's signature with a keyring holding only that key; and keeps GPG checking on for `dnf` and `zypper`. A signature proves a package came from Proton, not that Proton's release process was sound, so `standalone_tools_update_policy: pinned` adds "only the version you reviewed", checked by its SHA256.
>
> **Configurable:** `standalone_tools_update_policy`, `protonmail_bridge_version` and its checksums. **In the code:** [which version](tasks/protonmail_bridge.yml#L97 "§doc mail.bridge-version"), [the key](tasks/protonmail_bridge.yml#L187 "§doc mail.bridge-key"), [the signature](tasks/protonmail_bridge.yml#L236 "§doc mail.bridge-signature"), [the pinned fingerprint](vars/main.yml#L122 "§doc mail.bridge-fingerprint"), [the pins](../common/defaults/main/updates.yml#L206 "§doc mail.bridge-pins").

</details>

## On your runtime

This role works the same with Podman, Docker, Kubernetes or no container runtime: Postfix and the Proton Mail Bridge run on the server itself, so alerts keep flowing when the containers are stopped.

## Check it yourself

These commands only read, apart from the last two, which send one test message each.

1. **Nothing listens for mail:**

   ```bash
   sudo ss -tlnp | grep -E ':(25|465|587)\b' || echo none
   ```

   Expect `none`. With Proton, the Bridge's own ports on `127.0.0.1` (SMTP on `1025`) are listed by `sudo ss -tlnp | grep bridge`; they are the Bridge, not Postfix.

2. **The relay and the certificate check:**

   ```bash
   postconf relayhost smtp_tls_security_level
   ```

   Expect your provider in `relayhost` and `smtp_tls_security_level = secure` (`encrypt` with Proton).

3. **The password is root's alone:**

   ```bash
   sudo stat -c '%a %U %n' /etc/postfix/sasl_passwd*
   ```

   Expect `600 root` on each file.

4. **Nothing is stuck:**

   ```bash
   sudo postqueue -p
   ```

   Expect `Mail queue is empty`. A queued message shows the reason it is waiting under its entry.

5. **A message reaches your inbox:**

   ```bash
   printf 'To: root\nSubject: hello from %s\n\ntest\n' "$(hostname)" | /usr/sbin/sendmail -t -i
   sudo journalctl -u 'postfix*' -n 5 | grep -o 'status=[a-z]*'
   ```

   Expect `status=sent`, and the message in the alert inboxes from `alert_email_from`, addressed to `root`.

6. **An alert takes the whole path:**

   ```bash
   printf 'Test summary\n\nTest detail\n' | sudo host-alert --tag test --severity notice --subject "Test alert from $(hostname)"
   ```

   Expect, within a minute, an email with `Test summary`, a `sudo less /var/lib/host-alert/reports/…` line and no `Test detail`.

## Running it

### Choosing a provider

Set [`mail_relay_provider`](../common/defaults/main/mail.yml#L5 "§doc mail.provider-setting") and `alert_email_from`, and put the account's credentials in [`vault_mail_relay_smtp_user`](../../vault/secrets.yml.example#L28 "§doc mail.vault") and `vault_mail_relay_smtp_password`. `alert_email_from` must be the account's address or an alias the provider lets you send as.

| Provider | Value | Password to use |
|---|---|---|
| Gmail, Google Workspace | `gmail` | an [App Password 🡽](https://myaccount.google.com/apppasswords) (needs 2-Step Verification) |
| Outlook, Hotmail, Microsoft 365 | `outlook` | an App Password from [account security 🡽](https://account.microsoft.com/security) (needs two-step verification) |
| Fastmail | `fastmail` | an [App Password 🡽](https://app.fastmail.com/settings/security/integrations) with the Mail scope |
| Proton Mail | `protonmail` | the Bridge's own password (below) |
| Any other SMTP relay | `custom` | your relay's; also set `mail_relay_smtp_host`, `mail_relay_smtp_port` and `mail_relay_smtp_tls` |

Your own domain's mail may be one of these: a domain on Google Workspace or Microsoft 365 uses `gmail` or `outlook`, not `custom`. The first run looks up the sender domain's mail servers (its MX records) and [offers the matching provider](../../playbook.yml#L576 "§doc playbook.mail-provider") as the default; `dig +short MX <domain>` shows them.

Use an App Password, never your account password: it can only send mail and you can revoke it alone. Microsoft 365 work and school accounts may have SMTP sign-in blocked by their organisation.

### Proton Mail

Proton Mail does not offer SMTP with a password, so the role installs the **Proton Mail Bridge** on the server (x86_64 only), which Postfix reaches on `127.0.0.1:1025`. It needs one interactive login:

1. Run the playbook with `mail_relay_provider: protonmail`: the Bridge is installed and started as the `protonbridge` user.
2. On the server, log in to your Proton account in the Bridge:

   ```bash
   sudo -u protonbridge /usr/bin/protonmail-bridge --cli
   >>> login
   >>> info          # shows the Bridge's SMTP password
   ```

   With `standalone_tools_update_policy: pinned`, also run `updates autoupdates disable`, so the Bridge's own updater cannot move past the pin.
3. Put the address and the Bridge's SMTP password (not your Proton password) in `vault_protonmail_email` and `vault_protonmail_bridge_password`, and run the playbook again.

The Bridge password stays the same across restarts; `info` shows it again if you need it.

### When something goes wrong

The role sends a test email on every run (`mail_relay_test_email_enabled`). If it does not arrive within a few minutes:

```bash
sudo postqueue -p                      # the reason under each queued message
sudo journalctl -u 'postfix*' -n 50    # TLS, certificate and login results
sudo postqueue -f                      # retry now instead of waiting (a run that changes the relay does too)
```

- **`535 Authentication failed`:** a wrong or revoked App Password.
- **`553` or `550` sender rejected:** `alert_email_from` is not an address the provider lets you send as.
- **`Connection refused` or no such host:** the relay host is wrong; with `custom` and your own domain, check whether its mail is hosted by one of the providers above (`dig +short MX <domain>`).
- **`Connection timed out`:** outgoing port 587 or 465 is blocked by your network; with `firewall_egress_enabled` the firewall role opens it for the relay.
- **Certificate verification failed:** for a custom relay with a private certificate authority, add the authority to the system trust store.
- **Proton:** `systemctl status protonmail-bridge` and `journalctl -u protonmail-bridge -n 50`.

### Bumping the Bridge pin

With `standalone_tools_update_policy: pinned`, read the release notes, then verify and hash both packages yourself (Proton publishes signatures, not checksums):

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

Put the version and the two hashes in [the pins](../common/defaults/main/updates.yml#L206 "§doc mail.bridge-pins") and run the playbook.

## Where it lives in the code

- **Settings you change:** [provider and sender](../common/defaults/main/mail.yml#L5 "§doc mail.provider-setting") (shared, `roles/common`), [the relay's settings](defaults/main.yml#L11 "§doc mail.settings"), [`postfix_main_cf`](defaults/main.yml#L35 "§doc mail.main-cf") ([checked](tasks/main.yml#L71 "§doc mail.main-cf-checks")) and [the Bridge pins](../common/defaults/main/updates.yml#L206 "§doc mail.bridge-pins"), [the credentials](../../vault/secrets.yml.example#L28 "§doc mail.vault") (`secrets.yml`).
- **Postfix**, `templates/main.cf.j2`: [identity](templates/main.cf.j2#L19 "§doc mail.identity") · [no listener](templates/main.cf.j2#L31 "§doc mail.no-listener") · [no local delivery](templates/main.cf.j2#L56 "§doc mail.no-local") · [address rewriting](templates/main.cf.j2#L81 "§doc mail.rewrite") · [the relay](templates/main.cf.j2#L101 "§doc mail.relay") · [TLS](templates/main.cf.j2#L116 "§doc mail.tls") · [authentication](templates/main.cf.j2#L168 "§doc mail.sasl") · [the queue](templates/main.cf.j2#L186 "§doc mail.queue"); the maps: [recipients](templates/recipient_rewrite.regexp.j2#L4 "§doc mail.recipient-map") · [senders](templates/sender_rewrite.regexp.j2#L4 "§doc mail.sender-map")
- **The tasks**, `tasks/main.yml`: [settings checked](tasks/main.yml#L50 "§doc mail.validate") · [every listener disabled](tasks/main.yml#L223 "§doc mail.master-cf") · [credentials](tasks/main.yml#L267 "§doc mail.credentials") · [configuration checked](tasks/main.yml#L305 "§doc mail.check") · [test email](tasks/main.yml#L359 "§doc mail.test-email")
- **The Bridge**, `tasks/protonmail_bridge.yml`: [overview](tasks/protonmail_bridge.yml#L2 "§doc mail.bridge") · [which version](tasks/protonmail_bridge.yml#L97 "§doc mail.bridge-version") · [the key](tasks/protonmail_bridge.yml#L187 "§doc mail.bridge-key") · [the signature](tasks/protonmail_bridge.yml#L236 "§doc mail.bridge-signature"); [the pinned fingerprint](vars/main.yml#L122 "§doc mail.bridge-fingerprint") in `vars/main.yml`.

## Trade-offs

- **Alerts depend on your provider.** A provider outage or a revoked App Password delays alerts until the queue delivers them; the [webhook](../webhook/README.md) and [remote syslog](../logging/README.md) paths do not depend on it.
- **No mail is accepted from other machines.** This role is not a mail server; that needs a full MTA configuration.
- **The Proton Mail Bridge** is a second service holding an account session, and runs on x86_64 only.

## Going further

- [Postfix null client 🡽](https://www.postfix.org/STANDARD_CONFIGURATION_README.html#null_client): the upstream description of this setup.
- [Postfix TLS 🡽](https://www.postfix.org/TLS_README.html): security levels and certificate checks.
- [Verifying the Bridge package 🡽](https://proton.me/support/verifying-bridge-package): Proton's own instructions and key.
