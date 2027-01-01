# TeamHardened

**Comprehensive, layered security hardening for Linux servers hosting any web service within containers managed by teams. All clearly explained.**

An open-source Ansible playbook that provisions a security hardened Linux server for hosting containers (rootless Podman, Docker or Kubernetes) with a comprehensive, layered security posture. Designed for administrators hoping to understand every measure they deploy more than follow a script. Any proprietary tooling it integrates with is clearly marked, alongside open-source alternatives.

**Design goals, in priority order:**
1. **Security hardening** — defense-in-depth using well-understood Linux primitives
2. **Ease of maintenance** — clear design, sensible defaults, minimal manual steps
3. **Education** — every security measure explains *why* it exists and *what threat* it mitigates

## What this playbook does to your server

<details>
<summary>What this playbook adds to a server: six layers</summary>

Traffic from the internet meets four nested layers on its way in: the network edge (firewall, port knocking, VPN, tunnel, web application firewall), access (named admin accounts, SSH key plus TOTP code, recorded sudo), the host (kernel hardening, automatic updates, fewer running services) and workloads (containers, each project in its own account), with your applications and data at the centre. Beside them, detection (audit log, intrusion detection, integrity and malware scans, runtime monitoring) watches the inner layers and hands what it finds to response and recovery (alerts by email and webhook, logs kept off the host, monitoring, backups).

</details>

![What this playbook adds to a server: six layers](docs/diagrams/layer-map.svg)

Most Linux servers run whatever their installer left on, accept logins in whatever way they were set up, and keep no record anyone could trust after a break-in. This playbook hardens a server by wrapping it in layers. Anything arriving from the internet meets them from the outside in, and each layer assumes the one before it might fail:

- **Network edge** — decides what may reach the server at all. A [firewall](roles/firewall/README.md) that denies everything not explicitly allowed, [DNS lookups encrypted](roles/dns/README.md) to a resolver you choose (Quad9 by default), and optionally [port knocking](roles/knockd/README.md), a VPN ([Tailscale](roles/tailscale/README.md), [WireGuard](roles/wireguard/README.md), or [strongSwan](roles/strongswan/README.md) for the VPN client phones and laptops have built in), [SSH as a Tor onion service](roles/tor/README.md), an outbound [Cloudflare tunnel](roles/cloudflared/README.md) and a [web application firewall](roles/bunkerweb/README.md).
- **Access** — decides who may log in and records what they do. Named [admin accounts](roles/users/README.md) and [SSH](roles/ssh/README.md) with a key *and* a one-time code; every root command is recorded.
- **Host** — makes the operating system itself harder to abuse: [kernel settings, fewer services, automatic updates](roles/base/README.md).
- **Workloads** — runs your applications in containers. Each project runs [rootless](roles/projects/README.md), in its own unprivileged account, on Podman (the default) or Docker, so a compromised project cannot reach another's data; Kubernetes nodes are also supported.
- **Detection** — watches the inner layers for what got through: the [audit log](roles/auditd/README.md), [intrusion detection](roles/ids/README.md), [integrity and malware scans](roles/security_scanning/README.md), and optionally [Falco](roles/falco/README.md), [CrowdSec](roles/crowdsec/README.md) and a [Wazuh agent](roles/wazuh_agent/README.md).
- **Response and recovery** — makes sure a person finds out and can recover: alerts by [email](roles/mail_relay/README.md) and [webhook](roles/webhook/README.md), [logs copied off the server](roles/logging/README.md), [monitoring](roles/monitoring_exporter/README.md) and [backups](roles/backup/README.md).

Ansible playbooks describe how the server *should* be and change only what differs, so running the playbook on an existing server is safe and puts back anything that drifted. Every setting has a safe default, kept in the roles beside the code that uses it. Your deployment is a directory of its own (`inventories/<name>/`) whose `settings.yml` holds only what you change, so updating the playbook never touches your choices.

**Reading the diagrams.** Every diagram in this project uses the same colours:

<details>
<summary>How to read the diagrams: colours and lines</summary>

Red is untrusted (the internet, visitors, attackers). Blue is a control that checks or blocks. Green is something protected (a service or data). Violet is detection, something that watches. Orange is the alert path, which tells someone. A solid arrow is traffic or the order of steps; a dashed violet arrow means watches.

</details>

![How to read the diagrams: colours and lines](docs/diagrams/legend.svg)

The [diagram style guide](docs/diagrams/README.md) explains how to draw one.

**Where to go next.** Each step builds on the one before:

