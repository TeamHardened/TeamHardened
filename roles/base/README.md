# Role: base

![Layer: host](../../docs/diagrams/layer-host.svg)

## In one sentence

The base role makes the operating system itself harder to abuse before anything else is installed: it removes what a server does not need, sets the kernel to resist common attacks, keeps every installed program patched, and gives every later role one way to raise an alert.

**Assumes:** [attack surfaces](../../README.md#attack-surfaces) and [patching](../../README.md#patching-and-updates). **Builds on:** nothing; it runs first, and every later role relies on it.

## Concepts

### A smaller target

Every installed program and every running service is something an attacker can try. The base role removes tools that send passwords in clear text (`telnet`, `ftp`, `rsh`, NIS), stops services a server rarely needs (printing, network discovery, NFS, crash-dump capture) and masks them, so nothing can start them again, and mounts the shared-memory directory `/dev/shm` so nothing can run from it, a favourite place to drop malware. Only root can schedule jobs with cron or at, or read the jobs cron runs, so an account cannot leave a job behind to come back with, or study when root's scripts run; Ctrl-Alt-Del at a console no longer reboots the server; and each admin's home directory is for its owner alone.

### Kernel settings

<details>
<summary>What the kernel settings change</summary>

The kernel settings fall into three groups. Local exploits are made harder to aim: memory addresses are randomized, kernel pointers are hidden, the kernel log is for root only, ptrace and performance counters are restricted, and unprivileged BPF is off. Network tricks are refused: packets with spoofed sources are dropped, ICMP redirects are ignored, source routing is refused, broadcast pings are ignored, and SYN cookies resist SYN floods. Leaks and misuse are blocked: no core dumps, in four layers; nothing runs from /dev/shm; hard and symbolic links are protected; the SysRq key is off; and martian packets are logged.

</details>

![What the kernel settings change](diagrams/kernel.svg)

The Linux kernel has hundreds of switches (*sysctls*) whose defaults favour compatibility over safety. This role turns nearly forty of them towards safety, in three groups:

- **Local exploits** become harder to aim. An attacker who can already run a program cannot easily learn where the kernel's code and data are in memory, inspect other processes, load programs into the kernel, or use the kernel features that make races easy to win (userfaultfd) or that most filters and audit rules do not see (io_uring, off for every process); and one who became root cannot swap in a kernel of their own (kexec).
- **Network tricks** are refused: forged source addresses, redirections from other machines and floods of half-open connections.
- **Leaks and misuse** are blocked: a crashing program cannot write its memory (possibly holding keys and passwords) to disk.

Each can be changed on its own, by the kernel's own name, in `sysctl` (`kernel.sysrq: 176`); every run warns about each one a deployment turns down.

### SELinux or AppArmor, always enforcing

Ordinary file permissions stop nothing that runs as root. *Mandatory access control* does: SELinux (Rocky, AlmaLinux, openSUSE) or AppArmor (Debian, Ubuntu) confines each program to what it needs, root's included, so a broken-into service or container cannot reach the rest of the host. Several roles rely on it (the projects' container isolation, the labels on their files). It can stop enforcing without anyone noticing: SELinux in *permissive* mode still logs, refuses nothing, and everything keeps working. So the run [stops on a host where it does not enforce](tasks/mac.yml#L2 "§doc base.mac"), before changing anything, and says how to switch it back on safely. It does not switch it on itself: SELinux turned straight from disabled to enforcing, on files that were never labelled, can leave a host that no longer boots. Between runs, a [daily check](templates/mac-check.j2#L6 "§doc base.mac-check") raises an alert if it stops enforcing. [`base_mac_enforcing_required: false`](defaults/main.yml#L270 "§doc base.mac-setting") lets the run continue on such a host, with a warning every time.

### Kernel modules that never load

Much of the kernel is in modules, loaded when first needed, and the kernel decides that something is needed when any account asks: opening a socket of a network protocol loads its module, mounting an image loads its filesystem's driver. So code that almost nobody uses, and few people review, is within reach of every local account and every container. Many kernel privilege escalations started in exactly such modules (the DCCP, RDS and TIPC protocols, old filesystems). The role [refuses them](tasks/modprobe.yml#L2 "§doc base.module-blocklist"): every attempt to load one fails. The list covers filesystems of old systems and optical discs, rarely used network protocols, kernel code behind recent root exploits that a server does not need (IPsec, the kernel's cryptography for programs, packet-rewriting rules), and hardware a server in a data centre or a VM does not have (Bluetooth, FireWire, Thunderbolt, USB disks); each is named with what it is in `/etc/modprobe.d/00-teamhardened-blocklist.conf`. A host that needs one, such as a physical server that backs up to a USB disk or a host with an IPsec tunnel of its own, [allows it by name](defaults/main.yml#L152 "§doc base.module-blocklist-setting"), and every run says so. A host with the [strongswan](../strongswan/README.md) role may load IPsec's without being told.

### Programs that run as root for anyone

A few programs must do something an ordinary account may not: `passwd` writes the password file, `sudo` starts commands as root. They are installed *setuid* (or *setgid*): whoever starts them, they run with their owner's rights, root's. Each one is a door from an ordinary account to root through any bug in it: pkexec's PwnKit gave root to every local user on almost every Linux system for twelve years before anyone noticed. Distributions install more of them than a server needs, for desktops and shared machines: changing your own full name or shell, mounting a USB stick, joining a group with a group password. The role [takes the extra rights away](tasks/setuid.yml#L2 "§doc base.setuid") from those ([the list, with what each is for](vars/main.yml#L82 "§doc base.setuid-list")); root runs them as before. `sudo`, `su`, `passwd` and the few others accounts here use keep theirs. A package update would put the bit back, so each distribution is made to keep it off its own way (dpkg on Debian and Ubuntu, its permissions file on openSUSE, a dnf hook on Rocky and AlmaLinux). A host that needs one of them [keeps it by name](defaults/main.yml#L282 "§doc base.setuid-setting"), and every run says so.

### User namespaces for root alone

A *user namespace* lets an ordinary account be "root" over its own private copy of parts of the kernel: its own network stack, its own mounts. Rootless containers are built on them. But it also puts kernel code that is otherwise root's alone within reach of every account, and a large share of recent local privilege escalations started exactly there (in netfilter and overlayfs, for example). On a host that runs no rootless container engine (`container_platform: docker_root` or `kubernetes`) and no desktop, no ordinary account needs them, so [only root may create them](templates/sysctl-hardening.conf.j2#L236 "§doc base.sysctl-userns"):

- **Debian:** its kernel's own switch (`kernel.unprivileged_userns_clone`), which leaves root's container engines and systemd's sandboxing alone.
- **Ubuntu:** AppArmor already restricts them on every host, so an ordinary program gets a user namespace without the rights that make it dangerous, and the container engines' AppArmor profiles allow what they need. The role writes the setting so nothing loosens it.
- **Rocky, AlmaLinux and openSUSE:** left open. Their only switch (`user.max_user_namespaces`) stops root as well: systemd services sandboxed with `PrivateUsers=` (such as `irqbalance`) then fail to start.

Hosts with a rootless engine (`podman` or `docker`, the monitoring server's included) keep them for the projects' accounts, which are confined by their own UID ranges and the firewall instead. [`base_user_namespaces_restricted`](defaults/main.yml#L293 "§doc base.userns-setting") decides otherwise.

### Kernel boot options

A few of the kernel's defences can only be chosen when it starts, so they go on its command line, the options the boot loader hands it. The role [adds them](tasks/kernel_cmdline.yml#L2 "§doc base.kernel-cmdline") to GRUB's settings beside the host's own, and each distribution's tool writes them into every boot entry, the ones for future kernels too ([the list, with what each defends against](vars/main.yml#L150 "§doc base.kernel-cmdline-list")):

- **Audit from the start:** processes started before auditd are audited too, and records are not lost while it starts.
- **Kernel memory harder to exploit:** each kind of object in its own cache, memory wiped when it is handed out and when it is freed, pages and stack offsets in random order, no fixed-address vsyscall page, and no debugfs.
- **Only signed modules:** the kernel [loads only modules the distribution signed](tasks/kernel_cmdline.yml#L41 "§doc base.module-signatures"). A rootkit is most often a kernel module, and one built by an attacker is unsigned. Hosts with Secure Boot already work this way; this brings it to those without, such as most cloud VMs. The run stops on a host that has an unsigned module loaded now, rather than leave it unable to load it after the reboot.
- **No orders from the machine underneath:** systemd ignores the settings a hypervisor can hand it at boot, some of which are commands to run as root ([the hosting platform's ways in](#the-hosting-platforms-ways-in)).

The run never reboots: the options take effect at the next boot, which the reboot alert announces until then. [`base_kernel_boot_options_skipped`](defaults/main.yml#L200 "§doc base.kernel-cmdline-setting") leaves one out by name, and [`base_module_signatures_required`](defaults/main.yml#L210 "§doc base.module-signatures-setting") allows unsigned modules; every run warns about either. A host that does not boot with GRUB is told to add them by hand.

### No network before the real system

The *initramfs* is the small system the boot loader starts first: it finds the root disk, mounts it and hands over to the real system. Ubuntu builds a generic one with a network stack in it, so a second after the kernel starts, every network link takes a DHCP lease. That happens before the firewall exists, and whatever address the host is given later. A DHCP server that updates DNS (Active Directory's does) then points the host's name at an address the host gives up a few seconds later, on every boot. Debian, Rocky and openSUSE build theirs without a network.

Where the root disk is local, the role [leaves the network out](tasks/initramfs_network.yml#L2 "§doc base.initramfs-network"), from the next boot. It takes one precaution first. On a host whose installer wrote no network configuration of its own, such as a golden image, the links are configured in the real system by the file the initramfs left behind. Those links get the same DHCP configuration from [a file of their own](templates/networkd-dhcp-fallback.network.j2), so the host does not boot without a network. A host that needs the network to boot keeps it, with a note on every run. That covers a disk unlocked over the network (Tang, SSH), a root disk reached over the network (iSCSI, NFS, NVMe over TCP), and network options on the kernel's command line. [`base_initramfs_network_enabled`](defaults/main.yml#L221 "§doc base.initramfs-network-setting") keeps the distribution's initramfs as it is.

### A password for the boot menu

At GRUB's boot menu, anyone at the console can press `e` and add `init=/bin/sh` to the kernel's options: the server then starts a root shell with no password, before SSH, PAM or anything else the playbook set up. On a physical server, the console is anyone in the room, or anyone with the remote console of its management board (iLO, iDRAC, IPMI). With [`grub_password_enabled`](defaults/main.yml#L242 "§doc base.grub-password-setting"), GRUB [asks for a password](tasks/grub_password.yml#L2 "§doc base.grub-password") before an entry can be edited or its command line opened. Every Linux entry still boots without it, so the server restarts on its own. Recovery entries leave the menu, as some distributions' recovery mode opens a root shell without asking; with the password, you edit an entry instead. Before writing the menu, the run reads the one the scripts would write, and if any Linux entry in it would ask for the password at boot, it takes the password out again and stops.

One way past the menu is to make the start fail. When the root disk does not appear (someone unplugs it), the small system that starts first, the *initramfs*, opens a root shell at the console, with no password. With the boot password on, the role adds [boot options](vars/main.yml#L197 "§doc base.no-boot-shell") that restart the server instead, until the disk is back. To repair such a server, use a rescue system, or take the options out at the menu, with the password.

It is off by default: on a VM, whoever has the console can also read its disk from another machine. On a physical server, also give the firmware a password and let it boot only from the disk, or a USB stick starts past GRUB.

### USB devices nobody planned for

The kernel takes every USB device for what it claims to be. A memory stick or a cable that is really a keyboard types commands into an open console faster than anyone can watch; one that claims to be a network card can become the server's route. With [`usbguard_enabled`](defaults/main.yml#L256 "§doc base.usbguard-setting"), [USBGuard](tasks/usbguard.yml#L2 "§doc base.usbguard") allows the devices the server had when it was switched on and [blocks every other one](templates/usbguard-daemon.conf.j2#L5 "§doc base.usbguard-conf"): it stays plugged in, but no driver ever talks to it, and [an alert](templates/usbguard-alert.j2#L6 "§doc base.usbguard-alert") describes it. A device plugged in while the server was off is blocked and reported at the next boot.

It is off by default, as a VM has no USB port anyone can reach. Plug in the keyboard you would use at the console before the run that switches it on; one plugged in later is blocked too. To allow a device for good, find its number with `sudo usbguard list-devices --blocked`, then run `sudo usbguard allow-device -p <number>`.

### The hosting platform's ways in

A VM has doors that open from the outside, and none of them asks for an SSH key or a TOTP code. They exist so that a platform can set a server up and rescue it, and they work for anyone who gets an account on the hypervisor, a support tool at the hosting provider, or an admin's password for the provider's control panel:

- **Guest tools** run inside the VM as root and take orders from the hypervisor: QEMU's guest agent (Proxmox, Hetzner), VMware Tools, Hyper-V's file copy. They can run a command, write a file or set root's password. The role leaves the agent [a list of harmless commands](vars/main.yml#L241 "§doc base.platform-agent-commands") (the address the console shows, a clean shutdown, file systems frozen for a backup) and [switches the rest off](tasks/platform.yml#L2 "§doc base.platform").
- **cloud-init** reads the server's *user data* from the provider at every boot, and carries it out again when the provider says this is a new server. The role lets it [set up the network and grow the disk](tasks/platform.yml#L165 "§doc base.platform-cloud-init"), and nothing else, once the first boot is over.
- **systemd credentials** are settings handed over by whatever starts the machine, such as a line in the VM's definition. One can define a service, so a command run as root at the next boot. A [boot option](vars/main.yml#L150 "§doc base.kernel-cmdline-list") makes systemd ignore them.
- **A socket to sshd** that only the hypervisor sees, past the firewall: the [ssh role](../ssh/README.md#only-one-way-in) closes it.

The price is the provider's conveniences: "reset the root password" in the control panel, `qm guest exec` and Invoke-VMScript stop working. You log in over SSH, or boot the provider's rescue system. [`base_platform_commands_enabled`](defaults/main.yml#L138 "§doc base.platform-setting") allows it all again, with a warning on every run.

None of this makes the platform harmless. Whoever controls the hypervisor itself can read the VM's memory and its unencrypted disk, and change the disk while the VM is off. What the role takes away is the quick and quiet way in: a button, with nothing in the server's own logs. For the rest, choose the provider with care, protect its account with two-factor authentication, and notice when a server goes down.

### An alert after every restart

To read or change a server's disk from outside, to boot it from another system or with other boot options, someone has to take it down first. The server cannot prevent that, and once it is back everything looks normal. A restart that nobody asked for is often the only sign. So after every start, [boot-check](templates/boot-check.j2#L6 "§doc base.boot-check") raises one alert that says when the server went down and came back, and how:

- **a notice** when it was shut down properly from inside and nothing changed: what you expect after your own reboot;
- **a warning** when it stopped without shutting down (a crash, a power cut, a reset), when the hypervisor's or the provider's console asked for the shutdown, when it started with boot options that are not in its own configuration, or when the machine, its firmware or its Secure Boot setting is not the one it was.

Someone who edits the disk and knows this check can remove its records too; the alert is a tripwire, not a proof. The other half is the [ids](../ids/README.md) role's file integrity checks, which compare the files themselves. [`base_boot_alert_enabled`](defaults/main.yml#L127 "§doc base.boot-alert-setting") switches the alert off for a host that is turned off and on all the time.

### Each account sees its own processes

Every running program has a directory in `/proc`, and by default any account can read most of it: which program it is, who started it, and its whole command line, where a careless script passes a password or a token. So the account of one project, or a project-admin, could watch everything else the server runs. The role [mounts `/proc` with `hidepid=invisible`](tasks/mounts.yml#L101 "§doc base.proc-hidepid"): each account sees only its own processes, in `ps`, `top` and anywhere else. Root sees everything, and so do the members of the `proc` group: the superusers, and the two system services that need it (systemd-logind, which keeps track of login sessions, and polkit). A project's account still sees its own containers. On openSUSE Leap, a host that runs Compose projects (`container_platform: podman` or `docker`) keeps `/proc` open, and every run says so: Leap's only rootless container runtime is runc, which looks for the account's systemd user manager through `/proc` and, under `hidepid`, starts no container. The other distributions run their projects on crun, which does not need to look (the [projects role](../projects/README.md#on-your-runtime)). [`proc_hidepid_enabled`](../common/defaults/main/users.yml#L83 "§doc base.proc-hidepid-setting") turns it off.

### /tmp in memory

`/tmp` is the one directory every account can write to, so it is where an attacker drops tools, and where programs forget files. The role makes it a file system in memory, with `nosuid` and `nodev` ([a systemd unit of its own](templates/tmp.mount.j2#L4 "§doc base.tmp-unit"), as each distribution ships a different one): a setuid program or a device file put there does not work, and it starts empty at every boot. It is not `noexec`: installers run scripts from `/tmp`, and whoever can write a file there can run it through an interpreter anyway. It takes memory only for what is stored in it, up to half ([`base_tmp_size`](defaults/main.yml#L166 "§doc base.tmp-setting")); large temporary files go to `/var/tmp`, which stays on disk. The change [takes effect at the next boot](tasks/mounts.yml#L212 "§doc base.tmp"), which the reboot alert announces: mounting it at once would hide the files that running programs have open there. A host whose `/etc/fstab` already gives `/tmp` its own file system keeps it.

### /var/tmp, /var/log and /home without setuid, devices or programs

`/var/tmp` is the other folder every account can write to, and unlike `/tmp` it stays on disk, so whatever an attacker leaves there survives a reboot. The role [mounts it onto itself](tasks/mounts.yml#L357 "§doc base.var-tmp") with `nodev`, `nosuid` and `noexec`: a device file put there does not open, a setuid program gives no rights, and a program put there does not run. A *bind mount* like this one shows the same folder a second time, at the same place, with options of its own. The options belong to the mount and not to the disk, so it needs no partition, and nothing moves. It takes effect at once, without a reboot.

`/var/tmp` can be `noexec` where `/tmp` is not: installers run their scripts from `/tmp`, while `/var/tmp` holds large files kept across reboots (Podman's copies of images), which are not run. `noexec` does not stop someone who runs a script through its interpreter (`sh file`), but a program dropped there no longer runs as it is. A program that must run something from `/var/tmp` fails with "Permission denied": take `noexec` out of [`base_var_tmp_options`](defaults/main.yml#L178 "§doc base.var-tmp-setting"), or empty the list to leave `/var/tmp` as the distribution has it. `/var/log` gets the same three options ([`base_var_log_options`](defaults/main.yml#L178 "§doc base.var-tmp-setting")): services running as root write it from what others send them, and nothing there is a device or a program to run. `/home`, the admins' homes, gets `nodev` and `nosuid` (`base_home_options`), not `noexec`: admins run their own scripts.

Each bind mount is *recursive* (`rbind`): what is already mounted below the folder stays visible through it. A plain bind mount of `/var/log` would cover the audit volume at `/var/log/audit`, and auditd would go on writing to `/` unseen. A folder that `/etc/fstab` already gives a file system of its own (a partition the installer made, openSUSE's `/home` subvolume) is not bind-mounted: the options it lacks are added to its own line, which keeps everything else, and it is remounted with them. An option already on that line is never taken away, even when the setting leaves it out: an admin may have put it there.

### Separate volumes for what can fill the disk

When one file system holds everything, one full disk stops everything. A project that fills its storage with images or uploads, or a flood of audit records, leaves syslog-ng, auditd and Postfix nowhere to write. An attacker who can fill the disk can stop auditd from recording what they do next. Older hardening guides answer with a partition for each of `/var`, `/var/log`, `/home` and more. Most of their other reasons no longer need partitions: the kernel's `fs.protected_*` settings stop the old hard-link tricks, and mount options work on [bind mounts](#vartmp-varlog-and-home-without-setuid-devices-or-programs) and memory file systems alike. Keeping one area from filling another still needs a file system of its own.

So the role gives the two things that grow from what others send a host their own LVM volumes ([how](tasks/storage.yml#L47 "§doc base.storage")):

- **`/var/log/audit`**, 5 GiB by default, `nodev,nosuid,noexec`. auditd keeps up to 80% of it as history, where it keeps 20% of a disk it shares with everything else ([the auditd role](../auditd/README.md#sizing-the-log)).
- **The container storage**: the project accounts' homes on a Compose host (with the image archives handed to them, in `.images`), `/var/lib/docker` under `docker_root`, `/var/lib/containerd` on a Kubernetes node. `nodev` only, because every container's programs run from it. It gets what is left after the audit volume and a reserve.

*LVM* (the Logical Volume Manager) pools disks and partitions into a *volume group* and hands out *volumes* from it, each of which holds a file system like a partition does. Unlike a partition, a volume can grow while it is mounted. 20% of the pool stays unallocated as the *reserve* (`storage_reserve_percent`): room to grow into without a larger disk, and room the audit volume can always take.

The space has to be there already: no file system on `/` is ever shrunk, because XFS (Rocky's) cannot shrink and ext4 only while unmounted. The role uses, in this order, a whole disk named in `storage_disk` (only while it is empty), free space in the root's LVM volume group, or space after the root disk's last partition (a clone grown larger than its template, a disk the provider enlarged), which becomes a partition of its own. The golden images' installers leave that free space on purpose ([The disk](../../packer/README.md#the-disk-a-root-of-fixed-size-the-rest-left-free)), and the image's build makes no volumes, so each server makes its own, sized for its own disk. A host with none of these keeps one file system, and every run says so; it never stops the run. Neither does a container folder that already holds data on `/`: the run says how to move it.

**Installing by hand.** Leave the space unallocated in the installer. The container volume gets what is left after the reserve and the audit volume, and stays on `/` with less than 10 GiB (`storage_containers_min_gb`), so with the defaults at least 19 GiB must stay free (0.8 × 19 − 5 ≈ 10). The root needs about 16 GiB: the system and its packages, a year of logs, and the scanners' databases. A website or a monitoring server puts its images and data in the container volume, not on the root. So give the root 16–20 GiB and leave the rest free, which needs a disk of 40 GiB or more. Ubuntu's guided install with LVM gives its root volume (`ubuntu-lv`) half the disk: on the *Storage configuration* screen, edit `ubuntu-lv` and set its size. Rocky's and openSUSE's custom partitioning screens can likewise leave space free in the volume group.

Each volume grows, while mounted, when its size setting is raised and the playbook runs. The container storage at `auto` grows by itself on the next run once the disk is larger. A volume never shrinks: a smaller size stops the run. The [disk space alert](templates/disk-space-alert.sh.j2#L6 "§doc base.disk-alert") watches both, and names the setting to raise. [`storage_layout: single`](../common/defaults/main/storage.yml#L12 "§doc storage.settings") leaves the disk as the distribution installed it.

**The CIS layout.** The CIS benchmark asks for more: `/var`, `/var/tmp`, `/var/log`, `/var/log/audit` and `/home` each on a file system of its own, so a full package cache, a runaway log or an admin's download fills only its own, each mounted with the options that suit what it holds (`/var` and `/home` `nodev,nosuid`; `/var/tmp` and `/var/log` `nodev,nosuid,noexec`). [`storage_layout: cis`](../common/defaults/main/storage.yml#L12 "§doc storage.settings") gives a host that layout, with the container storage's volume as above. `/var` holds what the running system has open, so it cannot be moved onto a volume later: only the installer can lay it out, and only the golden images' cis installers do ([The disk](../../packer/README.md#the-disk-a-root-of-fixed-size-the-rest-left-free)). On every run the role [checks the layout is there](tasks/storage.yml#L37 "§doc base.storage-cis"), grows each volume to [its size](../common/defaults/main/storage.yml#L54 "§doc storage.cis-settings") and gives each its options. A host installed any other way (by hand, from a provider's image, from an older template) stops the run, with the steps: a host meant to meet the benchmark must not quietly run without it. Give such a host `storage_layout: volumes` in `hosts.yml` until it is reinstalled.

### Packet forwarding

A server that passes packets from one network interface to another is a router, and a router by accident is a way around the firewall for whatever it can reach. The kernel's default is not to, and the base role keeps it that way, except on an *exit node*: a host that admins' workstations send their internet traffic through, over [WireGuard](../wireguard/README.md#an-exit-node) (`wireguard_exit_node`), [strongSwan](../strongswan/README.md#an-exit-node) (`strongswan_exit_node`) or Tailscale (`tailscale_advertise_exit_node`). There it [turns forwarding on](tasks/forwarding.yml#L2 "§doc base.forwarding"), and the firewall decides what may pass. It turns it off again when the host stops being one, except where Docker's root daemon or Kubernetes need it themselves. A forwarding host keeps accepting router advertisements where it took its IPv6 from them, so it does not lose its IPv6 route.

### IPv6 router advertisements

On an IPv6 network, the router announces itself with *router advertisements*: "send your traffic through me", "take an address from this range". Nothing proves an advertisement came from the real router, and any machine on the same network segment can send one (another customer's server on a provider's shared network, a neighbour an attacker took over). A host that listens to a forged one sends its IPv6 traffic through the forger, who can then read or change it. A host whose IPv6 address is set by hand, or that has none, needs no advertisements at all, so the role [makes it stop listening](tasks/router_advertisements.yml#L2 "§doc base.router-advertisements"). Each distribution listens in its own place (the kernel, systemd-networkd, NetworkManager, dhcpcd), and a kernel setting alone leaves the network manager listening, so each is told.

A host that takes its IPv6 address or route from advertisements (*SLAAC*, which Linode uses, or DHCPv6) keeps listening: refusing them would take its IPv6 away. On such a host the CIS, STIG and DevSec scans report "router advertisements accepted", by design. [`ipv6_router_advertisements`](defaults/main.yml#L42 "§doc base.router-advertisements-setting") decides otherwise. Set it to `accept` before a provider turns IPv6 on for a host that refuses them now.

### A clock nobody can forge

Logins, TLS and the logs all trust the clock: an admin's TOTP code is valid for 30 seconds, a certificate only between two dates, and an investigation lines up events from several hosts by their timestamps. Plain NTP, the distributions' default, takes the time from whoever answers: anyone in the network path (a rogue DHCP server, a router taken over) can move the clock, to make an expired or revoked certificate valid again or to scramble the order of events in the logs. The role [replaces the distribution's time service with chrony](tasks/timesync.yml#L2 "§doc base.timesync") on every distribution, [set up](templates/chrony.conf.j2#L2 "§doc base.chrony") for *NTS* (Network Time Security): each server proves its answers with keys agreed over TLS, as a website does, so a forged answer is dropped. It asks four servers from independent operators (Cloudflare, and the national time services of Sweden, Germany and Denmark) and moves the clock only when at least two agree, so one wrong or taken-over server cannot move it alone. Servers handed out by DHCP are ignored, and so are the distribution's own (on Ubuntu, its own NTS servers). An [hourly check](templates/time-sync-check.j2#L6 "§doc base.time-sync-check") raises an alert when the clock loses its sources, and another when it is back. [`time_servers` and `time_nts_enabled`](../common/defaults/main/time.yml#L3 "§doc base.time-setting") choose others, such as a provider's internal time server without NTS (with a warning on every run).

### No weak algorithms in the crypto policy

Rocky Linux and AlmaLinux choose the algorithms every program may use in one place, the system-wide *crypto policy*: TLS through OpenSSL and GnuTLS, SSH, Kerberos. Their DEFAULT policy still allows a few weak ones for compatibility with old peers: CBC ciphers over SSH (which have let attackers recover plain text), SHA-1 and short MACs (easier to forge). The role [adds the CIS Benchmark's modules](tasks/crypto_policy.yml#L2 "§doc base.crypto-policy"), which take them out, so the policy becomes `DEFAULT:NO-SSHCBC:NO-SSHWEAKCIPHERS:NO-SSHWEAKMACS:NO-WEAKMAC`. sshd and the SSH client already use the ssh role's own shorter lists. A program reads the policy when it starts, so the reboot alert announces the reboot that applies it everywhere. [`crypto_policy_cis_enabled: false`](defaults/main.yml#L233 "§doc base.crypto-policy-setting") goes back to DEFAULT, for a host that must talk to a peer that offers nothing else. Debian, Ubuntu and openSUSE have no such policy.

### Patching

<details>
<summary>A security update ships: four kinds of software, four updaters</summary>

Software reaches the server in four ways, and each has its own updater. Distribution packages, such as OpenSSH, the kernel and sudo, get security fixes daily from unattended-upgrades, dnf-automatic or zypper patch; you choose when to reboot. Vendor packages, such as Docker, Tailscale and CrowdSec, are updated by vendor-package-update, which touches only the listed packages: daily and emailed under the auto policy, or only when you bump the pin under the pinned policy. Standalone tools, such as kube-bench and Proton Mail Bridge, are checked by the playbook on each run, with their checksum or signature verified: the newest release under auto, or when you bump the pin under pinned. Container images of your projects are updated by the project update timer, hourly by default, with a health check after the update and a rollback on failure. As a safety net, the optional sbom_scan role lists the known vulnerabilities still installed, weekly, whatever their source.

</details>

![A security update ships: four kinds of software, four updaters](diagrams/updates.svg)

Most successful attacks use vulnerabilities that already have a fix, and how quickly a fix arrives depends on where the program came from. Packages from a vendor's own repository are invisible to the distribution's updater, so this role adds its own. Container images are the [projects](../projects/README.md) role's to update, and the optional [sbom_scan](../sbom_scan/README.md) role reports whatever known vulnerabilities remain.

An installed fix is not yet a running one. A service that started before an update keeps the old code in memory: after an OpenSSL update, Postfix still runs the vulnerable library until it restarts. A new kernel waits for the next boot. So after every update run a check restarts the services left on old code and raises an alert when a reboot is needed.

Each distribution also delivers some fixes outside its daily security channel. Debian fixes the vulnerabilities it rates minor in its point releases, which the updater installs as well. Ubuntu patches its "universe" section, where Podman and syslog-ng come from, only for hosts attached to Ubuntu Pro.

### Choosing auto or pinned

Updating automatically closes the window between a fix and its installation, but it also installs a release nobody has looked at. In March 2026 attackers pushed a malicious Trivy release through Aqua Security's own pipeline, properly signed. So vendor packages and standalone tools each follow a policy:

| | `auto` (default) | `pinned` |
|---|---|---|
| What gets installed | the newest release | exactly the version you pinned |
| Later upgrades | daily, emailed (`old → new`) | only when you raise the pin |
| Protects against | known vulnerabilities in old versions | a malicious or broken release arriving before you have reviewed it |
| Costs | a bad release arrives automatically | fixes arrive only when someone acts on the weekly "newer version available" email |

Choose `pinned` only if someone reads that email and acts on it. The Wazuh agent is always pinned, because it must never be newer than the Wazuh manager.

### The rest of the baseline

Every server uses UTC, so logs from several servers line up during an incident, with no daylight-saving gaps. Local passwords (used by `sudo` and the console) must meet a password standard (below), and [an empty password matches nothing](tasks/pam.yml#L149 "§doc base.nullok"): an account created by hand or by a package without one cannot log in at the console or through su. [Files an account creates are not readable by every other account](tasks/accounts.yml#L22 "§doc base.login-defs") (umask 027), only by its group. On a host with several networks, ARP answers only for the interface asked, so the public network never learns the private one's addresses. Login banners warn that the system is private before anyone logs in, which some jurisdictions require before unauthorized access can be prosecuted.

### Password standards

Admins log in over SSH with a key and a TOTP code, never a password. They still have one: `sudo` asks for it before acting as root, and the console (a provider's web console, a hypervisor's VM console) takes it at login. A password standard decides what a new one must look like. Standards disagree, because they were written for different situations, so you choose one (`password_standard`):

| Standard | What it asks | For |
|---|---|---|
| `nist` (default), [NIST SP 800-63B 🡽](https://pages.nist.gov/800-63-4/sp800-63b.html) | Length, no required mix: 15 characters, or 8 when the password is always one of two factors | Everyone without a stricter obligation |
| `pci_dss`, [PCI DSS 🡽](https://www.pcisecuritystandards.org/) | 12 characters, with letters and digits | Servers that handle payment cards |
| `cis`, [CIS Benchmarks 🡽](https://www.cisecurity.org/cis-benchmarks) | 14 characters from all four kinds (lower case, upper case, digits, symbols) | Organisations audited against CIS |
| `stig`, [DISA STIG 🡽](https://public.cyber.mil/stigs/) | 15 characters with one of each kind, and no 5 of one kind in a row | US Department of Defense systems |

NIST is the default because it is the one built on how passwords are actually broken. Required mixes of character kinds make people write predictable passwords (`Summer2026!`), while length is what makes guessing slow: a passphrase of four ordinary words beats a short jumble, and is easier to remember. NIST asks for 15 characters when the password is used alone, and 8 when it is always one of two factors. Here it is a second factor for `sudo` (after key and TOTP), but alone at the console, so it is 15 unless the console asks for the TOTP code too (`console_totp_enabled`, the [ssh role](../ssh/README.md#totp-at-the-console)). Every standard also refuses dictionary words, common passwords and the user's own name.

A password is checked only when it is set. When the rules change (another standard, a newer edition of one, your own `password_rules`), passwords set before still follow the old rules. So the role notes the day the rules changed, and the [users role](../users/README.md#a-new-password-when-the-rules-change-or-it-expires) asks every admin whose password is older for a new one.

The standard also decides three things beyond the password itself ([the values](../common/defaults/main/passwords.yml#L48 "§doc passwords.policy")):

- **Earlier passwords are refused** (24 under `nist` and `cis`, 5 under `stig`, 4 under `pci_dss`), so an admin asked for a new password cannot hand back the old one, and a password that leaked once does not become valid again.
- **Wrong passwords lock the password for a while:** 5 within 15 minutes lock it for 15 minutes (`pci_dss`: 10 and 30 minutes; `stig`: 3, until another superuser unlocks it). This slows down someone who sits in an admin's session (a terminal left open, malware running as them) and guesses the sudo password. Only the prompts that ask for the password count (sudo, the console, su); an SSH login never asks for it, so a locked admin still logs in, and another superuser can unlock them (`sudo faillock --user <admin> --reset`).
- **Passwords expire** under `cis` (365 days), `pci_dss` (90) and `stig` (60), never under `nist`: NIST found that forced changes make people choose predictable successors (`Summer2026!` becomes `Autumn2026!`). An expired password is renewed [after the login, with no time limit](../users/README.md#a-new-password-when-the-rules-change-or-it-expires).

The role [adds both checks to the password prompts](tasks/pam.yml#L117 "§doc base.pam-policy") the way each distribution expects, so its own updates keep them ([history](templates/pwhistory.conf.j2#L3 "§doc base.pwhistory-conf"), [lockout](templates/faillock.conf.j2#L3 "§doc base.faillock-conf")), and [sets the ageing for new accounts](tasks/accounts.yml#L14 "§doc base.password-ageing").

### One way to raise an alert

Many roles find things worth telling a person about: a scan finding, a failed backup, an update. They all hand the alert to one small program, `host-alert`. It writes the alert to the system log first, so there is a record even if no email arrives, keeps the full report on the server (root only), and leaves the email, a summary with where to read the rest, to the [logging](../logging/README.md) and [mail relay](../mail_relay/README.md) roles. A full disk is the exception: it stops logging and mail, so `host-alert` mails that warning straight away, and a check every 15 minutes watches for it.

## How this project hardens it

### Security threats addressed

| Threat | Mitigation in the code |
|---|---|
| Cleartext-password tools | [removed](tasks/packages.yml#L24 "§doc base.remove-packages") |
| Unneeded network services | [stopped, disabled and masked](tasks/services.yml#L25 "§doc base.services"), with the sockets that hold their ports open |
| Malware staged in shared memory | [/dev/shm mounted noexec,nosuid,nodev](tasks/mounts.yml#L24 "§doc base.shm") |
| Tools or setuid programs left in /tmp | [/tmp in memory, nosuid and nodev](tasks/mounts.yml#L212 "§doc base.tmp"), empty at every boot |
| A project or a flood of audit records filling the disk that logging, auditing and mail need | [the audit history and the container storage on volumes of their own](tasks/storage.yml#L47 "§doc base.storage") |
| Tools, setuid programs or device files left in /var/tmp (which survives a reboot), /var/log or /home | [/var/tmp and /var/log mounted nodev, nosuid and noexec, /home nodev and nosuid](tasks/mounts.yml#L357 "§doc base.var-tmp") |
| An account reading other accounts' command lines (passwords in arguments) and activity | [/proc shows each account only its own processes](tasks/mounts.yml#L101 "§doc base.proc-hidepid") |
| A rootkit loaded as a kernel module | [only modules the distribution signed load](tasks/kernel_cmdline.yml#L41 "§doc base.module-signatures") (`module.sig_enforce=1`) |
| Kernel exploits that rely on merged caches, leftover memory or predictable layout | [boot options](vars/main.yml#L150 "§doc base.kernel-cmdline-list"): separate caches, memory wiped, random page and stack order, no vsyscall page, no debugfs |
| Processes started before auditd went unaudited, records lost at boot | `audit=1` and `audit_backlog_limit=8192` on the kernel's command line |
| Kernel exploits through io_uring, unseen by seccomp filters and audit rules | [io_uring off for every process](templates/sysctl-hardening.conf.j2#L223 "§doc base.sysctl-io-uring") |
| Kernel exploits | [memory and exploit mitigation](templates/sysctl-hardening.conf.j2#L139 "§doc base.sysctl-kernel"), [BPF restrictions](templates/sysctl-hardening.conf.j2#L319 "§doc base.sysctl-bpf") |
| Spoofing, redirects, floods | [ICMP](templates/sysctl-hardening.conf.j2#L22 "§doc base.sysctl-icmp"), [routing](templates/sysctl-hardening.conf.j2#L39 "§doc base.sysctl-routing") (ARP answered only for the interface asked) and [TCP](templates/sysctl-hardening.conf.j2#L122 "§doc base.sysctl-tcp") settings |
| Secrets written to disk by a crash | [core dumps off in four layers](tasks/sysctl.yml#L95 "§doc base.core-dumps") |
| Link tricks in shared directories | [protected hard and symbolic links](templates/sysctl-hardening.conf.j2#L257 "§doc base.sysctl-fs"), pipes and files |
| A clock moved by forged time answers (failing logins, expired certificates accepted, logs out of order) | [chrony with NTS](tasks/timesync.yml#L2 "§doc base.timesync"), [two of four servers must agree](templates/chrony.conf.j2#L2 "§doc base.chrony"), [checked hourly](templates/time-sync-check.j2#L6 "§doc base.time-sync-check") |
| A service or container broken into reaching the rest of the host, as root | [SELinux or AppArmor required to enforce](tasks/mac.yml#L2 "§doc base.mac"), checked [daily](templates/mac-check.j2#L6 "§doc base.mac-check") |
| Rarely used kernel code loaded on demand | [modules for old filesystems, rare protocols and absent hardware refused](tasks/modprobe.yml#L2 "§doc base.module-blocklist") |
| A root exploit swapping in its own kernel, or winning a kernel race | [kexec, line discipline autoloading and unprivileged userfaultfd off](templates/sysctl-hardening.conf.j2#L194 "§doc base.sysctl-entry-points") |
| A bug in a program that runs as root for any account (PwnKit) | [setuid and setgid removed](tasks/setuid.yml#L2 "§doc base.setuid") from the programs no account here needs, and kept off across package updates |
| A local privilege escalation through a user namespace | [user namespaces for root alone](templates/sysctl-hardening.conf.j2#L236 "§doc base.sysctl-userns") on hosts without a rootless container engine (Debian, Ubuntu) |
| A server forwarding packets by accident | [forwarding on for exit nodes only](tasks/forwarding.yml#L2 "§doc base.forwarding") |
| A forged router on the network segment | [IPv6 router advertisements refused](tasks/router_advertisements.yml#L2 "§doc base.router-advertisements") where the host's IPv6 needs none, by the kernel and its network manager |
| A reboot or a root shell from the console | [Ctrl-Alt-Del and the debug shell masked](tasks/services.yml#L87 "§doc base.masked-units") |
| The hosting platform, or whoever got into it, running commands as root in the VM | [guest tools](tasks/platform.yml#L2 "§doc base.platform") and [cloud-init](tasks/platform.yml#L165 "§doc base.platform-cloud-init") without commands, files or passwords; `systemd.import_credentials=no` among the [boot options](vars/main.yml#L150 "§doc base.kernel-cmdline-list") |
| A server taken down to read or change its disk, or started another way | [an alert after every restart](templates/boot-check.j2#L6 "§doc base.boot-check"), a warning when it was not an ordinary one |
| A program run as a lesser account typing commands into the admin's terminal | [TIOCSTI off](templates/sysctl-hardening.conf.j2#L194 "§doc base.sysctl-entry-points") |
| A root shell from the initramfs when the disk is unplugged, on a physical server | [boot options that restart instead](vars/main.yml#L197 "§doc base.no-boot-shell"), with the GRUB password |
| A root shell from the boot menu (`init=/bin/sh`), on a physical server | [a GRUB password](tasks/grub_password.yml#L2 "§doc base.grub-password") for editing an entry, every Linux entry still booting unattended (off by default) |
| A USB device posing as a keyboard or a network card, on a physical server | [only the devices the server had are allowed](tasks/usbguard.yml#L2 "§doc base.usbguard"), [an alert for any other](templates/usbguard-alert.j2#L6 "§doc base.usbguard-alert") (USBGuard, off by default) |
| An admin's files read by other accounts, a job left behind to come back | [home directories for their owner, cron and at for root only](tasks/accounts.yml#L2 "§doc base.accounts"), cron's own jobs readable by root alone |
| A file readable by every account because nobody thought to restrict it | [umask 027](tasks/accounts.yml#L22 "§doc base.login-defs") for every login session |
| An account with an empty password opening the console or su | [pam_unix without `nullok`](tasks/pam.yml#L149 "§doc base.nullok") |
| A connection forced down to a weak cipher or MAC (Rocky, AlmaLinux) | [the CIS Benchmark's crypto policy modules](tasks/crypto_policy.yml#L2 "§doc base.crypto-policy") |
| Weak local passwords | [password rules from a standard](tasks/pam.yml#L37 "§doc base.pwquality"), [checked as written](tasks/pam.yml#L61 "§doc base.pwquality-check") |
| An admin's sudo password guessed from inside their session, or an old one used again | [lockout after wrong passwords, earlier passwords refused](tasks/pam.yml#L117 "§doc base.pam-policy"), [expiry where the standard asks for it](tasks/accounts.yml#L14 "§doc base.password-ageing") |
| Known vulnerabilities left unpatched | [daily security updates](tasks/unattended_upgrades.yml#L2 "§doc base.updates"), [vendor package updates](tasks/vendor_updates.yml#L2 "§doc base.vendor-updates"), [standalone tools checked each run](tasks/github_release.yml#L2 "§doc base.github-release") |
| An alert lost, or a report readable in a mailbox | [host-alert](templates/host-alert.j2#L6 "§doc base.host-alert"): logged first, report kept on the server, only a summary mailed |
| A full disk silently stopping logging and alerts | [a disk space check](templates/disk-space-alert.sh.j2#L6 "§doc base.disk-alert") that mails directly, and a [failure alert](templates/service-failure-alert.sh.j2#L6 "§doc base.failure-alert") for syslog-ng |
| A fix installed but still not running | [services restarted after updates, reboots announced](templates/restart-check.j2#L2 "§doc base.restart-check") |
| A fix shipped outside the security channel | [Debian's point releases installed](templates/50unattended-upgrades.j2#L21 "§doc base.updates-point-releases"), [a warning on Ubuntu without Pro](tasks/unattended_upgrades.yml#L103 "§doc base.ubuntu-pro") |
| An update skipped over a changed config file | [local config files kept](templates/50unattended-upgrades.j2#L74 "§doc base.updates-conffiles") so the fix still installs |

### Security measures in detail

The measures are applied in the order listed. Expand each to read what it does and what threat it mitigates.

<details id="utc-timezone-enforcement">
<summary><strong>UTC timezone enforcement</strong></summary>

> **Keeps all log timestamps in UTC so events correlate correctly across hosts and DST transitions never create log gaps.**
>
> Daylight saving time transitions create a 1-hour window where log timestamps repeat (fall-back) or skip (spring-forward). If you are correlating logs from multiple servers during a security incident and they use different timezones, events appear out of order or missing. Keeping all servers in UTC eliminates these gaps and makes cross-host forensic timelines unambiguous.
>
> Whatever `server_timezone` is, everything on the server shows that one zone, in one format: alerts and their saved reports (`2026-11-05 00:39:40 UTC`, the zone named because an email is read elsewhere), the alert ID, the digests' event lines, `waf-log` and `project-logs` (the same, without the zone name: their `-s` reads that time), and the containers' own log lines (Podman's `tz = "local"`; the WAF's containers on Docker too).
>
> **Configurable:** [`base_timezone_enforcement_enabled`](defaults/main.yml#L105 "§doc base.settings") — turn it off only where cloud-init or an image already owns the timezone. **In the code:** [the task](tasks/main.yml#L72 "§doc base.timezone").

</details>

<details id="insecure-protocol-removal">
<summary><strong>Insecure protocol removal</strong></summary>

> **Removes telnet, FTP, rsh, and NIS packages that transmit credentials in cleartext.**
>
> Legacy protocols like telnet, FTP, and rsh were designed before encryption was standard — they send your username, password, and all data in plaintext that anyone on the same network can read with a packet sniffer. There is no situation on a modern server where these should be installed. Removing the packages prevents them from being accidentally started or exploited via a vulnerability in a daemon you didn't know was there.
>
> **Configurable:** [`base_insecure_packages_enabled`](defaults/main.yml#L105 "§doc base.settings") — 🚨 `true` leaves cleartext-password tools installed. **In the code:** [the task](tasks/packages.yml#L24 "§doc base.remove-packages").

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
> The kernel's symbol table (`/proc/kallsyms`) maps every function and data structure to its virtual memory address. Kernel exploits often need to know these addresses to overwrite function pointers or ROP-chain (return-oriented programming) their way to root. This playbook sets `kernel.kptr_restrict=2`, which hides these addresses from every process, root's included, so even a process that became root through another bug cannot read the map it needs to attack the kernel itself. Combined with ASLR, an attacker must both guess the base address *and* find the offset — making blind kernel exploits impractical.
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

<details id="core-dumps-disabled-four-layers">
<summary><strong>Core dumps disabled (four layers)</strong></summary>

> **Prevents any process from writing a memory snapshot to disk, protecting credentials and keys that live in RAM.**
>
> When a program crashes, the OS can write its entire memory contents to disk as a "core dump" for debugging. That memory may contain database passwords, private keys, session tokens, or any other secret the process was holding. This playbook disables core dumps at four independent levels: the kernel (`fs.suid_dumpable=0`, and a core pattern that hands every dump to `/bin/false`), a core size limit of 0 for every login session (`/etc/security/limits.d/`), the same limit for every service (systemd's `DefaultLimitCORE=0`), and systemd-coredump told to store nothing. Ubuntu's crash reporter, apport, is stopped, since it would collect the dumps itself. Disabling at only one layer leaves the others as a bypass path.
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
> `ptrace()` is the system call that debuggers use to inspect and control another process's memory and execution. Without restrictions, any process running as the same user can ptrace any other — meaning a malicious process can read the memory of your SSH agent, GPG agent, or browser and steal their keys and sessions. Setting `kernel.yama.ptrace_scope=2` leaves ptrace to root (`CAP_SYS_PTRACE`): no process of an ordinary account can attach to another, not even to its own child, which ends this lateral credential theft within a user session. Admins debug with `sudo strace` or `sudo gdb`.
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
> UFW applies kernel settings of its own each time it starts, and the file its packages ship turns SYN cookies off (and martian logging with them); the firewall role [stops it doing so](../firewall/tasks/main.yml#L223 "§doc firewall.sysctl"), so these settings have one owner.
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

> **Stops, disables and masks daemons not required for this server's role to reduce the attack surface.**
>
> Every running service is a potential attack surface — an unpatched vulnerability in a daemon you don't need is just as dangerous as one you do. The `base` role stops and disables services like Bluetooth, CUPS (printing), and avahi (mDNS discovery) that have no place on a headless server, and masks them: a disabled service still starts when its socket gets a connection or another unit asks for it, a masked one never does. Fewer running processes means fewer things that can be exploited.
>
> **Configurable:** [`base_unused_services_enabled`](defaults/main.yml#L105 "§doc base.settings") — 🚨 `true` leaves those listening daemons running. **In the code:** [the task](tasks/services.yml#L25 "§doc base.services").

</details>

<details id="pam-password-quality-enforcement">
<summary><strong>PAM password quality enforcement</strong></summary>

> **Requires every new local password to meet the chosen password standard: sudo and console passwords, and service accounts'.**
>
> While SSH password authentication is disabled, local passwords still matter — for sudo prompts, console access, and service accounts. The `pam_pwquality` module checks every password when it is set (`passwd`, `chpasswd`, the first sudo password) against [the rules of `password_standard`](../common/vars/main.yml), written to `/etc/security/pwquality.conf` with a comment for each. A rule the library does not know [stops the run](tasks/pam.yml#L61 "§doc base.pwquality-check"): the library would otherwise refuse every password, leaving admins unable to set one. The day the rules last change is [recorded](tasks/pam.yml#L76 "§doc base.pwquality-since"), for renewing older passwords.
>
> **Configurable:** [`password_standard` and `password_rules`](../common/defaults/main/passwords.yml#L8 "§doc passwords.standard"); [`pam_password_quality_enabled`](defaults/main.yml#L105 "§doc base.settings") — turning it off allows trivially weak local passwords. **In the code:** [the task](tasks/pam.yml#L37 "§doc base.pwquality").
>
> [Read more 🡽](https://github.com/libpwquality/libpwquality)

</details>

<details id="automatic-os-security-updates">
<summary><strong>Automatic OS security updates</strong></summary>

> **Applies security patches daily without manual intervention to minimize the window of vulnerability.**
>
> The time between a CVE being published and an attacker having a working exploit is shrinking — sometimes measured in hours. Waiting for a weekly patch window leaves systems exposed. This playbook enables unattended-upgrades (Debian/Ubuntu), dnf-automatic (RHEL), or a zypper-based systemd timer (openSUSE) to apply security advisories daily, with email confirmation of what was patched. Only security packages are updated automatically; major version changes require a manual run.
>
> **Configurable:** [`unattended_upgrades_enabled`](defaults/main.yml#L326 "§doc base.updates-setting") — turning it off leaves known vulnerabilities open until someone patches by hand. **In the code:** [the task](tasks/unattended_upgrades.yml#L2 "§doc base.updates").
>
> [Read more 🡽](https://wiki.debian.org/UnattendedUpgrades)

</details>

<details id="restarts-after-updates">
<summary><strong>Services restarted after updates, reboots announced</strong></summary>

> **Makes an installed fix a running one: restarts the services still on replaced code, and says when only a reboot will do.**
>
> A package update replaces files on disk, but a running program keeps the code it loaded when it started. After a library update (OpenSSL, glibc) every service that had loaded it still runs the vulnerable copy, for weeks if nothing restarts it, and a new kernel runs only after a reboot. `restart-check` finds those services the way the kernel sees them, as a program still mapping a file that was deleted, and traces each to its systemd unit. After every update run, and daily, it restarts them, except the units whose restart would cut logins, desktop sessions or the projects' containers, and raises one alert listing what it restarted, what is left for you, and why a reboot is needed. The same pending list is raised again only after a week.
>
> **Configurable:** [`update_restart_policy`](defaults/main.yml#L345 "§doc base.restart-setting") — `restart` (default) or `alert`, which restarts nothing and leaves the fix idle until you do; `update_restart_skip_units`, the units only listed. **In the code:** [the check](templates/restart-check.j2#L2 "§doc base.restart-check"), [how it is started](tasks/restarts.yml#L2 "§doc base.restarts").

</details>

<details id="vendor-package-updates">
<summary><strong>Vendor package updates</strong></summary>

> **Keeps Docker, Tailscale, CrowdSec, Falco, cloudflared and the Wazuh agent patched, which the distro security updaters never do.**
>
> Software installed from a vendor's own repository is invisible to unattended-upgrades, dnf-automatic and `zypper patch`, which only apply the distro's own security updates. Left alone, these root-level, mostly network-facing daemons would keep the version they had on provisioning day, so every CVE published afterwards would stay exploitable on this host. Under the default `auto` policy a daily timer upgrades exactly the packages the vendor roles registered in `/etc/vendor-packages.d/` and emails what changed (`old → new`); failures are emailed too. Under `pinned`, every vendor package is installed at a reviewed version and held, so a freshly published malicious or broken release cannot reach your hosts until you bump the pin, and a weekly email lists what you are missing. The Wazuh agent is always pinned because it must never be newer than the Wazuh manager. How to switch policies and bump a pin is under [Running it](#running-it).
>
> **Configurable:** [`vendor_packages_update_policy`](../common/defaults/main/updates.yml#L6 "§doc base.vendor-setting") — `auto` (default) or `pinned`; see [Choosing auto or pinned](#choosing-auto-or-pinned). **In the code:** [the task](tasks/vendor_updates.yml#L2 "§doc base.vendor-updates").

</details>

<details id="host-alert">
<summary><strong>host-alert and the direct alerts</strong></summary>

> **Every alert is recorded before it is sent, and only a summary leaves the server.**
>
> `host-alert` logs each alert on syslog facility `local3`, with its report line by line (up to `alert_report_max_lines`), saves the full report to `/var/lib/host-alert/reports/<id>.txt` (root only, for `alert_report_keep_days`), and checks what scripts pass it so a report cannot add mail headers or recipients. Alerts go to the security list unless they name project admins. Tools that write their own email (logwatch, dnf-automatic) hand it to `host-alert --message`. A full disk (`alert_disk_threshold_percent` of space or inodes on the paths in `alert_disk_paths`) and a failed syslog-ng are mailed directly with `--direct`, since they can stop the normal path.
>
> **Configurable:** `alert_report_max_lines`, `alert_report_keep_days`, `alert_disk_threshold_percent`, `alert_disk_repeat_hours`, `alert_disk_paths`. **In the code:** [host-alert](templates/host-alert.j2#L6 "§doc base.host-alert"), [the disk check](templates/disk-space-alert.sh.j2#L6 "§doc base.disk-alert"), [the failure alert](templates/service-failure-alert.sh.j2#L6 "§doc base.failure-alert"), [the settings](../common/defaults/main/alerting.yml#L5 "§doc base.alert-settings").

</details>

## On your runtime

The kernel settings are the same for every runtime, with one addition for Kubernetes:

<details>
<summary><strong>Podman</strong> (default) and <strong>Docker</strong> — the same settings</summary>

Nothing changes. Docker manages reverse-path filtering on its own bridge interfaces, which the strict setting here allows.

</details>

<details>
<summary><strong>Kubernetes</strong> — forwarding and bridge filtering for pod networking</summary>

A node must forward packets between interfaces and let iptables see bridged pod traffic, or pods cannot reach each other or Services. On `container_platform: kubernetes` the role [turns IP forwarding on and loads br_netfilter](templates/sysctl-hardening.conf.j2#L348 "§doc base.sysctl-k8s"), and lets the kubelet over-commit memory as it expects.

</details>

## Check it yourself

These commands only read; they are safe on a production server. On a test VM, [base-hardening.yml](../../tests/kernel/base-hardening.yml) goes further and plays the attacks: it tries to load the refused modules and a module without its signature, and to use `/proc`, `/tmp` and io_uring as an ordinary account ([how](../../tests/kernel/README.md#why-the-base-roles-measures-need-a-provisioned-host)).

1. **The kernel settings are in effect:**

   ```bash
   sysctl kernel.randomize_va_space kernel.kptr_restrict kernel.dmesg_restrict fs.suid_dumpable net.ipv4.tcp_syncookies net.ipv4.conf.all.rp_filter
   ```

   Expect `2`, `2`, `1`, `0`, `1`, `1`.

2. **Nothing runs from shared memory:**

   ```bash
   findmnt -no OPTIONS /dev/shm
   ```

   The options include `noexec`, `nosuid` and `nodev`.

3. **No core dumps:**

   ```bash
   ulimit -c
   ```

   Expect `0`.

4. **SELinux or AppArmor enforces:**

   ```bash
   sudo mac-check --print && echo enforcing
   ```

   Expect `enforcing`. On a host that is not, it says what is wrong.

5. **A refused kernel module does not load:**

   ```bash
   modprobe -n -v dccp; systemctl is-enabled ctrl-alt-del.target
   ```

   Expect `install /bin/false` and `masked`.

6. **Only the programs accounts need run as root for anyone:**

   ```bash
   find / -xdev -perm /6000 -type f -not -path '/var/lib/project-accounts/*' -ls
   ```

   Expect `sudo`, `su`, `passwd`, `unix_chkpwd`, Postfix's `postdrop` and `postqueue`, and little else; never `pkexec`, `mount`, `chfn` or `newgrp`. (Inside a project account's home are its container images, whose programs have root's rights only inside the container.)

7. **Router advertisements are refused** (on a host whose IPv6 comes from none):

   ```bash
   sysctl net.ipv6.conf.all.accept_ra net.ipv6.conf.default.accept_ra; ip -6 route show proto ra
   ```

   Expect `0`, `0` and no routes. On a host that keeps listening (SLAAC), the values are `1`.

8. **The updaters are scheduled:**

   ```bash
   systemctl list-timers 'apt-daily-upgrade*' 'dnf-automatic*' 'zypper-security*' 'vendor-package-*'
   ```

   One distribution timer (`apt-daily-upgrade` runs unattended-upgrades on Debian and Ubuntu, `dnf-automatic-install` on Rocky and AlmaLinux, `zypper-security-update` on openSUSE), plus `vendor-package-check` and, under `auto`, `vendor-package-update`.

9. **Nothing is left on old code:**

   ```bash
   sudo restart-check --dry-run
   ```

   Expect `Nothing to restart, no reboot needed.`, or the list the last alert gave.

10. **What vendor software is installed, and at which version:**

   ```bash
   sudo /usr/local/sbin/vendor-package-update.sh report
   ```

   One `package: "version"` line per vendor package, ready to paste as pins.

11. **The disk check runs, and saved reports are root's alone:**

   ```bash
   systemctl list-timers disk-space-alert.timer
   sudo stat -c '%a %U %n' /var/lib/host-alert/reports
   ```

   The timer is scheduled every 15 minutes, and the directory is `700 root`. Read a report named in an alert email with `sudo less /var/lib/host-alert/reports/<id>.txt`.

12. **Wrong passwords lock, and earlier ones are refused:**

   ```bash
   grep -h -E 'pam_(faillock|pwhistory)' /etc/pam.d/common-auth /etc/pam.d/common-password /etc/pam.d/system-auth 2>/dev/null; sudo faillock
   ```

   The lines `pam_faillock.so preauth`, `pam_faillock.so authfail` and `pam_pwhistory.so` (on openSUSE, in `/etc/pam.d/common-auth` and `common-password`), and each account with its recent wrong passwords, if any.

13. **The clock follows its NTS servers:**

   ```bash
   sudo chronyc -N authdata; sudo time-sync-check --print
   ```

   Each server has NTS keys (a `Cook` count above 0), and the last line starts `leap status: Normal`. A server without keys could not complete its key exchange: check that the host reaches it on TCP 4460.

14. **Each account sees only its own processes, /tmp is in memory, /var/tmp and /var/log run nothing, and io_uring is off:**

   ```bash
   findmnt -no OPTIONS /proc; findmnt -no FSTYPE,OPTIONS /tmp; findmnt -no OPTIONS /var/tmp; findmnt -no OPTIONS /var/log; findmnt -no OPTIONS /home; sysctl kernel.io_uring_disabled
   ```

   `/proc` has `hidepid=invisible` and `gid=` the `proc` group's number (`getent group proc`), except on a Leap host with Compose projects; `/tmp` is `tmpfs` with `nosuid,nodev` (after the first reboot); `/var/tmp` and `/var/log` have `nosuid,nodev,noexec`, `/home` `nosuid,nodev`; io_uring is `2`. As a project-admin, `ps -e` lists only your own processes.

15. **The kernel started with its boot options, and loads only signed modules:**

   ```bash
   cat /proc/cmdline; cat /sys/module/module/parameters/sig_enforce
   ```

   The command line ends with `audit=1 … debugfs=off module.sig_enforce=1` (after the first reboot), and the second line is `Y`. Until that reboot, `sudo restart-check --dry-run` lists the options still to come.

16. **The boot menu asks for its password** (with `grub_password_enabled`): at the console, restart the server and press `e` on an entry at GRUB's menu (on Ubuntu, hold `Esc` while it starts to see the menu). GRUB asks for a user name, `root`, and the password; the server's own restart, without anyone at the menu, boots as before.

17. **USBGuard blocks what the server did not have** (with `usbguard_enabled`):

   ```bash
   systemctl is-active usbguard usbguard-alert; sudo usbguard list-devices
   ```

   Both are `active`, and each device is listed `allow`. A device plugged in afterwards is listed `block`, and an alert names it.

18. **Accounts, cron and the crypto policy:**

   ```bash
   umask; grep -r nullok /etc/pam.d/ | grep pam_unix; sudo stat -c '%a %n' /etc/crontab /etc/cron.d
   update-crypto-policies --show    # Rocky and AlmaLinux
   ```

   `umask` prints `0027`; the grep prints nothing; `/etc/crontab` is `600` and `/etc/cron.d` `700`; the policy is `DEFAULT:NO-SSHCBC:NO-SSHWEAKCIPHERS:NO-SSHWEAKMACS:NO-WEAKMAC`.

19. **The audit history and the container storage have volumes of their own** (with `storage_layout: volumes`):

   ```bash
   findmnt -no SOURCE,OPTIONS /var/log/audit; findmnt -no SOURCE,OPTIONS /var/lib/project-accounts; sudo vgs; sudo lvs
   ```

   Each `findmnt` names a volume (`/dev/mapper/<group>-audit`, `-containers`); the audit one has `nosuid,nodev,noexec`. `vgs` shows the reserve as `VFree`. Without free space when the host was built, both print nothing, and the run's warning says why.

   With `storage_layout: cis`, `findmnt -no SOURCE,OPTIONS /var /var/tmp /var/log /home` (one path at a time) names `-var`, `-var_tmp`, `-var_log` and `-home`, `/var` and `/home` with `nosuid,nodev`, `/var/tmp` and `/var/log` with `noexec` as well.

20. **The hosting platform cannot run commands here, and restarts are recorded:**

   ```bash
   systemctl show -p ExecStart qemu-guest-agent | grep -o 'allow-rpcs=[^ ]*'; sudo cloud-init query merged_cfg | grep -A1 allow_userdata; sudo boot-check --print
   ```

   The first line lists the commands the guest agent answers, without `guest-exec`, `guest-file-` or `guest-set-user-password`; the second says `"allow_userdata": false`; each prints nothing, or "command not found", on a host without that program. `boot-check` prints what it will compare the next start with. On Proxmox, `qm guest exec <VM number> id` on the hypervisor answers that the command is disabled.

## Running it

### Reading the update emails

Every email subject starts with `alert_email_subject_prefix`. *Vendor packages upgraded* lists each `package: old → new`, which tells you exactly what changed if something misbehaves afterwards. *Vendor package updates available* needs action under `pinned` (or for the Wazuh agent): read the release notes, then raise the pin. *Vendor package update FAILED* means a repository was unreachable or its signing key expired, and your vendor packages may be out of date until it is fixed. Each event is also written to syslog (tag `vendor-package-update`), so webhooks and remote logging see it when email is down.

### Pinning, and raising a pin

1. On a host that runs the packages, print the installed versions: `sudo /usr/local/sbin/vendor-package-update.sh report`.
2. Paste the output into `vendor_package_versions` and set [`vendor_packages_update_policy: pinned`](../common/defaults/main/updates.yml#L6 "§doc base.vendor-setting"). Quote every version, so YAML does not read `1.10` as `1.1`.
3. Run the playbook. Each vendor role installs the exact version and holds it.

To raise a pin, change the version and run the playbook (or just that role, `--tags docker`): the hold is released, the new version installed and held again. A pin lower than the installed version stops the run instead of downgrading a security daemon. To go back to `auto`, set the policy and run the playbook; the holds are released.

The Wazuh agent upgrades manager-first: upgrade the Wazuh manager, set `wazuh_agent_version` to its version, and run `--tags wazuh_agent`.

### Running the updaters by hand

```bash
sudo /usr/local/sbin/vendor-package-update.sh update   # upgrade now (auto)
sudo /usr/local/sbin/vendor-package-update.sh check    # list newer versions of pinned packages
journalctl -u vendor-package-update.service            # past runs
```

### Restarts and reboots

After every update run, and daily at `update_restart_check_schedule`, `restart-check` looks for services still running replaced code. Under `update_restart_policy: restart` it restarts them; the alert *Services restarted after updates* lists them, so you know what was briefly down if something misbehaved at that hour. *Services still run replaced code* lists the ones it left alone: those on the skip list (D-Bus, logins, the projects' user managers, the root Docker engine), every service under `alert`, and any whose restart failed. Restart each at a quiet moment with `sudo systemctl restart <unit>`; for the skipped ones, a reboot is the simplest way (a project account's `user@<uid>.service` runs its containers, which stop with it). The containers themselves are never on the list: their programs come from their images, which the projects role updates.

*Reboot needed* says why: a newer kernel installed, the running kernel's file replaced, a package that asked for one, or a setting the run changed that takes effect only at boot (`/tmp` in memory, the kernel's boot options). Reboot at a quiet moment; the projects start again by themselves. To reboot automatically on Debian and Ubuntu, set `unattended_upgrades_reboot_enabled: true` and pick `unattended_upgrades_reboot_time`. While nothing changes the alert is repeated weekly (`update_restart_remind_days`). `sudo restart-check --dry-run` shows the current state without changing anything.

### Ubuntu Pro

Ubuntu publishes free security updates for its "main" section only. Podman and crun (the projects' container engine), syslog-ng (the logs and alerts), fail2ban, rkhunter, Suricata and other packages this playbook installs are in "universe", whose fixes come through Ubuntu Pro's `esm-apps` channel. A host without it keeps their vulnerabilities, and every playbook run [warns](tasks/unattended_upgrades.yml#L103 "§doc base.ubuntu-pro") until it is attached. Ubuntu Pro is free for personal use on a few machines; [get a token 🡽](https://ubuntu.com/pro), then:

```bash
sudo pro attach <token>
sudo pro enable esm-apps
```

The updater already installs from `esm-apps`. Debian and Rocky Linux patch these packages for free, so a host that cannot have Pro is better on one of them.

### How long the long jobs took

The playbook's time limits for its long jobs (an AIDE scan, a project's first start) follow the host: a small VPS needs hours where a fast server needs minutes. Each job records how long it took with [`record-duration`](templates/record-duration.j2#L6 "§doc base.record-duration"), the last 10 times for each, in `/var/lib/host-resources/durations`. The next run gives the job three times its longest; [the design](../../docs/design/resource-plan.md) explains the rest. To see what was recorded: `cat /var/lib/host-resources/durations` (name, seconds, when).

### The firewall's kernel modules

UFW's rules need kernel modules (connection tracking, rate limits, matching by account) that a Rocky or AlmaLinux 10 cloud image leaves out: it ships only the kernel's core modules, and they are in `kernel-modules-extra`. Installed along with UFW, that package would come for the newest kernel in the repositories, not the one running, and UFW could not start. So the role [installs the running kernel's own copy](tasks/kernel_modules.yml#L2 "§doc base.kernel-modules") first, and the firewall starts without a reboot.

Only if the running kernel's copy is no longer in the repositories (an old image, after a minor release) does the run install the newest one and reboot into its kernel. It does that before the ssh role changes how logins work, so the run logs back in as it started. A host whose logins already need a TOTP code (one made from a golden image, or any run after the first) is never rebooted by the run, because Ansible cannot type a code to log back in: the run stops and says to reboot the host, open the connection again with `scripts/ansible-connect.py` and run the playbook again. Set [`base_kernel_reboot_enabled: false`](defaults/main.yml#L305 "§doc base.kernel-reboot-setting") to have the run stop instead, so you reboot the host yourself and run the playbook again.

## Where it lives in the code

- **Settings you change:** [hostname and timezone](../common/defaults/main/host.yml#L5 "§doc base.identity-setting") and [the time servers](../common/defaults/main/time.yml#L3 "§doc base.time-setting") (shared); [the kernel settings, `sysctl`](defaults/main.yml#L9 "§doc base.sysctl-setting") ([checked](tasks/sysctl.yml#L7 "§doc base.sysctl-checks")), [loose reverse-path filtering on some interfaces](defaults/main.yml#L33 "§doc base.rp-loose-setting"), [IPv6 router advertisements](defaults/main.yml#L42 "§doc base.router-advertisements-setting"), [the escape hatches](defaults/main.yml#L105 "§doc base.settings"), [SELinux or AppArmor not enforcing, allowed](defaults/main.yml#L270 "§doc base.mac-setting"), [kernel modules allowed after all](defaults/main.yml#L152 "§doc base.module-blocklist-setting"), [setuid programs kept](defaults/main.yml#L282 "§doc base.setuid-setting"), [user namespaces for root alone](defaults/main.yml#L293 "§doc base.userns-setting"), [the reboot for the firewall's modules, if needed](defaults/main.yml#L305 "§doc base.kernel-reboot-setting") and [automatic updates and reboots](defaults/main.yml#L326 "§doc base.updates-setting"), [restarts after updates](defaults/main.yml#L345 "§doc base.restart-setting"), [the boot menu's password](defaults/main.yml#L242 "§doc base.grub-password-setting"), [USBGuard](defaults/main.yml#L256 "§doc base.usbguard-setting") and [the crypto policy](defaults/main.yml#L233 "§doc base.crypto-policy-setting") (`defaults/main.yml`); [the vendor package policy and pins](../common/defaults/main/updates.yml#L6 "§doc base.vendor-setting") and [the standalone tools policy and pins](../common/defaults/main/updates.yml#L87 "§doc base.standalone-setting") (shared, `roles/common`); [separate volumes](../common/defaults/main/storage.yml#L12 "§doc storage.settings") and [the CIS layout's sizes](../common/defaults/main/storage.yml#L54 "§doc storage.cis-settings") (shared).
- **The tasks:** [hostname](tasks/main.yml#L42 "§doc base.identity") · [timezone](tasks/main.yml#L72 "§doc base.timezone") · [time sync](tasks/timesync.yml#L2 "§doc base.timesync") ([chrony's configuration](templates/chrony.conf.j2#L2 "§doc base.chrony")) · [insecure packages](tasks/packages.yml#L24 "§doc base.remove-packages") · [essential packages](tasks/packages.yml#L47 "§doc base.packages") · [the firewall's kernel modules](tasks/kernel_modules.yml#L2 "§doc base.kernel-modules") · [kernel settings](tasks/sysctl.yml#L79 "§doc base.sysctl") · [core dumps](tasks/sysctl.yml#L95 "§doc base.core-dumps") · [SELinux or AppArmor enforcing](tasks/mac.yml#L2 "§doc base.mac") · [kernel modules refused](tasks/modprobe.yml#L2 "§doc base.module-blocklist") · [setuid and setgid removed](tasks/setuid.yml#L2 "§doc base.setuid") · [IPv6 router advertisements](tasks/router_advertisements.yml#L2 "§doc base.router-advertisements") ([the running dhcpcd](tasks/router_advertisements.yml#L353 "§doc base.router-advertisements-dhcpcd")) · [unused services](tasks/services.yml#L25 "§doc base.services") · [Ctrl-Alt-Del and the debug shell](tasks/services.yml#L87 "§doc base.masked-units") · [kernel boot options](tasks/kernel_cmdline.yml#L2 "§doc base.kernel-cmdline") ([the list](vars/main.yml#L150 "§doc base.kernel-cmdline-list"), [signed modules only](tasks/kernel_cmdline.yml#L41 "§doc base.module-signatures")) · [/dev/shm](tasks/mounts.yml#L24 "§doc base.shm") · [/proc](tasks/mounts.yml#L101 "§doc base.proc-hidepid") · [/tmp](tasks/mounts.yml#L212 "§doc base.tmp") ([its unit](templates/tmp.mount.j2#L4 "§doc base.tmp-unit")) · [/var/tmp](tasks/mounts.yml#L357 "§doc base.var-tmp") · [separate volumes](tasks/storage.yml#L47 "§doc base.storage") ([the CIS layout](tasks/storage.yml#L37 "§doc base.storage-cis")) · [home directories, cron and at, file modes](tasks/accounts.yml#L2 "§doc base.accounts") ([cron and at](tasks/accounts.yml#L94 "§doc base.cron-access"), [umask and login's limits](tasks/accounts.yml#L22 "§doc base.login-defs")) · [empty passwords refused](tasks/pam.yml#L149 "§doc base.nullok") · [password quality](tasks/pam.yml#L37 "§doc base.pwquality") · [history and lockout](tasks/pam.yml#L117 "§doc base.pam-policy") ([pwhistory.conf](templates/pwhistory.conf.j2#L3 "§doc base.pwhistory-conf"), [faillock.conf](templates/faillock.conf.j2#L3 "§doc base.faillock-conf")) · [password ageing](tasks/accounts.yml#L14 "§doc base.password-ageing") · [banners](tasks/banner.yml#L29 "§doc base.banners") · [the crypto policy](tasks/crypto_policy.yml#L2 "§doc base.crypto-policy")
- **The kernel settings**, `templates/sysctl-hardening.conf.j2`, each with the attack it stops: [ICMP](templates/sysctl-hardening.conf.j2#L22 "§doc base.sysctl-icmp") · [routing](templates/sysctl-hardening.conf.j2#L39 "§doc base.sysctl-routing") ([loosened on some interfaces](templates/sysctl-hardening.conf.j2#L93 "§doc base.sysctl-rp-loose")) · [TCP](templates/sysctl-hardening.conf.j2#L122 "§doc base.sysctl-tcp") · [kernel memory](templates/sysctl-hardening.conf.j2#L139 "§doc base.sysctl-kernel") · [kernel features exploits use](templates/sysctl-hardening.conf.j2#L194 "§doc base.sysctl-entry-points") · [user namespaces for root alone](templates/sysctl-hardening.conf.j2#L236 "§doc base.sysctl-userns") · [filesystem](templates/sysctl-hardening.conf.j2#L257 "§doc base.sysctl-fs") · [BPF](templates/sysctl-hardening.conf.j2#L319 "§doc base.sysctl-bpf") · [Kubernetes](templates/sysctl-hardening.conf.j2#L348 "§doc base.sysctl-k8s")
- **Updates:** [distribution updaters](tasks/unattended_upgrades.yml#L2 "§doc base.updates") · [config files kept](templates/50unattended-upgrades.j2#L74 "§doc base.updates-conffiles") · [Debian's point releases](templates/50unattended-upgrades.j2#L21 "§doc base.updates-point-releases") · [the Ubuntu Pro warning](tasks/unattended_upgrades.yml#L103 "§doc base.ubuntu-pro") · [restarts and reboots after updates](tasks/restarts.yml#L2 "§doc base.restarts") · [the restart check](templates/restart-check.j2#L2 "§doc base.restart-check") · [vendor updates](tasks/vendor_updates.yml#L2 "§doc base.vendor-updates") · [the vendor update script](templates/vendor-package-update.sh.j2#L2 "§doc base.vendor-script") · [how a role installs a vendor package](tasks/vendor_package.yml#L2 "§doc base.vendor-package") · [vendor apt repositories](tasks/apt_vendor_repo.yml#L2 "§doc base.apt-vendor-repo") · [standalone tools](tasks/github_release.yml#L2 "§doc base.github-release")
- **Physical servers:** [the boot menu's password](tasks/grub_password.yml#L2 "§doc base.grub-password") · [USBGuard](tasks/usbguard.yml#L2 "§doc base.usbguard") ([how it decides](templates/usbguard-daemon.conf.j2#L5 "§doc base.usbguard-conf"), [the alert](templates/usbguard-alert.j2#L6 "§doc base.usbguard-alert"))
- **Alerts:** [host-alert](templates/host-alert.j2#L6 "§doc base.host-alert") · [disk space](templates/disk-space-alert.sh.j2#L6 "§doc base.disk-alert") · [a failed service](templates/service-failure-alert.sh.j2#L6 "§doc base.failure-alert") · [the clock](templates/time-sync-check.j2#L6 "§doc base.time-sync-check") · [the settings](../common/defaults/main/alerting.yml#L5 "§doc base.alert-settings")
- **Per distribution**, package and service names: `vars/Debian.yml`, `vars/RedHat.yml`, `vars/Suse.yml`.

## Trade-offs

- **Automatic updates can break things**, and `auto` installs vendor releases nobody reviewed; `pinned` trades that for patch latency (see [Choosing auto or pinned](#choosing-auto-or-pinned)).
- **Services restart on their own after updates**, for a moment each, at the update's hour (`update_restart_policy: restart`). `alert` avoids that, and leaves each fix idle until you restart the service.
- **Reboots are yours to schedule.** Kernel fixes need a reboot, which an alert announces; `unattended_upgrades_reboot_enabled` is off by default.
- **Strict reverse-path filtering can drop real traffic on a host with several networks**, when replies would leave through another interface than the requests came in on. Add the missing route, or loosen it on that interface alone: [Hosts on more than one network](../../docs/multiple-networks.md#asymmetric-routes-and-reverse-path-filtering).
- **A host that refuses router advertisements does not pick up IPv6 later on its own.** When a provider turns IPv6 on by SLAAC for a server that had none, set `ipv6_router_advertisements: accept` for it first. Setting it back to `accept` takes effect at once for the network managers; an interface the kernel alone handles (ifupdown) listens again after a reboot.
- **Ordinary accounts cannot mount disks, change their own full name or shell, or use group passwords;** root still can, and a host that needs one of these keeps it with `base_setuid_kept`. On Rocky and AlmaLinux, a package update reinstalls such a program with its bit, and dnf's hook removes it again as the update finishes.
- **On Rocky, AlmaLinux and openSUSE, ordinary accounts keep user namespaces** on every host: restricting them there would stop systemd's own service sandboxing too. A Debian host without a rootless engine cannot run a rootless container or a desktop browser's sandbox until `base_user_namespaces_restricted` is false.
- **A host without SELinux or AppArmor enforcing is not provisioned** until it does, or until `base_mac_enforcing_required` is false for it. Switching SELinux on from disabled needs a relabelling reboot; the run's message says how.
- **Wrong sudo passwords lock an admin out of sudo for 15 minutes** (under `stig`, until another superuser runs `sudo faillock --user <admin> --reset`, or a reboot). With a single superuser under `stig`, a reboot from the provider's console is the way back. SSH logins are never locked.
- **The clock needs its time servers on the internet:** TCP 4460 and UDP 123 out (egress filtering opens both). A network that blocks either, or lets traffic out only through a proxy, leaves the clock without a source, which the hourly check reports; list servers it can reach in `time_servers`. NTS checks each server's TLS certificate, so a host that boots with its clock off by months (a dead hardware clock battery) cannot sync until its clock is set by hand once (`sudo date -s '2026-12-12 10:00'`).
- **A refused module that is already loaded stays loaded** until the next boot; the blocklist stops it loading again.
- **A few modules escape the blocklist on some distributions:** one built into the kernel (Thunderbolt on Rocky and AlmaLinux) is there from boot, and one with a dependency built into it (ksmbd on Debian) can still be loaded by name, by root alone. Nothing loads either on its own, and every run checks that each other module is refused.
- **Debugging is for root:** with `kernel.yama.ptrace_scope` at 2, `strace` and `gdb` attach to a process only under `sudo`. Crash dumps are never kept (`kdump` is stopped, as `kexec` is forbidden), so a kernel crash leaves only its log.
- **`/tmp` is emptied at every boot, and holds at most half the memory.** A program that keeps files there across reboots, or writes very large ones, should use `/var/tmp`; or set `base_tmp_size`, or `base_tmp_in_memory: false` to leave `/tmp` as the distribution has it. It is not `noexec`.
- **Separate volumes need space set aside when the host is built,** and the audit volume's 5 GiB and the reserve are no longer available to `/`. A volume that fills up stops only what writes there, but it does stop it: raise its setting before the alert's threshold becomes a full volume. A volume never shrinks; if one was made too large, only rebuilding the host (or shrinking ext4 by hand, unmounted) takes the space back.
- **Nothing runs from `/var/tmp` or `/var/log`.** A program that unpacks a helper there and runs it fails with "Permission denied"; take `noexec` out of `base_var_tmp_options` (or `base_var_log_options`) for it. A setuid program in an admin's home does not gain its rights (`base_home_options`).
- **Without `sudo`, `ps` and `top` show a project-admin only their own processes,** and a project's account only its own. A tool that runs as an ordinary account and must see every process joins the `proc` group (a service by `SupplementaryGroups=proc` in a drop-in), or `proc_hidepid_enabled: false` shows them to everyone. On an openSUSE Leap host with Compose projects, every account sees every process (above).
- **Only kernel modules signed by the distribution, or with a key Secure Boot trusts, load.** A driver built on the host (DKMS: some GPU, storage or VPN drivers) needs `base_module_signatures_required: false`; the run stops before giving a host with such a module loaded the option.
- **The boot options cost a little speed and very old programs:** wiping freed memory (`init_on_free`) costs a few percent on memory-heavy work, and a program built against a C library from before 2011, in a very old container image for example, crashes without the vsyscall page. Leave either out by name in `base_kernel_boot_options_skipped`. debugfs, which some kernel debugging tools read, is off.
- **With the boot menu's password, recovery entries leave the menu, and editing an entry needs the password.** Keep it in your password manager: without it, the way into a server that no longer starts is a rescue disk. With `grub_password_enabled`, the playbook edits `/etc/grub.d/10_linux` (adding `--unrestricted`), and takes up each newer version the distribution ships at the next run. On a ZFS root (`10_linux_zfs`), whose entries it cannot mark, the run takes the password out again and stops.
- **With USBGuard, a keyboard plugged in for work at the console is blocked** until allowed over SSH (`sudo usbguard allow-device -p <number>`), and so is any new device, a replacement mouse or a UPS's USB cable included. A management board's virtual keyboard is a USB device too: connect it once before the run that switches USBGuard on.
- **Files an account creates are not readable by others** (umask 027). An admin who writes a file that a project's account or a service must read gives it the right mode (`chmod o+r`), or writes it with Ansible.
- **Unused services are masked:** a host that needs one of them back sets `base_unused_services_enabled: true`, then runs `sudo systemctl unmask <name>` and enables it.
- **On Rocky and AlmaLinux, a peer that offers only CBC ciphers, SHA-1 MACs or UMAC-128** (very old network equipment, an old SSH or TLS client) can no longer connect; `crypto_policy_cis_enabled: false` allows them again.
- **ARP answers only for the interface asked.** A setup that relies on one interface answering for another's address (a floating address bound on one interface but reached through another) needs `sysctl: {net.ipv4.conf.all.arp_ignore: 0}`.
- **No program can use io_uring.** One that requires it and has no fallback fails with "operation not permitted"; allow it with `sysctl: {kernel.io_uring_disabled: 0}` (or `1`, root's alone).
- **The escape hatches** each print a warning on every run while turned away from their hardened value; what each gives up is in its measure entry above.

## Going further

- [Kernel sysctl documentation 🡽](https://docs.kernel.org/admin-guide/sysctl/index.html): every setting in the template.
- [Debian UnattendedUpgrades 🡽](https://wiki.debian.org/UnattendedUpgrades) and [dnf-automatic 🡽](https://dnf.readthedocs.io/en/latest/automatic.html).
- [The sbom_scan role](../sbom_scan/README.md): what is still vulnerable after all of this.
