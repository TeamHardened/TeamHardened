# Profile: high assurance

A starting point for servers that skilled, patient attackers are likely to target: a newsroom's or an NGO's, a critical supplier's, anyone whose data a state or a well-funded group would want. Changes are planned and reviewed, and someone reads the alerts every day.

## Who it is for

An organization that must assume it is a target. Its attackers may spend weeks on it, phish its admins, buy or find vulnerabilities nobody has patched yet, and come back after being thrown out. Such attacks cannot be ruled out by any server configuration; this profile is about making them expensive, noticing them early, and being able to recover.

## What it protects against

Everything the playbook [does by default](../../../README.md#security-measures) applies, plus what this profile's [settings.yml](group_vars/all/settings.yml) changes:

| Threat | What this profile does |
|---|---|
| An admin's key stolen from their laptop, or phished | Logins with [hardware security keys only](../../../roles/ssh/README.md): the private key never leaves the device, and each login needs a touch. The run refuses an admin whose key is of another type rather than lock them out |
| sshd attacked from the internet, including with an unpatched flaw | No public SSH port: admins come in over [WireGuard](../../../roles/wireguard/README.md) only, which drops every packet not signed by a known key ([SSH only over the VPN](../../../roles/firewall/README.md#ssh-only-over-the-vpn), steps 1–2) |
| A compromised server calling out, or sending data away | [Outbound traffic denied](../../../roles/firewall/README.md) except what each feature needs, for the host and for every project |
| An intrusion that leaves few traces in the logs | [Falco](../../../roles/falco/README.md) watches every process and file the kernel sees, [Suricata](../../../roles/ids/README.md) the network traffic, [CrowdSec](../../../roles/crowdsec/README.md) the logs; audit rules are locked until reboot (the default) |
| An intruder erasing their tracks | Logs copied over mutual TLS to a collector on another machine, which this server can send to but not log in to (step 3); [Wazuh](../../../roles/wazuh_agent/README.md) correlates across hosts (step 4) |
| Ransomware, or an intruder deleting the backups | Backups to an append-only repository (step 5): this server can add to it, never delete |
| An update that breaks something, or an image swapped upstream | Reboots and container image updates happen in a planned, watched window (below), not by themselves |

## Backups the server cannot delete

With an ordinary repository, the credentials on the server can also delete the backups, so an intruder with root can destroy them before encrypting the data. An append-only repository refuses that: [rest-server 🡽](https://github.com/restic/rest-server) started with `--append-only`, on a machine of your own, or an S3 bucket with Object Lock. Old snapshots are then pruned from that trusted machine, never from this server. The [backup role](../../../roles/backup/README.md#trade-offs) explains the trade-off; it does not set the repository up for you.

## What it costs

A daily look at the alerts, and a monthly maintenance window: reboot for the kernel updates installed since, update container images on purpose (each project with `update_enabled: false` in its entry, then run its update by hand), and review what changed. Each admin needs a hardware key, and a spare kept safe: a lost key locks its admin out until another superuser swaps in the spare's public key, so have more than one superuser. Falco, Suricata and CrowdSec together need about 1.5 GB of memory. Outbound filtering will block things you did not know the server did: expect to add entries to `firewall_egress_allowlist` at first.

Raise the WAF's strictness for each site, too: paranoia level 2 in its `waf.settings` (`CUSTOM_CONF_MODSEC_CRS_PARANOIA`, [roles/bunkerweb/README.md](../../../roles/bunkerweb/README.md)), after watching its false positives for a while.

## What it leaves out, and what else you need

No server configuration is enough against this threat model. It also needs:

- **Hosting you trust.** Whoever runs the hypervisor can read the server's memory and disks. Choose a provider for its jurisdiction and record, or run your own hardware.
- **Hardened admin workstations.** An attacker who controls an admin's computer acts as that admin. Keep admin work on a dedicated, fully updated machine, with the hardware key.
- **An incident plan.** Who is called when Falco raises an alarm at 3 a.m., how a server is isolated, how it is rebuilt from a known-good image and the backups, and how the people affected are told. Rehearse it.
- **Trusted software.** A poisoned upstream package or image passes every check here. Pin and review what you can (`vendor_packages_update_policy: pinned`, image digests).

## How to start

Give each admin a hardware security key first, and create their SSH key on it: `ssh-keygen -t ed25519-sk`. Then:

```bash
cp -r inventories/profiles/high-assurance inventories/production
ansible-playbook playbook.yml -i inventories/production -u root -k
```

The first run asks for your server, checks its SSH host key with you, asks for its WireGuard address (10.100.0.1 by default), writes `hosts.yml`, and asks the questions every first run asks, with the host name of its [WordPress site](../../../samples/wordpress/README.md); paste the hardware key's public key (`sk-ssh-ed25519@openssh.com …`) as the admin's. It ends with your next steps: each admin logs in once to set up TOTP.

## After the first run

Each step is a commented block in `settings.yml`: add the secret it names to `secrets.yml` (`ansible-vault edit inventories/production/group_vars/all/secrets.yml`; every secret is in [vault/secrets.yml.example](../../../vault/secrets.yml.example)), uncomment it, and run the playbook again.

1. **Admin workstations in WireGuard**, each with its own key and address ([roles/wireguard/README.md](../../../roles/wireguard/README.md)).
2. **SSH only over WireGuard.** Set `ansible_host` in `hosts.yml` to the server's `wireguard_ip`, check that you can log in through the tunnel, then close the public port. The playbook refuses while your own run comes in over the public address. Keep your provider's web console login at hand: it is the way back in if WireGuard fails.
3. **Remote logs**, over mutual TLS, to a collector on another machine ([samples/syslog-collector](../../../samples/syslog-collector/README.md)).
4. **Wazuh**, with a manager you run ([samples/wazuh-server](../../../samples/wazuh-server/README.md)).
5. **Append-only backups** (above), then a restore test each month.
