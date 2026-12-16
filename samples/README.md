# Sample projects

Compose projects to start from, each a repository of its own: each directory holds a `docker-compose.yml`, the files it mounts, and a README that explains its hardening and how to run it. A sample served through the WAF is also a [BunkerWeb template 🡽](https://github.com/bunkerity/bunkerweb-templates): its `template.json` holds the site's WAF settings, which the host applies under the rules of a project's labels, and which import into any BunkerWeb's web UI. Name one in a `projects` entry by its path (`repo: samples/<name>`, or `samples/monitoring/<service>` for one of the monitoring three), and the playbook copies it from itself and runs it as a project, rootless, in its own account. Once you change it, fork its repository (or copy it into one of your own) and give that repository's URL instead. The [projects role](../roles/projects/README.md) explains both.

| Sample | What it is | Where it runs | Tested as a project |
|---|---|---|---|
| [wordpress](wordpress/README.md) | A hardened WordPress site behind the WAF, installed and claimed for you; the example profiles' first project | the hardened host | yes (`molecule/first_site`) |
| [honeypot](honeypot/README.md) | Cowrie (an SSH honeypot on the internet) and OpenCanary (a tripwire on the VPN), that send nothing out, feed CrowdSec bans and raise alerts | its own host, ideally | yes (`molecule/honeypot`) |
| [monitoring](monitoring/README.md) | Prometheus, Alertmanager and Grafana, each a project of its own, linked on loopback; or together on any Compose machine | a monitoring host | yes (`molecule/monitoring_samples`) |
| [syslog-collector](syslog-collector/README.md) | Receives the hosts' TLS-encrypted syslog, so their logs survive a host compromise | a separate log server | no |
| [rest-server-backup](rest-server-backup/README.md) | restic's REST server, append-only, so an intruder on a host cannot delete its backups; it prunes them itself | a separate machine | no |
| [sftp-backup](sftp-backup/README.md) | An SFTP backend, the alternative Restic backup destination | a separate machine | no |
| [wazuh-server](wazuh-server/README.md) | The Wazuh manager, indexer and dashboard that the `wazuh_agent` role reports to, for correlation across hosts | a dedicated server | no |
| [mattermost](mattermost/README.md) | A self-hosted chat for the webhook alerts, instead of a third-party service | the hardened host | no |
| [infisical](infisical/README.md) | A self-hosted secrets manager, instead of sharing the vault password among admins | a host of your choice | no |

A separate server can itself be a host this playbook provisions, running the sample as one of its projects; each README says how. The samples not yet tested as projects are written for Docker: on such a host, set `container_platform: docker` for it, or check the stack against [Writing Compose files for a rootless host](../roles/projects/README.md#writing-compose-files-for-a-rootless-host) first.

## Each sample is its own repository

Each directory here is a git submodule: a repository of its own under [TeamHardened on Codefloe 🡽](https://codefloe.com/TeamHardened), with its own license, CHANGELOG and released versions, so it also serves as a hardened starting point on any Compose host, with or without this playbook. This repository pins each sample to one released version (a `v*` tag), and a newer pin comes with a newer version of the playbook.

Clone the playbook with its samples, `git clone --recurse-submodules`, or fetch them in a clone you already have, `git submodule update --init`. A run whose `projects` name a sample that is not checked out [stops before it changes anything](../playbook.yml#L1760 "§doc playbook.samples-checked-out") and gives that command. `git submodule status` shows the version each sample is pinned to.

Two ties remain between a sample and the playbook:

- The monitoring_server role builds its Prometheus, Alertmanager and Grafana projects from the [monitoring sample](monitoring/README.md)'s files.
- The [syslog collector](syslog-collector/README.md) carries a copy of the hosts' alert mailer (`roles/logging/files/host-alert-mail.py`), so it can email alerts on their behalf. A change to one needs the same change in the other: CI fails while they differ.

### Changing a sample

1. In the sample's repository: commit the change, add an entry to its `CHANGELOG.md`, tag the commit with an annotated tag (`git tag -a v1.2.0 -m v1.2.0`) and push both.
2. Here, move the pin to that tag and commit it:

   ```bash
   git -C samples/<name> fetch --tags
   git -C samples/<name> checkout v1.2.0
   git add samples/<name>
   ```

3. Add an entry to this repository's CHANGELOG when the new version changes what a host runs.

CI's [`check-samples.py`](../ci/check-samples.py) fails when a pin is not a released tag.
