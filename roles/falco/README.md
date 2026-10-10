# Role: falco

Falco is a CNCF-graduated, Apache 2.0 runtime security tool that uses eBPF to monitor kernel system calls in real time. It detects post-compromise behaviour that auditd and Docker daemon hardening cannot see: a shell spawned inside a container, a sensitive file read by an unexpected process, a write to a normally read-only directory, or a privilege escalation attempt.

## Threat model

Falco addresses the **post-compromise detection** gap — activity that happens *inside* running containers or *after* an attacker has already obtained a foothold on the host.

| Threat | Falco detection |
|---|---|
| Shell in container | `spawned_shell_in_container` rule — detects `/bin/sh`, `/bin/bash` etc. launched as a child of a container entrypoint process |
| Sensitive file access | `read_sensitive_file_trusted_after_startup` / `read_sensitive_file_untrusted` — flags reads of `/etc/shadow`, `/etc/passwd`, SSH keys by unexpected processes |
| Write to system directories | `write_etc_directory`, `modify_binary_dirs` — detects tampering with `/etc`, `/usr`, `/bin` from inside a container |
| Privilege escalation | `setuid_or_setgid` — detects SUID/SGID execution; `create_hardlink_over_sensitive_files` |
| Unexpected network activity | `unexpected_network_inbound` / `unexpected_outbound_connection` — detects containers opening connections on ports not in their expected profile |

These are the built-in rule highlights. The full default ruleset (`/etc/falco/falco_rules.yaml`) covers many more scenarios.

## How it works

```
Kernel system calls (execve, open, connect, …)
   ↓
modern_ebpf CO-RE probe (embedded in falco binary, no DKMS)
   ↓
Falco engine — evaluates rules against each syscall + container context
   ↓
syslog output (program "falco", priority ≥ falco_min_priority)
   ↓
webhook role's f_webhook_falco filter → Slack/Discord/webhook target
```

## Prerequisites

