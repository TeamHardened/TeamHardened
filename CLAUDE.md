# CLAUDE.md

This file provides guidance to Claude Code (claude.ai/code) when working with code in this repository.

## Project Purpose

TeamHardened is an open source Ansible playbook to provision a Linux host server for containers: Compose projects run rootless (Podman by default, or one rootless Docker daemon per project), Kubernetes nodes, or a hardened root Docker daemon for containers managed by hand (`container_platform: docker_root`). Goals in priority order:

1. **Security hardening** — defense-in-depth using well-understood Linux primitives
2. **Ease of maintenance** — clear variable names, sensible defaults, minimal manual steps after first run
3. **Education** — every security measure must include inline comments or task descriptions explaining *why* it exists and *what threat* it mitigates, targeting inexperienced Linux admins

This playbook is designed to be general-purpose and reusable across different server roles and deployments.

## Supported Target Distributions

The playbook is designed to provision any of the following distributions:

| Distribution | Family | MAC | Support EOL |
|---|---|---|---|
| Debian 13 "Trixie" | Debian | AppArmor | 2028 (2030 LTS) |
| Ubuntu Server 26.04 LTS | Debian/Ubuntu | AppArmor | 2031 (2036 Pro) |
| Rocky Linux 10 / AlmaLinux 10 | RHEL | SELinux | 2035 |
| openSUSE Leap 16.1 | SUSE | SELinux | 2028 |

**Release check:** `playbook.yml` pre_tasks ("Verify supported distribution") fail on any release not in this table, with upgrade/rebuild instructions, unless `unsupported_distro_enabled: true` (`settings.yml`) downgrades it to a warning. When adding or dropping a release, update this table, the README table, that check's `_supported_releases` map, the Molecule platforms, and [docs/distributions.md](docs/distributions.md) (tiers, per-family files, the adding and retiring checklists) together.

**Distribution-specific code:** put what differs per family in `roles/<role>/vars/<os_family>.yml` (Debian, RedHat, Suse) whenever a variable can carry it; branch in a task only for steps that exist on one family alone. That keeps each distribution's footprint findable, so its maintainers can own it and it can be retired cleanly (docs/distributions.md).

**MAC strategy:** Roles detect the target OS family and apply SELinux hardening (RHEL/SUSE) or AppArmor hardening (Debian/Ubuntu) accordingly. No role should hardcode a specific MAC system. Use the `ansible_facts.os_family` and `ansible_facts.distribution` facts to branch where behavior differs between families.

**Facts:** Always read gathered facts through `ansible_facts` (`ansible_facts.os_family`, `ansible_facts.distribution_version`, `ansible_facts.default_ipv4`, `ansible_facts.env`, …), never the top-level `ansible_os_family`-style variables, which ansible-core 2.24 stops injecting. `ansible.cfg` sets `inject_facts_as_vars = False` (and every Molecule scenario sets `ANSIBLE_INJECT_FACT_VARS: "False"`), so a stray top-level fact fails as an undefined variable. Connection and magic variables (`ansible_host`, `ansible_port`, `ansible_user`, `ansible_check_mode`, `ansible_play_hosts`, …) are not facts and keep their names.

## Commands

