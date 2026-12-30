# Sample projects

Compose projects to start from, each a repository of its own: each directory holds a `docker-compose.yml`, the files it mounts, and a README that explains its hardening and how to run it. A sample served through the WAF is also a [BunkerWeb template 🡽](https://github.com/bunkerity/bunkerweb-templates): its `template.json` holds the site's WAF settings, which the host applies under the rules of a project's labels, and which import into any BunkerWeb's web UI. Name one in a `projects` entry by its repository's URL, and the host clones it and runs it as a project, rootless, in its own account, like any other:

```yaml
projects:
  - name: blog
    repo: https://codefloe.com/TeamHardened/wordpress.git
    secrets: [db_password, admin_password]
    egress_ports: [{port: 443, proto: tcp, dest: any, comment: HTTPS}]
    waf: {server_names: [blog.example.org], upstream_port: 20001}
```

With no `branch`, the host follows the sample's default branch: each fix the sample releases reaches it through the [checked update](../roles/projects/README.md), backed up and rolled back if it fails. `branch: v1.0.0` holds it at that release instead, and every run [warns](../playbook.yml#L1887 "§doc playbook.samples-older") while that is older than the release this playbook pins. A sample with several services in directories of their own (honeypot, monitoring) names one with `compose_file: cowrie/docker-compose.yml`. To change a sample, fork its repository (or copy it into one of your own) and give that repository's URL instead: nothing else changes, and a fork of the WordPress sample keeps its [installer](../roles/projects/tasks/samples.yml#L8 "§doc projects.wordpress-install").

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
| [timescaledb](timescaledb/README.md) | TimescaleDB (PostgreSQL) for measurements, with a writer that may only insert, a read-only reader for Grafana, retention and daily dumps | the hardened host, or the monitoring host beside Grafana | no |

A separate server can itself be a host this playbook provisions, running the sample as one of its projects; each README says how. The samples not yet tested as projects are written for Docker: on such a host, set `container_platform: docker` for it, or check the stack against [Writing Compose files for a rootless host](../roles/projects/README.md#writing-compose-files-for-a-rootless-host) first.

## Each sample is its own repository

Only some samples are here as submodules: WordPress, as a popular example of a web service, and those that secure and manage the servers or that the playbook is tested with (the honeypot, backups, monitoring, logs, Wazuh, secrets, the chat for alerts, and TimescaleDB, which the monitoring server's tests chart). The others live only in their own repositories, released and pinned there, and a host clones them by URL the same way:

- [Node-RED 🡽](https://codefloe.com/TeamHardened/node-red): a network monitor that pings LAN segments and each WAN, polls and receives SNMPv3, reads Modbus TCP devices such as a UPS or a heat pump (writing off unless the administrator allows it), and stores LoRaWAN readings in the TimescaleDB sample, with the editor locked down.
- [ChirpStack 🡽](https://codefloe.com/TeamHardened/chirpstack): a fork of chirpstack-docker, a LoRaWAN network server whose broker needs a login per client, with no default web login and no database superuser.
- [Keycloak 🡽](https://codefloe.com/TeamHardened/keycloak): single sign-on for a site's people, passed on to Google, Microsoft or any OpenID Connect provider, with a local password and one-time code for the people you choose, for when that provider cannot be reached; and the sign-on proxy for the WAF's `sign_in`. Grafana signs in through it with `monitoring_grafana_sign_in`.
- [Headscale 🡽](https://codefloe.com/TeamHardened/headscale): your own tailnet's control server and relay, which keeps working while the internet is down, behind the WAF; with the policy kept in the deployment and checked before use, an alert on every change to who may reach what, and a probe that tries from an ordinary member's device the ports no member may reach.
- [i2pd 🡽](https://codefloe.com/TeamHardened/i2pd): an I2P router that relays for the network (or, hidden, only uses it), publishes chosen projects as I2P sites and gives linked projects a proxy to I2P sites only, with its console behind a password on loopback. Its transit port is given in the project's entry ([values for the Compose file](../roles/projects/README.md#values-for-the-compose-file)).
- [mullvad-egress 🡽](https://codefloe.com/TeamHardened/mullvad-egress): Mullvad's VPN daemon with a SOCKS5 proxy for linked projects, so what they fetch leaves from Mullvad's servers (multihop, DAITA, quantum-resistant keys), and nothing leaves while the tunnel is down. Its account number comes from the vault ([secrets from the vault](../roles/projects/README.md#secrets-from-the-vault)); Mullvad is a paid service ([NON_FOSS.md](../NON_FOSS.md)).

Reticulum has no sample: its license is not an open-source one, and its author regards machine-written guides derived from its documentation as a breach of it. [Its manual 🡽](https://reticulum.network/manual/) explains running a node.

Each directory here is a git submodule: a repository of its own under [TeamHardened on Codefloe 🡽](https://codefloe.com/TeamHardened), with its own license, CHANGELOG and released versions, so it also serves as a hardened starting point on any Compose host, with or without this playbook. [`samples_pinned`](../roles/common/vars/main.yml#L738 "§doc samples.pinned") names the release each submodule is pinned to, the one this playbook was tested with; `git submodule status` shows the same. [`samples_repo_base`](../roles/common/defaults/main/projects.yml#L99 "§doc projects.samples-base") is where the repositories are, for the first run's prompt and the monitoring server: point it at a mirror or your fork's group.

Hosts never need the submodules: they clone the samples' repositories. The control node does for a monitoring host, so clone the playbook with them (`git clone --recurse-submodules`) or fetch them in a clone you already have (`git submodule update --init`); a monitoring host's run [stops before it changes anything](../playbook.yml#L1865 "§doc playbook.samples-checked-out") without them.

Two ties remain between a sample and the playbook:

- The monitoring_server role builds its Prometheus, Alertmanager and Grafana projects from the [monitoring sample](monitoring/README.md): the hosts clone its repository at the release this playbook pins (unless [`monitoring_server_repo_branch`](../roles/common/defaults/main/monitoring.yml#L66 "§doc mon.repo-setting") names another), and the role writes their configuration from the submodule's files, the same release.
- The [syslog collector](syslog-collector/README.md) carries a copy of the hosts' alert mailer (`roles/logging/files/host-alert-mail.py`), so it can email alerts on their behalf. A change to one needs the same change in the other: CI fails while they differ.

### Changing a sample

1. In the sample's repository: commit the change, add an entry to its `CHANGELOG.md`, tag the commit with an annotated tag (`git tag -a v1.2.0 -m v1.2.0`) and push both. A newer image arrives there as a Renovate pull request ([`ci/renovate-samples.json5`](../ci/renovate-samples.json5)): merging it is such a change.
2. Here, move the pin to that tag, set the same tag in `samples_pinned`, and commit both:

   ```bash
   git -C samples/<name> fetch --tags
   git -C samples/<name> checkout v1.2.0
   git add samples/<name> roles/common/vars/main.yml
   ```

3. Add an entry to this repository's CHANGELOG when the new version changes what a host runs.

CI's [`check-samples.py`](../ci/check-samples.py) fails when a pin is not a released tag, or `samples_pinned` names another. The Molecule scenarios that run a sample clone it from a repository built from its pin, so they test the release the playbook names.