- Kernel ≥ 5.8 with BPF support (all four supported distributions qualify — Rocky/AlmaLinux 10 ships 6.12, Debian 13 ships 6.12, Ubuntu 26.04 ships 6.x, openSUSE Leap 16 ships 6.x).
- Debian 13, Ubuntu 26.04 LTS, Rocky/AlmaLinux 10: fully supported.
- openSUSE Leap: **not supported** — Falco does not publish an official zypper repository. The role warns and skips. On Kubernetes nodes consider the [Falco Helm chart 🡽](https://artifacthub.io/packages/helm/falco-security/falco) as a distribution-agnostic alternative.
- BPF compatibility: `roles/base` sets `kernel.unprivileged_bpf_disabled = 1` (blocks unprivileged BPF only). Falco runs as root with `CAP_BPF`/`CAP_SYS_ADMIN` and is not affected.

## Enabling

In [group_vars/all/features.yml](../../group_vars/all/features.yml):

```yaml
falco_enabled: true
```

## Variables

### features.yml

| Variable | Default | Description |
|---|---|---|
| `falco_enabled` | `false` | Install and configure Falco |

### advanced.yml

| Variable | Default | Description |
|---|---|---|
| `falco_min_priority` | `warning` | Minimum alert priority forwarded to syslog. Options: `debug`, `info`, `notice`, `warning`, `error`, `critical`. `debug` is very noisy; `warning` is recommended for production. |
| `falco_custom_rules` | `[]` | List of additional rule file paths to load (e.g. `/etc/falco/falco_rules.local.yaml`). Custom files are not managed by this playbook — create and maintain them manually. |

## Verification

After running the playbook with `falco_enabled: true`:

```bash
# Check service status
sudo systemctl status falco-modern-bpf

# Watch live alerts (leave running, then trigger a test event in another terminal)
sudo journalctl -fu falco-modern-bpf

# Trigger a test rule — reading /etc/shadow from inside a running container:
docker run --rm alpine cat /etc/shadow
# (Falco should emit a "read_sensitive_file_untrusted" alert in the journal)

# Check syslog for falco messages
sudo grep 'falco' /var/log/syslog | tail -20
```

## Tuning false positives

Some environments generate false positives from legitimate activity. Tune via `/etc/falco/falco_rules.local.yaml` (not managed by Ansible — changes are preserved across playbook runs):

```yaml
# Example: suppress "shell in container" alert for a trusted image
- rule: Spawned Shell In Container
  condition: and not container.image.repository = "my-trusted-image"
  output: Append output
  append: true
```

Refer to [Falco's rule authoring guide 🡽](https://falco.org/docs/rules/appending-rules/) for the full local override syntax.

## Removal

```bash
sudo systemctl disable --now falco-modern-bpf
sudo apt remove falco && sudo rm /etc/apt/sources.list.d/falco.sources # Debian/Ubuntu
sudo dnf remove falco && sudo rm /etc/yum.repos.d/falcosecurity.repo # RHEL
```

## SELinux / AppArmor

Falco runs as root with `CAP_BPF` and `CAP_PERFMON`. On RHEL/Rocky/AlmaLinux with SELinux enforcing, the modern eBPF probe may generate AVC denials on first boot. To diagnose and resolve:

```bash
sudo ausearch -m avc -ts recent | audit2why
sudo ausearch -m avc -ts recent | audit2allow -M falco-local
sudo semodule -i falco-local.pp
```

Falco does not ship a pre-built SELinux policy module. No AppArmor profile is shipped for Debian/Ubuntu either — Falco itself runs unconfined, consistent with how other daemon tools in this playbook operate.

## Package updates

`falco` is installed from The Falco Project's own repository, which the distro's automatic security updates never touch. The role therefore registers it in `/etc/vendor-packages.d/falco.list` , and the base role's [vendor package update mechanism](../base/README.md#10-vendor-package-updates) keeps it patched according to `vendor_packages_update_policy` : by default (`auto`) it is upgraded daily and you get an email listing `old → new`; with `pinned` it is installed at the exact version in `vendor_package_versions` , held, and a weekly email tells you when a newer release exists. The linked section explains how to pin a fleet and how to bump a pin.

## Security measures in detail

### Repository signing key verification

**Pins the fingerprint of The Falco Project's package signing key and stops the play if the downloaded key does not match.**

Every package from the Falco repository is trusted because it is signed with The Falco Project's GPG key. Downloading that key and trusting whatever arrives ("trust on first download") means anyone who can tamper with the download (a compromised web server or CDN, a DNS hijack, a TLS-intercepting proxy) could substitute their own key and push malicious packages that install as root. This role downloads the key to `/var/cache/repo-signing-keys/falco.asc` , checks that its primary-key fingerprint(s) exactly match `falco_gpg_fingerprints` in `vars/<Family>.yml` , and only then installs it (the apt keyring at `/usr/share/keyrings/falco-archive-keyring.gpg` , or `/etc/pki/rpm-gpg/RPM-GPG-KEY-falcosecurity` plus the RPM database on RHEL) and adds the repository. The match is exact, so a key file with an extra key appended also fails. RHEL repositories point `gpgkey=` at the verified local file rather than a URL, so dnf never imports a key straight from the network.

| Family | Pinned fingerprint | Key | Corroborated by |
|---|---|---|---|
| Debian / Ubuntu, RHEL / Rocky / Alma | `478B 2FBB C75F 4237 B731 DA43 6510 6822 B35B 1B1F` | Falcosecurity Package Signing, expires 2028-12-10 | [Falco package docs 🡽](https://falco.org/docs/setup/packages/) |

On RHEL the repository is now written by `yum_repository` instead of downloading Falco's `.repo` file, because a downloaded `.repo` file is itself unverified.

**If the vendor rotates its key,** the play stops with a `SECURITY CHECK FAILED` message before anything is installed. Do not copy the new fingerprint from the error message, since that is exactly what an attacker would want. Inspect the downloaded key with `gpg --show-keys /var/cache/repo-signing-keys/falco.asc` , confirm the fingerprint against the key list on [Falco's package docs 🡽](https://falco.org/docs/setup/packages/) , then update `falco_gpg_fingerprints` in each affected `vars/<Family>.yml` file.

### Falco eBPF runtime monitoring

**Watches every kernel system call in real time and alerts on behavior that indicates post-compromise activity inside containers or on the host.**

Falco attaches a CO-RE (Compile Once - Run Everywhere) eBPF probe to the kernel that intercepts every system call made by every process on the host. The built-in ruleset includes hundreds of behavioral patterns that indicate post-exploitation: a shell spawned inside a container, a process reading `/etc/shadow`, a container mounting the host filesystem, `kubectl exec` into a production pod, or a process establishing an outbound connection to an unexpected IP. Unlike signature-based tools that look at file content, Falco sees what processes *do* — making it effective against novel malware.

[Read more 🡽](https://falco.org/docs/)

### Container escape detection

**Falco's built-in rules alert when a container process attempts to access host resources it should not be able to reach.**

Container escapes — where code running inside a container gains access to the host OS — are among the most severe vulnerabilities in containerized environments. Falco detects the syscall patterns that container escape techniques use: mounting host paths, accessing `/proc/self/exe` to overwrite the host binary, using `nsenter` or `unshare`, creating device files, or writing to host-owned directories. The detection fires in real time, before the escape is complete in many cases.

[Read more 🡽](https://falco.org/docs/rules/)
