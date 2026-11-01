# Profile: small business

A starting point for a company's web services: a shop, a booking system, an internal wiki. A few admins, who look at the alerts weekly.

## Who it is for

A business whose servers matter to its customers and whose admins can give them some regular time, but not a security team's. It expects the internet's background of automated attacks, and some attackers who choose it on purpose (a disgruntled customer, a criminal group looking for data to ransom), using known techniques rather than new ones.

## What it protects against

Everything the playbook [does by default](../../../README.md#security-measures) applies, plus what this profile's [settings.yml](group_vars/all/settings.yml) changes:

| Threat | What this profile does |
|---|---|
| A known vulnerability, left unpatched | Updates install every night, and the server reboots itself at 04:00 when one needs it |
| sshd attacked from the internet (guessing, or its next vulnerability) | Admins reach SSH only over [Tailscale](../../../roles/tailscale/README.md); the public port is [closed](../../../roles/firewall/README.md#ssh-only-over-the-vpn) (steps 1–2) |
| Addresses already known for attacking | [CrowdSec](../../../roles/crowdsec/README.md) blocks them |
| An attack the logs alone would miss | [Suricata](../../../roles/ids/README.md) watches the network traffic itself |
| A compromised project calling out | Each project's outbound traffic is limited to the ports it lists (`egress_ports`; the default on rootless hosts) |
| An intruder erasing their tracks | Logs copied to a collector of your own (step 4) |
| Losing data to a mistake, a failed disk or ransomware | Nightly backups off the server, and a restore you test each month (step 3) |
| Trouble noticed only when customers call | Monitoring with alerts on CPU, memory, disk and failed services (step 5) |

## What it costs

A weekly hour: reading the digests and alerts, checking monitoring, and once a month restoring a file from backup. Suricata and CrowdSec together use roughly 500 MB to 1 GB of memory; size the server for it. Tailscale has a free plan for a few users; it is run by a company you then rely on for coordination (or run your own coordination server, [Headscale 🡽](https://headscale.net/)).

## What it leaves out

- **Hardware security keys** and **host-wide outbound filtering**: the [high-assurance profile](../high-assurance/README.md) adds them, with the review work they bring.
- **Falco and Wazuh**: more detection, but more alerts to read than a weekly look can handle.
- **Backups the server cannot delete.** An intruder with root can delete the backups too; the high-assurance profile explains append-only repositories.
- **Protection from a determined, skilled attacker.** No setting stops a new vulnerability or a compromised provider; this profile makes an attack costlier and more likely to be seen.

## How to start

```bash
cp -r inventories/profiles/small-business inventories/production
ansible-playbook playbook.yml -i inventories/production -u root -k
```

The first run asks for your server, checks its SSH host key with you, writes `hosts.yml`, and asks the questions every first run asks (your admin account, the alert email and its relay, the host name of its [WordPress site](../../../samples/wordpress/README.md)). It ends with your next steps: each admin logs in once to set up TOTP.

## After the first run

Each step is a commented block in `settings.yml`: add the secret it names to `secrets.yml` (`ansible-vault edit inventories/production/group_vars/all/secrets.yml`; every secret is in [vault/secrets.yml.example](../../../vault/secrets.yml.example)), uncomment it, and run the playbook again.

1. **Tailscale.** Create an auth key in your tailnet's admin console (`vault_tailscale_authkey`) and turn Tailscale on. Install Tailscale on each admin's computer.
2. **SSH only over Tailscale.** Set `ansible_host` in `hosts.yml` to the server's Tailscale address, check that you can log in through it, then close the public port. The playbook refuses to close it while your own run still comes in over the public address. Keep your provider's web console login at hand: it is the way back in if Tailscale ever fails.
3. **Backups**, then the monthly restore test: restore a few files into a scratch directory and compare them ([roles/backup/README.md](../../../roles/backup/README.md)). A backup never restored is a hope, not a backup.
4. **Remote logs**, to a collector you run on another machine ([samples/syslog-collector](../../../samples/syslog-collector/README.md)).
5. **Monitoring**: one host in a `[monitoring_server]` group runs Prometheus, Alertmanager and Grafana for all ([roles/monitoring_server/README.md](../../../roles/monitoring_server/README.md)).
