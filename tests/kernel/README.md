# Tests that need a real kernel

[Molecule](../../molecule/README.md) tests the roles in containers, and a container shares its host's kernel. Some things only a kernel of the target distribution can check, and Molecule cannot: these tests run against throwaway virtual machines instead, one per supported distribution.

| Test | What it proves |
|---|---|
| [audit-rules.yml](audit-rules.yml) | The kernel of every supported distribution accepts every rule the [auditd role](../../roles/auditd/README.md) writes, for every `container_platform` |
| [dns.yml](dns.yml) | The [dns role](../../roles/dns/README.md) sends every lookup to the provider over TLS, sets the network's own DNS servers aside, and puts the old resolver back when the provider cannot answer |
| [container-dns.yml](container-dns.yml) | Root Docker's, rootless Podman's and rootless Docker's containers resolve through the host's resolver, any other DNS server is refused and logged, after a reboot too, and [`dns_provider: dhcp`](../../roles/dns/README.md#on-your-runtime) takes it all out |
| [router-advertisements.yml](router-advertisements.yml) | A forged IPv6 router advertisement gives the host neither an address nor a route once the [base role](../../roles/base/README.md#ipv6-router-advertisements) refuses them, whichever of the kernel, systemd-networkd, NetworkManager or dhcpcd listens, and `ipv6_router_advertisements: accept` undoes it live |
| [tailscale-dns.yml](tailscale-dns.yml) | With a DNS provider, [Tailscale](../../roles/tailscale/README.md) answers only the tailnet's names, and that route survives restarts and the dns role |

## Why audit rules need a kernel

The auditd role's rules go into the kernel with `auditctl`, which stops at the first line it refuses and loads nothing after it. One bad line (a comment after a rule, a watch on a directory that one distribution does not have) silently drops every rule below it, and stops every playbook run at "Load audit rules into the running kernel". The rules differ by distribution and by `container_platform`, so the test renders them on each VM, with that VM's own facts, once per platform, and loads each set with [load-audit-rules.sh](load-audit-rules.sh). It names every line the kernel refuses, with the kernel's reason.

It then checks what the privileged network rules record, with [check-network-rules.sh](check-network-rules.sh): a bind, a connect, a raw and a packet socket made as root are recorded; a bind or connect by `/usr/sbin/samhain` (whose port check binds every port every few minutes), a socket option change and a netlink socket are not. Recording those flooded the audit log until the disk was full.

It does that twice: with the rules loaded on their own, and as the auditd role loads them, with `augenrules` merging the distribution's own files in `/etc/audit/rules.d`. openSUSE's holds `-a task,never`, which switched syscall auditing off for every process; the role removes it ([distro_rules.yml](../../roles/auditd/tasks/distro_rules.yml)).

It never loads the final `-e 2` (which would lock the rules until the next reboot), and clears the rules when it is done.

## Why router advertisements need a network manager

Who listens to IPv6 router advertisements differs by distribution, and the kernel's setting alone does not stop a network manager that listens on its own: NetworkManager and systemd-networkd set the kernel's `accept_ra` to 0 and take the advertisements themselves. The test plays the attacker. It lays two virtual cables (veth) on each VM, each with its far end in a network namespace that sends forged advertisements ([send-forged-ra.py](send-forged-ra.py)): one cable handled by the VM's own network manager, the other by the kernel alone. Before the role both take an address and a default route from the forger, so the test can see an attack. After the role neither does. It also runs the role's way back (`accept`) and checks that the manager's cable listens again.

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