1. The layers above.
2. [Cybersecurity fundamentals](#cybersecurity-fundamentals): the ideas behind every measure.
3. A feature's README, linked from each layer above and from [Security measures](#security-measures): what the feature is for, how it is hardened, and how to check it.
4. The code itself. Each README ends with "Where it lives in the code": links to the settings' defaults and to the templates and tasks that implement each measure, whose comments explain every line.

**New to running a server?** [Running a server](docs/running-a-server.md) walks through the first day, the routine after it, and who may do what. [If you've always done it another way](docs/coming-from.md) sets familiar habits beside what replaces them, and what each extra step buys. [Tools that help](docs/tools.md) suggests phone apps, hardware keys and registrars, [Passwords and shared secrets](docs/passwords-and-secrets.md) how to keep the secrets a server needs and replace them when someone leaves, [Habits that keep a server safe](docs/security-habits.md) the precautions beyond the server (phishing, your workstation, backups, what to do when something looks wrong), and the [glossary](docs/glossary.md) explains the words.

---
Expand (▶) sections below to read what each does and why it matters.


## Requirements

| Distribution | Family | MAC | Tier | Support EOL |
|---|---|---|---|---|
| [Debian 13 "Trixie"](docs/distributions.md#debian-13-trixie) | Debian | AppArmor | 1 | [2028 (2030 LTS) 🡽](https://wiki.debian.org/LTS) |
| [Ubuntu Server 26.04 LTS](docs/distributions.md#ubuntu-server-2604-lts) | Debian/Ubuntu | AppArmor | 1 | [2031 (2036 Pro) 🡽](https://ubuntu.com/about/release-cycle) |
| [Rocky Linux 10](docs/distributions.md#rocky-linux-10) / [AlmaLinux 10](docs/distributions.md#almalinux-10) | RHEL | SELinux | 1 / 2 | 2035 ([Rocky 🡽](https://rockylinux.org/download "planned EOL"), [Alma 🡽](https://wiki.almalinux.org/release-notes/)) |
| [openSUSE Leap 16.1](docs/distributions.md#opensuse-leap-161) | SUSE | SELinux | 2 | [2028 🡽](https://en.opensuse.org/Lifetime) |

Each row is the newest long-term release of its distribution. The tier says how each is tested: Tier 1 by CI on every change, Tier 2 by hand on VMs. Every distribution gets the same fixes, and each can be looked after by its own maintainers ([Supported distributions](docs/distributions.md), which also says how one is added or retired). Support EOL is the end of free security updates, linked to the vendor's schedule; the bracketed date is the paid or community extension (Debian LTS, Ubuntu Pro). openSUSE Leap 16.0 is still accepted until its own end of life, in October 2027; upgrade such a host in place to 16.1 before then.

The playbook refuses to run on any other release (including older releases of these distributions) and explains how to upgrade or rebuild. To run anyway at your own risk, set `unsupported_distro_enabled: true` in `settings.yml` — every run then prints a warning instead of stopping.

**Ubuntu** is the easiest starting point — it has the largest community, and the most third-party documentation.

**Server size**, estimated from the figures measured in [REQUIREMENTS.md](REQUIREMENTS.md), which also lists what the machine you run Ansible from needs:

| Configuration | CPU | RAM | Disk |
|---|---|---|---|
| Quick start: the defaults, with the WordPress site and its WAF on rootless Podman | 2 cores | 4 GB (3 GB at the least) | 20 GB, plus the site's data |
| Every feature on, at its peak: also the WAF's UI, Suricata, CrowdSec, Falco, CVE scans, backups, Wazuh, a Cloudflare tunnel, both honeypots and a remote desktop session | 4 cores | 6 GB | 30 GB, plus your data and any local backup repository |
| Rootless Docker instead of Podman | | add 0.2 GB for the first project and 0.1–0.15 GB for each further one (the WAF is one) | |
| A Kubernetes node | | add 0.15–0.3 GB, plus your Kubernetes distribution's own needs | add your data × the Longhorn replica count |
| The monitoring server | add 1 core | add 0.7–1.5 GB | add 1.5 GB, plus 2–3 GB of metrics per 10 hosts kept 30 days |

Every run adds up what the features you enabled need, and warns when the server has less memory or disk; it also measures the server's speed, to give its long jobs (AIDE's baseline, a project's first start) and Ansible's own wait enough time on a slow server ([how](docs/design/resource-plan.md)).

<details>
<summary><strong>Install prerequisites on Windows (within WSL), Mac, or Linux</strong></summary>

> Prepare the workstation you will run the playbook from (not the target server):
>
> | Workstation OS | Commands |
> |---|---|
> | **Linux** (Debian/Ubuntu) | `sudo apt install python3 python3-venv sshpass git` |
> | **Linux** (Fedora) | `sudo dnf install python3 sshpass git` |
> | **Linux** (RHEL/Rocky/Alma 9) | `sudo dnf install python3.12 sshpass git` — then use `python3.12` in place of `python3` below |
> | **macOS** | `brew install python hudochenkov/sshpass/sshpass git` (requires [Homebrew 🡽](https://brew.sh/)) |
> | **Windows** | Install [WSL 2 🡽](https://learn.microsoft.com/en-us/windows/wsl/install) (Ubuntu), then `sudo apt install python3 python3-venv sshpass git` inside WSL |
>
> - **Python 3.12 or newer** — Ansible is written in Python. Check with `python3 --version`; older releases (Ubuntu 22.04's 3.10, for example) are too old for current Ansible.
> - **sshpass** — needed only for the first run (`-k` flag), which logs in with the provider's password before any admin account exists. Not needed for subsequent runs.
> - **git** — to clone this repository and manage changes
>
> Clone the repository with its [sample projects](samples/README.md), which are git submodules:
>
> ```bash
> git clone --recurse-submodules https://codefloe.com/TeamHardened/TeamHardened.git
> cd TeamHardened
> ```
>
> Then, from the cloned repository, install Ansible itself into a **virtual environment** — a private folder (`.venv/`) holding the exact tool versions this playbook is tested with, isolated from anything else on your workstation:
>
> ```bash
> python3 -m venv .venv
> . .venv/bin/activate                      # run this in each new terminal before using Ansible
> pip install -r ci/requirements.txt         # exact, tested versions of Ansible and its tools
> ansible-galaxy collection install -r requirements.yml
> ```
>
> Why not `apt install ansible`? Distribution packages lag behind and differ between releases, and the pinned collections in `requirements.yml` need **ansible-core 2.18 or newer** — Ubuntu 24.04 ships 2.16 and Debian 12 ships 2.14. If you prefer the distribution package anyway, confirm `ansible --version` reports `core 2.18` or newer, then run only the `ansible-galaxy` line above.
>
> Ansible runs over SSH from your workstation — it does not need to be installed on the target server. Python 3 is the only prerequisite on the target (pre-installed on all supported distributions).

</details>
<br>

## Quick start

**Configuration:** The playbook runs as-is for a sensible hardened baseline — interactive prompts collect any required values on first run. Better still, review and pre-configure the options for your situation: the goal is to understand each security measure and tailor it to your threat model.

A deployment is one directory, `inventories/production/` unless you name another with `-i`. You need not prepare it: when it does not exist yet, the first run [asks for your server](playbook.yml#L38 "§doc playbook.new-deployment") (its host name, address and SSH port), [shows you its SSH host key](tasks/new-deployment.yml#L107 "§doc playbook.host-key") to compare with your provider's console, and creates the directory before provisioning. Keep it in a private repository of its own (it names your servers and admins). [inventories/example/](inventories/example/hosts.yml) explains every field, for adding servers and groups later.

**Or start from a profile** that matches how much attention you can give the server and who might target it: copy it to `inventories/production/` before the first run, and the run keeps its settings. Each profile's README says whom it suits, what it protects against, what it costs, what it leaves out, and the steps after the first run.

| Profile | For |
|---|---|
| [Low maintenance](inventories/profiles/low-maintenance/README.md) | a personal site or a club; one admin, a few minutes a month |
| [Small business](inventories/profiles/small-business/README.md) | a company's web services; a few admins, a weekly look, SSH over Tailscale |
| [High assurance](inventories/profiles/high-assurance/README.md) | a likely target of skilled, patient attackers; hardware keys, WireGuard only, reviewed changes |

| File in `inventories/production/` | What it holds |
|---|---|
| `hosts.yml` | Your servers: their addresses, the SSH port (`ansible_port`), host names, groups, per-host values (the first run writes it for one server) |
| `group_vars/all/settings.yml` | Only what you change from the defaults: features (VPN, backups, WAF, monitoring), tuning |
| `group_vars/all/prompted.yml` | The first run's answers (host name, admin accounts and SSH keys, the alert email and its relay), written by the playbook |
| `group_vars/all/secrets.yml` | Encrypted secrets: the SMTP password, API tokens, VPN keys (the first run creates it) |

Ansible reads every other file in the directory as inventory too, except names starting with `.` and the kinds `ansible.cfg` [tells it to skip](ansible.cfg#L3) (notes, scripts, keys, JSON): keep anything else of yours in a folder whose name starts with `.`.

Every setting, its default and why it is set that way are in the roles: each role's `defaults/main.yml`, and for settings several roles share, [roles/common/defaults/main/](roles/common/defaults/main/). A value in your `settings.yml` wins over all of them.


**A first website, from the prompts alone:** on a host with no projects, the first run offers a website behind the WAF, with a free certificate. Give it the site's host name (its DNS already pointing at the server), then press Enter for the [hardened WordPress sample](samples/wordpress/README.md), or give a Git repository with a Compose file of your own. For the sample, the playbook completes WordPress's installer itself, so no visitor can claim the site first. The profiles above start with the same sample: their first run asks for its host name.

**1. The first run**, as the account your server came with, since no admin account exists yet. Pick the row for how the server was made:

| Your server | Log in as | At "BECOME password" |
|---|---|---|
| A cloud server with a root password from the provider | `-u root -k`, and that password | press Enter |
| One you installed yourself (Ubuntu, or Debian without a root password) | `-u <installer-account> -k`, the account the installer created; log in to it once by hand first (`ssh <installer-account>@<server>`), to check and trust the host's key | the same password |
| A cloud server made with `scripts/servers/first-boot.sh` ([docs/servers-by-hand.md](docs/servers-by-hand.md)) | `-u <your-admin-name>`, with your key | press Enter |

```bash
. .venv/bin/activate        # once per terminal (see the prerequisites above)
ansible-playbook playbook.yml -i inventories/production -u root -k
```

Without `inventories/production`, the run asks for your server and creates it; without its `secrets.yml`, it asks for the mail login and a new vault password, and creates the file, encrypted. It ends with your next steps.

**2. Each admin logs in once**, to set up their one-time code and, for superusers, a sudo password: `ssh -t <your-admin-name>@<server>`.

**3. Every run after that** is made as your own account. Ansible cannot type a one-time code, so first open one logged-in connection to each host, which Ansible then reuses ([why](roles/ssh/README.md#running-the-playbook-after-enrollment); with a jump host, `ssh_jump_host`, one code serves every host). Each run asks for your sudo password ("BECOME password") and the vault password:

```bash
scripts/ansible-connect.py -i inventories/production
ansible-playbook playbook.yml -i inventories/production --ask-vault-pass
scripts/ansible-connect.py -i inventories/production --close
```

**Everyday variations:**

```bash
# Dry run: what a run would change, changing nothing
ansible-playbook playbook.yml -i inventories/production --check --diff --ask-vault-pass

# One role (the checks and settings every run needs still run, tagged "always":
# never add --skip-tags always)
ansible-playbook playbook.yml -i inventories/production --tags <role_name> --ask-vault-pass

# A security fix out now: install it on every host at once, restart what used
# the old code, and list the hosts that need a reboot (docs/security-updates.md)
ansible-playbook emergency-patch.yml -i inventories/production --ask-vault-pass

# Change a secret: opens it decrypted in $EDITOR (vi when unset; EDITOR=nano for nano),
# and encrypts it again when you save and quit
ansible-vault edit inventories/production/group_vars/all/secrets.yml
```

[Running a server](docs/running-a-server.md) shows the whole setup step by step, the routine that follows, and how to share the work.

**Or create the servers from golden images:** [packer/](packer/README.md) builds an image with the bootstrap roles already applied, and [launch.yml](roles/launch/README.md) creates the servers you list in `hosts.yml` from it, on Linode, Hetzner Cloud, Proxmox VE or vSphere. Each new server is hardened from its first boot, so the first run above becomes each admin's first login and the full run. This is optional: servers you already have need neither Packer nor `launch.yml`. **Making the servers by hand** (Hyper-V, Proxmox VE, vSphere, or a Linode or Hetzner server from the provider's image): [scripts that create or check them](docs/servers-by-hand.md) set what the playbook cannot reach from inside, such as Secure Boot, the hypervisor's network guards, and the provider account's two-factor login.

```bash
ansible-playbook launch.yml -i inventories/production --ask-vault-pass
```

**Updating a host you provisioned earlier:** after pulling a newer version of this repository, read [CHANGELOG.md](CHANGELOG.md) from the date of your last run. Entries marked ⚠️ need action before you run the playbook again.

## Architecture

`playbook.yml` runs the roles in this order on every host:

<details>
<summary>The order playbook.yml runs its roles</summary>

Seven stages run top to bottom on every host. pre_tasks, tagged always: check the distribution and settings, ask for placeholders, derive alert_email. Bootstrap, tagged bootstrap and safe on a fresh server: base, users, ssh, firewall. Remote access: knockd, tailscale, cloudflared, wireguard, all off by default. Audit, logs, containers: auditd, logging, docker (the root daemon, where one is needed), monitoring_exporter and monitoring_server (both off by default), projects (container_platform podman or docker), and k8s_storage, off by default. Alerting and detection: mail_relay, webhook (off by default), crowdsec (off by default), ids, falco (off by default), wazuh_agent (off by default), security_scanning. Optional services, all off by default: gui, backup, bunkerweb, sbom_scan. post_tasks: prune stale firewall rules, check logrotate, print a summary.

</details>

![The order playbook.yml runs its roles](docs/diagrams/playbook-order.svg)

The order keeps a first run safe. Bootstrap puts admin accounts, key + TOTP SSH and the default-deny firewall in place while the server still listens on port 22; remote access is ready before any service starts; detection runs after what it watches. Because the `pre_tasks` are tagged `always`, they also run before a single role chosen with `--tags`. Most roles that are off still run (the remote-access roles, webhook, gui, backup and the monitoring roles), to remove themselves from a host that had them.

| Directory | Purpose |
|---|---|
| roles/ | Playbook roles (in order run) — [base](#kernel--system-hardening), [users](#user-and-account-management), [ssh](#ssh-hardening), [firewall](#firewall), [knockd](#vpn-and-private-access), [tailscale](#vpn-and-private-access), [cloudflared](#vpn-and-private-access), [wireguard](#vpn-and-private-access), [auditd](#audit-logging), [logging](#logging-and-alerting), [docker](#container-and-deployed-service-security), [k8s_storage](#kubernetes-storage), [mail_relay](#logging-and-alerting), [webhook](#logging-and-alerting), [crowdsec](#intrusion-detection), [ids](#intrusion-detection), [falco](#runtime-security), [wazuh_agent](#host-intrusion-detection-and-siem-agent), [security_scanning](#file-integrity-and-malware-detection), [gui](#remote-graphical-access), [backup](#backups), [bunkerweb](#web-application-firewall), [monitoring_exporter](#host-monitoring), [monitoring_server](#host-monitoring), [sbom_scan](#container-and-deployed-service-security); and [launch](roles/launch/README.md), which `launch.yml` runs before them, to create servers from the golden images |
| [packer/](packer/README.md) | Golden image builds — pre-baked bootstrap hardening for Linode, Hetzner, Proxmox, vSphere, VirtualBox, and Hyper-V; `launch.yml` creates servers from them on the first four |
| [ci/](ci/README.md) | CI pipeline helpers — conflict checker, pip requirements, lint configuration |
| [tests/kernel/](tests/kernel/README.md) | Tests that need a real kernel, run against throwaway VMs (one per distribution): the auditd role's rules |
| [molecule/](molecule/README.md) | Molecule test scenarios, one or more per role that can be tested in containers (ssh, firewall, knockd, tailscale, wireguard, mail_relay, webhook, ids, docker_root, projects_podman, wazuh_agent, security_scanning, gui, backup, bunkerweb, monitoring_exporter, monitoring_server), on Debian 13, Ubuntu 26.04 or Rocky Linux 10 depending on the scenario |
| [sbom/](sbom/README.md) | SBOM (Software Bill of Materials) and VEX (Vulnerability Exploitability eXchange) for CVE scan false-positive suppression |

**Sample projects** to start from are in [samples/](samples/README.md): the hardened WordPress site the profiles start with, honeypots, and the companion servers the settings refer to (a syslog collector, backup targets, a Wazuh server, chat, a secrets manager). Each one is a repository of its own, pinned here to a released version, and its README says where it runs and how it is hardened.

> [!IMPORTANT]
> **Deployed service security is your responsibility**
>
> This playbook secures the host — the operating system, firewall, SSH, the container runtime, and audit trail. It does **not** secure the applications you run inside containers: a hardened host running a misconfigured WordPress instance with default credentials is still a compromised WordPress instance waiting to happen. The boundary is deliberate — host hardening is general-purpose, but application security is specific to each deployed service and belongs to the admins and project owners who understand it.
>
> At the host level, deployed services benefit from [one unprivileged account per project](roles/projects/README.md#separate-accounts) (rootless Podman, the default; on Docker hosts, [daemon hardening](roles/docker/README.md#docker-daemon-hardening)), [Falco runtime detection](roles/falco/README.md#falco-ebpf-runtime-monitoring), [weekly CVE scanning](roles/sbom_scan/README.md#weekly-sbom-cve-scan--running-docker-containers), and [network isolation](roles/firewall/README.md#default-deny-inbound-policy). What remains your responsibility per service:
>
> - **Application-layer security** — authentication, input validation, session management, secure headers. A containerized web application has the same [OWASP Top 10 🡽](https://owasp.org/www-project-top-ten/) vulnerabilities as any other.
> - **Dependency management** — the host patches OS packages; your application's `package.json`, `requirements.txt`, or `composer.lock` are yours to maintain.
> - **Secrets within containers** — never baked into images or saved to repos. Use Compose secrets (Podman keeps them in each project account's private store) or environment variables from a vaulted secrets manager.
> - **Image provenance** — trusted registries, verified signatures, and pinned digests rather than mutable tags like `latest` .
>
> Two host-level features are offered to narrow the gap. The [bunkerweb](roles/bunkerweb/README.md) role deploys a web application firewall (NGINX reverse proxy with the OWASP ModSecurity Core Rule Set) that can block common attack patterns (SQL injection, cross-site scripting, path traversal) before they reach any web application. Specific rule exclusions (false positives) will require per-application tuning. There is also [weekly CVE scanning of every running container](roles/sbom_scan/README.md#weekly-sbom-cve-scan--running-docker-containers) to help stay on top of new vulnerabilities as they are discovered. Subscribe to the security announcements of each application you host as well.
>
> The general principle: this playbook builds a hardened foundation. What you run on it — and how securely you configure it — determines your actual security posture.

<details>
<summary><strong>Scaling: single host to cluster</strong></summary>

> The same playbook provisions a single server, several servers and a Kubernetes cluster. One setting chooses the path: `container_platform` (`settings.yml`) says what runs the containers. A fourth value, `docker_root`, gives a host only the hardened root Docker daemon, for containers you run by hand ([docker](roles/docker/README.md)):
>
> | | Rootless Podman (default) | Rootless Docker | Kubernetes |
> |---|---|---|---|
> | **Setting** | `container_platform: podman` (default) | `container_platform: docker` | `container_platform: kubernetes` |
> | **Projects** (`projects[]`) | entries with a `repo`: the Compose file, run as `project-<name>` with auto-update and health-check rollback | the same entries, files and services | entries with a `kubernetes:` section: a Service your cluster runs, served by the WAF, its CVE findings sent to its project-admins; cluster bootstrap (kubeadm, k3s, RKE2) is separate |
> | **Isolation** | [one unprivileged account per project](roles/projects/README.md#separate-accounts), its own UID range and outbound rules; images pulled and verified by a separate account | the same accounts, ranges, rules and images, each account with [its own daemon](roles/projects/README.md#docker-engine) | containerd on each node; pods isolated by the cluster's policies |
> | **Published ports** | ordinary sockets: open only when listed in `public_ports` or `peer_ports` | the same | hostPorts and NodePorts bypass the host firewall |
> | **Memory**, engine per project | ~20–35 MB | ~110–230 MB, for its daemon ([REQUIREMENTS.md](REQUIREMENTS.md#what-each-project-costs)) | the cluster's own components on each node |
> | **WAF** | its own account | its own account and daemon | in the cluster |
> | **Best for** | one server, or a few | images or tools that need Docker itself | many nodes, or workloads that need the cluster's scheduling |
>
> One `projects` list serves all three, with the same `name`, `project_admins`, `waf:`, `public_ports` and `peer_ports` everywhere, so a project moves between runtimes by gaining a section, not by being rewritten: on Podman and Docker hosts it is also the same account, directory (`projects_dir`), service (`project-<name>`), groups and log command (`project-logs`). A root Docker daemon runs only on Kubernetes nodes, `container_platform: docker_root` hosts (Docker CE only, for containers you manage yourself) and the monitoring server. A host's engine cannot change under its projects, since each engine keeps its own volumes ([Changing a host's engine](roles/projects/README.md#changing-a-hosts-engine)).
>
> The hardening roles (base, users, SSH, firewall policy, IDS, scanning, logging) run identically on all three. The roles that touch containers adapt to the runtime, and each explains how in its **On your runtime** section. For example:
>
> - [auditd](roles/auditd/README.md#on-your-runtime) records changes to the project accounts and configuration, every use of a root Docker socket, or containerd and the cluster PKI;
> - [sbom_scan](roles/sbom_scan/README.md#on-your-runtime) scans each project's images through its own account, each container on a root Docker daemon, or every pod from a control-plane node;
> - [BunkerWeb](roles/bunkerweb/README.md#on-your-runtime) runs as its own account, on the host's network, or in the cluster.
>
> What else changes with scale is the infrastructure that connects the hosts:
>
> **Single host (the default).** One entry in `hosts.yml` . The firewall opens only SSH; no VPN, cross-host rules, or external management services are required.
>
> **Several hosts.** Add hosts to the inventory and declare which project ports other hosts use in `projects[].peer_ports` (Podman and Docker alike). The [firewall](roles/firewall/README.md) role auto-generates source-IP-restricted rules for each peer, using VPN IPs when [WireGuard](roles/wireguard/README.md) or [Tailscale](roles/tailscale/README.md) is enabled; the [logging](roles/logging/README.md) role forwards logs to a central collector; and [Wazuh](roles/wazuh_agent/README.md) correlates security events across the fleet. Each host can use its own runtime.
>
> **Kubernetes cluster.** Set `container_platform: kubernetes` and add all nodes to the inventory. Every node is hardened identically, and the Kubernetes-aware roles adapt: [security_scanning](roles/security_scanning/README.md) adds a monthly [kube-bench 🡽](https://github.com/aquasecurity/kube-bench) CIS audit, [Wazuh](roles/wazuh_agent/README.md) adds realtime integrity monitoring for cluster credentials, [BunkerWeb](roles/bunkerweb/README.md#kubernetes) protects cluster Services, and [k8s_storage](roles/k8s_storage/README.md) prepares the nodes for Longhorn replicated volumes, with firewall rules between nodes generated automatically.
>
> **Management services** (syslog collector, REST server/SFTP backup targets, Wazuh manager, Mattermost, Infisical) run as Docker Compose stacks on dedicated hosts, and Prometheus + Grafana on the [monitoring server](roles/monitoring_server/README.md) — each has a ready-to-use guide linked under [Architecture](#architecture). All are optional: a single-host deployment needs none of them, and there is no minimum cluster size.

</details>

<details>
<summary><strong>Continuous integration and deployment (CI/CD)</strong></summary>

> CI/CD (Continuous Integration / Continuous Deployment) is the practice of automatically testing every change to your infrastructure code before it reaches a live server. A single misplaced character in `sshd_config` can lock every admin out; a secret committed to git history is exposed to everyone who has ever cloned the repository. These are exactly the errors humans miss on manual review but automated checks catch reliably.
>
> Every pull request runs **ansible-lint**, **yamllint**, **shellcheck**, **gitleaks** (full-history secret scan), a **configuration conflict check** and **Packer validation**; every push to `main` adds the **Molecule role tests** its changes need, on a runner of your own (they need privileged containers and hours of runner time, more than a hosted plan allows); weekly scheduled jobs add a **Trivy CVE scan** and an **Ansible collections audit**. See [ci/README.md](ci/README.md) for what each tool catches, how to run every check locally, and [where Molecule runs](ci/README.md#where-molecule-runs).
>
> The same pipeline is provided in native syntax for five platforms and activates automatically when you push to one (Molecule only once you give it a runner):
>
> | Platform | Configuration |
> |---|---|
> | GitHub Actions | `.github/workflows/` |
> | GitLab CI | `.gitlab-ci.yml` |
> | Bitbucket Pipelines | `bitbucket-pipelines.yml` |
> | Forgejo / Gitea Actions | `.forgejo/workflows/` and `.gitea/workflows/` |
>
> The only manual setup: add cloud API tokens (Linode, Hetzner) as CI secrets if you want Packer image builds, and create the weekly schedule in the web UI on GitLab and Bitbucket (GitHub and Forgejo/Gitea schedule it in the workflow file itself).
>
> The workflow this enables: push a branch, open a pull request, let the pipeline run, and merge only when green. A green pipeline means the change is syntactically correct, follows best practices, and leaks no secrets — it does not mean the change does what you intended. That still requires reviewing the diff. CI validates the code; `ansible-playbook playbook.yml` still applies it to live hosts.

</details>

---

## Cybersecurity fundamentals

If you are new to server administration or security, this section introduces the core principles behind every measure in this playbook. Understanding *why* these principles matter will help you make informed decisions about which measures to enable, how to respond when something triggers an alert, and how to evaluate security advice you encounter elsewhere. Expand any topic below to learn more.

---

<details id="the-cia-triad">
<summary><strong>The CIA Triad — confidentiality, integrity, availability</strong></summary>

> **Every security measure exists to protect one or more of three properties: keeping secrets secret, keeping data trustworthy, and keeping services running.**
>
> The CIA Triad is the framework security professionals use to evaluate threats and prioritize defenses — every attack targets at least one of these properties, and every countermeasure protects at least one:
>
> - **Confidentiality** — information is accessible only to those authorized to see it. Enforced here through [secrets management](#secrets-management), [password authentication disabled](roles/ssh/README.md#password-authentication-disabled), [remote syslog over TLS](roles/logging/README.md#remote-syslog-over-tls), and [core dumps disabled](roles/base/README.md#core-dumps-disabled-four-layers).
>
> - **Integrity** — data has not been tampered with, and every change is attributable. [AIDE file integrity monitoring](roles/security_scanning/README.md#aide-cryptographic-file-integrity-monitoring) detects unauthorized changes to system files, [audit rule immutability](roles/auditd/README.md#audit-rule-immutability--e-2) protects the audit trail itself, and [exclusive authorized_keys management](roles/users/README.md#exclusive-authorized_keys-management) removes any SSH key the playbook did not place.
>
> - **Availability** — services remain accessible to authorized users when needed. [SYN flood protection](roles/base/README.md#syn-flood-protection) and [automatic OS security updates](roles/base/README.md#automatic-os-security-updates) defend it; [backup and disaster recovery](#backup-and-disaster-recovery) is the last-resort safeguard when everything else fails.
>
> Most security decisions trade these properties against each other: encryption protects confidentiality but adds latency; two-factor authentication protects access integrity but slows login. Knowing which property a measure protects — and which it costs — leads to informed decisions rather than blindly enabling everything.

</details>

<details id="attack-surfaces">
<summary><strong>Attack surfaces</strong></summary>

> **Every piece of software listening on the network, every open port, and every running service is a door an attacker can try to open.**
>
> An "attack surface" is the sum of all the points where an unauthorized user could try to enter or extract data. Every extra service *could* have an undiscovered vulnerability — a zero-day in a service you don't even use is just as dangerous as one in a service you depend on. The most effective reduction is removing what you don't need:
>
> - **Uninstall unnecessary software.** A package that isn't installed can't be exploited — see [Insecure protocol removal](roles/base/README.md#insecure-protocol-removal) .
> - **Disable unused services.** A daemon that isn't running can't be reached — see [Unused service disabling](roles/base/README.md#unused-service-disabling) .
> - **Close unnecessary ports.** A port that isn't open can't be scanned — see [Default-deny inbound policy](roles/firewall/README.md#default-deny-inbound-policy) .
> - **Restrict outbound access.** A compromised host that can't call home is limited in what it can do — see [Egress filtering (optional)](roles/firewall/README.md#egress-filtering) .
>
> Think of it as locking every door and window in your house, then unlocking only the front door: the front door isn't impenetrable, but an intruder can no longer walk in through the garage.

</details>

<details id="threat-modeling-and-threat-profiles">
<summary><strong>Threat modeling and threat profiles</strong></summary>

> **Not all attackers are the same — understanding who might target you determines which defenses are worth the operational cost.**
>
> A "threat model" answers four questions: What are you protecting? Who might attack it? How would they do it? What is the impact if they succeed? Attackers generally fall into three categories:
>
> - **Opportunistic bots** — automated scanners probing every IP address on the internet for default passwords and unpatched services. They target *everyone*, not you specifically, and account for the vast majority of attacks any server will see. Basic hardening (strong authentication, patching, firewall rules) stops virtually all of them.
> - **Targeted criminals** — human attackers motivated by financial gain, after the data you hold or using you as a stepping stone to a higher-value target. They invest time in reconnaissance, so layered defenses, intrusion detection, and monitoring are needed to detect and respond.
> - **Nation-state actors** — government-sponsored groups with zero-day exploits, custom malware, and the patience to maintain access for years. If they are in your threat model, the goal shifts from "prevent all compromise" to "detect compromise quickly and limit its impact."
>
> Most servers running this playbook face the first two categories. The layered approach here — bots stopped by basic hardening, targeted attackers detected by [CrowdSec](roles/crowdsec/README.md#crowdsec-collaborative-ids-with-firewall-bouncer) and [Falco](roles/falco/README.md#falco-ebpf-runtime-monitoring), sophisticated intrusions leaving traces in [audit logs](roles/auditd/README.md#identity-file-monitoring) and [remote syslog](roles/logging/README.md#remote-syslog-over-tls) — addresses multiple threat levels without requiring you to operate like a government security agency.
>
> Security has diminishing returns: the first 90% of risk reduction comes from straightforward measures (patching, strong authentication, firewalls), the next 9% from significant effort (IDS, SIEM, log analysis), and the final 1% from dedicated security staff with a budget to match. Know where you are on that curve.

</details>

<details id="defence-in-depth">
<summary><strong>Defence in depth</strong></summary>

> **No single security measure is sufficient — layers work together so that when one fails, others still protect you.**
>
> Every security control eventually fails: software has bugs, configurations drift, zero-days exist, administrators make mistakes. If your entire posture depends on one measure (say, a firewall) then a single bypass means total compromise. Layering places independent controls at different points so an attacker must defeat several in sequence. Consider how this playbook protects SSH access:
>
> 1. [Port knocking SSH pre-authorization](roles/knockd/README.md#port-knocking-ssh-pre-authorization) hides the SSH port from scanners entirely.
> 2. [SSH rate limiting](roles/firewall/README.md#ssh-rate-limiting) at the UFW level drops connections that arrive too fast, before the SSH daemon even sees them.
> 3. [MaxAuthTries and MaxStartups rate limiting](roles/ssh/README.md#maxauthtries-and-maxstartups-rate-limiting) in the SSH daemon itself limits authentication attempts per connection.
> 4. [Password authentication disabled](roles/ssh/README.md#password-authentication-disabled) eliminates brute-force password attacks entirely.
> 5. [Public key + TOTP two-factor authentication](roles/ssh/README.md#public-key--totp-two-factor-authentication) requires two independent factors to log in.
> 6. [AllowGroups restriction](roles/ssh/README.md#allowgroups-restriction) limits which accounts can even attempt SSH login.
> 7. [fail2ban SSH brute-force banning](roles/ids/README.md#fail2ban-ssh-brute-force-banning) bans IPs after repeated failures.
> 8. [CrowdSec collaborative IDS with firewall bouncer](roles/crowdsec/README.md#crowdsec-collaborative-ids-with-firewall-bouncer) bans the addresses it sees attacking in the logs, and with the optional [community blocklist](roles/crowdsec/README.md#community-blocklist) pre-bans addresses other servers reported.
>
> The same layers in the order a connection meets them (`*` = off by default):
>
> <details>
> <summary>The layers an SSH connection meets</summary>
>
> A new connection to the SSH port meets five checks in order; failing one stops it there. One, the ban list: an address banned by fail2ban or CrowdSec (off by default) is blocked ahead of UFW’s rules. Two, port knocking (off by default): without the knock the connection is dropped and the port looks closed. Three, the UFW limit rule: too many new connections are dropped; an address that sent a valid knock has its own allow rule and skips it. Four, sshd: MaxStartups and AllowGroups, or it refuses the connection. Five, a valid key and TOTP code within MaxAuthTries 3, or it disconnects and logs the failure. A dashed arrow shows that logged failures feed the next ban. Through every layer, the session opens and auditd records every command with the admin’s audit UID.
>
> </details>
>
> ![The layers an SSH connection meets](docs/diagrams/ssh-layers.svg)
>
> If any one of these layers fails (say, a bug in the TOTP implementation) the remaining seven still stand — redundancy is the point. The same principle runs through the whole system: [audit rule immutability](roles/auditd/README.md#audit-rule-immutability--e-2) preserves logs if an attacker gains root, [remote syslog](roles/logging/README.md#remote-syslog-over-tls) preserves them if the host is wiped, and [core dumps are disabled at four independent layers](roles/base/README.md#core-dumps-disabled-four-layers) because any single layer can be bypassed.

</details>

<details id="zero-trust">
<summary><strong>Zero trust</strong></summary>

> **Never trust, always verify — no user, device, or network segment gets implicit access to anything.**
>
> Traditional security draws a perimeter (the firewall) and treats everything inside it as trusted — which fails the moment an attacker gets past it via a compromised container, a stolen VPN credential, or a malicious insider. Zero trust assumes there is no "inside": every request must prove its identity and authorization, wherever it comes from.
>
> - **No implicit network trust.** The [Default-deny inbound policy](roles/firewall/README.md#default-deny-inbound-policy) blocks all connections by default, even from hosts on the same network; internal ports open only to specific peer IPs via [Peer-to-peer port restriction](roles/firewall/README.md#peer-to-peer-port-restriction).
> - **Encrypted inter-host traffic.** The [WireGuard](roles/wireguard/README.md#wireguard-mesh-vpn) and [Tailscale / Headscale](roles/tailscale/README.md#tailscale--headscale-mesh-vpn) mesh VPNs encrypt all traffic between hosts.
> - **Authentication at every boundary.** SSH requires [two independent factors](roles/ssh/README.md#public-key--totp-two-factor-authentication) and [admin group membership](roles/ssh/README.md#allowgroups-restriction); sudo requires re-authentication. Being on the network is never sufficient to gain access.
> - **Container isolation.** On Podman hosts (the default) [each project runs as its own unprivileged account](roles/projects/README.md#separate-accounts), with its own network and its own [outbound rules](roles/projects/README.md#firewall): one project cannot reach another's containers or files. On Docker hosts [daemon hardening](roles/docker/README.md#docker-daemon-hardening) disables inter-container communication, so each container must be explicitly networked with its peers.
>
> Zero trust is a design principle, not a product. Every time you add a service, ask: "What happens if the host next to this one is compromised?" If the answer is "it can reach this service without authentication," you have implicit trust to eliminate.

</details>

<details id="strong-authentication">
<summary><strong>Strong authentication</strong></summary>

> **A password alone is not authentication — it is a single secret that can be guessed, stolen, phished, or leaked.**
>
> Strong authentication requires independent factors from different categories: something you know (a passphrase), something you have (a private key, hardware token, or phone running a TOTP (time-based one-time password) app), or something you are (a biometric). Multi-factor authentication (MFA) means compromising one factor is not enough — a stolen SSH key is useless without the phone.
>
> This playbook enforces strong authentication at every level:
>
> - **SSH login** requires both a private key and a TOTP code — see [Public key + TOTP two-factor authentication](roles/ssh/README.md#public-key--totp-two-factor-authentication). [Password authentication disabled](roles/ssh/README.md#password-authentication-disabled) removes the weakest factor entirely.
> - **Cryptographic algorithms** are restricted to modern, well-audited options: [Ed25519 and ECDSA-384 host keys](roles/ssh/README.md#ed25519-and-ecdsa-384-host-keys-only) and a [restricted cipher, MAC, and key-exchange suite](roles/ssh/README.md#restricted-cipher-mac-and-key-exchange-suite) that blocks entire classes of cryptographic attacks.
> - **Local passwords** (for sudo and console access) are held to [PAM password quality rules](roles/base/README.md#pam-password-quality-enforcement) — minimum length, mixed complexity, dictionary checks, and reuse prevention.
>
> The inconvenience of multi-factor authentication is real but small. The inconvenience of recovering from a breach caused by a stolen password is enormous.

</details>

<details id="secrets-management">
<summary><strong>Secrets management</strong></summary>

> **Secrets saved in plain text will eventually be read by someone who should not have them.**
>
> A "secret" is any value that grants access to something: passwords, API keys, private keys, SMTP credentials. Storing them in a plain-text config or `.env` file "just for now" is the single most common cause of serious security breaches, because:
>
> - **Files are readable by more people than you think.** A `0644` config file is readable by every user on the system; a `.env` file on a laptop is readable by any malware running as that user.
> - **Version history is permanent.** A secret committed to any versioned repository (Git, container image layers, cloud storage with versioning) survives deletion — `git rm` removes it from the current tree but not from history, and it lives on in every clone, fork, backup, and CI cache, readable by anyone who has ever had access.
> - **Backups and logs leak.** Secrets in config files surface in backup archives, error messages, debug logs, and stack traces.
>
> This playbook uses [Ansible Vault 🡽](https://docs.ansible.com/ansible/latest/vault_guide/index.html) to encrypt all secrets at rest. Vault-encrypted values in `secrets.yml` are unreadable without the vault password, can be safely committed to Git, and are decrypted only in memory during playbook execution. The vault password itself belongs in a password manager — never on disk unencrypted, never in the repository.
>
> See also: [Exclusive authorized_keys management](roles/users/README.md#exclusive-authorized_keys-management) for SSH key lifecycle, [SMTP credentials stored root-only](roles/mail_relay/README.md#smtp-credentials-stored-root-only) for how SMTP credentials are stored, and [Root password locked](roles/users/README.md#root-password-locked) for why the root account has no password at all.

</details>

<details id="principle-of-least-privilege">
<summary><strong>Principle of least privilege</strong></summary>

> **Every account, service, and container should have only the minimum access required to do its job — nothing more.**
>
> Least privilege limits the blast radius of a compromise: a breached web application running as root gives the attacker everything, while the same application running as a dedicated user gives up one application's data — serious, but containable. This playbook applies the principle at every level:
>
> - **User accounts:** each administrator has a [named account](roles/users/README.md#named-admin-accounts-with-fixed-uids), and [root login is disabled](roles/ssh/README.md#root-login-disabled) so all privilege escalation goes through logged `sudo`.
> - **Role-based access:** administrators are either superusers (full sudo) or [project-admins](roles/users/README.md#project-admin-least-privilege-access) with scoped sudo for their assigned projects only.
> - **SSH access:** the [AllowGroups restriction](roles/ssh/README.md#allowgroups-restriction) excludes the dozens of system service accounts on a typical Linux host from ever connecting.
> - **Containers:** on Compose hosts each project is [its own unprivileged account](roles/projects/README.md#separate-accounts), on either engine, so even a container escape gains no root; containers run with no-new-privileges in [projects](roles/projects/README.md#verified-images) and on [a root Docker daemon](roles/docker/README.md#docker-daemon-hardening) alike, and [container egress restriction](roles/firewall/README.md#container-egress-restriction) limits what destinations each container can reach.
> - **System processes:** [ptrace scope restriction](roles/base/README.md#ptrace-scope-restriction) stops processes inspecting each other's memory; [unprivileged eBPF is disabled](roles/base/README.md#unprivileged-ebpf-disabled).
> - **Audit controls:** [session logging](roles/users/README.md#session-logging) records every command run as root under the admin's own name, and optionally what they typed and saw.
> - **Secrets:** one that was exposed (typed where it is recorded, written in a list, pasted in a chat) is [replaced, not hidden](roles/users/README.md#a-secret-that-was-seen-is-replaced); `put-secret` puts the new one in place without showing or recording it.
>
> The operational cost is that access must be granted explicitly rather than existing implicitly — more configuration up front, dramatically less damage when (not if) something is compromised.

</details>

<details id="patching-and-updates">
<summary><strong>Patching and updates</strong></summary>

> **An unpatched vulnerability is an open invitation — the time between a CVE being published and a working exploit appearing is measured in hours, not weeks.**
>
> Once a CVE (Common Vulnerabilities and Exposures) is publicly disclosed, exploit code often appears within days — sometimes hours. Patching is an active security measure, not optional maintenance, and this playbook automates it at three levels, and makes sure each fix runs:
>
> - **Operating system packages.** [Automatic OS security updates](roles/base/README.md#automatic-os-security-updates) applies security advisories daily with email confirmation. Only security packages update automatically — major version changes still require a deliberate decision.
> - **Vendor packages.** Docker (on Docker hosts), Tailscale, CrowdSec, Falco, cloudflared and the Wazuh agent come from vendor repositories that the distro updaters ignore. [Vendor package updates](roles/base/README.md#vendor-package-updates) upgrades them daily with an email listing each `old → new` change, or, with `vendor_packages_update_policy: pinned`, holds reviewed versions and emails weekly when newer releases exist. The Wazuh agent is always pinned to the manager's version.
> - **Container images.** [Projects update themselves](roles/projects/README.md#updates-and-rollback) from verified images, with rollback when a health check fails, and [weekly SBOM CVE scans](roles/sbom_scan/README.md#weekly-sbom-cve-scan--running-docker-containers) check every running container, on Podman, Docker or Kubernetes, against distribution-specific vulnerability data, with an [immediate alert for CRITICAL/HIGH findings](roles/sbom_scan/README.md#criticalhigh-cve-immediate-alert) because critical CVEs cannot wait for the weekly digest.
>
> - **Restarts.** An installed fix runs only once the program using it restarts: [the services left on old code are restarted](roles/base/README.md#restarts-after-updates) after every update run, and an alert says when a new kernel needs a reboot.
>
> What the hosts cannot update themselves (the versions this repository pins), how fast to respond to an advisory, and what to do while a fix is pending: [Keeping up with security fixes](docs/security-updates.md).
>
> Occasionally an update breaks something, but the cost of *not* patching is consistently higher: the 2017 WannaCry ransomware exploited a vulnerability patched two months earlier — every infected system was one that had not applied the update.

</details>

<details id="monitoring-audit-trails-and-accountability">
<summary><strong>Monitoring, audit trails, and accountability</strong></summary>

> **Security without visibility is guesswork — you need to know what is happening on your systems right now, what happened in the past, and who was responsible.**
>
> **Monitoring** detects threats as they happen; **audit trails** record what happened for post-incident investigation; **accountability** ties every action to a specific person. All three must be in place *before* an incident — you cannot retroactively create logs for events that were never recorded.
>
> - **Real-time monitoring:** [Falco](roles/falco/README.md#falco-ebpf-runtime-monitoring) watches system calls for post-exploitation behaviour, [fail2ban](roles/ids/README.md#fail2ban-ssh-brute-force-banning) and [CrowdSec](roles/crowdsec/README.md#crowdsec-collaborative-ids-with-firewall-bouncer) ban attacking IPs, [AIDE](roles/security_scanning/README.md#aide-cryptographic-file-integrity-monitoring) alerts on unexpected file changes, [Wazuh](roles/wazuh_agent/README.md#wazuh-hids-agent-enrollment) correlates events across hosts, and [webhook alerts](roles/webhook/README.md#webhook-alerts-to-slack-discord-or-mattermost) deliver critical events to team chat.
> - **Audit trails:** kernel-level [audit logging](#audit-logging) records identity file changes, privilege escalation, root commands, SSH access, cron changes, and kernel module loading — records a compromised application cannot suppress. [Audit rule immutability](roles/auditd/README.md#audit-rule-immutability--e-2) and [one year of local retention](roles/logging/README.md#one-year-of-local-log-retention) keep the trail intact.
> - **Accountability:** shared accounts destroy it. [Named admin accounts](roles/users/README.md#named-admin-accounts-with-fixed-uids), [root login disabled](roles/ssh/README.md#root-login-disabled), and [SSH key fingerprints in logs](roles/ssh/README.md#verbose-ssh-logging-with-key-fingerprints) ensure every action traces to a specific human.
> - **Off-host forwarding:** [remote syslog over TLS](roles/logging/README.md#remote-syslog-over-tls) and [Wazuh log forwarding](roles/wazuh_agent/README.md#centralized-authentication-and-audit-log-forwarding) keep independent copies — logs that only exist on the compromised host are logs the attacker controls.
> - **Routine review:** the [Logwatch daily email digest](roles/logging/README.md#logwatch-daily-email-digest) builds a familiar baseline so anomalies stand out rather than being discovered weeks later.

</details>

<details id="backup-and-disaster-recovery">
<summary><strong>Backup and disaster recovery</strong></summary>

> **Backups are a security measure, not just an operational convenience — they are your last line of defence against ransomware, data destruction, and catastrophic misconfiguration.**
>
> A backup that exists only on the server it protects will be destroyed by the same event that destroys the original — ransomware encrypts everything it can reach, an insider with root can delete both, a hardware failure takes both. Effective disaster recovery requires three properties:
>
> - **Off-site storage** on a separate system that a compromised host cannot reach with its own credentials — an append-only REST server (self-hosted, which a compromised host cannot delete from), S3-compatible storage (AWS, Backblaze B2), SFTP, or attached storage; see [backup](roles/backup/README.md) .
> - **Encryption before transit.** Restic encrypts all backup data client-side using a passphrase stored in `secrets.yml` — the storage provider never sees unencrypted data.
> - **A regular, automated schedule** via systemd timers, with email alerts when a run fails and when no backup has succeeded within `backup_max_age_hours` — silence is not treated as success.
>
> The disaster recovery question is not "will something go wrong?" but "when it does, how quickly can you recover?" Store the vault passphrase in a password manager accessible to more than one person — a backup you cannot decrypt is not a backup.

</details>




---

## Security measures

Every hardening measure is documented next to the role that implements it: each role README ends with a "Security measures in detail" section explaining, measure by measure and in the order applied, what each setting does and what attack it prevents. The categories below summarize what is deployed and link to those details.

> [!NOTE]<br>
> ✓ **mandatory** (no flag turns it off)<br>
> ☑ **optional, enabled by default**<br>
> ☐ **optional, disabled by default**<br>
>  — based on the `when:` conditions and the settings' defaults

### Kernel & system hardening

The [base](roles/base/README.md) role reduces the attack surface before any service is deployed: kernel sysctl hardening that randomizes memory layout and hides kernel internals, network-stack protections against spoofing and floods, removal of insecure protocols and unused services, strong local password rules, and daily automatic security updates for both distro and vendor packages. 

☑ [UTC timezone enforcement](roles/base/README.md#utc-timezone-enforcement)<br>
☑ [Insecure protocol removal](roles/base/README.md#insecure-protocol-removal)<br>
☑ [ASLR — full address space randomization](roles/base/README.md#aslr--full-address-space-randomization)<br>
☑ [Kernel pointer hiding](roles/base/README.md#kernel-pointer-hiding)<br>
☑ [dmesg restriction](roles/base/README.md#dmesg-restriction)<br>
☑ [Unprivileged eBPF disabled](roles/base/README.md#unprivileged-ebpf-disabled)<br>
☑ [BPF JIT hardening](roles/base/README.md#bpf-jit-hardening)<br>
☑ [Core dumps disabled (four layers)](roles/base/README.md#core-dumps-disabled-four-layers)<br>
☑ [Protected hard links and symlinks](roles/base/README.md#protected-hard-links-and-symlinks)<br>
☑ [Performance counter restriction](roles/base/README.md#performance-counter-restriction)<br>
☑ [ptrace scope restriction](roles/base/README.md#ptrace-scope-restriction)<br>
☑ [SysRq key disabled](roles/base/README.md#sysrq-key-disabled)<br>
☑ [IP spoofing prevention (reverse-path filtering)](roles/base/README.md#ip-spoofing-prevention-reverse-path-filtering)<br>
☑ [SYN flood protection](roles/base/README.md#syn-flood-protection)<br>
☑ [ICMP redirect rejection](roles/base/README.md#icmp-redirect-rejection)<br>
☑ [Source route rejection](roles/base/README.md#source-route-rejection)<br>
☑ [Martian packet logging](roles/base/README.md#martian-packet-logging)<br>
☑ [Smurf amplification prevention](roles/base/README.md#smurf-amplification-prevention)<br>
☑ [Unused service disabling](roles/base/README.md#unused-service-disabling)<br>
☑ [PAM password quality enforcement](roles/base/README.md#pam-password-quality-enforcement)<br>
☑ [Automatic OS security updates](roles/base/README.md#automatic-os-security-updates)<br>
☑ [Vendor package updates](roles/base/README.md#vendor-package-updates)

### SSH hardening

The [ssh](roles/ssh/README.md) role locks down the one service that must face the network: mandatory two-factor authentication, modern cryptography only, and strict connection and login restrictions. 

☑ [Public key + TOTP two-factor authentication](roles/ssh/README.md#public-key--totp-two-factor-authentication)<br>
☑ [Password authentication disabled](roles/ssh/README.md#password-authentication-disabled)<br>
☑ [Root login disabled](roles/ssh/README.md#root-login-disabled)<br>
☑ [Ed25519 and ECDSA-384 host keys only](roles/ssh/README.md#ed25519-and-ecdsa-384-host-keys-only)<br>
☑ [Restricted cipher, MAC, and key-exchange suite](roles/ssh/README.md#restricted-cipher-mac-and-key-exchange-suite)<br>
☑ [SSH agent forwarding disabled](roles/ssh/README.md#ssh-agent-forwarding-disabled)<br>
☑ [MaxAuthTries and MaxStartups rate limiting](roles/ssh/README.md#maxauthtries-and-maxstartups-rate-limiting)<br>
☑ [AllowGroups restriction](roles/ssh/README.md#allowgroups-restriction)<br>
☑ [Verbose SSH logging with key fingerprints](roles/ssh/README.md#verbose-ssh-logging-with-key-fingerprints)<br>
☑ [Pre-login warning banner](roles/ssh/README.md#pre-login-warning-banner)

### User and account management

The [users](roles/users/README.md) role makes every action attributable to a named person: fixed-UID admin accounts, exclusive SSH key management, a locked root password, every root command recorded under the admin's name, one-run account suspension, and least-privilege project-admin roles. 

Users can be assigned the project-admin role to delegate the limited restart, configuration, and alert access needed for specific projects they oversee without granting system-wide sudo or control of any other project. To develop projects within security contexts, non-production machines can be designated as [dev servers](roles/users/README.md#dev-server-relaxed-access) (`unsafe_dev_server=true`) allowing these limitations to be deliberately relaxed for build-and-test work.

✓ [Named admin accounts with fixed UIDs](roles/users/README.md#named-admin-accounts-with-fixed-uids)<br>
☑ [Exclusive authorized_keys management](roles/users/README.md#exclusive-authorized_keys-management)<br>
✓ [Account suspension procedure](roles/users/README.md#account-suspension-procedure)<br>
☑ [Root password locked](roles/users/README.md#root-password-locked)<br>
☐ [Session logging](roles/users/README.md#session-logging-settings) (root commands are always recorded)<br>
☐ [Project-admin least-privilege access](roles/users/README.md#project-admin-least-privilege-access)<br>
☐ [Dev server relaxed access (unsafe_dev_server)](roles/users/README.md#dev-server-relaxed-access)

Local password quality is enforced by the [base role](roles/base/README.md#pam-password-quality-enforcement).

### Firewall

The [firewall](roles/firewall/README.md) role builds a default-deny UFW ruleset derived from your project configuration: only declared ports open to the internet, internal ports are restricted to named peer IPs, and optional egress filtering contains a compromised host. 

[Hosts on more than one network](docs/multiple-networks.md) explains bonding, SSH on a management network only, and Compose projects that serve several networks.

✓ [Default-deny inbound policy](roles/firewall/README.md#default-deny-inbound-policy)<br>
☑ [SSH rate limiting](roles/firewall/README.md#ssh-rate-limiting)<br>
☐ [SSH on chosen interfaces](roles/firewall/README.md#ssh-on-chosen-interfaces)<br>
☑ [Public port allowlist](roles/firewall/README.md#public-port-allowlist)<br>
☑ [Peer-to-peer port restriction](roles/firewall/README.md#peer-to-peer-port-restriction)<br>
☑ [Explicit port blocking](roles/firewall/README.md#explicit-port-blocking)<br>
☐ [Egress filtering](roles/firewall/README.md#egress-filtering)<br>
☐ [Container egress restriction](roles/firewall/README.md#container-egress-restriction)<br>
☑ [UFW logging enabled](roles/firewall/README.md#ufw-logging-enabled)

### Audit logging

The [auditd](roles/auditd/README.md) role records security-relevant events at the kernel level, where a compromised application cannot suppress them: identity file changes, privilege escalation, root commands, persistence attempts, and container runtime access — with the ruleset locked immutable so even root cannot silence the trail without a reboot. 

☑ [Identity file monitoring](roles/auditd/README.md#identity-file-monitoring)<br>
☑ [Privilege escalation logging](roles/auditd/README.md#privilege-escalation-logging)<br>
☑ [Root command timeline](roles/auditd/README.md#root-command-timeline)<br>
☑ [SSH and sudoers file monitoring](roles/auditd/README.md#ssh-and-sudoers-file-monitoring)<br>
☑ [Authorized key injection detection](roles/auditd/README.md#authorized-key-injection-detection)<br>
☑ [Cron and systemd timer monitoring](roles/auditd/README.md#cron-and-systemd-timer-monitoring)<br>
☑ [Kernel module loading monitoring](roles/auditd/README.md#kernel-module-loading-monitoring)<br>
☑ [File deletion monitoring by privileged users](roles/auditd/README.md#file-deletion-monitoring-by-privileged-users)<br>
☑ [Container runtime monitoring (mode-aware)](roles/auditd/README.md#container-runtime-monitoring-mode-aware)<br>
☑ [Audit rule immutability (-e 2)](roles/auditd/README.md#audit-rule-immutability--e-2)

### Intrusion detection

The [crowdsec](roles/crowdsec/README.md) role provides behavioural attack detection backed by community threat intelligence, and the [ids](roles/ids/README.md) role adds complementary detectors (fail2ban brute-force banning, Samhain file integrity monitoring and, opt-in, Suricata network intrusion detection).

☐ [CrowdSec collaborative IDS with firewall bouncer](roles/crowdsec/README.md#crowdsec-collaborative-ids-with-firewall-bouncer)<br>
☑ [fail2ban SSH brute-force banning](roles/ids/README.md#fail2ban-ssh-brute-force-banning)<br>
☐ [Suricata network intrusion detection](roles/ids/README.md#suricata-network-intrusion-detection) — passive IDS with daily, validated Emerging Threats rule updates (opt-in)<br>
☑ [Samhain host integrity monitoring](roles/ids/README.md#samhain-host-integrity-monitoring)

### Runtime security

The [falco](roles/falco/README.md) role watches every system call via eBPF and alerts in real time on post-exploitation behaviour (shells spawned in containers, sensitive file reads, container escape attempts).

☐ [Falco eBPF runtime monitoring](roles/falco/README.md#falco-ebpf-runtime-monitoring)<br>
☐ [Container escape detection](roles/falco/README.md#container-escape-detection)

### File integrity and malware detection

The [security_scanning](roles/security_scanning/README.md) role schedules independent scanners: daily AIDE file integrity checks, weekly rkhunter/chkrootkit and ClamAV scans, and monthly audits against published baselines (Lynis, the DevSec Linux and SSH baselines, and the CIS Benchmark through OpenSCAP where the distribution has content for it; kube-bench on Kubernetes nodes). [Compliance](docs/compliance.md) shows how the playbook scores, and every check it does not meet, with why.

☑ [AIDE cryptographic file integrity monitoring](roles/security_scanning/README.md#aide-cryptographic-file-integrity-monitoring)<br>
☑ [rkhunter and chkrootkit rootkit scanning](roles/security_scanning/README.md#rkhunter-and-chkrootkit-rootkit-scanning)<br>
☑ [ClamAV malware scanning](roles/security_scanning/README.md#clamav-malware-scanning)<br>
☑ [Lynis CIS benchmark compliance audit](roles/security_scanning/README.md#lynis-cis-benchmark-compliance-audit)<br>
☑ [DevSec baselines and OpenSCAP](roles/security_scanning/README.md#compliance-scans)<br>
☐ [kube-bench Kubernetes CIS benchmark audit](roles/security_scanning/README.md#kube-bench-kubernetes-cis-benchmark-audit)

### Container and deployed service security

On Compose hosts the [projects](roles/projects/README.md) role runs every project rootless, on Podman (the default `container_platform`) or Docker: each as its own unprivileged account with its own UID range and outbound rules, from images pulled and verified by a separate account. Where a root Docker daemon is needed (Kubernetes nodes and `container_platform: docker_root`), the [docker](roles/docker/README.md) role hardens it (no-new-privileges, disabled inter-container communication). The [sbom_scan](roles/sbom_scan/README.md) role generates a weekly Software Bill of Materials for every running container, on Podman, Docker or Kubernetes, with immediate alerts for CRITICAL/HIGH CVEs.

☑ [Rootless projects: one unprivileged account per project](roles/projects/README.md#why-rootless)<br>
☐ [Rootless Docker: one daemon per project](roles/projects/README.md#docker-engine) (with `container_platform: docker`)<br>
☐ [Root Docker daemon hardening](roles/docker/README.md#docker-daemon-hardening) (Kubernetes nodes, `container_platform: docker_root`)<br>
☐ [Weekly SBOM CVE scan — the server and its containers](roles/sbom_scan/README.md#weekly-sbom-cve-scan--running-docker-containers)<br>
☐ [Weekly SBOM CVE scan — Kubernetes cluster services](roles/sbom_scan/README.md#weekly-sbom-cve-scan--kubernetes-cluster-services)<br>
☐ [CRITICAL/HIGH CVE immediate alert](roles/sbom_scan/README.md#criticalhigh-cve-immediate-alert)

### Host intrusion detection and SIEM agent

The [wazuh_agent](roles/wazuh_agent/README.md) role enrolls each host with a central Wazuh manager for cross-host event correlation, realtime file integrity monitoring, and off-host log retention that survives a compromised host.

☐ [Wazuh HIDS agent enrollment](roles/wazuh_agent/README.md#wazuh-hids-agent-enrollment)<br>
☐ [Wazuh realtime file integrity monitoring](roles/wazuh_agent/README.md#wazuh-realtime-file-integrity-monitoring)<br>
☐ [Centralized authentication and audit log forwarding](roles/wazuh_agent/README.md#centralized-authentication-and-audit-log-forwarding)<br>
☐ [Active response disabled by default](roles/wazuh_agent/README.md#active-response-disabled-by-default)

### Logging and alerting

The [logging](roles/logging/README.md) role forwards logs off-host over TLS, retains a year of history locally, and emails a daily digest; the [mail_relay](roles/mail_relay/README.md) role relays all alert mail through an external SMTP provider with Postfix, which listens on no network port; the [webhook](roles/webhook/README.md) role delivers critical events to team chat.

☐ [Remote syslog over TLS](roles/logging/README.md#remote-syslog-over-tls)<br>
☑ [Logwatch daily email digest](roles/logging/README.md#logwatch-daily-email-digest)<br>
☑ [One year of local log retention](roles/logging/README.md#one-year-of-local-log-retention)<br>
☑ [Postfix null-client outbound SMTP relay](roles/mail_relay/README.md#postfix-null-client-outbound-smtp-relay)<br>
☐ [Webhook alerts to Slack, Discord, or Mattermost](roles/webhook/README.md#webhook-alerts-to-slack-discord-or-mattermost)

### Host monitoring

With `monitoring_enabled: true`, the [monitoring_exporter](roles/monitoring_exporter/README.md) role runs Prometheus node_exporter on every host (CPU, memory, disk, failed systemd units, S.M.A.R.T. disk health), reachable only from the monitoring server: over WireGuard/Tailscale when enabled, otherwise with TLS and a password, inside a strict systemd sandbox. The [monitoring_server](roles/monitoring_server/README.md) role runs Prometheus, Alertmanager and Grafana as hardened containers on the host(s) in the `monitoring_server` inventory group (any host, also one running `projects`), with alert rules for resources, failed units, disk health, certificate expiry and the stack itself. Alerts leave through the existing mail relay and webhook pipeline via a sandboxed alert bridge, so `alert_level` and the alert email apply to them too.

☐ [Transport — VPN binding or TLS + basic auth](roles/monitoring_exporter/README.md#transport)<br>
☐ [Exporter port restricted to the monitoring server](roles/monitoring_exporter/README.md#firewall)<br>
☐ [Sandboxed exporter service](roles/monitoring_exporter/README.md#sandboxing)<br>
☐ [S.M.A.R.T. disk health](roles/monitoring_exporter/README.md#smart-disk-health)<br>
☐ [Prometheus, Alertmanager and Grafana as rootless projects](roles/monitoring_server/README.md#the-projects)<br>
☐ [Alert rules](roles/monitoring_server/README.md#alert-rules)<br>
☐ [Alert bridge to email and webhooks](roles/monitoring_server/README.md#alert-bridge)<br>
☐ [Grafana and Prometheus over an SSH tunnel only](roles/monitoring_server/README.md#accessing-grafana-and-prometheus)

### VPN and private access

The [wireguard](roles/wireguard/README.md) and [tailscale](roles/tailscale/README.md) roles build an encrypted mesh between hosts so internal services never face the internet; the [cloudflared](roles/cloudflared/README.md) role exposes container services through an outbound-only Cloudflare Tunnel with no inbound firewall ports opened at all; and the [knockd](roles/knockd/README.md) role hides the SSH port from scanners behind a secret knock sequence. The [strongswan](roles/strongswan/README.md) role runs an IKEv2 VPN that admins' phones and laptops join with the client their system already has, and the [tor](roles/tor/README.md) role publishes SSH as an onion service only admins with a key can find. WireGuard and strongSwan hosts can also be exit nodes, carrying a device's whole internet traffic. The [exit_vpn](roles/exit_vpn/README.md) role sends an exit node's clients on through Mullvad, so the sites they visit never see the host's address, and drops their traffic whenever the tunnel is down.

[Choosing a remote-access role](docs/remote-access.md) has a decision tree for picking between them.

☐ [WireGuard mesh VPN](roles/wireguard/README.md#wireguard-mesh-vpn)<br>
☐ [Tailscale / Headscale mesh VPN](roles/tailscale/README.md#tailscale--headscale-mesh-vpn)<br>
☐ [Cloudflare Tunnel opens zero inbound firewall ports](roles/cloudflared/README.md#firewall-integration)<br>
☐ [Tunnel token security and Zero Trust access policies](roles/cloudflared/README.md#token-security)<br>
☐ [Port knocking SSH pre-authorization](roles/knockd/README.md#port-knocking-ssh-pre-authorization)<br>
☐ [IKEv2 VPN for phones and laptops, one certificate per device](roles/strongswan/README.md#only-the-listed-devices)<br>
☐ [Only a strongSwan with every listed security fix runs](roles/strongswan/README.md#only-a-patched-server-runs)<br>
☐ [Exit nodes that forward to the internet only](roles/wireguard/README.md#an-exit-node)<br>
☐ [An exit node's clients out through Mullvad, dropped when the tunnel is down](roles/exit_vpn/README.md#forwarding-through-lockdown)<br>
☐ [SSH as a Tor onion service, found only with a key](roles/tor/README.md#found-only-by-the-admins-with-a-key)

<details id="moving-ssh-to-a-non-standard-port-optional-post-provisioning">
<summary><strong>Move SSH to a non-standard port (after provisioning)</strong></summary>

> **Changing the SSH listening port reduces automated credential-stuffing noise without stopping a targeted attacker who will port-scan anyway.**
>
> Most SSH brute-force bots scan only port 22. Moving SSH to a different port eliminates this background noise from your logs and reduces the volume of events that fail2ban and CrowdSec must process. It is not a security boundary — a determined attacker will find the new port in seconds — but it is a low-cost noise reduction measure that makes real threats easier to spot.
>
> This is a post-provisioning step handled by a separate playbook to avoid mid-run connection issues:
>
> 1. Set `ssh_port` in `settings.yml` to the desired port
> 2. Run: `ansible-playbook change-ssh-port.yml -i inventories/production --ask-vault-pass`
> 3. Update `ansible_port` in `hosts.yml` to match
>
> The playbook opens the new port in UFW before restarting sshd, verifies sshd is listening on the new port, and only then closes the old port — so recovery is straightforward if anything fails mid-transition. See [`change-ssh-port.yml`](change-ssh-port.yml) for full instructions and recovery procedures.

</details>


### Kubernetes storage

The [k8s_storage](roles/k8s_storage/README.md) role installs Longhorn node prerequisites so replicated block storage across a cluster stays off the public internet and encrypted at rest.

☐ [Longhorn traffic restricted to inventory peer IPs](roles/k8s_storage/README.md#firewall)<br>
☐ [Post-quantum cryptography status — encryption at rest via LUKS](roles/k8s_storage/README.md#post-quantum-cryptography-status)

### Remote graphical access

The [gui](roles/gui/README.md) role installs an optional XFCE desktop (GNOME on Rocky/AlmaLinux 10), **discouraged on servers**: off by default, warned about on every run while on, and meant for learning or for a machine you sit in front of. Turning it on gives a login screen on the machine's own monitor only; remote access over RDP is a separate setting, off by default, reached through a VPN (Tailscale or WireGuard) or an SSH tunnel. The same holds for BunkerWeb's [admin UI](roles/bunkerweb/README.md#the-admin-ui): on `127.0.0.1` only, a VPN (Tailscale or WireGuard) a separate choice.

☐ [Security model — attack surface and compensating controls](roles/gui/README.md#security-model)<br>
☐ [RDP virtual channels — clipboard, drive, printer, and audio risk per channel](roles/gui/README.md#rdp-virtual-channels)<br>
☐ [X11 forwarding security (untrusted mode only)](roles/gui/README.md#x11-security)

### Backups

The [backup](roles/backup/README.md) role configures encrypted, deduplicated Restic backups so a compromised or lost host isn't a data-loss event; all data is encrypted client-side before it ever leaves the host.

☐ [How encryption works — AES-256-CTR with a vault-stored passphrase](roles/backup/README.md#how-encryption-works)<br>
☐ [Post-quantum cryptography status — passphrase strength is the practical risk](roles/backup/README.md#post-quantum-cryptography-status)

### Web application firewall

The [bunkerweb](roles/bunkerweb/README.md) role deploys an NGINX-based Web Application Firewall (OWASP ModSecurity Core Rule Set) in front of web services, with automatic TLS and optional CrowdSec-fed IP blocking.

☐ [Security threats addressed — OWASP Top 10, DDoS, bot scraping, and more](roles/bunkerweb/README.md#security-threats-addressed)<br>
☐ [On your runtime — Podman, Docker and Kubernetes: accounts, network isolation, firewall](roles/bunkerweb/README.md#on-your-runtime)

---

### Contributing

Contributions are welcome, and you can focus on the one distribution you run: [CONTRIBUTING.md](CONTRIBUTING.md) says where to start and what a change needs. Report a security weakness privately, as [SECURITY.md](SECURITY.md) explains.

### License

<details>
<summary><strong>Selecting Apache-2.0 over MIT, and over BunkerWeb's AGPL-3.0</strong></summary>

> Apache 2.0 was chosen over the more common MIT license for two reasons specific to security tooling:
>
> - **Explicit patent grant.** Every contributor automatically grants users a royalty-free license to any patents that cover their contribution. MIT is silent on patents entirely. For a project that touches detection algorithms, network analysis, and cryptographic configuration — areas where patents exist — this closes a gap that MIT leaves open.
>
> - **Patent retaliation clause.** If a user of this project initiates patent litigation against any contributor alleging that the project infringes their patents, their patent license terminates immediately. This discourages companies from simultaneously benefiting from the project and attacking its contributors with patent claims.
>
> Apache-2.0 and MIT are equally permissive for end users: you can fork, modify, embed in proprietary infrastructure, and redistribute without obligation to release changes. The difference is only in the patent protections provided to contributors and users.
>
> **Why not AGPL-3.0, like BunkerWeb?** BunkerWeb, the web application firewall the [bunkerweb](roles/bunkerweb/README.md) role deploys, is licensed under the [GNU AGPL-3.0 🡽](https://github.com/bunkerity/bunkerweb/blob/master/LICENSE.md), a strong copyleft license: anyone who distributes a modified copy, or lets others use a modified copy over a network, must publish their changes under the same license. That suits a server program whose authors want every improvement to come back to it. It does not suit this playbook, which each deployment copies and adapts with its own hosts, settings and policies, often inside infrastructure code that is not public. Under copyleft, passing an adapted copy to a client or another team would oblige you to publish it, and the playbook could not be combined with code under incompatible licenses.
>
> The two licenses do not conflict. This playbook contains none of BunkerWeb's code: it pulls BunkerWeb's official, unmodified container images and writes their settings, as it does for every other program it installs, so each remains a separate work under its own license. If you modify BunkerWeb itself and let others use it over a network, the AGPL applies to your modified BunkerWeb, not to this playbook.

</details>

Licensed under the [Apache License, Version 2.0](LICENSE) (the "License");
you may not use this file except in compliance with the License.
You may obtain a copy of the License at

- [http://www.apache.org/licenses/LICENSE-2.0 🡽](http://www.apache.org/licenses/LICENSE-2.0)

Unless required by applicable law or agreed to in writing, software
distributed under the License is distributed on an "AS IS" BASIS,
WITHOUT WARRANTIES OR CONDITIONS OF ANY KIND, either express or implied.
See the License for the specific language governing permissions and
limitations under the License.