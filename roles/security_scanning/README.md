# Role: security_scanning

Installs and schedules a suite of security scanning tools: file integrity monitoring, rootkit detection, malware scanning, compliance auditing, and daily log digests. Each tool is individually gated by an enable flag. Controlled by `scanning_enabled` in `features.yml`.

## Tools

### AIDE (Advanced Intrusion Detection Environment) — file integrity monitoring

Builds a cryptographic hash database of monitored system paths on first install. A daily cron job compares the live filesystem against that baseline and emails the operator if anything has changed. Detects binary replacement (rootkits swapping `ls`, `ps`, `sshd`), config file tampering, and permission changes.

The database is stored at restricted permissions so it cannot be updated without root. The Ansible-managed update script (`/usr/local/sbin/aide-post-update.sh`) is provided for deliberately updating the baseline after legitimate package upgrades.

### Lynis — CIS benchmark compliance audit

Runs monthly and checks several hundred configuration points derived from the CIS (Center for Internet Security) Linux Benchmark: sysctl settings, file permissions, service state, package inventory, PAM configuration, and more. Produces a scored report in `/var/log/lynis.log`. Does not send email — review the report manually after a monthly run. Catches configuration drift before an attacker does.

### rkhunter — rootkit scanner

Weekly scan checking for known rootkit signatures, hidden processes, suspicious SUID binaries, and strings in loaded kernel modules. Emails findings. Uses a different codebase from chkrootkit — running both reduces the chance a novel rootkit defeats only one scanner.

### chkrootkit — rootkit scanner (independent)

Weekly scan, independent of rkhunter. Checks for rootkit-modified binaries, hidden processes, and suspicious network listeners. Two independent scanners with different detection logic are harder to evade than one.

### ClamAV — malware scanning

Weekly full-system scan against a broad signature database updated daily via `freshclam`. Covers Linux ELF malware, web shells, and malicious scripts commonly dropped after server compromise. Scans home directories, web roots, and `/tmp` — the locations attackers most commonly use to stage tools.

### Logwatch — daily log digest

Emails a structured daily summary: SSH login failures and successes, cron outcomes, disk utilisation, package updates, and service events. Arrives before business hours to create a daily situational awareness habit. Anomalies stand out against the established baseline.

### kube-bench — Kubernetes CIS benchmark (Kubernetes nodes only)

Monthly audit of Kubernetes node configuration against the CIS Kubernetes Benchmark. Checks kubelet, API server, etcd, controller manager, and scheduler settings. Only runs when `container_mode: kubernetes`. Skipped on Compose and bare Docker hosts.

## Security threats addressed

| Threat | Tool |
|---|---|
| Binary replacement by rootkits | AIDE (daily), rkhunter + chkrootkit (weekly) |
| Web shells dropped into web roots | ClamAV (weekly) |
| Malware staged in `/tmp` or home directories | ClamAV (weekly) |
| Configuration drift from CIS baseline | Lynis (monthly), kube-bench (monthly, K8s only) |
| Attacker changes going unnoticed | AIDE alerts same-day; Logwatch provides daily situational awareness |
| Unknown rootkits defeating a single scanner | Two independent scanners (rkhunter + chkrootkit) with different codebases |

## Variables

| Variable | Description |
|---|---|
| `scanning_enabled` | Master switch. `false` skips the entire role. |
| `aide_enabled` | Enable AIDE file integrity monitoring (default: `true`) |
| `lynis_enabled` | Enable Lynis monthly compliance audit (default: `true`) |
| `rkhunter_enabled` | Enable rkhunter weekly rootkit scan (default: `true`) |
| `chkrootkit_enabled` | Enable chkrootkit weekly rootkit scan (default: `true`) |
| `clamav_enabled` | Enable ClamAV weekly malware scan (default: `true`) |
| `logwatch_enabled` | Enable Logwatch daily email digest (default: `true`) |
| `kube_bench_enabled` | Enable kube-bench monthly K8s audit (default: `true`; only runs when `container_mode: kubernetes`) |
| `rootkit_scan_minute` | Cron minute for the weekly rootkit scan |
| `rootkit_scan_hour` | Cron hour for the weekly rootkit scan |
| `rootkit_scan_dow` | Cron day-of-week for the weekly rootkit scan (0=Sunday) |

