# Role: users

Manages the full lifecycle of administrator accounts: creation, SSH key deployment, sudo configuration, and suspension. Runs second in the role sequence so all admin accounts exist before the `ssh` role restricts access to them.

## What it does

1. **Creates groups** — `admin_group` and `docker_projects_group` (both created here so they exist during bootstrap, before Docker is installed).
2. **Validates UIDs** — asserts that every `admin_users` entry has a `uid`, and that no two entries share the same UID. Fails fast before creating anything.
3. **Creates active accounts** — fixed UID, `/bin/bash` shell, and membership in `admin_group`, `docker_projects_group`, and the OS sudo group (`sudo` on Debian/Ubuntu, `wheel` on RHEL/SUSE).
4. **Installs SSH keys** — using `exclusive: true`, which removes any key not listed in the playbook. Key rotation takes effect the next time the playbook runs.
5. **Suspends departing admins** — sets shell to `/sbin/nologin`, locks the password, clears all supplementary groups, and removes `authorized_keys`. The account is preserved (not deleted) to maintain UID-based file ownership in audit logs.
6. **Locks the root password** — forces all privilege escalation through `sudo`.
7. **Deploys a sudoers fragment** — validated with `visudo -cf` before placement. Enables full I/O logging for all sudo sessions.
8. **Deploys an admin shell profile** — `/etc/profile.d/admin-env.sh` sets a restrictive umask and history settings for all admin logins.

## Security threats addressed

| Threat | Mitigation |
|---|---|
| Stale SSH keys (ex-employees, rotated keys) | `exclusive: true` on `authorized_key` — unlisted keys are removed on every run |
| Shared root account obscuring the audit trail | Named admin accounts + sudo I/O logging attribute every action to a person |
| Direct root login | Root password locked (`!` in `/etc/shadow`); `PermitRootLogin no` enforced by the `ssh` role |
| UID reuse granting access to old files | UIDs are validated unique and never reassigned — suspension preserves the account |
| Sudo config syntax error locking out admins | `visudo -cf` validates the template before placement |
| Privilege escalation without attribution | Every sudo session logged to `/var/log/sudo-io/` with full I/O replay |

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
| `admin_users` | List of administrator account definitions. Each entry requires `name`, `uid`, and `ssh_public_key`. Optional: `comment`, `added`, `suspended`, `email`, `alert_level`. |
| `admin_group` | Name of the Unix group that SSH access is restricted to. Default: `admins`. |
| `docker_projects_group` | Group for Compose project directory access. Default: `docker-projects`. |

### admin_users entry fields

| Field | Required | Description |
|---|---|---|
| `name` | yes | Unix username |
| `uid` | yes | Fixed UID in the range 1001–1049. Never change after creation. |
| `ssh_public_key` | yes | Full public key string (e.g. `ssh-ed25519 AAAA... user@host`) |
| `comment` | no | GECOS field — full name or description |
| `added` | no | ISO date the account was created (`YYYY-MM-DD`). Immutable audit record. |
| `suspended` | no | ISO date the account was suspended. Presence of any truthy value triggers suspension. |
| `email` | no | Alert delivery address. Omit to receive no email alerts. |
| `alert_level` | no | `security` (IDS/malware/FIM alerts) or `all` (security + operational). |

## Bootstrap safety

This role is tagged `bootstrap` and runs second in the sequence:

```
base (1) → users (2) → ssh (3) → firewall (4)
```

Admin accounts must exist before the `ssh` role sets `AllowGroups {{ admin_group }}` — otherwise the Ansible control user would be locked out when sshd reloads.

## Verification

```bash
# Confirm an active account has the expected groups
id alice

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
