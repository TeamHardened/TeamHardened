# Role: users

Manages the full lifecycle of administrator accounts: creation, SSH key deployment, sudo configuration, and suspension. Runs second in the role sequence so all admin accounts exist before the `ssh` role restricts access to them.

## What it does

1. **Creates groups** — `admin_group`, `docker_projects_group`, `docker` (before Docker is installed), the OS sudo group when the distribution lacks it (minimal openSUSE has no `wheel`), and per-project groups (`docker-project-<name>`) for projects that declare `project_admins` .
2. **Validates** — asserts UIDs are present and unique, role values are valid, and `project_admins` entries reference real `admin_users` names.
3. **Creates superuser accounts** — fixed UID, `/bin/bash` shell, and membership in `admin_group`, `docker_projects_group`, the OS sudo group and `docker` (this role creates the `docker` group before Docker is installed).
4. **Creates project-admin accounts** — fixed UID, `/bin/bash` shell, and membership in `admin_group` (for SSH access) plus per-project groups for each project that lists them. Project-admins do **not** get the docker-projects group, the OS sudo group, or docker group membership (except on [dev servers](#dev-servers)).
5. **Sets group membership exactly** — every active admin ends up in exactly the groups their role grants, plus any [preserved groups](#exact-group-membership) they already belong to. Demotions and removals from a project take effect on the next run.
6. **Installs SSH keys** — using `exclusive: true`, which removes any key not listed in the playbook. Key rotation takes effect the next time the playbook runs.
7. **Suspends departing admins** — sets shell to `/sbin/nologin`, locks the password, clears all supplementary groups, and removes `authorized_keys`. The account is preserved (not deleted) to maintain UID-based file ownership in audit logs.
8. **Locks the root password** — forces all privilege escalation through `sudo`.
9. **Deploys a sudoers fragment** — validated with `visudo -cf` before placement. Enables full I/O logging for all sudo sessions. On openSUSE it also sets `Defaults:%wheel !targetpw`: Leap's stock sudoers has `Defaults targetpw` (sudo asks for the *target user's* — root's — password), and with root's password locked by step 8 no superuser could use sudo at all. With `!targetpw` each admin authenticates with their own password, which also keeps sudo attributable to a person. The stock `ALL ALL=(ALL) ALL` rule is left alone: it only lets a user who knows the target's password act as that user (like `su`), and root's password is locked.
10. **Deploys an admin shell profile** — `/etc/profile.d/admin-env.sh` sets a restrictive umask and history settings for all admin logins.

## Security threats addressed

| Threat | Mitigation |
|---|---|
| Stale SSH keys (ex-employees, rotated keys) | `exclusive: true` on `authorized_key` — unlisted keys are removed on every run |
| Shared root account obscuring the audit trail | Named admin accounts + sudo I/O logging attribute every action to a person |
| Direct root login | Root password locked (`!` in `/etc/shadow`); `PermitRootLogin no` enforced by the `ssh` role |
| UID reuse granting access to old files | UIDs are validated unique and never reassigned — suspension preserves the account |
| Sudo config syntax error locking out admins | `visudo -cf` validates the template before placement |
| Privilege escalation without attribution | Every sudo session logged to `/var/log/sudo-io/` with full I/O replay |
| Demoted admin keeps sudo/docker access | Group membership is set exactly (`append: false`) — groups the role no longer grants are removed on the next run |

## Account suspension procedure

When an administrator departs, add a suspension date to their `admin_users` entry and re-run the playbook:

```yaml
admin_users:
  - name: former-admin
    uid: 1003
    suspended: "2026-04-01"    # departure date — triggers suspension logic
    ssh_public_key: "ssh-ed25519 ..."
```

The account is preserved. The UID is never reused. File ownership and audit records remain meaningful.

**Do not delete the account or reassign the UID.** Doing so would transfer ownership of every file the former admin created to whoever next receives that UID — silently granting access to audit logs, home directory contents, and any shared storage paths.

## Variables

All variables are defined in `group_vars/all/quickstart.yml`.

| Variable | Description |
|---|---|
| `admin_users` | List of administrator account definitions. Each entry requires `name`, `uid`, and `ssh_public_key`. Optional: `role`, `comment`, `added`, `suspended`, `email`, `alert_level`. |
| `admin_group` | Name of the Unix group that SSH access is restricted to. Default: `admins`. |
| `docker_projects_group` | Group for Compose project directory access. Default: `docker-projects`. |
| `users_exclusive_authorized_keys` | 🚨 Whether `authorized_keys` installation removes any key not listed in `admin_users`. Default: `true`. Set `false` only if another tool also manages keys on this host — manually-added and stale keys will then persist across runs instead of being revoked. |
| `users_lock_root_password` | 🚨 Whether the root account's password is locked, forcing all privilege escalation through logged `sudo`. Default: `true`. Set `false` only if something outside this playbook depends on direct root password authentication. |
| `users_preserved_groups` | Groups (not granted by this playbook) that any admin may keep if they are already a member, e.g. `[systemd-journal]`. Defined in `group_vars/all/advanced.yml` . Default: `[]`. See [Exact group membership](#exact-group-membership). |
| `users_sudo_session_logging_enabled` | ⚠️ Whether sudo sessions are fully recorded (`log_input`/`log_output`/`iolog_dir`) for replay with `sudoreplay`. Default: `true`. Does not affect sudo access itself — only the I/O transcript. Set `false` to reduce disk usage under `/var/log/sudo-io/` if session replay isn't needed. |

### admin_users entry fields

| Field | Required | Description |
|---|---|---|
| `name` | yes | Unix username |
| `uid` | yes | Fixed UID in the range 1001–1049. Never change after creation. |
| `ssh_public_key` | yes | Full public key string (e.g. `ssh-ed25519 AAAA... user@host`) |
| `role` | no | `superuser` (full sudo + docker access) or `project-admin` (scoped to assigned projects). Default: `superuser`. |
| `comment` | no | GECOS (GE Comprehensive OS) user information field — full name or description |
| `added` | no | ISO date the account was created (`YYYY-MM-DD`). Immutable audit record. |
| `suspended` | no | ISO date the account was suspended. Presence of any truthy value triggers suspension. |
| `email` | no | Alert delivery address. Omit to receive no email alerts. |
| `alert_level` | no | `security` (IDS/malware/FIM alerts) or `all` (security + operational). |
| `preserved_groups` | no | Groups added to this admin outside the playbook that must survive playbook runs (kept if already a member, never granted). |

## User roles

### Superuser (default)

Full access to the host. Members of the OS sudo group (`sudo`/`wheel`), the `docker-projects` group, and the `docker` group. Can run any command via sudo, manage any Docker container directly, and access all project directories.

### Project-admin

Scoped access to assigned Docker Compose projects only. Members of `admin_group` (for SSH login) and per-project groups (`docker-project-<name>`) for each project that lists them in `project_admins` . **Not** in the OS sudo group, **not** in `docker-projects`, and **not** in the `docker` group.

Project-admins can:
- SSH into the server (key + TOTP (time-based one-time password), same as superusers)
- Edit `.env` and config files in their assigned project directories
- Run `sudo systemctl restart docker-project-<name>.service` for their projects
- View service logs via `journalctl -u docker-project-<name>.service`

Project-admins cannot:
- Run arbitrary sudo commands
- Use the `docker` CLI (no socket access)
- Edit compose files (root-owned, read-only to group)
- Access other projects' directories

| | Superuser | Project-admin (production) | Project-admin (dev server) |
|---|---|---|---|
| SSH login | yes | yes | yes |
| Unrestricted sudo | yes | no | no |
| Docker socket | yes | no | **yes** |
| All project directories | yes | assigned only | assigned only |
| Edit compose files | yes | no (root-owned `0644`) | **yes** (group-writable) |
| Edit `.env` / config | yes | assigned projects only | assigned projects only |
| Scoped systemctl sudo | not needed | assigned services only | not needed (has docker group) |
| Run `docker compose` directly | yes | no | **yes** |
| Git pull/push in project dir | yes | yes | yes |

## Exact group membership

The role computes each active admin's complete supplementary group list on every run and applies it with `append: false`:

| Admin | Groups |
|---|---|
| Superuser | `admin_group`, `sudo` (Debian/Ubuntu) or `wheel` (RHEL/SUSE), `docker_projects_group`, `docker` |
| Project-admin | `admin_group`, `docker-project-<name>` for each project listing them in `project_admins` |
| Project-admin on a dev server | as above, plus `docker` |
| Anyone | plus each group in `users_preserved_groups` or their own `preserved_groups` that they already belong to |

Any other supplementary group is removed. That is what makes revocation work: demoting a superuser to project-admin removes `sudo`/`wheel`, `docker` and `docker-projects`, and taking someone out of a project's `project_admins` removes `docker-project-<name>`. With additive membership (`append: true`, the old behaviour) those groups stayed forever, so a "demoted" admin silently kept root-equivalent access.

**Trade-off:** a group you add by hand (`usermod -aG systemd-journal alice`) or that a package adds is also removed on the next run. To keep it, list it in `users_preserved_groups` (every admin) or in that admin's `preserved_groups`:

```yaml
# group_vars/all/advanced.yml
users_preserved_groups: [systemd-journal]

# group_vars/all/quickstart.yml
admin_users:
  - name: alice
    uid: 1001
    preserved_groups: [dialout]
```

A preserved group is only *kept*, never *granted* — add the admin to it once by hand. Groups the playbook grants by role (`admin_group`, `docker_projects_group`, `sudo`, `wheel`, `docker`, `docker-project-*`) are rejected in these lists: preserving them would undo a demotion. Suspended admins are unaffected by all of this — they are removed from every supplementary group.

Group changes apply to new login sessions. An admin who is logged in while being demoted keeps the old groups in that session's processes until they log out, so end their sessions (`loginctl terminate-user <name>`) when revoking access urgently.

## Dev servers

When `unsafe_dev_server=true` is set in the inventory for a host, the project-admin role is relaxed:

- **Docker group membership** is granted to project-admins (root-equivalent access)
- **Compose files** remain group-writable instead of being locked to root
- **A login banner** warns every user that this is a development host

All other hardening (firewall, auditd, IDS, SSH config, sysctl) runs identically. The only difference is that project-admins can build, run, and edit containers for their assigned projects.

**Do not set `unsafe_dev_server=true` on production hosts.** Docker group membership allows any member to run `docker run -v /:/host --privileged` and gain unrestricted root access to the host filesystem. This is intentional on dev servers where the trade-off is acceptable; it is not acceptable in production.

```ini
# inventory/hosts.ini
[unsafe_dev_servers]
dev1.example.com  ansible_port=22  unsafe_dev_server=true

[prod_servers]
prod1.example.com  ansible_port=2222
```

## Bootstrap safety

This role is tagged `bootstrap` and runs second in the sequence:

```
base (1) → users (2) → ssh (3) → firewall (4)
```

Admin accounts must exist before the `ssh` role sets `AllowGroups {{ admin_group }}` — otherwise the Ansible control user would be locked out when sshd reloads.

## Verification

```bash
# --- Superuser checks ---

# Confirm a superuser has the expected groups (admins, docker-projects, sudo/wheel, docker)
id alice

# Confirm unrestricted sudo
sudo -l -U alice              # should show (ALL : ALL) ALL

# --- Project-admin checks ---

# Confirm a project-admin's groups (admins + per-project only, NOT sudo/wheel/docker)
id bob                        # should show: admins docker-project-wordpress

# Confirm scoped sudo only
sudo -l -U bob                # should show only systemctl commands for assigned projects

# Confirm project-admin can restart their service
sudo -u bob sudo systemctl restart docker-project-wordpress.service

# Confirm project-admin CANNOT run arbitrary commands
sudo -u bob sudo whoami       # should be denied

# Confirm project-admin CANNOT access other projects
ls /opt/docker-projects/monitoring/.env    # should be permission denied (as bob)

# Confirm compose file is read-only to project-admins
ls -la /opt/docker-projects/wordpress/docker-compose.yml
# should be: -rw-r--r-- root root

# --- General checks ---

# Confirm a suspended account cannot log in
getent passwd former-admin    # shell should be /sbin/nologin

# Confirm root password is locked
passwd -S root                # should show 'L' (locked)

# Confirm authorized_keys contains only expected keys
cat /home/alice/.ssh/authorized_keys

# Replay a sudo I/O session
sudo sudoreplay -l            # list sessions
sudo sudoreplay <session-id>  # replay
```

## Security measures in detail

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
> Controlled by `users_exclusive_authorized_keys` (default: `true`). 🚨 **Disabling this is dangerous**: stale, manually-added, or former-employee keys will persist across runs instead of being revoked, and a playbook run after someone leaves will no longer be sufficient to cut off their SSH access on its own. A boxed 🚨 DANGER warning prints during every run where this is disabled. The key is still installed for every active admin either way — only the removal of *other* keys is affected.

</details>

<details id="account-suspension-procedure">
<summary><strong>Account suspension procedure</strong></summary>

> **Revokes shell, password, SSH keys, and all group memberships in one playbook run when an admin departs.**
>
> Access revocation is only complete if it happens on every system simultaneously and covers every access path. The `users` role handles suspension by: locking the password, replacing the shell with `/sbin/nologin`, removing `authorized_keys`, and removing the account from all supplementary groups (including `admin`, `docker`, `sudo`). The account itself is preserved (not deleted) so that UID-based file ownership and audit records remain meaningful.
>
> This measure has no global toggle. It is already opt-in per admin — nothing happens to anyone unless their own `admin_users` entry sets `suspended: true`. A global switch to disable it would either silently no-op an explicit `suspended: true` an operator has already set (the operator would believe a departed admin is locked out when they are not — precisely the kind of footgun this procedure exists to prevent), or require a second loud safeguard that adds complexity without giving the operator anything beyond what leaving `suspended` unset already provides.

</details>

<details id="root-password-locked">
<summary><strong>Root password locked</strong></summary>

> **Disables direct root login with a password, requiring all privilege escalation to go through sudo.**
>
> A locked root password (`!` in `/etc/shadow`) means no password — not even a blank one — will authenticate as root via console, PAM, or any other mechanism that checks the password hash. All elevated operations must go through `sudo`, which logs the requesting user's name, the command run, and the timestamp. This creates an attributable audit trail even for root-level operations.
>
> Controlled by `users_lock_root_password` (default: `true`). 🚨 **Disabling this is dangerous**: whatever root password was set outside this playbook (image default, blank, or reused across hosts) remains valid for direct authentication — a path that completely bypasses sudo's command logging and I/O session capture, with no attribution to a named admin. A boxed 🚨 DANGER warning prints during every run where this is disabled.

</details>

<details id="sudo-io-session-logging">
<summary><strong>sudo I/O session logging</strong></summary>

> **Records the full input and output of every sudo command to a tamper-evident log for post-incident review.**
>
> `sudo` logs the command run, but not what it outputs or what was typed interactively. `log_input` and `log_output` in sudoers capture everything — including what a malicious insider typed in a privileged editor or shell. Logs go to `/var/log/sudo-io/<username>/` in a format that `sudoreplay` can replay as a terminal session. Combined with remote syslog forwarding, these logs survive even if the local host is compromised.
>
> Controlled by `users_sudo_session_logging_enabled` (default: `true`). This only affects the `log_input`/`log_output`/`iolog_dir` directives in the sudoers fragment — the sudo grants themselves (`ALL=(ALL:ALL) ALL` for superusers, the scoped `systemctl` rules for project-admins) are never conditional on it, so disabling logging can never accidentally lock an admin out of sudo. ⚠️ **Disabling it does reduce auditability**: command names are still logged, but there is no session transcript for `sudoreplay` to replay. A ⚠️ WARNING prints during every run where this is disabled.
>
> [Read more 🡽](https://www.sudo.ws/)

</details>

<details id="project-admin-least-privilege-access">
<summary><strong>Project-admin least-privilege access</strong></summary>

> **Non-superuser administrators can manage only their assigned Docker projects — they cannot run arbitrary commands, access the Docker socket, or touch other projects.**
>
> Not every person who needs to restart a service or update an environment variable should have full root access to the host. The `project-admin` role in `admin_users` provides a middle ground: each project-admin is assigned to specific `docker_projects[]` entries via the `project_admins` field and receives only the access needed for those projects.
>
> On **production hosts**, project-admins get:
>
> - SSH login (key + TOTP, same as superusers)
> - Membership in per-project Unix groups (`docker-project-<name>`) — not the blanket `docker-projects` group
> - Scoped sudo limited to `systemctl start/stop/restart/status` for their assigned project services
> - Write access to `.env` and config files in their project directories
> - Read-only access to `docker-compose.yml` (root-owned `0644` — editable only via git by superusers)
> - Per-project email alerts for service failures, CVE findings, and auto-update rollbacks
>
> Project-admins are **not** in the OS sudo group, **not** in the `docker-projects` group, and **not** in the `docker` group. They cannot run `docker` commands directly, access other projects' directories, or escalate to root. All scoped sudo commands are I/O-logged with the same auditability as superuser sessions.
>
> The full comparison table and verification commands appear earlier in this README.

</details>

<details id="dev-server-relaxed-access">
<summary><strong>Dev server relaxed access (unsafe_dev_server)</strong></summary>

> **On hosts flagged as development servers, project-admins gain Docker group membership and writable compose files so they can build and test containerized applications.**
>
> Setting `unsafe_dev_server=true` in the inventory for a host relaxes two production safeguards: project-admins are added to the `docker` group (allowing direct `docker compose` and `docker build` commands without sudo), and compose files remain group-writable instead of being locked to root. All other hardening (firewall, auditd, SSH configuration, IDS, sysctl) runs identically.
>
> This is an intentional and documented trade-off. Docker group membership is root-equivalent: any member can run `docker run -v /:/host --privileged` and gain unrestricted access to the host filesystem. The playbook makes this visible at three levels:
>
> - A boxed **WARNING** in Ansible output during every playbook run
> - A yellow **DEVELOPMENT SERVER** banner displayed on every SSH login
> - The variable name itself — `unsafe_dev_server` — which forces the operator to acknowledge the risk when setting it
>
> Do not set `unsafe_dev_server=true` on production hosts. Do not store production secrets or data on dev servers.

</details>
