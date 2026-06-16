# host

An open-source Ansible playbook that provisions a Linux server with Docker and a comprehensive, layered security posture. Written for administrators who want to understand every measure they deploy, not just run a script.

**Design goals, in priority order:**
1. **Security hardening** — defense-in-depth using well-understood Linux primitives
2. **Ease of maintenance** — clear variable names, sensible defaults, minimal manual steps after first run
3. **Education** — every security measure explains *why* it exists and *what threat* it mitigates

## Supported distributions

| Distribution | Family | MAC | Support EOL |
|---|---|---|---|
| Rocky Linux 9.5 / AlmaLinux 9.5 | RHEL | SELinux | 2032 |
| Debian 12 "Bookworm" | Debian | AppArmor | 2028 (2030 ELTS) |
| Ubuntu Server 26.04 LTS | Debian/Ubuntu | AppArmor | 2031 (2038 Pro) |
| openSUSE Leap 16.0 | SUSE | SELinux | 2027 |

## Quick start

```bash
# Install required Ansible collections
ansible-galaxy collection install -r requirements.yml

# First run (fresh server, default SSH port 22)
ansible-playbook playbook.yml -i inventory/hosts.ini -k --ask-vault-pass

# Subsequent runs
ansible-playbook playbook.yml -i inventory/hosts.ini --ask-vault-pass

# Dry run — see what would change without applying it
ansible-playbook playbook.yml -i inventory/hosts.ini --check --diff --ask-vault-pass

# Run a single role
ansible-playbook playbook.yml -i inventory/hosts.ini --tags <role_name> --ask-vault-pass
```

**Configuration:** edit `group_vars/all/quickstart.yml` before your first run. Optional features are toggled in `group_vars/all/features.yml`. Secrets go in `vault/secrets.yml` (encrypted with `ansible-vault`).

## Architecture

Roles run in sequence. Order matters — later roles depend on earlier ones being in place.

```
base → users → ssh → firewall      ← tagged "bootstrap" (safe first run on port 22)
     → auditd → docker → crowdsec → ids → falco → security_scanning
     → wazuh_agent → sbom_scan → nullmailer → logging → webhook
     → [optional: tailscale, wireguard, knockd, bunkerweb, backup, gui, storage]
```

Each role has its own `README.md` in `roles/<name>/` with a full threat model, variable reference, and verification commands.

---

## Security measures

Expand any item to learn what it does and why it matters.

---

### Kernel & system hardening

<details>
<summary><strong>ASLR — full address space randomization</strong> &mdash; Randomizes memory layout on every boot so exploits cannot rely on knowing where code lives</summary>

Every running program uses memory addresses to find its own code and data. Without ASLR, these addresses are the same every time the program starts — an attacker who discovers a memory corruption bug can hard-code the target address into an exploit. With full ASLR (`kernel.randomize_va_space=2`), the heap, stack, and shared libraries land at random locations on each boot. This turns a reliable one-shot exploit into a probabilistic guess, and most exploit frameworks require reliability to be practical.

</details>

<details>
<summary><strong>Kernel pointer hiding</strong> &mdash; Prevents unprivileged users from reading kernel memory addresses, removing a prerequisite step in privilege-escalation exploits</summary>

The kernel's symbol table (`/proc/kallsyms`) maps every function and data structure to its virtual memory address. Kernel exploits often need to know these addresses to overwrite function pointers or ROP-chain their way to root. This playbook sets `kernel.kptr_restrict=2`, which hides these addresses from all non-root users. Combined with ASLR, an attacker must both guess the base address *and* find the offset — making blind kernel exploits impractical.

</details>

<details>
<summary><strong>dmesg restriction</strong> &mdash; Hides boot messages from non-root users to prevent hardware and kernel fingerprinting</summary>

`dmesg` output contains kernel version details, hardware addresses, driver information, and occasionally pointer values. Attackers use this to fingerprint the exact kernel build and select matching exploits. Setting `kernel.dmesg_restrict=1` makes `dmesg` readable only by root. This is a low-cost information-reduction measure that raises the bar for targeted exploitation.

</details>

<details>
<summary><strong>Unprivileged eBPF disabled</strong> &mdash; Prevents non-root users from loading BPF programs, blocking a recurring source of privilege-escalation CVEs</summary>

eBPF is a powerful in-kernel virtual machine used for tracing, networking, and security. That power is also an attack surface — numerous CVEs have used BPF programs to escape sandboxes or escalate privileges. Setting `kernel.unprivileged_bpf_disabled=1` means only root can load BPF programs. Note that Falco (if enabled) still works because it runs as root and uses the `modern_ebpf` probe.

</details>

<details>
<summary><strong>BPF JIT hardening</strong> &mdash; Randomizes in-kernel JIT-compiled BPF code to block JIT-spraying attacks</summary>

The kernel's BPF JIT compiler translates BPF programs into native machine code at known kernel addresses. JIT-spraying attacks exploit this predictability by crafting BPF programs whose compiled machine code, when misinterpreted, contains useful attack gadgets at guessable locations. Setting `net.core.bpf_jit_harden=2` enables constant blinding and address randomization in the JIT output, destroying the attacker's ability to predict gadget locations.

</details>

<details>
<summary><strong>Core dumps disabled (three layers)</strong> &mdash; Prevents any process from writing a memory snapshot to disk, protecting credentials and keys that live in RAM</summary>

When a program crashes, the OS can write its entire memory contents to disk as a "core dump" for debugging. That memory may contain database passwords, private keys, session tokens, or any other secret the process was holding. This playbook disables core dumps at three independent levels: via sysctl (`fs.suid_dumpable=0`), via PAM limits (`/etc/security/limits.d/`), and via systemd's `DefaultLimitCORE=0`. Disabling at only one layer leaves the others as a bypass path.

</details>

<details>
<summary><strong>Protected hard links and symlinks</strong> &mdash; Prevents race-condition attacks where a file is swapped with a symlink between a security check and its use</summary>

