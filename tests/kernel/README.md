# Tests that need a real kernel

[Molecule](../../molecule/README.md) tests the roles in containers, and a container shares its host's kernel. Some things only a kernel of the target distribution can check, and Molecule cannot: these tests run against throwaway virtual machines instead, one per supported distribution.

| Test | What it proves |
|---|---|
| [audit-rules.yml](audit-rules.yml) | The kernel of every supported distribution accepts every rule the [auditd role](../../roles/auditd/README.md) writes, for every `container_platform` |
| [dns.yml](dns.yml) | The [dns role](../../roles/dns/README.md) sends every lookup to the provider over TLS, sets the network's own DNS servers aside, and puts the old resolver back when the provider cannot answer; where systemd-networkd runs, a network's own server set statically on the link and named as a custom server is accepted with `opportunistic` and refused under `strict` |
| [container-dns.yml](container-dns.yml) | Root Docker's, rootless Podman's and rootless Docker's containers resolve through the host's resolver, any other DNS server is refused and logged, after a reboot too, and [`dns_provider: dhcp`](../../roles/dns/README.md#on-your-runtime) takes it all out |
| [router-advertisements.yml](router-advertisements.yml) | A forged IPv6 router advertisement gives the host neither an address nor a route once the [base role](../../roles/base/README.md#ipv6-router-advertisements) refuses them, whichever of the kernel, systemd-networkd, NetworkManager or dhcpcd listens, and `ipv6_router_advertisements: accept` undoes it live |
| [base-hardening.yml](base-hardening.yml) | On a host the playbook provisioned, the [base role](../../roles/base/README.md)'s kernel measures work: no refused module loads (from an ordinary account's socket, root's mount or `modprobe`), the kernel booted with its options and refuses a module whose signature was cut off, `/proc` hides other accounts' processes, `/tmp` gives no setuid or device rights, `/var/tmp` and `/var/log` none and run no program, `/home` none, io_uring is refused, no network came up before the real system (where dracut builds the initramfs), the clock follows an NTS-authenticated server, and SELinux or AppArmor enforces |
| [check-run.py](check-run.py) | On hosts the playbook provisioned, the preview of a run (`--check --diff`) passes, and reaches the base role's module check and the firewall prune instead of skipping them |
| [storage.yml](storage.yml) | On a host the playbook provisioned from a golden image that left free space, the [base role](../../roles/base/README.md#separate-volumes-for-what-can-fill-the-disk)'s volumes work: `/var/log/audit` and the container storage come up at boot from their own volumes, with their mount options and SELinux labels, nothing is left hidden under them, auditd writes to its volume, and a project's build account still builds an image with `/var/tmp` `noexec` |
| [pasta-signal.yml](pasta-signal.yml) | On a Podman host the playbook provisioned, Podman can stop, restart and recreate the last container on an account's networks: pasta's AppArmor profile lets Podman's signal through once the [projects role](../../roles/projects/README.md#pasta-signal) adds its rule |
| [tailscale-dns.yml](tailscale-dns.yml) | With a DNS provider, [Tailscale](../../roles/tailscale/README.md) answers only the tailnet's names, and that route survives restarts and the dns role |

## Why audit rules need a kernel

The auditd role's rules go into the kernel with `auditctl`, which stops at the first line it refuses and loads nothing after it. One bad line (a comment after a rule, a watch on a directory that one distribution does not have) silently drops every rule below it, and stops every playbook run at "Load audit rules into the running kernel". The rules differ by distribution and by `container_platform`, so the test renders them on each VM, with that VM's own facts, once per platform, and loads each set with [load-audit-rules.sh](load-audit-rules.sh). It names every line the kernel refuses, with the kernel's reason.

It then checks what the privileged network rules record, with [check-network-rules.sh](check-network-rules.sh): a bind, a connect, a raw and a packet socket made as root are recorded; a bind or connect by `/usr/sbin/samhain` (whose port check binds every port every few minutes), a socket option change and a netlink socket are not. Recording those flooded the audit log until the disk was full.

It does that twice: with the rules loaded on their own, and as the auditd role loads them, with `augenrules` merging the distribution's own files in `/etc/audit/rules.d`. openSUSE's holds `-a task,never`, which switched syscall auditing off for every process; the role removes it ([distro_rules.yml](../../roles/auditd/tasks/distro_rules.yml)).

It never loads the final `-e 2` (which would lock the rules until the next reboot), and clears the rules when it is done.

## Why router advertisements need a network manager

Who listens to IPv6 router advertisements differs by distribution, and the kernel's setting alone does not stop a network manager that listens on its own: NetworkManager and systemd-networkd set the kernel's `accept_ra` to 0 and take the advertisements themselves. The test plays the attacker. It lays two virtual cables (veth) on each VM, each with its far end in a network namespace that sends forged advertisements ([send-forged-ra.py](send-forged-ra.py)): one cable handled by the VM's own network manager, the other by the kernel alone. Before the role both take an address and a default route from the forger, so the test can see an attack. After the role neither does. It also runs the role's way back (`accept`) and checks that the manager's cable listens again.

## Why the base role's measures need a provisioned host

Most of the base role's kernel measures take effect only at boot (the kernel's options, signed modules only, `/tmp` in memory), and the rest depend on each other (the blocklist, `/proc`, chrony's NTS). So this test does not apply the role itself: it runs on a VM that `playbook.yml` provisioned and that has rebooted since, and reads the deployment's own settings (`base_kernel_modules_allowed`, `base_kernel_boot_options_skipped` and the switches) from its inventory. Run it with the same inventory and connection as the playbook, after `scripts/ansible-connect.py`.

Each check plays the attack the measure stops, then reads what the kernel did:

- **Modules:** an ordinary account opens a socket of each refused protocol, and root mounts each refused filesystem and asks for each refused module by name; none may be in `/proc/modules` afterwards. One the kernel does not have, or has built in, is skipped. On a host where the blocklist fails, the test unloads what it loaded; one the kernel keeps in use (sctp) stays until the next boot, and the report names it.
- **Signed modules only:** a module the distribution signed (`dummy`, `ifb` or `nlmon`, whichever is not loaded), with its signature cut off by [base-hardening-probe.py](base-hardening-probe.py), must be refused with "Key was rejected by service". It is tried only once the kernel enforces signatures, so a failing host never loads it.
- **/proc, /tmp, /var/tmp, /var/log, /home, io_uring:** the probe, run as `nobody`, counts other accounts' processes (none, while a member of the `proc` group sees them), runs a setuid copy of `id` from `/tmp` (it must not report root), opens a device file made there (refused), does the same in `/var/tmp`, `/var/log` and `/home` and runs a program copied there (refused in `/var/tmp` and `/var/log`), and sets up an io_uring (refused).
- **The hosting platform's ways in:** systemd's generator made no socket for sshd at boot, and cloud-init, where installed, takes no user data.
- **The clock, SELinux or AppArmor:** chrony's selected source must be one it authenticated with NTS (unless `time_nts_enabled: false`), and the kernel must enforce SELinux, or AppArmor with profiles in enforce mode.

```bash
scripts/ansible-connect.py -i <inventory> -l <test host>
ansible-playbook tests/kernel/base-hardening.yml -i <inventory> -l <test host>
```

The test fails with every problem it found, for example `boot options missing from /proc/cmdline (reboot after the run?)`.

## Why the storage volumes need a provisioned host

The base role makes the volumes from the host's own disks, which a container does not have, and only on a host whose installer left free space: one built from a golden image ([The disk](../../packer/README.md#the-disk-a-root-of-fixed-size-the-rest-left-free)), or with a second disk in `storage_disk`. Like the base role's test, it runs on such a VM after `playbook.yml` and a reboot, and reads `storage_layout`, `container_platform` and `base_var_tmp_options` from the inventory:

- **Mounted at boot:** each volume is mounted from a logical volume of its name, ext4, with its options, and has its line in `/etc/fstab`. The host must have booted after `/etc/fstab` last changed, so the mounts came from the boot, not from the playbook's run. A bind mount of `/` shows what each mount covers: the audit records the role moved must not still be there.
- **Labels and auditd:** where SELinux is enabled, `restorecon -n` finds no file with a label other than the policy's, and `/var/log/audit` is `auditd_log_t`. A message sent with `auditctl -m` must arrive in `audit.log`, on the audit volume.
- **What runs:** a program copied onto the audit volume is refused, a device file on either volume does not open, and a program on the container volume runs, since every container's programs live there.
- **A build with `/var/tmp` `noexec`:** on Podman hosts, the first `ct-build-<project>` account builds an image that copies a script from its context and runs it, then runs it again straight from the bind-mounted context. It uses an image the account already holds (one with `/bin/sh`) and pulls nothing; without one, the report says the build was skipped.

```bash
scripts/ansible-connect.py -i <inventory> -l <test host>
ansible-playbook tests/kernel/storage.yml -i <inventory> -l <test host>
```

## Why pasta's AppArmor rule needs a kernel

On Ubuntu 26.04, pasta's AppArmor profile refused the signal Podman sends it when the last container on an account's networks stops, so a restart failed and left the service down, as a forced recreate does. Molecule's containers load no AppArmor profiles, so they cannot show it. [pasta-signal.yml](pasta-signal.yml) runs a throwaway container as `ct-pull`, which runs no other, on a network of its own, with an image `ct-pull` already holds. It stops, starts, restarts and recreates the container, and fails on a "kill network process" error or an AppArmor denial for pasta in the audit log. It removes the container and the network afterwards, and reports hosts without Podman projects as skipped.

```bash
scripts/ansible-connect.py -i <inventory> -l <test host>
ansible-playbook tests/kernel/pasta-signal.yml -i <inventory> -l <test host>
```

## Why a check run needs a provisioned host

Before a full run, an admin previews it with `--check --diff`: nothing changes, and the output shows what would (the firewall prune lists each rule it would delete). In check mode Ansible skips the `command` and `shell` modules, since it cannot know what they would change. A read-only command whose answer a later check reads must say it runs anyway (`check_mode: false`), or the check finds no answer and fails the preview on every host, though every real run passes. That happened to the base role's module check, which asks the module loader (`modprobe -n`) about each refused module: a kernel question a container cannot answer, so Molecule's check step (in [first_site](../../molecule/README.md#moleculefirst_site--a-first-website-from-the-prompts-alone-playbookyml-users--firewall--projects--mail_relay-roles)) covers only the roles a container runs.

[check-run.py](check-run.py) runs `playbook.yml --check --diff` with your arguments, shows the run, and fails when:

- the run failed on a host;
- the module check did not answer on a host. On a provisioned host the blocklist is already written, so the check must not wait for a real run, as it does on a first run;
- the firewall prune was skipped on a host. So the script refuses `--tags` and `--skip-tags`: the prune runs on full runs only.

It also lists, per host, the tasks that say they would change something. On a host the playbook just provisioned there should be none: each one is either a task whose check mode predicts a change the real run does not make, or a real change still waiting. Two kinds are expected:

- deletions of UFW rules that are already gone, because `community.general.ufw` in check mode cannot tell that a rule it is asked to delete is not there: on every host the gui role's "Remove UFW rules for the RDP port", and on Rocky and AlmaLinux the firewall role's "Remove the default rules of EPEL's ufw package";
- the download of a vendor's signing key to its staging file (Tailscale, Docker, cloudflared, CrowdSec, the SBOM scanner), on hosts with that role: the download has `force: true`, so that a changed key is noticed, and `ansible.builtin.get_url` in check mode cannot compare the file without downloading it, so it always predicts a change.

```bash
scripts/ansible-connect.py -i <inventory> -l <test host>
tests/kernel/check-run.py -i <inventory> -l <test host> --ask-vault-pass
```

## Running them

You need one throwaway VM per distribution you want to cover (Debian 13, Ubuntu 26.04, Rocky Linux 10, openSUSE Leap 16.1), reachable over SSH with a key, as an account with passwordless sudo. Never a server you use: the test replaces the kernel's audit rules while it runs.

```bash
# inventory: one line per VM
#   debian13 ansible_host=192.168.100.150 ansible_user=labtest
ansible-playbook tests/kernel/audit-rules.yml -i <inventory> --private-key <key>
```

Press Enter at `BECOME password` (the account needs none). Each VM reports `OK: all N rules loaded`, or the refused lines.

### Tailscale beside a DNS provider

tailscale-dns.yml enrolls each VM in a Headscale of its own, so it needs no Tailscale account: run one where the VMs reach it, with [headscale.yaml](headscale.yaml), then create a user and a key. Plain HTTP on a private network: never for a real tailnet.

```bash
docker run -d --name test-headscale -p 8080:8080 \
  -e HEADSCALE_SERVER_URL=http://<this machine's address>:8080 \
  -v "$PWD/tests/kernel/headscale.yaml:/etc/headscale/config.yaml:ro" \
  headscale/headscale:v0.29.5 serve
docker exec test-headscale headscale users create test
docker exec test-headscale headscale preauthkeys create --user 1 --reusable --expiration 24h

ansible-playbook tests/kernel/tailscale-dns.yml -i <inventory> --private-key <key> \
  -e headscale_url=http://<this machine's address>:8080 -e headscale_authkey=<the key>
```

### On Proxmox VE

[proxmox-test-vms.sh](proxmox-test-vms.sh) makes such VMs from each distribution's official cloud image. Run it as root on a Proxmox node with DHCP on `vmbr0` and snippets enabled on the `local` storage:

```bash
proxmox-test-vms.sh up rocky10 ~/.ssh/test.pub   # prints the inventory line
proxmox-test-vms.sh down rocky10                 # deletes the VM
```

It downloads each image once and checks it against the publisher's checksum file. `KVM=0` emulates the CPU, for a Proxmox VE that itself runs in a VM without dependable nested virtualisation (each VM then takes some minutes to boot); the other settings are at the top of the script.