```bash
# One-time toolchain setup (Python 3.12+; exact pins in ci/requirements.txt and requirements.yml)
git submodule update --init                                # the sample projects (samples/<name>; the monitoring server and tests need them), if not cloned with --recurse-submodules
python3 -m venv .venv && . .venv/bin/activate
pip install -r ci/requirements.txt
ansible-galaxy collection install -r requirements.yml     # installs into ./collections

# Activate the toolchain in each new shell before any command below
. .venv/bin/activate

# First run (fresh server on port 22), as the provider's account; without the
# deployment directory the first play asks for the server and creates it
# (hosts.yml, settings.yml); without secrets.yml the prompts create it (add
# --ask-vault-pass once it exists)
ansible-playbook playbook.yml -i inventories/production -u root -k

# Full provisioning run, as your own admin account (after it enrolled TOTP and set
# a sudo password: open one TOTP-authenticated connection per host first, which
# Ansible reuses; --close afterwards)
scripts/ansible-connect.py -i inventories/production
ansible-playbook playbook.yml -i inventories/production --ask-vault-pass

# Create the hosts that have launch_platform (hosts.yml) on Linode, Hetzner, Proxmox
# or vSphere, from the newest golden image Packer recorded in the deployment
# (pip install -r ci/requirements-launch.txt first; press Enter at BECOME password)
ansible-playbook launch.yml -i inventories/production --ask-vault-pass

# Change SSH port on an already-provisioned host (then update ansible_port in hosts.ini)
ansible-playbook change-ssh-port.yml -i inventories/production -e new_ssh_port=2222 --ask-vault-pass

# Install security fixes on every host now, restart what used the old code
# (optionally -e '{"emergency_packages": ["openssh-server"]}'; --check only reports)
ansible-playbook emergency-patch.yml -i inventories/production --ask-vault-pass

# Run a single role
ansible-playbook playbook.yml -i inventories/production --tags <role_name> --ask-vault-pass

# Dry run (check mode)
ansible-playbook playbook.yml -i inventories/production --check --diff --ask-vault-pass

# Tests that need a real kernel (Molecule's containers cannot load audit rules),
# against throwaway VMs, one per distribution (tests/kernel/README.md)
ansible-playbook tests/kernel/audit-rules.yml -i <inventory of test VMs>

# Lint
ansible-lint playbook.yml

# Encrypt a secret with Vault
ansible-vault encrypt_string 'secret_value' --name 'var_name'

# Edit the vault secrets file
ansible-vault edit inventories/production/group_vars/all/secrets.yml
```

## Architecture

### Role Execution Order

Roles run in sequence; order matters for dependencies and lockout safety:

```
base → dns → users → ssh → firewall      ← tagged "bootstrap" (safe first run)
     → <remote access> → auditd → logging → docker (root daemon, where needed)
     → monitoring_exporter → monitoring_server → projects → <detection, optional roles>
```

The bootstrap tag covers only the first 5 roles to avoid locking yourself out before SSH and firewall are configured (dns before firewall: with egress filtering the firewall lets DNS reach only the chosen provider). The playbook's `pre_tasks` (validation, placeholder prompts, and derived facts such as `alert_email`) are tagged `always` so they run on every `--tags` invocation; never pass `--skip-tags always`.

### Directory Layout

```
TeamHardened/
├── playbook.yml          # top-level play, defines role order
├── launch.yml            # creates servers from the golden images (launch role), before playbook.yml
├── ansible.cfg           # inventory path, remote user, SSH key, pipelining
├── requirements.yml      # Ansible collections, pinned to commits of their own repositories (community.general, ansible.posix; community.docker for molecule)
├── ci/requirements.txt   # control-node toolchain, exact pins (ansible-core, ansible-lint, molecule)
├── ci/requirements-launch.txt # the platforms' Python libraries, for launch.yml only
├── inventories/
│   ├── example/          # a deployment to copy: hosts.yml, group_vars/all/settings.yml
│   └── <name>/           # each deployment (gitignored here; its own private repository)
│       ├── hosts.yml     # hosts, how to reach them (ansible_port is the SSH port), per-host values
│       └── group_vars/all/
│           ├── settings.yml   # only what this deployment changes from the defaults
│           ├── prompted.yml   # the first-run prompts' answers (generated)
│           └── secrets.yml    # ansible-vault encrypted secrets (never plaintext)
├── samples/<name>/       # sample projects: git submodules, each its own repository, pinned at a v* tag (samples/README.md)
├── vault/
│   └── secrets.yml.example    # every secret the playbook can use, with placeholders
└── roles/
    ├── common/           # no tasks: defaults shared by several roles (defaults/main/<subject>.yml)
    └── <role>/
        ├── defaults/main.yml  # this role's own settings, with why each default is what it is
        ├── meta/main.yml # depends on common
        ├── tasks/main.yml
        ├── templates/    # Jinja2 (.j2) config files
        └── handlers/main.yml
```

### Key Design Decisions

**Variable organization:** Every setting has its default in a role, beside the code that reads it: a role's own settings in its `defaults/main.yml`, settings read by several roles (or the playbook's pre_tasks) in the `common` role (`roles/common/defaults/main/`, one file per subject), which every role depends on (`meta/main.yml`). A deployment is an inventory directory (`inventories/<name>/`) whose `group_vars/all/settings.yml` holds only what it changes; Ansible ranks it above every role default. Interactive first-run answers are saved beside it in `prompted.yml`, which `settings.yml` overrides. The repository itself has no `group_vars/`: Ansible would rank it above the deployment's. See [docs/design/settings-plan.md](docs/design/settings-plan.md).

