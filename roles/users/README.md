# Role: users

Manages the full lifecycle of administrator accounts: creation, SSH key deployment, sudo configuration, and suspension. Runs second in the role sequence so all admin accounts exist before the `ssh` role restricts access to them.

## What it does

1. **Creates groups** — `admin_group`, `docker_projects_group`, and per-project groups (`docker-project-<name>`) for projects that declare `project_admins` .
2. **Validates** — asserts UIDs are present and unique, role values are valid, and `project_admins` entries reference real `admin_users` names.
3. **Creates superuser accounts** — fixed UID, `/bin/bash` shell, and membership in `admin_group`, `docker_projects_group`, and the OS sudo group. Superusers get full sudo and docker group membership (added by the docker role).
4. **Creates project-admin accounts** — fixed UID, `/bin/bash` shell, and membership in `admin_group` (for SSH access) plus per-project groups for each project that lists them. Project-admins do **not** get the docker-projects group, the OS sudo group, or docker group membership.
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
| `admin_users` | List of administrator account definitions. Each entry requires `name`, `uid`, and `ssh_public_key`. Optional: `role`, `comment`, `added`, `suspended`, `email`, `alert_level`. |
| `admin_group` | Name of the Unix group that SSH access is restricted to. Default: `admins`. |
| `docker_projects_group` | Group for Compose project directory access. Default: `docker-projects`. |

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

## User roles

### Superuser (default)

Full access to the host. Members of the OS sudo group (`sudo`/`wheel`), the `docker-projects` group, and the `docker` group (added by the docker role). Can run any command via sudo, manage any Docker container directly, and access all project directories.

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

# Confirm a superuser has the expected groups (admins, docker-projects, sudo/wheel)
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
