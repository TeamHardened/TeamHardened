# Tests that need a real kernel

[Molecule](../../molecule/README.md) tests the roles in containers, and a container shares its host's kernel. Some things only a kernel of the target distribution can check, and Molecule cannot: these tests run against throwaway virtual machines instead, one per supported distribution.

| Test | What it proves |
|---|---|
| [audit-rules.yml](audit-rules.yml) | The kernel of every supported distribution accepts every rule the [auditd role](../../roles/auditd/README.md) writes, for every `container_platform` |

## Why audit rules need a kernel

The auditd role's rules go into the kernel with `auditctl`, which stops at the first line it refuses and loads nothing after it. One bad line (a comment after a rule, a watch on a directory that one distribution does not have) silently drops every rule below it, and stops every playbook run at "Load audit rules into the running kernel". The rules differ by distribution and by `container_platform`, so the test renders them on each VM, with that VM's own facts, once per platform, and loads each set with [load-audit-rules.sh](load-audit-rules.sh). It names every line the kernel refuses, with the kernel's reason.

It then checks what the privileged network rules record, with [check-network-rules.sh](check-network-rules.sh): a bind, a connect, a raw and a packet socket made as root are recorded; a bind or connect by `/usr/sbin/samhain` (whose port check binds every port every few minutes), a socket option change and a netlink socket are not. Recording those flooded the audit log until the disk was full.

It does that twice: with the rules loaded on their own, and as the auditd role loads them, with `augenrules` merging the distribution's own files in `/etc/audit/rules.d`. openSUSE's holds `-a task,never`, which switched syscall auditing off for every process; the role removes it ([distro_rules.yml](../../roles/auditd/tasks/distro_rules.yml)).

It never loads the final `-e 2` (which would lock the rules until the next reboot), and clears the rules when it is done.

## Running them

You need one throwaway VM per distribution you want to cover (Debian 13, Ubuntu 26.04, Rocky Linux 10, openSUSE Leap 16.0), reachable over SSH with a key, as an account with passwordless sudo. Never a server you use: the test replaces the kernel's audit rules while it runs.

```bash
# inventory: one line per VM
#   debian13 ansible_host=192.168.100.150 ansible_user=labtest
ansible-playbook tests/kernel/audit-rules.yml -i <inventory> --private-key <key>
```

Press Enter at `BECOME password` (the account needs none). Each VM reports `OK: all N rules loaded`, or the refused lines.

### On Proxmox VE

[proxmox-test-vms.sh](proxmox-test-vms.sh) makes such VMs from each distribution's official cloud image. Run it as root on a Proxmox node with DHCP on `vmbr0` and snippets enabled on the `local` storage:

```bash
proxmox-test-vms.sh up rocky10 ~/.ssh/test.pub   # prints the inventory line
proxmox-test-vms.sh down rocky10                 # deletes the VM
```

It downloads each image once and checks it against the publisher's checksum file. `KVM=0` emulates the CPU, for a Proxmox VE that itself runs in a VM without dependable nested virtualisation (each VM then takes some minutes to boot); the other settings are at the top of the script.