**Template comments:** Jinja2 templates that generate security-sensitive config files (sshd_config, auditd rules, sysctl.conf , etc.) must include comments explaining each non-obvious setting and what attack it prevents.

**Task naming:** Task `name` fields should be clear, concise plain English descriptions of what is being done (e.g., `"Disable core dumps"`). Use inline comments in the task body to explain why and how.

**Bootstrap safety:** The first 5 roles (base, dns, users, ssh, firewall) are tagged `bootstrap` and are safe to run on a fresh server with default SSH on port 22. The full playbook run (`-u root -k`, which creates the vault on a first run) is the recommended first-run path — the bootstrap tag remains for targeted re-runs of just those roles.

**User roles:** `admin_users[]` entries have an optional `role` field: `superuser` (default, full sudo, which needs the password they set at first login) or `project-admin` (scoped sudo for assigned projects only: full control of each assigned project's own engine, `sudo -u ct-<project> podman|docker`, never the root-equivalent docker group). The `project_admins` field on `projects[]` entries assigns project-admins to specific projects. On production hosts, compose files are root-owned, read-only and immutable (`chattr +i`, so a project-admin cannot delete and replace them either): only git changes them. On dev hosts (`unsafe_dev_server=true` in inventory), project-admins get writable compose files — an intentional security relaxation that is flagged by Ansible warnings and a login banner.

**Samples:** only some samples are embedded here: WordPress (a popular web service), those integral to securing and managing servers (honeypot, backups, monitoring, logs, Wazuh, secrets, alert chat), and those the playbook's tests use (TimescaleDB). Others (Node-RED, ChirpStack) stay in their own repositories only, listed by URL in samples/README.md, with no submodule or `samples_pinned` entry. Each embedded `samples/<name>` is a git submodule, a repository of its own (codefloe.com/TeamHardened/<name>) that stands alone without this playbook, pinned to an annotated `v*` tag. Change a sample in its own repository (commit, CHANGELOG entry, tag, push), then move the pin here (`git -C samples/<name> checkout <tag>`, `git add samples/<name>`) and set the same tag in `samples_pinned` (`roles/common/vars/main.yml`); `ci/check-samples.py` refuses an untagged pin or a mismatch. Hosts never get a sample from the playbook: a `projects` entry names its repository's URL (`repo: https://codefloe.com/TeamHardened/<name>.git`, no `branch` follows its default branch, a tag holds a release), and the host clones it like any project, so a fork replaces it by URL alone. Nothing may key on a sample's name or path: detect what a project needs from its files (the WordPress installer from its Compose mount). Molecule scenarios serve the pinned commit offline (`molecule/first_site/sample-repos.yml`).

**Secrets:** Only vault-encrypted values go in a deployment's `group_vars/all/secrets.yml` (the first run creates it). Reference them as `{{ vault_<name> }}`. A `vault/secrets.yml.example` with placeholder values must be kept in sync.

**Idempotency:** Every task must be idempotent. Prefer Ansible modules over `shell`/`command`; use `shell` only when no module exists, and add `changed_when` conditions.

### Role Responsibilities

Roles should be narrow in scope. Each role owns one concern:

- `base` — timezone, essential packages, remove insecure packages, disable unused services, sysctl hardening
- `users` — admin accounts (superuser and project-admin roles), SSH public keys, sudo configuration (unrestricted for superusers, scoped per-project for project-admins), shell environment, per-project group management, project-admin notification infrastructure
- `ssh` — sshd_config hardening, mandatory TOTP/2FA
- `dns` — systemd-resolved with DNS over TLS to `dns_provider` (Quad9 by default), checked after the change and undone if no lookup works
- `firewall` — UFW rules (deny by default, allow only SSH initially)
- `docker` — Docker CE from a verified repository, the hardened root daemon (daemon.json , UFW owns DOCKER-USER) where one is needed: Kubernetes nodes and `container_platform: docker_root` (`docker_rootful`)
- `projects` — every Compose host's projects, rootless, on `container_platform: podman` (default) or `docker` (one rootless dockerd per account): one unprivileged account and UID range per project, a pull-only account for images, ID-checked image hand-over, per-account egress and the low-port redirect in UFW's before.rules
- `auditd` — syscall audit rules
- `launch` — run by `launch.yml`, not `playbook.yml`: creates the hosts with `launch_platform` on Linode, Hetzner, Proxmox or vSphere from the newest golden image in the deployment's `.packer-manifest.json`, after one confirmation; records each address in `host_vars/<host>/launched.yml`; never changes or deletes an existing server
- `mail_relay` — Postfix send-only "null client" (no listener, no local delivery), disk-queued alert delivery over verified TLS
- `exit_vpn` — on a WireGuard or strongSwan exit node, the clients' internet traffic and DNS out through Mullvad, from a network namespace of its own, failing closed while the tunnel is down; for Tailscale devices, a second, unprivileged Tailscale exit node inside that namespace; the host's own traffic stays direct
- Additional hardening roles as needed (fail2ban, unattended-upgrades, mac, etc.)

### Email Alerting

Every alert takes one path: a script pipes its report to `host-alert --tag <program> --severity <level> --subject "<text>"` (base role, `roles/base/templates/host-alert.j2`), never to `sendmail` or `mail(1)` and never with its own `logger -p local3`; `ci/check-alert-path.py` enforces this. host-alert records the alert in syslog (facility `local3`, accepted only from root and the UIDs in `/etc/syslog-ng/host-alert-trusted-uids`), saves the full report root-only, and the logging role's `host-alert-mail` service emails a summary through the `mail_relay` role (Postfix) — or the remote collector does, with `alert_email_source: collector`. Emails carry a summary and where to read the report, never the report itself. Only conditions that can stop that path (a full disk, a failed syslog-ng) use `host-alert --direct`. Recipients are `--to security` (the default), or project admins' addresses. Tests use `HOST_ALERT_DRY_RUN=1`. How it fits together is explained in [roles/mail_relay/README.md](roles/mail_relay/README.md#how-alerts-leave-the-host) (the whole path), [roles/logging/README.md](roles/logging/README.md#turning-alerts-into-email) and [roles/base/README.md](roles/base/README.md#one-way-to-raise-an-alert).

## Secrets Management

Secrets are encrypted with `ansible-vault`. The vault password should be stored in a password manager, not on disk unencrypted. 

## Documentation Standard

This playbook targets users who may not have deep Linux experience. Follow these documentation rules:

- Every role must have a `README.md` explaining what it does, what security threats it addresses, and what the configurable variables mean
- Non-obvious settings require an inline comment citing the threat model (e.g., `# Disable IP source routing — prevents network packet spoofing`)
- Security tradeoffs (e.g., disabling a service that some users need) must be noted with instructions on how to re-enable safely
- Diagrams are hand-drawn SVG files that follow [docs/diagrams/README.md](docs/diagrams/README.md) (one shared palette, a title and description; above each one in a README, its title as a collapsed block holding its description word for word; below it, only what the picture cannot say), not Mermaid. `ci/check-doc-links.py` checks them and every in-repo link and `#anchor`; a renamed heading breaks the links to it.
- A role README teaches the concepts and gives the overview; configuration and implementation details belong in comments in the code, which the README links to section by section. Such a link carries a line number and a `§doc` marker in its title (`[Restricted ciphers](templates/sshd_config.j2#L326 "§doc ssh.crypto")`); the code carries `# §doc ssh.crypto — <title>` on that line (in templates a Jinja comment at column 0). After editing code above a marker, run `python3 ci/check-doc-links.py --fix`. See docs/design/education-plan.md §5.
- READMEs describe the project as it is, so they stay true as long as the code does. How it got there goes in [CHANGELOG.md](CHANGELOG.md): one dated entry per change that affects a provisioned host or its settings, with ⚠️ and the steps when an existing host needs action. Until the playbook's first deployment, a retired or renamed setting is simply removed, with no refusal, warning or migration of old names (there are no hosts or settings files to carry over); from then on, the role that owned it refuses it or warns on every run, and the message says what replaced it.
- Links to pages outside this repository (vendor docs, third-party tools, standards bodies) end with a trailing 🡽 (U+1F87D WIDE-HEADED NORTH EAST HEAVY BARB ARROW) inside the link text, e.g. `[Restic 🡽](https://restic.net/)`, so readers can tell at a glance whether following a link keeps them in-repo or takes them offsite. Internal links (other files in this repo, anchors) never get the marker.
