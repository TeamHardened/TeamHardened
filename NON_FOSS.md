# Non-free and non-open-source dependencies

This document lists every service, tool, or platform referenced in this repository that is not free and open source software (FOSS). It exists so operators can make informed decisions about which features to enable and which alternatives to seek out if proprietary dependencies are a concern.

A service appearing here does not mean it is required. Most entries are optional features or deployment targets. Where a proprietary dependency can be replaced with a FOSS alternative, that is noted.

---

## Proprietary services with FOSS clients

These have open-source client software but connect to a closed-source backend service.

| Service | Used for | Client license | Backend |
|---|---|---|---|
| **Cloudflare** | Tunnel ingress (`cloudflared_enabled: true`) | Apache 2.0 | Proprietary SaaS — Cloudflare's edge network and Zero Trust platform are not open source |
| **Tailscale** | WireGuard mesh VPN (`tailscale_enabled: true`) | BSD | Proprietary SaaS — the coordination server (login.tailscale.com) is closed-source; [Headscale 🡽](https://github.com/juanfont/headscale) is a FOSS self-hosted alternative |
| **CrowdSec** (cloud API) | BunkerWeb threat intelligence (`bunkerweb_use_crowdsec: true`) | Apache 2.0 | Proprietary SaaS — the community threat feed API at app.crowdsec.net is a closed service; the local CrowdSec agent is FOSS |
| **CrowdSec** (Console enrollment) | Community blocklist subscription (`crowdsec_enroll_enabled: true` in settings.yml) | Apache 2.0 | Proprietary SaaS — same closed service at app.crowdsec.net; local-only CrowdSec (`crowdsec_enroll_enabled: false`, the default) requires no cloud dependency |
| **Netdata Cloud** | Multi-host monitoring dashboard (`monitoring_cloud_enabled: true`) | GPL | Proprietary SaaS — the cloud dashboard is closed; the local Netdata agent is fully FOSS |
| **Mullvad** | Egress for chosen projects, through the [mullvad-egress 🡽](https://codefloe.com/TeamHardened/mullvad-egress) sample (optional), and for an exit node's clients, through the [exit_vpn](roles/exit_vpn/README.md) role (optional) | GPL-3.0 | Proprietary paid VPN service — the servers the projects' traffic leaves from are Mullvad's, and an account is needed |
| **GitHub Actions** | CI/CD pipeline (`.github/workflows/`) | N/A | Proprietary SaaS — GitHub itself is proprietary; [Gitea Actions 🡽](https://docs.gitea.com/usage/actions/overview), [GitLab CI 🡽](https://docs.gitlab.com/ee/ci/), or [Forgejo 🡽](https://forgejo.org/) are FOSS self-hosted alternatives |

---

## Commercial SaaS — optional features

These are required only when the matching feature is enabled. Each can be replaced with a FOSS self-hosted alternative.

### Email relay (mail_relay role)

| Service | FOSS alternative |
|---|---|
| **Gmail** | [Postfix 🡽](https://www.postfix.org/) self-hosted, or any SMTP provider without account lock-in |
| **Outlook / Microsoft 365** | Same as above |
| **Fastmail** | [Migadu 🡽](https://www.migadu.com/) (not FOSS but no client lock-in), self-hosted Postfix |
| **Proton Mail** | Proton's [mail bridge 🡽](https://github.com/ProtonMail/proton-bridge) is FOSS; the service requires a Proton account |

The relay software on the host, Postfix, is FOSS. Any standard SMTP relay (including a self-hosted one) works via `mail_relay_provider: custom`.

### Webhook alerting

| Service | Where configured | FOSS alternative |
|---|---|---|
| **Slack** | `webhook_targets` in the deployment's `settings.yml`, `.gitleaks.toml` | [Mattermost 🡽](https://mattermost.com/) (AGPL, self-hosted) with an incoming webhook |
| **Discord** | `webhook_targets` in the deployment's `settings.yml` | Same as above, or [Matrix 🡽](https://matrix.org/) with a webhook bridge |

The webhook role (`webhook_enabled: true`) sends HTTP POST requests. Any endpoint that accepts a POST works — `type: generic` in `webhook_targets` sends a plain JSON payload to any URL.

### Shared password manager (vault password distribution)

Referenced in `MULTI_ADMIN.md` as options for sharing the ansible-vault password among administrators.

| Service | Nature | FOSS alternative |
|---|---|---|
| **1Password Teams** | Proprietary commercial | [Vaultwarden 🡽](https://github.com/dani-garcia/vaultwarden) — self-hosted Bitwarden-compatible server (AGPL) |
| **Bitwarden** (hosted) | Client is FOSS (GPL); hosted service is proprietary SaaS | [Vaultwarden 🡽](https://github.com/dani-garcia/vaultwarden) as above |

---

## Cloud infrastructure providers

Used as Packer build targets and as deployment destinations. None are required — the playbook runs on any supported Linux distribution regardless of where it is hosted, including bare metal.

| Provider | Used in | Nature |
|---|---|---|
| **Linode / Akamai** | `packer/builds/linode/`, `packer-build.yml` | Proprietary IaaS; requires paid account |
| **Hetzner Cloud** | `packer/builds/hetzner/`, `packer-build.yml` | Proprietary IaaS; requires paid account |
| **AWS S3** | `roles/backup/` — Restic repository backend | Proprietary object storage; requires paid account; restic's own REST server ([samples/rest-server-backup](samples/rest-server-backup/README.md), BSD-2-Clause) is a self-hosted, append-only alternative |
| **Backblaze B2** | `roles/backup/` — Restic repository backend | Proprietary object storage; requires paid account |
| **Wasabi** | `roles/backup/README.md` — Restic repository backend | Proprietary S3-compatible storage; the REST server as above |

Restic (the backup tool) supports local paths, SFTP, and rclone in addition to S3-compatible backends. A local or SFTP repository requires no proprietary service.

---

## Proprietary hypervisors

Used only as Packer build targets for golden image creation. The playbook itself does not depend on any specific hypervisor — these are optional deployment platforms.

| Tool | Used in | Nature | FOSS alternative |
|---|---|---|---|
| **VMware vSphere / ESXi** | `packer/builds/vsphere/` | Proprietary; commercial license required for production use | [Proxmox VE 🡽](https://www.proxmox.com/) (AGPL) |
| **Hyper-V** | `packer/builds/hyperv/` | Proprietary; requires a Windows Server license | [Proxmox VE 🡽](https://www.proxmox.com/) (AGPL), [KVM/QEMU 🡽](https://www.qemu.org/) |

---

## Licensing nuances

### Packer (HashiCorp — BUSL 1.1)

HashiCorp relicensed Packer from MPL 2.0 to the [Business Source License (BUSL) 1.1 🡽](https://www.hashicorp.com/bsl) in August 2023. BUSL is source-available but not OSI-approved open source. The key restriction: Packer may not be used in a competing hosted service without a commercial license from HashiCorp.

For most operators running Packer locally or in their own CI to build their own images, this restriction does not apply. For organisations with strong FOSS requirements, [OpenBao 🡽](https://openbao.org/) covers Vault but there is no established FOSS Packer fork as of 2026.

Files affected: the entire `packer/` directory and references in `REQUIREMENTS.md`, `ci/README.md`, and `.github/workflows/`.

### Proxmox VE (AGPL core, proprietary enterprise repository)

The Proxmox VE hypervisor is licensed under the AGPL and is fully FOSS. The enterprise APT repository (`pve-enterprise`) — which provides faster access to updates and security patches — requires a paid subscription. The free community repository (`pve-no-subscription`) is available without payment but lags behind on updates and is not recommended for production by Proxmox.

This affects `packer/builds/proxmox/` only if the Packer build VM is running on a Proxmox host with the enterprise repository.

### VirtualBox (GPL core, proprietary Extension Pack)

VirtualBox itself is GPL-licensed (FOSS). The VirtualBox Extension Pack — which adds USB 2.0/3.0, RDP, and disk encryption support — is proprietary and free for personal use only; commercial use requires a license. The Packer VirtualBox build in `packer/builds/virtualbox/` does not use the Extension Pack.
