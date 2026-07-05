# host

An open-source Ansible playbook that provisions a Linux server with Docker and a comprehensive, layered security posture. Written for administrators working to understand every measure they deploy more than just run a script.

**Design goals, in priority order:**
1. **Security hardening** — defense-in-depth using well-understood Linux primitives
2. **Ease of maintenance** — clear variable names, sensible defaults, minimal manual steps after first run
3. **Education** — every security measure explains *why* it exists and *what threat* it mitigates

---
Expand (▶) sections below to read what each does and why it matters.


## Target server distributions

| Distribution | Family | MAC | Support EOL |
|---|---|---|---|
| Rocky Linux 9.5 / AlmaLinux 9.5 | RHEL | SELinux | 2032 |
| Debian 12 "Bookworm" | Debian | AppArmor | 2028 (2030 ELTS) |
| Ubuntu 26.04 LTS | Debian/Ubuntu | AppArmor | 2031 (2038 Pro) |
| openSUSE Leap 16.0 | SUSE | SELinux | 2027 |

**Ubuntu** is the easiest starting point — it has the largest community, and the most third-party documentation.

## Quick start

<details>
<summary><strong>Install prerequisites on Windows (within WSL), Mac, or Linux</strong></summary>
Prepare the workstation you will run the playbook from (not the target server):

