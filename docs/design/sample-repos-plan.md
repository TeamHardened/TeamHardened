# Plan: each sample project in a repository of its own

**Status:** steps 1 and 2 done (2026-12-16); step 3, the tests, in progress.

## 1. Goal

Each sample under `samples/` becomes a repository of its own under the TeamHardened organization on Codefloe. Each is a **hardening baseline that stands on its own**: anyone running BunkerWeb can use it without this playbook. Its README points to TeamHardened for the full host design, but nothing in it depends on the playbook. This repository includes each one as a **git submodule** at the same path (`samples/<name>`), pinned to a tagged version. A sample's repository is updated as the sample is hardened further, and this repository bumps its pin when it wants the new version.

Decided (2026-12-16):
- One repository per directory under `samples/`: 9 repositories. `monitoring` keeps its three services, which share a README and `compose.all.yml` and change together; `honeypot` keeps its two.
- Each repository keeps its history from this one, including the time some samples lived under `docs/<name>/`.
- Hosts get a sample as now: the playbook copies it from the checked-out submodule on the control node. Hosts never reach Codefloe for it.
- The repositories are created through Codefloe's API, with a token the user provides in a file.

## 2. The repositories

| Directory | Repository | Holds |
|---|---|---|
| `samples/honeypot` | `TeamHardened/honeypot` | Cowrie and OpenCanary |
| `samples/infisical` | `TeamHardened/infisical` | Infisical, with PostgreSQL and Redis |
| `samples/mattermost` | `TeamHardened/mattermost` | Mattermost, with PostgreSQL |
| `samples/monitoring` | `TeamHardened/monitoring` | Prometheus, Alertmanager, Grafana |
| `samples/rest-server-backup` | `TeamHardened/rest-server-backup` | restic's REST server and its pruner |
| `samples/sftp-backup` | `TeamHardened/sftp-backup` | an SFTP backup target |
| `samples/syslog-collector` | `TeamHardened/syslog-collector` | the central syslog collector and its mailer |
| `samples/wazuh-server` | `TeamHardened/wazuh-server` | the Wazuh manager, indexer and dashboard |
| `samples/wordpress` | `TeamHardened/wordpress` | WordPress and MariaDB |

Each repository gets:
- The sample's files at its root, and its history.
- `LICENSE`: Apache 2.0, as here.
- A README that opens with what the sample is and how to run it with any BunkerWeb (Compose, the BunkerWeb template), then a section on TeamHardened. Links that pointed into this repository become absolute links to it.
- `CHANGELOG.md`, with one dated entry per version.
- Annotated version tags (`v1.0.0` first), which are what this repository pins.

## 3. What depends on the playbook today, and what changes

Most ties are links in the READMEs, which become absolute. These are the others:

| Tie | Change |
|---|---|
| `samples/syslog-collector/host-alert-mail.py` is a symlink to `roles/logging/files/host-alert-mail.py`: the collector mails alerts with the same script the hosts use | The sample's repository holds a copy. A CI check here fails when the submodule's copy and the role's differ, so a change to one is carried to the other. |
| The projects role copied every file under `samples/<name>` to the host | **Replaced (§8):** hosts clone a sample from its repository's URL like any project, so a fork replaces it by URL alone. |
| `monitoring_server` reads `samples/monitoring` directly (its configuration templates and the bundle) | Unchanged: the submodule is at the same path. |
| The playbook needs the sample's files on the control node | Only a monitoring host's run does now (§8); its pre-task stops the run when `samples/monitoring` isn't checked out, with the command that fetches it. |
| `ci/check-image-digests.sh` reads the monitoring samples' Compose files | Unchanged, once CI checks out submodules. |
| The WordPress sample's installer is completed by the projects role (the admin from `admin_users`, a generated password) | Detected from the Compose file's mount of `install.php`, so a fork keeps it (§8). Standalone, the README's "With BunkerWeb elsewhere" steps already say to finish the installer straight away, or to run `install.php` as the playbook does. |
| The honeypot's alerts come from the projects role's log alerts | Standalone, the README says what to watch; the alerting is TeamHardened's. |
| `.gitignore` here lists `samples/wazuh-server/config/certs/`, and `docs/*/.env` (which never covered `samples/`) | Each repository's `.gitignore` lists the secret files its README has you create: `.env` (infisical, mattermost, wazuh-server, syslog-collector), `config/certs/` (wazuh-server), `alert-mail.conf` and `tls/` (syslog-collector). |
| `roles/common/defaults/main/resources.yml` keys resources by sample path | Keyed by the repository's name (`wordpress`), which a fork usually keeps (§8). |

