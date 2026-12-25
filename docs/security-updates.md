# Keeping up with security fixes

A vulnerability in OpenSSH, nginx or OpenSSL is fixed in two places before your servers are safe: the fixed release has to reach each host, and the program that uses it has to restart. This page explains which of those happen on their own, which wait for a person, how fast each should happen, and what to do while a fix does not exist yet.

It is written for two readers: whoever runs a deployment of this playbook (their own servers), and whoever maintains the playbook itself (the versions it pins).

## What updates itself

| What | Examples | Updated by | How often |
|---|---|---|---|
| Distribution packages | OpenSSH, OpenSSL, sudo, Postfix, Podman, the kernel | unattended-upgrades, dnf-automatic or `zypper patch` ([base role](../roles/base/README.md#automatic-os-security-updates)) | daily |
| Vendor packages | Docker, Tailscale, CrowdSec, Falco, cloudflared | [vendor-package-update](../roles/base/README.md#vendor-package-updates) | daily under `auto` (default); under `pinned`, when you raise the pin |
| Standalone tools | Trivy, kube-bench, Proton Mail Bridge | the playbook, checksum or signature verified | each run under `auto`; under `pinned`, when you raise the pin |
| Your projects' images | your application and its database | the [projects role](../roles/projects/README.md#updates-and-rollback), with rollback | hourly by default |
| Services still on old code | Postfix after an OpenSSL update | [restart-check](../roles/base/README.md#restarts-and-reboots) | after every update run, and daily |

A kernel update is the one thing that never takes effect on its own: it needs a reboot, which an alert (*Reboot needed*) announces. Reboot at a quiet moment, or set `unattended_upgrades_reboot_enabled` (Debian and Ubuntu).

Two distribution details decide whether a fix reaches a host at all:

- **Debian** fixes the vulnerabilities it rates minor in its point releases, not its security archive. The updater installs both.
- **Ubuntu** patches its "universe" section, where Podman, crun and syslog-ng come from, only for hosts attached to [Ubuntu Pro](../roles/base/README.md#ubuntu-pro). The playbook warns on every run until a host is.

## What waits for a maintainer

Everything this repository pins by version waits for someone to raise the pin:

- the images the roles run: the WAF (BunkerWeb, which brings its own nginx and OpenSSL) and the monitoring server (Prometheus, Alertmanager, Grafana), in `roles/*/vars/main.yml`, with their digests in `ci/image-digests.lock`;
- the standalone tools' fallback pins and the Wazuh agent, in `roles/common/defaults/main/updates.yml`;
- Docker Compose for Podman hosts, in `roles/projects/vars/main.yml`;
- the samples' images, in the Compose files of each sample's own repository (`samples/<name>`).

[Renovate 🡽](https://docs.renovatebot.com/) reads all of these ([`renovate.json5`](../renovate.json5), and for the samples [`ci/renovate-samples.json5`](../ci/renovate-samples.json5)) and opens a pull request for each new release once it is a week old, on Monday mornings, as it does for the CI's own actions and Python tools. Nothing merges without you ([ci/README.md](../ci/README.md#renovate)). The file's header lists what a pull request still needs from you: the image digests, the checksums, the Wazuh manager first. Two scheduled CI jobs complement it:

- **the image digest watch** fails when a pinned tag is republished with different content;
- **the Trivy scan** lists the critical and high vulnerabilities in the pinned images.

They run only where the repository is hosted with CI. A local clone runs none of them, so check by hand (below).

## How fast

| The vulnerability | Respond within |
|---|---|
| Critical, in something reachable from the network (sshd, the WAF, a TLS library), with a public exploit or exploited in the wild | 24 hours: patch, or apply an emergency measure (below) until you can |
| High, or critical without an exploit | a week |
| Everything else | the weekly review |

A routine release waits 7 days before it is pinned: a malicious or broken release is usually found and pulled within days (the Trivy releases of March 2026 were properly signed and still malicious). A vendor's security release may be taken sooner, by hand, when the vendor announced it on its own channel (security advisory, release notes) and the image's digest or the tool's checksum matches what it published.

## Routine

**Weekly** (maintainer): merge or close the Renovate pull requests (each with `ci/check-image-digests.sh update`, the role's Molecule scenario and a CHANGELOG entry); read the digest watch and Trivy scan results. Without CI: run `ci/check-image-digests.sh check` and look up the newest release of each pin.

**On each alert** (operator): *Reboot needed* and *Services still run replaced code* name what to do; *Vendor package update FAILED* means a repository or signing key needs attention; the sbom_scan digest lists what is still vulnerable.

**Monthly** (both): `sudo restart-check --dry-run` on each host shows nothing pending; the distributions' release pages show no new release to move to (the [supported table](../README.md#requirements) lists the current ones).

### Where vulnerabilities are announced

Follow the projects whose software faces the network, and the providers you depend on, in a feed reader ([Tools that help](tools.md#following-the-news)) or by email. A dash means we found no feed: read the page.

| Who | Announcements | Subscribe |
|---|---|---|
| Everyone at once | [oss-security 🡽](https://www.openwall.com/lists/oss-security/) | mailing list, from [Openwall's lists 🡽](https://www.openwall.com/lists/) |
| What attackers exploit now | [CISA's catalog of exploited vulnerabilities 🡽](https://www.cisa.gov/known-exploited-vulnerabilities-catalog) | [email 🡽](https://www.cisa.gov/subscribe-updates-cisa), or [JSON 🡽](https://www.cisa.gov/sites/default/files/feeds/known_exploited_vulnerabilities.json) for scripts |
| Debian | [Debian security advisories 🡽](https://www.debian.org/security/) | [RSS 🡽](https://www.debian.org/security/dsa) |
| Ubuntu | [Ubuntu security notices 🡽](https://ubuntu.com/security/notices) | [RSS 🡽](https://ubuntu.com/security/notices/rss.xml) |
| Rocky Linux, AlmaLinux | [Rocky errata 🡽](https://errata.rockylinux.org/), [Alma errata 🡽](https://errata.almalinux.org/) | — |
| openSUSE | [security-announce 🡽](https://lists.opensuse.org/archives/list/security-announce@lists.opensuse.org/) | mailing list, on that page |
| OpenSSH, nginx, OpenSSL | [OpenSSH 🡽](https://www.openssh.org/security.html), [nginx 🡽](https://nginx.org/en/security_advisories.html), [OpenSSL 🡽](https://openssl-library.org/news/vulnerabilities/) | — |
| Projects on GitHub, such as BunkerWeb and every other pinned project | [BunkerWeb's releases 🡽](https://github.com/bunkerity/bunkerweb/releases) | Atom: the releases page's address plus `.atom` ([BunkerWeb's 🡽](https://github.com/bunkerity/bunkerweb/releases.atom)); or *Watch → Custom → Releases* |
| Projects on Forgejo (Codeberg, Codefloe) | the releases page | RSS: its address plus `.rss` ([Forgejo's own 🡽](https://codeberg.org/forgejo/forgejo/releases.rss)) |
| Docker | [Docker security announcements 🡽](https://docs.docker.com/security/security-announcements/) | [RSS 🡽](https://docs.docker.com/security/security-announcements/index.xml) |
| Tailscale | [Tailscale security bulletins 🡽](https://tailscale.com/security-bulletins) | [RSS 🡽](https://tailscale.com/security-bulletins/index.xml) |
| Linode | [Linode status 🡽](https://status.linode.com/) | [Atom 🡽](https://status.linode.com/history.atom) |
| Hetzner | [Hetzner status 🡽](https://status.hetzner.com/) | email, set up in Hetzner's console |
| Cloudflare | [Cloudflare status 🡽](https://www.cloudflarestatus.com/) | [Atom 🡽](https://www.cloudflarestatus.com/history.atom) |
| Proxmox VE | [Proxmox security advisories 🡽](https://forum.proxmox.com/forums/security-advisories.26/) | — |
| vSphere | [VMware security advisories 🡽](https://www.broadcom.com/support/vmware-security-advisories) | [email 🡽](https://go-vmware.broadcom.com/vmsa_email_alert) |

Add the applications your projects run: each one's own security announcements, which this playbook cannot follow for you.

Since 2026 AI tools find bugs in these projects faster than before, and different researchers often find the same bug within days. OpenSSH now releases fixes as they come rather than batching them. Expect more advisories, closer together, and treat the time between an advisory and an exploit as short.

## When a vulnerability is announced

1. **Are we affected?** Find the version each host runs. For distribution packages:

   ```bash
   ansible-playbook emergency-patch.yml -i inventories/production --ask-vault-pass \
     -e '{"emergency_packages": ["openssh-server", "openssh", "openssl"]}' --check
   ```

   It prints each host's installed version, changing nothing (`--check`). Compare it with the distribution's security tracker, not the upstream version: distributions backport fixes, so Debian's OpenSSH 10.0 can carry a fix released upstream in 10.3. For the WAF's nginx, on a Compose host: `sudo projectctl exec bunkerweb bunkerweb nginx -v`.
2. **Does it apply to how we run it?** Most advisories concern a feature: OpenSSH's 2026 fixes were mostly in GSSAPI, tunnelling, agent forwarding and compression, which the [ssh role](../roles/ssh/README.md) turns off. The advisory names the feature; the role's settings say whether it is on.
3. **Is a fix out?** Then install it everywhere now:

   ```bash
   ansible-playbook emergency-patch.yml -i inventories/production --ask-vault-pass
   ```

   (As for every run: first `scripts/ansible-connect.py -i inventories/production`, which opens each host's TOTP-authenticated connection.) It installs the security updates (and any `emergency_packages` to their newest version), runs the vendor updater, restarts what was left on old code, and lists the hosts that need a reboot. For a pinned image or tool, raise the pin in this repository and run its role (`--tags bunkerweb`).
4. **No fix yet?** Apply an emergency measure from the table below until there is one, and remove it once patched.
5. **Record it** in [CHANGELOG.md](../CHANGELOG.md) when the playbook changed, with the steps an existing host needs.

## Emergency measures

Each one narrows who can reach the vulnerable code, or turns the vulnerable feature off. Use them while a fix is pending, then undo them.

| Vulnerable | Measure | How |
|---|---|---|
| sshd | Reachable only over the VPN | `firewall_ssh_public_enabled: false` in settings.yml, then `--tags firewall`. Needs Tailscale or WireGuard first; [the firewall README](../roles/firewall/README.md#ssh-only-over-the-vpn) has the order. |
| sshd | Hidden until a knock | `port_knocking_enabled: true` ([knockd](../roles/knockd/README.md)); plan lockout recovery first |
| nginx in the WAF, HTTP/2 or HTTP/3 | Those protocols off | `HTTP2: "no"` and `HTTP3: "no"` in a site's `waf.settings`, or in `bunkerweb_settings` (settings.yml holds the whole map: copy the defaults from `roles/common/defaults/main/waf.yml` first), then `--tags bunkerweb`. Clients fall back to HTTP/1.1. |
| nginx in the WAF, other | The affected setting or module off; or the site offline | the site's `waf.settings`; `sudo systemctl stop project-<project>.service` |
| A TLS library (OpenSSL, GnuTLS) | The fix running everywhere | `emergency-patch.yml`, which restarts the services on the old library; a reboot for what it lists. QUIC and DTLS, where many 2026 OpenSSL flaws were, are not used by the host's own services. |
| A project's image | The project stopped, or rolled back | `sudo systemctl stop project-<project>.service`; [rollback](../roles/projects/README.md#updates-and-rollback) |
| Anything, exploited now | Off the network | the provider's firewall or console; the host keeps its logs for later |

The WAF's rules (ModSecurity, the Core Rule Set) inspect requests for attacks on your application; they do not stop a bug in nginx's own handling of HTTP/2 or TLS, which happens before any rule runs.

## Reporting a vulnerability in this playbook

See [SECURITY.md](../SECURITY.md).
