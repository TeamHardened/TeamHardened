# Sample projects

Compose projects to start from: each directory holds a `docker-compose.yml`, the files it mounts, and a README that explains its hardening and how to run it. A sample served through the WAF is also a [BunkerWeb template 🡽](https://github.com/bunkerity/bunkerweb-templates): its `template.json` holds the site's WAF settings, which the host applies under the rules of a project's labels, and which import into any BunkerWeb's web UI. Name one in a `projects` entry by its path (`repo: samples/<name>`, or `samples/monitoring/<service>` for one of the monitoring three), and the playbook copies it from itself and runs it as a project, rootless, in its own account. Once you change it, copy it into a Git repository of your own and give that repository's URL instead. The [projects role](../roles/projects/README.md) explains both.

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
