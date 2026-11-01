# Profile: low maintenance

A starting point for one server that looks after itself: a personal site, a club's or a family's services. One admin, a few minutes a month.

## Who it is for

Someone who will not read alerts every day and cannot take the server down for planned maintenance, but still wants it hard to break into. The attackers it expects are the ones every server on the internet meets: bots scanning for weak passwords, known vulnerabilities and misconfigured services, at scale and without a particular target in mind.

## What it protects against

Everything the playbook [does by default](../../../README.md#security-measures) applies, and this profile changes only a few [settings](group_vars/all/settings.yml):

| Threat | What this profile does |
|---|---|
| A known vulnerability, left unpatched | Updates install every night, and the server [reboots itself](../../../roles/base/README.md) at 03:30 when one needs it, so a kernel fix takes effect the same night |
| Password guessing and credential stuffing | SSH accepts keys plus a TOTP code only (the default); fail2ban bans repeat offenders |
| Addresses already known for attacking | [CrowdSec](../../../roles/crowdsec/README.md) blocks them from its community's lists, and those its own log analysis catches |
| Losing everything to a failed disk, a mistake or ransomware | Nightly backups off the server (after the first run, step 1) |

## What it costs

Little: a few emails a week (digests, update reports), a short reboot some nights, and reading an alert when one comes. CrowdSec and the scanners use a few hundred MB of memory between them.

## What it leaves out

- **ClamAV.** Its signatures take 1 to 2 GB of memory during each scan, more than a small server has to spare. rkhunter, chkrootkit and AIDE still look for tampering; turn ClamAV back on (`clamav_enabled: true`) on a server with 4 GB or more.
- **A private way in.** SSH stays on a public port, guarded by keys, TOTP and rate limits. The [small-business profile](../small-business/README.md) moves it behind Tailscale.
- **Network intrusion detection, remote logs and monitoring.** Each needs attention this profile does not assume.
- **Protection from someone who targets you in particular.** A patient attacker with a new vulnerability, or access to your hosting provider, is out of reach of any one server's settings; see the [high-assurance profile](../high-assurance/README.md) for what that takes.

## How to start

```bash
cp -r inventories/profiles/low-maintenance inventories/production
ansible-playbook playbook.yml -i inventories/production -u root -k
```

The first run asks for your server (its host name, address and SSH port), checks its SSH host key with you, and writes `hosts.yml`; then come the questions every first run asks (your admin account, the alert email and its relay, the host name of its [WordPress site](../../../samples/wordpress/README.md)). It ends with your next steps.

## After the first run

1. **Backups.** Put the restic repository password and your storage provider's keys in `secrets.yml` (`ansible-vault edit inventories/production/group_vars/all/secrets.yml`; every secret is listed in [vault/secrets.yml.example](../../../vault/secrets.yml.example)), uncomment the two backup lines in `settings.yml`, and run the playbook again. Then restore one file to check it works ([roles/backup/README.md](../../../roles/backup/README.md)).