TOCTOU (time-of-check/time-of-use) attacks exploit the gap between when a program checks a file's safety and when it actually opens it. In that gap, an attacker in the same directory can swap the file for a symlink pointing somewhere sensitive. `fs.protected_hardlinks=1` and `fs.protected_symlinks=1` add kernel-level checks that make most symlink-swap attacks in world-writable directories like `/tmp` impossible without elevated privileges.

</details>

<details>
<summary><strong>Performance counter restriction</strong> &mdash; Blocks unprivileged access to CPU timing data that enables Spectre-family side-channel attacks</summary>

CPU performance counters measure cache hits, branch predictions, and instruction timing with nanosecond precision. This timing data is the raw material for Spectre-class speculative-execution attacks, which can read arbitrary kernel memory from unprivileged user space by measuring how long memory accesses take. Setting `kernel.perf_event_paranoid=2` restricts hardware counter access to root, significantly raising the practical bar for timing-based side-channel attacks.

</details>

<details>
<summary><strong>ptrace scope restriction</strong> &mdash; Stops processes from attaching debuggers to unrelated processes, a common credential-theft technique</summary>

`ptrace()` is the system call that debuggers use to inspect and control another process's memory and execution. Without restrictions, any process running as the same user can ptrace any other — meaning a malicious process can read the memory of your SSH agent, GPG agent, or browser and steal their keys and sessions. Setting `kernel.yama.ptrace_scope=1` limits ptrace to parent-child relationships only, eliminating this lateral credential theft within a user session.

</details>

<details>
<summary><strong>SysRq key disabled</strong> &mdash; Prevents the magic SysRq key from being used to instantly reboot or force-flush the system</summary>

Linux's SysRq facility allows sending low-level commands directly to the kernel via `/proc/sysrq-trigger` — including immediate reboot, sync, and OOM-kill. Any process that can write to that file (or any user at a physical keyboard) can abuse it to crash the server, wipe RAM state before forensics, or force a reboot that clears IDS rules. Setting `kernel.sysrq=0` disables it entirely on a headless server where no legitimate use exists.

</details>

<details>
<summary><strong>IP spoofing prevention (reverse-path filtering)</strong> &mdash; Drops packets that arrive on the wrong network interface, blocking source-address spoofing</summary>

IP spoofing means sending packets with a forged source address — the recipient's response goes to the real owner of that address, not the attacker. It's used in DDoS amplification attacks and to bypass IP-based access controls. `net.ipv4.conf.all.rp_filter=1` tells the kernel to drop any packet whose source address is not reachable via the interface it arrived on. Legitimate traffic always passes this check; spoofed traffic almost never does.

</details>

<details>
<summary><strong>SYN flood protection</strong> &mdash; Answers TCP handshakes without using backlog queue entries, preventing connection-table exhaustion</summary>

A SYN flood attack sends millions of half-open TCP connection requests to fill the server's backlog queue, preventing legitimate clients from connecting. SYN cookies (`net.ipv4.tcp_syncookies=1`) encode the connection state in the SYN-ACK reply itself so no backlog entry is needed until the client completes the handshake. A real client completing the handshake is able to connect; a spoofed SYN flood never completes and never consumes resources.

</details>

<details>
<summary><strong>ICMP redirect rejection</strong> &mdash; Ignores network routing hints that could silently reroute your traffic through attacker-controlled hosts</summary>

ICMP redirect messages tell a host "there's a better route — use this gateway instead." Attackers on the same network segment can forge these messages to silently redirect all your traffic through a machine they control, enabling man-in-the-middle attacks even for TLS traffic (by intercepting the handshake). Disabling `accept_redirects` and `secure_redirects` on all interfaces means no ICMP message can alter this server's routing table.

</details>

<details>
<summary><strong>Source route rejection</strong> &mdash; Drops packets where the sender specifies the exact network path, a classic packet-steering attack</summary>

IP source routing allows the sender of a packet to specify every router it should pass through, overriding normal routing decisions. This can be used to bypass firewall rules and security zones by routing traffic through trusted networks that forward it to otherwise-blocked destinations. No legitimate modern application uses IP source routing; disabling `accept_source_route` on all interfaces has no operational cost and eliminates this bypass technique.

</details>

<details>
<summary><strong>Martian packet logging</strong> &mdash; Logs packets with impossible source addresses to surface IP spoofing attempts in audit trails</summary>

"Martian" packets have source addresses that cannot legitimately exist on the network — private addresses arriving from the public internet, broadcast addresses as source IPs, loopback addresses from external interfaces. They indicate either misconfigured equipment or active IP spoofing. `log_martians=1` records these in the kernel log, where they appear in UFW logs and can be picked up by PSAD and syslog forwarding.

</details>

<details>
<summary><strong>Smurf amplification prevention</strong> &mdash; Stops this host from participating in ICMP broadcast amplification DDoS attacks</summary>

A Smurf attack sends ICMP echo requests (pings) to a broadcast address with a spoofed source IP equal to the target's IP. Every host on the network replies to the target simultaneously, amplifying the traffic flood. Setting `icmp_echo_ignore_broadcasts=1` means this host never replies to broadcast pings, preventing it from being used as an amplifier against others.

</details>

<details>
<summary><strong>Automatic OS security updates</strong> &mdash; Applies security patches daily without manual intervention to minimize the window of vulnerability</summary>

The time between a CVE being published and an attacker having a working exploit is shrinking — sometimes measured in hours. Waiting for a weekly patch window leaves systems exposed. This playbook enables unattended-upgrades (Debian/Ubuntu), dnf-automatic (RHEL), or a zypper-based systemd timer (openSUSE) to apply security advisories daily, with email confirmation of what was patched. Only security packages are updated automatically; major version changes require a manual run.

</details>

<details>
<summary><strong>Insecure protocol removal</strong> &mdash; Removes telnet, FTP, rsh, and NIS packages that transmit credentials in cleartext</summary>