Nothing found stops a sample from working without the playbook:
- **The four web samples** (infisical, mattermost, wazuh-server and wordpress) carry a BunkerWeb template (`template.json`, BunkerWeb's community template format), so any BunkerWeb can import it. WordPress's README already has the steps ("With BunkerWeb elsewhere"); the other three get the same section.
- **The other five** aren't websites and don't sit behind BunkerWeb: the honeypot, the monitoring services, the two backup targets and the syslog collector. Standalone they run on any Docker or Podman host. Their READMEs say how; sftp-backup and syslog-collector don't yet, and get that section.

## 4. Pinning and bumping

- `.gitmodules` names each repository by its HTTPS address, so anyone can clone without a Codefloe account. Pushing to them goes over HTTPS with a Codefloe token (the SSH deploy key of this repository is bound to it alone and cannot push to the others).
- **A pin is a tagged commit.** `ci/check-samples.py` fails when a submodule's commit is not an annotated `v*` tag in its repository; it also checks the syslog collector's mailer copy.
- **Bumping:** in the sample's repository, commit, add a CHANGELOG entry, and tag. Then here: `git -C samples/<name> fetch --tags && git -C samples/<name> checkout v1.1.0`, commit the new pin with a CHANGELOG entry when it changes what a host runs, and test as for any change to the sample.
- A change that spans the playbook and a sample (as the monitoring work did) is a version of the sample first, then a commit here that bumps the pin and changes the role together.

## 5. Cloning and CI

- Cloning: `git clone --recurse-submodules`. An existing clone: `git submodule update --init`. The README's quick start, CLAUDE.md and `ci/README.md` say so.
- Each CI system checks out submodules: Forgejo and GitHub Actions (`submodules: true`), GitLab (`GIT_SUBMODULE_STRATEGY: recursive`), Bitbucket (a `git submodule update --init` step).
- `ci/check-doc-links.py` follows links into the submodules, as now, so a sample README that's renamed or moved breaks the check here at the bump.
- `ci/molecule-ci.py` reads a bumped pin (the gitlink `samples/<name>`, the one path a bump changes) as a change to that sample, and selects the scenarios that deploy it.
- The Molecule scenarios that run a sample (first_site, honeypot, monitoring_samples, monitoring_server) clone it from a bare repository built from the submodule's pin (`molecule/first_site/sample-repos.yml`), through the real URL (§8).

## 6. Steps

1. **The repositories** (done; infisical, mattermost and wazuh-server are at `v1.0.1` and syslog-collector at `v1.0.2`, which added each `.gitignore`): extract each sample's history (`git filter-repo`, following `docs/<name>/` and `samples/<name>/`), add `LICENSE`, `CHANGELOG.md` and the standalone README, create the repository through the API, push, and tag `v1.0.0`.
2. **This repository** (done): replace each directory with its submodule at `v1.0.0`; the copy's exclusions, the pre-task check, the pin check and the mailer check; CI checkouts; the docs (README, CLAUDE.md, `ci/README.md`, `samples/README.md`, CHANGELOG).
3. **Tests:** the Molecule scenarios above, `ci/check-doc-links.py`, the digest check, and one lab run of a host with the WordPress sample.

## 7. Trade-offs

- **Two places to change.** A sample change is now a commit and a tag there, and a bump here. That's the point of the pin, and also its cost.
- **One more step to clone.** A clone without `--recurse-submodules` has empty sample directories; the pre-task check and the docs say what to run.
- **Trust.** The playbook now trusts nine more repositories. The pin is a commit hash, so a changed tag doesn't change what's checked out here; a bump is a reviewed commit.
- **Following a default branch.** A host that names a sample with no `branch` takes each release the sample publishes, through the checked update, without a playbook run. That's what a maintained baseline should do, and the update's checks, backup and rollback guard it; an admin who wants releases to wait for a reviewed bump holds a tag (`branch: v1.0.1`), and the run warns when that tag is older than the playbook's pin.

## 8. Hosts clone the samples (revision, 2026-12-16)

Copying a sample from the playbook tied each host to this repository's checkout: replacing a sample with a fork, or with another BunkerWeb template project, meant a different kind of `projects` entry. So hosts clone the samples like any project:

- **Naming.** A `projects` entry names a sample by its repository's full URL (`repo: https://codefloe.com/TeamHardened/wordpress.git`). The first-run prompt and the profiles write it; `samples_repo_base` sets the prefix they use, for a mirror or a fork's group. A `samples/` path is refused.
- **Following.** No `branch`: the repository's default branch (`HEAD`, main or master); a branch name follows it; a tag holds a release. The clone uses `version: HEAD`, and projectctl fetches `origin HEAD` and peels an annotated tag to its commit (`FETCH_HEAD^{commit}`), so a tag is not mistaken for a new commit on every update.
- **Several services in one repository** (honeypot, monitoring): the whole repository is cloned and `compose_file` names the service's file in its directory (`cowrie/docker-compose.yml`); Compose resolves relative paths from that file's directory.
- **Nothing keys on a name or path.** The WordPress installer runs for a project whose Compose file mounts `install.php` at the sample's path, and its waf and secrets are checked before anything starts; resource estimates use the repository's name.
- **The pin still matters.** `samples_pinned` (`roles/common/vars/main.yml`) names each submodule's release and `ci/check-samples.py` keeps the two equal. The monitoring server stays on it, because its role renders the configuration from the submodule's files (`monitoring_server_repo_branch` names another); every run warns about an entry holding one of these repositories at an older tag.
- **Egress.** Clones and updates run as root over HTTPS, which egress filtering already allows (`package_repos`).
