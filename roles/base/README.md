# Role: base

Establishes a secure OS baseline before any other role runs. All security
guarantees of subsequent roles (ssh, firewall, ids) depend on the foundation
set here.

## What it does

### 1. Hostname and timezone

Sets the system hostname to `server_hostname` and adds a `/etc/hosts` entry
so that commands like `sudo` and `mail` can resolve the hostname without
relying on DNS. Sets the timezone to `server_timezone` (default: UTC).

**Why UTC?** Daylight saving transitions cause 1-hour log gaps twice a year.
When correlating logs from multiple servers during an incident, mixed timezones
make event-sequence reconstruction difficult. UTC eliminates this problem.

### 2. Package management

**Removes** legacy network tools that have no place on a server:

| Package | Threat |
|---------|--------|
| `telnet` | Credentials transmitted in plaintext — trivially intercepted |
| `rsh-client` (Debian) / `rsh` (RHEL) | Trust-based authentication with no encryption |
| `ftp` | Credentials and data transmitted in plaintext |
| `nis` / `ypbind` | Network Information Service: no encryption, no authentication integrity |

**Installs** essential tools that every admin needs: `curl`, `wget`, `vim`,
`net-tools`, `lsof`, `jq`, `rsync`, `bash-completion`, and the PAM password
quality library.

### 3. Kernel hardening (sysctl)

Deploys `/etc/sysctl.d/99-hardening.conf` with settings targeting five areas:

**ICMP hardening** — Prevents Smurf amplification attacks (broadcast ping)
and suppresses log spam from bogus ICMP errors.

**IP routing** — Disables acceptance of ICMP redirects (MITM prevention),
source-routed packets (topology bypassing), and enables strict reverse-path
filtering (anti-spoofing). Logs "martian" packets as evidence of spoofing.

**TCP hardening** — Enables SYN cookies (SYN flood DoS mitigation) and
RFC 1337 protection (TIME_WAIT assassination prevention).

**Kernel memory** — Full ASLR (`randomize_va_space = 2`), restricted kernel
pointer access (`kptr_restrict`), restricted dmesg access, restricted
ptrace scope, and disabled SysRq.

**BPF hardening** — Disables unprivileged BPF access (source of multiple
kernel CVEs) and enables JIT hardening against JIT-spraying attacks.

Controlled by `sysctl_hardening: true` in `group_vars/all/advanced.yml` .

### 4. Core dump restriction

Disables core dumps from three angles:

- **`fs.suid_dumpable = 0`** (sysctl) — SUID processes cannot dump
- **`/etc/security/limits.d/no-core-dumps.conf`** — PAM sessions cannot dump
- **`/etc/profile.d/no-core-dumps.sh`** — Interactive shells cannot dump
- **`/etc/systemd/system.conf.d/no-core-dumps.conf`** — systemd daemons cannot dump

**Why?** Core dumps of processes that handle secrets (SSH agents, database
connections, application servers) may write passwords, private keys, or session
tokens to world-readable files on disk.

### 5. Disable unused services

Stops and disables services that provide no legitimate server function:
`avahi-daemon` (mDNS leaks hostnames), `cups` (printing), `rpcbind`
(required only for NFS/NIS), and the NFS server itself.

Services absent from the system are skipped silently — no failure on minimal
cloud images that never had these installed.

### 6. Mount hardening

Remounts `/dev/shm` with `noexec,nosuid,nodev`:

- **noexec** — Prevents binaries stored in shared memory from being executed
  directly. Eliminates shared memory as a malware staging area.
- **nosuid** — SUID bits on `/dev/shm` files are ignored.
- **nodev** — Device files in `/dev/shm` are ignored.

**Note on `/tmp`:** Hardening `/tmp` with noexec requires either a dedicated
partition (configured at OS installation) or a systemd tmpfs mount. The
recommended approach is to use a dedicated partition for `/tmp` at provisioning
time. This role does not modify `/tmp` mount options to avoid breaking systems
where `/tmp` is on the root filesystem.

### 7. PAM password quality

Configures `/etc/security/pwquality.conf` with NIST SP 800-63B / CIS Level 1
aligned settings:

- Minimum 12 characters
- At least one digit, uppercase, lowercase, and special character
- Rejects passwords similar to the username
- Dictionary check against common words
- Rejects passwords too similar to the previous password (`difok = 8`)

