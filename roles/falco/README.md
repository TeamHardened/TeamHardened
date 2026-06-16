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

- Kernel ≥ 5.8 with BPF support (all four supported distributions qualify — Rocky/AlmaLinux 9 ships 5.14, Debian 12 ships 6.1, Ubuntu 26.04 ships 6.x, openSUSE Leap 16 ships 6.x).
- Debian 12, Ubuntu 26.04 LTS, Rocky/AlmaLinux 9: fully supported.
- openSUSE Leap: **not supported** — Falco does not publish an official zypper repository. The role warns and skips. On Kubernetes nodes consider the [Falco Helm chart](https://artifacthub.io/packages/helm/falco-security/falco) as a distribution-agnostic alternative.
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

Refer to [Falco's rule authoring guide](https://falco.org/docs/rules/appending-rules/) for the full local override syntax.

## Removal

```bash
sudo systemctl disable --now falco-modern-bpf
sudo apt remove falco && sudo rm /etc/apt/sources.list.d/falco.list  # Debian/Ubuntu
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
