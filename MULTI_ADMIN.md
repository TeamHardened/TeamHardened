# Collaborative administration guide

This guide covers how a team of two to six administrators can use this repository together to manage shared hosts. It focuses on the workflows that only matter when more than one person has access: how to coordinate changes, how to share secrets safely, how to add and remove people, and how to avoid stepping on each other during deployments. For the overview (superusers, project-admins and developers, and what each may do), start with [Sharing the work](docs/running-a-server.md#sharing-the-work).

---

## How access works

There are three independent kinds of access, and a new admin earns them in order:

| Tier | What it grants | How it is granted |
|---|---|---|
| **Repo write** | Can open pull requests; cannot see plaintext secrets | GitHub team membership |
| **Vault password** | Can decrypt `secrets.yml`; can run the full playbook | Shared password manager, after server access is confirmed |
| **Server SSH** | Can log in to managed hosts | Playbook run that applies their `admin_users` entry |

A new admin gets repo write first. They get vault access last — only after their SSH key is on the servers and they can confirm it works. The vault password is the master key to all other secrets, so it gets treated with extra care.

### Every admin runs the playbook as themselves

There is no shared service account. Each admin runs Ansible from their own workstation as their own admin account (their `admin_users` entry), with their own SSH key, TOTP code and sudo password. This means:

- No credential is shared: when someone leaves, suspending their entry removes their access, Ansible's included, and nobody has to rotate a shared key or TOTP secret
- auditd and the sudo log record which admin made each change (their audit UID survives sudo)
- Ansible connects as your local user name; if your admin account is named differently, set `ANSIBLE_REMOTE_USER` (or `User` in `~/.ssh/config`)
- Only superusers can run the playbook: it needs full sudo

---

## Repository setup

### Where to host it

A **private GitHub repository** works without any configuration changes — the CI pipeline in `.github/workflows/` is written for GitHub Actions. GitLab works equally well but requires translating the workflow files to GitLab CI syntax.

What the admins share is the **deployment**: the inventory directory with your hosts, settings and encrypted secrets. Keep it in a private repository of its own, cloned inside a checkout of this playbook, where the playbook's `.gitignore` keeps it out of the playbook's own history:

```bash
git clone https://codefloe.com/TeamHardened/TeamHardened.git && cd TeamHardened
git clone git@github.com:your-org/our-servers.git inventories/production
```

The deployment's repository must be private. Even though `secrets.yml` is encrypted, `hosts.yml`, `settings.yml` and `prompted.yml` name your servers, admin usernames and email addresses, all useful to an attacker. Updating the playbook (`git pull` in the outer checkout) never touches the deployment, and the deployment's history shows every change your admins made. The branch rules below apply to the deployment's repository.

### Branch protection

Configure these rules on the `main` branch before anyone other than the repo owner joins:

- **Require a pull request before merging.** No direct push to `main` by anyone, including the repo owner.
- **Require at least two approving reviews.** A single compromised account cannot grant itself access or remove another admin without a second person noticing.
- **Require status checks to pass.** At minimum: the `lint` job from `.github/workflows/lint.yml`. Among its checks, `ci/conflict-check/check_conflicts.py` runs on every PR and catches no admin users, malformed SSH keys, and dangerous feature flag combinations before they reach `main`.
- **Do not allow administrators to bypass these rules.** GitHub has a specific setting for this. Enable it.

---

## Adding an administrator

### Step 1 — get their SSH public key

The new admin generates a key pair on their workstation:

```bash
ssh-keygen -t ed25519 -C "newadmin@workstation"
```

They send you the **public** key only — the contents of `~/.ssh/id_ed25519.pub`. It looks like:

```
ssh-ed25519 AAAAC3NzaC1lZDI1NTE5AAAAI... newadmin@workstation
```

Never the private key. If they offer to send you both, something has gone wrong — ask them to generate a new pair.

### Step 2 — create a branch and edit `settings.yml`

```bash
git checkout -b admin/add-newadmin
```

In the deployment's `group_vars/all/settings.yml`, add an entry under `admin_users` and update the UID registry comment block above it. (After a first run, the first admin is in `prompted.yml`: move the `admin_users` list into `settings.yml`, which wins, and add to it there. [The defaults](roles/common/defaults/main/users.yml) explain every field.)

```yaml
# UID  | Name              | Status    | Added      | Departed
# -----+-------------------+-----------+------------+----------
# 1001 | admin1            | active    | 2026-01-15 |
# 1002 | newadmin          | active    | 2026-05-20 |   ← add this line
#
# Next available UID: 1003                              ← update this

admin_users:
  - name: admin1
    uid: 1001
    comment: "Primary Administrator"
    ssh_public_key: "ssh-ed25519 AAAA... admin1@workstation"
  - name: newadmin
    uid: 1002
    comment: "New Administrator — added 2026-05-20"
    ssh_public_key: "ssh-ed25519 AAAA... newadmin@workstation"  # paste real key here
```

UIDs must be unique and must never be reused, even after an admin leaves. The UID registry is the source of truth for which UIDs are taken. See the note on `admin_users` in [the defaults](roles/common/defaults/main/users.yml) for why.

### Step 3 — run the conflict checker locally

```bash
python3 ci/conflict-check/check_conflicts.py --deployment inventories/production
```

This catches a pasted placeholder key (USR002) or a malformed key (USR003) immediately, without waiting for CI. If it reports an error on the new entry, fix it before pushing.

### Step 4 — commit and open a PR

```bash
cd inventories/production
git add group_vars/all/settings.yml
git commit -m "admin: add newadmin (uid 1002)"
git push -u origin admin/add-newadmin
```

PR title convention: `admin: add <name> (uid <N>)`.

The PR description should include: who the new admin is, who vouched for them, and confirmation that the SSH public key was received directly from that person (not forwarded through a third party — a forwarded key cannot be trusted to belong to the person you think it does).

### Step 5 — review

The reviewer checks:
- The key starts with a valid type (`ssh-ed25519`, `ssh-rsa`, `ecdsa-sha2-nistp256`, or `sk-ssh-ed25519@openssh.com` for a hardware key) and is not a placeholder
- The UID is the next available one in the registry and has not been used before
- The UID registry comment was updated to include the new entry
- CI passes all checks

CI runs the conflict checker and ansible-lint automatically, and the Molecule tests the change needs once it reaches `main` (on your own runner, if you set one up: [Where Molecule runs](ci/README.md#where-molecule-runs)). The conflict checker (USR003) validates that the SSH key is structurally valid — it is not a substitute for visually checking that the key looks real, but it catches truncation and copy-paste corruption.

### Step 6 — merge and deploy

After the PR merges, the admin who merged it runs the playbook against all managed hosts:

```bash
ansible-playbook playbook.yml -i inventories/production \
  --tags users \
  --ask-vault-pass
```

Using `--tags users` runs only the users role rather than a full provisioning run. It is faster and limits the scope of what changes.

### Step 7 — first login

The new admin SSHs in and immediately runs `google-authenticator` to enrol their TOTP device. The SSH configuration requires TOTP — they cannot complete a login until this is done.

### Step 8 — share the vault password

Only after the new admin confirms their SSH login works. Share the vault password through your team's shared password manager, not over chat or email. Vault access is the last thing granted, not the first.

---

## Suspending a departing administrator

### Why `suspended: true` rather than deletion

Deleting a Unix account orphans every file it owned. Those files show a raw UID number instead of a name in `ls -l`, which breaks forensic reconstruction: you can no longer answer "who created this file?" When an admin leaves, set `suspended: true` instead. This locks the account — no login is possible — while preserving the username-to-UID mapping for all existing files.

At the OS level, `suspended: true` prefixes the password hash with `!` in `/etc/shadow`. The SSH key remains in `authorized_keys` but sshd rejects connections to a locked account. The account appears in `getent passwd` but cannot be used for login, sudo, or `su`.

### The workflow

```bash
git checkout -b admin/suspend-formeradmin
```

Edit the deployment's `settings.yml`:

```yaml
# UID  | Name              | Status    | Added      | Departed
# -----+-------------------+-----------+------------+----------
# 1001 | admin1            | active    | 2026-01-15 |
# 1002 | formeradmin       | suspended | 2026-03-01 | 2026-05-20  ← update this line

  - name: formeradmin
    uid: 1002
    comment: "Former Administrator — departed 2026-05-20, suspended"
    ssh_public_key: "ssh-ed25519 AAAA... formeradmin@workstation"
    suspended: true
```

PR title: `admin: suspend formeradmin (departed 2026-05-20)`.

Treat this PR as urgent. If the departure is not amicable, merge and apply the same day — do not leave an active account for a person who no longer has a working relationship with the team.

After the PR is merged and applied, rotate the vault password (see below). The departing admin had it.

Do not remove the entry from `admin_users` entirely until at least 90 days have passed and you are confident no files on any managed host need the username-to-UID mapping for audit purposes.

---

## The vault password

The vault password is the master key to `secrets.yml`, which encrypts every other secret. If it leaks, every secret is simultaneously compromised. If it is lost, you cannot recover any secret without recreating them all from scratch on every host.

### Sharing it

Use a shared vault in a team password manager. Options:

- **1Password Teams** — proprietary commercial SaaS
- **Bitwarden Organizations** — FOSS client; hosted service is proprietary SaaS
- **Vaultwarden** — FOSS self-hosted Bitwarden-compatible server (AGPL); the official Bitwarden or any compatible client connects to it. Gives full control over where the password manager data lives. See [github.com/dani-garcia/vaultwarden 🡽](https://github.com/dani-garcia/vaultwarden).

Store the vault password as a secure note, labeled clearly: `Ansible vault password — [project name]`, in a collection shared with the deployment's superusers only ([Organising it](docs/passwords-and-secrets.md#organising-it) suggests a layout and the fields that record who holds each secret). Access can be revoked per-user when someone leaves without changing the password, until an admin departs at which point you rekey (see below).

Do not store the vault password in any file on any machine. The `vault_password_file` option in `ansible.cfg` is commented out intentionally. A file containing the vault password on a stolen or compromised laptop exposes every secret.

When running the playbook, use `--ask-vault-pass` and retrieve the password from the password manager each time:

```bash
ansible-playbook playbook.yml -i inventories/production --ask-vault-pass
```

### Rekeying after an admin leaves

The vault password must change every time someone who knew it departs. A former admin with the old password has offline access to all secrets indefinitely — rekeying is not optional.

```bash
# 1. Generate a new password and store it in the password manager FIRST,
#    before rekeying, so you cannot lose it mid-process.
openssl rand -base64 32

# 2. Rekey the vault file (prompts for old password, then new password twice)
ansible-vault rekey inventories/production/group_vars/all/secrets.yml

# 3. Verify the rekey worked with the new password
ansible-vault view inventories/production/group_vars/all/secrets.yml

# 4. Commit
git -C inventories/production add group_vars/all/secrets.yml
git -C inventories/production commit -m "security: rekey vault after admin departure (formeradmin)"
git -C inventories/production push
```

Before distributing the new password: remove the departed admin's access from the shared password manager. Then share the new password with all remaining admins through the password manager.

If you use any CI secrets that hold the vault password, update those too. (The CI testing in this project uses `ci/test-secrets.yml` — a plaintext file with fake values — so GitHub Actions does not need the real vault password.)

---

## Running the playbook

### Who runs it

The admin who merges a PR is responsible for applying it to the hosts. If that person is unavailable, explicitly hand off responsibility in the PR thread before merging.

For teams that want stronger control, restrict runs to a single designated machine (a jumphost or a specific workstation). All playbook runs happen from that machine, where each admin logs in as themselves and keeps their own SSH key.

### Preventing simultaneous runs

Ansible has no built-in lock. Two admins running the playbook against the same host simultaneously will usually both succeed (tasks are idempotent), but the result is ambiguous and hard to audit. Use a simple communication convention:

Before starting: post in your team channel — `Running playbook on web1 — tags: users — ETA 5 min`

After finishing: post — `Done — applied PR #47`

This is enforced by convention, not tooling, and is sufficient for small teams.

### Bootstrap vs. subsequent runs

A host is bootstrapped exactly once — the very first time it is provisioned from a bare OS install. Every run after that is a subsequent run. These are different commands and mixing them up breaks things.

**Bootstrap (once per host, ever):**
```bash
ansible-playbook playbook.yml -i inventories/production --tags bootstrap -u root -k
```
`-u root -k` logs in as the provider's account with its password, because no admin account exists yet (Ansible then asks for a sudo password: press Enter for root, or give the provider account's). The SSH port in `hosts.yml` (`ansible_port`, 22 on a fresh server) must be reachable; without the deployment directory, the run first asks for the server and creates it ([Quick start](README.md#quick-start)). To move SSH off port 22 later, use `change-ssh-port.yml`, then set the new `ansible_port`. After this run, each admin logs in once with `ssh -t` to set up TOTP and their sudo password ([TOTP enrollment](roles/ssh/README.md#totp-enrollment)).

**Subsequent runs:**
```bash
scripts/ansible-connect.py -i inventories/production          # your TOTP code, once per host
ansible-playbook playbook.yml -i inventories/production --ask-vault-pass
scripts/ansible-connect.py -i inventories/production --close
```
Connects as your own admin account, on `ansible_port` from `hosts.ini`, through the connections `ansible-connect.py` opened with your TOTP code. Ansible asks for your sudo password at the start (`become_ask_pass` in `ansible.cfg`).

### Always dry-run first

Before any production run that touches security roles (`users`, `ssh`, `firewall`, `ids`), run with `--check --diff`:

```bash
ansible-playbook playbook.yml -i inventories/production \
  --check --diff \
  --ask-vault-pass \
  2>&1 | tee /tmp/dry-run-$(date +%Y%m%d-%H%M).txt
```

`--check` makes no changes. `--diff` shows exactly what would change in every file and template. Paste the output into the PR comment or your team channel. If the diff shows more than you expected, stop and investigate before running for real.

---

## Managing multiple hosts

### Inventory structure

```ini
[webservers]
web1  ansible_host=203.0.113.10  ansible_port=22
web2  ansible_host=203.0.113.11  ansible_port=22

[databases]
db1   ansible_host=203.0.113.20  ansible_port=22
```

Groups let you run against a subset of hosts: `-l webservers` targets only the web servers.

### Applying a change to one host before all hosts

Always apply an untested change to a single host first:

```bash
# Apply to one host
ansible-playbook playbook.yml -i inventories/production \
  -l web1 --tags users --ask-vault-pass

# Verify it worked, then apply to the rest
ansible-playbook playbook.yml -i inventories/production \
  -l webservers --tags users --ask-vault-pass
```

Never run an untested change against all hosts simultaneously.

### Per-host differences

Most configuration belongs in the deployment's `group_vars/all/settings.yml`, where it applies to every host. Put genuine per-host differences with the host in `hosts.yml`:

```yaml
all:
  hosts:
    web1: {ansible_host: 203.0.113.11, server_hostname: web1.example.com}
    web2: {ansible_host: 203.0.113.12, server_hostname: web2.example.com}
```

`server_hostname` is the most common per-host variable. Resist scattering other configuration into `host_vars/` — it makes the overall security posture hard to audit from a single place.

---

## Rotating secrets

### When rotation is required

- A departing admin had vault access → rotate the vault password (see above) and any secrets they specifically handled
- A secret may have been exposed → rotate it immediately
- A secret was accidentally committed unencrypted → rotate it at the provider first (do not wait for the PR), then update the vault and open a PR
- Routine expiry → SMTP app passwords annually, Tailscale auth keys before expiry

### Rotating a specific secret

Using a Tailscale auth key as an example — the process is identical for any secret in `secrets.yml`:

```bash
# 1. Revoke the old key at the provider (Tailscale admin console → Keys)
#    and generate a new one.

# 2. Open the vault for editing (re-encrypts on save)
ansible-vault edit inventories/production/group_vars/all/secrets.yml

# 3. Replace the old value with the new one, save, and exit.

# 4. Commit — the message does not need to include the secret value
git -C inventories/production add group_vars/all/secrets.yml
git -C inventories/production commit -m "security: rotate tailscale auth key"
git -C inventories/production push

# 5. Open a PR → review → merge

# 6. Apply to hosts using the relevant role tag
ansible-playbook playbook.yml -i inventories/production \
  --tags tailscale --ask-vault-pass
```

Even secret rotations go through a PR. The reviewer cannot see the plaintext (the vault is encrypted), but they verify the commit only touches `secrets.yml`, the stated reason makes sense, and CI passes — including the gitleaks scan that would catch an accidentally plaintext-committed value.

---

## Detecting and correcting drift

Drift is when a host's actual configuration no longer matches what the playbook would configure. It accumulates when someone makes a manual change on a host, when a package update modifies a config file, or when a variable changes in the repo but the playbook has not been re-run.

### Weekly drift check

Run a dry-run regularly and save the output:

```bash
ansible-playbook playbook.yml -i inventories/production \
  --check --diff --ask-vault-pass \
  2>&1 | tee /tmp/drift-$(date +%Y%m%d).txt
```

Any diff in the output is drift. Compare against the previous week's output to see what changed.

### When drift is detected

Before applying the playbook to restore the expected state, understand the source of the drift:

- **Intentional manual change** that has not been codified yet → update the playbook to reflect the intended state, then apply
- **Accidental change** (package update, misclick) → apply the playbook to restore
- **Unexplained change** → do not apply yet. Log in and investigate: check `/var/log/audit/audit.log`, `last`, `who`, `ss -tlnp`. An unexpected configuration change could be evidence of compromise. Applying the playbook would restore the config but overwrite forensic evidence.

---

## Pull request conventions

### Title format

| Type | Format | Example |
|---|---|---|
| Add admin | `admin: add <name> (uid <N>)` | `admin: add newadmin (uid 1002)` |
| Suspend admin | `admin: suspend <name> (departed YYYY-MM-DD)` | `admin: suspend formeradmin (departed 2026-05-20)` |
| Rotate secret | `security: rotate <what>` | `security: rotate tailscale auth key` |
| Feature change | `feat: enable <feature>` | `feat: enable bunkerweb` |
| Config change | `config: <description>` | `config: change mail_relay_provider to fastmail` |
| Security fix | `security: <description>` | `security: rekey vault after departure` |

### PR description for security config changes

Include:

- **What:** the exact change in plain English, not just a pointer to the diff
- **Why:** why this change is happening now
- **Blast radius:** what could go wrong and what to check if it does
- **Dry-run output:** paste the `--check --diff` output (or a relevant excerpt) as a code block
- **Verification:** what to check after applying

### After applying a change

Post in your team channel:

```
Playbook applied: 2026-05-20 14:32 UTC
Host(s): web1 (203.0.113.10)
Tags: users
PR: #47 (add newadmin)
Runner: admin1
Result: SUCCESS — 3 tasks changed, 41 unchanged
Changed:
  - Created user account: newadmin (uid 1002)
  - Installed authorized_keys for newadmin
  - Added newadmin to admins group
```

This creates a deployment log separate from the git history. Use the Ansible run output to fill in the "Changed" section.

---

## Golden images and new nodes

Golden images (built by the Packer templates in `packer/`) have the bootstrap roles pre-applied: OS hardening, the admin accounts, SSH configuration, and the firewall. When you launch a new node from an image, each admin first enrolls on it (`ssh -t <admin>@<new-host>`: TOTP and a sudo password, within the enrollment window that opens at its first boot); then skip the bootstrap run and go straight to the full provisioning run:

```bash
# No -k flag, no --tags bootstrap — the image already has the bootstrap applied
scripts/ansible-connect.py -l new-host
ansible-playbook playbook.yml -i inventories/production \
  -l new-host --ask-vault-pass
```

Individual admin accounts are created by the `users` role during this provisioning run. The image does not need to be rebuilt when the admin list changes — new admins are added to the image's node when the playbook next runs.

The image does need rebuilding when the **role code** changes — if `roles/base/`, `roles/ssh/`, `roles/firewall/`, or `roles/users/` is modified, the CI workflow in `.github/workflows/packer-build.yml` triggers a new image build automatically on push to `main`.

---

## Urgent changes

If a situation requires bypassing the normal PR cycle — locking out a compromised account, applying a critical security patch — the procedure is:

1. One admin takes the emergency action (applies the playbook or makes the urgent change directly)
2. That admin immediately opens a PR documenting exactly what was done, when, and why
3. A second admin reviews and approves the PR retroactively
4. The PR is merged to create the permanent audit trail

The retroactive PR is not optional. A change applied to production without a corresponding PR has no audit trail and cannot be reviewed or reverted cleanly. Even in an emergency, the PR gets written — just after the fact rather than before.
