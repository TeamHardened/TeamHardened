# Servers made by hand

Packer's golden images and [launch.yml](../roles/launch/README.md) are one way to get a server: it is hardened from its first boot. Many servers are made another way: a VM created in Hyper-V Manager, Proxmox or vSphere and installed from the distribution's ISO, or a cloud server created in Linode's Cloud Manager or the Hetzner Console from the provider's stock image. The playbook hardens what runs inside such a server on its first run. Some things, though, are settings of the VM or of the provider's account, out of the playbook's reach, and they are easy to miss when clicking through a wizard.

The scripts in [scripts/servers/](../scripts/servers/) cover that part:

| Platform | Script | What it does | Runs on |
|---|---|---|---|
| Hyper-V | [hyperv/Set-TeamHardenedVM.ps1](../scripts/servers/hyperv/Set-TeamHardenedVM.ps1) | creates the VM, or checks and fixes an existing one | the Hyper-V host (Windows PowerShell 5.1 or later) |
| Proxmox VE | [proxmox/th-vm.sh](../scripts/servers/proxmox/th-vm.sh) | creates the VM, or checks and fixes an existing one | a Proxmox VE node, as root |
| vSphere | [vsphere/Set-TeamHardenedVM.ps1](../scripts/servers/vsphere/Set-TeamHardenedVM.ps1) | creates the VM, or checks and fixes an existing one | any machine with PowerCLI |
| Linode, Hetzner Cloud | [first-boot.sh](../scripts/servers/first-boot.sh) | closes the server to everything but your key at its first boot | the new server (a StackScript, or user data) |
| Linode, Hetzner Cloud | [check-cloud-server.py](../scripts/servers/check-cloud-server.py) | checks the server's and the account's settings at the provider, and fixes the safe ones | your own machine (Python 3, no packages) |

The Proxmox and vSphere scripts have not yet been tried on a real node or vCenter: if one misbehaves, the message it prints and your platform's version help fix it.

## How each script reports

Every script checks one setting at a time and prints one line for it, so you can run it again whenever you like (after a change in the GUI, or on a VM someone else made):

| Status | Meaning |
|---|---|
| OK | as it should be |
| FIXED | it was not; this run changed it |
| PENDING | changed, but it takes effect only when the VM is next stopped and started (Proxmox) |
| NEEDS FIX | it is not; the check-only option left it |
| STOP VM | it is not, and the change needs the VM off: shut it down from inside, then run the script again |
| MANUAL | it is not, and only you can change it: the line says how |
| INFO | worth knowing; nothing is wrong (cloud servers) |
| FAILED | the platform refused the change: the line says why |

Each has a check-only option (`-CheckOnly`, `--check-only`, or no `--fix` for the cloud check) that changes nothing. Pass the same options on every run; a few lines in a script of your own that call it for each of the deployment's VMs keep them together.

## A VM on Hyper-V, Proxmox or vSphere

