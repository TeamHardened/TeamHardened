# Role: security_scanning

![Layer: detection](../../docs/diagrams/layer-detection.svg)

## In one sentence

Scheduled scans look for what an intruder leaves behind (changed system files, rootkits, malware) and for settings that drifted from a hardened baseline, and report it the next morning at the latest.

**Assumes:** [monitoring and audit trails](../../README.md#monitoring-audit-trails-and-accountability). **Builds on:** the [base](../base/README.md) role (its updaters trigger the baseline refresh, and its `host-alert` carries every finding); the [ids](../ids/README.md) role watches the same system in real time.

## Concepts

### Four kinds of scan

| Kind | Asks | Tools | When |
|---|---|---|---|
| **Integrity** | Did any monitored file change since the baseline? | AIDE | daily |
| **Signatures** | Does anything match a known rootkit or malware? | rkhunter, chkrootkit; ClamAV (and maldet, opt-in) | weekly |
| **Configuration audit** | How far is this server from a hardening benchmark, and did it drift? | Lynis, the DevSec baselines, OpenSCAP; kube-bench on Kubernetes nodes | monthly |
| **Log digest** | What happened yesterday, at a glance? | Logwatch | daily |

They complement each other: a signature scanner recognises only what it already knows, an integrity check notices any change but cannot tell a legitimate one from an attack, and an audit catches a weakness before anyone uses it. Two independent rootkit scanners with different code are harder to evade than one.

### A baseline, and keeping it honest

<details>
<summary>How the file integrity baseline is kept</summary>

On its first run the role installs AIDE and builds the baseline once: a hash of every monitored file. Every day a check compares the live files with the baseline, and any change raises an alert: a summary emailed and the full report kept on the server. After each package update, automatic security or vendor updates, the installed-package list is fingerprinted: only if packages changed is the baseline rebuilt, replacing the old one, with what changed kept in a log. If no packages changed, the baseline stays, so nothing else is quietly accepted. A change you made by hand is accepted with aide-post-update.sh --force. rkhunter keeps its own baseline the same way.

</details>

![How the file integrity baseline is kept](diagrams/baseline.svg)

An integrity check compares the system against a **baseline**: a hash of every monitored program, library and setting, recorded when the server was known to be good. The baseline is only as trustworthy as its last update. Rebuilt on every run, it would record an intruder's replacement program as the new normal. So it is built once, and rebuilt only after a package update that actually changed packages; changes made in between are reported, never quietly accepted.

### Scans on a schedule

Every scan runs from a **systemd timer**, not cron: no role installs a cron daemon and a minimal server may have none, which would silently stop every scan. A timer also catches up on a scan the server missed while it was off. A timer starts no new run while the last one is still going, so a scan that hangs would silently stop all the runs after it: every scan has a **time limit**, and an alert says when one was stopped at it. Findings are raised with `host-alert`, so they are logged, kept on the server and summarised by email like every other alert.

## How this project hardens it

### Security threats addressed

| Threat | Mitigation in the code |
|---|---|
| Replaced programs or changed settings | [the daily AIDE check](templates/aide-check.sh.j2#L3 "§doc scan.aide-check") against [a baseline built once](tasks/aide-baseline.yml#L39 "§doc scan.aide-baseline") |
| A tampered change accepted into the baseline | [rebuilt only when packages changed](../base/tasks/package_set.yml#L2 "§doc base.package-set"), [after each updater](templates/aide-post-update.sh.j2#L3 "§doc scan.aide-update") |
| Known rootkits | [rkhunter](tasks/rkhunter.yml#L2 "§doc scan.rkhunter") and [chkrootkit](tasks/chkrootkit.yml#L2 "§doc scan.chkrootkit") in [the weekly scan](templates/security-scan.sh.j2#L3 "§doc scan.weekly") |
| Malware and web shells | [ClamAV](tasks/clamav.yml#L2 "§doc scan.clamav"), [maldet](tasks/maldet.yml#L2 "§doc scan.maldet") (opt-in) |
| Settings drifting from a hardened baseline | [the compliance scans](tasks/compliance.yml#L2 "§doc scan.compliance") (DevSec baselines, OpenSCAP, Lynis), [alerting on each new failure](templates/compliance-scan.j2#L4 "§doc scan.compliance-script"); [kube-bench](tasks/kubebench.yml#L2 "§doc scan.kube-bench") |
| A scan that silently never runs | [systemd timers](tasks/timer.yml#L2 "§doc scan.timers"), not cron |
| A scan that hangs, and so stops every later run | [a time limit on every scan](tasks/timer.yml#L26 "§doc scan.timeout"), with [an alert](templates/scan-timeout-alert.j2#L3 "§doc scan.timeout-alert") |
| A tampered scanner download | [maldet's tarball checked](tasks/maldet.yml#L68 "§doc scan.maldet-checksum"); [kube-bench](tasks/kubebench.yml#L43 "§doc scan.kube-bench-updates") and [cinc-auditor](tasks/compliance.yml#L43 "§doc scan.cinc-auditor") verified, auto or pinned |

### Security measures in detail

<details id="aide-cryptographic-file-integrity-monitoring">
<summary><strong>AIDE file integrity monitoring</strong></summary>

> **A daily check compares every monitored file with a baseline recorded when the server was known to be good.**
>
> An intruder with root usually replaces programs (`ls`, `ps`, `sshd`) or changes settings so they can return. AIDE reports any change of content, permissions or size, and the report names the files. The baseline is built once, and refreshed automatically after the updaters (unattended-upgrades, dnf-automatic, openSUSE's patch timer, vendor updates) only when the set of installed packages changed; what the refresh accepted is logged in `/var/log/aide/aide-update.log`. Anything else that changed on disk since the last daily check is accepted at the same time, which is why the check runs daily. On Debian and Ubuntu the package's own nightly job is turned off: it runs as a user that cannot read the baseline and mails outside the alert path.
>
> Container storage is left out: image layers, containers and volumes, which change with every image update and every write a container makes. Scanning them would make the first baseline take hours and raise an alert after every update. Images are checked on the way in instead (pinned by digest and handed over by ID, as the [projects](../projects/README.md) role describes); the rest of each project account's home and the compose files stay watched.
>
> **Configurable:** `aide_enabled`, `aide_schedule`, `aide_timeout_minutes` (how long a whole scan may take: the first baseline; the daily check, which is stopped with an alert; and a refresh during a run, which warns and lets the run finish; `auto`, the default, sizes it to the host from its disk and speed, then from how long its scans took: [the design](../../docs/design/resource-plan.md)), `aide_skip_container_storage`, `aide_skip_changing_data`. **In the code:** [AIDE](tasks/aide.yml#L2 "§doc scan.aide"), [one check, not two](tasks/aide.yml#L20 "§doc scan.aide-one-check"), [root-only after every boot](tasks/aide.yml#L48 "§doc scan.aide-tmpfiles"), [container storage left out](tasks/aide.yml#L80 "§doc scan.aide-skip"), [logs and queues left out](tasks/aide.yml#L115 "§doc scan.aide-skip-data"), [the baseline](tasks/aide-baseline.yml#L39 "§doc scan.aide-baseline"), [built at the end of a full run](tasks/aide.yml#L182 "§doc scan.aide-baseline-when"), [its time counted in the same run](tasks/aide-duration.yml#L2 "§doc scan.aide-duration"), [the refresh during a run](tasks/aide-refresh.yml#L2 "§doc scan.aide-refresh"), [the check](templates/aide-check.sh.j2#L3 "§doc scan.aide-check"), [the refresh](templates/aide-post-update.sh.j2#L3 "§doc scan.aide-update").

</details>

<details id="rkhunter-and-chkrootkit-rootkit-scanning">
<summary><strong>rkhunter and chkrootkit rootkit scanning</strong></summary>

> **Two independent scanners look for rootkits, hidden processes and suspicious kernel modules every week.**
>
> Both look for known rootkits and for the behaviour of unknown ones: SUID programs in odd places, processes `ps` does not show, strange strings in the kernel's module list. rkhunter also compares system programs with its own baseline of their properties, kept the same way as AIDE's: built once, refreshed only after package updates that changed packages. After a deliberate manual change to a system program, run `sudo rkhunter --propupd`.
>
> **Configurable:** `rkhunter_enabled`, `chkrootkit_enabled`, `rootkit_scan_schedule`. **In the code:** [rkhunter](tasks/rkhunter.yml#L2 "§doc scan.rkhunter"), [its baseline](tasks/rkhunter.yml#L67 "§doc scan.rkhunter-baseline"), [its refresh](templates/rkhunter-post-update.sh.j2#L3 "§doc scan.rkhunter-update"), [chkrootkit](tasks/chkrootkit.yml#L2 "§doc scan.chkrootkit"), [the weekly scan](templates/security-scan.sh.j2#L3 "§doc scan.weekly").

</details>

<details id="clamav-malware-scanning">
<summary><strong>ClamAV malware scanning (and maldet)</strong></summary>

> **A weekly scan of home directories, project directories and temporary directories, with signatures updated daily.**
>
> ClamAV recognises Linux malware, web shells and malicious scripts, in the places attackers usually drop their tools; `freshclam` keeps the signatures current. maldet adds PHP web-shell detection for servers that host PHP or user uploads, and is **off by default** because its vendor publishes only an unsigned installer; see [Turning on maldet](#turning-on-maldet).
>
> **Configurable:** `clamav_enabled`, `maldet_enabled`, `malware_scan_schedule`. **In the code:** [ClamAV](tasks/clamav.yml#L2 "§doc scan.clamav"), [one signature updater](tasks/clamav.yml#L83 "§doc scan.freshclam-one"), [maldet](tasks/maldet.yml#L2 "§doc scan.maldet"), [its checksum](tasks/maldet.yml#L68 "§doc scan.maldet-checksum"), [the weekly scan](templates/security-scan.sh.j2#L3 "§doc scan.weekly").

</details>

<details id="lynis-cis-benchmark-compliance-audit">
<summary><strong>Lynis configuration audit</strong></summary>

> **A monthly audit scores the server against several hundred hardening checks, and an alert says when the score drops.**
>
> Lynis checks kernel settings, permissions, services, packages and authentication, and writes a hardening index (0 to 100) and its warnings to `/var/log/lynis-report.dat`. The monthly run compares them with the last run's: a lower index, or a warning the last run did not have, raises an alert. That catches drift, such as an update that re-enabled a service, before an attacker does.
>
> **Configurable:** `lynis_enabled`, `lynis_scan_schedule`. **In the code:** [Lynis](tasks/lynis.yml#L2 "§doc scan.lynis"), [the comparison](templates/compliance-scan.j2#L4 "§doc scan.compliance-script").

</details>

<details id="compliance-scans">
<summary><strong>DevSec baselines and OpenSCAP</strong></summary>

> **Each month the server is measured against two published baselines, and a check that starts failing raises an alert.**
>
> A hardening playbook checks its own work only as well as its authors thought of things. A baseline written by others asks the questions they did not. The [DevSec Linux and SSH baselines 🡽](https://dev-sec.io/baselines/) (about 130 checks of kernel settings, file permissions, accounts and sshd's configuration) run on every distribution, through cinc-auditor, the free build of Chef InSpec. Where the distribution publishes SCAP Security Guide content for its own release, OpenSCAP also checks the CIS Benchmark's Level 1 Server profile (several hundred rules); today that is Rocky Linux and AlmaLinux.
>
> The first run reports every failing check once: the server's starting point. From then on, an alert names only the checks that newly fail. A scan that cannot run, or that checks nothing at all (content for another system, or waivers that switch every check off), raises an alert too, rather than look like a clean result. Checks this project decided not to meet are waived, each with its reason, in [the waiver list](vars/main.yml#L6 "§doc scan.compliance-waivers"); [Compliance](../../docs/compliance.md) explains every one. A deployment adds its own, with a reason, or takes one of the project's back.
>
> cinc-auditor follows `standalone_tools_update_policy` like the other downloaded tools, and its package is checked against a SHA256 before it is installed. The baselines are always pinned, with their checksums: a new version brings new checks, which deserve a look before every server alerts on them.
>
> **Configurable:** [`devsec_baselines_enabled`, `openscap_enabled`, `openscap_profile`, `devsec_waivers`, `openscap_waived_rules`](defaults/main.yml#L57 "§doc scan.compliance-settings"); the pins in [`updates.yml`](../common/defaults/main/updates.yml#L87 "§doc base.standalone-setting"). **In the code:** [the scans](tasks/compliance.yml#L2 "§doc scan.compliance"), [cinc-auditor](tasks/compliance.yml#L43 "§doc scan.cinc-auditor"), [inputs and waivers](tasks/compliance.yml#L302 "§doc scan.devsec-inputs"), [OpenSCAP](tasks/compliance.yml#L333 "§doc scan.openscap"), [the script](templates/compliance-scan.j2#L4 "§doc scan.compliance-script").

</details>

<details id="kube-bench-kubernetes-cis-benchmark-audit">
<summary><strong>kube-bench Kubernetes audit</strong></summary>

> **On Kubernetes nodes, a monthly audit against the CIS Kubernetes Benchmark; failures are raised as an alert.**
>
> kube-bench checks the kubelet, API server, etcd, controller manager and scheduler settings. It comes from GitHub releases, so its download is verified: under `standalone_tools_update_policy: auto` against the checksums Aqua publishes with each release, under `pinned` against the checksums you committed, the only protection against a malicious release that ships with matching checksums.
>
> **Configurable:** `kube_bench_enabled`, `standalone_tools_update_policy`, `kube_bench_version` and its checksums. **In the code:** [kube-bench](tasks/kubebench.yml#L2 "§doc scan.kube-bench"), [auto or pinned](tasks/kubebench.yml#L43 "§doc scan.kube-bench-updates").

</details>

## On your runtime

The scans look at the host. ClamAV scans `/srv/projects` (Docker's project checkouts) along with home and temporary directories; container images are scanned for vulnerabilities by the [sbom_scan](../sbom_scan/README.md) role, not here. On Kubernetes nodes, kube-bench audits the node's own components.

## Check it yourself

These commands only read, apart from the second, which runs one AIDE check.

1. **Every scan is scheduled:**

   ```bash
   systemctl list-timers 'security-scan-*' --no-pager
   ```

   One timer per enabled scan (`aide`, `logwatch`, `rootkit`, `malware`, `lynis`, `devsec`, `openscap` where the distribution has content for it, and `kube-bench` on Kubernetes nodes), each with its next run.

2. **The integrity check runs and reports:**

   ```bash
   sudo systemctl start security-scan-aide.service; sudo tail -n 2 /var/log/aide/aide-check.log
   ```

   `AIDE check: clean`, or `AIDE alert raised (exit <n>)` with the alert in your inbox (its full report in `/var/lib/host-alert/reports/`). The service ends successfully either way: the alert is the signal, and it comes again each day until you accept the changes or undo them. It ends as failed only when the alert itself could not be raised, which monitoring then reports.

3. **The latest findings, as alerts:**

   ```bash
   sudo grep -E 'subject="(AIDE|SECURITY ALERT)' /var/log/host-alerts.log | tail -n 3
   ```

   One line per AIDE, rootkit or malware alert raised so far, or nothing.

4. **The audit's score:**

   ```bash
   sudo grep -E '^(hardening_index|warning\[\])' /var/log/lynis-report.dat
   ```

   `hardening_index=<0-100>` and one `warning[]=` line per warning, after the first monthly run.

5. **What the compliance scans found last:**

   ```bash
   sudo tail -n 6 /var/log/compliance-scan.log
   ```

   One line per run, such as `devsec: 3 of 130 checks fail; 0 new, 1 pass again`; the reports are in `/var/lib/compliance-scan/reports/`.

## Running it

### After a change you made by hand

A program or setting you changed on purpose is reported by the daily check until it is in the baseline. Accept it with `sudo /usr/local/sbin/aide-post-update.sh --force`, and for a changed system program also `sudo rkhunter --propupd`.

### Turning on maldet

rfxn publishes maldet as an unsigned tarball at a moving URL, and its installer runs as root. With `maldet_enabled: true` the role installs it only if the tarball matches `maldet_tarball_sha256`, keeps maldet's own code self-update off (signature updates stay on: they are data, not code) and warns on every run. Because the URL always serves the newest release, the install **fails on purpose** when rfxn publishes a new one, so you review it before new root code runs. To bump the checksum:

```bash
curl -sLO https://www.rfxn.com/downloads/maldetect-current.tar.gz
tar tzf maldetect-current.tar.gz | head -1        # the version inside
curl -s https://www.rfxn.com/downloads/maldetect-current.tar.gz.md5 ; md5sum maldetect-current.tar.gz
sha256sum maldetect-current.tar.gz                # → maldet_tarball_sha256
```

Compare the MD5 with rfxn's published one before trusting the SHA-256.

### A compliance check that fails

Read the check in the report (`sudo less /var/lib/compliance-scan/reports/<scan>-<date>.txt`, or the OpenSCAP HTML report copied off the server), and its entry in [Compliance](../../docs/compliance.md) if it has one. Then either fix the setting, or, if not meeting it is a decision, waive it with the reason, in `settings.yml`:

```yaml
devsec_waivers:
  sshd-48: "Admins log in through a jump host that checks this"
openscap_waived_rules:
  accounts_tmout: "A shorter idle timeout is set in /etc/profile.d by our own role"
```

To run a scan now rather than wait for the month: `sudo systemctl start security-scan-devsec.service` (or `-openscap`, `-lynis`).

### Removing maldet

`maldet_enabled: false` stops using maldet but does not uninstall it. Review its quarantine (`maldet --report list`), then run `sudo /usr/local/maldetect/uninstall.sh`, which removes its service, files, cron jobs and signatures.

### Bumping kube-bench

With `standalone_tools_update_policy: pinned`, read the [release notes 🡽](https://github.com/aquasecurity/kube-bench/releases), then copy both checksums:

```bash
V=0.16.0
curl -sL "https://github.com/aquasecurity/kube-bench/releases/download/v$V/kube-bench_${V}_checksums.txt" | grep -E 'linux_(amd64|arm64)\.tar\.gz'
```

Set `kube_bench_version`, `kube_bench_sha256_amd64` and `kube_bench_sha256_arm64` and run the playbook with `--tags security_scanning`.

## Where it lives in the code

- **Settings you change:** [the switches](defaults/main.yml#L9 "§doc scan.settings"), [the schedule](defaults/main.yml#L45 "§doc scan.schedule") and [the compliance scans](defaults/main.yml#L57 "§doc scan.compliance-settings") (`defaults/main.yml`).
- **Scheduling:** [the timers](tasks/timer.yml#L2 "§doc scan.timers") · [the time limit](tasks/timer.yml#L26 "§doc scan.timeout") · [its alert](templates/scan-timeout-alert.j2#L3 "§doc scan.timeout-alert")
- **Integrity:** [AIDE](tasks/aide.yml#L2 "§doc scan.aide") · [one check](tasks/aide.yml#L20 "§doc scan.aide-one-check") · [root-only at boot](tasks/aide.yml#L48 "§doc scan.aide-tmpfiles") · [container storage left out](tasks/aide.yml#L80 "§doc scan.aide-skip") · [logs and queues left out](tasks/aide.yml#L115 "§doc scan.aide-skip-data") · [one worker thread](tasks/aide.yml#L151 "§doc scan.aide-workers") · [baseline](tasks/aide-baseline.yml#L39 "§doc scan.aide-baseline") · [daily check](templates/aide-check.sh.j2#L3 "§doc scan.aide-check") · [refresh](templates/aide-post-update.sh.j2#L3 "§doc scan.aide-update") · [only when packages changed](../base/tasks/package_set.yml#L2 "§doc base.package-set")
- **Rootkits and malware:** [rkhunter](tasks/rkhunter.yml#L2 "§doc scan.rkhunter") · [its baseline](tasks/rkhunter.yml#L67 "§doc scan.rkhunter-baseline") · [its refresh](templates/rkhunter-post-update.sh.j2#L3 "§doc scan.rkhunter-update") · [chkrootkit](tasks/chkrootkit.yml#L2 "§doc scan.chkrootkit") · [ClamAV](tasks/clamav.yml#L2 "§doc scan.clamav") · [one updater](tasks/clamav.yml#L83 "§doc scan.freshclam-one") · [maldet](tasks/maldet.yml#L2 "§doc scan.maldet"), [its checksum](tasks/maldet.yml#L68 "§doc scan.maldet-checksum") · [the weekly scan](templates/security-scan.sh.j2#L3 "§doc scan.weekly")
- **Compliance:** [the scans](tasks/compliance.yml#L2 "§doc scan.compliance") · [cinc-auditor](tasks/compliance.yml#L43 "§doc scan.cinc-auditor") · [inputs and waivers](tasks/compliance.yml#L302 "§doc scan.devsec-inputs"), [the project's](vars/main.yml#L6 "§doc scan.compliance-waivers") · [OpenSCAP](tasks/compliance.yml#L333 "§doc scan.openscap") · [the script](templates/compliance-scan.j2#L4 "§doc scan.compliance-script")
- **Audits and digest:** [Lynis](tasks/lynis.yml#L2 "§doc scan.lynis") · [kube-bench](tasks/kubebench.yml#L2 "§doc scan.kube-bench"), [its updates](tasks/kubebench.yml#L43 "§doc scan.kube-bench-updates") · [Logwatch](tasks/logwatch.yml#L2 "§doc scan.logwatch")

## Trade-offs

- **A baseline refresh accepts everything** that changed since the last daily check along with the update, which is why the check is daily and the refresh is logged.
- **AIDE does not watch container storage**, so it does not notice a change to a project's images or volumes; a project account can make such changes anyway. To watch them too, set `aide_skip_container_storage: false`, and expect an alert after every image update until the next package update refreshes the baseline.
- **AIDE does not read logs, queues or runtime directories** (the audit logs, sudo's recordings, rotated logs, saved alert reports, the mail queue, `/run/user`): it would report them changed every day. It still notices when their directories' owner or permissions change; edits to a log are what the remote syslog copy is for. To scan them too, set `aide_skip_changing_data: false`, and expect thousands of changes in every report.
- **Signature scanners miss what they do not know**; integrity checks and the [ids](../ids/README.md) role cover some of that.
- **A failing check alerts once.** A check that keeps failing is in every month's report but not in a new alert, so the first alert needs acting on: fix it or waive it.
- **OpenSCAP runs only where the distribution has content for its own release** (Rocky Linux and AlmaLinux today; [why](../../docs/compliance.md#openscap)). Debian, Ubuntu and openSUSE have the DevSec baselines and Lynis.
- **Full scans take time and I/O**: they run at low priority, at night.
- **AIDE hashes in one thread**, even on Rocky and AlmaLinux, whose own configuration asks for four: AIDE's threads share memory that must not be shared, and a check can then crash or never finish ([why](tasks/aide.yml#L151 "§doc scan.aide-workers")). A check takes about a fifth longer on a 2-CPU host. There is nothing to switch back until a fixed AIDE ships.
- **maldet's supply chain** cannot be verified beyond a checksum you pin yourself.

## Going further

- [AIDE 🡽](https://aide.github.io/) · [rkhunter 🡽](https://rkhunter.sourceforge.net/) · [ClamAV 🡽](https://www.clamav.net/) · [Lynis 🡽](https://cisofy.com/lynis/) · [DevSec baselines 🡽](https://dev-sec.io/baselines/) · [cinc-auditor 🡽](https://cinc.sh/start/auditor/) · [OpenSCAP 🡽](https://www.open-scap.org/) · [ComplianceAsCode 🡽](https://github.com/ComplianceAsCode/content) · [kube-bench 🡽](https://github.com/aquasecurity/kube-bench) · [Logwatch 🡽](https://sourceforge.net/projects/logwatch/)
- [CIS Benchmarks 🡽](https://www.cisecurity.org/cis-benchmarks): the hardening guides the audits follow.
- [Compliance](../../docs/compliance.md): what each scan measures, and every check this project leaves out, with why.