Legacy protocols like telnet, FTP, and rsh were designed before encryption was standard — they send your username, password, and all data in plaintext that anyone on the same network can read with a packet sniffer. There is no situation on a modern server where these should be installed. Removing the packages prevents them from being accidentally started or exploited via a vulnerability in a daemon you didn't know was there.

</details>

<details>
<summary><strong>Unused service disabling</strong> &mdash; Stops and disables daemons not required for this server's role to reduce the attack surface</summary>

Every running service is a potential attack surface — an unpatched vulnerability in a daemon you don't need is just as dangerous as one you do. The `base` role stops and disables services like Bluetooth, CUPS (printing), and avahi (mDNS discovery) that have no place on a headless server. Fewer running processes means fewer things that can be exploited.

</details>

<details>
<summary><strong>UTC timezone enforcement</strong> &mdash; Keeps all log timestamps in UTC so events correlate correctly across hosts and DST transitions never create log gaps</summary>

Daylight saving time transitions create a 1-hour window where log timestamps repeat (fall-back) or skip (spring-forward). If you are correlating logs from multiple servers during a security incident and they use different timezones, events appear out of order or missing. Keeping all servers in UTC eliminates these gaps and makes cross-host forensic timelines unambiguous.

</details>

---

### SSH hardening

<details>
<summary><strong>Public key + TOTP two-factor authentication</strong> &mdash; Login requires both a private key <em>and</em> a time-based code — a stolen key alone grants nothing</summary>

A single authentication factor is a single point of failure. SSH private keys can be stolen from developer laptops, exfiltrated from CI systems, or exposed in leaked backups. TOTP (time-based one-time passwords, compatible with Google Authenticator and Authy) adds a second factor that requires physical access to the admin's phone. With `AuthenticationMethods publickey,keyboard-interactive`, an attacker needs both the key file *and* the phone to log in — a realistic protection even against sophisticated adversaries.

</details>

<details>
<summary><strong>Password authentication disabled</strong> &mdash; Eliminates credential-stuffing and brute-force attacks at the SSH layer entirely</summary>

The internet's background radiation of SSH scanners runs 24/7, trying millions of username/password combinations against any open port 22. With `PasswordAuthentication no`, these attempts fail instantly regardless of what password is tried — there is no password-based login path to attack. This makes fail2ban's job easier (it still catches persistent key-based probers) and eliminates the entire class of credential-guessing attacks.

</details>

<details>
<summary><strong>Root login disabled</strong> &mdash; Forces privilege escalation through sudo, which is logged, rather than allowing a direct root session</summary>

A direct root SSH login leaves no record of which human performed which action — the audit trail says "root did X" but not "Alice, who had root access, did X." Disabling root login (`PermitRootLogin no`) forces every admin to log in as their named account and use `sudo` to elevate. Every sudo invocation is logged with the original username, creating an attributable audit trail even after escalation.

</details>

<details>
<summary><strong>Ed25519 and ECDSA-384 host keys only</strong> &mdash; Replaces legacy RSA-2048 and DSA host keys with modern elliptic-curve keys that resist classical attacks</summary>

RSA-2048 is considered safe today but requires much larger keys than elliptic-curve alternatives for equivalent security. DSA is limited to 1024 bits by its standard and is vulnerable to catastrophic key recovery if the random nonce is ever reused — a problem that has bitten real implementations. Ed25519 provides ~128-bit security with a 32-byte key and constant-time operations that resist timing attacks. The old key files are removed to prevent clients from accidentally negotiating the weaker algorithms.

</details>

<details>
<summary><strong>Restricted cipher, MAC, and key-exchange suite</strong> &mdash; Allows only AEAD ciphers and Encrypt-Then-MAC to prevent padding oracle and BEAST-class attacks</summary>

CBC-mode ciphers like AES-128-CBC are vulnerable to padding oracle attacks (BEAST, Lucky13, POODLE) because the server's error response when decryption fails leaks information about the plaintext. AEAD ciphers (ChaCha20-Poly1305, AES-256-GCM) encrypt and authenticate in a single step with no padding to oracle. Similarly, MAC-then-Encrypt MACs (hmac-sha2-256 without -etm) authenticate plaintext, which leaks timing information; Encrypt-then-MAC (-etm variants) authenticate ciphertext, eliminating this leak entirely.

</details>

<details>
<summary><strong>SSH agent forwarding disabled</strong> &mdash; Prevents a compromised server from using your forwarded agent to authenticate to other machines</summary>

SSH agent forwarding lets a remote server ask your local SSH agent to sign authentication requests — useful for pivoting through bastion hosts. But if the server you connect to is compromised, its root user can use the forwarded agent socket to authenticate to any other server your key grants access to, for the duration of your connection. With `AllowAgentForwarding no`, the agent socket is never created on the remote side, eliminating this lateral movement path even on a fully-compromised host.

</details>

<details>
<summary><strong>MaxAuthTries and MaxStartups rate limiting</strong> &mdash; Limits authentication attempts per connection and drops excess unauthenticated connections probabilistically</summary>

`MaxAuthTries 3` forces an attacker to disconnect and reconnect after 3 failed attempts, generating a new audit event each time and giving fail2ban more observable events to trigger on. `MaxStartups 10:30:60` probabilistically drops new unauthenticated connections once 10 are already open (30% chance, rising to 100% at 60), preventing resource exhaustion from parallel connection floods. Together they make both sequential and parallel brute-force attacks slower and louder.

</details>

<details>
<summary><strong>AllowGroups restriction</strong> &mdash; Only members of the admin group can connect via SSH — other system accounts are silently blocked</summary>

Linux systems accumulate service accounts (www-data, postgres, nobody) that should never have SSH access. `AllowGroups admin` means that even if an attacker discovers a valid username for one of these accounts (via LDAP enumeration, a web app error, etc.) and somehow gets a key installed, the SSH daemon refuses the connection before authentication begins. Only accounts explicitly added to the `admin` group are reachable.

