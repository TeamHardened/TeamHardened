# Role: security_scanning

Installs and schedules a suite of security scanning tools: file integrity monitoring, rootkit detection, malware scanning, compliance auditing, and daily log digests. Each tool is individually gated by an enable flag. Controlled by `scanning_enabled` in `features.yml`.

## Tools

### AIDE (Advanced Intrusion Detection Environment) — file integrity monitoring

Builds a cryptographic hash database of monitored system paths on first install. A daily cron job compares the live filesystem against that baseline and emails the operator if anything has changed. Detects binary replacement (rootkits swapping `ls`, `ps`, `sshd`), config file tampering, and permission changes.

The database is stored at restricted permissions so it cannot be updated without root.

**One AIDE check, not two.** On Debian/Ubuntu the aide package enables its own `dailyaidecheck.timer`. It runs as the unprivileged `_aide` user, which cannot write to the root-only `/var/lib/aide`, so it fails every night (`mkdir: cannot create directory '/var/lib/aide/dailyaidecheck': Permission denied`) and, when it works, mails through `mail(1)` outside the alert pipeline. The role stops and masks that timer; its own `aide-check.sh` cron job is the single source of AIDE alerts. To use Debian's job instead, `systemctl unmask dailyaidecheck.timer` and remove the "AIDE daily integrity check" cron entry.

