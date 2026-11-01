# Settings: structure, names and example profiles

**Status:** decided (2026-10-30, [Decisions](#decisions)); steps 1 and 2 of the [order of work](#order-of-work) built (2026-10-31): every default is in its role or in `roles/common/defaults/main/<subject>.yml`, and the three interim files are gone. Step 3 built the same day: the profiles are in `inventories/profiles/` (not `examples/`, too close to `inventories/example/`), checked by `ci/check-profiles.py`, which checks their setting names and types rather than running the playbook; `firewall_ssh_public_enabled` was added for their VPN-only SSH.

How a deployment's settings are organised, named and shared, with three goals:
- a new admin can find every setting for one subject in one place;
- an experienced admin recognises the names of the tools underneath;
- updating the playbook never conflicts with a deployment's own choices.

## The problems today

Some 300 settings sit in three files, sorted by how likely they are to change rather than by subject:

| File | Settings | Lines |
|---|---|---|
| `group_vars/all/quickstart.yml` | 16 | 228 |
| `group_vars/all/features.yml` | 37 | 785 |
| `group_vars/all/advanced.yml` | 247 | 1475 |

1. **One subject, four places.** The WAF's switch (`bunkerweb_enabled`) is in `features.yml`. Its tuning (`bunkerweb_settings`, `bunkerweb_database`, the UI) is in `advanced.yml`. Its secrets are in the vault, and its sites are in `projects[].waf`, back in `features.yml`. Every feature with tuning is split the same way.
2. **The deployment edits the playbook's own files.** Setting anything means editing a tracked file of 785 or 1475 lines. After that, every `git pull` of a newer playbook can conflict with the deployment's edits, and nothing shows which values it actually changed. The first-run prompts already avoid this by writing their answers to the gitignored `z_saved.yml`; nothing else does.
3. **Names follow no rule** (details under [Naming rules](#d-naming-rules)):
   - five shapes of schedule;
   - on/off switches that read backwards (`ssh_disable_password_authentication: false` means passwords are allowed);
   - three prefixes for one role (`ufw_*`, `firewall_*`, and `egress_filtering_enabled` with none);
   - `_pct` next to `_percent`.
4. **Names an experienced admin must translate.** sshd calls it `PasswordAuthentication`, fail2ban `bantime`, auditd `max_log_file`. Here they become `ssh_disable_password_authentication`, `fail2ban_bantime: 86400` and `auditd_max_log_file_mb`.
5. **One value set in two places.** `ssh_port` (`quickstart.yml`) must equal `ansible_port` (inventory). `server_hostname` is usually the inventory name too.

## A. Defaults in the roles, the deployment's choices in its own directory

**Each setting's default lives beside the code that reads it.** The 210 settings read by a single role go in that role's `defaults/main.yml`, with the comments that explain them, unchanged in substance. The 87 read by several roles, or by the playbook's pre_tasks, go in a shared role, `common`, one file per subject (`roles/common/defaults/main/identity.yml`, `alerting.yml`, `projects.yml`, …). Examples: the host's identity, the administrators, alerting, `container_platform` (read by 15 roles), `projects` (14) and `backup_excludes` (`backup` and `projects`). Every role lists `common` as a dependency in its `meta/main.yml`. Role defaults have the lowest precedence in Ansible, so anything a deployment sets wins.

Why the shared role: a role's defaults are visible only when that role is in the play. A setting read by two roles would otherwise be undefined in a test, or a `--tags` run, that runs only one of them. Tested 2026-10-30: a dependency role's defaults are visible in the pre_tasks and in other roles, the inventory's `group_vars` win over them, and a vault-encrypted `secrets.yml` among the inventory's `group_vars` loads by itself. Decided with D1: each role's own `defaults/` for its own settings, and `common` only for shared ones.

The rule in CLAUDE.md ("roles … do not define defaults that users are expected to change") is reversed: the defaults live in the roles, and a deployment changes them in its own directory.

One exception, by subject: every version pin and update policy is in `roles/common/defaults/main/updates.yml`, even a pin only one role reads (Helm's, for the WAF on Kubernetes). Reviewing which versions a host runs, and bumping them, then reads one file.

**A deployment becomes one directory**, which Ansible already reads as a unit: the inventory file, with `group_vars/` and `host_vars/` beside it.

```
inventories/
  example/                  # in this repository: copy it to start
    hosts.yml
    group_vars/all/
      settings.yml          # only what this deployment changes
      secrets.yml           # ansible-vault encrypted
  production/               # yours, gitignored here; or its own private repository
```

Run it with `ansible-playbook playbook.yml -i inventories/production`. The deployment's files hold only its own choices, typically a few dozen lines. A `git pull` of the playbook then never touches them, and the file itself is the record of what this deployment changed from the defaults. Several deployments (home and work, staging and production) are several directories. The first-run prompts write their answers to `prompted.yml` beside it, a generated file that replaces `z_saved.yml`. `settings.yml` loads after it (Ansible loads a directory's files alphabetically), so a value the admin later writes there wins openly over an earlier answer.

**Finding a setting** then means the role's `defaults/main.yml` (or, for a shared setting, its subject's file in `roles/common/defaults/main/`), which lists every setting with its default and the reason for it, and the role's README. Searching for the setting's name across the repository finds it too. A short generated index (`docs/settings.md`: name, default, role, one line) can be checked in CI the way the doc links are.

**Trade-off:** it's no longer one long file to read top to bottom. That file rarely got read whole anyway, and the role READMEs already explain each subject.

## B. Tool-native maps where the tool has its own configuration language

`bunkerweb_settings` already works this way. It is a map in BunkerWeb's own names and values. The playbook's defaults sit under it, and the keys the playbook must own are refused with the reason. The same pattern fits each tool that reads a key/value configuration:

| Map | The tool's own keys, e.g. | Today |
|---|---|---|
| `sshd_config` | `PasswordAuthentication: "no"`, `MaxAuthTries: 3` | about 10 `ssh_*` switches |
| `sysctl` | `net.ipv4.conf.all.rp_filter: 1` | `sysctl_hardening` (all or nothing) |
| `fail2ban_jail` | `bantime: 1d`, `findtime: 10m`, `maxretry: 5` | `fail2ban_bantime: 86400`, … |
| `auditd_conf` | `max_log_file: 50`, `num_logs: 10`, `disk_full_action: SUSPEND` | `auditd_max_log_file_mb`, … |
| `postfix_main_cf` | `maximal_queue_lifetime: 7d` | `mail_relay_max_queue_lifetime` |
| `restic_forget` | `keep-last: 7`, `keep-daily: 7`, `keep-weekly: 4` | `backup_keep_last`, … |
| `bunkerweb_settings` | (already) | |

**How a map merges:** the role holds the complete default map (`sshd_config_defaults`, with a comment per key). The deployment's `sshd_config` holds only its changes, and the role combines the two. So one changed key never means copying the whole map.

**The security floor stays enforced.** A key the playbook manages itself, or that is never right, is refused with the reason, as `bunkerweb_settings` refuses `SERVER_NAME`. Examples: `AuthenticationMethods` (TOTP depends on it), `Port` (the inventory's `ansible_port`), `ListenAddress`, `PermitEmptyPasswords yes`. A key that weakens a default the deployment may legitimately weaken (as the old switches allowed: `PasswordAuthentication`, `PermitRootLogin`, the cipher lists) is accepted, with a warning on every run naming what it costs.

**Where maps don't fit.** Settings for what the playbook itself builds (alerts, projects, the firewall's rules, backups' sources) have no tool syntax to follow. They stay flat `<subject>_<setting>` names. Nesting them (`backup: {enabled: true, …}`) costs more than it gives, for three reasons:
- Ansible replaces a dict rather than merging it, so a `host_vars` file that sets `backup.enabled` would wipe out every other key the group set;
- `-e backup_enabled=false` stops working;
- every reference gets longer.

Lists stay lists where items are naturally records: `admin_users`, `projects`, the firewall's port lists, webhook targets.

**Trade-off:** a typo in a tool key (`PasswordAuthenticaton`) isn't caught by Ansible. Each map is validated against the tool's own list of keys, where the tool can provide one (`sshd -T`, `sysctl -a`, BunkerWeb's settings list). Elsewhere a list of known keys is kept.

## C. The inventory or the group variables

**The inventory says which hosts exist, how to reach them, and what differs between them.** Group variables say what policy they share.

| Belongs in the inventory (`hosts.yml`) | Belongs in `group_vars` |
|---|---|
| `ansible_host`, `ansible_port` (the SSH port; `ssh_port` disappears) | administrators, alert recipients, the mail relay |
| the host's name (`server_hostname`, defaulting to the inventory name) | features and their tuning |
| the groups: `[monitoring_server]`, `[kube_control_plane]`, groups of your own | projects (by group: each group runs its own) |
| `container_platform`, where hosts differ | the firewall's policy |
| `wireguard_ip`, `unsafe_dev_server` | |

**`hosts.ini` becomes `hosts.yml`.** YAML is the language every other file uses, and it holds host variables without hundred-character lines. `change-ssh-port.yml` takes the new port as `-e new_ssh_port=2222` and says which `ansible_port` to write afterwards, as it already does.

## D. Naming rules

1. **Tool settings use the tool's own names**, in its map (B). Settings with no tool behind them are `<subject>_<setting>`, where the subject is the role, or the feature for a role with several (`fail2ban_*` and `suricata_*` in the `ids` role).
2. **Every on/off switch is `<thing>_enabled` and reads positively**, so `false` always means off:

   | Today | Proposed |
   |---|---|
   | `ssh_disable_password_authentication: true` | `PasswordAuthentication: "no"` in `sshd_config` |
   | `docker_disable_icc: true` | `docker_icc_enabled: false` |
   | `sysctl_hardening: true` | `sysctl_hardening_enabled: true` |
   | `crowdsec_enroll`, `tailscale_ssh`, `gui_x11_forwarding` | `…_enabled` |

   Switches whose meaning isn't clear from the name get clearer ones: `gui_rdp_public_password_only` and `monitoring_server_purge_data`, among others.

   A switch that is a tool's own flag keeps the flag's name (rule 1): Tailscale's `tailscale_ssh`, `tailscale_accept_routes`, `tailscale_accept_dns` and `tailscale_advertise_exit_node` are `tailscale set --ssh`, `--accept-routes`, and so on, each with that flag beside it.
3. **Every fixed time is one `<thing>_schedule`**, in systemd's calendar format, as `backup_schedule` already is. That replaces the split `_dow`/`_dom`/`_hour`/`_minute` fields (17 variables become 6). A repeat that isn't tied to a time of day is `<thing>_interval_minutes`.
4. **Every amount carries its unit:** `_seconds`, `_minutes`, `_days`, `_mb`, `_percent` (never `_pct`). The exception is a tool's own key in its map, which takes the tool's own units (`bantime: 1d`).
5. **One role, one prefix.** The firewall's `ufw_*` and `firewall_*` settings, and `egress_filtering_enabled`, become `firewall_*`, with "allowlist" in place of "whitelist". The relay's `alert_smtp_*` and `from_email` become `mail_relay_*`. Role switches are named after their roles (`security_scanning_enabled`, not `scanning_enabled`).
6. **One word per idea:**
   - "which alerts" is `<tool>_alert_min_severity`, in the tool's own scale, replacing four different words;
   - checksums are `<tool>_sha256_<arch>`;
   - a server's address for the firewall is `_address`, and the name its certificate carries is `_tls_name` (`bunkerweb_database_host` today).
7. **No derived values in the deployment's files.** `docker_rootful` and `host_projects` move to role `vars/`.

## E. Example profiles

`inventories/examples/` would hold complete deployments, each with a README. The README says whom the profile is for, what it protects against, what it costs to run, and what it leaves out. Each is a starting point to copy. CI checks that each one passes the playbook's validation, so they stay true as the playbook changes.

| | Low maintenance | Typical small business | High assurance |
|---|---|---|---|
| **For** | a personal site or a club; one admin, a few minutes a month | a company's web services; a few admins, a weekly look | a likely target of skilled, patient attackers (journalists, NGOs, critical suppliers) |
| **Updates** | automatic, with automatic reboots at night | automatic, with reboots at night | automatic security updates; reboots and image updates in planned windows, reviewed (`update_enabled: false`) |
| **Admin access** | SSH key + TOTP on a public port | SSH key + TOTP, over Tailscale | hardware keys only (`sk-ssh-ed25519`), over WireGuard only, no public SSH port |
| **Detection** | fail2ban, CrowdSec, weekly digests | + Suricata, AIDE daily, remote syslog, monitoring | + Falco, Wazuh, auditd rules immutable, logs to an append-only remote collector |
| **Network** | defaults | egress filtering for projects | egress filtering for the host too; the WAF at paranoia level 2 |
| **Backups** | nightly, off-site | nightly, off-site, a restore test each month | off-site and append-only, with credentials the host cannot use to delete |
| **Cost** | lowest | moderate | high: alerts to read, changes to review |

Each README is honest about limits. No host configuration stops an attacker with unknown vulnerabilities, a compromised hosting provider, or a poisoned upstream package. The high-assurance profile raises the cost of an attack, shortens the time to detect one, and makes recovery possible. Its README says what else that threat model needs: hosting the admin trusts, hardened workstations, and an incident plan. A **development** profile (`unsafe_dev_server`, writable Compose files) could join them, marked as never for production.

## Order of work

Ansible ranks the playbook's own `group_vars/all` above an inventory's `group_vars`. So while `group_vars/all/*.yml` exist, they would override a deployment's settings, and the defaults must move first:
1. **The structure, names unchanged:**
   - the three files move into `roles/common/defaults/main/` for now, and every role depends on `common`;
   - the deployment directory (`inventories/example/`), with `hosts.yml`, the prompts writing `prompted.yml`, the vault as its `secrets.yml`, and `ssh_port` derived from `ansible_port`;
   - every scenario, CI job and link updated, and the tests run.
2. **Subject by subject:**
   - each role's own settings move into its `defaults/main.yml`, the shared ones into one file per subject in `common`, renames are applied, and maps are introduced where the subject has a tool configuration;
   - then its tests, README and doc markers.
3. **The example profiles,** with their CI check.
4. **The CHANGELOG** for each step. Nothing is deployed yet, so no old names are carried over.

This is the largest change since the projects role: some 300 settings across 26 roles, every scenario, three CI systems and every README.

## Decisions

Decided 2026-10-30:

- **D1. Yes:** defaults move into role `defaults/`, and the deployment becomes its own inventory directory (A), replacing the three files. The rule in CLAUDE.md is reversed.
- **D2. All six maps** in the table, alongside `bunkerweb_settings`. A short inline comment goes beside any key or variable whose name doesn't say clearly what it does.
- **D3. Flat** `<subject>_<setting>` names for settings the playbook itself defines.
- **D4. Yes:** `hosts.yml` replaces `hosts.ini`, and `ssh_port` is derived from `ansible_port`.
- **D5. The naming rules** (D), as written.
- **D6. One example each:** low maintenance, small business and high assurance. No development profile.