## Scan schedule summary

| Tool | Frequency | Notification |
|---|---|---|
| AIDE | Daily | Email on changes |
| rkhunter + chkrootkit | Weekly | Email on findings |
| ClamAV | Weekly | Email on findings |
| Lynis | Monthly (1st) | Log only — no email |
| kube-bench | Monthly (15th) | Email on findings |
| Logwatch | Daily | Email digest always |

## Verification

```bash
# Run AIDE check manually
sudo /usr/local/sbin/aide-check.sh

# Run rkhunter manually
sudo rkhunter --check --skip-keypress

# Run chkrootkit manually
sudo chkrootkit

# Run a ClamAV scan on a specific directory
sudo clamscan -r /home

# Run Lynis manually
sudo lynis audit system

# View the most recent security scan log
sudo tail -50 /var/log/security-scan.log

# Update the AIDE baseline after legitimate package upgrades
sudo /usr/local/sbin/aide-post-update.sh
```

## Security measures in detail

### AIDE cryptographic file integrity monitoring

**Hashes every system binary and config file on first install; daily checks alert if anything changes unexpectedly.**

An attacker who gains root access will often modify system binaries (`/bin/ls`, `/usr/sbin/sshd`) or config files to maintain access or hide their presence. AIDE (Advanced Intrusion Detection Environment) builds a database of cryptographic hashes for monitored paths on first run, then compares actual file state against that baseline daily. Any change (including permission changes, file size changes, or content changes) is reported. The database itself is stored with restricted permissions so it cannot be updated without root access.

[Read more ↗](https://aide.github.io/)

### rkhunter and chkrootkit rootkit scanning

**Two independent scanners check for rootkit signatures, hidden processes, and suspicious kernel modules weekly.**

Rootkits are attacker tools that modify the OS to hide their presence — replacing `ps` with a version that omits attacker processes, loading kernel modules that intercept syscalls, creating hidden network listeners. Both rkhunter and chkrootkit maintain signature databases of known rootkits and check for behavioral indicators like SUID root binaries in unusual locations, discrepancies between `/proc` and the `ps` binary's view of running processes, and suspicious strings in the kernel module list. Using two independent tools with different codebases reduces the chance of a rootkit defeating both.

[Read more ↗](https://rkhunter.sourceforge.net/)

### ClamAV malware scanning

**Weekly full-system scan against a broad malware signature database, updated daily.**

While primarily known as an email gateway scanner, ClamAV maintains signatures for a broad range of malware including Linux ELF binaries, web shells, and malicious scripts that are commonly dropped after a server compromise. Weekly scans cover user home directories, web roots, and temporary directories — the locations where attackers most commonly drop tools. The database is updated daily via `freshclam` to stay current with newly-discovered malware.

[Read more ↗](https://www.clamav.net/)

### Lynis CIS benchmark compliance audit

**Monthly audit of host configuration against CIS hardening recommendations, surfacing gaps in the security posture.**

Lynis tests several hundred configuration checks derived from the CIS (Center for Internet Security) Benchmark for Linux — checking sysctl settings, file permissions, service configurations, package states, and more. It produces a scored report highlighting findings and recommendations. Running it monthly catches configuration drift (a package update that re-enables a disabled service, a manual change that introduced a permission weakness) before an attacker does.

[Read more ↗](https://cisofy.com/lynis/)

### kube-bench Kubernetes CIS benchmark audit

**Monthly audit of Kubernetes node configuration against the CIS Kubernetes Benchmark (Kubernetes nodes only).**

kube-bench is to Kubernetes what Lynis is to Linux: it checks the configuration of kubelet, the API server, etcd, the controller manager, and the scheduler against the CIS Kubernetes Benchmark. It verifies that insecure defaults have been overridden — anonymous authentication disabled, audit logging enabled, etcd peer TLS enforced, pod security admission configured, and more. Runs monthly on the 15th, separate from the Lynis schedule to spread I/O load.

[Read more ↗](https://github.com/aquasecurity/kube-bench)