This applies to local password changes (sudo prompts, `passwd` command) and
does NOT affect SSH key or TOTP authentication.

### 8. Login banners

Deploys three banner files with an "authorised access only" legal warning:

| File | When displayed |
|------|---------------|
| `/etc/motd` | After successful SSH or console login (via PAM) |
| `/etc/issue` | Before local console login prompt |
| `/etc/issue.net` | Before SSH login prompt (requires `Banner /etc/issue.net` in sshd_config — set by the `ssh` role) |

Also removes cloud-init dynamic motd scripts on Ubuntu that would otherwise
overwrite or append to the banner.

### 9. Automatic security updates

| Distribution | Mechanism |
|---|---|
| Debian / Ubuntu | `unattended-upgrades` — applies `*-security` origins daily |
| RHEL / Rocky / AlmaLinux | `dnf-automatic-install.timer` — applies security advisories daily |
| openSUSE Leap | Custom systemd timer running `zypper patch --category security` |

All mechanisms apply security patches only. Feature updates require a
deliberate operator decision. Email notifications are sent through the
[mail_relay](../mail_relay/README.md) role (Postfix) when patches are applied.

Controlled by `unattended_upgrades_reboot` and `unattended_upgrades_email`
in `group_vars/all/advanced.yml` .

**Locally changed configuration files are kept (Debian/Ubuntu).** The
playbook edits several files that packages ship as dpkg "conffiles" (for
example syslog-ng's `/etc/logrotate.d/syslog-ng`, fail2ban's and Suricata's
logrotate files). When a security update brings a new
default version of such a file, dpkg would normally ask which one to keep;
unattended-upgrades cannot answer and instead **skips that package** ("has
conffile prompt and needs to be upgraded manually"), leaving its security
fix uninstalled. `50unattended-upgrades` therefore passes
`--force-confdef --force-confold` to dpkg: the local version is kept and the
new default is saved next to it as `*.dpkg-dist` for review. The next
playbook run re-applies the managed files anyway.

These mechanisms only see **distro** packages. Software from vendor
repositories is handled by the next section.

### 10. Vendor package updates

**The gap.** Docker, Tailscale, CrowdSec, Falco, cloudflared and the Wazuh
agent come from their vendors' own repositories (download.docker.com,
pkgs.tailscale.com, and so on; on openSUSE, Docker and Trivy are distro
packages instead and follow the distro updater). None of the distro updaters above touch them:
unattended-upgrades only allows the distro's `-security` origins,
dnf-automatic only applies packages that carry a security advisory (vendor
repositories publish none), and `zypper patch` only applies distro patches.
The roles install with `state: present`, so re-running the playbook does not
upgrade them either. Without this section, each of those daemons (most run
as root, most face the network) would stay at its provisioning-day version
forever while CVEs pile up.

**The mechanism.** This role deploys:

| Piece | Purpose |
|---|---|
| `/etc/vendor-packages.d/<role>.list` | One file per enabled vendor role, written by that role, one package name per line. Only listed packages are ever touched |
| `/etc/vendor-packages.d/pinned-always/` | Lists that are never upgraded automatically (the Wazuh agent; Trivy when `standalone_tools_update_policy: pinned`) |
| `/etc/vendor-packages.d/auto/` | Lists upgraded daily whatever `vendor_packages_update_policy` says (Trivy when `standalone_tools_update_policy: auto`) |
| `/usr/local/sbin/vendor-package-update.sh` | The worker, with three modes (`update`, `check`, `report`) |
| `vendor-package-update.timer` | Daily `update` run (`vendor_packages_update_schedule`, plus up to 1 h random delay). Enabled when `vendor_packages_update_policy` or `standalone_tools_update_policy` is `auto` |
| `vendor-package-check.timer` | Weekly `check` run (`vendor_packages_check_schedule`). Always enabled; silent unless something is out of date |
| `/var/log/vendor-package-update.log` | Full package-manager output, rotated by `/etc/logrotate.d/vendor-package-update` |

Each vendor role installs its packages through the shared task file
`tasks/vendor_package.yml` , so the version and hold logic lives in one place.
The script reads only root-owned list files and rejects any line that is not a
plain package name, so a damaged file cannot smuggle an option into the
package manager. With no list files at all (no vendor role enabled) every mode
is a no-op.

