# Role: ssh

![Layer: access](../../docs/diagrams/layer-access.svg)

## In one sentence

SSH is how admins (and Ansible itself) reach the server, so this role makes sure that only a named admin holding both their key **and** their phone gets a shell, over modern encryption, with every login recorded.

**Assumes:** [strong authentication](../../README.md#strong-authentication) and [least privilege](../../README.md#principle-of-least-privilege). **Builds on:** the [users](../users/README.md) role (the admin accounts and their keys) and the [firewall](../firewall/README.md) (the rate limit in front of SSH).

## Concepts

### Why SSH needs hardening

SSH gives a remote shell, and on an admin account a shell is one `sudo` away from controlling the whole server. Every address on the internet is scanned for SSH around the clock, and a stock installation answers with a password prompt: automated tools try leaked and common passwords against it all day. Hardening SSH means making a successful login need things a scanner cannot have.

### Proving who you are: a key and a second factor

An **SSH key** is a pair. The private half stays on your laptop; the public half goes on the server. To log in, the server sends a random challenge and your laptop signs it with the private key. Nothing secret crosses the network and there is nothing to guess, so password scanners get nowhere.

But a private key is a file, and files get copied: from a stolen laptop, a leaked backup, a CI system. So this role adds a **second factor**, a TOTP code (time-based one-time password). When you enroll, your phone and the server share a secret; every 30 seconds both compute the same six-digit code from it. Someone who copied your key file still does not have your phone. Two factors mean an attacker must steal two different things.

### Proving the server is the server: host keys

Authentication works both ways. The server has its own key pair, the **host key**. The first time you connect, `ssh` shows its fingerprint and remembers it; if it ever changes, `ssh` refuses to continue, because someone may be impersonating the server to capture your login. This role uses only modern host key types (Ed25519, ECDSA-384).

### Your own account, then sudo

Nobody logs in as `root`. Each admin logs in to their own account and uses `sudo` for administrative commands, so the audit trail says "alice restarted the database", not "root did". The [users](../users/README.md) role creates those accounts; this role makes them the only way in.

### Walkthrough: an admin logs in

![An admin login, step by step](diagrams/login.svg)

A login passes six controls in order. Each one stops something the others do not:

1. **Firewall rate limit** ([firewall](../firewall/README.md)): an address that has opened 6 or more connections in the last 30 seconds is refused until it slows down, which throttles floods of login attempts. With [port knocking](../knockd/README.md) or a VPN, SSH is closed or private before this step.
2. **AllowGroups** ([below](#allowgroups-restriction)): sshd accepts only members of the admin group, so service accounts such as `www-data` can never log in, even with a key.
3. **SSH key** ([below](#public-key--totp-two-factor-authentication)): the laptop proves it holds the private key; passwords are not accepted at all.
4. **TOTP code**: the six-digit code from the admin's phone. Steps 3 and 4 are both required.
5. **sudo** ([users](../users/README.md)): administrative commands run through `sudo`, which records the whole session.
6. **Audit trail** ([auditd](../auditd/README.md), [logging](../logging/README.md)): every command run as root is logged under the admin's own identity and, with remote syslog, copied off the server where an intruder cannot erase it.

## How this project hardens it

### Security threats addressed

| Threat | Mitigation |
|---|---|
| Password brute-force | `PasswordAuthentication no` — no password to guess |
| Stolen SSH key | `AuthenticationMethods publickey,keyboard-interactive` — key alone is insufficient; TOTP code also required |
| Root login | `PermitRootLogin no` — privilege escalation must go through named admin accounts + sudo |
| Non-admin SSH access | `AllowGroups {{ admin_group }}` — all other accounts are rejected before authentication |
| Weak crypto | KexAlgorithms / Ciphers / MACs restricted to modern algorithms without known weaknesses |
| Lateral movement via agent forwarding | `AllowAgentForwarding no` |
| Firewall bypass via tunnel | `PermitTunnel no`, `GatewayPorts no` |
| Weak host keys | DSA (broken) and RSA removed; Ed25519 and ECDSA-384 generated |
| Cloud image permissive defaults | Conflicting drop-ins in `sshd_config.d/` removed |

### What the role changes on the server

1. **Installs** `openssh-server` (or `openssh` on SUSE) and the Google Authenticator PAM module.
2. **Removes conflicting cloud-image drop-ins** in `/etc/ssh/sshd_config.d/` (e.g. `50-cloud-init.conf`) that re-enable weak settings like `PasswordAuthentication yes`.
3. **Deploys a hardened `sshd_config`** — validated with `sshd -t` before placement to prevent deploying a broken config.
4. **Deploys a PAM config** (Pluggable Authentication Modules) that routes the keyboard-interactive step through `pam_google_authenticator`, requiring a TOTP code as the second factor.
5. **Regenerates host keys** — removes DSA and RSA keys, generates Ed25519 and ECDSA-384 if missing.
6. **Enables and starts** the sshd service.
7. **Deploys `/usr/local/sbin/setup-totp.sh`** and prints a reminder to enroll TOTP.

### Two-factor authentication flow

![How sshd decides whether a login gets a session](diagrams/totp-flow.svg)

sshd runs five checks in order. A user outside the admin group, or a key that matches no entry in `authorized_keys`, is rejected. If TOTP is off (`ssh_totp_enabled: false`) the key alone opens a session. Otherwise an admin who has enrolled must type a valid code. An admin who has not enrolled yet gets in on the key alone, but only during the bootstrap window that `ssh_totp_allow_unenrolled` keeps open (see [TOTP enrollment](#totp-enrollment)). Every rejection is logged and counted by fail2ban.

An attacker needs **both** the admin's private key file **and** physical access to their TOTP device.

> **PAM control flow.** The keyboard-interactive step is evaluated by `/etc/pam.d/sshd`: `auth required pam_google_authenticator.so nullok`, then `auth required pam_permit.so` — the pattern documented upstream. A correct code succeeds; a wrong code fails, and because `required` failures are remembered to the end of the stack, `pam_permit` cannot rescue it. An admin who has not enrolled yet (no `~/.google_authenticator`) makes the module return `PAM_IGNORE` under `nullok` — not success — and `pam_permit` supplies the success, so they get in on their key alone during the bootstrap window (see [TOTP enrollment](#totp-enrollment)). Earlier versions used `sufficient` + `pam_deny`: `PAM_IGNORE` fell through to `pam_deny`, so every unenrolled admin was locked out; they also passed `user=root`, which makes the module accept only a root-owned secret file and refused every enrolled admin too.
>
> The secret file is created by the admin with `setup-totp.sh` (owned by them, mode `0400`); the module reads it as that user and rejects it if anyone else owns or can read it. Trade-off, as upstream: the TOTP seed is readable by the admin's own processes, so malware running as that admin could copy it. The second factor still stops a stolen SSH key from being used on another machine, which is its purpose.

### Account and session stacks

Only the **auth** phase of `/etc/pam.d/sshd` is replaced. The **account** and **session** phases mirror each distribution's own stock `/etc/pam.d/sshd`, so the template has one branch per family (comments in [`templates/pam_sshd.j2`](templates/pam_sshd.j2) explain every line kept or dropped).

On every family the session stack runs **`pam_loginuid`** (required), which records the admin's UID as the session's kernel *audit UID*. It is inherited by everything the session starts and is not changed by `sudo` or `su`, so auditd attributes `root` actions to the admin who logged in (`ausearch -ua <uid>`); without it every SSH session's audit UID is unset (`4294967295`) and the auditd role's per-admin rules see nothing. `pam_keyinit force revoke` (optional) gives each session its own kernel keyring and revokes it at logout, and `pam_motd` shows the base role's `/etc/motd` (sshd's own `PrintMotd` is off).

<details>
<summary><strong>Debian / Ubuntu</strong> — <code>common-account</code>, <code>common-session</code></summary>

Includes `common-account` and `common-session`, as the stock file does. `pam_selinux` close/open is kept (no-ops under AppArmor); `pam_mail` is dropped (there is no local mail delivery); the locale comes from `/etc/default/locale`.

</details>

<details>
<summary><strong>Rocky Linux / AlmaLinux</strong> — <code>password-auth</code>, <code>postlogin</code></summary>

Includes `password-auth` (the authselect profile for *remote* logins, not `system-auth`) and `postlogin`. Keeps `pam_sepermit`, `pam_selinux` close/open around the session, and `pam_namespace`.

</details>

<details>
<summary><strong>openSUSE</strong> — <code>common-account</code> / <code>common-session</code> + <code>postlogin-*</code></summary>

Includes `common-account` / `common-session` plus `postlogin-*` (generated by pam-config). openSUSE has no `system-auth`; earlier versions included it, which broke the account and session phases there. `pam_limits` is added (it is not in the stock stack) so the base role's core-dump ban applies.

</details>

### Post-quantum cryptography status

**Key exchange is post-quantum hybrid.** `KexAlgorithms` starts with `mlkem768x25519-sha256` (ML-KEM-768 from NIST Federal Information Processing Standard (FIPS) 203, combined with X25519), then `sntrup761x25519-sha512` (NTRU Prime + X25519). A hybrid session key stays secret unless an attacker breaks BOTH halves, which defends against **harvest-now-decrypt-later (HNDL)**: an adversary recording SSH traffic today and decrypting it once a Cryptographically Relevant Quantum Computer (CRQC) exists. Every supported distribution's OpenSSH (Rocky/AlmaLinux 10 9.9, Debian 13 and Leap 16 10.0, Ubuntu 26.04 10.2) has both. The role probes `sshd -T` before rendering the list, so an older sshd gets only the algorithms it knows instead of a config that fails `sshd -t`.

Classical algorithms (`curve25519-sha256`, `diffie-hellman-group16/18`) stay at the end of the list as a fallback, so clients without a hybrid (OpenSSH < 9.0, older PuTTY) still connect. Check what a connection negotiated with `ssh -v you@server true 2>&1 | grep 'kex: algorithm'` ; OpenSSH 10.1+ clients also warn "connection is not using a post-quantum key exchange algorithm" when they fall back.

**Rocky/AlmaLinux crypto-policies:** the system-wide crypto policy writes its own sshd algorithm list to `/etc/ssh/sshd_config.d/40-redhat-crypto-policies.conf` . The role's `sshd_config` has no `Include` line, so sshd never reads that drop-in and the role's list is authoritative. The policy still governs the host's `ssh` client, OpenSSL and GnuTLS.

The rest of the suite is still classical:

| Component | Algorithm | Quantum status | Replacement when available |
|---|---|---|---|
| Key exchange | `mlkem768x25519-sha256`, `sntrup761x25519-sha512` (preferred) | Hybrid post-quantum | Done |
| Key exchange (fallback) | `curve25519-sha256`, `diffie-hellman-group16/18` | Broken by Shor's algorithm | Used only by clients without a hybrid |
| Host key signatures | `ecdsa-sha2-nistp384/256`, `rsa-sha2-512/256` | Broken by Shor's algorithm | ML-DSA (NIST FIPS 204) |
| Host key / user auth | `ssh-ed25519` | Not directly broken by Shor's; not provably PQC-safe | Hybrid Ed25519+ML-DSA |
| Symmetric ciphers | AES-256-GCM, ChaCha20-Poly1305 | Safe (Grover's halves to ~128-bit) | No change needed |
| MACs | HMAC-SHA2-512-etm, HMAC-SHA2-256-etm | Safe at current key sizes | No change needed |

Host-key forgery needs a quantum computer *during* the connection, so it is not an HNDL risk. OpenSSH does not ship post-quantum host-key signatures yet; comments in `templates/sshd_config.j2` mark the lines to update. See [PQC_ROADMAP.md](../../PQC_ROADMAP.md) for the full phased plan.

### Security measures in detail

The measures are applied in the order listed. Expand each to read what it does and what threat it mitigates.

<details id="public-key--totp-two-factor-authentication">
<summary><strong>Public key + TOTP two-factor authentication</strong></summary>

> **Login requires both a private key <em>and</em> a time-based code — a stolen key alone grants nothing.**
>
> A single authentication factor is a single point of failure. SSH private keys can be stolen from developer laptops, exfiltrated from CI systems, or exposed in leaked backups. TOTP (time-based one-time passwords, compatible with Google Authenticator and Authy) adds a second factor that requires physical access to the admin's phone. With `AuthenticationMethods publickey,keyboard-interactive`, an attacker needs both the key file *and* the phone to log in — a realistic protection even against sophisticated adversaries.
>
> **Configurable:** `ssh_totp_enabled` (default `true`). Disabling drops SSH to key-only authentication — a 🚨 DANGER-level escape hatch; use only for a short, deliberate window.
>
> [Read more 🡽](https://github.com/google/google-authenticator-libpam)

</details>

<details id="password-authentication-disabled">
<summary><strong>Password authentication disabled</strong></summary>

> **Eliminates credential-stuffing and brute-force attacks at the SSH layer entirely.**
>
> The internet's background radiation of SSH scanners runs 24/7, trying millions of username/password combinations against any open port 22. With `PasswordAuthentication no`, these attempts fail instantly regardless of what password is tried — there is no password-based login path to attack. This makes fail2ban's job easier (it still catches persistent key-based probers) and eliminates the entire class of credential-guessing attacks.
>
> **Configurable:** `ssh_disable_password_authentication` (default `true`). Disabling re-enables password logins — a 🚨 DANGER-level escape hatch; use only for a short, deliberate window.
>
> [Read more 🡽](https://infosec.mozilla.org/guidelines/openssh)

</details>

<details id="root-login-disabled">
<summary><strong>Root login disabled</strong></summary>

> **Forces privilege escalation through sudo, which is logged, rather than allowing a direct root session.**
>
> A direct root SSH login leaves no record of which human performed which action — the audit trail says "root did X" but not "Alice, who had root access, did X." Disabling root login (`PermitRootLogin no`) forces every admin to log in as their named account and use `sudo` to elevate. Every sudo invocation is logged with the original username, creating an attributable audit trail even after escalation.
>
> **Configurable:** `ssh_disable_root_login` (default `true`). Disabling re-enables direct root login — a 🚨 DANGER-level escape hatch; use only for a short, deliberate window.
>
> [Read more 🡽](https://infosec.mozilla.org/guidelines/openssh)

</details>

<details id="ed25519-and-ecdsa-384-host-keys-only">
<summary><strong>Ed25519 and ECDSA-384 host keys only</strong></summary>

> **Replaces legacy RSA-2048 and DSA host keys with modern elliptic-curve keys that resist classical attacks.**
>
> RSA-2048 is considered safe today but requires much larger keys than elliptic-curve alternatives for equivalent security. DSA is limited to 1024 bits by its standard and is vulnerable to catastrophic key recovery if the random nonce is ever reused — a problem that has bitten real implementations. Ed25519 provides ~128-bit security with a 32-byte key and constant-time operations that resist timing attacks. The old key files are removed to prevent clients from accidentally negotiating the weaker algorithms.
>
> **Configurable:** `ssh_modern_host_keys_only` (default `true`). Disabling generates and offers a 3072-bit RSA host key alongside Ed25519/ECDSA for legacy client compatibility (DSA remains unsupported by modern OpenSSH regardless) — a 🚨 DANGER-level escape hatch; use only to interoperate with a client that cannot negotiate Ed25519/ECDSA.
>
> [Read more 🡽](https://infosec.mozilla.org/guidelines/openssh)

</details>

<details id="restricted-cipher-mac-and-key-exchange-suite">
<summary><strong>Restricted cipher, MAC, and key-exchange suite</strong></summary>

> **Allows only AEAD ciphers and Encrypt-Then-MAC to prevent padding oracle and BEAST-class attacks.**
>
> CBC-mode ciphers like AES-128-CBC are vulnerable to padding oracle attacks (BEAST, Lucky13, POODLE) because the server's error response when decryption fails leaks information about the plaintext. AEAD ciphers (ChaCha20-Poly1305, AES-256-GCM) encrypt and authenticate in a single step with no padding to oracle. Similarly, MAC-then-Encrypt MACs (hmac-sha2-256 without -etm) authenticate plaintext, which leaks timing information; Encrypt-then-MAC (-etm variants) authenticate ciphertext, eliminating this leak entirely. Key exchange prefers the post-quantum hybrids described in [Post-quantum cryptography status](#post-quantum-cryptography-status) and drops 2048-bit Diffie-Hellman and the NIST-curve ECDH variants.
>
> **Configurable:** `ssh_restrict_algorithms` (default `true`). Disabling falls back to OpenSSH's compiled-in default algorithm lists for the installed version — a 🚨 DANGER-level escape hatch; use only to interoperate with a legacy client/appliance.
>
> [Read more 🡽](https://infosec.mozilla.org/guidelines/openssh)

</details>

<details id="ssh-agent-forwarding-disabled">
<summary><strong>SSH agent forwarding disabled</strong></summary>

> **Prevents a compromised server from using your forwarded agent to authenticate to other machines.**
>
> SSH agent forwarding lets a remote server ask your local SSH agent to sign authentication requests — useful for pivoting through bastion hosts. But if the server you connect to is compromised, its root user can use the forwarded agent socket to authenticate to any other server your key grants access to, for the duration of your connection. With `AllowAgentForwarding no`, the agent socket is never created on the remote side, eliminating this lateral movement path even on a fully-compromised host.
>
> **Configurable:** `ssh_disable_agent_forwarding` (default `true`). Disabling re-enables agent forwarding globally — an ⚠️ WARNING-level escape hatch; prefer scoping it to specific users/hosts via a `Match` block instead.
>
> [Read more 🡽](https://man.openbsd.org/sshd_config)

</details>

<details id="maxauthtries-and-maxstartups-rate-limiting">
<summary><strong>MaxAuthTries and MaxStartups rate limiting</strong></summary>

> **Limits authentication attempts per connection and drops excess unauthenticated connections probabilistically.**
>
> `MaxAuthTries 3` forces an attacker to disconnect and reconnect after 3 failed attempts, generating a new audit event each time and giving fail2ban more observable events to trigger on. `MaxStartups 10:30:60` probabilistically drops new unauthenticated connections once 10 are already open (30% chance, rising to 100% at 60), preventing resource exhaustion from parallel connection floods. Together they make both sequential and parallel brute-force attacks slower and louder.
>
> ⚠️ **Self-lockout with many keys:** every public key your `ssh-agent` offers counts as one attempt, even keys this server has never seen. With 3 or more keys loaded, ssh can use up all 3 tries before it reaches the right one and fail with "Too many authentication failures" (and the failures count toward a fail2ban ban). Tell ssh to offer only the key for this server, in `~/.ssh/config` on your workstation:
>
> ```
> Host myserver
>     HostName server.example.com
>     IdentityFile ~/.ssh/id_ed25519_myserver
>     IdentitiesOnly yes
> ```
>
> **Configurable:** `ssh_rate_limiting_enabled` (default `true`). Disabling falls back to OpenSSH's defaults (`MaxAuthTries 6`, `MaxStartups 10:30:100`) — a low-stakes ⚠️ NOTE-level escape hatch.
>
> [Read more 🡽](https://man.openbsd.org/sshd_config)

</details>

<details id="allowgroups-restriction">
<summary><strong>AllowGroups restriction</strong></summary>

> **Only members of the admin group can connect via SSH — other system accounts are silently blocked.**
>
> Linux systems accumulate service accounts (www-data, postgres, nobody) that should never have SSH access. `AllowGroups admin` means that even if an attacker discovers a valid username for one of these accounts (via LDAP enumeration, a web app error, etc.) and somehow gets a key installed, the SSH daemon refuses the connection before authentication begins. Only accounts explicitly added to the `admin` group are reachable.
>
> **Configurable:** `ssh_allowgroups_enabled` (default `true`). Disabling removes the group restriction entirely (OpenSSH's unrestricted default) — an ⚠️ WARNING-level escape hatch.
>
> [Read more 🡽](https://man.openbsd.org/sshd_config)

</details>

<details id="verbose-ssh-logging-with-key-fingerprints">
<summary><strong>Verbose SSH logging with key fingerprints</strong></summary>

> **Records the public key fingerprint on every login so compromised keys can be identified after an incident.**
>
> Default SSH logging records that someone logged in but not *which key* they used. If you later discover that a developer's laptop was stolen and their key was used to access your server, you need to know which key it was to correlate the timeline. `LogLevel VERBOSE` adds the key fingerprint to every authentication event. Combined with `authorized_keys` management in this playbook, you can match the fingerprint to a named person.
>
> **Configurable:** `ssh_verbose_logging_enabled` (default `true`). Disabling falls back to `LogLevel INFO` (fingerprints no longer logged) — a low-stakes ⚠️ NOTE-level escape hatch.
>
> [Read more 🡽](https://man.openbsd.org/sshd_config)

</details>

<details id="pre-login-warning-banner">
<summary><strong>Pre-login warning banner</strong></summary>

> **Displays a legal warning before the login prompt, establishing that the system is private.**
>
> In many jurisdictions, prosecuting unauthorized access requires demonstrating that the system was not publicly accessible and that the intruder was warned. A pre-login banner (displayed via `/etc/issue.net` before any credentials are entered) establishes both facts in the server's own log and in any session recording. It is a low-effort legal prerequisite for the cases where you need to involve law enforcement.
>
> **Configurable:** `ssh_login_banner_enabled` (default `true`). Disabling sets `Banner none`, so sshd no longer displays the warning before the login prompt — a low-stakes ⚠️ NOTE-level escape hatch.
>
> [Read more 🡽](https://man.openbsd.org/sshd_config)

</details>

## Check it yourself

These commands only read; they are safe on a production server. Run them on the server unless the step says otherwise.

1. **The effective sshd settings** (what sshd actually uses, after every include and default):

   ```bash
   sudo sshd -T | grep -Ei '^(passwordauthentication|permitrootlogin|authenticationmethods|allowgroups|maxauthtries|allowagentforwarding|loglevel) '
   ```

   Expect, in some order: `passwordauthentication no`, `permitrootlogin no`, `authenticationmethods publickey,keyboard-interactive`, `allowgroups admins`, `maxauthtries 3`, `allowagentforwarding no`, `loglevel VERBOSE`.

2. **Only modern host keys:**

   ```bash
   ls /etc/ssh/ssh_host_*_key.pub
   ```

   Expect exactly `ssh_host_ecdsa_key.pub` and `ssh_host_ed25519_key.pub`.

3. **No password prompt, and a post-quantum key exchange.** From your workstation, try to log in without your key:

   ```bash
   ssh -v -o PubkeyAuthentication=no you@server true 2>&1 | grep -E 'kex: algorithm|Permission denied'
   ```

   Expect `kex: algorithm: mlkem768x25519-sha256` and `Permission denied (publickey).`: the server never offers a password.

4. **Logins in the log.** After a normal login:

   ```bash
   sudo journalctl -t sshd -t sshd-session --since today | grep -E 'Accepted|not allowed'
   ```

   A login shows two lines, one per factor: `Accepted key ED25519 SHA256:… found at /home/you/.ssh/authorized_keys:1`, then `Accepted keyboard-interactive/pam for you from …`. The fingerprint tells you which key was used. A refused service account shows `User www-data from … not allowed because none of user's groups are listed in AllowGroups`. (OpenSSH 10, on Debian 13, Ubuntu 26.04 and openSUSE Leap 16, logs logins as `sshd-session`; older versions as `sshd`.)

5. **Your TOTP secret is yours alone:**

   ```bash
   ls -l ~/.google_authenticator
   ```

   Expect `-r--------` owned by you. Any other owner or mode, and the PAM module refuses the file.

## TOTP enrollment

After the role runs, each admin must enroll their phone as a TOTP device **before `ssh_totp_allow_unenrolled` is set to `false`**:

```bash
# Run as each admin user (not as root):
/usr/local/sbin/setup-totp.sh
```

The script displays a QR code. Scan it with Google Authenticator, Authy, or any RFC (Request for Comments) 6238-compatible TOTP app. Save the emergency scratch codes in a password manager.

Once **all** admins have enrolled, set `ssh_totp_allow_unenrolled: false` in `group_vars/all/advanced.yml` (this drops `nullok` from the PAM line) and re-run:

```bash
ansible-playbook playbook.yml --tags ssh --ask-vault-pass
```

Until then, an admin who has not enrolled TOTP can log in with only their SSH key — this is intentional for the bootstrap period. The script writes `~/.google_authenticator` in the home directory from the account's passwd entry, owned by the admin with mode `0400`; do not `chown` it to root (the module would refuse it).

## Bootstrap safety

This role is tagged `bootstrap` and runs third, after `base` and `users` and before `firewall`. The `users` role creates all admin accounts and adds them to `{{ admin_group }}` before this role runs, so `AllowGroups {{ admin_group }}` in `sshd_config` already includes the Ansible control user, and a reload of sshd cannot lock it out.

## Configuration

All variables are defined under `group_vars/all/`. No defaults are set in this role.

### You will set

| Variable | Where | Description |
|---|---|---|
| `ssh_port` | `quickstart.yml` | Port sshd listens on. Default `22`. To change it after the first run, run [`change-ssh-port.yml`](../../change-ssh-port.yml), then update `ansible_port` in the inventory. |
| `admin_users` | `quickstart.yml` | The admins, with their public keys; managed by the [users](../users/README.md) role. Only these accounts can log in. |

### You might tune

| Variable | Where | Description |
|---|---|---|
| `ssh_totp_allow_unenrolled` | `advanced.yml` | Default `true`. While `true`, an admin with no `~/.google_authenticator` yet logs in with the SSH key alone (PAM `nullok`) — the bootstrap window. Set `false` once every admin has run `setup-totp.sh`; a missing secret file then means no login. |
| `admin_group` | `quickstart.yml` | Group whose members may connect. Default `admins`; the users role creates it and adds all active admins. |
| `tailscale_ssh` | `advanced.yml` | Default `false`. When `true`, `tailscaled` answers SSH on port 22 of the tailnet IP with its own server, so those logins skip this role's key + TOTP 2FA (see [Tailscale SSH](../tailscale/README.md#tailscale-ssh)). This role only adds a reminder comment to `sshd_config`. |

### Escape hatches (all default `true` — hardened)

Every measure below is on by default. Flipping any of these to `false` relaxes exactly that one measure and prints a warning on every later run, so the relaxed posture is never silently forgotten — see [Security measures in detail](#security-measures-in-detail) for the threat behind each. Most are static lines in `sshd_config.j2`; turning one off never leaves a half-written config — sshd either falls back to its own compiled-in default for that directive, or (for `AllowGroups`) the line is omitted, which is OpenSSH's default (unrestricted) behaviour.

| Variable | Description |
|---|---|
| `ssh_totp_enabled` | Require a TOTP code in addition to the SSH key. Disabling reduces authentication to key-only. 🚨 Critical. |
| `ssh_disable_password_authentication` | Reject password-based logins. Disabling re-enables `PasswordAuthentication yes`, exposing SSH to online brute-force/credential-stuffing. 🚨 Critical. |
| `ssh_disable_root_login` | Reject direct root logins. Disabling re-enables `PermitRootLogin yes`, removing the forced sudo audit trail. 🚨 Critical. |
| `ssh_modern_host_keys_only` | Restrict host keys to Ed25519/ECDSA-384 only. Disabling also generates and offers a 3072-bit RSA host key for legacy client compatibility (DSA remains unsupported regardless — modern OpenSSH disables it at compile time). 🚨 Critical. |
| `ssh_restrict_algorithms` | Restrict `KexAlgorithms`/`Ciphers`/`MACs`/`HostKeyAlgorithms` to the curated modern suite. Disabling falls back to OpenSSH's compiled-in defaults for this version, which may be broader (e.g. non-ETM MACs, smaller DH groups). 🚨 Critical. |
| `ssh_disable_agent_forwarding` | Disable `AllowAgentForwarding`. Disabling this variable re-enables agent forwarding, opening a lateral-movement path if the server is compromised. ⚠️ Moderate. |
| `ssh_rate_limiting_enabled` | Apply `MaxAuthTries 3` / `MaxStartups 10:30:60`. Disabling falls back to OpenSSH defaults (`MaxAuthTries 6` / `MaxStartups 10:30:100`). ⚠️ Low stakes. |
| `ssh_allowgroups_enabled` | Restrict SSH to `{{ admin_group }}` members via `AllowGroups`. Disabling allows any local account with a valid key (+ TOTP, if enabled) to authenticate. ⚠️ Moderate. |
| `ssh_verbose_logging_enabled` | Log at `LogLevel VERBOSE` (includes key fingerprints). Disabling falls back to `LogLevel INFO`, losing the fingerprint needed to identify a compromised key after the fact. ⚠️ Low stakes. |
| `ssh_login_banner_enabled` | Display `/etc/issue.net` before the SSH login prompt. Disabling sets `Banner none`; weakens the "warned before entry" legal argument in some jurisdictions. ⚠️ Low stakes. |

### Per-distribution values (vars/)

Each `vars/<Family>.yml` file provides:

| Variable | Purpose |
|---|---|
| `ssh_package` | Package name for the OpenSSH server |
| `ssh_totp_package` | Package name for the Google Authenticator PAM module |
| `ssh_sshd_config_path` | Path to `sshd_config` |
| `ssh_sshd_config_dir` | Path to `sshd_config.d/` drop-in directory |
| `ssh_pam_sshd_path` | Path to `/etc/pam.d/sshd` |
| `ssh_sshd_service` | Systemd service name (`ssh` on Debian/Ubuntu, `sshd` elsewhere) |

## Trade-offs

**AllowTcpForwarding yes** — TCP forwarding is enabled to support SSH tunnels for accessing internal admin tools without opening firewall ports. If you want to disable it (more restrictive):

```
AllowTcpForwarding no
```

Note that this breaks `ssh -L` tunnels used to access internal services like Prometheus, Grafana, or Portainer.

**AgentForwarding** is disabled (`ssh_disable_agent_forwarding: true`) because a compromised server could use a forwarded agent to authenticate to other servers. If you need agent forwarding for a specific workflow, prefer a `Match` block scoped to specific users or source IPs over flipping `ssh_disable_agent_forwarding` to `false` globally.

**nullok in PAM** — Allows login without TOTP for users who have not enrolled. Intentional during the bootstrap period. Turn it off with `ssh_totp_allow_unenrolled: false` once all admins have enrolled TOTP.

**Tailscale SSH** — a second way in that skips this role's key + TOTP check; see [Tailscale SSH](../tailscale/README.md#tailscale-ssh) before enabling `tailscale_ssh`.

## Going further

- [OpenSSH `sshd_config` manual 🡽](https://man.openbsd.org/sshd_config): every directive this role sets.
- [Mozilla OpenSSH guidelines 🡽](https://infosec.mozilla.org/guidelines/openssh): the reasoning behind the algorithm choices.
- [google-authenticator-libpam 🡽](https://github.com/google/google-authenticator-libpam): the TOTP PAM module and its options.
- [PQC_ROADMAP.md](../../PQC_ROADMAP.md): the plan for post-quantum host keys.
- [docs/remote-access.md](../../docs/remote-access.md): port knocking, VPNs and tunnels in front of SSH.
