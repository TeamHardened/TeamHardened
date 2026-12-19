# Compliance

A hardening playbook checks its own work only as well as its authors thought of things. So each server also measures itself every month against baselines that others wrote, and an alert names any check that starts failing. This page explains what each scan measures, what the playbook scores, and every check it does not meet, with why.

It is written for two readers: whoever runs a deployment and gets a compliance alert, and whoever reviews the playbook against a standard (an auditor, a security team).

## What each scan measures

| Scan | What it checks | Runs on | Tool |
|---|---|---|---|
| [DevSec Linux Baseline 🡽](https://github.com/dev-sec/linux-baseline) | about 70 checks: kernel settings, file permissions, accounts and passwords, mounts, packages | every distribution | cinc-auditor |
| [DevSec SSH Baseline 🡽](https://github.com/dev-sec/ssh-baseline) | about 60 checks of sshd's and the SSH client's configuration | every distribution | cinc-auditor |
| [CIS Benchmark 🡽](https://www.cisecurity.org/cis-benchmarks), Level 1 Server | several hundred rules, from the distribution's [SCAP Security Guide 🡽](https://github.com/ComplianceAsCode/content) | Rocky Linux and AlmaLinux ([why](#openscap)) | [OpenSCAP 🡽](https://www.open-scap.org/) |
| [Lynis 🡽](https://cisofy.com/lynis/) | several hundred tests, scored as a hardening index from 0 to 100 | every distribution | Lynis |

[cinc-auditor 🡽](https://cinc.sh/start/auditor/) is the free build of Chef InSpec, which the DevSec baselines are written for. The DevSec baselines are the checks the widely used [dev-sec hardening collection 🡽](https://github.com/dev-sec/ansible-collection-hardening) is measured against; the CIS Benchmark is what most audits and many regulations refer to.

The scans run from the [security_scanning role](../roles/security_scanning/README.md#compliance-scans), once a month, at low priority. The first run reports every failing check, the server's starting point; from then on an alert names only the checks that newly fail. Each report stays on the server, root-only, in `/var/lib/compliance-scan/reports/`.

## Results

Measured on 2026-12-13, on lab VMs provisioned with the default settings (`password_standard: nist`), Rocky with the WordPress sample project. DevSec Linux Baseline 2.11.0 and SSH Baseline 2.8.1; on Rocky, scap-security-guide 0.1.82.

| Distribution | DevSec baselines | CIS Level 1 Server (OpenSCAP) | Lynis |
|---|---|---|---|
| Debian 13 | 0 of 130 checks fail | not run | 87 |
| Ubuntu 26.04 | 0 of 130 | not run | 86 |
| Rocky Linux 10 | 0 of 130 | score 100.0: 0 of 253 rules fail | 89 |
| openSUSE Leap 16.1 | 0 of 130 | not run | 93 |

The counts leave out the checks waived below: on Rocky, 37 of the CIS rules. Before this project told the baselines its choices and waived what it decided not to meet, Rocky failed 50 of the 130 DevSec checks and scored 83.8 on CIS, with 49 of 291 rules failing. The rest of the difference is hardening the scans prompted ([CHANGELOG](../CHANGELOG.md), 2026-12-13). Lynis's index counts its suggestions too, so it stays below 100 by design.

## OpenSCAP

OpenSCAP's rules come from the distribution's SCAP Security Guide content, written for one release at a time: package names, file paths and service names differ between releases, so content for another release would report failures that are not there and miss ones that are. The playbook therefore runs OpenSCAP only where the distribution ships content for its own release:

| Distribution | Content the distribution ships | OpenSCAP here |
|---|---|---|
| Rocky Linux 10 | its own (`ssg-rl10-ds.xml`), with the CIS profiles | runs |
| AlmaLinux 10 | its own (`ssg-almalinux10-ds.xml`) | runs |
| Debian 13 | Debian 11 and 12 only | skipped, with a notice |
| Ubuntu 26.04 | Ubuntu 22.04 and 24.04 only | skipped, with a notice |
| openSUSE Leap 16.1 | a generic "standard" profile only, no CIS | skipped, with a notice |

Upstream ComplianceAsCode has started Debian 13 content, without a CIS profile yet. When a distribution's package ships content for its release, adding its file name to `security_scanning_openscap_datastreams` in the role's `vars/<family>.yml` turns the scan on there. On the hosts that run it, `openscap_profile` chooses another profile in the content (`cis_server_l2`, `stig`; `oscap info` lists them), and every waiver below still applies.

The scan leaves out container storage (the projects' images and volumes): with it, the rules that look for files with no owner read every file in every rootless container, which took a 4 GB server's whole memory.

## What the baselines are told

Where the playbook chose differently from a DevSec baseline's default, on purpose, the baseline is told the choice. It then checks that the server still has what was chosen, rather than failing on the difference, and a change made by hand afterwards still fails. The inputs are written each run to `/etc/compliance-scan/devsec-inputs.yml` ([where they come from](../roles/security_scanning/vars/main.yml#L6 "§doc scan.compliance-waivers")):

| Input | This project's value | Why |
|---|---|---|
| `sshd_custom_port` | the deployment's SSH port | not 22 on most deployments |
| `login_defs_passmaxdays` | none under `nist` (99999), the standard's days otherwise | NIST SP 800-63B: verifiers "SHALL NOT" force periodic changes |
| `login_defs_umask` | `027` | files readable by their group, as on Debian; the baseline's default for Rocky is `077` |
| `mount_exec_blocklist` | `/dev/shm`, `/var/log`, `/var/log/audit`, `/var/tmp` | not `/boot` (only root writes there, and root can remount it), not `/dev` (device files, which only root creates), not `/tmp` (installers run scripts from it, and a file there runs through an interpreter anyway) |
| `mount_suid_blocklist`, `mount_dev_blocklist` | the baseline's lists without `/boot`; on openSUSE also without `/var`, unless `storage_layout: cis` | openSUSE mounts `/var` as a btrfs subvolume without these options, where the others keep it on the root file system; only root creates a setuid program or a device file |
| `sshd_valid_kexs`, `sshd_valid_macs`, `sshd_max_auth_tries`, `sshd_tcpforwarding`, `sshd_banner` | read from `sshd -T` at each run | post-quantum key exchange first, encrypt-then-MAC only, 3 tries (each key an agent offers counts as one), tunnels to admin tools, a pre-login warning; the [ssh role](../roles/ssh/README.md) says why each |

## The storage layout and CIS's partition checks

The CIS Benchmark asks for `/var`, `/var/tmp`, `/var/log`, `/var/log/audit` and `/home` each on a partition of its own, and for `nodev`, `nosuid` and (on the last four but `/home`) `noexec` on each. The partition checks are Level 2; the mount option checks are Level 1, and apply only where the folder is mounted on its own. What a host meets depends on `storage_layout` ([the storage design](design/storage-plan.md)):

| Folder | `single` | `volumes` (the default) | `cis` |
|---|---|---|---|
| `/var` | waived: on the root file system | waived: on the root file system | a volume, `nodev,nosuid` |
| `/var/tmp` | waived: a bind mount, `nodev,nosuid,noexec` | waived: a bind mount, `nodev,nosuid,noexec` | a volume, `nodev,nosuid,noexec` |
| `/var/log` | waived: a bind mount, `nodev,nosuid,noexec` | waived: a bind mount, `nodev,nosuid,noexec` | a volume, `nodev,nosuid,noexec` |
| `/var/log/audit` | waived: on the root file system | a volume, `nodev,nosuid,noexec` | a volume, `nodev,nosuid,noexec` |
| `/home` | waived: a bind mount, `nodev,nosuid` | waived: a bind mount, `nodev,nosuid` | a volume, `nodev,nosuid` |

A bind mount of a folder onto itself is how the playbook gives a folder its own mount options without a file system of its own. It meets the mount option checks honestly: the options are in force and written in `/etc/fstab`. It does not meet the partition check, whose purpose is that a full `/var/log` cannot fill the root file system. OpenSCAP's partition rules look only for a mount point, though, and would count the bind mount as a partition. So each such rule is waived instead, and the report never says the host has a partition it lacks. Under `volumes`, a host whose disk had no free space for the audit volume keeps the audit log on the root file system and warns on every run; the scan's partition check fails there too, as it should.

The default profile, `cis_server_l1`, has none of the partition checks, so these waivers change nothing in it. They matter with `openscap_profile: cis_server_l2`.

**Not yet measured.** The table is what the rules ask and the playbook does, not a scan's result. To measure it, on a Rocky Linux lab VM installed for each layout ([the cis installers](../packer/README.md#the-cis-layout)): set `openscap_profile: cis_server_l2` in the deployment's `settings.yml`, run the playbook with `--tags security_scanning`, then `sudo systemctl start security-scan-openscap.service`. The report in `/var/lib/compliance-scan/reports/` should list the rules above as waived (`notselected`) or passed, and no partition or mount option rule as failed.

## Waived checks

A waived check is one this project decided not to meet, or meets in a way the check cannot see. It is left out of the scan's result, and of every alert, with its reason in the report. A deployment adds its own waivers, or takes one of these back, in `settings.yml` ([how](../roles/security_scanning/README.md#a-compliance-check-that-fails)).

Most waivers fall in four groups:

- **Met elsewhere, where the check does not look.** The SSH client's settings are in `/etc/ssh/ssh_config.d/`, which the baseline does not read; the idle shell timeout is in `/etc/profile.d/`; logs go through syslog-ng, not rsyslog.
- **Defaults the check wants written out.** sshd's own default is already what the check wants, and the configuration this playbook writes reads no file that could change it.
- **Stricter than the check, or a different way to the same end.** ptrace is limited to root (2, where CIS asks for 1); the firewall is UFW, not firewalld.
- **A deliberate choice.** Passwords do not expire under NIST; `/tmp` is not `noexec`; forwarding is left to the roles that need it.

<details>
<summary>The DevSec checks waived (37, and 3 more on openSUSE)</summary>

| Check | What it asks | Why it is waived |
|---|---|---|
| os-05b | `/etc/login.defs` readable by root only (Rocky) | It is root's, mode 0644; read-only to root too stops no one, as root can change the mode first. |
| os-06 | No setuid or setgid program outside its list | `dotlockfile` (Debian, Ubuntu) keeps its setgid bit on purpose: it runs with the mail group, not root, and only locks mailboxes in `/var/mail` (base role, the setuid list). |
| os-10 | Unused filesystems refused | Met by `/etc/modprobe.d/00-teamhardened-blocklist.conf`, which refuses these and more; the check looks for a file named `dev-sec.conf`, and also wants squashfs (Ubuntu's snaps) and vfat (the EFI boot partition) refused. |
| package-08 | auditd configured as the baseline sets it | The auditd role's choices: names shown beside numbers (`ENRICHED`), logs rotated rather than auditing stopped, an email when space runs low, at thresholds sized for today's disks. |
| ssh-06 | The SSH client checks host addresses (`CheckHostIP`) | Off, OpenSSH's default since 8.5: the host key is already checked by name, and with it, a git forge whose address was once another server's stops unattended pulls with a question nobody answers. |
| ssh-02, 03, 05, 07, 08, 09, 10, 11, 12, 13, 16, 17, 18, 19, 20 | The SSH client's address family, port, batch mode, host key question, ciphers, key exchange, MACs, agent and X11 forwarding, host-based and password login, GSSAPI, tunnels, local commands | Met by the ssh role's `/etc/ssh/ssh_config.d/00-teamhardened.conf`, or by OpenSSH's own default; the baseline reads only `/etc/ssh/ssh_config`, not the files it includes (`ssh -G <host>` shows the settings in force). |
| ssh-22 | The SSH client follows the system crypto policy | It uses sshd's algorithms instead (ssh role): post-quantum key exchange first and encrypt-then-MAC only, which the baseline's fixed lists predate. |
| sshd-08 | `AddressFamily` written | sshd's default, any address family, is what the playbook wants. |
| sshd-14 | An RSA host key | The host keys are Ed25519 and ECDSA; RSA only with `ssh_rsa_host_key_enabled`. |
| sshd-18 | `LoginGraceTime 30s` | 60 seconds: a login with a key and then a code from a phone often took longer than 30, and sshd closed the connection after the code was accepted, which looked like a wrong code. |
| sshd-29 | Challenge-response authentication off | The TOTP code is asked through keyboard-interactive authentication, which this setting enables; a key is still required first. |
| sshd-30, 31, 32, 33, 34, 43 | Kerberos and GSSAPI settings, `X11UseLocalhost`, written out | sshd's default is the value the check wants, and the playbook's `sshd_config` reads no drop-in that could change it (Rocky's own `50-redhat.conf`, which turns GSSAPI on, is not read). |
| sshd-37 | At most 3 keepalives | 6 keepalives 300 seconds apart: a connection that stops answering ends after 30 minutes, not 15. |
| sshd-45 | `PrintLastLog no` | The last login's time and address are shown, so an admin notices a login that was not theirs. |
| sysctl-05 | ICMP replies limited to one per 100 ms | The kernel's default, one per 1000 ms, is stricter. |
| sysctl-06 | Echo replies rate-limited too | The kernel's default limits error messages; limiting echo replies would make ping monitoring flaky for no gain (a reply is no larger than its request, so it amplifies nothing). |
| sysctl-07 | TCP timestamps off | Since Linux 4.10 each connection's timestamps start at a random offset, so they no longer reveal uptime; turning them off loses protection against wrapped sequence numbers (PAWS) on fast connections. |
| sysctl-27 | Duplicate address detection off | It finds an address already in use before the host takes it; turning it off gains nothing. |
| os-05 (openSUSE) | `/etc/login.defs` settings | openSUSE ships it as `/usr/etc/login.defs` and reads changes from `/etc/login.defs.d/`, where the base role writes its own; the check reads `/etc/login.defs` only. |
| ssh-01 (openSUSE) | `/etc/ssh/ssh_config` owner and mode | openSUSE ships it as `/usr/etc/ssh/ssh_config`; the ssh role's settings are in `/etc/ssh/ssh_config.d/`. |
| sshd-48 (openSUSE) | The moduli file's primes | It is `/usr/etc/ssh/moduli` there, and unused: sshd offers no Diffie-Hellman group exchange, only fixed groups 16 and 18 and the elliptic-curve and post-quantum methods. |

</details>

<details>
<summary>The CIS rules waived (37 on Rocky with the defaults, and the partition rules of Level 2)</summary>

Rule names as in the OpenSCAP report, without the `xccdf_org.ssgproject.content_rule_` prefix.

| Rule | What it asks | Why it is waived |
|---|---|---|
| accounts_tmout | An idle shell timeout | Met by `/etc/profile.d/admin-env.sh` (users role): every interactive shell, root's included, ends after 900 seconds without input, with `TMOUT` read-only; the rule does not recognise how it is written. |
| accounts_password_pam_modules_in_authselect_profile | A custom authselect profile with the PAM modules | authselect's own `local` profile, with its `with-pwhistory`, `with-faillock` and `without-nullok` features (base role), puts the same modules in the stacks. |
| accounts_umask_etc_bashrc, accounts_umask_etc_profile | umask set in `/etc/bashrc` and `/etc/profile` | Admins' shells get 027 from `/etc/profile.d/admin-env.sh`, and `login.defs` says 027 for every login session; the distribution's own files stay as shipped. |
| aide_check_audit_tools | AIDE checks the audit tools | AIDE already checks every file in `/usr` and `/sbin`, the audit tools included, with SHA-512. |
| aide_periodic_cron_checking | AIDE run from cron | AIDE checks daily, from a systemd timer (`security-scan-aide.timer`). |
| ensure_pam_wheel_group_empty, use_pam_wheel_group_for_su | su limited by an empty group | su is limited to the superusers with pam_wheel (base role); root's password is locked, so su to root never succeeds anyway. |
| ensure_redhat_gpgkey_installed | Red Hat's signing key | Rocky's own signing key is installed. |
| ensure_root_password_configured | A root password for single-user mode | root's password is locked, so the rescue and emergency modes give no shell to anyone at the console. |
| file_permission_user_init_files | Shell start-up files 0740 or stricter | Every home directory is 0700 (base and users roles), so no other account reaches the files in it. |
| firewalld_loopback_traffic_trusted, package_firewalld_installed | firewalld | The firewall is UFW, which accepts loopback traffic; firewalld is masked. |
| journald_compress, journald_disable_forward_to_syslog, journald_storage, package_systemd-journal-remote_installed, rsyslog_filecreatemode | journald's own storage, rsyslog's file modes | Logs are kept by syslog-ng, which reads the journal, and sent off the host (logging role); journald keeps its copy in memory, and rsyslog does not run. |
| mount_option_tmp_noexec | `/tmp` mounted `noexec` | Installers run scripts from `/tmp`, and whoever can write a file there can run it through an interpreter anyway; it is `nosuid` and `nodev`. |
| package_sequoia-sq_installed | The `sq` tool | rpm checks signatures with its own built-in Sequoia library; `sq` is a command-line tool for people. |
| sshd_set_keepalive | At most 3 keepalives | As sshd-37 above. |
| sudo_add_use_pty | `Defaults use_pty` | sudo 1.9.14 and later use a terminal by default; the users role relies on it. |
| sudo_custom_logfile | A sudo log file | sudo logs every command to syslog, which goes off the host, and auditd records them too; a local file would only add a copy an intruder can edit. |
| sudo_require_reauthentication | `timestamp_timeout` written | sudo's default asks again after 5 minutes, within the 15 the rule allows. |
| sysctl_kernel_yama_ptrace_scope | ptrace scope 1 | Set to 2: stricter. |
| sysctl_net_ipv4_conf_all_forwarding, sysctl_net_ipv4_conf_default_forwarding, sysctl_net_ipv6_conf_all_forwarding, sysctl_net_ipv6_conf_default_forwarding | Forwarding off | Left to the roles that need it (root Docker, Kubernetes); off unless one of them turns it on, and UFW's routed policy is deny. |
| accounts_password_pam_difok, accounts_password_pam_minclass | Characters that differ from the old password, kinds of characters | Under `password_standard: nist` only: NIST SP 800-63B asks for length and a check against known passwords, not kinds of characters, which make passwords harder to remember without making them harder to guess. |
| accounts_password_pam_maxsequence | At most 3 characters in sequence | Under `nist` only: it allows 4 (`abcd`). |
| accounts_password_pam_enforce_root | The rules applied to passwords root sets | Under `nist` only: an admin's own new password is checked, but a superuser setting another account's with `sudo passwd` is not stopped, as under the distribution's defaults; `cis` and `stig` set it. |
| accounts_maximum_age_login_defs, accounts_password_set_max_life_existing, account_disable_post_pw_expiration | Passwords expire, inactive accounts close | Only while passwords do not expire (`nist`, the default): NIST SP 800-63B says verifiers "SHALL NOT" require periodic changes. `cis`, `stig` and `pci_dss` set an expiry, and the rules apply. |
| grub2_password | A boot menu password | Only while `grub_password_enabled` is off, the default: on a VM, whoever has the console can read the disk anyway; it is for physical servers. |
| partition_for_var_tmp, partition_for_var_log, partition_for_home | A separate partition (Level 2 only) | Under `storage_layout` `single` or `volumes`: a bind mount gives the folder its mount options but no file system of its own, and the rule would count it as a partition ([the storage layout](#the-storage-layout-and-ciss-partition-checks)). `storage_layout: cis` meets them. |
| partition_for_var | A separate partition for `/var` (Level 2 only) | Under `single` or `volumes`: `/var` stays on the root file system, and `volumes` separates what fills a disk fastest instead, the audit log and the container storage. `cis` meets it. |
| partition_for_var_log_audit | A separate partition for the audit log (Level 2 only) | Under `single` only; `volumes` and `cis` give it a volume. |

</details>

## Measures other hardening guides add, narrowed or left out

Two widely used hardening projects, [dev-sec's os_hardening and ssh_hardening 🡽](https://github.com/dev-sec/ansible-collection-hardening) and [konstruktoid's hardening role 🡽](https://github.com/konstruktoid/ansible-role-hardening) (aligned with the CIS Benchmarks and the [DISA STIG 🡽](https://public.cyber.mil/stigs/)), apply a few measures this playbook applies only in part, or not at all:

| Measure | Here | Why |
|---|---|---|
| User namespaces for root alone (`user.max_user_namespaces=0`, `kernel.unprivileged_userns_clone=0`) | Narrowed | Rootless Podman and Docker are built on them, so hosts with a rootless engine keep them. Hosts without one restrict them where the switch spares root (Debian), and Ubuntu's AppArmor restricts them everywhere. On Rocky, AlmaLinux and openSUSE the only switch stops root too, and systemd's own sandboxed services then fail ([base role](../roles/base/README.md#user-namespaces-for-root-alone)). |
| IPv6 router advertisements refused (`accept_ra=0`) | Narrowed | A host that takes its IPv6 address or route from them (SLAAC, as on Linode) would lose IPv6; every other host refuses them ([base role](../roles/base/README.md#ipv6-router-advertisements)). |
| No module loading after boot (`kernel.modules_disabled=1`) | Replaced | Container networks, WireGuard and later roles load modules after boot, and only a reboot undoes the setting. Instead, only modules the distribution signed load (`module.sig_enforce=1`), which stops a rootkit module just as well ([base role](../roles/base/README.md#kernel-boot-options)). |
| Every user's processes killed at logout (`KillUserProcesses=yes`) | Narrowed | Only project-admins', the least trusted accounts; superusers keep a `tmux` session running through a disconnect ([users role](../roles/users/README.md#a-project-admins-processes-end-at-logout)). |
| Password expiry | Per standard | Under `cis`, `stig` and `pci_dss`, which require it; not under `nist`, the default, whose SP 800-63B says verifiers "SHALL NOT" require periodic changes ([base role](../roles/base/README.md#password-standards)). |
| TCP timestamps off (`tcp_timestamps=0`) | Left out | As sysctl-07 above: the uptime leak it closed is gone since Linux 4.10, and turning them off loses protection against wrapped sequence numbers. |
| TCP wrappers (`/etc/hosts.allow`) | Left out | Few sshd builds still read them (RHEL removed them), and the firewall already decides who reaches SSH, failing closed. |
| `/etc/securetty`, removing system accounts, `rngd`, `sysstat` | Left out | root is locked, so no terminal list is needed; system accounts already have no login shell; kernels since 5.6 seed their random number generator themselves; sysstat measures performance, not security. |
| Compilers restricted to root | Left out | The servers install none, and an attacker who can write a file can run a binary they bring. |
| Process accounting (`acct`) | Left out | auditd already records every command root and every privileged program runs, with its arguments; accounting would add only the command names of ordinary accounts. |
| No recommended packages (`APT::Install-Recommends false`) everywhere | Left out | It would change what later roles install; the roles that care ask for it themselves. |
| USBGuard, a boot menu password | Off by default | Both protect a physical server's console and are switched on with `usbguard_enabled` and `grub_password_enabled`; on a VM, whoever has the console has the disk ([base role](../roles/base/README.md#a-password-for-the-boot-menu)). |
