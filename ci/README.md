# Running the CI/CD tests locally

This directory contains the tools CI runs on every pull request and push (the same checks on Forgejo, Gitea, GitHub, GitLab and Bitbucket), and the Molecule tests CI runs on a runner of your own ([Where Molecule runs](#where-molecule-runs)). You can — and should — run the same checks on your own machine before pushing. Catching a problem locally takes seconds; waiting for a CI run takes minutes and requires a second commit to fix.

This guide walks through each tool, explains what it checks, shows you how to run it, and tells you what to do when it finds a problem.

---

## Prerequisites

You need Python 3.12–3.14 (ansible-core 2.21's supported range; CI uses 3.14), pip, and Docker. Install all the Python tools in one shot:

```bash
pip install -r ci/requirements.txt
```

That installs: `ansible`, `ansible-lint`, `yamllint`, `molecule`, `molecule-plugins[docker]`, `docker`, and `PyYAML`.

Also install the Ansible collections the playbook depends on (from their own repositories, with `git`):

```bash
ansible-galaxy collection install -r requirements.yml
```

For the secret scanner and shell linter:

```bash
# shellcheck — usually available from your system package manager
sudo apt-get install shellcheck      # Debian/Ubuntu
brew install shellcheck              # macOS

# gitleaks — download from https://github.com/gitleaks/gitleaks/releases
# or via package manager:
brew install gitleaks                # macOS
# Linux: download the binary from the releases page and place in /usr/local/bin
```

For Packer validation:

```bash
# Linux x86_64: the version CI uses, checked against the sha256 in HashiCorp's
# signed SHA256SUMS BEFORE it is unpacked (see "Upgrading Packer and its
# plugins" below for where the hash comes from).
PACKER_VERSION=1.16.1
PACKER_SHA256=af38a9e93e4ed1b9ca68206ae969c64c300c82a3dde46a780dfa629f0867f651
curl -fsSLo /tmp/packer.zip "https://releases.hashicorp.com/packer/${PACKER_VERSION}/packer_${PACKER_VERSION}_linux_amd64.zip"
echo "${PACKER_SHA256}  /tmp/packer.zip" | sha256sum -c - \
  && unzip -o /tmp/packer.zip packer -d ~/.local/bin/
rm -f /tmp/packer.zip
packer version
```

HashiCorp's apt and dnf repositories and Homebrew tap install the newest release, which is not always the one checked here. If you install Packer from one of them, hold it at a version you checked (`sudo apt-mark hold packer` on Debian and Ubuntu).

For the image digest watch's signature checks ([cosign 🡽](https://github.com/sigstore/cosign), only needed for `ci/check-image-digests.sh`):

```bash
# Linux x86_64: an exact release, checked against the sha256 published in
# that release's cosign_checksums.txt BEFORE the binary is made executable.
# (arm64: use cosign-linux-arm64 and its line from cosign_checksums.txt.)
COSIGN_VERSION=v3.1.3
COSIGN_SHA256=4629c757b7618056f8ddd7e2625ae9fdd94c0372a65049520bc7d9df9efc7f71
curl -fsSLo /tmp/cosign "https://github.com/sigstore/cosign/releases/download/${COSIGN_VERSION}/cosign-linux-amd64"
echo "${COSIGN_SHA256}  /tmp/cosign" | sha256sum -c - \
  && install -m 0755 /tmp/cosign ~/.local/bin/cosign
rm -f /tmp/cosign
cosign version
# macOS:
brew install cosign
```

Pin the version so every maintainer and CI verify signatures with the same tool, and check the hash so a tampered download is never run. The CI copies use the same version (`.github/workflows/image-digest-watch.yml` and `bitbucket-pipelines.yml`); bump them together.

---

## Quick reference

Run all checks in the same order CI does:

```bash
# 1. Configuration conflicts (fastest — run this first)
python3 ci/conflict-check/check_conflicts.py

# 2. Ansible role linting, plus the ban on play-ending `meta` tasks in roles
#    and the repository consistency checks
ansible-lint
bash ci/check-no-end-host.sh
bash ci/check-task-names.sh
python3 ci/check-template-exists.py
python3 ci/check-vault-example-sync.py
python3 ci/check-vars-consumed.py
python3 ci/check-profiles.py
python3 ci/check-doc-links.py
python3 ci/check-samples.py
python3 ci/check-readme-skeleton.py
python3 ci/check-alert-path.py
python3 ci/check-jinja-backslashes.py
python3 ci/check-run-gates.py
bash ci/check-role-parity.sh
python3 ci/check-workflow-copies.py

# 3. YAML structure check
yamllint .

# 4. Shell script analysis
shellcheck packer/scripts/*.sh ci/molecule-run.sh

# 5-6. Packer formatting, then validation of every platform and OS family
sh ci/check-packer.sh

# 7. Secret scan (full git history)
gitleaks detect --config .gitleaks.toml --source .

# 8. Role unit tests (needs Docker running; run from the project root):
#    the scenarios your branch's changes need, as CI chooses them, then one
#    of them as a CI job runs it
python3 ci/molecule-ci.py select changed
ci/molecule-run.sh ssh

# 9. CI image digest watch (needs network access, not Docker)
ci/check-image-digests.sh check
```

---

## Tool-by-tool guide

### 1. Configuration conflict checker

**What it checks:** Reads every setting's default (the roles' `defaults/`) and, with `--deployment`, a deployment's own settings over them, and looks for feature flag combinations that are insecure or broken — for example, enabling the Cloudflare Tunnel without the BunkerWeb WAF (traffic would arrive unfiltered), or having no admin users configured (nobody could SSH in after provisioning).

**How to run:**

```bash
python3 ci/conflict-check/check_conflicts.py                                     # the defaults
python3 ci/conflict-check/check_conflicts.py --deployment inventories/production # your deployment
```

Run from the project root. With `--deployment`, it also checks that the deployment's `secrets.yml` is encrypted, and that its admins' SSH keys are real keys rather than the placeholder the defaults hold on purpose. Without it (as CI runs it), those two key checks are skipped, since the defaults would always fail them.

**What the output looks like:**

```
[ERROR] WAF001: cloudflared_enabled: true but no projects entry has a waf: section
  Traffic tunnelled through Cloudflare arrives at containers with no WAF
  inspection. Give the projects cloudflared publishes a waf: section, or
  add your own application-layer security before enabling cloudflared.

[WARNING] SSH001: ssh_port is 22 (the default port)
  Port 22 is the default SSH port and receives constant automated
  credential-stuffing probes. Consider changing to an unprivileged port
  (1024-65535) in settings.yml. Fine for a first run, not for production.

2 finding(s): 1 error, 1 warning
```

**Severity levels:**
- `CRITICAL` / `ERROR` — blocks deployment; fix before running the playbook
- `WARNING` — worth reviewing before production, but won't stop CI
- `INFO` — informational (e.g. secrets.yml not created yet)

**Exit codes:** `0` if no errors, `1` if any ERROR or CRITICAL findings exist.

**When it flags your config as an error:** Read the remediation text under the finding — it tells you exactly which file to edit and what change to make.

---

### 2. `ansible-lint`

**What it checks:** Scans every Ansible task file for patterns that are risky or incorrect:
- Tasks that write files without specifying permissions (`risky-file-permissions`) — a missing `mode:` can leave a config file world-readable
- Tasks using raw `shell:` commands where an Ansible module exists (`command-instead-of-module`)
- Tasks that run shell commands without `changed_when:` — Ansible would always report "changed" even when nothing changed, hiding real drift

**How to run:**

```bash
ansible-lint
```

Run from the project root. The `.ansible-lint` file configures what to check.

**What the output looks like:**

```
WARNING  yaml[line-length]: Line too long (167 > 160 characters)
roles/ssh/templates/sshd_config.j2:42

ERROR    risky-file-permissions: File permissions unset or incorrect
roles/base/tasks/main.yml:87 Task/Handler: Deploy login banner
```

Lines marked `WARNING` do not fail CI — they are style notes. Lines marked `ERROR` do.

**Common fixes:**

| Error message | What it means | Fix |
|---|---|---|
| `risky-file-permissions` | A `file:`, `template:`, or `copy:` task is missing `mode:` | Add `mode: "0644"` (or appropriate value) to the task |
| `no-changed-when` | A `command:` or `shell:` task has no `changed_when:` | Add `changed_when: <condition>` or `changed_when: false` if the task is read-only |
| `command-instead-of-module` | Using `shell: systemctl` instead of `ansible.builtin.systemd` | Replace with the appropriate Ansible module |

**Companion check, `ci/check-no-end-host.sh`:** the same CI job also fails if any file under `roles/` contains an `ansible.builtin.meta: end_host` (or `end_play`) task. It looks like "skip the rest of this role", but it ends the whole play for the host: every later role and `post_tasks` are silently skipped while the run still looks green. Run it with `bash ci/check-no-end-host.sh` ; it prints the offending `file:line` . To skip a role, use a `when:` on the role in `playbook.yml` (feature flags), a `block:` with `when:` inside the role (conditions only known at runtime, such as "not packaged on this distribution"), or `ansible.builtin.meta: end_role` , which really stops only the current role. Comments that mention `end_host` are ignored.

**Companion check, `ci/check-task-names.sh`:** fails if a task's own name uses the loop variable `item`. Ansible renders a task's name even when its loop is empty or the task is skipped, and then warns that `item` is undefined, which looks like a fault to whoever runs the playbook. Name the task for what it does to all its items, and show each item with `loop_control.label`. Run it with `bash ci/check-task-names.sh`.

**Repository consistency checks.** The same job runs the small scripts below (each well under a second, most with Python's standard library or bash alone). Each script's header explains the bug class it prevents; each failure line names the file and line to fix.

| Script | Fails when | Typical fix |
|---|---|---|
| [`ci/check-template-exists.py`](check-template-exists.py) | A `template:` or `copy:` task's `src:` names a file that is not in the role's `templates/` or `files/` (a `src` with Jinja is checked as a pattern; a fully dynamic one is skipped) | Commit the missing file or correct the path. This is the bug that shipped the never-working tigervnc option. |
| [`ci/check-vault-example-sync.py`](check-vault-example-sync.py) | A `vault_*` variable is used but not documented in `vault/secrets.yml.example`, or the example lists one nothing uses | Add it to the example (commented out if optional), or delete the stale entry |
| [`ci/check-vars-consumed.py`](check-vars-consumed.py) | A setting (a top-level key in the roles' `defaults/`) is not read by any role, playbook or template | Remove the dead setting (and its README row) or wire it up. Intentional exceptions go in the script's `ALLOWED` list with a reason (the `monitoring_*` settings wait there for a pending redesign) |
| [`ci/check-profiles.py`](check-profiles.py) | A setting set (or commented, as a later step) in `inventories/example/` or a profile in `inventories/profiles/` is not one any role defines, or has another type than its default; a profile's README lacks one of its sections | Rename it to the setting's current name (the CHANGELOG says what replaced it), or fix the value |
| [`ci/check-doc-links.py`](check-doc-links.py) | A Markdown link, image or `#anchor` inside the repository points at nothing; a code link's `§doc` marker is missing, duplicated, in another file, indented in a template, or not on the linked line; or a diagram (`.svg` under `docs/` or `roles/`) lacks `role="img"`, a `<title>` or a `<desc>`, contains a script, loads anything external, or is shown by no README; or a diagram in a Markdown file is not preceded by a collapsed block titled with its alt text and holding its `<desc>` word for word | Fix the path or heading the link names (a renamed heading changes its anchor), run `python3 ci/check-doc-links.py --fix` for moved code-link line numbers, add what the diagram is missing, or copy its `<desc>` into the block above it |
| [`ci/check-samples.py`](check-samples.py) | A sample project (a git submodule under `samples/`) is not checked out, or is pinned to a commit that no annotated `v*` tag names, or to another release than `samples_pinned` (`roles/common/vars/main.yml`) names; or the syslog collector's copy of the alert mailer differs from the hosts' (`roles/logging/files/host-alert-mail.py`) | Tag the commit in the sample's repository and push the tag, or move the pin to a released tag ([Changing a sample](../samples/README.md#changing-a-sample)); copy the mailer to the sample and release it |
| [`ci/check-readme-skeleton.py`](check-readme-skeleton.py) | A `roles/<role>/README.md` has other level-2 sections than the [skeleton](../docs/design/education-plan.md#5-the-feature-readme-skeleton), or has them out of order, or lacks "On your runtime" although the role reads `container_platform`; or a `§doc` settings section in the roles' defaults lacks exactly one `# Learn: <path>#<anchor>` line, or its anchor resolves to nothing | Rename or move the heading (extra sections become `###` under a skeleton one), add the runtime section, or add or fix the Learn: pointer |
| [`ci/check-alert-path.py`](check-alert-path.py) | A script in `roles/` or the playbooks runs `sendmail`, `mail -s` or `mailx`, or logs to `local3` with `logger`, instead of raising its alert with `host-alert` (which logs it, saves the report and has a summary emailed). The helper, the mailer and the mail relay are allowed | Pipe the report to `host-alert --tag <program> --severity <level> --subject "<text>"`; see `roles/base/templates/host-alert.j2` |
| [`ci/check-jinja-backslashes.py`](check-jinja-backslashes.py) | Two backslashes in a row inside `{{ }}` in a YAML value (as YAML reads it). Ansible hands them to the filter as two, so `'\\.'` matches a backslash, not a dot, and the filter quietly matches nothing | Write one backslash (`'\.'`, `'\s'`, `'\1'`); in double-quoted YAML `"\\."` is already read as one |
| [`ci/check-run-gates.py`](check-run-gates.py) | A task in `playbook.yml` whose `when` reads `ansible_run_tags` or `ansible_skip_tags` (the firewall prune's full-run gate) does not open on a full run (no tag options, `--tags all`), or opens on a `--tags` or `--skip-tags` run, under the installed ansible-core. A gate that never opens fails silently: the task only ever shows "skipping" | Compare the tag variables as lists, whatever type ansible-core gives them: `ansible_run_tags \| list == ['all']`, `ansible_skip_tags \| list \| length == 0` |
| [`ci/check-role-parity.sh`](check-role-parity.sh) | A `roles/<name>/` has no `README.md`, is not run by `playbook.yml`, or is not linked from `README.md` (or `playbook.yml` runs a role that does not exist) | Add the README, the playbook entry or the README link |
| [`ci/check-workflow-copies.py`](check-workflow-copies.py) | A workflow in `.gitea/workflows/` is not its `.forgejo/workflows/` file with the copy notice on top and "Gitea Actions" for "Forgejo Actions", or one of the two folders has a file the other lacks. Forgejo and Gitea read only their own folder, so a change made to one copy never reaches the other forge | Change the Forgejo workflow, then `python3 ci/check-workflow-copies.py --fix` rewrites the Gitea copies |

---

### 3. `yamllint`

**What it checks:** Validates the YAML syntax and structure of every `.yml` file in the project — not just Ansible files, but also `group_vars/`, `molecule/`, and `.github/workflows/`. Catches missing `---` headers, inconsistent indentation, and structural errors.

**How to run:**

```bash
yamllint .
```

Run from the project root. Configuration is in `.yamllint.yml`.

**What the output looks like:**

```
./roles/common/defaults/main/host.yml
  45:1  warning  missing document start "---"  (document-start)

./roles/ssh/tasks/main.yml
  12:3  error    wrong indentation: expected 2 but found 3  (indentation)
```

**Warning vs. error:** Line-length violations are warnings (the project uses long comment lines intentionally). Indentation and structural problems are errors that fail CI.

---

### 4. `shellcheck`

**What it checks:** Static analysis for the bash scripts in `packer/scripts/`. Catches common shell scripting bugs before they become hard-to-debug failures during a Packer build.

**How to run:**

```bash
shellcheck packer/scripts/*.sh
```

**What the output looks like:**

```
packer/scripts/bootstrap-user.sh:66:7: warning: Double quote to prevent globbing
and word splitting. [SC2086]
```

The number in brackets (e.g. `SC2086`) is the rule ID. You can look up any rule at [shellcheck.net/wiki 🡽](https://www.shellcheck.net/wiki/).

**Suppressing a false positive:** If shellcheck flags something that is intentional, add a comment on the line above:

```bash
# shellcheck disable=SC2035
rm -f /home/*/.bash_history 2>/dev/null || true
```

---

### 5. Packer HCL formatting and validation

```bash
sh ci/check-packer.sh
```

It checks that each installer in `packer/http/` and its `-cis` twin (served with `storage_layout: cis`) differ only between their `>>> storage layout` and `<<< storage layout` lines ([check-installer-pairs.py](check-installer-pairs.py); `python3 ci/check-installer-pairs.py --fix` copies the rest of each twin from its base file), that every `.pkr.hcl` file under `packer/` is in Packer's canonical style (`packer fmt -check -recursive`), then runs `packer init` and `packer validate` for each platform (`packer/builds/<platform>/`), once per OS family (`debian`, `ubuntu`, `rhel`, `suse`). Validation uses the platform's example var file, with placeholders for what an example can't hold: the API token or password, and the ISO's checksum. It creates no cloud resource and logs in nowhere. CI runs the same script. To fix the formatting:

```bash
packer fmt -recursive packer/
```

Packer reads one file, or every `.pkr.hcl` in one directory. So each platform is a directory holding its `build.pkr.hcl`, its `variables.pkr.hcl`, and a copy of the shared `packer/variables/common.pkr.hcl`. Run Packer on the directory, never on one file in it. Edit the shared file there, never a copy, then refresh the copies; the script fails until they match:

```bash
for d in packer/builds/*/; do cp packer/variables/common.pkr.hcl "$d"; done
```

#### Upgrading Packer and its plugins

Packer and its plugins are pinned to exact versions, and every manual Packer download is checked against a sha256 written beside it. Nothing updates them on its own: Renovate does not read the versions in workflow steps or `.pkr.hcl` files, and it is told to ignore HashiCorp's GitHub Actions ([`renovate.json5`](../renovate.json5)). This matters more than usual: in December 2026 HashiCorp's release-signing keys were reported stolen ([Aikido's report 🡽](https://www.aikido.dev/blog/stolen-hashicorp-release-keys-users-at-risk)), so a release published after that can carry a valid signature and still not be HashiCorp's. Until HashiCorp says it has replaced its keys, upgrade only for a fix you need, and compare a new release with HashiCorp's announcement of it.

**Packer.** Download the new version's `packer_<version>_SHA256SUMS` and `packer_<version>_SHA256SUMS.sig` from `https://releases.hashicorp.com/packer/<version>/`, and check the signature with HashiCorp's release key, whose fingerprint is `C874011F0AB405110D02105534365D9472D7468F` ([HashiCorp security 🡽](https://www.hashicorp.com/security)):

```bash
curl -fsSL https://www.hashicorp.com/.well-known/pgp-key.txt | gpg --dearmor > /tmp/hashicorp.gpg
gpg --show-keys /tmp/hashicorp.gpg      # the fingerprint above, or stop
gpgv --keyring /tmp/hashicorp.gpg packer_<version>_SHA256SUMS.sig packer_<version>_SHA256SUMS
grep linux_amd64 packer_<version>_SHA256SUMS
```

Write the new version and that line's sha256 everywhere the old ones are: `git grep -n 'packer/1\.16\.1\|PACKER_VERSION\|version: "1\.16'` finds the Forgejo, Gitea, GitLab and Bitbucket downloads, the GitHub `setup-packer` steps, and the install block above. The `hashicorp/packer` image used by GitLab and Bitbucket is pinned in `ci/image-digests.lock` ([Image digest watch](#9-image-digest-watch-check-image-digestssh)).

**Plugins.** Each `packer/builds/<platform>/build.pkr.hcl` pins its plugins with `version = "= <version>"`; the Ansible plugin is in all six. Read the plugin's release notes, change the version in every build that uses it, and run `sh ci/check-packer.sh`, which installs the new version (`packer init`) and validates every platform with it.

---|---|
| `linode` | `linode_token` |
| `hetzner` | `hcloud_token` |
| `proxmox` | `proxmox_password` |
| `vsphere` | `vsphere_password` |
| `virtualbox` | *(no sensitive vars)* |
| `hyperv` | *(no sensitive vars)* |

---

### 6. Secret scanner (`gitleaks`)

**What it checks:** Scans every commit in your git history for accidentally committed secrets — API tokens, SSH private keys, Tailscale auth keys, Cloudflare tunnel tokens, Docker Swarm join tokens, and unencrypted vault files.

**Important:** This scans your entire git history, not just the current working tree. A secret committed three months ago and then "deleted" in a later commit is still in the history and still leaks.

**How to run:**

```bash
gitleaks detect --config .gitleaks.toml --source .
```

To scan only the staged changes (faster for a pre-commit check):

```bash
gitleaks protect --config .gitleaks.toml --staged
```

**What the output looks like when a secret is found:**

```
○
    │╲
    │ ○
    ○ ░
    ░    gitleaks

Finding:     vault_tailscale_authkey: "tskey-auth-ACTUALREALTOKEN..."
Secret:      tskey-auth-ACTUALREALTOKEN...
RuleID:      tailscale-authkey
Entropy:     4.12
File:        inventories/production/group_vars/all/secrets.yml
Line:        12
Commit:      a3f9c1e
Author:      Your Name
Date:        2026-05-15T10:23:00Z
```

**What to do if gitleaks finds a real secret:**

1. **Revoke the secret immediately.** For a Tailscale key: Tailscale admin console → Keys → delete it. For a Cloudflare token: Zero Trust → Tunnels → (your tunnel) → Regenerate token.
2. **Remove it from git history.** The secret is in a past commit, so deleting the file is not enough. Use `git filter-repo` to rewrite history:
   ```bash
   pip install git-filter-repo
   git filter-repo --path group_vars/all/secrets.yml --invert-paths   # in the deployment's repository
   ```
   Then force-push and notify anyone with a clone that they need to re-clone.
3. **Add the new (rotated) secret** to `secrets.yml` and encrypt it properly.

**If gitleaks flags a file that is intentionally plaintext** (e.g. `vault/secrets.yml.example`): it is already in the `.gitleaks.toml` allowlist. If you add a new intentional plaintext file, add its path to the `[[allowlist]]` section of `.gitleaks.toml`.

---

### 7. Molecule role tests

**What it checks:** Runs the roles inside throwaway test containers (Debian 13, Ubuntu 26.04 and Rocky Linux 10, depending on the scenario), then verifies that each did what it is supposed to do: not just that it ran without errors, but that the resulting configuration works. The checks use real connections where they can: an SSH login with a key and a TOTP code, a packet a firewall rule must drop, a rootless Podman project serving through the WAF, a backup restored and compared. [molecule/README.md](../molecule/README.md) lists every scenario and what it proves.

**Requirements:** Docker must be running on your machine. Molecule uses it to run the test containers, whichever container runtime the roles under test install inside them.

```bash
# Check Docker is running
docker info
```

**How to run (one role at a time, from the project root):**

```bash
# Test the ssh role
molecule test -s ssh

# Test the firewall role
molecule test -s firewall
```

The other scenarios are listed in [molecule/README.md](../molecule/README.md). Do not `cd` into `molecule/<scenario>/` first: Molecule 25 and later find scenarios relative to the current directory and fail there with `'molecule/*/molecule.yml' glob failed`. See [molecule/README.md](../molecule/README.md#running-molecule) for details.

**What `molecule test` does:** It runs the full lifecycle automatically:

1. `create` — starts the scenario's test containers
2. `converge` — runs the Ansible roles against them
3. `verify` — runs the assertions in `verify.yml` to check the results
4. `destroy` — stops and removes the containers

**If a step fails, the containers are still destroyed** — you will not be left with orphaned containers. To keep containers running for debugging after a failure, use `molecule converge` followed by `molecule verify` separately:

```bash
# Start containers and apply the role (keep running even if verify fails)
molecule converge -s ssh

# Run only the assertions
molecule verify -s ssh

# If you want to SSH into the container to investigate
molecule login -s ssh --host ssh-debian13

# When done, clean up
molecule destroy -s ssh
```

**What the output looks like when an assertion fails:**

```
TASK [Assert PasswordAuthentication is disabled] *******************************
fatal: [ssh-debian13]: FAILED! => {
    "assertion": "'PasswordAuthentication no' in sshd_config",
    "evaluated_to": false,
    "msg": "PasswordAuthentication is not set to no. Password logins are enabled,
            which allows brute-force attacks. Check roles/ssh/templates/sshd_config.j2."
}
```

The `msg` field explains what the problem is and which file to look at. Fix the role, then re-run `molecule test`.

---

### 8. Attack surface checks

These two scripts are run manually after a provisioning run against a real or test host to verify the expected ports are listening and no unexpected SUID binaries were added.

**Port enumeration:**

```bash
# Run on the target host after provisioning
ssh admin@your-server 'bash -s' < ci/attack-surface/check_ports.sh
```

The script prints external-facing vs. loopback-only listening ports. Compare the output against `ci/attack-surface/expected_ports.yml` for your provisioning scenario. Any port listed as external that is not in the expected baseline is a finding.

**SUID/SGID binary check:**

```bash
# Before running the playbook — take a snapshot of existing SUID binaries
ssh admin@your-server 'bash -s' < ci/attack-surface/check_suid.sh snapshot /tmp/suid-before.txt

# Run the playbook...

# After the playbook — take another snapshot and compare
ssh admin@your-server 'bash -s' < ci/attack-surface/check_suid.sh snapshot /tmp/suid-after.txt
ssh admin@your-server 'bash -s' < ci/attack-surface/check_suid.sh diff /tmp/suid-before.txt /tmp/suid-after.txt
```

If the diff shows new SUID binaries, investigate each one. A package install side-effect that adds a SUID binary you did not intend is a privilege escalation risk.

---

### 9. Image digest watch (`check-image-digests.sh`)

**What it checks:** Every container image the CI pipelines run is pinned to an exact version tag (`python:3.14.8-slim`, `aquasec/trivy:0.75.0`, ...). An exact tag is much safer than `latest`, but a tag is still only a name: whoever controls the image repository can push different content under the same name. That is how the March 2026 Trivy compromise reached people who had "pinned" a tag: attackers holding Aqua Security's publishing credentials re-pushed existing tags with credential-stealing images ([GHSA-69fq-xp46-6x23 🡽](https://github.com/advisories/GHSA-69fq-xp46-6x23)).

The content behind a tag is identified by its sha256 **digest**, which can't be faked. `ci/image-digests.lock` records, for every `image:tag` used in any CI file (GitHub workflows including matrix image lists, `bitbucket-pipelines.yml` , `.gitlab-ci.yml` , `.forgejo/workflows/` and `.gitea/workflows/`) and every image a role deploys by exact tag (`image:` lines in `roles/*/vars/main.yml`, and the [monitoring samples](../samples/monitoring/README.md) the monitoring_server role runs, which pin `<tag>@<digest>` inline: `check` also fails when that digest differs from the lockfile's), the multi-arch digest that tag pointed to when a maintainer approved it. The script asks each registry which digest the tag points to today and compares. It reads the registry's HTTP API with `curl`, so Docker isn't needed (it falls back to `docker buildx imagetools` if the API lookup fails and Docker is installed). For images whose publisher signs them, it also checks the signature with `cosign` (see [Signed images](#signed-images) below).

**How to run:**

```bash
ci/check-image-digests.sh check     # compare (default mode)
ci/check-image-digests.sh list      # show which image:tag references it found
```

**Exit codes:**

| Code | Meaning | What to do |
|---|---|---|
| `0` | Every tag still points to its approved digest, or a signed image's digest changed and the new content carries the publisher's valid signature (`REBUILT ... signature VERIFIED`) | Nothing urgent; record a verified rebuild with `update <image:tag>` in its own commit |
| `1` | ⚠️ A tag's digest **changed** without a valid publisher signature (same name, different content), or a signed image's *approved* digest no longer verifies (`BAD-SIG`) | Investigate (below) before accepting |
| `2` | Lockfile out of sync: an image in CI has no entry, or an entry is no longer used | Run `update` in the commit that changed the tag |
| `3` | A digest or signature could not be fetched (network error, registry outage, rate limit, deleted tag) | Not evidence of tampering; re-run later |
| `64` | Setup error: malformed lockfile line, or `cosign` missing while the lockfile has a signed image | Fix the lockfile line, or install cosign ([Prerequisites](#prerequisites)) |

**When it reports a changed digest:** don't accept it blindly. A change can be harmless: Docker Official Images (`python`, `ubuntu`, `docker`) are routinely rebuilt under the same tag to pick up base-OS security fixes, so expect occasional alerts for those. A republished tag from a vendor that normally never rebuilds releases (Trivy, gitleaks, Packer, BunkerWeb) deserves much more suspicion. To investigate:

1. Inspect the new image with `docker buildx imagetools inspect <image:tag>` (creation date, platforms, provenance/SBOM attestations if the vendor publishes them).
2. Check the vendor's release notes, GitHub releases and security advisories for an announced rebuild or an incident. For official images, look for a matching commit to `library/<name>` in [docker-library/official-images 🡽](https://github.com/docker-library/official-images).
3. Only if the change is explained and legitimate, accept it and commit the lockfile with a message explaining why:
   ```bash
   ci/check-image-digests.sh update python:3.14.8-slim
   git diff ci/image-digests.lock
   ```
4. If it is **not** explained: stop using the tag (pin the last good digest as `image@sha256:...`), rotate any secrets the affected CI jobs could read, and report it to the vendor.

**Bumping an image tag on purpose:** change the tag in the CI files, then run `ci/check-image-digests.sh update` (no arguments refreshes every entry, adds new images and drops unused ones) and commit the lockfile in the same commit. Review `git diff ci/image-digests.lock` before committing: every changed line should be a tag you meant to change. `update` labels any entry whose tag stayed the same but whose digest changed as `⚠️ ACCEPTED`. If you see that for an image you didn't touch, stop and investigate it as above. Never run `update` just to make a failing check pass. For a signed image, the tag bump needs one extra hand edit, described under [Signed images](#signed-images).

#### Signed images

**Why signatures help:** a digest only tells you the content changed, not *who* changed it, so every legitimate rebuild of an unsigned image needs a human to investigate. Some publishers sign each image with [Sigstore cosign 🡽](https://github.com/sigstore/cosign) from their release pipeline. The signing certificate names the exact pipeline that built the image (for GitHub Actions: repository, workflow file, git ref and commit), is issued by Sigstore's public certificate authority, and is logged in a public transparency log. Someone who steals the publisher's *registry password* can push new content under the tag, but can't produce that signature without also running the publisher's release workflow. For those images the lockfile line carries a signing policy, and the script:

- verifies the **approved** digest's signature on every `check` (a wrong policy, or a digest approved without verification, fails as `BAD-SIG`);
- accepts a **changed** digest only if its signature verifies against the same policy, reporting it as `REBUILT ... (CHANGED but signature VERIFIED)` with exit code `0` (on GitHub it also adds a warning to the run summary, so a person still sees it);
- treats a changed digest whose signature is missing or from anyone else as tampering (exit `1`, the full ⚠️ warning), and `update` refuses to record it.

A lockfile line for a signed image looks like this (one line in the file; the field format is documented in the lockfile header):

```text
aquasec/trivy:0.75.0 sha256:af6a...5daa
  cosign-identity-regexp=^https://github\.com/aquasecurity/trivy/\.github/workflows/reusable-release\.yaml@refs/tags/v{tag}$
  cosign-oidc-issuer=https://token.actions.githubusercontent.com
  cosign-github-workflow-sha=591e9799316a602e703f0b484f6c6d7b234ec8f3
```

`{tag}` stands for the line's own tag, so only a signature made by Trivy's release workflow *for that release tag* is accepted. `cosign-github-workflow-sha` goes one step further and requires the workflow to have built from that exact source commit (`git ls-remote https://github.com/aquasecurity/trivy refs/tags/v0.75.0`). That closes the gap the March 2026 Trivy attackers used: they pushed release tags pointing to their own code, which ran the genuine release workflow. With the commit pinned, a tag that is moved to different code fails verification even though Aqua's workflow signed it.

**What a verified rebuild does NOT prove:** that the publisher's release pipeline itself wasn't compromised. If an attacker could run Aqua's release workflow on the approved commit (for example through a poisoned build dependency), the result would verify. That is why a verified rebuild is still reported, and why you record it with `update` in a commit of its own rather than letting it pass silently forever.

**Bumping a signed image's tag:** `update` never invents or drops a signing policy, so a tag bump of a signed image is refused until you move the policy yourself. Change the tag in the CI files, edit that image's lockfile line by hand (change the old tag to the new one and set `cosign-github-workflow-sha` to the new release tag's commit), then run `ci/check-image-digests.sh update <image:new-tag>`. It verifies the new digest's signature before writing it; the `⚠️ ACCEPTED` label it prints is expected here, because the line still held the old tag's digest.

**Which CI images are signed (checked October 2026):**

| Image | Signed? | Status |
|---|---|---|
| `aquasec/trivy` | Yes, keyless cosign from `aquasecurity/trivy`'s `reusable-release.yaml` workflow ([Trivy signature verification 🡽](https://trivy.dev/docs/dev/getting-started/signature-verification/)) | Verified by policy |
| `python` (`-slim`), `docker` (`-dind`) | No: Docker Official Images publish no cosign signature (their build attestations are unsigned) | Digest watch only (see below) |
| `zricethezav/gitleaks`, `koalaman/shellcheck-alpine`, `hashicorp/packer`, `bunkerity/bunkerweb` | No signature found (`cosign tree` shows none) | Digest watch only |

**Why python and dind stay on Docker Official Images:** the signed alternatives don't fit this project's rules today.

- [Docker Hardened Images 🡽](https://docs.docker.com/dhi/how-to/verify/) (`dhi.io/python`, `dhi.io/docker`) are free, exactly tagged and signed, but `dhi.io` rejects anonymous pulls: every CI platform would need a Docker Hub account's access token stored as a secret, and verifying their signatures also needs a login to Docker's Scout registry. If you are willing to store such a token, they are the best candidate.
- [Chainguard Images 🡽](https://edu.chainguard.dev/chainguard/chainguard-images/how-to-use/verifying-chainguard-images-and-metadata-signatures-with-cosign/) (`cgr.dev/chainguard/python`, `cgr.dev/chainguard/docker-dind`) are signed and anonymously pullable, but the free tier only publishes `latest` and `latest-dev`. Exact version tags need a paid plan, and a floating tag breaks the exact-tag rule above (the Python version could jump overnight).

So their rebuilds still need the manual investigation above. Revisit this when a publisher of these images offers anonymous, exactly tagged, signed images.

**When it runs automatically:**

- **On pull requests** that touch any CI file, the lockfile or the script (`.github/workflows/image-digest-watch.yml`). A tag bump without a lockfile update fails review with exit code `2`.
- **Weekly** (Mondays 05:30 UTC, before the CVE scan) in the same GitHub workflow, and as the first step of Bitbucket's `security-scan-scheduled` custom pipeline. Notification is the platform's normal failed-run email: GitHub emails the user who last edited the workflow's `cron:` line, Bitbucket emails according to your notification settings. There is no separate alerting channel.
- GitLab, Forgejo and Gitea copies don't run it (to keep those files small); their headers point here. Add `ci/check-image-digests.sh check` to a scheduled job there if you use one of those platforms. It needs bash, curl, network access and cosign: on Forgejo/Gitea use `https://github.com/sigstore/cosign-installer@6f9f17788090df1f26f669e9d70d6ae9567deba6 # v4.1.2` with `cosign-release: "v3.1.3"` (as in the GitHub workflow); on GitLab copy the checksum-verified download from Bitbucket's `Image digest watch` step.

> **No remote yet?** Until this repository is published to a CI platform, nothing runs on a schedule. Run `ci/check-image-digests.sh check` by hand (for example before each release, or from a weekly cron job on your workstation).

**Out of scope (and why):** `molecule/*/molecule.yml` test platforms (`geerlingguy/docker-*-ansible`, which only publish `latest`, so there is no version tag to lock) and the compose examples under `docs/` aren't CI pipeline images: they run on your machine or your server, never with CI secrets, and are changed independently of the pipelines. The script only reads the CI files listed above. Images pinned by digest (`image@sha256:...`) are already immutable and are skipped.

---

## How CI handles the vault password

It doesn't need one. CI never runs `playbook.yml` against a deployment: the checks read the code and the roles' defaults, and the Molecule scenarios set their own values (`molecule/first_site` creates its vault with a test password, `vault-pass`). A deployment's encrypted `secrets.yml` stays in the deployment's own repository.

---

## What runs automatically

You do not need to run everything manually before every commit. The same jobs run on every forge this repository has CI files for (`.forgejo/`, `.gitea/`, `.github/`, `.gitlab-ci.yml` , `bitbucket-pipelines.yml`):

| When | What runs | On which runner |
|---|---|---|
| Every PR, and every push to `main`/`master` | One lint job: conflict check, ansible-lint, the consistency checks, yamllint, shellcheck, Packer fmt and validate, secret scan (GitLab and Bitbucket split it into four by image). A newer push to the same branch cancels the run still going. | The forge's (about 5 minutes) |
| Every push to `main`/`master` | Molecule: the scenarios the push's changes need ([Which scenarios a push runs](#which-scenarios-a-push-runs)) | Yours, once you set one up, or GitHub's for a public repository ([On GitHub's runners](#on-githubs-runners-for-a-public-repository)); without either, nothing runs. Bitbucket: a pipeline you start by hand or schedule |
| By hand, on any branch | Molecule: the scenarios you choose | Yours, or the forge's after a warning ([Running on the forge's runners](#running-on-the-forges-runners)) |
| Every Monday 05:30 UTC, and changes to CI files, `ci/image-digests.lock` or `ci/check-image-digests.sh` | Image digest watch (fails if a pinned image tag was republished) | The forge's (GitHub; GitLab and Bitbucket in their scheduled pipeline) |
| Every Monday 06:00 UTC, and pushes changing `requirements.yml` or `roles/bunkerweb/` | Trivy CVE scan of the deployed images, Ansible collections compared with their pins | The forge's |
| Pushes changing `packer/` or the four bootstrap roles, and by hand | Packer golden image builds: on a push, a platform only where its token secret is set (without it the job skips its steps) | The forge's |
| Every two hours, pull requests on Monday mornings (UTC) | Renovate: a pull request for each new release of a pin, once it is a week old ([Renovate](#renovate)) | Codefloe's hosted bot |

**On Forgejo and Gitea**, the lint, scan and Packer jobs run on `ubuntu-latest` unless the repository variable `CI_RUNNER` names another runner label (Repository settings → Actions → Variables). They install amd64 builds of Packer, gitleaks and Trivy, and on some forges `ubuntu-latest` can also start an arm64 machine. Codefloe's can: there, set `CI_RUNNER` to `ubuntu-resolute`, its amd64-only Ubuntu 26.04. A job that lands on another architecture stops at its first install step and says so. The Python tools go into a virtualenv ([`ci/ci-venv.sh`](ci-venv.sh)), because a runner's image may have Python without pip.

Every third-party action in `.github/workflows/` is pinned to a full commit SHA (with the release in a trailing comment), which a hijacked upstream tag cannot repoint (as happened in the March 2026 Trivy compromise, [GHSA-69fq-xp46-6x23 🡽](https://github.com/advisories/GHSA-69fq-xp46-6x23)), and every container image in the CI files uses an exact version tag rather than `latest` . The Forgejo and Gitea copies pin the same way, using full `https://github.com/...` action URLs so the runner can't resolve them against a different action host. Renovate ([`renovate.json5`](../renovate.json5)) proposes the action bumps in all three, as reviewable pull requests a week after each release, and keeps the Forgejo and Gitea copies on their majors; Bitbucket's and GitLab's images are bumped by hand. Because a tag can be republished, the [image digest watch](#9-image-digest-watch-check-image-digestssh) also checks that each image tag still points to its approved digest, and for images whose publisher signs them with cosign (currently Trivy) that the content carries the publisher's signature.

Findings from the weekly CVE scan appear in **GitHub → Security → Code scanning alerts** — no action needed unless a CRITICAL or HIGH CVE is found in a container image used by the playbook.

### Renovate

[Renovate 🡽](https://docs.renovatebot.com/) opens a pull request for each new release of something this repository pins: the actions, the Python tools, the Ansible collections, the images the roles deploy, the tools' versions ([`renovate.json5`](../renovate.json5), whose header lists what each pull request still needs from you). Each sample's repository gets the same for its images, from the settings the samples share ([`renovate-samples.json5`](renovate-samples.json5)): each sample's `renovate.json5` only extends that file.

On Codefloe it is [Codefloe's hosted bot 🡽](https://docs.codefloe.com/usage/renovate/), the `renovate-bot` account, which runs every two hours. Nothing to run or pay for, but its [defaults 🡽](https://codefloe.com/codefloe/renovate-config) would merge minor, patch and digest updates into the default branch by themselves, without waiting for the tests, and take a release after 3 days. The `SAFETY` settings in both files override every one of these: a pull request only, a release at least 7 days old, opened on Monday mornings. The default branches are protected too, so that a missed override still cannot merge anything. To set up a repository of your own the same way:

1. Protect its default branch (Settings → Branches → Add a protection rule): pushes and merges allowed for its maintainers only, which leaves the bot out.
2. Create the label `dependencies` (Issues → Labels). Renovate puts it on its pull requests, but does not create it on Forgejo.
3. Give `renovate-bot` write access: in the organization, a team with Write permission on the repositories (Teams → New team), with `renovate-bot` as its member.

Its first run opens the **Dependency Dashboard** issue: what waits for its age or its day, what a rule disables, with a box to open any of them now. Elsewhere, the same files work with Renovate's hosted app on GitHub and GitLab, or Renovate run on a schedule; Renovate's pull requests must open where the repository lives, never on a mirror, whose next sync would delete them.

---

## Where Molecule runs

The [Molecule tests](#7-molecule-role-tests) are the only heavy part of CI. All 26 scenarios take about ten hours of runner time and pull about 25 GB of images and packages. A hosted plan of, say, 2,000 minutes and 20 GB of downloads a month covers three such runs at most, and most hosted runners cannot run them at all: every scenario needs privileged containers that run systemd, several run Docker or Podman inside those, and the wireguard scenario needs a kernel module on the runner. So Molecule runs on **a runner of your own**, and the forge's runners only when you ask for it by hand. A public repository on GitHub, or a public GitHub mirror of one kept elsewhere, is the exception: GitHub's standard runners cost it nothing and can run every scenario ([On GitHub's runners](#on-githubs-runners-for-a-public-repository)).

- **On every push to `main`/`master`**: the scenarios the push's changes need, on your runner. A fork or copy of this repository without a runner of its own runs no Molecule job and spends nothing. Bitbucket is the exception: its push pipelines cannot depend on a runner that may not exist, so there you start the `molecule-own-runner` pipeline by hand or on a schedule.
- **By hand, on any branch** (a branch to be merged, or `main` to re-run everything): the scenarios you name, `all`, or `changed`, on your runner or, with a warning, on the forge's.
- **Never on pull requests**: a pull request runs the CI files from its own branch, which its author wrote, and your runner must not run a stranger's code ([Keeping your runner safe](#keeping-your-runner-safe)). Review a PR, then start Molecule on its branch by hand.

Each push gets its own run, and runs wait for each other rather than cancel each other: a cancelled run's changes would go untested, since the next push compares only with its own previous commit.

### Which scenarios a push runs

[`ci/molecule-ci.py`](molecule-ci.py) maps each changed file to the scenarios that run it, and prints why. A role's files select the scenarios that run that role, directly or through another role; a scenario's own files select it and the scenarios that reuse them; a sample selects the scenarios that deploy it. `roles/common/` , `playbook.yml` and the toolchain pins select every scenario, as does any file the script doesn't recognise, so nothing is skipped by mistake. Documentation, the lint checks and Packer select none. Replayed over the 66 commits of November 2026, it would have run 874 scenarios instead of 1,386: half the commits changed `roles/common/` or `playbook.yml` , which every scenario runs.

`changed` compares, in this order: a push's previous head with the new one; a branch with the point where it left the default branch; on the default branch itself, the commits of the last 24 hours (what a nightly schedule wants). Run it yourself before pushing:

```bash
python3 ci/molecule-ci.py select changed
```

Each CI job then runs [`ci/molecule-run.sh`](molecule-run.sh) `<scenario>`. It checks Docker and that no container of the scenario exists yet (on a runner that is also a workstation, those would be someone's own Molecule run, which the job would take over and destroy), installs the pinned tools into a virtualenv of the job's own, runs `molecule test` with Molecule's state in a directory of the job's own, and deletes both afterwards. A failed test says only that a service failed to start, so the job keeps the containers until it has printed why, in collapsed sections of its log (`ci/molecule-ci.py diagnose`): the units that failed in each container (still failed, or restarted since) with their journals, the project accounts' user units that failed with theirs, the journal's last lines, and the runner's user-namespace settings, with the kernel's AppArmor refusals on GitHub's own runners only (a runner of your own may be someone's workstation, and a public repository's logs are public). Then it destroys them, as it does after a pass. A cancelled job cleans up too: when the runner kills it outright (forgejo-runner does, with no chance to run a clean-up step), a watcher the job started in a session of its own ends the job's remaining processes and removes the scenario's containers and networks. It finds the processes by the job's own random work directory, nothing wider. Each job records itself in `~/.cache/molecule-ci/<scenario>.owner` , and the watcher logs to `<scenario>.watch.log` beside it. The test containers' anonymous volumes go with the containers (`keep_volumes: false` in every scenario's `molecule.yml`), so the runner's disk does not fill up; the images stay, so your runner downloads each one once, not once per job.

### Setting up your own runner

**The machine:** Linux, ideally a virtual machine that does nothing else ([Keeping your runner safe](#keeping-your-runner-safe)), with:

- Docker, and the runner's account in the `docker` group (Molecule starts its test machines as containers)
- Python 3.12 or later with `venv` (Debian and Ubuntu: `python3-venv`), and git
- Node.js on Forgejo and Gitea, whose runners run `actions/checkout` and `actions/cache` with the machine's own `node`
- about 8 GB of RAM per job it runs at once, and about 50 GB of disk for the images
- the `wireguard` kernel module, for the wireguard scenario
- internet access (packages, images, the Suricata rules)

Let it run **one job at a time** unless it has the RAM for more. Then, on your forge:

| Forge | Register the runner | Tell the CI files its name |
|---|---|---|
| Forgejo, Gitea | For this repository only (Repository settings → Actions → Runners → Create new runner gives the registration token), with the label `molecule:host` ("host": jobs run directly on the machine and use its Docker, as Molecule does when you run it yourself). In its `config.yaml` , `capacity: 1` . | Repository settings → Actions → Variables: `MOLECULE_RUNNER` = `molecule` |
| GitHub | Settings → Actions → Runners → New self-hosted runner (Linux), with the extra label `molecule` | Settings → Secrets and variables → Actions → Variables: `MOLECULE_RUNNER` = `molecule` |
| GitLab | `gitlab-runner register` with the **shell** executor and the tag `molecule`; untick "Run untagged jobs". In its `config.toml` , `concurrent = 1` . | Settings → CI/CD → Variables: `MOLECULE_RUNNER` = `molecule` |
| Bitbucket | Repository settings → Runners → Add runner → **Linux Shell**, with the custom label `molecule` | Nothing: the `molecule-own-runner` pipeline asks for that label. Run it from Pipelines → Run pipeline, or schedule it (Repository settings → Pipelines → Schedules, branch `main`): nightly with the default `changed` tests the day's commits. |

Push a commit that changes one role (or start Molecule by hand with one scenario's name) and check that the job ran on your runner.

### On GitHub's runners, for a public repository

A public repository pays nothing for GitHub's standard runners and has no monthly allowance to use up ([GitHub's runner reference 🡽](https://docs.github.com/en/actions/reference/runners/github-hosted-runners)). Each job gets a virtual machine of its own (4 CPUs, 16 GB of RAM), whose Docker starts the privileged containers the scenarios need. So such a repository can run Molecule on every push without a runner of its own, and without your machine's CPU or bandwidth:

1. Settings → Secrets and variables → Actions → Variables: `MOLECULE_RUNNER` = `ubuntu-latest`.
2. Push a commit that changes one role, and check its job under Actions.

GitHub leaves about 14 GB of the machine's disk free, too little for some scenarios, so the job first deletes the toolchains GitHub preinstalls (about 30 GB), which Molecule never uses. The machine is discarded after the job, so nothing from one job stays for the next. Pull requests still run no Molecule job: start one by hand on a pull request's branch once you have read its changes, since a pull request can change what the job runs.

Two scenarios depend on the kernel of the machine that runs their containers. The wireguard scenario needs the `wireguard` module, and the strongswan scenario needs XFRM interfaces. GitHub does not list its runners' kernel features. Start both by hand once (`runner` = `own`, scenarios `wireguard strongswan`) before you rely on them there.

#### A mirror on GitHub

A repository kept on another forge can push a copy of itself to GitHub after every push, and the copy runs these workflows. On Forgejo (Codefloe, Codeberg), following [Forgejo's push mirrors 🡽](https://forgejo.org/docs/latest/user/repo-mirror/):

1. On GitHub, create an empty public repository (no README, licence or `.gitignore`). Turn off its Issues, Wiki and Projects, and say in its description where the repository lives, so that contributions go there.
2. On the forge: Repository settings → Mirror settings → add a push mirror with the GitHub repository's SSH address (`git@github.com:<owner>/<repository>.git`). Tick **Use SSH authentication** (it can only be chosen when the mirror is created) and **Sync when new commits are pushed**. Forgejo makes a key pair and shows its public key.
3. On GitHub: the repository's Settings → Deploy keys → add that key with **Allow write access**. A deploy key opens that one repository only and never expires, unlike a personal access token.
4. Leave the **branch filter** empty. The mirror then pushes with `git push --mirror`: every branch, so you can start Molecule on one before merging it, and it deletes every GitHub branch the forge does not have. That is why this repository has no Dependabot, whose pull requests would be branches on GitHub, closed at the next sync. Renovate runs against the forge instead, and its pull requests open there ([`renovate.json5`](../renovate.json5)).
5. Set `MOLECULE_RUNNER` on GitHub as above. Leave it unset on the forge if its hosted runners cannot start privileged containers (Codefloe's cannot).

Merge nothing on GitHub: each sync is a forced push, which overwrites it. The lint job then runs on both forges after each push, about 5 minutes on each. If the forge's allowance is tight, disable the workflow there (Actions → the workflow → Disable workflow). The cost is that pull requests opened on the forge then show no lint result.

### Running on the forge's runners

> [!WARNING]
> A hosted run spends your CI allowance: roughly 30 minutes and 1 GB of downloads per scenario, ten hours and 25 GB for all 26. Most hosted Forgejo and Gitea runners cannot start the privileged containers the scenarios need; the job then stops within a few minutes at `molecule create`. Name the few scenarios you need rather than `all`. A public repository on GitHub has no allowance to spend: [run them on every push](#on-githubs-runners-for-a-public-repository) instead.

| Forge | How |
|---|---|
| Forgejo, Gitea, GitHub | Actions → **Molecule role tests** → Run workflow: `runner` = `hosted`, the scenarios, and tick `hosted_confirmed` (without it the run stops, saying why). If your forge's hosted runners are not labelled `ubuntu-latest` , set the variable `MOLECULE_HOSTED_RUNNER` to their label. |
| GitLab | Build → Pipelines → Run pipeline: `MOLECULE_WHERE` = `hosted`, `MOLECULE_HOSTED_CONFIRMED` = `yes`, and `MOLECULE_SCENARIOS` naming the scenarios or `all` (`changed` needs your own runner). GitLab's shared runners can run Docker-in-Docker. All 26 scenario jobs start; the ones you didn't name end within a minute, but each still starts a machine. |
| Bitbucket | Not possible: Bitbucket Cloud's runners refuse privileged containers, so every scenario would fail. Use your own runner. |

### Keeping your runner safe

A CI runner runs whatever the CI files say, as its own account, and that account is in the `docker` group, which is the same as root on that machine (anyone who can start containers can mount the host's disk). So:

- **Run it on a machine that holds nothing else**: a virtual machine you could wipe, not your workstation, not a server with deployments or secrets on it, and with no SSH keys, cloud tokens or vault passwords in the runner's account.
- **Never let it run pull requests from outside.** The CI files here never send pull request jobs to it, but a pull request can change the CI files themselves, and its own copy is what the forge runs for it. Make your forge ask before running workflows from outside contributors' pull requests (GitHub: Settings → Actions → General → "Require approval for all external contributors"; on Forgejo, Gitea and Bitbucket, check how your version handles workflows from forks), and read a pull request's changes to `.forgejo/`, `.gitea/`, `.github/`, `.gitlab-ci.yml` or `bitbucket-pipelines.yml` before approving it. GitLab runs a fork's merge request pipeline in the fork's own project, on the fork's runners, unless you run it in yours. On GitLab you can also mark the runner **protected**, so that it runs pipelines of protected branches only (manual runs on other branches then need the hosted variant).
- **Register it for this repository only**, not for an organisation or the whole instance, so other repositories cannot send it jobs.
- **Keep it updated**, like any machine that runs downloaded code, and clean old images now and then (`docker image prune -a --filter until=720h` removes those unused for 30 days; on a machine that runs nothing else, that is only Molecule's).