**Two policies,** chosen with `vendor_packages_update_policy` in
`group_vars/all/advanced.yml` :

| | `auto` (default) | `pinned` |
|---|---|---|
| What gets installed | The latest release | Exactly the version in `vendor_package_versions` |
| Later upgrades | Daily, automatic, listed packages only | Never by themselves; packages are held (`apt-mark hold` / `dnf versionlock` / `zypper addlock`) |
| New hosts | Get the newest release | Get the same version as existing hosts |
| Email | After each upgrade, listing `package: old → new`; on any failure | Weekly, when newer versions exist |
| Protects against | Known CVEs in old versions (the patch window closes within a day) | A malicious or broken release reaching your fleet before you have reviewed it |
| Risk | A bad release arrives automatically | Security fixes arrive only when you bump the pin |

`auto` is the default because, for most operators, unpatched known
vulnerabilities are the larger and more common risk. Auto-upgrading Docker is
safe for running workloads because the docker role's `daemon.json` sets
`"live-restore": true` : containers keep running while `dockerd` restarts. The
upgrade uses `apt-get install --only-upgrade --no-remove` (Debian/Ubuntu),
`dnf upgrade` (RHEL) or `zypper update` (openSUSE) with only the listed
package names, keeps existing configuration files, and never removes a
package to satisfy dependencies. Choose `pinned` if you run a change-window
process and someone reliably reads the weekly email.

**The Wazuh agent is always pinned** to `wazuh_agent_version`, whatever the
policy. Wazuh supports agents at the same version as the manager or older,
never newer, so an agent that upgraded itself ahead of the manager could stop
reporting and silently blind your SIEM. Upgrades therefore go manager-first:

1. Upgrade the Wazuh manager.
2. Set `wazuh_agent_version` in `group_vars/all/advanced.yml` to the manager's version.
3. Run `ansible-playbook playbook.yml --tags wazuh_agent --ask-vault-pass` .

The weekly check still lists the agent when a newer one exists, as a reminder
to do exactly that.

**Reading the alerts.** Every email subject starts with
`alert_email_subject_prefix` and goes to `unattended_upgrades_email` (the
`alert_level: all` admins; when nobody has that level, mail goes to `root`,
which the mail relay redirects to the security recipients):

- *Vendor packages upgraded on &lt;host&gt;* — informational. Lists each
  upgrade as `package: old → new`. If a service misbehaves afterwards, this
  tells you exactly what changed and when.
- *Vendor package updates available on &lt;host&gt;* — action needed under
  `pinned` (or for the Wazuh agent). Read the vendor's release notes, then
  bump the pin.
- *Vendor package update FAILED on &lt;host&gt;* — the run stopped (for
  example a vendor repository was unreachable or its signing key expired).
  The email quotes the last lines of package-manager output; your vendor
  packages may be out of date until it is fixed. Repository errors are
  deliberately treated as failures (`apt-get update --error-on=any`), because
  a silently dead repository would mean no more updates, ever.

Each event is also written to syslog with tag `vendor-package-update`, so the
[webhook](../webhook/README.md) role and remote syslog see it even if email
is down.

**Pinning a fleet (switching auto → pinned):**

1. On a host that already runs the packages, print the installed versions as YAML:
   `sudo /usr/local/sbin/vendor-package-update.sh report`
2. Paste the output into `group_vars/all/advanced.yml` and set
   `vendor_packages_update_policy: pinned` .
3. Run the playbook. Each vendor role installs the exact version and holds it;
   the daily upgrade timer is disabled.

If a pinned package has no entry, the play stops and names it. To see what a
repository offers: `apt-cache policy <pkg>` (Debian/Ubuntu),
`dnf list --showduplicates <pkg>` (RHEL) or `zypper search -s <pkg>`
(openSUSE). Versions are the vendor's own number (`29.8.1`), without the
epoch or distro suffix that apt shows (`5:29.8.1-1~debian.13~trixie`), and
must be quoted so YAML does not turn `1.10` into `1.1`.

**Bumping a pin:**

1. Change the version in `vendor_package_versions` (or `wazuh_agent_version`).
2. Run the playbook, or just the role: `ansible-playbook playbook.yml --tags docker --ask-vault-pass` .
3. The role releases the old hold, installs the new version, and holds it again.