</details>

<details>
<summary><strong>Verbose SSH logging with key fingerprints</strong> &mdash; Records the public key fingerprint on every login so compromised keys can be identified after an incident</summary>

Default SSH logging records that someone logged in but not *which key* they used. If you later discover that a developer's laptop was stolen and their key was used to access your server, you need to know which key it was to correlate the timeline. `LogLevel VERBOSE` adds the key fingerprint to every authentication event. Combined with `authorized_keys` management in this playbook, you can match the fingerprint to a named person.

</details>

<details>
<summary><strong>Pre-login warning banner</strong> &mdash; Displays a legal warning before the login prompt, establishing that the system is private</summary>

In many jurisdictions, prosecuting unauthorized access requires demonstrating that the system was not publicly accessible and that the intruder was warned. A pre-login banner (displayed via `/etc/issue.net` before any credentials are entered) establishes both facts in the server's own log and in any session recording. It is a low-effort legal prerequisite for the cases where you need to involve law enforcement.

</details>

---

### User and account management

<details>
<summary><strong>Named admin accounts with fixed UIDs</strong> &mdash; Each administrator has their own account so audit logs can attribute every action to a specific person</summary>

When multiple people share a "root" or "admin" account, the audit log says "root ran this command" but you cannot determine who. UIDs are assigned from a reserved range (1001–1049) and remain stable even if the account is recreated — meaning file ownership and audit records remain consistent across reinstalls. This is the foundation of any meaningful audit trail.

</details>

<details>
<summary><strong>Exclusive authorized_keys management</strong> &mdash; Removes any SSH keys not listed in the playbook, so key rotation takes effect immediately and completely</summary>

Without exclusive key management, manually-added keys accumulate over time — ex-employees, temporary access grants, forgotten emergency keys. Ansible's `exclusive: true` on `authorized_key` tasks removes any key not present in the playbook before adding the current ones. Running the playbook after an employee leaves revokes their access within seconds, with no risk of missing a server they once touched.

</details>

<details>
<summary><strong>Root password locked</strong> &mdash; Disables direct root login with a password, requiring all privilege escalation to go through sudo</summary>

A locked root password (`!` in `/etc/shadow`) means no password — not even a blank one — will authenticate as root via console, PAM, or any other mechanism that checks the password hash. All elevated operations must go through `sudo`, which logs the requesting user's name, the command run, and the timestamp. This creates an attributable audit trail even for root-level operations.

</details>

<details>
<summary><strong>PAM password quality enforcement</strong> &mdash; Requires strong passwords for any local authentication, preventing weak passwords on service or backup accounts</summary>

While SSH password authentication is disabled, local passwords still matter — for sudo prompts, console access, and service accounts. The `pam_pwquality` module enforces a minimum of 12 characters with mixed case, digits, and symbols; rejects passwords containing the username; checks against a dictionary of common words; and requires 8 different characters from any previous password. This prevents trivially-guessable passwords on accounts that have local shell access.

</details>

<details>
<summary><strong>sudo I/O session logging</strong> &mdash; Records the full input and output of every sudo command to a tamper-evident log for post-incident review</summary>

`sudo` logs the command run, but not what it outputs or what was typed interactively. `log_input` and `log_output` in sudoers capture everything — including what a malicious insider typed in a privileged editor or shell. Logs go to `/var/log/sudo-io/<username>/` in a format that `sudoreplay` can replay as a terminal session. Combined with remote syslog forwarding, these logs survive even if the local host is compromised.

</details>

<details>
<summary><strong>Account suspension procedure</strong> &mdash; Revokes shell, password, SSH keys, and all group memberships in one playbook run when an admin departs</summary>

Access revocation is only complete if it happens on every system simultaneously and covers every access path. The `users` role handles suspension by: locking the password, replacing the shell with `/sbin/nologin`, removing `authorized_keys`, and removing the account from all supplementary groups (including `admin`, `docker`, `sudo`). The account itself is preserved (not deleted) so that UID-based file ownership and audit records remain meaningful.

</details>

---

### Firewall

<details>
<summary><strong>Default-deny inbound policy</strong> &mdash; Blocks all incoming connections unless a rule explicitly allows them</summary>

A default-allow firewall requires you to enumerate every bad thing to block — an impossible task. A default-deny firewall requires you to enumerate every good thing to allow — a finite and auditable list. UFW is configured with `default deny incoming` before any rules are added. Any service not explicitly opened is unreachable from the network, regardless of what it binds to on the host.

</details>

<details>
<summary><strong>SSH rate limiting</strong> &mdash; UFW drops connections above a threshold rate before fail2ban fires, slowing brute-force attempts</summary>

`ufw limit <port>/tcp` uses netfilter's `hashlimit` module to drop connections from a single source IP that exceed 6 connections in 30 seconds. This is applied to the SSH port before any application-layer rate limiting (fail2ban). It is a kernel-level defense that requires no daemon and survives a fail2ban crash. It also reduces the log noise that fail2ban must process during large-scale connection floods.

</details>

<details>
<summary><strong>Public port whitelist</strong> &mdash; Only ports listed in public_ports are opened to the internet — everything else stays closed regardless of what applications bind to</summary>

Docker and other services can bind to `0.0.0.0` and accidentally become internet-accessible if the firewall doesn't have explicit rules. This playbook derives UFW allow rules from the `public_ports` list in `docker_projects[]` — the firewall configuration is the single source of truth for internet exposure, not the application's bind address. A service that binds to a public port not in this list stays unreachable.

</details>

<details>
<summary><strong>Peer-to-peer port restriction</strong> &mdash; Internal service ports are reachable only from explicitly listed peer IP addresses</summary>

Some inter-service ports (replication, cluster communication, admin APIs) should be accessible from sibling servers but not from the open internet. The `peer_ports` field in `docker_projects[]` generates UFW rules that allow a given port from specific source IPs only. A database replication port open to a known peer is a very different risk profile from the same port open to `0.0.0.0`.

