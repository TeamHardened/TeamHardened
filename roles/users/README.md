# Role: users

![Layer: access](../../docs/diagrams/layer-access.svg)

## In one sentence

Every administrator gets their own account with exactly the access their role allows, so every action on the server can be traced to a person, and removing someone from the team cuts off all of their access in one run.

**Assumes:** [least privilege](../../README.md#principle-of-least-privilege) and [audit trails](../../README.md#monitoring-audit-trails-and-accountability). **Builds on:** nothing; it runs second, before the [ssh](../ssh/README.md) role lets only these accounts log in.

## Concepts

### One person, one account

When several people share `root` or an `admin` account, the logs say "root restarted the database" and nobody can tell who. Here every administrator logs in to their own account and uses `sudo` for anything that needs root, so the record says "alice restarted the database". Root's own password is locked, so `sudo` is the only way to become root.

Each account has a fixed user ID (UID). Linux records file ownership and audit events by UID, not by name, so a UID is never changed and never given to someone else: whoever received a former admin's UID would own every file that admin created, audit logs included.

### Session logging

Admins act with root's power on everyone's behalf, so what they do as root is recorded under their own name. There are three levels of record, from least to most detailed. Only the first is on by default:

| Record | What it holds | Setting | Read it with |
|---|---|---|---|
| **Commands** | every program run as root, with its arguments, even from inside a root shell ([auditd](../auditd/README.md)); each `sudo` command also in `/var/log/sudo.log` | always on | `sudo ausearch -k privileged-commands -i` |
| **Typed input** | what an admin types in an SSH or console session, inside root shells and editors too, such as a shell's own commands (`cd`, `export`) or the lines changed in `vi` | `ssh_session_input_logging_enabled`, off | `sudo aureport --tty -i` |
| **Full sudo sessions** | what each `sudo` session was given and what it showed on screen, played back like a video | `users_sudo_session_logging_enabled`, off | `sudo sudoreplay -l` |

The command record answers most questions after an incident: who changed what, and when. Typed input fills the gaps the command record leaves, such as a configuration file edited in an editor, where the command record shows only that `vi` was opened. A full sudo session also shows what came back on screen, at the cost of disk space. sudo-rs, the memory-safe sudo some distributions are moving to, cannot record full sessions.

Recording typed input is also what a keylogger does, but it has nothing else in common with one. A keylogger is hidden, runs on someone's own computer, and sends what it captures to whoever planted it. Session logging is limited in four ways:

- **It covers only sessions on this server,** which admins use to act with root's power.
- **It is announced:** every admin is told at each login while it is on.
- **It skips hidden input:** what is typed with echo off on the admin's own terminal, such as sudo's password, is never recorded. A program run through sudo is the exception: sudo relays keys to it through a terminal of its own, in raw mode, so its hidden prompts are recorded (`sudo passwd`, a database client asking for a password). Put secrets in place with `put-secret`, which sudo runs on the admin's own terminal.
- **Only superusers can read it,** through `sudo`, plus the remote log collector when there is one.

Its purpose is accountability: a change to the server can be traced to the person who made it, and the use of a stolen account can be reconstructed afterwards. Before turning it on, tell your admins, and check whether your employment contracts or local law require their consent.

A secret that ends up in these records is not redacted from them: it is replaced ([below](#a-secret-that-was-seen-is-replaced)).

### A secret that was seen is replaced

A password, an API key or a token is only safe while nobody but its users has seen it. Once it has been seen where it should not be, it is **exposed**, and the only fix is to replace it with a new one. Some ways that happens:

- **Typed where it is recorded:** on a command line (`mysql -pSECRET`, `curl -H "Authorization: …"`), which the audit log keeps with every command run as root, or into an editor while [session logging](#session-logging) records typed input.
- **Written down in the clear:** in a chat, a ticket, an email, a wiki page, a spreadsheet or a plain-text list of passwords, or in a commit, even one reverted later.
- **Seen or copied:** on a shared screen or a screenshot, in a backup kept somewhere else, by someone who has since left.

Deleting it afterwards does not undo any of these. Logs are copied off the server as they are written, to the remote collector, and kept in backups and in the system journal, which cannot be edited. Chats and email have their own archives. Nobody can tell who read it in the meantime. Hiding a secret only hides that it is exposed. Replacing it makes the old one worthless wherever it went. So:

1. **Make a new one.** Generate it, so that nobody has to type or read it (`put-secret --generate`, or a password manager's generator).
2. **Put it everywhere the old one was used:** the file the application reads, and the other end, such as the database user, or the service that issued the key.
3. **Restart what reads it,** then **revoke the old one** where the issuer allows it (an API key, a token), and check that nothing still uses it.
4. **Look at what it protected** for use you cannot explain, from the time it was exposed.

Exposing a secret by mistake happens to everyone; say so straight away rather than tidying it away, so that it is replaced while that is still cheap. The same applies to this playbook's own secrets in the vault (`secrets.yml`): replace an exposed one at its issuer, then with `ansible-vault edit`, and run the playbook.

To keep a secret from being exposed in the first place, never put it on a command line, and type it only at a prompt that does not show it. [`put-secret`](files/put-secret.py#L4 "§doc users.put-secret") does both: it puts a secret into a file, or into one `NAME=` line of a `.env` file, from a hidden prompt, a pipe from a password manager, or a new random one that nobody sees. Its prompt does not echo what is typed, and sudo runs it on the admin's own terminal, not one of sudo's, with its session recording off, so neither kind of session logging records the secret. It refuses the value it is replacing, because an exposed secret is only safe again once a new one replaces it.

### Two kinds of administrator

Not everyone who restarts a service needs to control the whole server. A **superuser** may do anything, through `sudo`. A **project-admin** looks after only the projects that list them in `project_admins`:

| | Superuser | Project-admin |
|---|---|---|
| Log in over SSH (key + code) | yes | yes |
| Any command as root, through `sudo` | yes, recorded | no |
| Which projects | all | only those that list them |
| Start, stop and restart a project | yes | their projects, through narrowly scoped `sudo` |
| Edit a project's `.env` and config files | yes | their projects |
| Change what a project runs (its compose file) | yes, through git | no: the file is root's |
| Control the containers directly | yes | depends on the runtime ([On your runtime](#on-your-runtime)) |

### Access that follows the configuration

<details>
<summary>An admin account's lifecycle</summary>

An admin account goes through four states, each reached by editing admin_users and running the playbook. Added: an admin_users entry with a fixed UID between 1001 and 1049. Active: the admin has their own account and SSH key, their groups are set exactly by their role, and the commands they run as root are recorded. Role changed: when the role or project assignment changes, the next run removes every group the role no longer grants, and the account returns to active. Suspended: the shell becomes nologin, the password is locked, the keys are removed and all groups are cleared. Throughout, the UID is kept for good and never reused, so files and audit records keep naming the right person.

</details>

![An admin account's lifecycle](diagrams/lifecycle.svg)

An account is described in `admin_users`, and the server follows that description on every run. Group memberships are set **exactly**: each admin ends up in the groups their role grants and no others, so demoting a superuser or taking someone off a project removes the old access on the next run instead of leaving it behind. SSH keys work the same way: any key not listed is removed, so a key that leaked or belonged to a departed admin stops working on the next run.

When someone leaves, their entry gets a `suspended` date. The next run closes every way in at once (shell, password, keys and groups) and ends what the account left running, but keeps the account, so its UID stays reserved and the records keep naming the right person. An entry that was deleted instead is [treated the same](tasks/main.yml#L103 "§doc users.unlisted"), with a warning: an account in the admin group that nobody lists is one nobody is watching.

### Dev servers

A host marked `unsafe_dev_server=true` in the inventory relaxes this for project-admins, so they can change their own containers directly: compose files stay writable for them, and the next update runs what they wrote without a superuser's review. That is why the setting's name says *unsafe*, every run prints a warning, and every login shows a banner. Use it only on hosts without production data.

## How this project hardens it

### Security threats addressed

| Threat | Mitigation in the code |
|---|---|
| A shared account hiding who did what | [named accounts with fixed UIDs](tasks/main.yml#L383 "§doc users.accounts"), and [every sudo session recorded](templates/sudoers_admins.j2#L37 "§doc users.sudo-superusers") |
| Root reached without a record | [root password locked](tasks/main.yml#L707 "§doc users.root-lock"); root login over SSH refused by the [ssh](../ssh/README.md) role |
| Stale keys (departed admins, leaked keys) | [exclusive authorized_keys](tasks/main.yml#L424 "§doc users.keys"): keys not in `admin_users` are removed on every run |
| A demoted admin keeping old access | [exact group membership](tasks/main.yml#L343 "§doc users.exact-groups"): groups the role no longer grants are removed |
| A departed admin still able to log in | [suspension](tasks/main.yml#L515 "§doc users.suspension"): shell, password, keys and groups revoked, and the sessions still open ended, in one run; the same for [an account whose entry was deleted](tasks/main.yml#L103 "§doc users.unlisted") |
| A departed admin's program starting again at every boot | [services without a login turned off](tasks/main.yml#L571 "§doc users.no-linger") when an admin is suspended, and [refused to project-admins](templates/polkit-project-admins.rules.j2#L2 "§doc users.no-linger-rule") altogether |
| A UID reused, handing over someone's files | [UIDs checked present and unique](tasks/main.yml#L51 "§doc users.validate"); suspended accounts are kept, never deleted |
| A project-admin escalating to root | [narrowly scoped sudo](templates/sudoers_admins.j2#L138 "§doc users.sudo-projects"), [one group per project](tasks/main.yml#L248 "§doc users.project-groups"), compose files owned by root and [immutable](../projects/tasks/lock.yml#L2 "§doc projects.lock") |
| A sudo password known to someone other than its admin | accounts are created without one; [each superuser sets their own first one](templates/set-first-password.j2#L6 "§doc users.first-password"), checked against the password policy and never I/O-logged |
| The cloud image's own account staying root without a password | [cloud-init's grant removed](tasks/image_account_sudo.yml#L11 "§doc users.image-sudo") at the end of every run, once the run no longer needs it |
| A secret recorded or written down where it should not be | [replaced, not hidden](#a-secret-that-was-seen-is-replaced): [put-secret](files/put-secret.py#L4 "§doc users.put-secret") puts a new one in place without showing or recording it |
| A shell left open on an unattended workstation | [idle shells close](#idle-shells-close) after 15 minutes |
| A project-admin's process left running after they log out, with their rights and nobody watching | [their processes end at logout](templates/logind-project-admins.conf.j2#L2 "§doc users.logout-cleanup") |
| A project-admin who learned a superuser's password becoming them with su | [su only for superusers](tasks/main.yml#L181 "§doc users.su") |
| An admin's files read by other accounts | [each admin's home for its owner only](tasks/main.yml#L400 "§doc users.home-mode") |
| A sudoers typo locking every admin out | the fragment is [validated with visudo](tasks/main.yml#L835 "§doc users.sudoers-deploy") before it replaces the old one |

### Security measures in detail

The measures are applied in the order listed. Expand each to read what it does and what threat it mitigates.

<details id="named-admin-accounts-with-fixed-uids">
<summary><strong>Named admin accounts with fixed UIDs</strong></summary>

> **Each administrator has their own account so audit logs can attribute every action to a specific person.**
>
> When multiple people share a "root" or "admin" account, the audit log says "root ran this command" but you cannot determine who. UIDs are assigned from a reserved range (1001–1049) and remain stable even if the account is recreated — meaning file ownership and audit records remain consistent across reinstalls. This is the foundation of any meaningful audit trail.
>
> This measure has no toggle. Every other control in this role builds on named accounts existing at all — there is no "relaxed" version of it that isn't equivalent to a server with no working admin logins.

</details>

<details id="exclusive-authorized_keys-management">
<summary><strong>Exclusive authorized_keys management</strong></summary>

> **Removes any SSH keys not listed in the playbook, so key rotation takes effect immediately and completely.**
>
> Without exclusive key management, manually-added keys accumulate over time — ex-employees, temporary access grants, forgotten emergency keys. Ansible's `exclusive: true` on `authorized_key` tasks removes any key not present in the playbook before adding the current ones. Running the playbook after an employee leaves revokes their access within seconds, with no risk of missing a server they once touched.
>
> **Configurable:** [`users_unmanaged_keys_enabled`](defaults/main.yml#L10 "§doc users.settings") — 🚨 turning it on lets keys added outside the playbook, including a departed admin's, survive every run. **In the code:** [the task](tasks/main.yml#L424 "§doc users.keys").

</details>

<details id="account-suspension-procedure">
<summary><strong>Account suspension procedure</strong></summary>

> **Revokes shell, password, SSH keys, and all group memberships in one playbook run when an admin departs.**
>
> Access revocation is only complete if it happens on every system simultaneously and covers every access path. The `users` role handles suspension by: locking the password, replacing the shell with `/sbin/nologin`, removing `authorized_keys`, removing the account from all supplementary groups (including `admins`, `docker`, `sudo`), and stopping the services it runs without a login. The account itself is preserved (not deleted) so that UID-based file ownership and audit records remain meaningful.
>
> This measure has no global toggle. It is already opt-in per admin — nothing happens to anyone unless their own `admin_users` entry sets `suspended: true`. A global switch to disable it would either silently no-op an explicit `suspended: true` an operator has already set (the operator would believe a departed admin is locked out when they are not — precisely the kind of footgun this procedure exists to prevent), or require a second loud safeguard that adds complexity without giving the operator anything beyond what leaving `suspended` unset already provides.

</details>

<details id="root-password-locked">
<summary><strong>Root password locked</strong></summary>

> **Disables direct root login with a password, requiring all privilege escalation to go through sudo.**
>
> A locked root password (`!` in `/etc/shadow`) means no password — not even a blank one — will authenticate as root via console, PAM, or any other mechanism that checks the password hash. All elevated operations must go through `sudo`, which logs the requesting user's name, the command run, and the timestamp. This creates an attributable audit trail even for root-level operations.
>
> **Configurable:** [`users_root_password_enabled`](defaults/main.yml#L10 "§doc users.settings") — 🚨 turning it on leaves whatever root password the image had as a way in that bypasses sudo's record. **In the code:** [the task](tasks/main.yml#L707 "§doc users.root-lock").

</details>

<details id="session-logging-settings">
<summary><strong>Session logging</strong></summary>

> **Records what admins do as root, at the level of detail you choose: commands always, typed input and full sudo sessions when turned on.**
>
> Each level is explained under [Session logging](#session-logging) above. Every command run as root is recorded by the auditd role whatever these settings say, and sudo's own lines go to `/var/log/sudo.log` (the logging role copies them there from the authentication log).
>
> **Typed input** is recorded by the kernel itself, through the PAM module `pam_tty_audit`, which the ssh role adds to the SSH and console logins. A process in the session cannot switch it off without root. The records are in the audit log and go where it goes: into the system log and to the remote collector, and to Wazuh when its agent is installed. Sessions opened through Tailscale SSH (`tailscale_ssh`) bypass sshd's login steps, so their typed input is not recorded.
>
> **Full sudo sessions** are recorded by classic sudo (`log_input`, `log_output`) under `/var/log/sudo-io/<username>/`, and `sudoreplay` plays them back. Recordings add up: every Ansible run records a session for each task it runs as root. Every hour `sudo-io-trim` removes the oldest once they all pass `sudo_io_max_mb` (1024 MiB), and says so in the journal (`journalctl -u sudo-io-trim`).
>
> Ubuntu 26.04 ships sudo-rs (a rewrite of sudo in Rust) as its `sudo`. Its version lacks a setting the admins' sudo rules need (`runcwd`, from sudo-rs 0.2.14), and no version records full sessions, so the role switches such a host back to the classic sudo that Ubuntu installs beside it ([the task](tasks/main.yml#L739 "§doc users.classic-sudo")).
>
> **Configurable:** [`ssh_session_input_logging_enabled`](../common/defaults/main/ssh.yml#L23 "§doc ssh.session-input-setting") and [`users_sudo_session_logging_enabled`](defaults/main.yml#L10 "§doc users.settings"), both off by default, and `sudo_io_max_mb`. sudo access never depends on them. **In the code:** [the login step](../ssh/templates/pam_sshd.j2#L159 "§doc ssh.pam-tty-audit"), [at the console](../ssh/tasks/main.yml#L769 "§doc ssh.console-tty-audit"), [the notice at login](templates/admin_profile.j2#L56 "§doc users.session-notice"), [sudo's recording](templates/sudoers_admins.j2#L37 "§doc users.sudo-superusers"), [the trim](templates/sudo-io-trim.j2#L4 "§doc users.sudo-io-trim").
>
> Read more: [pam_tty_audit 🡽](https://man7.org/linux/man-pages/man8/pam_tty_audit.8.html), [aureport 🡽](https://man7.org/linux/man-pages/man8/aureport.8.html), [sudoreplay 🡽](https://www.sudo.ws/docs/man/sudoreplay.man/)

</details>

<details id="first-sudo-password">
<summary><strong>Each superuser sets their own sudo password</strong></summary>

> **The playbook never sets or knows a password; a superuser sets their own first one with `set-sudo-password`, offered right after their TOTP setup.**
>
> sudo asks superusers for their password, the speed bump against a stolen session. A password the playbook handed out would be known to whoever set it, so accounts are created without one. The one sudo rule a superuser can use without a password runs `/usr/local/sbin/set-first-password`, which changes only the caller's own account, only while it has no password at all, and only to one that meets the host's [password standard](../base/README.md#password-standards) (`pwscore`). sudo does not I/O-log it, since its input is the password. `set-sudo-password` shows the rules in plain words (written from the same settings as the check), says why a password was refused, and asks for another until one is accepted. The password is required, not offered: until a superuser has one, every SSH login (key + code) can only choose it, through the ssh role's forced first-login command, and sudo, Ansible as them, and every other command wait. A check that cannot run at all (a broken `pwquality.conf`) is reported as the server's fault, not the password's, and alerted to the security list. Later changes are `passwd`, which asks for the current one. Each first password raises a notice to the security list; every run lists superusers who have none yet, and their every login reminds them.
>
> **In the code:** [the helper](templates/set-first-password.j2#L6 "§doc users.first-password"), [the tasks](tasks/main.yml#L845 "§doc users.first-password-tasks").

</details>

<details id="project-admin-least-privilege-access">
<summary><strong>Project-admin least-privilege access</strong></summary>

> **Non-superuser administrators can manage only their assigned Docker projects — they cannot run arbitrary commands, access the Docker socket, or touch other projects.**
>
> Not every person who needs to restart a service or update an environment variable should have full root access to the host. The `project-admin` role in `admin_users` provides a middle ground: each project-admin is assigned to specific `projects[]` entries via the `project_admins` field and receives only the access needed for those projects.
>
> On **production hosts**, project-admins get:
>
> - SSH login (key + TOTP, same as superusers)
> - Membership in per-project Unix groups (`project-<name>`) — not the blanket `projects` group
> - Scoped sudo limited to starting, stopping and restarting their assigned project services (`project-<name>`), reading their logs (`project-logs <name>`) and applying their project's newest commit now (`projectctl update <name>`), the same commands on Podman and Docker hosts
> - Write access to `.env` and config files in their project directories
> - Read-only access to `docker-compose.yml` (root-owned `0644` and immutable, so it cannot be deleted and replaced either; changed only through git)
> - Email alerts for their own projects only: service failures, CVE findings in their containers, and auto-update rollbacks (on Kubernetes, CVE findings in the namespace their project names). The host's alerts (bans, intrusion detection, file integrity, the host's CVEs) go to superusers alone, so a project-admin has no `alert_level`: they would name other projects and accounts.
>
> Project-admins are **not** in the OS sudo group, **not** in the `projects` group, and **not** in the `docker` group. They cannot access other projects' directories or escalate to root. Every command they run as root is recorded under their name by the audit rules, as a superuser's is.
>
> What a project-admin may do with containers depends on the runtime: see [On your runtime](#on-your-runtime).

</details>

<details id="dev-server-relaxed-access">
<summary><strong>Dev server relaxed access (unsafe_dev_server)</strong></summary>

> **On hosts flagged as development servers, project-admins get writable compose files so they can build and test containerized applications.**
>
> Setting `unsafe_dev_server=true` in the inventory for a host relaxes one production safeguard for project-admins: compose files remain group-writable instead of being root-owned and immutable. They never join the `docker` group, which is equivalent to root (`docker run -v /:/host --privileged` reaches the whole disk): projects run rootless on either engine, so `sudo -u ct-<project> podman|docker` already gives them their project's engine. All other hardening (firewall, auditd, SSH configuration, IDS, sysctl) runs identically.
>
> This is an intentional and documented trade-off: a writable compose file lets a project-admin change what their project runs without review, still inside the project's own account. The playbook makes this visible at three levels:
>
> - A boxed **WARNING** in Ansible output during every playbook run
> - A yellow **DEVELOPMENT SERVER** banner displayed on every SSH login
> - The variable name itself — `unsafe_dev_server` — which forces the operator to acknowledge the risk when setting it
>
> Do not set `unsafe_dev_server=true` on production hosts. Do not store production secrets or data on dev servers.

</details>

## On your runtime

A superuser controls everything on every runtime. What a project-admin may do with their project's containers depends on how the containers run:

<details>
<summary><strong>Compose hosts</strong> (Podman or Docker) — full control of their project's own engine, nothing else</summary>

Each project runs as its own unprivileged account, `ct-<project>`, on rootless Podman or its own rootless Docker daemon, so giving a project-admin that account's engine reaches that project and nothing else: no root, no other project. [Their sudo rules](templates/sudoers_admins.j2#L138 "§doc users.sudo-projects") allow:

- `sudo -u ct-<project> podman …` (or `docker …`, as the host's engine is): ps, exec, inspect, volumes, and on Podman secrets;
- starting, stopping and restarting the project's unit;
- `sudo project-logs <project>` for its logs;
- `sudo projectctl update <project>`, to apply the project's newest commit and images now instead of at the next timer run, with the same checks, backup and rollback (only where `update_enabled` is on);
- for a project behind the WAF, `sudo waf-log <project>`, for what the WAF blocked on its sites and by which rule, and `sudo waf-unban <project> <address>`, to lift a ban on them.

`systemctl status` works without sudo; it is deliberately not granted with it, because as root its pager can open a root shell. Only superusers are in the `docker` group, which matters only where a root Docker daemon runs.

</details>

<details>
<summary><strong>Kubernetes</strong> — no projects to manage</summary>

Kubernetes nodes run no `projects`, so a project-admin has nothing to manage there. Access to the cluster itself is Kubernetes RBAC, outside this playbook; superusers still log in and use `sudo` as everywhere.

</details>

## Check it yourself

These commands only read; they are safe on a production server. Replace `alice` with a superuser and `bob` with a project-admin.

1. **A superuser's groups:**

   ```bash
   id alice
   ```

   Expect `admins`, the distribution's sudo group (`sudo` on Debian and Ubuntu, `wheel` on Rocky, AlmaLinux and openSUSE), `projects`, `docker` and `proc` (which sees every process: [the base role](../base/README.md#each-account-sees-its-own-processes)), and nothing else besides the user's own group.

2. **A project-admin's groups:**

   ```bash
   id bob
   ```

   Expect `admins` and one `project-<name>` group per project that lists them; no sudo group, no `docker`.

3. **A project-admin's sudo rules, all of them:**

   ```bash
   sudo -l -U bob
   ```

   On a Podman host, for a project called `webtest`, expect exactly these rules: `(ct-webtest) NOPASSWD: /usr/bin/podman`, `(root) NOPASSWD:` the unit's start, stop and restart plus `project-logs webtest`, `(root) NOPASSWD: /usr/local/sbin/projectctl update webtest` (without it when `update_enabled` is off), and for a project behind the WAF `(root) NOPASSWD: /usr/local/sbin/waf-log webtest`. Anything else they try with `sudo` stops at a password prompt and is refused.

4. **Root's password is locked:**

   ```bash
   sudo passwd -S root
   ```

   Expect `root L …`: `L` means locked.

5. **Root commands are recorded.** After an admin has used `sudo`:

   ```bash
   sudo tail -n 3 /var/log/sudo.log
   sudo ausearch -k privileged-commands -i --start today | tail -n 5
   ```

   The first shows sudo's line for each command (`alice : … ; USER=root ; COMMAND=…`), the second the audit record of each program run as root, with `auid=alice`. With `ssh_session_input_logging_enabled`, `sudo aureport --tty -i --start today` lists what was typed in each session; with `users_sudo_session_logging_enabled`, `sudo sudoreplay -l` lists the recorded sudo sessions, and `sudo sudoreplay <id>` plays one back.

6. **A suspended admin is shut out:**

   ```bash
   getent passwd former-admin
   ```

   The line ends in `/sbin/nologin`, and `~former-admin/.ssh/authorized_keys` is gone.

## Running it

### Adding an admin

Add an entry with the next unused `uid`, their public key and their `email`, and for a project-admin `role: project-admin` plus their name in each project's `project_admins`. Then run the playbook (`--tags users,ssh` is enough):

```yaml
admin_users:
  - name: webdev2
    uid: 1004
    added: "2026-11-02"
    role: project-admin
    email: "webdev2@example.com"
    ssh_public_key: "ssh-ed25519 ..."
```

The new admin is emailed how to finish: within the ssh role's [enrollment window](../ssh/README.md#totp-enrollment) they log in once with `ssh -t` and set up TOTP, which their key alone can do and nothing more; a superuser then also chooses their sudo password. Without an `email`, pass the instructions on yourself.

### A command guide at login

Every interactive login of an admin prints their projects, if they manage any (`Projects you manage here: webtest (active).`), and a reminder: `Commands and tips for this server (logs, the WAF, bans, alerts): project-help`. [`project-help`](templates/project-help.j2#L4 "§doc users.project-help") prints a short guide, each command listed only where its tool is installed:

- **Their projects** (a superuser's: every project): the host's engine, each project's state and whether they may apply its updates on demand; the commands for logs, restarts, updates, the project's engine and its files; how to replace a secret without showing it (`put-secret`).
- **Behind the WAF:** what it does and how it is hardened here, each site's own WAF settings, and what to do when someone sees "403 Forbidden" (`waf-log --request` with the page's Request ID, `waf-unban`, and how a false positive is fixed).
- **The host:** `sudo -l`, `systemctl --failed`, disk and memory.
- **For a superuser**, the server's everyday commands: the latest alerts and their reports, SSH and WAF bans, the firewall, an AIDE check and accepting a change, the mail queue, where DNS goes, admins' TOTP, renewing a sudo password, today's root commands.
- Where this playbook's documentation is.

It runs unprivileged and asks sudo only with `-l`, which runs nothing. Logins without a terminal (scp, sftp, a command over ssh) print nothing, so their output stays clean.

### Putting a secret in place

A project's secrets belong in its entry's `secrets` list, not in its checkout, which other accounts on the host can read. The projects role makes each one at random; to use a value of your own instead (a mail provider's password, an API key), or to replace one that was exposed, put it in place as the project's account ([projects](../projects/README.md#generated-secrets)):

```bash
sudo -u ct-blog put-secret /var/lib/project-accounts/ct-blog/project-secrets/smtp_password             # typed at a hidden prompt, twice
pass show mail/blog | sudo -u ct-blog put-secret /var/lib/project-accounts/ct-blog/project-secrets/smtp_password   # from a password manager
sudo -u ct-blog put-secret --generate /var/lib/project-accounts/ct-blog/project-secrets/session_key     # a new random one, never shown
sudo systemctl restart project-blog.service
```

Elsewhere on the host, a superuser does the same with `sudo put-secret FILE`, or `sudo put-secret FILE NAME` for one line of an environment file, such as a systemd unit's `EnvironmentFile`.

Without `NAME`, the whole file becomes the secret, written with no newline at the end, as the generated ones are. With it, the line becomes `NAME='value'`: Compose and systemd read single-quoted values literally, so a `$` in the secret is not taken for a variable. The file is rewritten in place, so it keeps its owner, mode and SELinux label; a new file is created with mode 0600. Never give the secret itself as an argument: put-secret refuses extra arguments and says why.

### A forgotten sudo password

Another superuser clears it; the admin's next SSH login (`ssh -t`) then asks for a new one, and allows nothing else until it is set:

```bash
sudo usermod -p '!' <admin>
```

The new one may not be one of their earlier passwords (the base role's [password standards](../base/README.md#password-standards)).

### A locked sudo password

A few wrong sudo passwords in a row lock it for a while (15 minutes under the default standard), even the right one is then refused, and the admin's SSH login still works. Another superuser sees who is locked and unlocks them:

```bash
sudo faillock
sudo faillock --user <admin> --reset
```

### A new password when the rules change, or it expires

A password is checked when it is set, so changing the rules (`password_standard`, `password_rules`, or a newer edition of a standard in a playbook update) leaves older passwords as they were. Every superuser whose password is older than the change [is due to renew it](templates/set-first-password.j2#L41 "§doc users.renewal-due") and is emailed why at the end of the next full run. So is one whose password [has expired](tasks/main.yml#L902 "§doc users.password-ageing") (`password_max_age_days`, which `cis`, `pci_dss` and `stig` set): they are [emailed a week before](templates/password-expiry-notice.j2#L6 "§doc users.expiry-notice"), and again when it expires.

From then until they choose a new one, sudo refuses them, so the old password cannot become root, and their next SSH login (with a terminal: `ssh -t`) can only [renew it](templates/set-sudo-password.j2#L41 "§doc users.renewal-dialog"): after the key and the TOTP code, `passwd` asks for the current password and then the new one twice. That happens after the login, with no time limit, so there is time to store the new one in a password manager. Normally sshd would ask for an expired password's replacement during the login itself, within its 30 seconds for logging in, and a connection without a terminal (Ansible's) could not log in at all; the [ssh role's account check](../ssh/templates/pam_sshd.j2#L122 "§doc ssh.pam-account") lets an expired password through, because an SSH login never uses it. At the console, `set-sudo-password` does the same, and every login there reminds them. Until they renew it, Ansible cannot become root as them.

### Suspending an admin who leaves

Add a `suspended` date to their entry and run the playbook:

```yaml
admin_users:
  - name: former-admin
    uid: 1003
    suspended: "2026-04-01"    # the departure date
    ssh_public_key: "ssh-ed25519 ..."
```

**Do not delete the entry or give the UID to anyone else** (see [One person, one account](#one-person-one-account)). Should an entry get deleted anyway, the next run closes the account just the same and says so; put the entry back with its `suspended` date, so the UID stays reserved. The run also ends the admin's sessions that are still open, and everything running in them (tmux included). The one exception is the account the run itself connects as: ending its sessions would cut the run off, so it warns instead; run the playbook again as another superuser.

### Keeping a group added by hand

Exact membership also removes a group you added by hand (`usermod -aG systemd-journal alice`) or that a package added. To keep one, list it in `users_preserved_groups` (for every admin) or in that admin's own `preserved_groups`. A listed group is only kept, never granted: add the admin to it once by hand. Groups the playbook grants by role are refused in these lists, because keeping them would undo a demotion.

### Idle shells close

A shell waiting at a prompt keeps every right its account has, root's after `sudo -i`, for whoever sits down at the workstation it was left open on. Every interactive login shell [closes itself](templates/admin_profile.j2#L8 "§doc users.idle-timeout") after 15 minutes without input (bash's `TMOUT`), root's and those in tmux or screen included; the shell cannot unset it. Change the time, or turn it off with 0, in [`users_shell_idle_timeout`](defaults/main.yml#L36 "§doc users.idle-timeout-setting"). Ansible's own connection runs no shell, so a long run is not cut off.

### A project-admin's processes end at logout

Something a project-admin leaves running (a tmux session, a `nohup` script, a background job) would otherwise keep their rights after they log out, with nobody watching it, and outlast their suspension. When a project-admin's last session ends, logind [ends every process left in it](templates/logind-project-admins.conf.j2#L2 "§doc users.logout-cleanup"). Nor can they [turn on services that run without a login](templates/polkit-project-admins.rules.j2#L2 "§doc users.no-linger-rule") (*lingering*), which systemd lets any other account do for itself. Their projects' containers keep running: they belong to the project account's own service manager, even those a project-admin starts with `sudo -u ct-<project> podman`. Superusers keep tmux across a dropped connection. Turn it off with [`users_project_admin_processes_end_at_logout`](defaults/main.yml#L45 "§doc users.logout-cleanup-setting").

### Bootstrap safety

This role is tagged `bootstrap` and runs second, after `base` and before `ssh`: the accounts, including Ansible's own, exist before the ssh role allows only admin-group members to log in. A first run logs in as the cloud image's own account, whose passwordless sudo (cloud-init's `/etc/sudoers.d/90-cloud-init-users`) it needs until its last task; then [it removes that grant](tasks/image_account_sudo.yml#L11 "§doc users.image-sudo"), and every later run removes it again if cloud-init wrote it back. Afterwards that account has no sudo: run the playbook as your own admin account.

## Where it lives in the code

- **Settings you change:** [admin_users and its fields](../common/defaults/main/users.yml#L6 "§doc users.admin-users"), [the escape hatches and preserved groups](defaults/main.yml#L10 "§doc users.settings"), `project_admins` on each `projects` entry, and `unsafe_dev_server` in the inventory.
- **The tasks**, `tasks/main.yml`: [checks on admin_users](tasks/main.yml#L51 "§doc users.validate") · [superusers and project-admins](tasks/main.yml#L150 "§doc users.roles") · [dev servers](tasks/main.yml#L228 "§doc users.dev-server") · [one group per project](tasks/main.yml#L248 "§doc users.project-groups") · [exact group membership](tasks/main.yml#L343 "§doc users.exact-groups") · [accounts with fixed UIDs](tasks/main.yml#L383 "§doc users.accounts") · [exclusive keys](tasks/main.yml#L424 "§doc users.keys") · [suspension](tasks/main.yml#L515 "§doc users.suspension") · [project-admins' processes end at logout](templates/logind-project-admins.conf.j2#L2 "§doc users.logout-cleanup") · [root password locked](tasks/main.yml#L707 "§doc users.root-lock") · [su for superusers](tasks/main.yml#L181 "§doc users.su") · [homes for their owner](tasks/main.yml#L400 "§doc users.home-mode") · [classic sudo, not sudo-rs](tasks/main.yml#L739 "§doc users.classic-sudo") · [sudoers, validated](tasks/main.yml#L835 "§doc users.sudoers-deploy") · [alerts for project-admins](tasks/main.yml#L1007 "§doc users.notifications") · [shell profile](tasks/main.yml#L1036 "§doc users.profile") · [password expiry](tasks/main.yml#L902 "§doc users.password-ageing") ([the email a week ahead](templates/password-expiry-notice.j2#L6 "§doc users.expiry-notice")) · [new passwords after the rules change](tasks/renew_passwords.yml#L11 "§doc users.renew") and [the image account's sudo removed](tasks/image_account_sudo.yml#L11 "§doc users.image-sudo"), both run last by [playbook.yml](../../playbook.yml)
- **put-secret**: [the helper](files/put-secret.py#L4 "§doc users.put-secret") · [installed](tasks/main.yml#L867 "§doc users.put-secret-task") · [in the guide](templates/project-help.j2#L279 "§doc users.help-secrets")
- **sudo**, `templates/sudoers_admins.j2`: [where sudo finds the helpers](templates/sudoers_admins.j2#L24 "§doc users.secure-path") · [superusers and the session record](templates/sudoers_admins.j2#L37 "§doc users.sudo-superusers") · [project-admins](templates/sudoers_admins.j2#L138 "§doc users.sudo-projects")
- **The shell profile**, `templates/admin_profile.j2`: [idle shells close](templates/admin_profile.j2#L8 "§doc users.idle-timeout") · [the dev-server banner](templates/admin_profile.j2#L102 "§doc users.dev-banner")

## Trade-offs

- **Exact group membership removes groups added by hand.** List the ones to keep (see [Keeping a group added by hand](#keeping-a-group-added-by-hand)).
- **A demotion reaches new sessions.** Processes of a session that was open during the run keep the old groups until logout. (A suspension ends those sessions.)
- **A project-admin's tmux does not survive a dropped connection.** Everything in their session ends with it; long work belongs in their project's own services.
- **Dev servers trade isolation for convenience** for project-admins; never on a host with production data.
- **Under `cis`, `pci_dss` and `stig`, every superuser renews their sudo password** every 365, 90 or 60 days; until they do, sudo and Ansible as them are refused. `nist` (the default) never expires one.
- **Any change to the password rules asks for new passwords,** looser ones included: the role cannot tell a stricter rule set from a looser one. The comparison is by day, so a password set on the day the rules changed is kept.
- **Classic sudo instead of sudo-rs on Ubuntu.** sudo-rs is written in a memory-safe language, which rules out a class of bugs classic sudo has had. Ubuntu 26.04's version cannot run the admins' sudo rules (it lacks `runcwd`), and no version records full sudo sessions. The role will offer sudo-rs once the distributions ship a version that can.
- **Session logging is off by default.** Every command run as root is recorded either way; turn on typed input or full sudo sessions when you need the detail, and tell your admins first ([Session logging](#session-logging)).
- **The escape hatches** (`users_unmanaged_keys_enabled`, `users_root_password_enabled`) each print a warning on every run while turned on; what each gives up is in its measure entry above.

## Going further

- [sudo documentation 🡽](https://www.sudo.ws/docs/man/sudoers.man/): the rules and `log_input`/`log_output`; `sudoreplay` plays a recorded session back.
- [sudo-rs 🡽](https://github.com/trifectatechfoundation/sudo-rs): sudo rewritten in Rust; its README lists what it does not support.
- [Sharing the work](../../docs/running-a-server.md#sharing-the-work): superusers, project-admins and developers, side by side.
- [The ssh role](../ssh/README.md): how these accounts log in.
- [The auditd role](../auditd/README.md): how root actions are attributed to the admin who logged in.