| Workstation OS | Commands |
|---|---|
| **Linux** (Debian/Ubuntu) | `sudo apt install ansible python3 sshpass git` |
| **Linux** (Fedora/RHEL) | `sudo dnf install ansible python3 sshpass git` |
| **macOS** | `brew install ansible python3 hudochenkov/sshpass/sshpass git` (requires [Homebrew](https://brew.sh/)) |
| **Windows** | Install [WSL 2](https://learn.microsoft.com/en-us/windows/wsl/install) (Ubuntu), then `sudo apt install ansible python3 sshpass git` inside WSL |

- **Ansible** and **Python 3** — Ansible is written in Python; both are required on your workstation
- **sshpass** — needed only for the first run (`-k` flag), which uses password authentication before SSH keys are deployed. Not needed for subsequent runs.
- **git** — to clone this repository and manage changes

Ansible runs over SSH from your workstation — it does not need to be installed on the target server. Python 3 is the only prerequisite on the target (pre-installed on all supported distributions).
</details>
<br>

This entire playbook is open-source and auditable. Any closed-source, proprietary tooling that its designed to integrate with is clearly denoted along with open-source alternatives. 

**Configuration:** Once you've cloned a copy onto your workstation, this playbook can be run as-is for a sensible hardened baseline — interactive prompts will collect any required values on first run. However it's always better to review and pre-configure specific preferences for your situation. Ultimately, the goal is to deploy and understand each security option, customizing them for your specific threat model. The configuration files to edit are:

| File | What it controls |
|---|---|
| `inventory/hosts.ini` | Target server IP address(es) and SSH port |
| `vault/secrets.yml` | Encrypted secrets: SMTP password, API tokens, VPN keys |
| `group_vars/all/quickstart.yml` | Server hostname, admin accounts, SSH keys, SMTP alerts |
| `group_vars/all/features.yml` | Optional features: VPN, backups, WAF, monitoring, webhooks |
| `group_vars/all/advanced.yml` | Tuning parameters with safe defaults — rarely needs editing |


```bash
# Create `vault/secrets.yml` from the included example before your first run
cp vault/secrets.yml.example vault/secrets.yml 
ansible-vault encrypt vault/secrets.yml

# Install required Ansible collections
ansible-galaxy collection install -r requirements.yml

# First run (fresh server, default SSH port 22)
ansible-playbook playbook.yml -i inventory/hosts.ini -k --ask-vault-pass

# Subsequent runs
ansible-playbook playbook.yml -i inventory/hosts.ini --ask-vault-pass

# Dry run — see what would change without applying it
ansible-playbook playbook.yml -i inventory/hosts.ini --check --diff --ask-vault-pass

# Run a single role
ansible-playbook playbook.yml -i inventory/hosts.ini --tags <role_name> --ask-vault-pass
```

## Architecture

Roles run in sequence. Order matters. Later roles depend on earlier ones being in place.

[base](roles/base/README.md) → [users](roles/users/README.md) → [ssh](roles/ssh/README.md) → [firewall](roles/firewall/README.md) <br>
    → [auditd](roles/auditd/README.md) → [docker](roles/docker/README.md) → [crowdsec](roles/crowdsec/README.md) → [ids](roles/ids/README.md) → [falco](roles/falco/README.md) → [security_scanning](roles/security_scanning/README.md) <br>
    →  [wazuh_agent](roles/wazuh_agent/README.md) → [sbom_scan](roles/sbom_scan/README.md) → [logging](roles/logging/README.md) → [nullmailer](roles/nullmailer/README.md) → [webhook](roles/webhook/README.md)

**Integrations:** [tailscale](roles/tailscale/README.md) · [wireguard](roles/wireguard/README.md) · [knockd](roles/knockd/README.md) · [bunkerweb](roles/bunkerweb/README.md) · [cloudflared](roles/cloudflared/README.md) · [backup](roles/backup/README.md) · [gui](roles/gui/README.md) · [storage](roles/storage/README.md)

Supporting directories:

| Directory | Purpose |
|---|---|
| [packer/](packer/README.md) | Golden image builds — pre-baked bootstrap hardening for Linode, Hetzner, Proxmox, vSphere, VirtualBox, and Hyper-V |
| [ci/](ci/README.md) | CI pipeline helpers — conflict checker, pip requirements, lint configuration |
| [molecule/](molecule/README.md) | Molecule test scenarios for the SSH and firewall roles (Debian 12 + Rocky Linux 9) |
| [sbom/](sbom/README.md) | SBOM (Software Bill of Materials) and VEX (Vulnerability Exploitability eXchange) for CVE scan false-positive suppression |

Companion service guides (Docker Compose stacks for management services referenced in `features.yml`):
[syslog-collector](docs/syslog-collector/README.md) · [minio-backup](docs/minio-backup/README.md) · [sftp-backup](docs/sftp-backup/README.md) · [monitoring-server](docs/monitoring-server/README.md) · [wazuh-server](docs/wazuh-server/README.md) · [mattermost](docs/mattermost/README.md) · [infisical](docs/infisical/README.md)

<details>
<summary><strong>Deployed service security is your responsibility</strong></summary>

This playbook secures the host — the operating system, the firewall, the SSH configuration, the Docker daemon, the audit trail. It does **not** secure the applications you run inside containers. A hardened host running a misconfigured WordPress instance with default admin credentials, outdated plugins, and no WAF is still a compromised WordPress instance waiting to happen.

The boundary is deliberate: host hardening is general-purpose and can be applied uniformly across any deployment, but application security is specific to each deployed service and must be managed by the administrators and project owners who understand it.

What this playbook provides at the host level for deployed services:

- **Docker daemon hardening** — `no-new-privileges`, disabled inter-container communication, restricted egress per container
- **Runtime detection** — Falco alerts on shells spawned in containers, sensitive file reads, and escape attempts
- **CVE scanning** — weekly SBOM scans of every running container image with immediate alerts for critical findings
- **Network isolation** — default-deny firewall, source-IP-restricted peer ports, optional egress filtering

What remains the responsibility of admins and project owners for each deployed service:

- **Application-layer security** — authentication, authorization, input validation, session management, CSRF (cross-site request forgery) protection, secure headers. A containerized web application has the same OWASP Top 10 vulnerabilities as any other web application.
- **Dependency management** — keeping application-level packages, frameworks, and libraries up to date. The host's unattended-upgrades patch OS packages; your application's `package.json`, `requirements.txt`, or `composer.lock` are yours to maintain.
- **Secrets within containers** — database passwords, API keys, and other secrets used by your application must not be baked into images or committed to Compose files. Use Docker secrets, environment variables from a secrets manager, or mounted vault files.
- **Image provenance** — pulling container images from trusted registries, verifying signatures, and using pinned digests rather than mutable tags like `latest` .

**Web application firewalls** are one example of the gap between host security and application security. The [bunkerweb](roles/bunkerweb/README.md) role deploys an NGINX-based reverse proxy with the OWASP ModSecurity Core Rule Set, automatic TLS, rate limiting, and bot filtering. It protects any web application behind it from common attack patterns (SQL injection, XSS (cross-site scripting), path traversal, and scanner fingerprinting) without changes to the application itself. But even BunkerWeb requires per-application tuning: a WordPress site with dozens of plugins will need rule exclusions for legitimate plugin behaviour that ModSecurity flags as suspicious, and the admin must decide which plugins are trustworthy enough to whitelist. That tuning is inherently application-specific and cannot be automated by a host-level playbook.

**Delegating project management** without granting full host access is where the [project-admin role](#project-admin-least-privilege-access) fits. A superuser can assign a project-admin to a specific Docker project, giving them the ability to restart the service, edit configuration files, and receive project-specific alerts — without granting sudo, Docker socket access, or visibility into other projects. On [dev servers](#dev-server-relaxed-access) (`unsafe_dev_server=true`), project-admins additionally gain Docker group access and writable compose files so they can build and test their applications in a realistic environment. The distinction is host-level, not user-level: the same project-admin account has scoped access on production and relaxed access on dev, controlled entirely by the inventory.

The general principle: this playbook builds a hardened foundation. What you run on that foundation — and how securely you configure it — determines your actual security posture.

</details>

---

## Cybersecurity fundamentals

If you are new to server administration or security, this section introduces the core principles behind every measure in this playbook. Understanding *why* these principles matter will help you make informed decisions about which measures to enable, how to respond when something triggers an alert, and how to evaluate security advice you encounter elsewhere. Expand any topic below to learn more.

---

<details>
<summary><strong>The CIA Triad — confidentiality, integrity, availability</strong></summary>

> **Every security measure exists to protect one or more of three properties: keeping secrets secret, keeping data trustworthy, and keeping services running.**
>
> The CIA Triad is the foundational framework that security professionals use to evaluate threats and prioritize defenses. Every attack targets at least one of these three properties, and every countermeasure protects at least one:
>
> - **Confidentiality** — ensuring that information is accessible only to those authorized to see it. A database password stored in plain text violates confidentiality because anyone with file access can read it. An SSH session encrypted with [strong ciphers](#restricted-cipher-mac-and-key-exchange-suite) protects confidentiality because an eavesdropper on the network sees only encrypted bytes. This playbook enforces confidentiality through [secrets management](#secrets-management) (Ansible Vault encryption), [password authentication disabled](#password-authentication-disabled) (no credentials to intercept), [remote syslog over TLS](#remote-syslog-over-tls) (logs encrypted in transit), and [core dumps disabled](#core-dumps-disabled-three-layers) (secrets in RAM cannot be written to disk).
>
> - **Integrity** — ensuring that data has not been tampered with and that every change is attributable. A modified `/usr/sbin/sshd` binary violates integrity because the system is running code the administrator did not approve. [AIDE cryptographic file integrity monitoring](#aide-cryptographic-file-integrity-monitoring) protects integrity by detecting unauthorized changes to system files. [Audit rule immutability (-e 2)](#audit-rule-immutability--e-2) protects the integrity of the audit trail itself — an attacker who gains root cannot silently disable auditing. [Exclusive authorized_keys management](#exclusive-authorized_keys-management) protects the integrity of the access control list by removing any key the playbook did not place.
>
> - **Availability** — ensuring that services remain accessible to authorized users when needed. A SYN flood that exhausts the server's connection table is an attack on availability. [SYN flood protection](#syn-flood-protection) defends availability by using SYN cookies to handle connection requests without consuming resources. [Automatic OS security updates](#automatic-os-security-updates) protect availability by patching vulnerabilities before they can be exploited to crash services. [Backup and disaster recovery](#backup-and-disaster-recovery) is the ultimate availability safeguard — when everything else fails, you can restore from a known-good state.
>
> Most security decisions involve trade-offs between these three properties. Encrypting a database protects confidentiality but adds latency (affecting availability). Requiring two-factor authentication protects integrity of access control but slows down the login process. Understanding which property a measure protects — and which it costs — helps you make informed decisions rather than blindly enabling everything.

</details>

<details>
<summary><strong>Attack surfaces</strong></summary>

> **Every piece of software listening on the network, every open port, and every running service is a door an attacker can try to open.**
>
> An "attack surface" is the sum of all the points where an unauthorized user could try to enter or extract data from your system. A server running ten services has a larger attack surface than one running three — not because the seven extra services are necessarily insecure, but because each one *could* have an undiscovered vulnerability. A zero-day exploit in a service you don't even use is just as dangerous as one in a service you depend on.
>
> The most effective way to reduce your attack surface is to remove what you don't need:
>
> - **Uninstall unnecessary software.** A package that isn't installed can't be exploited. This playbook removes legacy protocols like telnet and FTP that transmit credentials in cleartext — see [Insecure protocol removal](#insecure-protocol-removal) .
> - **Disable unused services.** A daemon that isn't running can't be reached. The base role stops services like Bluetooth and CUPS that have no place on a headless server — see [Unused service disabling](#unused-service-disabling) .
> - **Close unnecessary ports.** A port that isn't open can't be scanned. The firewall starts from a default-deny policy where nothing is reachable unless explicitly allowed — see [Default-deny inbound policy](#default-deny-inbound-policy) .
> - **Restrict outbound access.** A compromised host that can't call home is limited in what it can do. Optional egress filtering restricts outbound connections to known-good destinations — see [Egress filtering (optional)](#egress-filtering) .
>
> Think of attack surface reduction as locking all the doors and windows in your house, then only unlocking the front door. You haven't made the front door impenetrable, but you've ensured an intruder can't just walk in through the garage.

</details>

<details>
<summary><strong>Threat modeling and threat profiles</strong></summary>

> **Not all attackers are the same — understanding who might target you determines which defenses are worth the operational cost.**
>
> A "threat model" answers four questions: What are you protecting? Who might attack it? How would they do it? What is the impact if they succeed? The answers determine which security measures are essential, which are nice-to-have, and which are overkill for your situation.
>
> Attackers generally fall into several categories:
>
> - **Opportunistic bots** — Automated scanners that probe every IP address on the internet for default passwords, unpatched services, and common misconfigurations. They are not targeting *you* specifically; they are targeting *everyone*. This is the internet's background radiation, and it accounts for the vast majority of attacks any server will see. Basic hardening (strong authentication, patching, firewall rules) stops virtually all of them.
> - **Targeted criminals** — Human attackers motivated by financial gain. They may target your organization specifically because of the data you hold (customer records, payment information, intellectual property) or because you are a stepping stone to a higher-value target. They use more sophisticated tools and will invest time in reconnaissance. Layered defenses, intrusion detection, and monitoring are necessary to detect and respond to these attacks.
> - **Nation-state actors** — Government-sponsored groups with significant resources, including zero-day exploits, custom malware, and the patience to maintain persistent access for months or years. Both foreign intelligence services and domestic law enforcement fall into this category. If a nation-state actor is in your threat model, you need defense in depth, assume-breach architecture, and incident response plans — but even then, your goal shifts from "prevent all compromise" to "detect compromise quickly and limit its impact."
>
> Most servers running this playbook face the first two categories. The layered approach here — where automated bots are stopped by basic hardening, targeted attackers are detected by IDS tools like [CrowdSec collaborative IDS with firewall bouncer](#crowdsec-collaborative-ids-with-firewall-bouncer) and [Falco eBPF runtime monitoring](#falco-ebpf-runtime-monitoring), and even sophisticated intrusions leave traces in [audit logs](#identity-file-monitoring) and [remote syslog](#remote-syslog-over-tls) — addresses multiple threat levels without requiring you to operate like a government security agency.
>
> The key insight is that security has diminishing returns: the first 90% of risk reduction comes from straightforward measures (patching, strong authentication, firewalls). The next 9% requires significant effort (IDS, SIEM, log analysis). The final 1% requires dedicated security staff and a budget to match. Know where you are on that curve.

</details>

<details>
<summary><strong>Defence in depth</strong></summary>

> **No single security measure is sufficient — layers work together so that when one fails, others still protect you.**
>
> Defence in depth is the principle that every security control will eventually fail. Software has bugs. Configurations drift. Zero-day exploits exist. Administrators make mistakes. If your entire security posture depends on one measure (say, a firewall) then a single firewall bypass means total compromise.
>
> Layering means placing independent controls at different points so an attacker must defeat multiple defenses in sequence. Consider how this playbook protects SSH access:
>
> 1. [Port knocking SSH pre-authorization](#port-knocking-ssh-pre-authorization) hides the SSH port from scanners entirely.
> 2. [SSH rate limiting](#ssh-rate-limiting) at the UFW level drops connections that arrive too fast, before the SSH daemon even sees them.
> 3. [MaxAuthTries and MaxStartups rate limiting](#maxauthtries-and-maxstartups-rate-limiting) in the SSH daemon itself limits authentication attempts per connection.
> 4. [Password authentication disabled](#password-authentication-disabled) eliminates brute-force password attacks entirely.
> 5. [Public key + TOTP two-factor authentication](#public-key--totp-two-factor-authentication) requires two independent factors to log in.
> 6. [AllowGroups restriction](#allowgroups-restriction) limits which accounts can even attempt SSH login.
> 7. [fail2ban SSH brute-force banning](#fail2ban-ssh-brute-force-banning) bans IPs after repeated failures.
> 8. [CrowdSec collaborative IDS with firewall bouncer](#crowdsec-collaborative-ids-with-firewall-bouncer) pre-bans IPs known to be malicious from community intelligence.
>
> If any one of these layers fails (say, a bug in the TOTP implementation) the remaining seven layers still stand. An attacker must defeat *all* of them to gain access. This is why the playbook enables what might seem like redundant controls: redundancy is the point.
>
> The same principle applies across the entire system: [Audit rule immutability (-e 2)](#audit-rule-immutability--e-2) ensures logs survive even if an attacker gains root; [Remote syslog over TLS](#remote-syslog-over-tls) ensures logs survive even if the host is wiped; [Core dumps disabled (three layers)](#core-dumps-disabled-three-layers) blocks memory dumps at three independent levels because any single layer can be bypassed.

</details>

<details>
<summary><strong>Zero trust</strong></summary>

> **Never trust, always verify — no user, device, or network segment gets implicit access to anything.**
>
> Traditional security draws a perimeter (the firewall) and treats everything inside it as trusted. Zero trust assumes there is no "inside" — every request must prove its identity and authorization, whether it comes from the public internet or the server next to you in the same rack.
>
> This matters because perimeter-only security fails the moment an attacker gets past the firewall. A compromised container, a stolen VPN credential, or a malicious insider is already "inside" — and in a trust-the-network model, they can reach everything. Zero trust limits the damage by requiring proof at every step.
>
> This playbook applies zero-trust principles at several levels:
>
> - **No implicit network trust.** The [Default-deny inbound policy](#default-deny-inbound-policy) blocks all connections by default, even from other hosts on the same network. Internal service ports are opened only to specific peer IPs via [Peer-to-peer port restriction](#peer-to-peer-port-restriction), not to entire subnets.
> - **Encrypted inter-host traffic.** The [WireGuard mesh VPN](#wireguard-mesh-vpn) and [Tailscale / Headscale mesh VPN](#tailscale--headscale-mesh-vpn) encrypt all traffic between hosts. A network-level attacker who can sniff traffic between your servers sees only encrypted WireGuard packets.
> - **Authentication at every boundary.** SSH requires [two independent factors](#public-key--totp-two-factor-authentication). Only members of the admin group can attempt login ([AllowGroups restriction](#allowgroups-restriction)). sudo requires re-authentication. There is no point at which "being on the network" is sufficient to gain access.
> - **Container isolation.** Docker's `no-new-privileges` and disabled inter-container communication ([Docker daemon hardening](#docker-daemon-hardening)) mean containers cannot reach each other by default — each must be explicitly networked with its peers.
>
> Zero trust is not a product you install; it is a design principle. Every time you add a service, ask: "What happens if the host next to this one is compromised?" If the answer is "they can reach this service without authentication," you have implicit trust to eliminate.

</details>

<details>
<summary><strong>Strong authentication</strong></summary>

> **A password alone is not authentication — it is a single secret that can be guessed, stolen, phished, or leaked.**
>
> Authentication is proof that you are who you claim to be. The strength of that proof depends on how many independent factors are required and how resistant each factor is to theft or forgery. Security professionals categorize factors into three types:
>
> - **Something you know** — a password or passphrase
> - **Something you have** — a private key file, a hardware token, or a phone running a TOTP (time-based one-time password) app
> - **Something you are** — a fingerprint or other biometric (rarely used for server authentication)
>
> Requiring two factors from different categories — "multi-factor authentication" (MFA) — means that compromising one factor is not enough. A stolen password is useless without the phone. A stolen SSH key is useless without the TOTP code.
>
> This playbook enforces strong authentication at every level:
>
> - **SSH login** requires both an SSH private key (something you have) and a TOTP code from a phone app (something you have, independently) — see [Public key + TOTP two-factor authentication](#public-key--totp-two-factor-authentication). [Password authentication disabled](#password-authentication-disabled) removes the weakest factor entirely.
> - **Cryptographic algorithms** are restricted to modern, well-audited options. Weak host keys are removed in favor of [Ed25519 and ECDSA-384](#ed25519-and-ecdsa-384-host-keys-only). The [cipher, MAC, and key-exchange suite](#restricted-cipher-mac-and-key-exchange-suite) is limited to AEAD ciphers and Encrypt-Then-MAC, blocking entire classes of cryptographic attacks.
> - **Local passwords** (for sudo and console access) are enforced by [PAM (Pluggable Authentication Modules) password quality enforcement](#pam-password-quality-enforcement) — minimum 12 characters, mixed complexity, dictionary checks, and reuse prevention. Weak passwords are rejected at the system level.
>
> The inconvenience of multi-factor authentication is real but small. The inconvenience of recovering from a breach caused by a stolen password is enormous.

</details>

<details id="secrets-management">
<summary><strong>Secrets management</strong></summary>

> **Secrets saved in plain text will eventually be read by someone who should not have them.**
>
> A "secret" is any value that grants access to something: passwords, API keys, private keys, database connection strings, SMTP credentials. The temptation to store these in a plain-text config file or a `.env` file "just for now" is strong — and it is the single most common cause of serious security breaches.
>
> Why plain-text secrets are dangerous:
>
> - **Files are readable by more people than you think.** A config file with `0644` permissions is readable by every user on the system. A file in a shared home directory is readable by anyone with access to that directory. A `.env` file on a developer's laptop is readable by any malware running as that user.
> - **Version history is permanent.** Committing a secret to any version-controlled repository (Git, Mercurial, SVN, container image layers, even cloud storage with versioning enabled) means it exists in every clone, every fork, every backup, and every CI cache forever. In Git, `git rm` removes the file from the current tree but not from history. In Docker, a secret added in one layer and deleted in the next still exists in the image. Anyone who has ever had read access to the repository or registry has the secret. Team membership changes, repositories get migrated, backups get stored on devices with weaker security than the server itself.
> - **Backups and logs leak.** Secrets in config files end up in backup archives, in error messages, in debug logs, and in stack traces. Each of these is a potential exfiltration point.
>
> This playbook uses [Ansible Vault](https://docs.ansible.com/ansible/latest/vault_guide/index.html) to encrypt all secrets at rest. Vault-encrypted values in `vault/secrets.yml` are unreadable without the vault password, can be safely committed to Git, and are decrypted only in memory during playbook execution. The vault password itself should live in a password manager, never on disk unencrypted and never in the repository.
>
> See also: [Exclusive authorized_keys management](#exclusive-authorized_keys-management) for SSH key lifecycle, [Nullmailer outbound SMTP relay](#nullmailer-outbound-smtp-relay) for how SMTP credentials are stored, and [Root password locked](#root-password-locked) for why the root account has no password at all.

</details>

<details>
<summary><strong>Principle of least privilege</strong></summary>

> **Every account, service, and container should have only the minimum access required to do its job — nothing more.**
>
> Least privilege limits the blast radius of a compromise. If a web application is breached and it runs as root with access to the entire filesystem, the attacker has everything. If that same application runs as a dedicated user with access only to its own data directory, the attacker has one application's data — serious, but containable.
>
> This playbook applies least privilege at every level:
>
> - **User accounts:** Each administrator has a [named account](#named-admin-accounts-with-fixed-uids) with their own credentials. No one logs in as root directly. [Root login disabled](#root-login-disabled) via SSH ensures all privilege escalation goes through `sudo`, which is logged.
> - **Role-based access:** Administrators are either superusers (full sudo, docker group) or [project-admins](#project-admin-least-privilege-access) (scoped sudo for assigned projects only, no docker group, no access to other projects). The same person who needs to restart a WordPress service does not need root access to the entire host.
> - **SSH access:** [AllowGroups restriction](#allowgroups-restriction) means only members of the admin group can connect — the dozens of system service accounts on a typical Linux host are all excluded.
> - **Docker containers:** [Docker daemon hardening](#docker-daemon-hardening) enables `no-new-privileges` by default, preventing containers from gaining capabilities beyond what they started with. [Container egress restriction](#container-egress-restriction) limits what network destinations each container can reach.
> - **System processes:** [ptrace scope restriction](#ptrace-scope-restriction) prevents processes from inspecting each other's memory. [Unprivileged eBPF disabled](#unprivileged-ebpf-disabled) blocks non-root users from loading kernel programs.
> - **Audit controls:** [sudo I/O session logging](#sudo-io-session-logging) records everything done with elevated privileges, creating accountability for every use of elevated access.
>
> The operational cost of least privilege is that you must explicitly grant access rather than implicitly having it. This is an investment: it means more configuration up front, but dramatically less damage when (not if) something is compromised.

</details>

<details>
<summary><strong>Patching and updates</strong></summary>

> **An unpatched vulnerability is an open invitation — the time between a CVE being published and a working exploit appearing is measured in hours, not weeks.**
>
> Software vulnerabilities are discovered constantly. Once a CVE (Common Vulnerabilities and Exposures) is publicly disclosed, exploit code often appears within days — sometimes hours. Every day a system runs an unpatched version of affected software is a day an attacker can use a known, documented, and often automated exploit against it. Patching is not optional maintenance; it is an active security measure.
>
> This playbook automates patching at two levels:
>
> - **Operating system packages.** [Automatic OS security updates](#automatic-os-security-updates) applies security advisories daily via unattended-upgrades (Debian/Ubuntu), dnf-automatic (RHEL), or a zypper timer (openSUSE). Only security packages are updated automatically — major version changes still require a deliberate decision. Email confirmation of what was patched provides an audit trail without requiring manual intervention.
> - **Container images.** [Weekly SBOM CVE scan — running Docker containers](#weekly-sbom-cve-scan--running-docker-containers) generates a Software Bill of Materials for every running container and scans it against distribution-specific vulnerability data. [CRITICAL/HIGH CVE immediate alert](#criticalhigh-cve-immediate-alert) sends an email and webhook notification the moment a high-severity vulnerability is found — distinct from the weekly digest, because critical CVEs cannot wait.
>
> Patching has a cost: occasionally an update breaks something. But the cost of *not* patching is consistently higher. The WannaCry ransomware attack in 2017 exploited a vulnerability that had been patched two months earlier — every infected system was one that had not applied the update. Automatic security patching with email notifications is the right default for the vast majority of servers.

</details>

<details>
<summary><strong>Monitoring, audit trails, and accountability</strong></summary>

> **Security without visibility is guesswork — you need to know what is happening on your systems right now, what happened in the past, and who was responsible.**
>
> Monitoring and audit trails serve complementary purposes. **Monitoring** detects threats as they happen so you can respond in real time. **Audit trails** record what happened so you can investigate after the fact. **Accountability** ensures every action is attributable to a specific person. All three must be in place *before* an incident — you cannot retroactively create logs for events that were never recorded, and you cannot detect an intrusion you are not watching for.
>
> **Real-time monitoring** watches for threats as they occur:
>
> - [Falco eBPF runtime monitoring](#falco-ebpf-runtime-monitoring) intercepts every system call and alerts on post-exploitation behaviour — shells spawned in containers, sensitive file reads, [container escape attempts](#container-escape-detection).
> - [fail2ban SSH brute-force banning](#fail2ban-ssh-brute-force-banning) watches authentication logs and auto-bans IPs after repeated failures.
> - [CrowdSec collaborative IDS with firewall bouncer](#crowdsec-collaborative-ids-with-firewall-bouncer) detects behavioural attack patterns across multiple log sources and shares threat intelligence with the community.
> - [PSAD port-scan detection and auto-blocking](#psad-port-scan-detection-and-auto-blocking) reads firewall drop logs to detect and block hosts that are scanning for open ports.
> - [AIDE cryptographic file integrity monitoring](#aide-cryptographic-file-integrity-monitoring) alerts when system binaries or config files change unexpectedly.
> - [Wazuh HIDS agent enrollment](#wazuh-hids-agent-enrollment) correlates events across all managed hosts — detecting lateral movement patterns that per-host tools miss.
> - [Webhook alerts to Slack, Discord, or Mattermost](#webhook-alerts-to-slack-discord-or-mattermost) deliver critical events to team chat in near-real-time, because email alone is too slow to notice.
>
> **Audit trails** record everything for post-incident investigation:
>
> - This playbook monitors identity files, privilege escalation, root commands, SSH access, cron changes, and kernel module loading at the kernel level — see the full [Audit logging](#audit-logging) section. Because auditd runs in the kernel, its records cannot be suppressed by a compromised application.
> - [Audit rule immutability (-e 2)](#audit-rule-immutability--e-2) locks the audit configuration so it cannot be modified without a reboot. [One year of local log retention](#one-year-of-local-log-retention) ensures historical data survives for compliance and forensic timelines.
>
> **Accountability** ensures actions are traceable to individuals:
>
> - Shared accounts destroy accountability. This playbook requires [named admin accounts](#named-admin-accounts-with-fixed-uids) and [disables root login](#root-login-disabled) so that `sudo` logs record which human ran each command. [Verbose SSH logging with key fingerprints](#verbose-ssh-logging-with-key-fingerprints) records which specific SSH key was used for each login.
>
> **Off-host log forwarding** protects all of the above from a compromised host:
>
> - [Remote syslog over TLS](#remote-syslog-over-tls) forwards events to a separate server in real time. [Centralized authentication and audit log forwarding](#centralized-authentication-and-audit-log-forwarding) via Wazuh provides a second independent copy. Logs that only exist on the compromised host are logs the attacker controls.
>
> **Routine review** turns logs into situational awareness:
>
> - [Logwatch daily email digest](#logwatch-daily-email-digest) creates a daily habit of reviewing system activity. Anomalies stand out against a familiar baseline rather than being discovered weeks later during a forensic investigation.

</details>

<details id="backup-and-disaster-recovery">
<summary><strong>Backup and disaster recovery</strong></summary>

> **Backups are a security measure, not just an operational convenience — they are your last line of defence against ransomware, data destruction, and catastrophic misconfiguration.**
>
> A backup that exists only on the same server it protects is not a backup — it is a copy that will be destroyed by the same event that destroys the original. Ransomware encrypts everything it can reach, including local backup directories. A disgruntled insider with root access can delete both production data and its backups. A hardware failure takes both with it.
>
> Effective backup and disaster recovery requires three properties:
>
> - **Off-site storage.** Backups must exist on a separate system that a compromised host cannot reach with its own credentials. This playbook supports S3-compatible storage (AWS, Backblaze B2, self-hosted MinIO), SFTP to a dedicated backup server, and local paths for environments with attached storage — see [backup](roles/backup/README.md) .
> - **Encryption before transit.** Restic encrypts all backup data client-side before it leaves the host, using a repository passphrase stored in `vault/secrets.yml` . The backup storage provider — whether a cloud service or a self-hosted server — never sees unencrypted data. Even if the backup storage is compromised, the data is useless without the passphrase.
> - **Regular, automated schedule.** A backup that depends on someone remembering to run it will eventually be missed. This playbook schedules backups via systemd timers with email confirmation. Missed backups generate alerts — silence is not treated as success.
>
> The disaster recovery question is not "will something go wrong?" but "when it does, how quickly can you recover?" A tested, encrypted, off-site backup is the difference between a bad day and a business-ending event. Store the vault passphrase in a password manager accessible to more than one person — a backup you cannot decrypt is not a backup.

</details>

---

## Security measures

### Kernel & system hardening

<details>
<summary><strong>ASLR — full address space randomization</strong></summary>

> **Randomizes memory layout on every boot so exploits cannot rely on knowing where code lives.**
>
> Every running program uses memory addresses to find its own code and data. Without ASLR, these addresses are the same every time the program starts — an attacker who discovers a memory corruption bug can hard-code the target address into an exploit. With full ASLR (`kernel.randomize_va_space=2`), the heap, stack, and shared libraries land at random locations on each boot. This turns a reliable one-shot exploit into a probabilistic guess, and most exploit frameworks require reliability to be practical.
>
> [Read more ↗](https://docs.kernel.org/admin-guide/sysctl/kernel.html)

</details>

<details>
<summary><strong>Kernel pointer hiding</strong></summary>

> **Prevents unprivileged users from reading kernel memory addresses, removing a prerequisite step in privilege-escalation exploits.**
>
> The kernel's symbol table (`/proc/kallsyms`) maps every function and data structure to its virtual memory address. Kernel exploits often need to know these addresses to overwrite function pointers or ROP-chain (return-oriented programming) their way to root. This playbook sets `kernel.kptr_restrict=2`, which hides these addresses from all non-root users. Combined with ASLR, an attacker must both guess the base address *and* find the offset — making blind kernel exploits impractical.
>
> [Read more ↗](https://docs.kernel.org/admin-guide/sysctl/kernel.html)

</details>

<details>
<summary><strong>dmesg restriction</strong></summary>

> **Hides boot messages from non-root users to prevent hardware and kernel fingerprinting.**
>
> `dmesg` output contains kernel version details, hardware addresses, driver information, and occasionally pointer values. Attackers use this to fingerprint the exact kernel build and select matching exploits. Setting `kernel.dmesg_restrict=1` makes `dmesg` readable only by root. This is a low-cost information-reduction measure that raises the bar for targeted exploitation.
>
> [Read more ↗](https://docs.kernel.org/admin-guide/sysctl/kernel.html)

</details>

<details id="unprivileged-ebpf-disabled">
<summary><strong>Unprivileged eBPF disabled</strong></summary>

> **Prevents non-root users from loading BPF programs, blocking a recurring source of privilege-escalation CVEs.**
>
> eBPF is a powerful in-kernel virtual machine used for tracing, networking, and security. That power is also an attack surface — numerous CVEs have used BPF programs to escape sandboxes or escalate privileges. Setting `kernel.unprivileged_bpf_disabled=1` means only root can load BPF programs. Note that Falco (if enabled) still works because it runs as root and uses the `modern_ebpf` probe.
>
> [Read more ↗](https://docs.kernel.org/admin-guide/sysctl/kernel.html)

</details>

<details>
<summary><strong>BPF JIT hardening</strong></summary>

> **Randomizes in-kernel JIT-compiled BPF code to block JIT-spraying attacks.**
>
> The kernel's BPF JIT compiler translates BPF programs into native machine code at known kernel addresses. JIT-spraying attacks exploit this predictability by crafting BPF programs whose compiled machine code, when misinterpreted, contains useful attack gadgets at guessable locations. Setting `net.core.bpf_jit_harden=2` enables constant blinding and address randomization in the JIT output, destroying the attacker's ability to predict gadget locations.
>
> [Read more ↗](https://docs.kernel.org/admin-guide/sysctl/net.html)

</details>

<details id="core-dumps-disabled-three-layers">
<summary><strong>Core dumps disabled (three layers)</strong></summary>

> **Prevents any process from writing a memory snapshot to disk, protecting credentials and keys that live in RAM.**
>
> When a program crashes, the OS can write its entire memory contents to disk as a "core dump" for debugging. That memory may contain database passwords, private keys, session tokens, or any other secret the process was holding. This playbook disables core dumps at three independent levels: via sysctl (`fs.suid_dumpable=0`), via PAM limits (`/etc/security/limits.d/`), and via systemd's `DefaultLimitCORE=0`. Disabling at only one layer leaves the others as a bypass path.
>
> [Read more ↗](https://docs.kernel.org/admin-guide/sysctl/fs.html)

</details>

<details>
<summary><strong>Protected hard links and symlinks</strong></summary>

> **Prevents race-condition attacks where a file is swapped with a symlink between a security check and its use.**
>
> TOCTOU (time-of-check/time-of-use) attacks exploit the gap between when a program checks a file's safety and when it actually opens it. In that gap, an attacker in the same directory can swap the file for a symlink pointing somewhere sensitive. `fs.protected_hardlinks=1` and `fs.protected_symlinks=1` add kernel-level checks that make most symlink-swap attacks in world-writable directories like `/tmp` impossible without elevated privileges.
>
> [Read more ↗](https://docs.kernel.org/admin-guide/sysctl/fs.html)

</details>

<details>
<summary><strong>Performance counter restriction</strong></summary>

> **Blocks unprivileged access to CPU timing data that enables Spectre-family side-channel attacks.**
>
> CPU performance counters measure cache hits, branch predictions, and instruction timing with nanosecond precision. This timing data is the raw material for Spectre-class speculative-execution attacks, which can read arbitrary kernel memory from unprivileged user space by measuring how long memory accesses take. Setting `kernel.perf_event_paranoid=2` restricts hardware counter access to root, significantly raising the practical bar for timing-based side-channel attacks.
>
> [Read more ↗](https://docs.kernel.org/admin-guide/sysctl/kernel.html)

</details>

<details id="ptrace-scope-restriction">
<summary><strong>ptrace scope restriction</strong></summary>

> **Stops processes from attaching debuggers to unrelated processes, a common credential-theft technique.**
>
> `ptrace()` is the system call that debuggers use to inspect and control another process's memory and execution. Without restrictions, any process running as the same user can ptrace any other — meaning a malicious process can read the memory of your SSH agent, GPG agent, or browser and steal their keys and sessions. Setting `kernel.yama.ptrace_scope=1` limits ptrace to parent-child relationships only, eliminating this lateral credential theft within a user session.
>
> [Read more ↗](https://docs.kernel.org/admin-guide/LSM/Yama.html)

</details>

<details>
<summary><strong>SysRq key disabled</strong></summary>

> **Prevents the magic SysRq key from being used to instantly reboot or force-flush the system.**
>
> Linux's SysRq facility allows sending low-level commands directly to the kernel via `/proc/sysrq-trigger` — including immediate reboot, sync, and OOM-kill. Any process that can write to that file (or any user at a physical keyboard) can abuse it to crash the server, wipe RAM state before forensics, or force a reboot that clears IDS rules. Setting `kernel.sysrq=0` disables it entirely on a headless server where no legitimate use exists.
>
> [Read more ↗](https://docs.kernel.org/admin-guide/sysrq.html)

</details>

<details>
<summary><strong>IP spoofing prevention (reverse-path filtering)</strong></summary>

> **Drops packets that arrive on the wrong network interface, blocking source-address spoofing.**
>
> IP spoofing means sending packets with a forged source address — the recipient's response goes to the real owner of that address, not the attacker. It's used in DDoS amplification attacks and to bypass IP-based access controls. `net.ipv4.conf.all.rp_filter=1` tells the kernel to drop any packet whose source address is not reachable via the interface it arrived on. Legitimate traffic always passes this check; spoofed traffic almost never does.
>
> [Read more ↗](https://docs.kernel.org/admin-guide/sysctl/net.html)

</details>

<details id="syn-flood-protection">
<summary><strong>SYN flood protection</strong></summary>

> **Answers TCP handshakes without using backlog queue entries, preventing connection-table exhaustion.**
>
> A SYN flood attack sends millions of half-open TCP connection requests to fill the server's backlog queue, preventing legitimate clients from connecting. SYN cookies (`net.ipv4.tcp_syncookies=1`) encode the connection state in the SYN-ACK reply itself so no backlog entry is needed until the client completes the handshake. A real client completing the handshake is able to connect; a spoofed SYN flood never completes and never consumes resources.
>
> [Read more ↗](https://docs.kernel.org/admin-guide/sysctl/net.html)

</details>

<details>
<summary><strong>ICMP redirect rejection</strong></summary>

> **Ignores network routing hints that could silently reroute your traffic through attacker-controlled hosts.**
>
> ICMP redirect messages tell a host "there's a better route — use this gateway instead." Attackers on the same network segment can forge these messages to silently redirect all your traffic through a machine they control, enabling man-in-the-middle attacks even for TLS traffic (by intercepting the handshake). Disabling `accept_redirects` and `secure_redirects` on all interfaces means no ICMP message can alter this server's routing table.
>
> [Read more ↗](https://docs.kernel.org/admin-guide/sysctl/net.html)

</details>

<details>
<summary><strong>Source route rejection</strong></summary>

> **Drops packets where the sender specifies the exact network path, a classic packet-steering attack.**
>
> IP source routing allows the sender of a packet to specify every router it should pass through, overriding normal routing decisions. This can be used to bypass firewall rules and security zones by routing traffic through trusted networks that forward it to otherwise-blocked destinations. No legitimate modern application uses IP source routing; disabling `accept_source_route` on all interfaces has no operational cost and eliminates this bypass technique.
>
> [Read more ↗](https://docs.kernel.org/admin-guide/sysctl/net.html)

</details>

<details>
<summary><strong>Martian packet logging</strong></summary>

> **Logs packets with impossible source addresses to surface IP spoofing attempts in audit trails.**
>
> "Martian" packets have source addresses that cannot legitimately exist on the network — private addresses arriving from the public internet, broadcast addresses as source IPs, loopback addresses from external interfaces. They indicate either misconfigured equipment or active IP spoofing. `log_martians=1` records these in the kernel log, where they appear in UFW logs and can be picked up by PSAD and syslog forwarding.
>
> [Read more ↗](https://docs.kernel.org/admin-guide/sysctl/net.html)

</details>

<details>
<summary><strong>Smurf amplification prevention</strong></summary>

> **Stops this host from participating in ICMP broadcast amplification DDoS attacks.**
>
> A Smurf attack sends ICMP echo requests (pings) to a broadcast address with a spoofed source IP equal to the target's IP. Every host on the network replies to the target simultaneously, amplifying the traffic flood. Setting `icmp_echo_ignore_broadcasts=1` means this host never replies to broadcast pings, preventing it from being used as an amplifier against others.
>
> [Read more ↗](https://docs.kernel.org/admin-guide/sysctl/net.html)

</details>

<details id="automatic-os-security-updates">
<summary><strong>Automatic OS security updates</strong></summary>

> **Applies security patches daily without manual intervention to minimize the window of vulnerability.**
>
> The time between a CVE being published and an attacker having a working exploit is shrinking — sometimes measured in hours. Waiting for a weekly patch window leaves systems exposed. This playbook enables unattended-upgrades (Debian/Ubuntu), dnf-automatic (RHEL), or a zypper-based systemd timer (openSUSE) to apply security advisories daily, with email confirmation of what was patched. Only security packages are updated automatically; major version changes require a manual run.
>
> [Read more ↗](https://wiki.debian.org/UnattendedUpgrades)

</details>

<details id="insecure-protocol-removal">
<summary><strong>Insecure protocol removal</strong></summary>

> **Removes telnet, FTP, rsh, and NIS packages that transmit credentials in cleartext.**
>
> Legacy protocols like telnet, FTP, and rsh were designed before encryption was standard — they send your username, password, and all data in plaintext that anyone on the same network can read with a packet sniffer. There is no situation on a modern server where these should be installed. Removing the packages prevents them from being accidentally started or exploited via a vulnerability in a daemon you didn't know was there.

</details>

<details id="unused-service-disabling">
<summary><strong>Unused service disabling</strong></summary>

> **Stops and disables daemons not required for this server's role to reduce the attack surface.**
>
> Every running service is a potential attack surface — an unpatched vulnerability in a daemon you don't need is just as dangerous as one you do. The `base` role stops and disables services like Bluetooth, CUPS (printing), and avahi (mDNS discovery) that have no place on a headless server. Fewer running processes means fewer things that can be exploited.

</details>

<details>
<summary><strong>UTC timezone enforcement</strong></summary>

> **Keeps all log timestamps in UTC so events correlate correctly across hosts and DST transitions never create log gaps.**
>
> Daylight saving time transitions create a 1-hour window where log timestamps repeat (fall-back) or skip (spring-forward). If you are correlating logs from multiple servers during a security incident and they use different timezones, events appear out of order or missing. Keeping all servers in UTC eliminates these gaps and makes cross-host forensic timelines unambiguous.

</details>

---

### SSH hardening

<details id="public-key--totp-two-factor-authentication">
<summary><strong>Public key + TOTP two-factor authentication</strong></summary>

> **Login requires both a private key <em>and</em> a time-based code — a stolen key alone grants nothing.**
>
> A single authentication factor is a single point of failure. SSH private keys can be stolen from developer laptops, exfiltrated from CI systems, or exposed in leaked backups. TOTP (time-based one-time passwords, compatible with Google Authenticator and Authy) adds a second factor that requires physical access to the admin's phone. With `AuthenticationMethods publickey,keyboard-interactive`, an attacker needs both the key file *and* the phone to log in — a realistic protection even against sophisticated adversaries.
>
> [Read more ↗](https://github.com/google/google-authenticator-libpam)

</details>

<details id="password-authentication-disabled">
<summary><strong>Password authentication disabled</strong></summary>

> **Eliminates credential-stuffing and brute-force attacks at the SSH layer entirely.**
>
> The internet's background radiation of SSH scanners runs 24/7, trying millions of username/password combinations against any open port 22. With `PasswordAuthentication no`, these attempts fail instantly regardless of what password is tried — there is no password-based login path to attack. This makes fail2ban's job easier (it still catches persistent key-based probers) and eliminates the entire class of credential-guessing attacks.
>
> [Read more ↗](https://infosec.mozilla.org/guidelines/openssh)

</details>

<details id="root-login-disabled">
<summary><strong>Root login disabled</strong></summary>

> **Forces privilege escalation through sudo, which is logged, rather than allowing a direct root session.**
>
> A direct root SSH login leaves no record of which human performed which action — the audit trail says "root did X" but not "Alice, who had root access, did X." Disabling root login (`PermitRootLogin no`) forces every admin to log in as their named account and use `sudo` to elevate. Every sudo invocation is logged with the original username, creating an attributable audit trail even after escalation.
>
> [Read more ↗](https://infosec.mozilla.org/guidelines/openssh)

</details>

<details id="ed25519-and-ecdsa-384-host-keys-only">
<summary><strong>Ed25519 and ECDSA-384 host keys only</strong></summary>

> **Replaces legacy RSA-2048 and DSA host keys with modern elliptic-curve keys that resist classical attacks.**
>
> RSA-2048 is considered safe today but requires much larger keys than elliptic-curve alternatives for equivalent security. DSA is limited to 1024 bits by its standard and is vulnerable to catastrophic key recovery if the random nonce is ever reused — a problem that has bitten real implementations. Ed25519 provides ~128-bit security with a 32-byte key and constant-time operations that resist timing attacks. The old key files are removed to prevent clients from accidentally negotiating the weaker algorithms.
>
> [Read more ↗](https://infosec.mozilla.org/guidelines/openssh)

</details>

<details id="restricted-cipher-mac-and-key-exchange-suite">
<summary><strong>Restricted cipher, MAC, and key-exchange suite</strong></summary>

> **Allows only AEAD ciphers and Encrypt-Then-MAC to prevent padding oracle and BEAST-class attacks.**
>
> CBC-mode ciphers like AES-128-CBC are vulnerable to padding oracle attacks (BEAST, Lucky13, POODLE) because the server's error response when decryption fails leaks information about the plaintext. AEAD ciphers (ChaCha20-Poly1305, AES-256-GCM) encrypt and authenticate in a single step with no padding to oracle. Similarly, MAC-then-Encrypt MACs (hmac-sha2-256 without -etm) authenticate plaintext, which leaks timing information; Encrypt-then-MAC (-etm variants) authenticate ciphertext, eliminating this leak entirely.
>
> [Read more ↗](https://infosec.mozilla.org/guidelines/openssh)

</details>

<details>
<summary><strong>SSH agent forwarding disabled</strong></summary>

> **Prevents a compromised server from using your forwarded agent to authenticate to other machines.**
>
> SSH agent forwarding lets a remote server ask your local SSH agent to sign authentication requests — useful for pivoting through bastion hosts. But if the server you connect to is compromised, its root user can use the forwarded agent socket to authenticate to any other server your key grants access to, for the duration of your connection. With `AllowAgentForwarding no`, the agent socket is never created on the remote side, eliminating this lateral movement path even on a fully-compromised host.
>
> [Read more ↗](https://man.openbsd.org/sshd_config)

</details>

<details id="maxauthtries-and-maxstartups-rate-limiting">
<summary><strong>MaxAuthTries and MaxStartups rate limiting</strong></summary>

> **Limits authentication attempts per connection and drops excess unauthenticated connections probabilistically.**
>
> `MaxAuthTries 3` forces an attacker to disconnect and reconnect after 3 failed attempts, generating a new audit event each time and giving fail2ban more observable events to trigger on. `MaxStartups 10:30:60` probabilistically drops new unauthenticated connections once 10 are already open (30% chance, rising to 100% at 60), preventing resource exhaustion from parallel connection floods. Together they make both sequential and parallel brute-force attacks slower and louder.
>
> [Read more ↗](https://man.openbsd.org/sshd_config)

</details>

<details id="allowgroups-restriction">
<summary><strong>AllowGroups restriction</strong></summary>

> **Only members of the admin group can connect via SSH — other system accounts are silently blocked.**
>
> Linux systems accumulate service accounts (www-data, postgres, nobody) that should never have SSH access. `AllowGroups admin` means that even if an attacker discovers a valid username for one of these accounts (via LDAP enumeration, a web app error, etc.) and somehow gets a key installed, the SSH daemon refuses the connection before authentication begins. Only accounts explicitly added to the `admin` group are reachable.
>
> [Read more ↗](https://man.openbsd.org/sshd_config)

</details>

<details id="verbose-ssh-logging-with-key-fingerprints">
<summary><strong>Verbose SSH logging with key fingerprints</strong></summary>

> **Records the public key fingerprint on every login so compromised keys can be identified after an incident.**
>
> Default SSH logging records that someone logged in but not *which key* they used. If you later discover that a developer's laptop was stolen and their key was used to access your server, you need to know which key it was to correlate the timeline. `LogLevel VERBOSE` adds the key fingerprint to every authentication event. Combined with `authorized_keys` management in this playbook, you can match the fingerprint to a named person.
>
> [Read more ↗](https://man.openbsd.org/sshd_config)

</details>

<details>
<summary><strong>Pre-login warning banner</strong></summary>

> **Displays a legal warning before the login prompt, establishing that the system is private.**
>
> In many jurisdictions, prosecuting unauthorized access requires demonstrating that the system was not publicly accessible and that the intruder was warned. A pre-login banner (displayed via `/etc/issue.net` before any credentials are entered) establishes both facts in the server's own log and in any session recording. It is a low-effort legal prerequisite for the cases where you need to involve law enforcement.
>
> [Read more ↗](https://man.openbsd.org/sshd_config)

</details>

---

### User and account management

<details id="named-admin-accounts-with-fixed-uids">
<summary><strong>Named admin accounts with fixed UIDs</strong></summary>

> **Each administrator has their own account so audit logs can attribute every action to a specific person.**
>
> When multiple people share a "root" or "admin" account, the audit log says "root ran this command" but you cannot determine who. UIDs are assigned from a reserved range (1001–1049) and remain stable even if the account is recreated — meaning file ownership and audit records remain consistent across reinstalls. This is the foundation of any meaningful audit trail.

</details>

<details id="exclusive-authorized_keys-management">
<summary><strong>Exclusive authorized_keys management</strong></summary>

> **Removes any SSH keys not listed in the playbook, so key rotation takes effect immediately and completely.**
>
> Without exclusive key management, manually-added keys accumulate over time — ex-employees, temporary access grants, forgotten emergency keys. Ansible's `exclusive: true` on `authorized_key` tasks removes any key not present in the playbook before adding the current ones. Running the playbook after an employee leaves revokes their access within seconds, with no risk of missing a server they once touched.

</details>

<details id="root-password-locked">
<summary><strong>Root password locked</strong></summary>

> **Disables direct root login with a password, requiring all privilege escalation to go through sudo.**
>
> A locked root password (`!` in `/etc/shadow`) means no password — not even a blank one — will authenticate as root via console, PAM, or any other mechanism that checks the password hash. All elevated operations must go through `sudo`, which logs the requesting user's name, the command run, and the timestamp. This creates an attributable audit trail even for root-level operations.

</details>

<details id="pam-password-quality-enforcement">
<summary><strong>PAM password quality enforcement</strong></summary>

> **Requires strong passwords for any local authentication, preventing weak passwords on service or backup accounts.**
>
> While SSH password authentication is disabled, local passwords still matter — for sudo prompts, console access, and service accounts. The `pam_pwquality` module enforces a minimum of 12 characters with mixed case, digits, and symbols; rejects passwords containing the username; checks against a dictionary of common words; and requires 8 different characters from any previous password. This prevents trivially-guessable passwords on accounts that have local shell access.
>
> [Read more ↗](https://github.com/libpwquality/libpwquality)

</details>

<details id="sudo-io-session-logging">
<summary><strong>sudo I/O session logging</strong></summary>

> **Records the full input and output of every sudo command to a tamper-evident log for post-incident review.**
>
> `sudo` logs the command run, but not what it outputs or what was typed interactively. `log_input` and `log_output` in sudoers capture everything — including what a malicious insider typed in a privileged editor or shell. Logs go to `/var/log/sudo-io/<username>/` in a format that `sudoreplay` can replay as a terminal session. Combined with remote syslog forwarding, these logs survive even if the local host is compromised.
>
> [Read more ↗](https://www.sudo.ws/)

</details>

<details>
<summary><strong>Account suspension procedure</strong></summary>

> **Revokes shell, password, SSH keys, and all group memberships in one playbook run when an admin departs.**
>
> Access revocation is only complete if it happens on every system simultaneously and covers every access path. The `users` role handles suspension by: locking the password, replacing the shell with `/sbin/nologin`, removing `authorized_keys`, and removing the account from all supplementary groups (including `admin`, `docker`, `sudo`). The account itself is preserved (not deleted) so that UID-based file ownership and audit records remain meaningful.

</details>

<details id="project-admin-least-privilege-access">
<summary><strong>Project-admin least-privilege access</strong></summary>

> **Non-superuser administrators can manage only their assigned Docker projects — they cannot run arbitrary commands, access the Docker socket, or touch other projects.**
>
> Not every person who needs to restart a service or update an environment variable should have full root access to the host. The `project-admin` role in `admin_users` provides a middle ground: each project-admin is assigned to specific `docker_projects[]` entries via the `project_admins` field and receives only the access needed for those projects.
>
> On **production hosts**, project-admins get:
>
> - SSH login (key + TOTP, same as superusers)
> - Membership in per-project Unix groups (`docker-project-<name>`) — not the blanket `docker-projects` group
> - Scoped sudo limited to `systemctl start/stop/restart/status` for their assigned project services
> - Write access to `.env` and config files in their project directories
> - Read-only access to `docker-compose.yml` (root-owned `0644` — editable only via git by superusers)
> - Per-project email alerts for service failures, CVE findings, and auto-update rollbacks
>
> Project-admins are **not** in the OS sudo group, **not** in the `docker-projects` group, and **not** in the `docker` group. They cannot run `docker` commands directly, access other projects' directories, or escalate to root. All scoped sudo commands are I/O-logged with the same auditability as superuser sessions.
>
> See the [users role README](roles/users/README.md) for the full comparison table and verification commands.

</details>

<details id="dev-server-relaxed-access">
<summary><strong>Dev server relaxed access (unsafe_dev_server)</strong></summary>

> **On hosts flagged as development servers, project-admins gain Docker group membership and writable compose files so they can build and test containerized applications.**
>
> Setting `unsafe_dev_server=true` in the inventory for a host relaxes two production safeguards: project-admins are added to the `docker` group (allowing direct `docker compose` and `docker build` commands without sudo), and compose files remain group-writable instead of being locked to root. All other hardening (firewall, auditd, SSH configuration, IDS, sysctl) runs identically.
>
> This is an intentional and documented trade-off. Docker group membership is root-equivalent: any member can run `docker run -v /:/host --privileged` and gain unrestricted access to the host filesystem. The playbook makes this visible at three levels:
>
> - A boxed **WARNING** in Ansible output during every playbook run
> - A yellow **DEVELOPMENT SERVER** banner displayed on every SSH login
> - The variable name itself — `unsafe_dev_server` — which forces the operator to acknowledge the risk when setting it
>
> Do not set `unsafe_dev_server=true` on production hosts. Do not store production secrets or data on dev servers.

</details>

---

### Firewall

<details id="default-deny-inbound-policy">
<summary><strong>Default-deny inbound policy</strong></summary>

> **Blocks all incoming connections unless a rule explicitly allows them.**
>
> A default-allow firewall requires you to enumerate every bad thing to block — an impossible task. A default-deny firewall requires you to enumerate every good thing to allow — a finite and auditable list. UFW is configured with `default deny incoming` before any rules are added. Any service not explicitly opened is unreachable from the network, regardless of what it binds to on the host.
>
> [Read more ↗](https://ubuntu.com/server/docs/security-firewall)

</details>

<details id="ssh-rate-limiting">
<summary><strong>SSH rate limiting</strong></summary>

> **UFW drops connections above a threshold rate before fail2ban fires, slowing brute-force attempts.**
>
> `ufw limit <port>/tcp` uses netfilter's `hashlimit` module to drop connections from a single source IP that exceed 6 connections in 30 seconds. This is applied to the SSH port before any application-layer rate limiting (fail2ban). It is a kernel-level defense that requires no daemon and survives a fail2ban crash. It also reduces the log noise that fail2ban must process during large-scale connection floods.
>
> [Read more ↗](https://ubuntu.com/server/docs/security-firewall)

</details>

<details>
<summary><strong>Public port whitelist</strong></summary>

> **Only ports listed in public_ports are opened to the internet — everything else stays closed regardless of what applications bind to.**
>
> Docker and other services can bind to `0.0.0.0` and accidentally become internet-accessible if the firewall doesn't have explicit rules. This playbook derives UFW allow rules from the `public_ports` list in `docker_projects[]` — the firewall configuration is the single source of truth for internet exposure, not the application's bind address. A service that binds to a public port not in this list stays unreachable.

</details>

<details id="peer-to-peer-port-restriction">
<summary><strong>Peer-to-peer port restriction</strong></summary>

> **Internal service ports are reachable only from explicitly listed peer IP addresses.**
>
> Some inter-service ports (replication, cluster communication, admin APIs) should be accessible from sibling servers but not from the open internet. The `peer_ports` field in `docker_projects[]` generates UFW rules that allow a given port from specific source IPs only. A database replication port open to a known peer is a very different risk profile from the same port open to `0.0.0.0`.

</details>

<details>
<summary><strong>Explicit port blocking</strong></summary>

> **Ports in ufw_blocked_ports receive explicit DENY rules so Docker can never accidentally publish them.**
>
> Docker manipulates iptables directly to publish container ports, bypassing UFW's rules. A port in `ufw_blocked_ports` gets an explicit `DENY` rule in the UFW `before` chain — evaluated before Docker's NAT rules. This is the correct way to prevent Docker from accidentally opening a port you intend to keep closed, because Docker's iptables rules cannot override rules in the `ufw-before-forward` chain.

</details>

<details id="egress-filtering">
<summary><strong>Egress filtering</strong></summary>

> **Changes outbound default to deny-all and allows only whitelisted destinations, containing the blast radius of a compromised host.**
>
> With default-allow outbound, a compromised host can immediately call back to an attacker's command-and-control server, exfiltrate data to any destination, or scan the internal network. With `egress_filtering_enabled: true`, the playbook generates explicit allow rules for known-good destinations (DNS resolvers, NTP servers, package repositories, SMTP relay, and any enabled service's endpoints). A compromised host cannot initiate arbitrary outbound connections.

</details>

<details id="container-egress-restriction">
<summary><strong>Container egress restriction</strong></summary>

> **Limits what external destinations each Docker container can reach via dedicated iptables rules.**
>
> Docker containers run with outbound network access by default. The `egress_ports` field on each `docker_projects[]` entry generates rules in the `DOCKER-USER` iptables chain (evaluated before Docker's own NAT rules) that restrict what ports and protocols each project's containers can use. A web application container that only needs to reach a database and an SMTP relay should not be able to initiate connections to arbitrary internet addresses.

</details>

<details>
<summary><strong>UFW logging enabled</strong></summary>

> **Records blocked packets to the kernel log so port-scan detection can analyze them.**
>
> UFW logging writes a `[UFW BLOCK]` line to the kernel log for every dropped packet. By itself this is just visibility. In combination with PSAD (which reads these lines and scores them for scan patterns), it becomes active port-scan detection. Without UFW logging, PSAD has no data to work with. Logging is set to "low" (only blocked traffic, not allowed traffic) to avoid filling disks during normal operation.
>
> [Read more ↗](https://ubuntu.com/server/docs/security-firewall)

</details>

---

### Audit logging

<details id="identity-file-monitoring">
<summary><strong>Identity file monitoring</strong></summary>

> **Records every write to /etc/passwd, /etc/shadow, /etc/group so unauthorized account changes are captured immediately.**
>
> Adding a new user, changing a password, or modifying group membership are all standard steps in establishing persistence after a system compromise. The audit subsystem watches these files with `-p wa` (write and attribute-change) rules. Any modification generates an audit event with the PID, UID, timestamp, and syscall that caused the change — even if the attacker tries to cover their tracks by deleting shell history afterward.
>
> [Read more ↗](https://github.com/linux-audit/audit-documentation/wiki)

</details>

<details>
<summary><strong>Privilege escalation logging</strong></summary>

> **Logs every sudo and su invocation, including failures, to provide a complete record of who accessed root and when.**
>
> Failed sudo attempts are as forensically useful as successes — they indicate someone tested their access or tried an unauthorized elevation. The audit rules watch the `sudo` and `su` binaries for execution (`-p x`) so every invocation is recorded at the kernel level, independent of syslog. Because auditd runs in the kernel and writes directly to `/var/log/audit/`, it cannot be silenced by a compromised syslog daemon.
>
> [Read more ↗](https://github.com/linux-audit/audit-documentation/wiki)

</details>

<details>
<summary><strong>Root command timeline</strong></summary>

> **Logs every command executed as root at the syscall level, creating a forensic record that survives shell history deletion.**
>
> Shell history can be cleared with `history -c` or by setting `HISTSIZE=0`. Audit rules that log every `execve()` by `euid=0` cannot be cleared without a reboot (and then only if `auditd` was running). After a compromise, investigators can reconstruct exactly which commands the attacker ran as root, in what order, and with what arguments — even if every log file on disk was wiped.
>
> [Read more ↗](https://github.com/linux-audit/audit-documentation/wiki)

</details>

<details>
<summary><strong>SSH and sudoers file monitoring</strong></summary>

> **Records modifications to SSH config and sudo rules, which are primary targets for establishing persistent backdoor access.**
>
> Attackers who gain temporary root access commonly add a backdoor by modifying `/etc/ssh/sshd_config` (enabling password auth or adding `AuthorizedKeysFile`), dropping a file in `/etc/sudoers.d/` (granting a service account sudo), or modifying `/etc/ssh/authorized_keys` globally. Audit watches on these paths mean any such modification is recorded with a kernel timestamp that cannot be altered after the fact.
>
> [Read more ↗](https://github.com/linux-audit/audit-documentation/wiki)

</details>

<details>
<summary><strong>Authorized key injection detection</strong></summary>

> **Watches all authorized_keys files for additions, which is the most common method of establishing persistent SSH access.**
>
> After gaining initial access, attackers almost universally add their own SSH public key to `~/.ssh/authorized_keys` to ensure they can return even if the initial exploit is patched. Audit watches on all users' `.ssh/` directories record any write to `authorized_keys`, including the process that performed the write and the UID it ran as. This often reveals the persistence attempt within seconds of it occurring.
>
> [Read more ↗](https://github.com/linux-audit/audit-documentation/wiki)

</details>

<details>
<summary><strong>Cron and systemd timer monitoring</strong></summary>

> **Logs all changes to cron files and systemd timer units, which are the most common locations for attacker persistence.**
>
> A cron job or systemd timer that runs every minute can maintain attacker access even through reboots and user-level remediation. This is such a common persistence technique that it appears in virtually every post-exploitation framework. Audit rules watch `/etc/cron*`, `/var/spool/cron/`, `/etc/systemd/system/`, and related paths. A new file in any of these locations generates an audit event with the full path and creating process.
>
> [Read more ↗](https://github.com/linux-audit/audit-documentation/wiki)

</details>

<details>
<summary><strong>Kernel module loading monitoring</strong></summary>

> **Records insmod, modprobe, and the underlying kernel syscalls so rootkit installation is captured at the lowest level.**
>
> A rootkit that loads as a kernel module can hide itself from all userspace tools — ps, ls, netstat, and even auditd itself. But the module loading syscalls (`init_module`, `finit_module`) happen before the rootkit can hide, and they are logged by auditd before any module code runs. These records, forwarded to a remote log server, capture rootkit installation even if the attacker subsequently hides the module from local inspection.
>
> [Read more ↗](https://github.com/linux-audit/audit-documentation/wiki)

</details>

<details>
<summary><strong>File deletion monitoring by privileged users</strong></summary>

> **Logs file deletions by admins and root, capturing attacker cleanup activity after a compromise.**
>
> After completing an attack, adversaries try to erase evidence by deleting downloaded tools, clearing logs, and removing modified files. Audit rules logging `unlink`, `unlinkat`, `rename`, and `renameat` syscalls by users with `auid>=1000` (interactive users) and `auid=0` (root) capture this cleanup activity. The record shows what was deleted and when — often the most useful signal in forensic investigations.
>
> [Read more ↗](https://github.com/linux-audit/audit-documentation/wiki)

</details>

<details>
<summary><strong>Container runtime monitoring (mode-aware)</strong></summary>

> **On Compose hosts watches docker.sock and config; on K8s nodes watches containerd.sock, cluster PKI, and etcd data.**
>
> The privileged interface for each container mode is different. On a Compose host, `docker.sock` grants root-equivalent access to every container. On a Kubernetes node, `containerd.sock` is the equivalent, and `/etc/kubernetes/` holds the cluster's TLS certificates and kubeconfigs — modification of which is equivalent to full cluster takeover. The audit rules are rendered at deploy time to match the actual container mode, watching the right paths without generating noise from paths that don't exist.
>
> [Read more ↗](https://github.com/linux-audit/audit-documentation/wiki)

</details>

<details id="audit-rule-immutability--e-2">
<summary><strong>Audit rule immutability (-e 2)</strong></summary>

> **Locks the audit ruleset after loading so disabling auditing requires a reboot, which itself generates an audit record.**
>
> `auditctl -e 2` puts the audit system in immutable mode: the rules cannot be modified while the kernel is running, not even by root. An attacker who gains root cannot silence the audit trail without rebooting — and a reboot is itself a highly visible event. The immutability flag is the last line in the rules file so it only takes effect after all rules are loaded successfully.
>
> [Read more ↗](https://github.com/linux-audit/audit-documentation/wiki)

</details>

---

### Intrusion detection

<details id="fail2ban-ssh-brute-force-banning">
<summary><strong>fail2ban SSH brute-force banning</strong></summary>

> **Watches auth logs and inserts firewall rules after repeated failed attempts to stop credential-stuffing attacks.**
>
> Brute-force and credential-stuffing attacks rely on being able to make thousands of attempts without consequences. fail2ban watches `/var/log/auth.log` (or `/var/log/secure` on RHEL) and inserts an iptables `DROP` rule for any source IP that triggers more than `fail2ban_maxretry` failures within `fail2ban_findtime` seconds. The default ban lasts 24 hours. Digest emails batch ban events to avoid notification flood during large bot surges.
>
> [Read more ↗](https://www.fail2ban.org/)

</details>

<details>
<summary><strong>Snort network intrusion detection</strong></summary>

> **Performs deep-packet inspection to detect malware C2 callbacks, known exploits, and reconnaissance traffic in real time.**
>
> fail2ban and CrowdSec detect attacks by looking at auth logs — they see the result of a network connection but not the content. Snort intercepts raw network packets and matches them against a signature database of known attack patterns: specific byte sequences used by malware command-and-control protocols, exploitation attempts against specific CVEs, reconnaissance tool fingerprints, and more. It alerts on traffic that looks malicious regardless of whether authentication was attempted.
>
> [Read more ↗](https://www.snort.org/)

</details>

<details id="psad-port-scan-detection-and-auto-blocking">
<summary><strong>PSAD port-scan detection and auto-blocking</strong></summary>

> **Reads UFW drop logs and automatically blocks IPs that are actively scanning for open ports.**
>
> Port scanning is typically the first step in a targeted attack — the attacker probes which services are running before choosing an exploit. PSAD reads the `[UFW BLOCK]` entries that the firewall writes for every dropped packet, scores them by pattern and volume (distributed scans, specific dangerous port combinations), and automatically inserts iptables `DROP` rules for confirmed scanners. This works entirely from existing firewall logs — no additional packet capture overhead.
>
> [Read more ↗](https://www.cipherdyne.org/psad/)

</details>

<details id="crowdsec-collaborative-ids-with-firewall-bouncer">
<summary><strong>CrowdSec collaborative IDS with firewall bouncer</strong></summary>

> **Detects behavioral attack patterns and enforces bans at the firewall level, with optional community threat-intel feed.**
>
> CrowdSec is a modern successor to fail2ban that watches multiple log sources simultaneously (SSH auth, web access, iptables drops) and uses behavioral heuristics rather than simple threshold counting — it can detect a distributed brute-force attack that stays below per-IP thresholds by correlating patterns across sources. The firewall bouncer enforces detected-attacker IPs as iptables DROP rules. Optional enrollment in the CrowdSec Console pre-bans IPs already known to the community before they probe your server.
>
> [Read more ↗](https://docs.crowdsec.net/)

</details>

---

### Runtime security

<details id="falco-ebpf-runtime-monitoring">
<summary><strong>Falco eBPF runtime monitoring</strong></summary>

> **Watches every kernel system call in real time and alerts on behavior that indicates post-compromise activity inside containers or on the host.**
>
> Falco attaches a CO-RE (Compile Once - Run Everywhere) eBPF probe to the kernel that intercepts every system call made by every process on the host. The built-in ruleset includes hundreds of behavioral patterns that indicate post-exploitation: a shell spawned inside a container, a process reading `/etc/shadow`, a container mounting the host filesystem, `kubectl exec` into a production pod, or a process establishing an outbound connection to an unexpected IP. Unlike signature-based tools that look at file content, Falco sees what processes *do* — making it effective against novel malware.
>
> [Read more ↗](https://falco.org/docs/)

</details>

<details id="container-escape-detection">
<summary><strong>Container escape detection</strong></summary>

> **Falco's built-in rules alert when a container process attempts to access host resources it should not be able to reach.**
>
> Container escapes — where code running inside a container gains access to the host OS — are among the most severe vulnerabilities in containerized environments. Falco detects the syscall patterns that container escape techniques use: mounting host paths, accessing `/proc/self/exe` to overwrite the host binary, using `nsenter` or `unshare`, creating device files, or writing to host-owned directories. The detection fires in real time, before the escape is complete in many cases.
>
> [Read more ↗](https://falco.org/docs/rules/)

</details>

---

### File integrity and malware detection

<details id="aide-cryptographic-file-integrity-monitoring">
<summary><strong>AIDE cryptographic file integrity monitoring</strong></summary>

> **Hashes every system binary and config file on first install; daily checks alert if anything changes unexpectedly.**
>
> An attacker who gains root access will often modify system binaries (`/bin/ls`, `/usr/sbin/sshd`) or config files to maintain access or hide their presence. AIDE (Advanced Intrusion Detection Environment) builds a database of cryptographic hashes for monitored paths on first run, then compares actual file state against that baseline daily. Any change (including permission changes, file size changes, or content changes) is reported. The database itself is stored with restricted permissions so it cannot be updated without root access.
>
> [Read more ↗](https://aide.github.io/)

</details>

<details>
<summary><strong>rkhunter and chkrootkit rootkit scanning</strong></summary>

> **Two independent scanners check for rootkit signatures, hidden processes, and suspicious kernel modules weekly.**
>
> Rootkits are attacker tools that modify the OS to hide their presence — replacing `ps` with a version that omits attacker processes, loading kernel modules that intercept syscalls, creating hidden network listeners. Both rkhunter and chkrootkit maintain signature databases of known rootkits and check for behavioral indicators like SUID root binaries in unusual locations, discrepancies between `/proc` and the `ps` binary's view of running processes, and suspicious strings in the kernel module list. Using two independent tools with different codebases reduces the chance of a rootkit defeating both.
>
> [Read more ↗](https://rkhunter.sourceforge.net/)

</details>

<details>
<summary><strong>ClamAV malware scanning</strong></summary>

> **Weekly full-system scan against a broad malware signature database, updated daily.**
>
> While primarily known as an email gateway scanner, ClamAV maintains signatures for a broad range of malware including Linux ELF binaries, web shells, and malicious scripts that are commonly dropped after a server compromise. Weekly scans cover user home directories, web roots, and temporary directories — the locations where attackers most commonly drop tools. The database is updated daily via `freshclam` to stay current with newly-discovered malware.
>
> [Read more ↗](https://www.clamav.net/)

</details>

<details>
<summary><strong>Lynis CIS benchmark compliance audit</strong></summary>

> **Monthly audit of host configuration against CIS hardening recommendations, surfacing gaps in the security posture.**
>
> Lynis tests several hundred configuration checks derived from the CIS (Center for Internet Security) Benchmark for Linux — checking sysctl settings, file permissions, service configurations, package states, and more. It produces a scored report highlighting findings and recommendations. Running it monthly catches configuration drift (a package update that re-enables a disabled service, a manual change that introduced a permission weakness) before an attacker does.
>
> [Read more ↗](https://cisofy.com/lynis/)

</details>

<details>
<summary><strong>kube-bench Kubernetes CIS benchmark audit</strong></summary>

> **Monthly audit of Kubernetes node configuration against the CIS Kubernetes Benchmark (Kubernetes nodes only).**
>
> kube-bench is to Kubernetes what Lynis is to Linux: it checks the configuration of kubelet, the API server, etcd, the controller manager, and the scheduler against the CIS Kubernetes Benchmark. It verifies that insecure defaults have been overridden — anonymous authentication disabled, audit logging enabled, etcd peer TLS enforced, pod security admission configured, and more. Runs monthly on the 15th, separate from the Lynis schedule to spread I/O load.
>
> [Read more ↗](https://github.com/aquasecurity/kube-bench)

</details>

---

### Container and deployed service security

<details id="docker-daemon-hardening">
<summary><strong>Docker daemon hardening</strong></summary>

> **Enables no-new-privileges, disables inter-container communication, and sets resource limits in daemon.json.**
>
> Docker's default configuration is permissive for developer convenience. This playbook configures `daemon.json` to enable `no-new-privileges` (containers cannot gain capabilities beyond what they start with), disable `icc` (inter-container communication requires explicit network configuration, preventing containers from reaching each other by default), disable the userland proxy (uses iptables directly, smaller attack surface), and set a file-descriptor ulimit. These are host-level defaults that apply to every container even if the Compose file doesn't specify them.
>
> [Read more ↗](https://docs.docker.com/engine/security/)

</details>

<details id="weekly-sbom-cve-scan--running-docker-containers">
<summary><strong>Weekly SBOM CVE scan — running Docker containers</strong></summary>

> **Generates a software bill of materials for each running container and scans for known vulnerabilities weekly.**
>
> Trivy generates a CycloneDX SBOM (Software Bill of Materials) from each running container's image layer database and scans it against distro-specific vulnerability data (Debian Security Tracker, RHEL OVAL (Open Vulnerability and Assessment Language), Ubuntu Security Notices). Using running containers rather than all pulled images means only actively-running services are scanned — a stopped container is not a live risk. The scan uses distro OVAL data to avoid false positives from packages where the distribution has backported a fix without changing the version number.
>
> [Read more ↗](https://trivy.dev/)

</details>

<details>
<summary><strong>Weekly SBOM CVE scan — Kubernetes cluster services</strong></summary>

> **Uses trivy k8s to scan every pod across the entire cluster via the Kubernetes API from a single control-plane node.**
>
> On Kubernetes nodes, `docker ps` returns nothing because Docker is not the container runtime — containerd is. `trivy k8s cluster` uses the Kubernetes API to enumerate all running pods across all namespaces, identifies the unique images in use, scans each against the CVE database, and reports findings grouped by namespace/deployment/pod. A single invocation covers the whole cluster. Worker nodes without a kubeconfig skip the scan cleanly; control-plane nodes run it for the entire cluster.
>
> [Read more ↗](https://trivy.dev/)

</details>

<details id="criticalhigh-cve-immediate-alert">
<summary><strong>CRITICAL/HIGH CVE immediate alert</strong></summary>

> **Emails and fires a webhook the moment a critical or high-severity CVE is found in any installed package or container image.**
>
> Not all CVEs require the same urgency, ranked with the Common Vulnerability Scoring System. CRITICAL (CVSS 9.0–10.0) and HIGH (CVSS 7.0–8.9) vulnerabilities in production software typically have exploits available within days of disclosure. The scan script sends an immediate email and (if configured) a webhook notification to Slack/Discord the moment any of these are found, distinct from the weekly digest. A deduplication hash prevents the same finding from firing an alert every week — you hear about new findings, not repeated ones.
>
> [Read more ↗](https://trivy.dev/)

</details>

---

### Host intrusion detection and SIEM agent

<details id="wazuh-hids-agent-enrollment">
<summary><strong>Wazuh HIDS agent enrollment</strong></summary>

> **Connects each host to a central Wazuh manager for cross-host security event correlation and centralized log retention.**
>
> Wazuh is an open-source host-based intrusion detection system (HIDS) and SIEM agent. Each managed host runs a lightweight agent that enrolls with the manager automatically on first start using a pre-shared enrollment password. The manager correlates events across all connected hosts — detecting lateral movement patterns (a brute-force attempt against host A followed by a successful login to host B from the same IP) that per-host tools miss.
>
> [Read more ↗](https://documentation.wazuh.com/)

</details>

<details>
<summary><strong>Wazuh realtime file integrity monitoring</strong></summary>

> **Watches high-value directories with inotify for instant alerts on changes, without waiting for the next scheduled scan.**
>
> The Wazuh agent's FIM module watches `/etc/ssh`, `/etc/sudoers.d`, `/etc/pam.d`, and `/etc/sudoers` with realtime inotify monitoring — any write to these paths fires an alert to the manager within seconds, independent of the 12-hour full scan cycle. On Kubernetes nodes, `/etc/kubernetes/`, `/var/lib/kubelet/pki/`, and `/etc/containerd/` are added as realtime targets because certificate or kubeconfig changes are cluster-level security events that demand immediate attention.
>
> [Read more ↗](https://documentation.wazuh.com/)

</details>

<details id="centralized-authentication-and-audit-log-forwarding">
<summary><strong>Centralized authentication and audit log forwarding</strong></summary>

> **Streams SSH, sudo, PAM, and auditd events to the Wazuh manager for long-term retention and compliance reporting.**
>
> Local logs can be deleted by an attacker with root access. Wazuh forwards authentication events, sudo logs, PAM events, and auditd records to the central manager in real time. The manager stores them independently of the source host — even a fully-compromised and wiped host leaves its security events in the manager's database. This satisfies the "log integrity" requirement of PCI-DSS 10.5 and similar frameworks.
>
> [Read more ↗](https://documentation.wazuh.com/)

</details>

<details>
<summary><strong>Active response disabled by default</strong></summary>

> **Automated remediation is off to prevent false positives from locking out administrators.**
>
> Wazuh's active response feature can automatically block IPs, kill processes, or run scripts in response to detected threats. This is disabled by default because a misconfigured rule or a false positive during a legitimate maintenance window can lock administrators out of their own servers. CrowdSec and fail2ban (always-on roles) handle automated blocking. Active response can be enabled selectively once you have tuned the Wazuh ruleset for your environment.
>
> [Read more ↗](https://documentation.wazuh.com/)

</details>

---

### Logging and alerting

<details id="remote-syslog-over-tls">
<summary><strong>Remote syslog over TLS</strong></summary>

> **Forwards security logs to a remote server so an attacker who compromises the host cannot delete the evidence.**
>
> The most common post-compromise cleanup step is deleting or truncating log files on the compromised host. Remote syslog defeats this: events are forwarded to a separate server in real time, before any local cleanup can occur. TLS encryption prevents interception in transit. The syslog-ng client queues up to 256 MB of logs to disk when the remote server is unreachable, ensuring no events are lost during network outages or server restarts.

</details>

<details id="logwatch-daily-email-digest">
<summary><strong>Logwatch daily email digest</strong></summary>

> **Emails a morning summary of auth failures, cron events, and disk usage so administrators maintain daily situational awareness.**
>
> Security is as much about routine visibility as incident response. Logwatch parses the previous day's logs and emails a structured summary: SSH login failures and successes, cron job outcomes, disk utilization, package updates, and service start/stop events. Arriving before business hours, it creates a daily habit of reviewing system health even when nothing is actively wrong — making anomalies stand out against the established baseline.

</details>

<details id="one-year-of-local-log-retention">
<summary><strong>One year of local log retention</strong></summary>

> **Retains 52 weekly log rotations locally to satisfy audit and compliance requirements.**
>
> Many security frameworks (PCI-DSS 10.7, HIPAA) require 12 months of log retention. Logrotate is configured for weekly rotation with 52 historical copies, compressed to minimize disk use. Combined with remote syslog forwarding, logs exist in at least two independent locations for the full retention period — satisfying both the retention requirement and the integrity requirement.

</details>

<details id="nullmailer-outbound-smtp-relay">
<summary><strong>Nullmailer outbound SMTP relay</strong></summary>

> **Routes all local alert mail through an external provider so alerts survive a local mail-server compromise or outage.**
>
> Many security tools (auditd, AIDE, fail2ban, cron) deliver alerts by sending local email to root. Without an outbound SMTP relay, this mail never leaves the server. Nullmailer forwards all local mail to a configured SMTP provider (Gmail, Mailgun, Proton Mail Bridge, or any SMTP server), with disk queuing for retry when the provider is temporarily unreachable. Alerts route through an external channel that the compromised host cannot intercept.

</details>

<details id="webhook-alerts-to-slack-discord-or-mattermost">
<summary><strong>Webhook alerts to Slack, Discord, or Mattermost</strong></summary>

> **Delivers real-time security event notifications to team chat alongside email.**
>
> Email is reliable but often slow to notice. Webhook alerts to a dedicated `#security-alerts` channel provide near-instant visibility into critical events — fail2ban bans, CrowdSec detections, Falco runtime alerts, and CVE scan findings. syslog-ng routes `daemon.crit` and `daemon.warn` events from security tools to webhook endpoints. Alert grouping batches rapid-fire events (such as a bot surge triggering dozens of bans in seconds) into 2-minute windows to prevent notification fatigue.

</details>

---

### VPN and private access

<details id="wireguard-mesh-vpn">
<summary><strong>WireGuard mesh VPN</strong></summary>

> **Creates encrypted tunnels between all hosts so internal services never need to be exposed to the internet.**
>
> Services that only need to communicate with sibling servers (databases, internal APIs, replication ports) should never be reachable from the public internet, even with authentication. WireGuard creates a private encrypted network between all hosts in the inventory, using Curve25519 for key exchange and ChaCha20-Poly1305 for data encryption. Peer public keys are exchanged automatically via Ansible hostvars — no manual key distribution. Internal services bind to WireGuard addresses and are unreachable from outside the mesh.
>
> [Read more ↗](https://www.wireguard.com/)

</details>

<details id="tailscale--headscale-mesh-vpn">
<summary><strong>Tailscale / Headscale mesh VPN</strong></summary>

> **Alternative mesh VPN with automatic NAT traversal; Headscale option keeps the coordination server self-hosted.**
>
> WireGuard requires static IPs or DDNS because peers need to know each other's addresses. Tailscale's coordination layer handles dynamic addressing and NAT traversal automatically, making it practical for servers without fixed IPs or behind firewalls. The `headscale_control_url` option routes coordination through a self-hosted Headscale server instead of Tailscale's proprietary SaaS, eliminating the external cloud dependency while keeping the convenience of automatic NAT traversal.
>
> [Read more ↗](https://tailscale.com/)

</details>

<details id="port-knocking-ssh-pre-authorization">
<summary><strong>Port knocking SSH pre-authorization</strong></summary>

> **Keeps the SSH port invisible to internet scanners until an administrator sends the correct knock sequence.**
>
> Port scanners continuously probe the internet for open SSH ports to target for brute-force attacks. Port knocking keeps the SSH port closed in UFW by default — it only opens for a specific source IP for 30 seconds after that IP sends TCP connections to three secret ports in the correct sequence within a 15-second window. Automated scanners never see an open port. Port knocking is not a replacement for SSH key authentication and 2FA — it is an additional obscurity layer that reduces scanner noise.
>
> [Read more ↗](https://github.com/jvinet/knock/)

</details>

<details>
<summary><strong>Moving SSH to a non-standard port (optional, post-provisioning)</strong></summary>

> **Changing the SSH listening port reduces automated credential-stuffing noise without stopping a targeted attacker who will port-scan anyway.**
>
> Most SSH brute-force bots scan only port 22. Moving SSH to a different port eliminates this background noise from your logs and reduces the volume of events that fail2ban and CrowdSec must process. It is not a security boundary — a determined attacker will find the new port in seconds — but it is a low-cost noise reduction measure that makes real threats easier to spot.
>
> This is a post-provisioning step handled by a separate playbook to avoid mid-run connection issues:
>
> 1. Set `ssh_port` in `group_vars/all/quickstart.yml` to the desired port
> 2. Run: `ansible-playbook change-ssh-port.yml -i inventory/hosts.ini --ask-vault-pass`
> 3. Update `ansible_port` in `inventory/hosts.ini` to match
>
> The playbook opens the new port in UFW before restarting sshd, verifies sshd is listening on the new port, and only then closes the old port — so recovery is straightforward if anything fails mid-transition. See [`change-ssh-port.yml`](change-ssh-port.yml) for full instructions and recovery procedures.

</details>

---

<details>
<summary><strong>Scaling: single host to cluster</strong></summary>

The same playbook provisions a single Docker Compose server and a multi-node Kubernetes cluster. The `container_mode` variable in `group_vars/all/quickstart.yml` controls which path the [docker](roles/docker/README.md) role takes:

| Mode | What happens |
|---|---|
| `compose` | Installs Docker CE, clones `docker_projects[]` repos, creates systemd services, enables auto-update with health-check rollback. Best for single-server or small multi-host deployments. |
| `kubernetes` | Installs container runtime prerequisites and configures the host as a Kubernetes node. Cluster bootstrap (kubeadm, k3s, RKE2) is handled separately — this playbook hardens the host, not the control plane. |
| `none` | Installs Docker CE only. No orchestration, no project management. |

Every other role (hardening, firewall, auditd, IDS, scanning, logging) runs identically regardless of container mode. What changes between a single host and a cluster is the infrastructure that connects them:

**Single host (the default).** One entry in `inventory/hosts.ini` . The playbook runs top to bottom and the firewall opens only SSH. No VPN, no cross-host rules, no external management services required. This is the starting point for most deployments.

**Multi-host Compose.** Add hosts to the inventory and declare inter-service dependencies in `docker_projects[].peer_ports` . The [firewall](roles/firewall/README.md) role auto-generates source-IP-restricted UFW (Uncomplicated Firewall) rules for each peer, using VPN IPs when [WireGuard](roles/wireguard/README.md) or [Tailscale](roles/tailscale/README.md) is enabled. A syslog collector on one host receives forwarded logs from all others via the [logging](roles/logging/README.md) role. [Wazuh](roles/wazuh_agent/README.md) correlates security events across the fleet from a central manager.

**Kubernetes cluster.** Set `container_mode: kubernetes` and add all nodes to the inventory. The playbook hardens every node identically, then the Kubernetes-specific features activate:

- [auditd](roles/auditd/README.md) watches `containerd.sock`, `/etc/kubernetes/` PKI, and etcd data instead of `docker.sock`
- [sbom_scan](roles/sbom_scan/README.md) uses `trivy k8s cluster` from a control-plane node to scan every pod across all namespaces in a single pass — worker nodes skip the scan cleanly
- [security_scanning](roles/security_scanning/README.md) runs [kube-bench](https://github.com/aquasecurity/kube-bench) monthly against the CIS (Center for Internet Security) Kubernetes Benchmark
- [Wazuh](roles/wazuh_agent/README.md) adds realtime FIM for `/etc/kubernetes/`, `/var/lib/kubelet/pki/`, and `/etc/containerd/`
- [storage](roles/storage/README.md) deploys Longhorn for replicated persistent volumes with auto-generated firewall rules between nodes
- Egress filtering auto-injects per-peer rules for Kubernetes and Longhorn traffic when enabled

**Management services** run as Compose projects alongside the cluster or on dedicated hosts. The `docker_projects[]` entries in `features.yml` include ready-to-use examples for each:

| Service | Purpose | Compose example |
|---|---|---|
| Syslog collector | Receives TLS syslog from all hosts | `docs/syslog-collector/` |
| MinIO / SFTP backup | S3-compatible or SSH backup target | `docs/minio-backup/`, `docs/sftp-backup/` |
| Prometheus + Grafana | Metrics collection and dashboards | `docs/monitoring-server/` |
| Wazuh manager | Cross-host SIEM and event correlation | `docs/wazuh-server/` |
| Mattermost | Self-hosted webhook alert destination | `docs/mattermost/` |
| Headscale | Self-hosted Tailscale coordination server | `docs/headscale/` |
| Infisical | Self-hosted secrets manager (replaces vault for teams) | `docs/infisical/` |

Each management service is optional. A single-host deployment needs none of them. As you add hosts, enable the services that match your operational needs — there is no minimum cluster size and no required external dependency.

</details>

<details>
<summary><strong>Continuous integration and deployment (CI/CD)</strong></summary>

CI/CD (Continuous Integration / Continuous Deployment) is the practice of automatically testing and validating every change to your infrastructure code before it reaches a live server. Instead of editing a config file, running the playbook, and hoping nothing breaks, CI/CD catches problems (broken YAML, leaked secrets, insecure patterns, configuration conflicts) in an automated pipeline that runs on every commit or pull request.

**Why CI/CD matters for infrastructure code.** A single misplaced character in `sshd_config` can lock every admin out of a server. A secret accidentally committed to git history is exposed to everyone who has ever cloned the repository. An Ansible task missing `changed_when` will report false changes on every run, masking real drift. These are the exact kinds of errors that humans miss on manual review but automated checks catch reliably.

**What this playbook's CI pipeline checks:**

| Check | What it catches | When it runs |
|---|---|---|
| **ansible-lint** | Risky patterns (world-readable file permissions, missing `changed_when`, deprecated modules) | Every pull request |
| **yamllint** | Broken YAML structure (bad indentation, missing document start markers) | Every pull request |
| **shellcheck** | Shell scripting errors in Packer provisioning scripts (unquoted variables, missing exit checks) | Every pull request |
| **gitleaks** | Passwords, API tokens, and private keys accidentally committed to git history | Every pull request (full history scan) |
| **Configuration conflict check** | Conflicting feature flag combinations (e.g. Cloudflare Tunnel without BunkerWeb, empty admin_users) | Every pull request |
| **Packer validate** | HCL syntax errors in golden image build files for all six platforms | Every pull request |
| **Molecule role tests** | Functional tests for the SSH and firewall roles against Debian 12 and Rocky Linux 9 in Docker containers | Every pull request |
| **Trivy CVE scan** | Known vulnerabilities in container images used by this playbook | Weekly (Monday 06:00 UTC) |
| **Ansible collections audit** | Outdated Galaxy collection versions that may have security fixes | Weekly |
| **Packer golden image build** | Automated image builds for Linode and Hetzner Cloud when bootstrap roles change | Push to main |

**Supported CI platforms.** The pipeline is provided in native syntax for five platforms:

| Platform | Configuration file | Notes |
|---|---|---|
| GitHub Actions | `.github/workflows/` | Native; marketplace actions for gitleaks, Trivy, Packer |
| GitLab CI | `.gitlab-ci.yml` | Single file; pipeline schedules configured in the UI |
| Bitbucket Pipelines | `bitbucket-pipelines.yml` | Single file; scheduled pipelines configured in the UI |
| Forgejo Actions | `.forgejo/workflows/` | GitHub Actions-compatible via act_runner; marketplace actions replaced with direct CLI |
| Gitea Actions | `.gitea/workflows/` | Same as Forgejo; identical files in `.gitea/workflows/` |

Each platform's configuration translates the same five workflows. Choose the one that matches your git hosting — the checks are equivalent regardless of platform.

**How it fits into your workflow:**

1. **Make a change** — edit a role, add a variable, enable a feature
2. **Push a branch and open a pull request** — the CI pipeline runs automatically
3. **Review the results** — if any check fails, the PR shows exactly what broke and why
4. **Merge when green** — all checks pass, the change is safe to deploy
5. **Run the playbook** — `ansible-playbook playbook.yml` applies the merged change to live hosts

CI does not replace running the playbook — it validates the code *before* you run it against a real server. A green CI pipeline means "this change is syntactically correct, follows security best practices, contains no leaked secrets, and passes functional tests." It does not mean "this change will do what you intended" — that still requires reviewing the diff and understanding the change.

**Setting up CI.** The pipeline files are included in this repository and activate automatically when you push to a supported platform. The only manual setup required is:

- **Secrets** — add cloud API tokens (Linode, Hetzner) as CI/CD secrets/variables for Packer builds. The lint, test, and scan jobs need no secrets.
- **Scheduled pipelines** — GitHub Actions and Forgejo/Gitea handle schedules in the workflow file. GitLab and Bitbucket require creating a pipeline schedule in the web UI (weekly, Monday 06:00 UTC) for CVE scanning.

</details>

---

### License

<details>
<summary><strong>Apache-2.0 vs MIT licensing for security tools</strong></summary>
Apache 2.0 was chosen over the more common MIT license for two reasons specific to security tooling:

- **Explicit patent grant.** Every contributor automatically grants users a royalty-free license to any patents that cover their contribution. MIT is silent on patents entirely. For a project that touches detection algorithms, network analysis, and cryptographic configuration — areas where patents exist — this closes a gap that MIT leaves open.

- **Patent retaliation clause.** If a user of this project initiates patent litigation against any contributor alleging that the project infringes their patents, their patent license terminates immediately. This discourages companies from simultaneously benefiting from the project and attacking its contributors with patent claims.

Both licenses are equally permissive for end users: you can fork, modify, embed in proprietary infrastructure, and redistribute without obligation to release changes. The difference is only in the patent protections provided to contributors and users.
</details>
<br>

Licensed under the [Apache License, Version 2.0](LICENSE) (the "License");
you may not use this file except in compliance with the License.
You may obtain a copy of the License at

- [http://www.apache.org/licenses/LICENSE-2.0](http://www.apache.org/licenses/LICENSE-2.0)

Unless required by applicable law or agreed to in writing, software
distributed under the License is distributed on an "AS IS" BASIS,
WITHOUT WARRANTIES OR CONDITIONS OF ANY KIND, either express or implied.
See the License for the specific language governing permissions and
limitations under the License.