Downgrades are refused: if a host already has a newer version than the pin,
the play stops instead of silently rolling back a security daemon (which
could reintroduce fixed CVEs). Usually the pin is just stale and should be
raised; to roll back deliberately, downgrade by hand and re-run.

**Switching pinned → auto:** set `vendor_packages_update_policy: auto` and run
the playbook. The holds are released (a held package would otherwise be
skipped by every daily run, and the daily run warns in syslog if it finds one)
and the daily timer is enabled again.

**Run it by hand:**

```bash
sudo /usr/local/sbin/vendor-package-update.sh update   # upgrade now (auto policy)
sudo /usr/local/sbin/vendor-package-update.sh check    # report newer pinned versions now
sudo /usr/local/sbin/vendor-package-update.sh report   # print installed versions as YAML
systemctl list-timers 'vendor-package-*'                # next scheduled runs
journalctl -u vendor-package-update.service             # past runs
```

**Adding a package source later.** The list files are a plain drop-in
directory: a future role only has to write `/etc/vendor-packages.d/<role>.list` ,
most simply by importing `tasks/vendor_package.yml` like the existing roles do.

**A package with its own policy (Trivy).** The sbom_scan role installs Trivy
through the same `tasks/vendor_package.yml` , but under
`standalone_tools_update_policy` instead of `vendor_packages_update_policy`
(see the [sbom_scan README](../sbom_scan/README.md#trivy-updates-auto-or-pinned)).
It passes the optional parameters `base_vendor_policy` (the policy to
follow), `base_vendor_versions` (its pins), and `base_vendor_policy_var` /
`base_vendor_versions_var` (variable names for error messages). Such a list is
written to `auto/` or `pinned-always/` rather than the top-level directory, so
the daily and weekly jobs honour that policy; switching modes moves the file.
Callers that do not pass `base_vendor_policy` behave exactly as before.

### 11. Standalone tools from GitHub releases

kube-bench, Proton Mail Bridge and cloudflared on openSUSE have no package
repository; they are downloaded from the vendors' GitHub releases. The shared
task file `tasks/github_release.yml` decides which version each of those roles
installs under `standalone_tools_update_policy` (`group_vars/all/advanced.yml`):

- `auto` (default): asks the GitHub API for the newest release on each
  playbook run. If GitHub cannot be reached, the installed version is kept
  (or, on a fresh host, the pinned version is installed and verified against
  its pinned checksum), with a ⚠️ warning instead of a failure.
- `pinned`: always the pinned version; a newer release only prints a ⚠️
  notice. A version newer than the pin is never downgraded automatically.

It only picks the version. Each role then verifies the download with what that
vendor publishes (a checksums file, checksums in the release notes, or a
detached GPG signature) or with the pinned SHA256, and installs nothing if the
check fails. See the security_scanning, mail_relay and cloudflared READMEs.

## Variables

All variables are set under `group_vars/all/` (`quickstart.yml`, `features.yml` or `advanced.yml`):

| Variable | Default | Description |
|----------|---------|-------------|
| `server_hostname` | `server.example.com` | FQDN to set on the system |
| `server_timezone` | `UTC` | tz database timezone name |
| `base_timezone_enforcement_enabled` | `true` | Whether Ansible sets/enforces `server_timezone`. Disable only if another tool (cloud-init, golden image) already owns this setting |
| `sysctl_hardening` | `true` | Enable/disable kernel sysctl hardening |
| `base_remove_insecure_packages` | `true` | Whether to remove legacy cleartext-credential packages (telnet, ftp, rsh, NIS). Disable only for a specific, understood legacy dependency |
| `base_disable_unused_services` | `true` | Master switch for stopping/disabling the services listed in `base_disable_services`. Disable only if this host genuinely needs one of them |
| `pam_password_quality_enabled` | `true` | Whether to enforce the local password quality policy via `pwquality.conf`. Disable only if password quality is already enforced elsewhere |
| `unattended_upgrades_enabled` | `true` | Whether to configure and run automatic security updates. Disable only if another patch management process handles this host |
| `unattended_upgrades_email` | `{{ alert_email }}` | Where to send update notifications |
| `unattended_upgrades_reboot` | `false` | Auto-reboot after kernel updates |
| `unattended_upgrades_reboot_time` | `04:00` | Time to reboot if enabled |
| `vendor_packages_update_policy` | `auto` | `auto` upgrades vendor-repository packages daily and emails what changed; `pinned` installs the exact versions in `vendor_package_versions`, holds them, and emails weekly when newer versions exist. See [Vendor package updates](#10-vendor-package-updates) |
| `vendor_package_versions` | `{}` | Package name → quoted upstream version, used only by `pinned`. Fill it from `vendor-package-update.sh report` |
| `vendor_packages_update_schedule` | `*-*-* 04:30:00` | systemd `OnCalendar` for the daily upgrade (plus up to 1 h random delay) |
| `vendor_packages_check_schedule` | `Mon *-*-* 07:30:00` | systemd `OnCalendar` for the weekly "updates available" check |
| `standalone_tools_update_policy` | `auto` | Update policy for Trivy, kube-bench, Proton Mail Bridge and cloudflared (openSUSE), independent of `vendor_packages_update_policy` . See [Standalone tools from GitHub releases](#11-standalone-tools-from-github-releases) and the roles' READMEs |
| `wazuh_agent_version` | `4.9.2` | Exact Wazuh agent version, always pinned; must equal the Wazuh manager version (defined for the wazuh_agent role, enforced through this mechanism) |

## Supported distributions

| Distribution | Package manager | Auto-update mechanism |
|---|---|---|
| Debian 13 | apt | unattended-upgrades |
| Ubuntu 26.04 LTS | apt | unattended-upgrades |
| Rocky Linux 10 / AlmaLinux 10 | dnf | dnf-automatic |
| openSUSE Leap 16.0 | zypper | Custom systemd timer |

## Security measures in detail

The measures are applied in the order listed. Expand each to read what it does and what threat it mitigates.

<details id="utc-timezone-enforcement">
<summary><strong>UTC timezone enforcement</strong></summary>

> **Keeps all log timestamps in UTC so events correlate correctly across hosts and DST transitions never create log gaps.**
>
> Daylight saving time transitions create a 1-hour window where log timestamps repeat (fall-back) or skip (spring-forward). If you are correlating logs from multiple servers during a security incident and they use different timezones, events appear out of order or missing. Keeping all servers in UTC eliminates these gaps and makes cross-host forensic timelines unambiguous.
>
> Configurable via `base_timezone_enforcement_enabled` (default `true`).

</details>

<details id="insecure-protocol-removal">
<summary><strong>Insecure protocol removal</strong></summary>

> **Removes telnet, FTP, rsh, and NIS packages that transmit credentials in cleartext.**
>
> Legacy protocols like telnet, FTP, and rsh were designed before encryption was standard — they send your username, password, and all data in plaintext that anyone on the same network can read with a packet sniffer. There is no situation on a modern server where these should be installed. Removing the packages prevents them from being accidentally started or exploited via a vulnerability in a daemon you didn't know was there.
>
> Configurable via `base_remove_insecure_packages` (default `true`).

</details>

<details id="aslr--full-address-space-randomization">
<summary><strong>ASLR — full address space randomization</strong></summary>

> **Randomizes memory layout on every boot so exploits cannot rely on knowing where code lives.**
>
> Every running program uses memory addresses to find its own code and data. Without ASLR, these addresses are the same every time the program starts — an attacker who discovers a memory corruption bug can hard-code the target address into an exploit. With full ASLR (`kernel.randomize_va_space=2`), the heap, stack, and shared libraries land at random locations on each boot. This turns a reliable one-shot exploit into a probabilistic guess, and most exploit frameworks require reliability to be practical.
>
> [Read more 🡽](https://docs.kernel.org/admin-guide/sysctl/kernel.html)

</details>

<details id="kernel-pointer-hiding">
<summary><strong>Kernel pointer hiding</strong></summary>

> **Prevents unprivileged users from reading kernel memory addresses, removing a prerequisite step in privilege-escalation exploits.**
>
> The kernel's symbol table (`/proc/kallsyms`) maps every function and data structure to its virtual memory address. Kernel exploits often need to know these addresses to overwrite function pointers or ROP-chain (return-oriented programming) their way to root. This playbook sets `kernel.kptr_restrict=2`, which hides these addresses from all non-root users. Combined with ASLR, an attacker must both guess the base address *and* find the offset — making blind kernel exploits impractical.
>
> [Read more 🡽](https://docs.kernel.org/admin-guide/sysctl/kernel.html)

</details>

<details id="dmesg-restriction">
<summary><strong>dmesg restriction</strong></summary>

> **Hides boot messages from non-root users to prevent hardware and kernel fingerprinting.**
>
> `dmesg` output contains kernel version details, hardware addresses, driver information, and occasionally pointer values. Attackers use this to fingerprint the exact kernel build and select matching exploits. Setting `kernel.dmesg_restrict=1` makes `dmesg` readable only by root. This is a low-cost information-reduction measure that raises the bar for targeted exploitation.
>
> [Read more 🡽](https://docs.kernel.org/admin-guide/sysctl/kernel.html)

</details>

<details id="unprivileged-ebpf-disabled">
<summary><strong>Unprivileged eBPF disabled</strong></summary>

> **Prevents non-root users from loading BPF programs, blocking a recurring source of privilege-escalation CVEs.**
>
> eBPF is a powerful in-kernel virtual machine used for tracing, networking, and security. That power is also an attack surface — numerous CVEs have used BPF programs to escape sandboxes or escalate privileges. Setting `kernel.unprivileged_bpf_disabled=1` means only root can load BPF programs. Note that Falco (if enabled) still works because it runs as root and uses the `modern_ebpf` probe.
>
> [Read more 🡽](https://docs.kernel.org/admin-guide/sysctl/kernel.html)

</details>

<details id="bpf-jit-hardening">
<summary><strong>BPF JIT hardening</strong></summary>

> **Randomizes in-kernel JIT-compiled BPF code to block JIT-spraying attacks.**
>
> The kernel's BPF JIT compiler translates BPF programs into native machine code at known kernel addresses. JIT-spraying attacks exploit this predictability by crafting BPF programs whose compiled machine code, when misinterpreted, contains useful attack gadgets at guessable locations. Setting `net.core.bpf_jit_harden=2` enables constant blinding and address randomization in the JIT output, destroying the attacker's ability to predict gadget locations.
>
> [Read more 🡽](https://docs.kernel.org/admin-guide/sysctl/net.html)

</details>

<details id="core-dumps-disabled-three-layers">
<summary><strong>Core dumps disabled (three layers)</strong></summary>

> **Prevents any process from writing a memory snapshot to disk, protecting credentials and keys that live in RAM.**
>
> When a program crashes, the OS can write its entire memory contents to disk as a "core dump" for debugging. That memory may contain database passwords, private keys, session tokens, or any other secret the process was holding. This playbook disables core dumps at three independent levels: via sysctl (`fs.suid_dumpable=0`), via PAM limits (`/etc/security/limits.d/`), and via systemd's `DefaultLimitCORE=0`. Disabling at only one layer leaves the others as a bypass path.
>
> [Read more 🡽](https://docs.kernel.org/admin-guide/sysctl/fs.html)

</details>

<details id="protected-hard-links-and-symlinks">
<summary><strong>Protected hard links and symlinks</strong></summary>

> **Prevents race-condition attacks where a file is swapped with a symlink between a security check and its use.**
>
> TOCTOU (time-of-check/time-of-use) attacks exploit the gap between when a program checks a file's safety and when it actually opens it. In that gap, an attacker in the same directory can swap the file for a symlink pointing somewhere sensitive. `fs.protected_hardlinks=1` and `fs.protected_symlinks=1` add kernel-level checks that make most symlink-swap attacks in world-writable directories like `/tmp` impossible without elevated privileges.
>
> [Read more 🡽](https://docs.kernel.org/admin-guide/sysctl/fs.html)

</details>

<details id="performance-counter-restriction">
<summary><strong>Performance counter restriction</strong></summary>

> **Blocks unprivileged access to CPU timing data that enables Spectre-family side-channel attacks.**
>
> CPU performance counters measure cache hits, branch predictions, and instruction timing with nanosecond precision. This timing data is the raw material for Spectre-class speculative-execution attacks, which can read arbitrary kernel memory from unprivileged user space by measuring how long memory accesses take. Setting `kernel.perf_event_paranoid=2` restricts hardware counter access to root, significantly raising the practical bar for timing-based side-channel attacks.
>
> [Read more 🡽](https://docs.kernel.org/admin-guide/sysctl/kernel.html)

</details>

<details id="ptrace-scope-restriction">
<summary><strong>ptrace scope restriction</strong></summary>

> **Stops processes from attaching debuggers to unrelated processes, a common credential-theft technique.**
>
> `ptrace()` is the system call that debuggers use to inspect and control another process's memory and execution. Without restrictions, any process running as the same user can ptrace any other — meaning a malicious process can read the memory of your SSH agent, GPG agent, or browser and steal their keys and sessions. Setting `kernel.yama.ptrace_scope=1` limits ptrace to parent-child relationships only, eliminating this lateral credential theft within a user session.
>
> [Read more 🡽](https://docs.kernel.org/admin-guide/LSM/Yama.html)

</details>

<details id="sysrq-key-disabled">
<summary><strong>SysRq key disabled</strong></summary>

> **Prevents the magic SysRq key from being used to instantly reboot or force-flush the system.**
>
> Linux's SysRq facility allows sending low-level commands directly to the kernel via `/proc/sysrq-trigger` — including immediate reboot, sync, and OOM-kill. Any process that can write to that file (or any user at a physical keyboard) can abuse it to crash the server, wipe RAM state before forensics, or force a reboot that clears IDS rules. Setting `kernel.sysrq=0` disables it entirely on a headless server where no legitimate use exists.
>
> [Read more 🡽](https://docs.kernel.org/admin-guide/sysrq.html)

</details>

<details id="ip-spoofing-prevention-reverse-path-filtering">
<summary><strong>IP spoofing prevention (reverse-path filtering)</strong></summary>

> **Drops packets that arrive on the wrong network interface, blocking source-address spoofing.**
>
> IP spoofing means sending packets with a forged source address — the recipient's response goes to the real owner of that address, not the attacker. It's used in DDoS amplification attacks and to bypass IP-based access controls. `net.ipv4.conf.all.rp_filter=1` tells the kernel to drop any packet whose source address is not reachable via the interface it arrived on. Legitimate traffic always passes this check; spoofed traffic almost never does.
>
> [Read more 🡽](https://docs.kernel.org/admin-guide/sysctl/net.html)

</details>

<details id="syn-flood-protection">
<summary><strong>SYN flood protection</strong></summary>

> **Answers TCP handshakes without using backlog queue entries, preventing connection-table exhaustion.**
>
> A SYN flood attack sends millions of half-open TCP connection requests to fill the server's backlog queue, preventing legitimate clients from connecting. SYN cookies (`net.ipv4.tcp_syncookies=1`) encode the connection state in the SYN-ACK reply itself so no backlog entry is needed until the client completes the handshake. A real client completing the handshake is able to connect; a spoofed SYN flood never completes and never consumes resources.
>
> [Read more 🡽](https://docs.kernel.org/admin-guide/sysctl/net.html)

</details>

<details id="icmp-redirect-rejection">
<summary><strong>ICMP redirect rejection</strong></summary>

> **Ignores network routing hints that could silently reroute your traffic through attacker-controlled hosts.**
>
> ICMP redirect messages tell a host "there's a better route — use this gateway instead." Attackers on the same network segment can forge these messages to silently redirect all your traffic through a machine they control, enabling man-in-the-middle attacks even for TLS traffic (by intercepting the handshake). Disabling `accept_redirects` and `secure_redirects` on all interfaces means no ICMP message can alter this server's routing table.
>
> [Read more 🡽](https://docs.kernel.org/admin-guide/sysctl/net.html)

</details>

<details id="source-route-rejection">
<summary><strong>Source route rejection</strong></summary>

> **Drops packets where the sender specifies the exact network path, a classic packet-steering attack.**
>
> IP source routing allows the sender of a packet to specify every router it should pass through, overriding normal routing decisions. This can be used to bypass firewall rules and security zones by routing traffic through trusted networks that forward it to otherwise-blocked destinations. No legitimate modern application uses IP source routing; disabling `accept_source_route` on all interfaces has no operational cost and eliminates this bypass technique.
>
> [Read more 🡽](https://docs.kernel.org/admin-guide/sysctl/net.html)

</details>

<details id="martian-packet-logging">
<summary><strong>Martian packet logging</strong></summary>

> **Logs packets with impossible source addresses to surface IP spoofing attempts in audit trails.**
>
> "Martian" packets have source addresses that cannot legitimately exist on the network — private addresses arriving from the public internet, broadcast addresses as source IPs, loopback addresses from external interfaces. They indicate either misconfigured equipment or active IP spoofing. `log_martians=1` records these in the kernel log, where they appear in UFW logs and can be picked up by CrowdSec and syslog forwarding.
>
> [Read more 🡽](https://docs.kernel.org/admin-guide/sysctl/net.html)

</details>

<details id="smurf-amplification-prevention">
<summary><strong>Smurf amplification prevention</strong></summary>

> **Stops this host from participating in ICMP broadcast amplification DDoS attacks.**
>
> A Smurf attack sends ICMP echo requests (pings) to a broadcast address with a spoofed source IP equal to the target's IP. Every host on the network replies to the target simultaneously, amplifying the traffic flood. Setting `icmp_echo_ignore_broadcasts=1` means this host never replies to broadcast pings, preventing it from being used as an amplifier against others.
>
> [Read more 🡽](https://docs.kernel.org/admin-guide/sysctl/net.html)

</details>

<details id="unused-service-disabling">
<summary><strong>Unused service disabling</strong></summary>

> **Stops and disables daemons not required for this server's role to reduce the attack surface.**
>
> Every running service is a potential attack surface — an unpatched vulnerability in a daemon you don't need is just as dangerous as one you do. The `base` role stops and disables services like Bluetooth, CUPS (printing), and avahi (mDNS discovery) that have no place on a headless server. Fewer running processes means fewer things that can be exploited.
>
> Configurable via `base_disable_unused_services` (default `true`); the list of affected services is `base_disable_services`.

</details>

<details id="pam-password-quality-enforcement">
<summary><strong>PAM password quality enforcement</strong></summary>

> **Requires strong passwords for any local authentication, preventing weak passwords on service or backup accounts.**
>
> While SSH password authentication is disabled, local passwords still matter — for sudo prompts, console access, and service accounts. The `pam_pwquality` module enforces a minimum of 12 characters with mixed case, digits, and symbols; rejects passwords containing the username; checks against a dictionary of common words; and requires 8 different characters from any previous password. This prevents trivially-guessable passwords on accounts that have local shell access.
>
> Configurable via `pam_password_quality_enabled` (default `true`).
>
> [Read more 🡽](https://github.com/libpwquality/libpwquality)

</details>

<details id="automatic-os-security-updates">
<summary><strong>Automatic OS security updates</strong></summary>

> **Applies security patches daily without manual intervention to minimize the window of vulnerability.**
>
> The time between a CVE being published and an attacker having a working exploit is shrinking — sometimes measured in hours. Waiting for a weekly patch window leaves systems exposed. This playbook enables unattended-upgrades (Debian/Ubuntu), dnf-automatic (RHEL), or a zypper-based systemd timer (openSUSE) to apply security advisories daily, with email confirmation of what was patched. Only security packages are updated automatically; major version changes require a manual run.
>
> Configurable via `unattended_upgrades_enabled` (default `true`).
>
> [Read more 🡽](https://wiki.debian.org/UnattendedUpgrades)

</details>

<details id="vendor-package-updates">
<summary><strong>Vendor package updates</strong></summary>

> **Keeps Docker, Tailscale, CrowdSec, Falco, cloudflared and the Wazuh agent patched, which the distro security updaters never do.**
>
> Software installed from a vendor's own repository is invisible to unattended-upgrades, dnf-automatic and `zypper patch`, which only apply the distro's own security updates. Left alone, these root-level, mostly network-facing daemons would keep the version they had on provisioning day, so every CVE published afterwards would stay exploitable on this host. Under the default `auto` policy a daily timer upgrades exactly the packages the vendor roles registered in `/etc/vendor-packages.d/` and emails what changed (`old → new`); failures are emailed too. Under `pinned`, every vendor package is installed at a reviewed version and held, so a freshly published malicious or broken release cannot reach your hosts until you bump the pin, and a weekly email lists what you are missing. The Wazuh agent is always pinned because it must never be newer than the Wazuh manager. Full details, including how to bump a pin, are in [Vendor package updates](#10-vendor-package-updates).
>
> Configurable via `vendor_packages_update_policy` (default `auto`).

</details>
