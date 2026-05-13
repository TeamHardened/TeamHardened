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
filtering (anti-spoofing). Logs "martian" packets for PSAD analysis.

**TCP hardening** — Enables SYN cookies (SYN flood DoS mitigation) and
RFC 1337 protection (TIME_WAIT assassination prevention).

**Kernel memory** — Full ASLR (`randomize_va_space = 2`), restricted kernel
pointer access (`kptr_restrict`), restricted dmesg access, restricted
ptrace scope, and disabled SysRq.

**BPF hardening** — Disables unprivileged BPF access (source of multiple
kernel CVEs) and enables JIT hardening against JIT-spraying attacks.

Controlled by `sysctl_hardening: true` in `group_vars/all.yml`.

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
deliberate operator decision. Email notifications are sent via nullmailer
when patches are applied.

Controlled by `unattended_upgrades_reboot` and `unattended_upgrades_email`
in `group_vars/all.yml`.

## Variables

All variables are set in `group_vars/all.yml`:

| Variable | Default | Description |
|----------|---------|-------------|
| `server_hostname` | `server.example.com` | FQDN to set on the system |
| `server_timezone` | `UTC` | tz database timezone name |
| `sysctl_hardening` | `true` | Enable/disable kernel sysctl hardening |
| `unattended_upgrades_email` | `{{ alert_email }}` | Where to send update notifications |
| `unattended_upgrades_reboot` | `false` | Auto-reboot after kernel updates |
| `unattended_upgrades_reboot_time` | `04:00` | Time to reboot if enabled |

## Supported distributions

| Distribution | Package manager | Auto-update mechanism |
|---|---|---|
| Debian 12 | apt | unattended-upgrades |
| Ubuntu 26.04 LTS | apt | unattended-upgrades |
| Rocky Linux 9 / AlmaLinux 9 | dnf | dnf-automatic |
| openSUSE Leap 16.0 | zypper | Custom systemd timer |
