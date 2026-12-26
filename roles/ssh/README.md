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

### Enrolling: the one moment the key is enough

<details>
<summary>The life of an admin's TOTP enrollment</summary>

An admin with no TOTP secret yet, a new admin or one with a totp_reset date, gets an open window at the next sync. While it is open, the SSH key alone gets in, but can only run setup-totp.sh; it stays open for ssh_totp_enroll_window_days. When the admin enrolls they are Enrolled: every login needs the key and a code, and a lost secret means no login. A totp_reset moves an enrolled admin back to an open window. If the days run out, the window expires and the key alone is refused until a reset: a totp_reset opens a new window, or a superuser runs sudo totp-enroll, which enrolls the admin directly. Each change is alerted to the security list; the admin is emailed when the window opens and when they enroll.

</details>

![The life of an admin's TOTP enrollment](diagrams/enrollment.svg)

The shared secret has to reach the phone somehow, and the person enrolling is logged in on their key alone at that moment. Admins come and go, and phones get lost, so that moment recurs for as long as the server runs. This role keeps it small and visible. An admin without a secret (new, or reset after a lost phone) gets an **enrollment window**: for a few days their key alone gets in, but sshd forces one command on that login, the enrollment script, so the key opens no shell. When they enroll, or the days run out, the window closes; after that the key alone is refused. A superuser also chooses their sudo password right after enrolling, and it is required: until they have one, every login (key and code) can only choose it. The same goes for renewing it after the password rules change ([users](../users/README.md#a-new-password-when-the-rules-change-or-it-expires)). Every window, enrollment and reset is alerted, so if someone else used a new admin's stolen key to enroll their own phone, the real admin and the security list hear about it. A superuser can also enroll an admin directly, with the admin present.

### Proving the server is the server: host keys

Authentication works both ways. The server has its own key pair, the **host key**. The first time you connect, `ssh` shows its fingerprint and remembers it; if it ever changes, `ssh` refuses to continue, because someone may be impersonating the server to capture your login. This role uses only modern host key types (Ed25519, ECDSA-384).

### Your own account, then sudo

Nobody logs in as `root`. Each admin logs in to their own account and uses `sudo` for administrative commands, so the audit trail says "alice restarted the database", not "root did". The [users](../users/README.md) role creates those accounts; this role makes them the only way in.

### Only one way in

sshd listens on one port, and the [firewall](../firewall/README.md) decides who reaches it. systemd 256 and later quietly add two more ways, at every boot, without anything being configured: a socket for the hypervisor (*vsock*, a channel between a VM and the machine it runs on, which no firewall rule sees) and a socket file for every local account, for which sshd knows no client address. A login there still needs a key and a code, but closing the SSH port, or stopping sshd, no longer keeps anyone out. The role [switches both off](tasks/local_sockets.yml#L2 "§doc ssh.local-sockets"); `ssh_local_sockets_enabled` keeps them, for a host administered from its hypervisor.

### TOTP at the console

SSH is not the only way in. Every server also has a **console**, its screen and keyboard: for a cloud server, a page in the provider's web interface; for a VM, the hypervisor's console window. A console login asks for the admin's password and nothing else by default, so there the password is the only factor. That is why the default password standard asks for 15 characters (the [base role's password standards](../base/README.md#password-standards)).

With `console_totp_enabled`, the console asks for the TOTP code after the password, as SSH does, and the password then only needs 8 characters. The price is recovery. The console is how you get back in when SSH or TOTP breaks (a lost phone, a firewall mistake), and with the code required there, an admin without their phone is locked out of both. Recovery then goes through the provider's rescue system: boot it, mount the server's disk, and delete that admin's `~/.totp/secret`, which opens a new enrollment window. Admins who have not enrolled yet log in with the password alone, as over SSH.

### Walkthrough: an admin logs in

<details>
<summary>An admin login, step by step</summary>

An admin login passes six controls in order. 1, the firewall rate limit, stops floods of login attempts. 2, AllowGroups, lets only members of the admin group try, which stops service accounts. 3, the SSH key on the admin's laptop, stops anyone without the key. 4, the TOTP code on the admin's phone, stops a stolen key on its own. 5, sudo asks for the admin's own password and logs each command under their name, which stops anonymous root actions. 6, the audit trail (auditd and syslog) stops an intruder erasing the evidence. Steps 3 and 4 are both required.

</details>

![An admin login, step by step](diagrams/login.svg)

Each control stops something the others do not:

1. **Firewall rate limit** ([firewall](../firewall/README.md)): an address with 6 or more connections in 30 seconds is refused until it slows down. With [port knocking](../knockd/README.md) or a VPN, SSH is closed or private before this step.
2. **AllowGroups** ([below](#allowgroups-restriction)): service accounts such as `www-data` can never log in, even with a key.
3. **SSH key** ([below](#public-key--totp-two-factor-authentication)): passwords are not accepted at all.
4. **TOTP code**: six digits that change every 30 seconds.
5. **sudo** ([users](../users/README.md)): the admin's own password, and each command logged under their name; [session logging](../users/README.md#session-logging) can also record what they type.
6. **Audit trail** ([auditd](../auditd/README.md), [logging](../logging/README.md)): every root command under the admin's own identity, copied off the server by remote syslog.

## How this project hardens it

### Security threats addressed

| Threat | Mitigation in the code |
|---|---|
| Password brute-force | [no password logins](templates/sshd_config.j2#L118 "§doc ssh.passwords") — no password to guess |
| Stolen SSH key | [key + TOTP authentication](templates/sshd_config.j2#L89 "§doc ssh.authentication") — the key alone is not enough |
| Root login | [no root login](templates/sshd_config.j2#L155 "§doc ssh.root-login") — named admin accounts + sudo instead |
| Non-admin SSH access | [AllowGroups](templates/sshd_config.j2#L213 "§doc ssh.allowgroups") — every other account is rejected before authentication |
| Weak or quantum-vulnerable key exchange | [restricted ciphers, MACs and post-quantum key exchange](templates/sshd_config.j2#L314 "§doc ssh.crypto") |
| Lateral movement through a forwarded agent, firewall bypass through tunnels | [forwarding, tunnels and the agent](templates/sshd_config.j2#L235 "§doc ssh.forwarding") |
| The hypervisor reaching sshd past the firewall, a local account reaching it without an address | [systemd's own sockets for sshd closed](tasks/local_sockets.yml#L2 "§doc ssh.local-sockets") |
| Weak host keys | [host keys](templates/sshd_config.j2#L61 "§doc ssh.host-keys") — DSA and RSA [replaced](tasks/main.yml#L383 "§doc ssh.host-key-tasks") by Ed25519 and ECDSA-384 |
| Cloud images or the installer re-enabling weak settings | [cloud-image and installer drop-ins removed](tasks/main.yml#L328 "§doc ssh.cloud-dropins"), the drop-in directory root's alone, [after package updates too](tasks/main.yml#L296 "§doc ssh.dropin-dir") |
| A scanner reading the distribution's package, so its unpatched flaws, from the version sshd announces | [the distribution's part left out](templates/sshd_config.j2#L448 "§doc ssh.misc") (Debian, Ubuntu); OpenSSH's own version stays, as clients adapt to it |
| A new admin's key used before they enroll, or an admin locked out for good | [per-admin enrollment windows](templates/totp-enroll-sync.j2#L6 "§doc ssh.enroll-sync"), in which [the key alone can only enroll](templates/sshd_config.j2#L570 "§doc ssh.enroll-match") ([PAM](templates/pam_sshd.j2#L63 "§doc ssh.pam-enroll")); [sudo totp-enroll](templates/totp-enroll.j2#L6 "§doc ssh.assisted-enroll") |
| A connection from the server talked down to weak cryptography, or its agent used on the far side | [the SSH client gets the server's rules](templates/ssh_client_config.j2#L2 "§doc ssh.client"): restricted algorithms, no agent forwarding, hashed `known_hosts`, keys only |
| A broken config locking everyone out | the config is [validated with sshd -t](tasks/main.yml#L595 "§doc ssh.deploy-config") before it replaces the old one |

### Two-factor authentication flow

<details>
<summary>How sshd decides whether a login gets a session</summary>

A client connects and passes five checks in order. Is the user in the admin group (AllowGroups)? If not, rejected. Does the key match one in authorized_keys? If not, rejected. Is TOTP on (ssh_totp_enabled)? If not, the session opens on the key alone. Has the admin enrolled, so a TOTP secret is on file? If not, and the admin is inside their enrollment window, the key alone gets in, but only to set up TOTP; outside the window, rejected. Is the code from the phone valid? If yes, the session opens; if not, rejected. Every rejection is logged and counted by fail2ban.

</details>

![How sshd decides whether a login gets a session](diagrams/totp-flow.svg)

The one way in without a code is an admin's [enrollment window](#totp-enrollment-windows), and then only to enroll.

An attacker needs **both** the admin's private key file **and** physical access to their TOTP device.

The second step is a PAM stack (Pluggable Authentication Modules). [pam_sshd.j2 — the TOTP step](templates/pam_sshd.j2#L17 "§doc ssh.pam-auth") explains each line, including why an admin inside their enrollment window gets in without a code and a wrong code never does. The account and session phases follow each distribution's own stock file ([account and session stacks](templates/pam_sshd.j2#L110 "§doc ssh.pam-session")); one line there, `pam_loginuid`, is what lets [auditd](../auditd/README.md) attribute every root action to the admin who logged in. The account check is the exception: [one line of its own](templates/pam_sshd.j2#L122 "§doc ssh.pam-account") still refuses an account past its expiry date, but lets an expired *password* through, since an SSH login never uses it. Otherwise sshd would ask for a new password inside the login's 30 seconds, and Ansible could not log in at all; the [users role](../users/README.md#a-new-password-when-the-rules-change-or-it-expires) asks for it after the login instead. It also leaves out the distribution's lockout line, so an SSH login does not clear an admin's count of wrong sudo passwords.

### Post-quantum cryptography status

**Key exchange is post-quantum hybrid.** SSH sessions are encrypted with a key the two sides agree on at the start. An adversary can record encrypted traffic today and decrypt it once a large enough quantum computer exists (*harvest now, decrypt later*). This role prefers hybrid key exchanges (`mlkem768x25519-sha256`, then `sntrup761x25519-sha512`) that stay secret unless an attacker breaks both a classical and a post-quantum algorithm; older clients still connect over the classical fallback. Host-key signatures are still classical: forging one needs a quantum computer *during* the connection, so they are no harvest-now risk, and OpenSSH does not ship post-quantum host keys yet. The algorithm list, the per-component status and the probe that keeps an older sshd working are in [the cryptographic hardening section](templates/sshd_config.j2#L314 "§doc ssh.crypto") and [the feature probe](tasks/main.yml#L533 "§doc ssh.feature-probe"); the long-term plan is [PQC_ROADMAP.md](../../PQC_ROADMAP.md).

### Security measures in detail

The measures are applied in the order listed. Expand each to read what it does and what threat it mitigates.

<details id="public-key--totp-two-factor-authentication">
<summary><strong>Public key + TOTP two-factor authentication</strong></summary>

> **Login requires both a private key <em>and</em> a time-based code — a stolen key alone grants nothing.**
>
> A single authentication factor is a single point of failure. SSH private keys can be stolen from developer laptops, exfiltrated from CI systems, or exposed in leaked backups. TOTP (time-based one-time passwords, compatible with Google Authenticator and Authy) adds a second factor that requires physical access to the admin's phone. With `AuthenticationMethods publickey,keyboard-interactive`, an attacker needs both the key file *and* the phone to log in — a realistic protection even against sophisticated adversaries.
>
> **Configurable:** [`ssh_totp_enabled`](defaults/main.yml#L11 "§doc ssh.settings") — 🚨 turning it off leaves the key as the only factor. **In the code:** [sshd_config.j2](templates/sshd_config.j2#L89 "§doc ssh.authentication").
>
> [Read more 🡽](https://github.com/google/google-authenticator-libpam)

</details>

<details id="hardware-security-keys-only-optional">
<summary><strong>Hardware security keys only (optional)</strong></summary>

> **With `PubkeyAcceptedAlgorithms` set to the `sk-` types in `sshd_config`, only keys held on a FIDO2 device (YubiKey, Nitrokey, …) can log in.**
>
> An ordinary SSH key is a file: malware on an admin's laptop can copy it, and a copy works from anywhere. A hardware key's private half never leaves the device, and every login needs a touch on it, so neither a stolen file nor remote control of the laptop is enough. Each admin creates their key on the device (`ssh-keygen -t ed25519-sk`) and gives its public half as `ssh_public_key`. The [high-assurance profile](../../inventories/profiles/high-assurance/README.md) turns this on.
>
> An admin whose key is of another type could never log in again, so the run [stops first and names them](tasks/main.yml#L76 "§doc ssh.accepted-key-types"). Each admin has one key here, so a lost device locks its admin out until another superuser puts the spare's public key in their `ssh_public_key` and runs the playbook: keep a spare, and more than one superuser.
>
> **Configurable:** `PubkeyAcceptedAlgorithms` in `sshd_config` (`sk-ssh-ed25519@openssh.com,sk-ecdsa-sha2-nistp256@openssh.com`).

</details>

<details id="totp-enrollment-windows">
<summary><strong>TOTP enrollment windows, for every admin, at any time</strong></summary>

> **An admin without a secret may log in on the key alone for `ssh_totp_enroll_window_days` (7), and that login can only enroll.**
>
> The window opens on the first playbook run that sees the admin without a secret, or on a newer `totp_reset` date in their `admin_users` entry. Only those admins get PAM's `nullok`, and sshd forces `totp-first-login` on them (no shell, command or forwarding). It closes as soon as they enroll, checked every minute; then every login needs key and code. If it runs out, the key alone is refused until a reset. Deleting your own secret opens nothing. The admin is emailed instructions when it opens and a notice when they enroll; the security list is told of every window, enrollment, reset and expiry. `sudo totp-enroll <admin>` is the assisted path, for an expired window or an admin who wants help: the superuser sees the QR code, so the admin must be the one scanning it, and every use is alerted naming who ran it.
>
> **Configurable:** `ssh_totp_enroll_window_days`, and `totp_reset` per admin ([the setting](../common/defaults/main/users.yml#L6 "§doc users.admin-users")). **In the code:** [the windows](templates/totp-enroll-sync.j2#L6 "§doc ssh.enroll-sync"), [the forced command](templates/sshd_config.j2#L570 "§doc ssh.enroll-match"), [nullok for the window only](templates/pam_sshd.j2#L63 "§doc ssh.pam-enroll"), [the active admins](tasks/totp.yml#L194 "§doc ssh.enroll-admins"), [sudo totp-enroll](templates/totp-enroll.j2#L6 "§doc ssh.assisted-enroll").

</details>

<details id="password-authentication-disabled">
<summary><strong>Password authentication disabled</strong></summary>

> **Eliminates credential-stuffing and brute-force attacks at the SSH layer entirely.**
>
> The internet's background radiation of SSH scanners runs 24/7, trying millions of username/password combinations against any open port 22. With `PasswordAuthentication no`, these attempts fail instantly regardless of what password is tried — there is no password-based login path to attack. This makes fail2ban's job easier (it still catches persistent key-based probers) and eliminates the entire class of credential-guessing attacks.
>
> **Configurable:** `PasswordAuthentication` in `sshd_config` — 🚨 `true` re-opens password guessing. **In the code:** [sshd_config.j2](templates/sshd_config.j2#L118 "§doc ssh.passwords"), [sshd_config](defaults/main.yml#L64 "§doc ssh.sshd-config").
>
> [Read more 🡽](https://infosec.mozilla.org/guidelines/openssh)

</details>

<details id="root-login-disabled">
<summary><strong>Root login disabled</strong></summary>

> **Forces privilege escalation through sudo, which is logged, rather than allowing a direct root session.**
>
> A direct root SSH login leaves no record of which human performed which action — the audit trail says "root did X" but not "Alice, who had root access, did X." Disabling root login (`PermitRootLogin no`) forces every admin to log in as their named account and use `sudo` to elevate. Every sudo invocation is logged with the original username, creating an attributable audit trail even after escalation.
>
> **Configurable:** `PermitRootLogin` in `sshd_config` — 🚨 anything but `\"no\"` allows root logins nobody can attribute. **In the code:** [sshd_config.j2](templates/sshd_config.j2#L155 "§doc ssh.root-login"), [sshd_config](defaults/main.yml#L64 "§doc ssh.sshd-config").
>
> [Read more 🡽](https://infosec.mozilla.org/guidelines/openssh)

</details>

<details id="ed25519-and-ecdsa-384-host-keys-only">
<summary><strong>Ed25519 and ECDSA-384 host keys only</strong></summary>

> **Replaces legacy RSA-2048 and DSA host keys with modern elliptic-curve keys that resist classical attacks.**
>
> RSA-2048 is considered safe today but requires much larger keys than elliptic-curve alternatives for equivalent security. DSA is limited to 1024 bits by its standard and is vulnerable to catastrophic key recovery if the random nonce is ever reused — a problem that has bitten real implementations. Ed25519 provides ~128-bit security with a 32-byte key and constant-time operations that resist timing attacks. The old key files are removed to prevent clients from accidentally negotiating the weaker algorithms.
>
> **Configurable:** [`ssh_rsa_host_key_enabled`](defaults/main.yml#L11 "§doc ssh.settings") — 🚨 `true` adds an RSA-3072 host key for legacy clients. **In the code:** [sshd_config.j2](templates/sshd_config.j2#L61 "§doc ssh.host-keys").
>
> [Read more 🡽](https://infosec.mozilla.org/guidelines/openssh)

</details>

<details id="restricted-cipher-mac-and-key-exchange-suite">
<summary><strong>Restricted cipher, MAC, and key-exchange suite</strong></summary>

> **Allows only AEAD ciphers and Encrypt-Then-MAC to prevent padding oracle and BEAST-class attacks.**
>
> CBC-mode ciphers like AES-128-CBC are vulnerable to padding oracle attacks (BEAST, Lucky13, POODLE) because the server's error response when decryption fails leaks information about the plaintext. AEAD ciphers (ChaCha20-Poly1305, AES-256-GCM) encrypt and authenticate in a single step with no padding to oracle. Similarly, MAC-then-Encrypt MACs (hmac-sha2-256 without -etm) authenticate plaintext, which leaks timing information; Encrypt-then-MAC (-etm variants) authenticate ciphertext, eliminating this leak entirely. Key exchange prefers the post-quantum hybrids described in [Post-quantum cryptography status](#post-quantum-cryptography-status) and drops 2048-bit Diffie-Hellman and the NIST-curve ECDH variants.
>
> **Configurable:** `KexAlgorithms`, `Ciphers`, `MACs` and `HostKeyAlgorithms` in `sshd_config` — 🚨 another list, or `null` (OpenSSH's broader built-in list), reopens what the restricted suite closes. **In the code:** [sshd_config.j2](templates/sshd_config.j2#L314 "§doc ssh.crypto"), [sshd_config](defaults/main.yml#L64 "§doc ssh.sshd-config").
>
> [Read more 🡽](https://infosec.mozilla.org/guidelines/openssh)

</details>

<details id="ssh-agent-forwarding-disabled">
<summary><strong>SSH agent forwarding disabled</strong></summary>

> **Prevents a compromised server from using your forwarded agent to authenticate to other machines.**
>
> SSH agent forwarding lets a remote server ask your local SSH agent to sign authentication requests — useful for pivoting through bastion hosts. But if the server you connect to is compromised, its root user can use the forwarded agent socket to authenticate to any other server your key grants access to, for the duration of your connection. With `AllowAgentForwarding no`, the agent socket is never created on the remote side, eliminating this lateral movement path even on a fully-compromised host.
>
> **Configurable:** `AllowAgentForwarding` in `sshd_config` — ⚠️ prefer `ProxyJump` on the client to turning it on. **In the code:** [sshd_config.j2](templates/sshd_config.j2#L235 "§doc ssh.forwarding"), [sshd_config](defaults/main.yml#L64 "§doc ssh.sshd-config").
>
> [Read more 🡽](https://man.openbsd.org/sshd_config)

</details>

<details id="maxauthtries-and-maxstartups-rate-limiting">
<summary><strong>MaxAuthTries and MaxStartups rate limiting</strong></summary>

> **Limits authentication attempts per connection and drops excess unauthenticated connections probabilistically.**
>
> `MaxAuthTries 3` forces an attacker to disconnect and reconnect after 3 failed attempts, generating a new audit event each time and giving fail2ban more observable events to trigger on. `MaxStartups 10:30:60` probabilistically drops new unauthenticated connections once 10 are already open (30% chance, rising to 100% at 60), preventing resource exhaustion from parallel connection floods. Together they make both sequential and parallel brute-force attacks slower and louder.
>
> ⚠️ **Self-lockout with many keys:** every public key your `ssh-agent` offers counts as one attempt, even keys this server has never seen. With 3 or more keys loaded, ssh can use up all 3 tries before it reaches the right one and fail with "Too many authentication failures" (and the failures count toward a fail2ban ban). Ansible and `scripts/ansible-connect.py` are safe from it: they offer only the key they were given (`IdentitiesOnly=yes` in `ansible.cfg`; the agent still signs for that key, so name a key kept only in an agent by its `.pub` file). A deployment can offer the whole agent instead with `ansible_ssh_common_args: "-o IdentitiesOnly=no"` in its `hosts.yml`. For your own `ssh` logins, tell ssh to offer only the key for this server, in `~/.ssh/config` on your workstation:
>
> ```
> Host myserver
>     HostName server.example.com
>     IdentityFile ~/.ssh/id_ed25519_myserver
>     IdentitiesOnly yes
> ```
>
> **Configurable:** `MaxAuthTries` and `MaxStartups` in `sshd_config` — ⚠️ higher values throttle less (OpenSSH's own defaults are 6 and `10:30:100`). **In the code:** [sshd_config.j2](templates/sshd_config.j2#L164 "§doc ssh.rate-limit"), [sshd_config](defaults/main.yml#L64 "§doc ssh.sshd-config").
>
> [Read more 🡽](https://man.openbsd.org/sshd_config)

</details>

<details id="allowgroups-restriction">
<summary><strong>AllowGroups restriction</strong></summary>

> **Only members of the admin group can connect via SSH — other system accounts are silently blocked.**
>
> Linux systems accumulate service accounts (www-data, postgres, nobody) that should never have SSH access. `AllowGroups admin` means that even if an attacker discovers a valid username for one of these accounts (via LDAP enumeration, a web app error, etc.) and somehow gets a key installed, the SSH daemon refuses the connection before authentication begins. Only accounts explicitly added to the `admin` group are reachable.
>
> **Configurable:** [`ssh_allowgroups_enabled`](defaults/main.yml#L11 "§doc ssh.settings") — ⚠️ turning it off lets any account with a key try. **In the code:** [sshd_config.j2](templates/sshd_config.j2#L213 "§doc ssh.allowgroups").
>
> [Read more 🡽](https://man.openbsd.org/sshd_config)

</details>

<details id="verbose-ssh-logging-with-key-fingerprints">
<summary><strong>Verbose SSH logging with key fingerprints</strong></summary>

> **Records the public key fingerprint on every login so compromised keys can be identified after an incident.**
>
> Default SSH logging records that someone logged in but not *which key* they used. If you later discover that a developer's laptop was stolen and their key was used to access your server, you need to know which key it was to correlate the timeline. `LogLevel VERBOSE` adds the key fingerprint to every authentication event. Combined with `authorized_keys` management in this playbook, you can match the fingerprint to a named person.
>
> **Configurable:** `LogLevel` in `sshd_config` — ⚠️ `INFO` loses the key fingerprint of each login. **In the code:** [sshd_config.j2](templates/sshd_config.j2#L433 "§doc ssh.logging"), [sshd_config](defaults/main.yml#L64 "§doc ssh.sshd-config").
>
> [Read more 🡽](https://man.openbsd.org/sshd_config)

</details>

<details id="pre-login-warning-banner">
<summary><strong>Pre-login warning banner</strong></summary>

> **Displays a legal warning before the login prompt, establishing that the system is private.**
>
> In many jurisdictions, prosecuting unauthorized access requires demonstrating that the system was not publicly accessible and that the intruder was warned. A pre-login banner (displayed via `/etc/issue.net` before any credentials are entered) establishes both facts in the server's own log and in any session recording. It is a low-effort legal prerequisite for the cases where you need to involve law enforcement.
>
> **Configurable:** `Banner` in `sshd_config` — ⚠️ `none` removes the pre-login warning. **In the code:** [sshd_config.j2](templates/sshd_config.j2#L448 "§doc ssh.misc"), [sshd_config](defaults/main.yml#L64 "§doc ssh.sshd-config").
>
> [Read more 🡽](https://man.openbsd.org/sshd_config)

</details>

<details id="the-running-sshd-is-checked-not-only-its-file">
<summary><strong>The running sshd is checked, not only its file</strong></summary>

> **Every run makes sure sshd runs the settings written for it, and checks what it actually offers.**
>
> sshd reads its configuration, its PAM stack and its host keys only when it starts or reloads. A file on disk proves nothing about the daemon: a run that wrote the hardened `sshd_config` and then failed in a later role, before its handlers ran, used to leave sshd on the installer's settings (password logins, no TOTP), and the next run, finding the file already as written, changed nothing and reported success. Now the role:
>
> - applies its changes before it ends, so a later failure cannot hold them back;
> - at the start of each run, restarts sshd when any of those files is newer than the last time sshd applied them, which also mends a host a run left in that state;
> - at the end, asks sshd, from the host itself, which login methods it offers before a key is accepted. The answer must be `publickey` alone, or the run stops and says how to restart sshd safely.
>
> **Configurable:** nothing; it follows the settings above. **In the code:** [the check before anything is written](tasks/main.yml#L195 "§doc ssh.applied-check"), [applied and checked before the role ends](tasks/main.yml#L801 "§doc ssh.apply-now").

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
   ls -lZ ~/.totp/secret
   ```

   Expect `-r--------` owned by you. Any other owner or mode, and the PAM module refuses the file. On Rocky, AlmaLinux and openSUSE the label (`-Z`) must be `auth_home_t`, or SSH refuses every code you type.

6. **Who is still enrolling:**

   ```bash
   sudo totp-enroll-sync --status
   ```

   One line per admin: `enrolled`, `pending, may enroll until <date>`, or `expired`. The admins listed in `/etc/security/totp-pending` are exactly the pending ones.

## Running it

### Changing an sshd setting

sshd's own settings are one map, `sshd_config`, in sshd's keywords and values ([man sshd_config 🡽](https://man.openbsd.org/sshd_config)). Set only the ones you change, in your deployment's `settings.yml`; they are merged over the playbook's values:

```yaml
sshd_config:
  ClientAliveInterval: 120     # end idle sessions sooner
  Ciphers: null                # null: no line, OpenSSH's built-in list
```

`true` and `false` are written as `yes` and `no`, and lists comma-separated. A keyword the playbook doesn't set is added at the end of the file, and `sshd -t` checks the whole file before it replaces the old one, so a misspelt keyword stops the run instead of reaching the server. Keywords the playbook sets itself (the port, `AuthenticationMethods`, `AllowGroups`, …) are refused, each with the setting that controls it. A change that weakens one of the measures above is accepted, and every run warns about it, as each measure's section says. In the deployed `/etc/ssh/sshd_config`, every value you changed carries a ⚠️ line naming the playbook's default.

### TOTP enrollment

**A new admin** needs nothing beyond their `admin_users` entry (with an `email`, so they get the instructions). After the playbook run that creates the account, they have `ssh_totp_enroll_window_days` to log in once, interactively:

```bash
ssh -t <admin>@<server>
```

The server shows a QR code. Scan it with Google Authenticator, Authy, or any RFC (Request for Comments) 6238-compatible TOTP app, type the first code to confirm, and save the emergency scratch codes in a password manager. The app lists the entry under the server's name. A server made from a golden image has no name of its own until its first full run, so there the script first asks what the app should call it, with the address you connected to as the default. A superuser then chooses their sudo password ([users](../users/README.md#first-sudo-password)). The session then ends; every later login needs the key and a code. The playbook's output lists every admin still pending, and until when. This is also how the first admins enroll after the first run.

**A lost phone, or a window that ran out:** either set `totp_reset` on the admin's `admin_users` entry to today's date (`"2026-11-02"`) and run the playbook (`--tags ssh` is enough), which deletes the old secret and opens a new window; or, with the admin present, have a superuser run:

```bash
sudo totp-enroll <admin>
```

It shows the QR code on the superuser's screen for the admin to scan, there and then. Do not send it on or keep it. An admin who still has a working code can replace their phone themselves, by running `/usr/local/sbin/setup-totp.sh` while logged in.

The secret is `~/.totp/secret` in the home directory from the account's passwd entry, owned by the admin with mode `0400`; do not `chown` it to root (the module would refuse it). It is not the module's usual `~/.google_authenticator`: after every accepted code the module saves which code was used, and on SELinux hosts sshd may write that only in a directory labelled for authentication data. The role labels `~/.totp` so ([the secret's own directory](tasks/totp.yml#L212 "§doc ssh.secret-dir")). Leave the label alone: a file copied in from elsewhere keeps its old label, and `sudo restorecon -R ~/.totp` puts it right.

### When a correct code is refused

**"Connection closed" right after a correct code** means the login took longer than `LoginGraceTime` (60 seconds, counted from when the connection opened; confirming a new host key counts too). sshd accepted the code, then closed the connection. **Wait for the next code before trying again:** the module refuses a code that was already used once, so a quick retry with the same code fails with "Invalid verification code" (in `/var/log/auth.log`: "Trying to reuse a previously used time-based code"), and it looks as if your codes were wrong.

### Running the playbook after enrollment

Once the account Ansible connects as has enrolled, `ansible-playbook` cannot log in by itself: it tells ssh not to answer the code prompt, and the server refuses it (`Permission denied (keyboard-interactive)`). Log in to each host once yourself, and Ansible reuses that connection:

```bash
scripts/ansible-connect.py -i inventories/production        # asks for each host's code (one with a jump host)
ansible-playbook playbook.yml -i inventories/production --ask-vault-pass
scripts/ansible-connect.py -i inventories/production --close
```

Ansible connects as your own admin account (your local user name, or `ANSIBLE_REMOTE_USER`), so your TOTP code opens the connection and your sudo password, which every run asks for, makes you root; there is no shared account. The script opens one SSH master connection per host, as Ansible would connect (the same address, port, user, key and options), with its socket where `ansible.cfg`'s `control_path` tells Ansible to look; every task then runs through it without a new login. It reads those settings without the vault (it leaves out files encrypted whole, such as `secrets.yml`), so only `ansible-playbook` asks for the vault password; if a connection setting reads a vaulted value, the script asks for it too. The socket is yours alone and works only from this workstation; it closes by itself after an hour idle (`--persist`), or with `--close`. `--status` shows which are open, and `-l` limits it to some hosts, as with Ansible. With port knocking on, knock first. The very first run (`-k`) does not need it, because no one has enrolled yet. Without an open connection, the playbook's [login check](../../playbook.yml#L80 "§doc playbook.connection-check") stops the run before anything else and says to run `ansible-connect.py`. Turning TOTP off for Ansible instead would make its key a single-factor way in as root.

### One code for every host: a jump host

With many hosts, a code for each one is a chore every run, and a chore tempts admins to run the playbook less often. A **jump host** turns it into one code a session. Name one host in `ssh_jump_host` ([the setting](../common/defaults/main/ssh.yml#L52 "§doc ssh.jump-setting")): a login there still needs your key and a code, and every other host then accepts your key alone, but only on connections that come from the jump host's address ([the sshd block](templates/sshd_config.j2#L552 "§doc ssh.jump-match")). A connection from there is a login that already gave its code.

`scripts/ansible-connect.py` then asks one code: it opens the jump host's connection first, and every other host's through it. For your own logins, `ssh -J` does the same, and a shared connection to the jump host spares you even that one code for a while. In `~/.ssh/config` on your workstation:

```
Host jump
    HostName 203.0.113.10
    Port 2222
    User alice
    ControlMaster auto
    ControlPath ~/.ssh/cm-%C
    ControlPersist 30m
Host web1 web2 db1
    ProxyJump jump
```

Your key never leaves your workstation: `ssh -J` runs a second, end-to-end encrypted SSH session inside the first, so the jump host passes along traffic it cannot read, and every host still checks your key itself. Unlike agent forwarding, nothing on the jump host can sign in your name. Each host keeps its own TOTP entry for logins from anywhere else, so when the jump host is down, you log in directly with that host's code, as before. An admin who has not enrolled on a host yet is not held to enrollment through the jump host (the code was given there). A superuser who has no sudo password on that host still gets only its dialog, because the password is the host's own.

**What it trusts, and where to put it.** A connection from the jump host's address needs no code, so the jump host's firewall lets only root and the admins connect to the other hosts' SSH ports ([the jump host's firewall](../firewall/tasks/jump_egress.yml#L2 "§doc firewall.jump-egress")): a service, a project or any other account on it is refused, even holding a stolen key. An admin's `ssh -J` connection passes, because it is made by their own sshd process, which runs as them. That makes the monitoring server a good jump host: its Prometheus, Alertmanager and Grafana run as project accounts, which the rule refuses. Give accounts on the jump host only to admins of every host. The address is the jump host's `ansible_host`, or `ssh_jump_addresses` when the other hosts see it come from another one (a private network, NAT). Single addresses only, never a network; the run stops otherwise ([the checks](tasks/main.yml#L107 "§doc ssh.jump-checks")). On a LAN the hosts share with others, someone who takes over the jump host's address would skip the code, though they would still need a key. With port knocking on the other hosts, the knock would have to come from the jump host, which `scripts/ansible-knock.sh` does not do: every run warns about the combination.

To set it up: add `ssh_jump_host: <name in hosts.yml>` to `settings.yml`, then run the playbook once the usual way (a code for each host). From the next session on, `ansible-connect.py` asks only the jump host's code; a host that still asks for its own has not had a run since. To check it on a host, `sudo sshd -T -C user=<you>,addr=<jump address>,host=x,laddr=x,lport=<port> | grep authenticationmethods` prints `publickey`; from any other address, `publickey,keyboard-interactive`.

### Three ways to run the playbook

| Where `ansible-playbook` runs | Codes a session | What someone with root on the jump host gains | To set up |
|---|---|---|---|
| Your workstation, straight to each host (the default) | one per host | no jump host | nothing |
| Your workstation, through the jump host | one, the jump host's | with a stolen admin key, every host without a code | `ssh_jump_host` |
| The jump host, your agent forwarded | one, the jump host's | while you are logged in: every host as you, without a code or a key, and the vault password you type | `ssh_jump_host`, `ssh_jump_agent_forwarding: true` |

In the first two, your key and the vault never leave your workstation; the second only saves codes. The third suits admins who would rather keep the playbook on a server than on every laptop, such as the monitoring server, and the run still manages that server too. It costs the most: while you are logged in with your agent forwarded, root on the jump host can use the agent to log in anywhere as you, and the run decrypts the vault there. The jump host then guards what a workstation guards otherwise, so keep it small, patched and yours alone, and log out when the run is done. Every run warns while it is on ([the setting](../common/defaults/main/ssh.yml#L86 "§doc ssh.jump-agent-setting")).

To run on the jump host:

1. In `settings.yml`, set `ssh_jump_host` and `ssh_jump_agent_forwarding: true`, and run the playbook once from your workstation. sshd on the jump host then accepts forwarded agents, and your home there gets `~/.ssh/teamhardened.pub`, the public key the hosts know you by ([users role](../users/tasks/main.yml#L447 "§doc users.jump-key")).
2. Log in with your agent forwarded, to the jump host alone: `ssh -A <you>@<jump host>`, or `ForwardAgent yes` under its own `Host` entry in `~/.ssh/config`, never under `Host *`.
3. On the jump host, set up the toolchain in your home as on a workstation (clone the repository and your deployment, the virtual environment, the collections; the main [README](../../README.md) lists the commands). With egress filtering on, `pip` and `ansible-galaxy` need their sites in `firewall_egress_allowlist` for that step.
4. Point Ansible at your public key, so ssh asks your agent to sign with it (ansible.cfg's `private_key_file` names a file that is only on your workstation): `export ANSIBLE_PRIVATE_KEY_FILE=~/.ssh/teamhardened.pub`.
5. Run as usual: `scripts/ansible-connect.py -i inventories/production` asks one code, the jump host's own, and opens every other host's connection through it; then `ansible-playbook`. The jump host reaches itself over SSH like any other host.

### File transfer

`sftp` and `scp` work with the same login as `ssh`: the key, then the TOTP code at `Verification code:` (graphical clients such as WinSCP and FileZilla show it as a dialog). They copy as you, with your permissions: for a file that belongs to root, copy it to your home, then move it into place with `sudo` in a normal session. A script, or many copies in a row, can reuse one open connection instead of asking for a code each time, as `scripts/ansible-connect.py` does for Ansible:

```bash
ssh -M -f -N -o ControlPath=~/.ssh/cm-%r@%h <you>@<server>        # once, with your code
scp -o ControlPath=~/.ssh/cm-%r@%h backup.tar <you>@<server>:       # no new login
```

`sftp -b` (a batch file) asks for no code at all: it implies `BatchMode`, so on its own it is refused. Use it through such an open connection.

The server side is sshd's built-in `internal-sftp`, which logs every file it opens, reads, writes or removes to the authentication log. During an admin's enrollment window, or before a superuser has (or has renewed) a sudo password, file transfer is refused like everything else. To turn it off, set `ssh_sftp_enabled: false`: `sftp` and `scp` then fail, and Ansible pipes files through its connection instead (it warns once per file; `transfer_method = piped` under `[ssh_connection]` in `ansible.cfg` skips the attempts).

### The SSH client on the server

Connections that leave the server (a git pull of a project's repository, a backup over SFTP, an admin hopping to another host) use the `ssh` client, which the distribution ships with broad defaults. The role [gives it the server's own rules](templates/ssh_client_config.j2#L2 "§doc ssh.client"):

- the same restricted algorithms as sshd, so nobody in the network path can talk a connection down to a weak one;
- hosts remembered as hashes in `known_hosts`, so a stolen account's file is not a list of where else to try its keys;
- the agent never forwarded, so the far side cannot use it to log in elsewhere as you;
- no password sent: logins from here go by key (git pulls and backups use keys, or HTTPS tokens), and a password would go to whatever answers at that address;
- a question before trusting a host seen for the first time.

Keyboard-interactive stays on: that is how a server such as this one asks for its TOTP code. The file sorts before the distribution's own, so it wins over their defaults and Rocky's system-wide crypto policy, and every run checks with `ssh -G` that the client uses it.

A destination with a very old SSH server may offer none of these algorithms and refuse with "no matching key exchange method". Add what it needs for that host alone, in the connecting account's `~/.ssh/config`, which is read first:

```text
Host old-nas.example.org
    KexAlgorithms +diffie-hellman-group14-sha256
```

An admin who must reach one host with a password allows it the same way (`PasswordAuthentication yes` under its `Host` line); the password is still typed each time, as no SSH setting stores one.

[`ssh_client_config_enabled: false`](defaults/main.yml#L52 "§doc ssh.client-setting") leaves the client as the distribution ships it.

### Bootstrap safety

This role is tagged `bootstrap` and runs third, after `base` and `users` and before `firewall`. The users role has already put every admin, including the Ansible control user, in the admin group, so `AllowGroups` cannot lock Ansible out when sshd reloads.

## Where it lives in the code

Every setting and implementation detail is explained where it is set. Start with the settings, then read the template: each directive carries a comment on the attack it stops.

- **Settings you change:** [the SSH port](../common/defaults/main/ssh.yml#L7 "§doc ssh.port") (the inventory's `ansible_port`; change it later with [change-ssh-port.yml](../../change-ssh-port.yml)), [two-factor login, who may log in, the RSA host key](defaults/main.yml#L11 "§doc ssh.settings"), [sshd's own settings, `sshd_config`](defaults/main.yml#L64 "§doc ssh.sshd-config") ([checked](tasks/main.yml#L53 "§doc ssh.sshd-config-checks")), [TOTP at the console](../common/defaults/main/passwords.yml#L86 "§doc passwords.console-totp"), file transfer (`ssh_sftp_enabled`, in the same settings), and the admin accounts and their keys in the [users](../users/README.md) role.
- **The sshd configuration**, `templates/sshd_config.j2`: [host keys](templates/sshd_config.j2#L61 "§doc ssh.host-keys") · [key + TOTP authentication](templates/sshd_config.j2#L89 "§doc ssh.authentication") · [no password logins](templates/sshd_config.j2#L118 "§doc ssh.passwords") · [no root login](templates/sshd_config.j2#L155 "§doc ssh.root-login") · [rate limits](templates/sshd_config.j2#L164 "§doc ssh.rate-limit") · [AllowGroups](templates/sshd_config.j2#L213 "§doc ssh.allowgroups") · [forwarding and tunnels](templates/sshd_config.j2#L235 "§doc ssh.forwarding") · [cryptography](templates/sshd_config.j2#L314 "§doc ssh.crypto") · [logging](templates/sshd_config.j2#L433 "§doc ssh.logging") · [banner and the rest](templates/sshd_config.j2#L448 "§doc ssh.misc") · [file transfer](templates/sshd_config.j2#L484 "§doc ssh.sftp") · [Tailscale SSH](templates/sshd_config.j2#L537 "§doc ssh.tailscale")
- **The PAM stack**, `templates/pam_sshd.j2`: [the TOTP step](templates/pam_sshd.j2#L17 "§doc ssh.pam-auth") · [account and session, per distribution](templates/pam_sshd.j2#L110 "§doc ssh.pam-session") · [an expired password does not stop an SSH login](templates/pam_sshd.j2#L122 "§doc ssh.pam-account") · [session input logging](templates/pam_sshd.j2#L159 "§doc ssh.pam-tty-audit")
- **The tasks**, `tasks/main.yml`: [cloud-image drop-ins removed](tasks/main.yml#L328 "§doc ssh.cloud-dropins") · [host keys replaced](tasks/main.yml#L383 "§doc ssh.host-key-tasks") · [what the installed sshd supports](tasks/main.yml#L533 "§doc ssh.feature-probe") · [the SSH client's settings](templates/ssh_client_config.j2#L2 "§doc ssh.client") · [the config deployed and validated](tasks/main.yml#L595 "§doc ssh.deploy-config") · [TOTP enrollment set up](tasks/main.yml#L571 "§doc ssh.totp-helper") · [the active admins](tasks/totp.yml#L194 "§doc ssh.enroll-admins") · [TOTP at the console](tasks/main.yml#L725 "§doc ssh.console-totp") · [session input logging at the console](tasks/main.yml#L769 "§doc ssh.console-tty-audit") · [sshd runs what is on disk](tasks/main.yml#L195 "§doc ssh.applied-check") · [applied before the role ends, then checked](tasks/main.yml#L801 "§doc ssh.apply-now")
- **TOTP enrollment**: [the windows, kept by totp-enroll-sync](templates/totp-enroll-sync.j2#L6 "§doc ssh.enroll-sync") · [the forced command for the window](templates/sshd_config.j2#L570 "§doc ssh.enroll-match") · [nullok for the window only](templates/pam_sshd.j2#L63 "§doc ssh.pam-enroll") · [sudo totp-enroll](templates/totp-enroll.j2#L6 "§doc ssh.assisted-enroll")
- **Per distribution**, package names, paths and service names: [Debian and Ubuntu](vars/Debian.yml#L2 "§doc ssh.vars-debian") · [Rocky and AlmaLinux](vars/RedHat.yml#L2 "§doc ssh.vars-redhat") · [openSUSE](vars/Suse.yml#L2 "§doc ssh.vars-suse")

## Trade-offs

**AllowTcpForwarding yes** — TCP forwarding is enabled to support SSH tunnels for accessing internal admin tools without opening firewall ports. If you want to disable it (more restrictive), in your deployment's `settings.yml`:

```yaml
sshd_config:
  AllowTcpForwarding: false
```

Note that this breaks `ssh -L` tunnels used to access internal services like Prometheus, Grafana, or Portainer.

**AgentForwarding** is disabled (`AllowAgentForwarding: false`) because a compromised server could use a forwarded agent to authenticate to other servers. To reach a second server through this one, prefer `ssh -J` (`ProxyJump`) on your workstation: the agent never leaves it. Turning it on (`sshd_config: {AllowAgentForwarding: true}`) applies to every admin, and every run warns.

**The enrollment window trusts the key for a few days.** Inside it, whoever holds a new admin's key can enroll their own phone (nothing else), and the account is then theirs. The alerts to the admin and the security list are what catch that: an unexpected "TOTP set up" notice means remove the key and reset the admin. A shorter `ssh_totp_enroll_window_days` narrows it; `sudo totp-enroll`, with the admin present, avoids it entirely, at the cost of the superuser seeing the secret.

**The TOTP secret lives in the admin's home.** `setup-totp.sh` writes it owned by the admin, mode `0400`, and PAM refuses it otherwise. Malware running as that admin could copy it; the second factor still stops a key stolen from elsewhere, which is its purpose.

**The console takes the password alone, by default.** Someone with access to your provider account or hypervisor reaches the console, and needs only an admin's name and password there. The default password standard asks for 15 characters for that reason. `console_totp_enabled` asks for the code there too, at the cost described in [TOTP at the console](#totp-at-the-console): an admin who lost their phone can only get back in through the provider's rescue system.

**File transfer is on.** Anyone who has an admin's key and code can copy files in and out with `sftp`/`scp`, as they could through a shell, but more conveniently; every file it touches is logged, which copying through a shell is not. `ssh_sftp_enabled: false` turns it off (see [File transfer](#file-transfer)).

**The SSH client refuses very old servers.** With the server's restricted algorithms, a connection from this server to a host that offers none of them fails; allow that host its algorithms in the account's own `~/.ssh/config` (see [The SSH client on the server](#the-ssh-client-on-the-server)). It sends no password either: a host reached by password needs `PasswordAuthentication yes` there too.

**Tailscale SSH** — a second way in that skips this role's key + TOTP check; see [Tailscale SSH](../tailscale/README.md#tailscale-ssh) before enabling `tailscale_ssh`.

## Going further

- [OpenSSH `sshd_config` manual 🡽](https://man.openbsd.org/sshd_config): every directive this role sets.
- [Mozilla OpenSSH guidelines 🡽](https://infosec.mozilla.org/guidelines/openssh): the reasoning behind the algorithm choices.
- [google-authenticator-libpam 🡽](https://github.com/google/google-authenticator-libpam): the TOTP PAM module and its options.
- [PQC_ROADMAP.md](../../PQC_ROADMAP.md): the plan for post-quantum host keys.
- [docs/remote-access.md](../../docs/remote-access.md): port knocking, VPNs and tunnels in front of SSH.