</details>

<details>
<summary><strong>Explicit port blocking</strong> &mdash; Ports in ufw_blocked_ports receive explicit DENY rules so Docker can never accidentally publish them</summary>

Docker manipulates iptables directly to publish container ports, bypassing UFW's rules. A port in `ufw_blocked_ports` gets an explicit `DENY` rule in the UFW `before` chain — evaluated before Docker's NAT rules. This is the correct way to prevent Docker from accidentally opening a port you intend to keep closed, because Docker's iptables rules cannot override rules in the `ufw-before-forward` chain.

</details>

<details>
<summary><strong>Egress filtering (optional)</strong> &mdash; Changes outbound default to deny-all and allows only whitelisted destinations, containing the blast radius of a compromised host</summary>

With default-allow outbound, a compromised host can immediately call back to an attacker's command-and-control server, exfiltrate data to any destination, or scan the internal network. With `egress_filtering_enabled: true`, the playbook generates explicit allow rules for known-good destinations (DNS resolvers, NTP servers, package repositories, SMTP relay, and any enabled service's endpoints). A compromised host cannot initiate arbitrary outbound connections.

</details>

<details>
<summary><strong>Container egress restriction</strong> &mdash; Limits what external destinations each Docker container can reach via dedicated iptables rules</summary>

Docker containers run with outbound network access by default. The `egress_ports` field on each `docker_projects[]` entry generates rules in the `DOCKER-USER` iptables chain (evaluated before Docker's own NAT rules) that restrict what ports and protocols each project's containers can use. A web application container that only needs to reach a database and an SMTP relay should not be able to initiate connections to arbitrary internet addresses.

</details>

<details>
<summary><strong>UFW logging enabled</strong> &mdash; Records blocked packets to the kernel log so port-scan detection can analyze them</summary>

UFW logging writes a `[UFW BLOCK]` line to the kernel log for every dropped packet. By itself this is just visibility. In combination with PSAD (which reads these lines and scores them for scan patterns), it becomes active port-scan detection. Without UFW logging, PSAD has no data to work with. Logging is set to "low" (only blocked traffic, not allowed traffic) to avoid filling disks during normal operation.

</details>

---

### Audit logging

<details>
<summary><strong>Identity file monitoring</strong> &mdash; Records every write to /etc/passwd, /etc/shadow, /etc/group so unauthorized account changes are captured immediately</summary>

Adding a new user, changing a password, or modifying group membership are all standard steps in establishing persistence after a system compromise. The audit subsystem watches these files with `-p wa` (write and attribute-change) rules. Any modification generates an audit event with the PID, UID, timestamp, and syscall that caused the change — even if the attacker tries to cover their tracks by deleting shell history afterward.

</details>

<details>
<summary><strong>Privilege escalation logging</strong> &mdash; Logs every sudo and su invocation, including failures, to provide a complete record of who accessed root and when</summary>

Failed sudo attempts are as forensically useful as successes — they indicate someone tested their access or tried an unauthorized elevation. The audit rules watch the `sudo` and `su` binaries for execution (`-p x`) so every invocation is recorded at the kernel level, independent of syslog. Because auditd runs in the kernel and writes directly to `/var/log/audit/`, it cannot be silenced by a compromised syslog daemon.

</details>

<details>
<summary><strong>Root command timeline</strong> &mdash; Logs every command executed as root at the syscall level, creating a forensic record that survives shell history deletion</summary>

Shell history can be cleared with `history -c` or by setting `HISTSIZE=0`. Audit rules that log every `execve()` by `euid=0` cannot be cleared without a reboot (and then only if `auditd` was running). After a compromise, investigators can reconstruct exactly which commands the attacker ran as root, in what order, and with what arguments — even if every log file on disk was wiped.

</details>

<details>
<summary><strong>SSH and sudoers file monitoring</strong> &mdash; Records modifications to SSH config and sudo rules, which are primary targets for establishing persistent backdoor access</summary>

Attackers who gain temporary root access commonly add a backdoor by modifying `/etc/ssh/sshd_config` (enabling password auth or adding `AuthorizedKeysFile`), dropping a file in `/etc/sudoers.d/` (granting a service account sudo), or modifying `/etc/ssh/authorized_keys` globally. Audit watches on these paths mean any such modification is recorded with a kernel timestamp that cannot be altered after the fact.

</details>

<details>
<summary><strong>Authorized key injection detection</strong> &mdash; Watches all authorized_keys files for additions, which is the most common method of establishing persistent SSH access</summary>

After gaining initial access, attackers almost universally add their own SSH public key to `~/.ssh/authorized_keys` to ensure they can return even if the initial exploit is patched. Audit watches on all users' `.ssh/` directories record any write to `authorized_keys`, including the process that performed the write and the UID it ran as. This often reveals the persistence attempt within seconds of it occurring.

</details>

<details>
<summary><strong>Cron and systemd timer monitoring</strong> &mdash; Logs all changes to cron files and systemd timer units, which are the most common locations for attacker persistence</summary>

A cron job or systemd timer that runs every minute can maintain attacker access even through reboots and user-level remediation. This is such a common persistence technique that it appears in virtually every post-exploitation framework. Audit rules watch `/etc/cron*`, `/var/spool/cron/`, `/etc/systemd/system/`, and related paths. A new file in any of these locations generates an audit event with the full path and creating process.

</details>

<details>
<summary><strong>Kernel module loading monitoring</strong> &mdash; Records insmod, modprobe, and the underlying kernel syscalls so rootkit installation is captured at the lowest level</summary>

A rootkit that loads as a kernel module can hide itself from all userspace tools — ps, ls, netstat, and even auditd itself. But the module loading syscalls (`init_module`, `finit_module`) happen before the rootkit can hide, and they are logged by auditd before any module code runs. These records, forwarded to a remote log server, capture rootkit installation even if the attacker subsequently hides the module from local inspection.

</details>

<details>
<summary><strong>File deletion monitoring by privileged users</strong> &mdash; Logs file deletions by admins and root, capturing attacker cleanup activity after a compromise</summary>

After completing an attack, adversaries try to erase evidence by deleting downloaded tools, clearing logs, and removing modified files. Audit rules logging `unlink`, `unlinkat`, `rename`, and `renameat` syscalls by users with `auid>=1000` (interactive users) and `auid=0` (root) capture this cleanup activity. The record shows what was deleted and when — often the most useful signal in forensic investigations.

</details>

<details>
<summary><strong>Container runtime monitoring (mode-aware)</strong> &mdash; On Compose hosts watches docker.sock and config; on K8s nodes watches containerd.sock, cluster PKI, and etcd data</summary>

The privileged interface for each container mode is different. On a Compose host, `docker.sock` grants root-equivalent access to every container. On a Kubernetes node, `containerd.sock` is the equivalent, and `/etc/kubernetes/` holds the cluster's TLS certificates and kubeconfigs — modification of which is equivalent to full cluster takeover. The audit rules are rendered at deploy time to match the actual container mode, watching the right paths without generating noise from paths that don't exist.

</details>

<details>
<summary><strong>Audit rule immutability (-e 2)</strong> &mdash; Locks the audit ruleset after loading so disabling auditing requires a reboot, which itself generates an audit record</summary>

`auditctl -e 2` puts the audit system in immutable mode: the rules cannot be modified while the kernel is running, not even by root. An attacker who gains root cannot silence the audit trail without rebooting — and a reboot is itself a highly visible event. The immutability flag is the last line in the rules file so it only takes effect after all rules are loaded successfully.

</details>

---

### Intrusion detection

<details>
<summary><strong>fail2ban SSH brute-force banning</strong> &mdash; Watches auth logs and inserts firewall rules after repeated failed attempts to stop credential-stuffing attacks</summary>

Brute-force and credential-stuffing attacks rely on being able to make thousands of attempts without consequences. fail2ban watches `/var/log/auth.log` (or `/var/log/secure` on RHEL) and inserts an iptables `DROP` rule for any source IP that triggers more than `fail2ban_maxretry` failures within `fail2ban_findtime` seconds. The default ban lasts 24 hours. Digest emails batch ban events to avoid notification flood during large bot surges.

</details>

<details>
<summary><strong>Snort network intrusion detection</strong> &mdash; Performs deep-packet inspection to detect malware C2 callbacks, known exploits, and reconnaissance traffic in real time</summary>

fail2ban and CrowdSec detect attacks by looking at auth logs — they see the result of a network connection but not the content. Snort intercepts raw network packets and matches them against a signature database of known attack patterns: specific byte sequences used by malware command-and-control protocols, exploitation attempts against specific CVEs, reconnaissance tool fingerprints, and more. It alerts on traffic that looks malicious regardless of whether authentication was attempted.

</details>

<details>
<summary><strong>PSAD port-scan detection and auto-blocking</strong> &mdash; Reads UFW drop logs and automatically blocks IPs that are actively scanning for open ports</summary>

Port scanning is typically the first step in a targeted attack — the attacker probes which services are running before choosing an exploit. PSAD reads the `[UFW BLOCK]` entries that the firewall writes for every dropped packet, scores them by pattern and volume (distributed scans, specific dangerous port combinations), and automatically inserts iptables `DROP` rules for confirmed scanners. This works entirely from existing firewall logs — no additional packet capture overhead.

</details>

<details>
<summary><strong>CrowdSec collaborative IDS with firewall bouncer</strong> &mdash; Detects behavioral attack patterns and enforces bans at the firewall level, with optional community threat-intel feed</summary>

CrowdSec is a modern successor to fail2ban that watches multiple log sources simultaneously (SSH auth, web access, iptables drops) and uses behavioral heuristics rather than simple threshold counting — it can detect a distributed brute-force attack that stays below per-IP thresholds by correlating patterns across sources. The firewall bouncer enforces detected-attacker IPs as iptables DROP rules. Optional enrollment in the CrowdSec Console pre-bans IPs already known to the community before they probe your server.

</details>

---

### Runtime security

<details>
<summary><strong>Falco eBPF runtime monitoring</strong> &mdash; Watches every kernel system call in real time and alerts on behavior that indicates post-compromise activity inside containers or on the host</summary>

Falco attaches a CO-RE eBPF probe to the kernel that intercepts every system call made by every process on the host. The built-in ruleset includes hundreds of behavioral patterns that indicate post-exploitation: a shell spawned inside a container, a process reading `/etc/shadow`, a container mounting the host filesystem, `kubectl exec` into a production pod, or a process establishing an outbound connection to an unexpected IP. Unlike signature-based tools that look at file content, Falco sees what processes *do* — making it effective against novel malware.

</details>

<details>
<summary><strong>Container escape detection</strong> &mdash; Falco's built-in rules alert when a container process attempts to access host resources it should not be able to reach</summary>

Container escapes — where code running inside a container gains access to the host OS — are among the most severe vulnerabilities in containerized environments. Falco detects the syscall patterns that container escape techniques use: mounting host paths, accessing `/proc/self/exe` to overwrite the host binary, using `nsenter` or `unshare`, creating device files, or writing to host-owned directories. The detection fires in real time, before the escape is complete in many cases.

</details>

---

### File integrity and malware detection

<details>
<summary><strong>AIDE cryptographic file integrity monitoring</strong> &mdash; Hashes every system binary and config file on first install; daily checks alert if anything changes unexpectedly</summary>

An attacker who gains root access will often modify system binaries (`/bin/ls`, `/usr/sbin/sshd`) or config files to maintain access or hide their presence. AIDE (Advanced Intrusion Detection Environment) builds a database of cryptographic hashes for monitored paths on first run, then compares actual file state against that baseline daily. Any change — including permission changes, file size changes, or content changes — is reported. The database itself is stored with restricted permissions so it cannot be updated without root access.

</details>

<details>
<summary><strong>rkhunter and chkrootkit rootkit scanning</strong> &mdash; Two independent scanners check for rootkit signatures, hidden processes, and suspicious kernel modules weekly</summary>

Rootkits are attacker tools that modify the OS to hide their presence — replacing `ps` with a version that omits attacker processes, loading kernel modules that intercept syscalls, creating hidden network listeners. Both rkhunter and chkrootkit maintain signature databases of known rootkits and check for behavioral indicators like SUID root binaries in unusual locations, discrepancies between `/proc` and the `ps` binary's view of running processes, and suspicious strings in the kernel module list. Using two independent tools with different codebases reduces the chance of a rootkit defeating both.

</details>

<details>
<summary><strong>ClamAV malware scanning</strong> &mdash; Weekly full-system scan against a broad malware signature database, updated daily</summary>

While primarily known as an email gateway scanner, ClamAV maintains signatures for a broad range of malware including Linux ELF binaries, web shells, and malicious scripts that are commonly dropped after a server compromise. Weekly scans cover user home directories, web roots, and temporary directories — the locations where attackers most commonly drop tools. The database is updated daily via `freshclam` to stay current with newly-discovered malware.

</details>

<details>
<summary><strong>Lynis CIS benchmark compliance audit</strong> &mdash; Monthly audit of host configuration against CIS hardening recommendations, surfacing gaps in the security posture</summary>

Lynis tests several hundred configuration checks derived from the CIS (Center for Internet Security) Benchmark for Linux — checking sysctl settings, file permissions, service configurations, package states, and more. It produces a scored report highlighting findings and recommendations. Running it monthly catches configuration drift (a package update that re-enables a disabled service, a manual change that introduced a permission weakness) before an attacker does.

</details>

<details>
<summary><strong>kube-bench Kubernetes CIS benchmark audit</strong> &mdash; Monthly audit of Kubernetes node configuration against the CIS Kubernetes Benchmark (Kubernetes nodes only)</summary>

kube-bench is to Kubernetes what Lynis is to Linux: it checks the configuration of kubelet, the API server, etcd, the controller manager, and the scheduler against the CIS Kubernetes Benchmark. It verifies that insecure defaults have been overridden — anonymous authentication disabled, audit logging enabled, etcd peer TLS enforced, pod security admission configured, and more. Runs monthly on the 15th, separate from the Lynis schedule to spread I/O load.

</details>

---

### Container and workload security

<details>
<summary><strong>Docker daemon hardening</strong> &mdash; Enables no-new-privileges, disables inter-container communication, and sets resource limits in daemon.json</summary>

Docker's default configuration is permissive for developer convenience. This playbook configures `daemon.json` to enable `no-new-privileges` (containers cannot gain capabilities beyond what they start with), disable `icc` (inter-container communication requires explicit network configuration, preventing containers from reaching each other by default), disable the userland proxy (uses iptables directly, smaller attack surface), and set a file-descriptor ulimit. These are host-level defaults that apply to every container even if the Compose file doesn't specify them.

</details>

<details>
<summary><strong>Weekly SBOM CVE scan — running Docker containers</strong> &mdash; Generates a software bill of materials for each running container and scans for known vulnerabilities weekly</summary>

Trivy generates a CycloneDX SBOM (Software Bill of Materials) from each running container's image layer database and scans it against distro-specific vulnerability data (Debian Security Tracker, RHEL OVAL, Ubuntu Security Notices). Using running containers rather than all pulled images means only actively-exposed workloads are scanned — a stopped container is not a live risk. The scan uses distro OVAL data to avoid false positives from packages where the distribution has backported a fix without changing the version number.

</details>

<details>
<summary><strong>Weekly SBOM CVE scan — Kubernetes cluster workloads</strong> &mdash; Uses trivy k8s to scan every pod across the entire cluster via the Kubernetes API from a single control-plane node</summary>

On Kubernetes nodes, `docker ps` returns nothing because Docker is not the container runtime — containerd is. `trivy k8s cluster` uses the Kubernetes API to enumerate all running pods across all namespaces, identifies the unique images in use, scans each against the CVE database, and reports findings grouped by namespace/deployment/pod. A single invocation covers the whole cluster. Worker nodes without a kubeconfig skip the scan cleanly; control-plane nodes run it for the entire cluster.

</details>

<details>
<summary><strong>CRITICAL/HIGH CVE immediate alert</strong> &mdash; Emails and fires a webhook the moment a critical or high-severity CVE is found in any installed package or container image</summary>

Not all CVEs require the same urgency. CRITICAL (CVSS 9.0–10.0) and HIGH (CVSS 7.0–8.9) vulnerabilities in production software typically have exploits available within days of disclosure. The scan script sends an immediate email and (if configured) a webhook notification to Slack/Discord the moment any of these are found, distinct from the weekly digest. A deduplication hash prevents the same finding from firing an alert every week — you hear about new findings, not repeated ones.

</details>

---

### Host intrusion detection and SIEM agent *(optional)*

<details>
<summary><strong>Wazuh HIDS agent enrollment</strong> &mdash; Connects each host to a central Wazuh manager for cross-host security event correlation and centralized log retention</summary>

Wazuh is an open-source host-based intrusion detection system (HIDS) and SIEM agent. Each managed host runs a lightweight agent that enrolls with the manager automatically on first start using a pre-shared enrollment password. The manager correlates events across all connected hosts — detecting lateral movement patterns (a brute-force attempt against host A followed by a successful login to host B from the same IP) that per-host tools miss.

</details>

<details>
<summary><strong>Wazuh realtime file integrity monitoring</strong> &mdash; Watches high-value directories with inotify for instant alerts on changes, without waiting for the next scheduled scan</summary>

The Wazuh agent's FIM module watches `/etc/ssh`, `/etc/sudoers.d`, `/etc/pam.d`, and `/etc/sudoers` with realtime inotify monitoring — any write to these paths fires an alert to the manager within seconds, independent of the 12-hour full scan cycle. On Kubernetes nodes, `/etc/kubernetes/`, `/var/lib/kubelet/pki/`, and `/etc/containerd/` are added as realtime targets because certificate or kubeconfig changes are cluster-level security events that demand immediate attention.

</details>

<details>
<summary><strong>Centralized authentication and audit log forwarding</strong> &mdash; Streams SSH, sudo, PAM, and auditd events to the Wazuh manager for long-term retention and compliance reporting</summary>

Local logs can be deleted by an attacker with root access. Wazuh forwards authentication events, sudo logs, PAM events, and auditd records to the central manager in real time. The manager stores them independently of the source host — even a fully-compromised and wiped host leaves its security events in the manager's database. This satisfies the "log integrity" requirement of PCI-DSS 10.5 and similar frameworks.

</details>

<details>
<summary><strong>Active response disabled by default</strong> &mdash; Automated remediation is off to prevent false positives from locking out administrators</summary>

Wazuh's active response feature can automatically block IPs, kill processes, or run scripts in response to detected threats. This is disabled by default because a misconfigured rule or a false positive during a legitimate maintenance window can lock administrators out of their own servers. CrowdSec and fail2ban (always-on roles) handle automated blocking. Active response can be enabled selectively once you have tuned the Wazuh ruleset for your environment.

</details>

---

### Logging and alerting

<details>
<summary><strong>Remote syslog over TLS</strong> &mdash; Forwards security logs to a remote server so an attacker who compromises the host cannot delete the evidence</summary>

The most common post-compromise cleanup step is deleting or truncating log files on the compromised host. Remote syslog defeats this: events are forwarded to a separate server in real time, before any local cleanup can occur. TLS encryption prevents interception in transit. The syslog-ng client queues up to 256 MB of logs to disk when the remote server is unreachable, ensuring no events are lost during network outages or server restarts.

</details>

<details>
<summary><strong>Logwatch daily email digest</strong> &mdash; Emails a morning summary of auth failures, cron events, and disk usage so administrators maintain daily situational awareness</summary>

Security is as much about routine visibility as incident response. Logwatch parses the previous day's logs and emails a structured summary: SSH login failures and successes, cron job outcomes, disk utilization, package updates, and service start/stop events. Arriving before business hours, it creates a daily habit of reviewing system health even when nothing is actively wrong — making anomalies stand out against the established baseline.

</details>

<details>
<summary><strong>One year of local log retention</strong> &mdash; Retains 52 weekly log rotations locally to satisfy audit and compliance requirements</summary>

Many security frameworks (PCI-DSS 10.7, HIPAA) require 12 months of log retention. Logrotate is configured for weekly rotation with 52 historical copies, compressed to minimize disk use. Combined with remote syslog forwarding, logs exist in at least two independent locations for the full retention period — satisfying both the retention requirement and the integrity requirement.

</details>

<details>
<summary><strong>Nullmailer outbound SMTP relay</strong> &mdash; Routes all local alert mail through an external provider so alerts survive a local mail-server compromise or outage</summary>

Many security tools (auditd, AIDE, fail2ban, cron) deliver alerts by sending local email to root. Without an outbound SMTP relay, this mail never leaves the server. Nullmailer forwards all local mail to a configured SMTP provider (Gmail, Mailgun, Proton Mail Bridge, or any SMTP server), with disk queuing for retry when the provider is temporarily unreachable. Alerts route through an external channel that the compromised host cannot intercept.

</details>

<details>
<summary><strong>Webhook alerts to Slack, Discord, or Mattermost</strong> &mdash; Delivers real-time security event notifications to team chat alongside email</summary>

Email is reliable but often slow to notice. Webhook alerts to a dedicated `#security-alerts` channel provide near-instant visibility into critical events — fail2ban bans, CrowdSec detections, Falco runtime alerts, and CVE scan findings. syslog-ng routes `daemon.crit` and `daemon.warn` events from security tools to webhook endpoints. Alert grouping batches rapid-fire events (such as a bot surge triggering dozens of bans in seconds) into 2-minute windows to prevent notification fatigue.

</details>

---

### Optional: VPN and private access

<details>
<summary><strong>WireGuard mesh VPN</strong> &mdash; Creates encrypted tunnels between all hosts so internal services never need to be exposed to the internet</summary>

Services that only need to communicate with sibling servers (databases, internal APIs, replication ports) should never be reachable from the public internet, even with authentication. WireGuard creates a private encrypted network between all hosts in the inventory, using Curve25519 for key exchange and ChaCha20-Poly1305 for data encryption. Peer public keys are exchanged automatically via Ansible hostvars — no manual key distribution. Internal services bind to WireGuard addresses and are unreachable from outside the mesh.

</details>

<details>
<summary><strong>Tailscale / Headscale mesh VPN</strong> &mdash; Alternative mesh VPN with automatic NAT traversal; Headscale option keeps the coordination server self-hosted</summary>

WireGuard requires static IPs or DDNS because peers need to know each other's addresses. Tailscale's coordination layer handles dynamic addressing and NAT traversal automatically, making it practical for servers without fixed IPs or behind firewalls. The `headscale_control_url` option routes coordination through a self-hosted Headscale server instead of Tailscale's proprietary SaaS, eliminating the external cloud dependency while keeping the convenience of automatic NAT traversal.

</details>

<details>
<summary><strong>Port knocking SSH pre-authorization</strong> &mdash; Keeps the SSH port invisible to internet scanners until an administrator sends the correct knock sequence</summary>

Port scanners continuously probe the internet for open SSH ports to target for brute-force attacks. Port knocking keeps the SSH port closed in UFW by default — it only opens for a specific source IP for 30 seconds after that IP sends TCP connections to three secret ports in the correct sequence within a 15-second window. Automated scanners never see an open port. Port knocking is not a replacement for SSH key authentication and 2FA — it is an additional obscurity layer that reduces scanner noise.

</details>