**Log rotation.** `/var/log/aide/*.log` is rotated by `/etc/logrotate.d/aide` with the playbook's security-log retention (one year by default). Rocky/AlmaLinux's aide package ships a file at that path; the role replaces it in place so the logs appear in exactly one logrotate file. `/var/log/security-scan.log` is rotated by the [logging](../logging/README.md#log-rotation-ownership) role's `security` drop-in.

**Baseline refresh after updates.** Updates change monitored binaries, so the baseline is rebuilt automatically after every automatic package update. On all four distributions a systemd drop-in (`/etc/systemd/system/<unit>.d/aide-post-update.conf`) runs `/usr/local/sbin/aide-post-update.sh` after the unit that installs updates finishes successfully:

| Distribution | Updater unit (set up by the base role) |
|---|---|
| Debian / Ubuntu | `apt-daily-upgrade.service` (unattended-upgrades) |
| Rocky / AlmaLinux | `dnf-automatic-install.service` |
| openSUSE Leap | `zypper-security-update.service` |
| all | `vendor-package-update.service` (Docker, Tailscale and other vendor-repository packages) |

The script runs `aide --update` (5–10 minutes) only when the set of installed packages changed since the baseline was built, so daily timer runs that install nothing cost nothing and, more important, do not quietly accept unrelated file changes into the baseline. It decides this by comparing a fingerprint of the installed-package list (`/var/lib/aide/package-set.sha256`) through `/usr/local/sbin/package-set-state`, the same helper the rkhunter hook uses. File timestamps are not a usable signal: on Rocky/AlmaLinux even a read-only `rpm -q` modifies the rpm database files. The differences `aide --update` recorded are kept in `/var/log/aide/aide-update.log`. Trade-off: anything else that changed on disk since the last daily check (`aide_check_hour`, 03:00 by default) is accepted into the new baseline at the same time; the update log keeps the record of what was accepted. Packages you install by hand are reported by the daily check until the next automatic update that changes packages, or until you run the script with `--force`.

### Lynis — CIS benchmark compliance audit

Runs monthly and checks several hundred configuration points derived from the CIS (Center for Internet Security) Linux Benchmark: sysctl settings, file permissions, service state, package inventory, PAM configuration, and more. Produces a scored report in `/var/log/lynis.log`. Does not send email — review the report manually after a monthly run. Catches configuration drift before an attacker does.

### rkhunter — rootkit scanner

Weekly scan checking for known rootkit signatures, hidden processes, suspicious SUID binaries, and strings in loaded kernel modules. Emails findings. Uses a different codebase from chkrootkit — running both reduces the chance a novel rootkit defeats only one scanner.

rkhunter also compares system binaries against a baseline of their hashes and permissions (`rkhunter --propupd`). The playbook builds that baseline once, at install, and never again: re-baselining records whatever is on disk as known-good, so doing it on every run would silently accept a binary an attacker had replaced. Package updates legitimately change binaries, so the baseline is rebuilt after them, by the same hook that refreshes AIDE (`/usr/local/sbin/rkhunter-post-update.sh`, run from a systemd drop-in on each package updater unit, and only when the set of installed packages changed). After a deliberate manual change to a system binary, run `sudo rkhunter --propupd` yourself.

### chkrootkit — rootkit scanner (independent)

Weekly scan, independent of rkhunter. Checks for rootkit-modified binaries, hidden processes, and suspicious network listeners. Two independent scanners with different detection logic are harder to evade than one.

### ClamAV — malware scanning

Weekly full-system scan against a broad signature database updated daily via `freshclam`. Covers Linux ELF malware, web shells, and malicious scripts commonly dropped after server compromise. Scans home directories, web roots, and `/tmp` — the locations attackers most commonly use to stage tools.

### maldet (Linux Malware Detect) — PHP web-shell scanning (opt-in)

Weekly scan aimed at PHP web shells and hosting-specific malware that ClamAV's signatures often miss. **Off by default** (`maldet_enabled: false`) because of how it is distributed; see [maldet: why it is opt-in](#maldet-why-it-is-opt-in).

### Logwatch — daily log digest

Emails a structured daily summary: SSH login failures and successes, cron outcomes, disk utilisation, package updates, and service events. Arrives before business hours to create a daily situational awareness habit. Anomalies stand out against the established baseline.

### kube-bench — Kubernetes CIS benchmark (Kubernetes nodes only)

Monthly audit of Kubernetes node configuration against the CIS Kubernetes Benchmark. Checks kubelet, API server, etcd, controller manager, and scheduler settings. Only runs when `container_mode: kubernetes`. Skipped on Compose and bare Docker hosts. The binary comes from GitHub releases and is checksum-verified; see [kube-bench updates](#kube-bench-updates-auto-or-pinned).

## Security threats addressed

| Threat | Tool |
|---|---|
| Binary replacement by rootkits | AIDE (daily), rkhunter + chkrootkit (weekly) |
| Web shells dropped into web roots | ClamAV (weekly), maldet (weekly, if enabled) |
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
| `maldet_enabled` | Install and run maldet in the weekly malware scan (default: `false`, see [maldet: why it is opt-in](#maldet-why-it-is-opt-in)) |
| `maldet_tarball_url` | Where the maldet tarball is downloaded from (rfxn's moving "current" URL) |
| `maldet_tarball_sha256` | SHA256 the tarball must match; the install fails when it does not |
| `logwatch_enabled` | Enable Logwatch daily email digest (default: `true`) |
| `kube_bench_enabled` | Enable kube-bench monthly K8s audit (default: `false`; only runs when `container_mode: kubernetes`) |
| `standalone_tools_update_policy` | `auto` (default): install the newest kube-bench release on each playbook run, verified against Aqua's published checksums. `pinned`: install exactly `kube_bench_version`. Shared with Trivy, Proton Mail Bridge and cloudflared (openSUSE). |
| `kube_bench_version` | kube-bench version for pinned mode (and the fallback when GitHub is unreachable on a first install) |
| `kube_bench_checksum_amd64` / `kube_bench_checksum_arm64` | SHA256 of the `linux_amd64` / `linux_arm64` archive for `kube_bench_version` |
| `rootkit_scan_minute` | Cron minute for the weekly rootkit scan |
| `rootkit_scan_hour` | Cron hour for the weekly rootkit scan |
| `rootkit_scan_dow` | Cron day-of-week for the weekly rootkit scan (0=Sunday) |

## Scan schedule summary

| Tool | Frequency | Notification |
|---|---|---|
| AIDE | Daily | Email on changes |
| rkhunter + chkrootkit | Weekly | Email on findings |
| ClamAV | Weekly | Email on findings |
| maldet (opt-in) | Weekly, with ClamAV | Email on findings |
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

# Accept deliberate changes (manual package installs, edited configs) into the AIDE baseline
sudo /usr/local/sbin/aide-post-update.sh --force
```

## Security measures in detail

### AIDE cryptographic file integrity monitoring

**Hashes every system binary and config file on first install; daily checks alert if anything changes unexpectedly.**

An attacker who gains root access will often modify system binaries (`/bin/ls`, `/usr/sbin/sshd`) or config files to maintain access or hide their presence. AIDE (Advanced Intrusion Detection Environment) builds a database of cryptographic hashes for monitored paths on first run, then compares actual file state against that baseline daily. Any change (including permission changes, file size changes, or content changes) is reported. The database itself is stored with restricted permissions so it cannot be updated without root access.

[Read more 🡽](https://aide.github.io/)

### rkhunter and chkrootkit rootkit scanning

**Two independent scanners check for rootkit signatures, hidden processes, and suspicious kernel modules weekly.**

Rootkits are attacker tools that modify the OS to hide their presence — replacing `ps` with a version that omits attacker processes, loading kernel modules that intercept syscalls, creating hidden network listeners. Both rkhunter and chkrootkit maintain signature databases of known rootkits and check for behavioral indicators like SUID root binaries in unusual locations, discrepancies between `/proc` and the `ps` binary's view of running processes, and suspicious strings in the kernel module list. Using two independent tools with different codebases reduces the chance of a rootkit defeating both.

[Read more 🡽](https://rkhunter.sourceforge.net/)

### ClamAV malware scanning

**Weekly full-system scan against a broad malware signature database, updated daily.**

While primarily known as an email gateway scanner, ClamAV maintains signatures for a broad range of malware including Linux ELF binaries, web shells, and malicious scripts that are commonly dropped after a server compromise. Weekly scans cover user home directories, web roots, and temporary directories — the locations where attackers most commonly drop tools. The database is updated daily via `freshclam` to stay current with newly-discovered malware.

[Read more 🡽](https://www.clamav.net/)

### Lynis CIS benchmark compliance audit

**Monthly audit of host configuration against CIS hardening recommendations, surfacing gaps in the security posture.**

Lynis tests several hundred configuration checks derived from the CIS (Center for Internet Security) Benchmark for Linux — checking sysctl settings, file permissions, service configurations, package states, and more. It produces a scored report highlighting findings and recommendations. Running it monthly catches configuration drift (a package update that re-enables a disabled service, a manual change that introduced a permission weakness) before an attacker does.

[Read more 🡽](https://cisofy.com/lynis/)

### kube-bench Kubernetes CIS benchmark audit

**Monthly audit of Kubernetes node configuration against the CIS Kubernetes Benchmark (Kubernetes nodes only).**

kube-bench is to Kubernetes what Lynis is to Linux: it checks the configuration of kubelet, the API server, etcd, the controller manager, and the scheduler against the CIS Kubernetes Benchmark. It verifies that insecure defaults have been overridden — anonymous authentication disabled, audit logging enabled, etcd peer TLS enforced, pod security admission configured, and more. Runs monthly on the 15th, separate from the Lynis schedule to spread I/O load.

[Read more 🡽](https://github.com/aquasecurity/kube-bench)

### kube-bench updates: auto or pinned

**kube-bench is downloaded from GitHub releases (Aqua publishes no apt/rpm repository for it), so the archive is verified before it is unpacked and installed.**

A binary that runs as root on a Kubernetes node is a high-value target: the Trivy compromise of March 2026 (see the [sbom_scan README](../sbom_scan/README.md#why-pinned-mode-exists-the-march-2026-trivy-compromise)) came from the same vendor. `standalone_tools_update_policy` in `group_vars/all/advanced.yml` decides which version is installed:

| | `auto` (default) | `pinned` |
|---|---|---|
| Version | Newest release, looked up through the GitHub API on **each playbook run** | Exactly `kube_bench_version` |
| Verified against | `kube-bench_<version>_checksums.txt` , the SHA256 list Aqua publishes as an asset of that release | `kube_bench_checksum_amd64` / `kube_bench_checksum_arm64` , committed in your repository |
| Newer release | Installed on the next run | Not installed; each run prints a ⚠️ notice |
| GitHub unreachable | Keeps the installed version (or installs the pinned one, verified, on a fresh host) | Unaffected |

In both modes nothing is installed when the checksum does not match, an installed version that already matches is left alone, and a version newer than the pin is never downgraded automatically. Downloads go to the root-only `/var/cache/standalone-tools` directory instead of world-writable `/tmp` .

Auto mode protects against a tampered or corrupted download, but trusts whatever Aqua publishes: a malicious release uploaded together with a matching checksums file would be installed. Pinned mode closes that gap at the cost of manual bumps.

**Bumping the pin:** read the [kube-bench release notes 🡽](https://github.com/aquasecurity/kube-bench/releases) , then copy both checksums from the release's checksums file:

```bash
V=0.16.0
curl -sL "https://github.com/aquasecurity/kube-bench/releases/download/v$V/kube-bench_${V}_checksums.txt" | grep -E 'linux_(amd64|arm64)\.tar\.gz'
```

Set `kube_bench_version` , `kube_bench_checksum_amd64` and `kube_bench_checksum_arm64` in `group_vars/all/advanced.yml` and re-run with `--tags security_scanning` .

### maldet: why it is opt-in

**maldet is off by default because the only way to install it is to run an unsigned installer script from the vendor as root.**

rfxn publishes maldet as a tarball at a moving URL (`maldetect-current.tar.gz`) with no signature. Earlier versions of this role downloaded whatever that URL served, ran its `install.sh` as root, and turned on maldet's own *code* self-update, which downloads and runs new maldet code as root every day from the same unsigned source. Whoever controls that download (a compromised rfxn server, a hijacked DNS record) would control every host.

When you set `maldet_enabled: true` , the role:

- downloads the tarball and **refuses it unless it matches `maldet_tarball_sha256`** . Because the URL always serves the newest release, the install **fails loudly whenever rfxn publishes a new one**. That is deliberate: it makes you review the new release and bump the checksum on purpose, instead of silently running new root code;
- switches maldet's code self-update **off** (`autoupdate_version="0"`) and keeps signature updates **on** (`autoupdate_signatures="1"`). Signatures are detection data that maldet matches files against, not code it executes, and stale signatures would make it useless;
- prints a ⚠️ warning on every run, so the trade-off stays visible.

Enable it only on hosts that serve PHP or user-uploaded content, where ClamAV alone leaves a gap. ClamAV keeps scanning either way, and the weekly scan script skips maldet cleanly when it is disabled or missing.

**Bumping the checksum** (the error message prints the same steps):

```bash
curl -sLO https://www.rfxn.com/downloads/maldetect-current.tar.gz
tar tzf maldetect-current.tar.gz | head -1        # version inside
curl -s https://www.rfxn.com/downloads/maldetect-current.tar.gz.md5 ; md5sum maldetect-current.tar.gz
sha256sum maldetect-current.tar.gz                # → maldet_tarball_sha256
```

Compare the MD5 with rfxn's published `.md5` file (on 2026-10-04 rfxn's `.sha256` file was stale and did not match the tarball, so do not rely on it). Re-running the playbook with a new checksum re-runs the installer, which keeps the existing `conf.maldet` .

#### Removing maldet

Setting `maldet_enabled: false` does **not** uninstall a maldet that an earlier run installed. The role switches off its code self-update, stops using it in the weekly scan, and prints a ⚠️ reminder. To remove it:

```bash
sudo /usr/local/maldetect/uninstall.sh   # asks for confirmation (y)
```

maldet's own uninstaller stops and removes `maldet.service` , deletes `/usr/local/maldetect*` (including its quarantine), its cron jobs (`/etc/cron.daily/maldet` , `/etc/cron.d/maldet_pub`), the `/usr/local/sbin/maldet` and `lmd` links, and the rfxn signature files it added to ClamAV's database directory. Review the quarantine (`maldet --report list`) first if it has ever found anything.