1. **Create it.** Run the platform's script with the VM's name (the host's name in `hosts.yml`) and the installer ISO:

   ```powershell
   # Hyper-V
   .\Set-TeamHardenedVM.ps1 -Name web1 -IsoPath D:\iso\debian-13.8.0-amd64-netinst.iso -SwitchName LAN -Start
   ```

   ```bash
   # Proxmox VE, as root on a node
   ./th-vm.sh --name web1 --iso local:iso/debian-13.8.0-amd64-netinst.iso --bridge vmbr0 --start
   ```

   ```powershell
   # vSphere, after Connect-VIServer
   .\Set-TeamHardenedVM.ps1 -Name web1 -IsoPath "[datastore1] iso/debian-13.8.0-amd64-netinst.iso" -VMHost esx1 -Datastore datastore1 -PortGroup LAN -Start
   ```

2. **Install the distribution** from the VM's console. Give its root file system 16–20 GiB and leave the rest of the 40 GB disk unallocated, for the volumes the playbook makes ([Installing by hand](../roles/base/README.md#separate-volumes-for-what-can-fill-the-disk)). Or give the script a second disk (`-DataDiskGB`, `--data-disk`) and set `storage_disk` for the host to it; then the installer can use the whole first disk.
3. **Shut the VM down from inside** once the installed system has booted (`sudo poweroff`), and run the script again, on Proxmox and vSphere with `--installed` / `-Installed`. It ejects the ISO, makes the disk the only boot device and lowers the memory from what the installer needed to what the server needs ([To install](../REQUIREMENTS.md#target-server--at-a-glance)). Hyper-V's script finds out by itself that the system is installed: the installer has written the distribution's boot entry.
4. **Start it** and run the playbook's first run ([First run](../README.md#quick-start)).

A VM imported from a Hyper-V golden image (`Import-VM -Copy -GenerateNewId`) is installed already: run the script on it before its first start, and it fixes the settings the export carried. A Hyper-V VM made from a disk image instead (a distribution's cloud image, a copied VHDX) has no boot entry of its own, as its disk boots through the fallback loader: give the Hyper-V script `-Installed` too, or it counts the VM as not installed yet.

### What the hypervisor scripts set, and why

| Setting | Why |
|---|---|
| UEFI firmware with **Secure Boot**, with the Microsoft UEFI CA keys (Hyper-V's `MicrosoftUEFICertificateAuthority` template, Proxmox's pre-enrolled keys) | The firmware starts only a boot loader and kernel signed by a key it trusts: a rootkit that replaced them would not start. The Linux distributions' boot loader (shim) is signed by Microsoft's UEFI CA; Hyper-V's default Windows template refuses it. A VM made with BIOS firmware cannot be switched: the script says to reinstall. |
| **Static memory** (no dynamic memory, no ballooning) | The playbook checks and sizes its services by the memory the guest sees. Dynamic memory changes it under a running server, and a host short of memory can then squeeze the guest until its services are killed. |
| More memory **while installing** | Installers need more than the system they install; Ubuntu's, given too little, finishes without an error and the server then cannot boot ([To install](../REQUIREMENTS.md#target-server--at-a-glance)). |
| A **static MAC address** (Hyper-V) | The guest's network configuration and a DHCP reservation are tied to it, and Hyper-V Replica and a move to another host keep it. |
| **Guards** on the network: MAC spoofing off, DHCP guard and router guard on (Hyper-V); the VM firewall's MAC filter, router advertisements dropped, DHCP server replies dropped (Proxmox); the port group rejecting promiscuous mode, MAC changes and forged transmits (vSphere, checked only) | An attacker who takes over the server must not be able to reach further on the network: by sending as another machine, by answering other machines' DHCP requests with themselves as the gateway, or by announcing themselves as the IPv6 router. Each of these would put the attacker in the middle of other machines' traffic. |
| **Shut down, never save**, when the host stops (Hyper-V) | A saved VM's memory goes to a file on the host's disk, with the keys and passwords that were in it. |
| **No checkpoints or snapshots with memory** | The same: they save the memory. A restored one also rolls the server back to an older state, with old passwords, keys and security updates undone. Production checkpoints (Hyper-V) save only the disk, with the file systems made consistent. |
| **Guest Service Interface off** (Hyper-V) | It lets the host copy files into the guest, around every permission inside it. |
| **No USB tablet, floppy, serial or parallel port, USB controller** (Proxmox, vSphere) | Devices a server never uses. Each is emulated by code in the hypervisor that the guest can reach, a place for a guest to break out. |
| VMware's **isolation settings** (vSphere): no copy and paste or drag and drop through the console, no disk shrinking or wiping from the guest, the guest cannot disconnect its devices, one console at a time, the host's details hidden | From VMware's security configuration guide: each closes a channel between the guest and the host or the console. |
| **CPU type x86-64-v3** (Proxmox) | Rocky Linux and AlmaLinux 10 refuse to start on older CPU types, and Proxmox's default, x86-64-v2-AES, is one. |
| The **QEMU guest agent** (Proxmox), VMware Tools (vSphere) | Proxmox and vSphere learn the VM's address through them, and backups freeze its file systems first. Install `qemu-guest-agent` or `open-vm-tools` in the guest. |
| The **ISO ejected** and the disk first, once installed | So the installer cannot start again at a reboot. Only while the VM is off: ejecting while the installer still runs leaves it unable to restart ("Failed to execute shutdown binary"), harmless but alarming. |
| A dynamic VHDX with **1 MB blocks** (Hyper-V) | The block size Microsoft advises for Linux file systems; the default, 32 MB, makes the file grow in large steps. |

## A cloud server from the provider's stock image

A stock image boots with root logins over SSH (on Linode, with the password you typed into Cloud Manager) and with the distribution's own open ports. Bots try every new cloud address within minutes, and the server stays like that until the playbook's first run. [first-boot.sh](../scripts/servers/first-boot.sh) closes that gap at the server's first boot:

- It creates your first admin account (the name it has in the deployment's `admin_users`) with your SSH public key, and lets it use sudo without a password for now: it has no password yet, and the first run needs root.
- It turns off root logins and password logins over SSH, and checks that sshd took the change.
- It lets the firewall allow SSH alone: UFW on Debian and Ubuntu (installed on Debian, whose images have none), firewalld's zone with SSH alone on Rocky Linux and openSUSE.

**On Linode**, make it a StackScript once: Cloud Manager, StackScripts, Create StackScript, paste the file, and select the images it may run on (Debian 13, Ubuntu 26.04, Rocky Linux 10, openSUSE Leap). When you create a Linode, choose it under *StackScripts, Account*, then fill in the account name and the key. **On Hetzner Cloud** (or with Linode's *Add User Data*), fill in the two values at the top of the file (`ADMIN_NAME`, `ADMIN_SSH_KEY`) and paste the whole file as the server's *Cloud config*; cloud-init runs it once at first boot. Its output is in `/var/log/teamhardened-first-boot.log` on the server.

Then the first run logs in as that account, with your key, rather than as root with a password. At *BECOME password* press Enter:

```bash
ssh <your-admin-name>@<server>                 # once, to check and trust the host's key
ansible-playbook playbook.yml -i inventories/production -u <your-admin-name>
```

At its end the run removes the passwordless sudo ([The image account's passwordless sudo removed](../roles/users/tasks/image_account_sudo.yml#L11 "§doc users.image-sudo"), the same way it removes cloud-init's) and the script's SSH settings, which its own sshd configuration replaces. From then on your account works like every admin's: its next login enrolls TOTP and sets its sudo password.

### Checking the server at the provider

[check-cloud-server.py](../scripts/servers/check-cloud-server.py) reads the server's settings through the provider's API. The token comes from `LINODE_TOKEN` or `HCLOUD_TOKEN`, or a file named with `--token-file`, never the command line. A read-only token is enough to check; `--fix` needs one that may write.

```bash
LINODE_TOKEN=$(cat ~/.config/linode-token) scripts/servers/check-cloud-server.py linode web1
HCLOUD_TOKEN=$(cat ~/.config/hcloud-token) scripts/servers/check-cloud-server.py hetzner web1 --fix
```

| Check | Platform | Why |
|---|---|---|
| Your login has **two-factor authentication** | Linode (Hetzner's API cannot see it: the script reminds you) | Whoever has your provider password can open every server's console, reset its root password, and read its disks from a snapshot. The servers are no safer than that login. |
| The **Lish console** accepts keys only | Linode | Otherwise the same password also opens every server's console. |
| The server boots the **distribution's kernel** (GRUB 2) | Linode (`--fix`) | Linode's own kernel never gets the distribution's security updates, and the firewall's kernel modules cannot load into it. A reboot from Cloud Manager makes the change. |
| **Protected** from deletion and rebuilding | Hetzner (`--fix`) | A mistaken click or a stolen API token cannot delete the server or reinstall it from another image. |
| The **rescue system** is off | Hetzner (`--fix`) | Its next reboot would start Hetzner's rescue system, which can read and change the disk. |
| A **provider firewall** in front | both (checked only) | UFW filters on the host already. A Cloud Firewall (Linode) or Hetzner Firewall filters before the traffic reaches it, and nothing on a compromised server can turn it off. Allow your SSH port, and 80 and 443 for a website. |
| A **disk for the playbook's volumes** | both (checked only) | The stock images give the root file system the whole disk, so the containers and the audit log share it and one filling it stops the other ([Separate volumes](../roles/base/README.md#separate-volumes-for-what-can-fill-the-disk)). A Linode raw disk or a Hetzner Volume, named in `storage_disk`, separates them. |
| **Backups** | both (information) | A copy kept elsewhere: the provider's backups or the playbook's [backup role](../roles/backup/README.md). |

## Security threats addressed

| Threat | Mitigation |
|---|---|
| A new cloud server is open to password guessing until its first run | first-boot.sh: key logins only, no root, the firewall open to SSH alone, from its first boot |
| A boot loader or kernel replaced by a rootkit | Secure Boot with the distribution's signed boot chain |
| A compromised server attacks its neighbours on the network | The hypervisor's guards: no spoofed MAC addresses, no DHCP answers, no router advertisements |
| The server's memory, with its keys, written to the host's disk | Shut down instead of save; no checkpoints or snapshots with memory |
| The host or console reaching into the guest | Guest Service Interface off; vSphere's isolation settings; and from inside the guest, whatever the hypervisor is set to, [the playbook's own refusal](../roles/base/README.md#the-hosting-platforms-ways-in) |
| A guest breaking out through emulated hardware | Devices a server does not use removed |
| The installer starting again at a reboot, or a server that cannot boot after install | The ISO ejected once installed, while the VM is off; enough memory to install |
| The provider account stolen | Two-factor authentication and key-only console access, checked |
| The server deleted or reimaged by mistake or with a stolen token | Hetzner's protection, set by `--fix` |
