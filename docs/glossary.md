# Glossary

The words this project uses, each in a sentence, with a link to where it is explained. Grouped by subject; your browser's find (Ctrl+F) is the quickest way in.

## Ansible and this playbook

| Word | Meaning |
|---|---|
| Ansible | A program on your workstation that sets up servers over SSH, from files that describe how each server should be. Nothing of it is installed on the servers. |
| Playbook | The file that says what to do to which servers: [playbook.yml](../playbook.yml). |
| Role | Everything for one subject (SSH, the firewall) in one folder under `roles/`, with a README that explains it. |
| Deployment directory, inventory | Your servers (`hosts.yml`) and your settings (`settings.yml`, `secrets.yml`), in `inventories/<name>/`. It belongs in a private repository of its own ([Quick start](../README.md#quick-start)). |
| Idempotent | Running it again changes nothing that is already right. So a second run is safe, and it puts back whatever drifted. |
| Drift | A change made on the server by hand. The next run undoes it, and a dry run shows it ([MULTI_ADMIN.md](../MULTI_ADMIN.md#detecting-and-correcting-drift)). |
| Dry run, check mode | `--check --diff`: shows what a run would change, and changes nothing. |
| Tag | `--tags ssh` runs one role instead of all of them. |
| Vault, vault password | Ansible's encryption for `secrets.yml`. The vault password opens it: keep it in a password manager, never in the repository ([Secrets management](../README.md#secrets-management)). |
| Golden image | A server image with the first hardening already applied, built by [Packer](../packer/README.md). |

## Logging in

| Word | Meaning |
|---|---|
| SSH key | A pair of files: the private half stays on your computer, the public half goes on the server. Whoever holds the private half can log in, so it never leaves your computer. |
| One-time code, TOTP | A six-digit code from an app on your phone, new every 30 seconds. With the key, it makes the second factor ([ssh](../roles/ssh/README.md#proving-who-you-are-a-key-and-a-second-factor)). |
| Two-factor login, 2FA | Proving who you are with two different things, such as a key you have and a code from your phone: one stolen is not enough ([Strong authentication](../README.md#strong-authentication)). |
| Hardware security key, FIDO2 | A small USB or NFC device that holds a private key it never gives out, and asks for a touch at each use ([Tools that help](tools.md#hardware-security-keys)). |
| sudo | Runs one command as root, after your own password, and records it under your name. Nobody logs in as root. |
| Superuser, project-admin | The two kinds of admin: one may do anything through sudo, the other looks after named projects only ([users](../roles/users/README.md#two-kinds-of-administrator)). |
| Jump host | One server you log in through to reach the others, so one code serves them all ([ssh](../roles/ssh/README.md#one-code-for-every-host-a-jump-host)). |
| VPN | A private network over the internet. Admins reach SSH through it, and the public cannot ([Choosing remote access](remote-access.md)). |
| Port knocking | SSH stays closed until a secret sequence of connection attempts opens it for your address ([knockd](../roles/knockd/README.md)). |
| Onion service | An address inside the Tor network that hides where the server is ([tor](../roles/tor/README.md)). |

## The host

| Word | Meaning |
|---|---|
| Hardening | Taking away what an attacker could use: unneeded programs, open ports, weak settings ([Attack surfaces](../README.md#attack-surfaces)). |
| Kernel settings, sysctl | Switches in the core of Linux, such as whether other users may see a program's memory ([base](../roles/base/README.md#kernel-settings)). |
| SELinux, AppArmor | Rules about what each program may touch, which hold even when it runs as root ([base](../roles/base/README.md#selinux-or-apparmor-always-enforcing)). |
| Firewall, UFW | Decides which connections may reach the server. Here, anything not listed is refused ([firewall](../roles/firewall/README.md#default-deny-inbound-policy)). |
| Egress filtering | Limits on the connections the server starts itself, so malware cannot call home ([firewall](../roles/firewall/README.md#egress-filtering)). |
| Automatic updates | Security fixes installed every night without anyone logging in ([Keeping up with security fixes](security-updates.md)). |
| Audit log, auditd | The kernel's record of sensitive actions, such as a change to the list of admins ([auditd](../roles/auditd/README.md)). |
| File integrity, AIDE | A fingerprint of every system file, compared every night, so a changed program is noticed ([security_scanning](../roles/security_scanning/README.md#aide-cryptographic-file-integrity-monitoring)). |
| fail2ban, CrowdSec | Watch the logs and block addresses that keep guessing passwords or probing ([ids](../roles/ids/README.md), [crowdsec](../roles/crowdsec/README.md)). |
| IDS | Intrusion detection: watches traffic or files for signs of an attack ([ids](../roles/ids/README.md)). |
| SIEM | A central place that collects security events from every server and connects them ([wazuh_agent](../roles/wazuh_agent/README.md)). |

## Containers and projects

| Word | Meaning |
|---|---|
| Container, image | A container runs a program with its own files and network, apart from the host. An image is the template it starts from. |
| Compose file | `docker-compose.yml`: which containers an application needs and how they connect. |
| Podman, Docker | Two engines that run containers. Podman is the default here. |
| Rootless | The engine runs as an ordinary account, so a program that breaks out of its container is that account, not root ([projects](../roles/projects/README.md#why-rootless)). |
| UID range, subordinate IDs | The user IDs a rootless account's containers use: on the host, they belong to nobody else ([projects](../roles/projects/README.md#separate-accounts)). |
| Project | One application: a git repository with a Compose file, run in its own account ([projects](../roles/projects/README.md)). |
| Health check, rollback | A test that the application answers. When an update fails it, the previous version comes back ([projects](../roles/projects/README.md#updates-and-rollback)). |
| WAF | Web application firewall: reads each web request before the application does, and refuses known attacks ([bunkerweb](../roles/bunkerweb/README.md)). |

## Vulnerabilities

| Word | Meaning |
|---|---|
| Vulnerability, CVE | A flaw an attacker could use. A CVE is the public ID of one, such as CVE-2024-6387. |
| Exploit | Code that uses a vulnerability. Once one is public, attacks follow within days or hours. |
| Zero-day | A flaw attackers use before any fix exists. Only the layers around it help ([Defence in depth](../README.md#defence-in-depth)). |
| Supply-chain attack | Malicious code that arrives through software you trust, in an update ([If you've always done it another way](coming-from.md#what-the-friction-buys)). |
| SBOM | A list of every package inside an image, which a scanner checks against the CVE lists ([sbom_scan](../roles/sbom_scan/README.md#a-software-bill-of-materials)). |
| VEX | A statement that a CVE does not affect a given image, which silences its finding ([sbom/](../sbom/README.md)). |
