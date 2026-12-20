# Packer — Golden Image Builds

## What this directory does

This directory builds **golden images**: pre-configured machine images that have the four bootstrap Ansible roles baked in. When you launch a new server from a golden image, it already has base OS hardening, your admin accounts, hardened SSH, and the firewall configured. You skip straight to the remaining provisioning steps.

**Optional.** Golden images are for servers you are about to create. Servers you already have need no image: list them in the deployment's `hosts.yml` and run `playbook.yml`, whose first run applies the same bootstrap roles.

### The two-phase approach

1. **Image build** (Packer + bootstrap.yml): runs once when bootstrap roles change. Produces a cloud image, snapshot, or VM template depending on the platform.

2. **Full provisioning run** (ansible-playbook + playbook.yml): runs on every new node. Installs the container runtime (rootless Podman by default), IDS, scanning tools, and any feature roles. Consumes the golden image as its starting point.

This separation means a new server is hardened from its first boot (key-only SSH, TOTP enrollment for its admins, the firewall), never open to the internet with the provider's defaults while it waits for its first run, which logs in as your admin account rather than as root with a password. On platforms that install from an ISO it also saves the OS install. It does not save the full provisioning run, whose work depends on the deployment: in the Hyper-V lab that run took about 8 minutes on Debian 13 and 20 on Ubuntu 26.04.

---

## What is NOT baked into the golden image

The following are intentionally left out of the Packer build and applied during the full provisioning run:

| Not baked in | Why |
|---|---|
| The container runtime (Podman, or Docker CE) | Which runtime, its projects and their accounts are per-deployment decisions |
| auditd | Audit rules reference deployment-specific paths |
| IDS (fail2ban, Suricata, Samhain) | Configuration references live IP addresses and deployment context |
| Security scanning (AIDE, Lynis, rkhunter, ClamAV) | AIDE baseline requires a clean post-deployment state |
| mail_relay (Postfix SMTP relay) | Requires vault credentials |
| Cloudflare Tunnel | Requires vault credentials (tunnel token) |
| Tailscale | Requires vault credentials (auth key) |
| BunkerWeb WAF | Requires deployment-specific hostnames |
| Backups | Requires repository credentials from vault |
| Vault secrets | Never baked into images |
| The storage volumes (`/var/log/audit`, container storage) | Sized for each server's own disk on its first run: see [The disk](#the-disk-a-root-of-fixed-size-the-rest-left-free) |

---

## The disk: a root of fixed size, the rest left free

The installers give the root file system a fixed share of the disk and leave the rest unused. On each server's first run, the base role turns that space into separate volumes for the audit history and the container storage, so a project that fills its storage cannot fill the disk that logging and auditing write to ([Separate volumes for what can fill the disk](../roles/base/README.md#separate-volumes-for-what-can-fill-the-disk)). The space has to be left when the disk is first partitioned: Rocky's XFS root can never shrink, and ext4 shrinks only while unmounted.

The image itself gets no volumes (`base_image_build` in [bootstrap.yml](bootstrap.yml)): made during the build, they would be sized for the build's disk and copied into every server. A server whose disk is larger than the template's gets the extra space too, as a new partition at the end of its disk.

| Installer | Root | Left free |
|---|---|---|
| [Rocky](http/rocky10-ks.cfg#L90 "§doc packer.rocky-partitions") | 20 GiB XFS and 2 GiB swap, on LVM | the rest of the volume group |
| [Debian](http/debian13-preseed.cfg#L105 "§doc packer.debian-partitions") | about 22 GB for root and swap together, on LVM | the rest of the volume group |
| [Ubuntu](http/ubuntu26-cloud-init/user-data#L65 "§doc packer.ubuntu-partitions") | half the volume group (Subiquity's `scaled` sizing) | the other half |
| [openSUSE](http/opensuse16-agama.jsonnet#L42 "§doc packer.opensuse-partitions") | 20 GiB btrfs with snapshots, and 2 GiB swap | the rest of the disk, unpartitioned |

The build disks are 50 GB by default (`<platform>_disk_size`), thinly provisioned, so a server made from the template unchanged still has room for both volumes: 5 GiB for the audit history, at least 10 GiB for the container storage, and a fifth of the space kept in reserve. Linode and Hetzner start from the provider's image, whose root fills the disk: their servers run with one file system, and say so on every run, until the launch role gives them a second disk.

### The CIS layout

With `storage_layout: cis` in the deployment's `settings.yml`, the ISO builds serve each installer's `-cis` twin instead, on a 64 GB disk unless `<platform>_disk_size` says otherwise. Packer reads the setting from the deployment's `settings.yml` (or `prompted.yml`), as a line of its own at the file's top level. Each twin gives every area the CIS benchmark separates a volume of a fixed size: root 10 GiB, `/var` 10 GiB, `/var/tmp` 2 GiB, `/var/log` 4 GiB, `/var/log/audit` 5 GiB, `/home` 2 GiB and 2 GiB of swap, on LVM, the rest of the volume group left free for the container storage. The base role checks the layout on every run, grows each volume to its setting and gives each CIS's mount options ([the CIS layout](../roles/base/README.md#separate-volumes-for-what-can-fill-the-disk)).

| Installer | How it gets fixed sizes |
|---|---|
| [Rocky](http/rocky10-ks-cis.cfg#L90 "§doc packer.rocky-cis-partitions") | `logvol` lines; `reqpart` adds what the firmware needs |
| [Debian](http/debian13-preseed-cis.cfg#L105 "§doc packer.debian-cis-partitions") | an expert recipe, set when partman starts, with an EFI system partition on UEFI machines only; a last volume, `unallocated`, takes what is left (partman gives it to the last volume otherwise) and the base role removes it |
| [Ubuntu](http/ubuntu26-cloud-init-cis/user-data#L65 "§doc packer.ubuntu-cis-partitions") | Subiquity's full action list, written for UEFI; on a BIOS machine an early command rewrites it with a `bios_grub` partition |
| [openSUSE](http/opensuse16-agama-cis.jsonnet#L42 "§doc packer.opensuse-cis-partitions") | an LVM volume group in Agama's profile; root stays btrfs with snapshots |

Each twin is its base file with only the partitioning changed: `ci/check-installer-pairs.py` (run by `ci/check-packer.sh`) fails when they differ anywhere else, and `--fix` copies the rest from the base file. Change the base file, then run it. Linode and Hetzner build from the provider's image, which has no CIS layout: the base role stops their build, and their servers, with `storage_layout: cis`.

## How the files are laid out

Packer reads either one file or every `.pkr.hcl` in one directory, so each platform is a directory: `packer/builds/<platform>/` holds its `build.pkr.hcl`, its `variables.pkr.hcl`, and `common.pkr.hcl`, a copy of the variables every platform shares. They're copies, not links, so a Windows checkout gets them too. Edit `packer/variables/common.pkr.hcl`, never a copy, then refresh the copies with `for d in packer/builds/*/; do cp packer/variables/common.pkr.hcl "$d"; done`; `ci/check-packer.sh` fails until they match. Always give Packer the directory, as the commands below do. `packer/vars/<platform>.pkrvars.hcl.example` is the values file to copy and fill in, and `sh ci/check-packer.sh` validates every platform, as CI does.

## Prerequisites

- **Packer** ≥ 1.11: https://developer.hashicorp.com/packer/install
- **Ansible**: `pip install ansible`
- **Ansible collections**: `ansible-galaxy collection install -r requirements.yml`
- **A deployment** (`inventories/production`, or `-var deployment=inventories/<name>`) whose `settings.yml` or `prompted.yml` holds `admin_users` (with real SSH public keys) and, if not the default, `admin_group`

Platform-specific prerequisites:
- **Linode**: Linode API token (scopes: Linodes:read_write, Images:read_write)
- **Hetzner**: Hetzner Cloud API token (Read/Write)
- **Proxmox**: Proxmox VE API access; the build machine must be routable to Proxmox; network path from the build VM to Packer's HTTP server
- **vSphere**: vCenter credentials; same HTTP server reachability requirement as Proxmox
- **VirtualBox**: VirtualBox installed locally (not available in CI)
- **Hyper-V**: Windows host with Hyper-V enabled, your account in its "Hyper-V Administrators" group, and WSL for Ansible (not available in CI)

---

## Quick start — per platform

### Linode

```bash
# 1. Copy and fill in credentials
cp packer/vars/linode.pkrvars.hcl.example packer/vars/linode.pkrvars.hcl
# Edit packer/vars/linode.pkrvars.hcl: set linode_token, region, image

# 2. Ensure admin_users is in the deployment's settings.yml (or prompted.yml)

# 3. Initialise Packer (downloads the Linode plugin)
packer init packer/builds/linode/

# 4. Build the image
packer build -var-file=packer/vars/linode.pkrvars.hcl packer/builds/linode/

# 5. Note the image label in the output — find it in Linode Cloud Manager → Images
```

### Hetzner Cloud

```bash
cp packer/vars/hetzner.pkrvars.hcl.example packer/vars/hetzner.pkrvars.hcl
# Edit: set hcloud_token, location, server_type

packer init packer/builds/hetzner/
packer build -var-file=packer/vars/hetzner.pkrvars.hcl packer/builds/hetzner/
# Note the snapshot name in the output — visible in Hetzner Cloud Console → Images (Snapshots)
```

### Proxmox VE

Additional prerequisites:
- An ISO URL the Proxmox node can download (`proxmox_iso_url`, with its `proxmox_iso_checksum`): the node fetches and checks it into `proxmox_iso_storage` itself
- The machine running Packer must be reachable from the Proxmox build VM on ports 8080–8090 (HTTP preseed server)
- **Debian 13** builds unattended as it is (its boot command is in `packer/builds/proxmox/`). For Rocky Linux, Ubuntu or openSUSE, write the boot command first (`os_family` picks it); until then the build waits at the installer's menu
- A Proxmox VE that itself runs in a VM without dependable nested virtualisation (a test lab) needs `proxmox_disable_kvm = true`: the build VM's CPU is emulated, an install takes about 25 minutes and the whole build about an hour

```bash
cp packer/vars/proxmox.pkrvars.hcl.example packer/vars/proxmox.pkrvars.hcl
# Edit: proxmox_api_url, proxmox_username, proxmox_password, proxmox_node,
#        proxmox_storage_pool, proxmox_iso_url, proxmox_iso_checksum

packer init packer/builds/proxmox/
packer build -var-file=packer/vars/proxmox.pkrvars.hcl packer/builds/proxmox/
# The result is a VM template in Proxmox — clone it to create new nodes
```

### vSphere

Additional prerequisites:
- Packer must be running on a machine in the same network as your ESXi hosts
- Write the `boot_command` in `packer/builds/vsphere/` for your OS first: none is written yet, so the build waits at the installer's menu (`packer/builds/proxmox/` has Debian 13's)

```bash
cp packer/vars/vsphere.pkrvars.hcl.example packer/vars/vsphere.pkrvars.hcl
# Edit: vsphere_server, vsphere_username, vsphere_password, vsphere_datacenter,
#        vsphere_cluster, vsphere_datastore, vsphere_iso_url, vsphere_iso_checksum

packer init packer/builds/vsphere/
packer build -var-file=packer/vars/vsphere.pkrvars.hcl packer/builds/vsphere/
# The result is a vSphere VM template — clone to create new VMs
```

### VirtualBox (local)

Additional prerequisites:
- VirtualBox installed on the build machine
- Write the `boot_command` in `packer/builds/virtualbox/` for your OS first: none is written yet, so the build waits at the installer's menu (`packer/builds/proxmox/` has Debian 13's)

```bash
cp packer/vars/virtualbox.pkrvars.hcl.example packer/vars/virtualbox.pkrvars.hcl
# Edit: vbox_iso_url, vbox_iso_checksum

packer init packer/builds/virtualbox/
packer build -var-file=packer/vars/virtualbox.pkrvars.hcl packer/builds/virtualbox/
# Result: OVF/OVA in packer/output-virtualbox/
```

### Hyper-V (Windows, local)

Ubuntu 26.04, Debian 13, Rocky Linux 10 and openSUSE Leap 16.1 have a Hyper-V `boot_command`. AlmaLinux 10 uses Rocky's kickstart and boot command (`os_family = "rhel"`), but has not been tried.

Additional prerequisites:
- Windows 10/11 Pro or Enterprise with the Hyper-V feature
- Your Windows account in the local "Hyper-V Administrators" group (sign out and in after adding it). Being an administrator is not enough: User Account Control hands your ordinary, unelevated programs, WSL included, a token with the Administrators group turned off.
- WSL, with this repository cloned in its default distribution and the toolchain installed there (`.venv`, [Commands](../CLAUDE.md#commands)). Ansible does not run on Windows: the build runs it in WSL through [ansible-playbook-wsl.cmd](scripts/ansible-playbook-wsl.cmd), and Ansible reaches Packer's SSH proxy, on Windows' own 127.0.0.1, through Windows ([tcp-relay.ps1](scripts/tcp-relay.ps1)).
- A virtual switch with internet access. The "Default Switch" works: allow `packer.exe` when Windows' firewall asks, the first time, so the VM can fetch its install answers.

Run it from PowerShell, in the repository's WSL path, with Packer's ISO cache and the exported VM on a Windows disk (Hyper-V's own service reads and writes them, and cannot reach `\\wsl.localhost\` paths):

```powershell
Set-Location \\wsl.localhost\<distribution>\home\<you>\TeamHardened
Copy-Item packer\vars\hyperv.pkrvars.hcl.example packer\vars\hyperv.pkrvars.hcl
# Edit: hyperv_iso_url and os_family (Ubuntu, Debian, Rocky or openSUSE), hyperv_switch_name,
# hyperv_output_directory (e.g. C:/HyperV/golden-ubuntu), deployment

$env:PACKER_CACHE_DIR = "$env:LOCALAPPDATA\packer\cache"
packer init packer/builds/hyperv/
packer build '-var-file=packer/vars/hyperv.pkrvars.hcl' packer/builds/hyperv/
```

Quote the `-var-file=` argument: PowerShell splits it at the dot otherwise. The install takes 20–30 minutes for Ubuntu before Packer can log in, about 5 for Debian (its netinst image installs only the packages a server needs) about 8 for Rocky Linux (from its minimal ISO, without the network) and about 3 for openSUSE Leap 16.1 (its offline ISO, installed by Agama). openSUSE's offline ISO has no Hyper-V guest daemons, so the install fetches them from Leap's online repository: the VM needs internet access while it installs.

---

## Creating servers from the image

Each build records its image's ID in the deployment's `.packer-manifest.json` (Packer's `manifest` post-processor, at the end of every `build.pkr.hcl`; a dotfile, so Ansible does not read it as inventory). Keep it in the deployment's repository with the rest.

**On Linode, Hetzner, Proxmox or vSphere**, list the servers in the deployment's `hosts.yml` with a `launch_platform`, and let [launch.yml](../roles/launch/README.md) create them from the newest image and note their addresses:

```bash
ansible-playbook launch.yml -i inventories/production --ask-vault-pass
```

**On VirtualBox or Hyper-V**, or by hand anywhere, launch a server from the image, template or export in the platform's UI or API, and add it to `hosts.yml` on port 22 (the image's):

```yaml
all:
  hosts:
    node1: {ansible_host: 192.168.1.10, ansible_port: 22}
```

Then, either way:

1. **Each admin enrolls first**, at their first login: the node opens an enrollment window a minute after it first boots (`ssh_totp_enroll_window_days`), and the server runs the TOTP setup itself, asking first what the authenticator app should call the server (Enter keeps its address), then asks superusers for their sudo password (see [TOTP enrollment](../roles/ssh/README.md#totp-enrollment)):
   ```bash
   ssh -t admin1@192.168.1.10
   ```
2. **Run the full playbook** as your admin account (this installs the container runtime, IDS, etc.):
   ```bash
   scripts/ansible-connect.py -l <node>
   ansible-playbook playbook.yml -i inventories/production --ask-vault-pass
   ```
3. **Later runs** go through your own TOTP login on each node: see [Running the playbook after enrollment](../roles/ssh/README.md#running-the-playbook-after-enrollment).

---

## The SSH port note

The golden image is built with SSH on port 22, and a node launched from it listens there. The SSH port every role uses is the inventory's `ansible_port`, so the full provisioning run keeps 22. To move a node to another port afterwards:

1. `ansible-playbook change-ssh-port.yml -i inventories/production -l node1 -e new_ssh_port=2222 --ask-vault-pass`
2. Set `ansible_port: 2222` for the node in `hosts.yml`.

Leaving 22 needs nothing. Changing the port from the default is optional — it reduces SSH scan noise but does not stop a targeted attacker.

---

## The packer-build user

During every Packer build:

1. `bootstrap-user.sh` creates a `packer-build` user
2. The user is added to `{{ admin_group }}` (default: `admins`)
3. The user gets passwordless sudo and Packer's ephemeral SSH key
4. Ansible connects as `packer-build` to run the bootstrap play
5. `sysprep.sh` deletes the user and its sudoers entry before the snapshot

**Why must packer-build be in the admin group?**

The `ssh` role deploys an `sshd_config` with `AllowGroups admins`. This directive means only users in the `admins` group can log in via SSH. If `packer-build` is not in the `admins` group before the `ssh` role runs, sshd reloads with the new config, and Packer's SSH connection (as `packer-build`) is immediately rejected — the build hangs, then fails with a timeout.

The golden image never contains the `packer-build` user. It is a build artifact only.

---

## Why no vault password is needed

Packer runs `packer/bootstrap.yml` against an inventory of its own, so the deployment's encrypted `secrets.yml` is never read. It passes the deployment's `prompted.yml` and `settings.yml` (`var.deployment`, default `inventories/production`); every other setting comes from its default in the roles. The bootstrap roles (`base`, `users`, `ssh`, `firewall`) do not use any vault variables:

- `base`: sysctl settings and package lists
- `users`: `admin_users` and `admin_group`
- `ssh`: `admin_group` (the port is always 22 in the build)
- `firewall`: `firewall_public_ports`

Secrets (SMTP credentials, API tokens, etc.) are only needed by feature roles (mail_relay, tailscale, cloudflared, bunkerweb) which run during the full provisioning run, not during the image build.

---

## OS × platform matrix

| OS | Linode | Hetzner | Proxmox | vSphere | VirtualBox | Hyper-V |
|---|---|---|---|---|---|---|
| Debian 13 | ✓ | ✓ | ✓ | boot command needed | boot command needed | ✓ |
| Rocky Linux 10 / AlmaLinux 10 | ✓ | ✓ (Rocky) | boot command needed | boot command needed | boot command needed | ✓ (Rocky) |
| Ubuntu 26.04 LTS | ✓ | check availability | boot command needed | boot command needed | boot command needed | ✓ |
| openSUSE Leap 16.1 | ✓ | — (not in Hetzner catalog) | boot command needed | boot command needed | boot command needed | ✓ |

Notes:
- Cloud platforms (Linode, Hetzner) use their own base images and do not require preseed files
- ISO-based platforms (Proxmox, vSphere, VirtualBox, Hyper-V) install from the answer files in `packer/http/`, which the installer is told about by the build's `boot_command`. "Boot command needed": the answer file exists, but nobody has written and tested the keys that start it on that platform yet, so the build waits at the installer's menu
- Ubuntu 26.04 and openSUSE Leap 16.1 availability on cloud platforms depends on provider release schedules

---

## Updating images

When bootstrap roles change (new sysctl settings, package list changes, SSH hardening updates), rebuild the golden image:

```bash
# Rebuild Linode image (example)
packer build \
  -var-file=packer/vars/linode.pkrvars.hcl \
  -var "image_tag=$(git rev-parse --short HEAD)" \
  packer/builds/linode/
```

Old nodes keep running. New nodes are launched from the updated image (`launch.yml` uses the newest one in `.packer-manifest.json`, and never touches a server that exists). This is the standard immutable infrastructure pattern: update the image, replace nodes incrementally rather than patching in place.

---

## Troubleshooting

### SSH timeout during build

**Symptom**: Packer reports `Timeout waiting for SSH` or the ansible provisioner hangs.

**Common causes**:
- `apt-get upgrade` or `dnf upgrade` running as part of the preseed/kickstart `safe-upgrade` — can take 5–15 minutes on a fresh install. Increase `ssh_timeout` to `"30m"` in the source block.
- Network connectivity problem between the build VM and the Packer host.

**Fix**: Increase `ssh_timeout` in the relevant build file, or check cloud provider firewall/security group rules.

### AllowGroups lockout

**Symptom**: Packer fails mid-build with `Connection refused` or `Permission denied` after the ssh role runs.

**Cause**: `bootstrap-user.sh` failed to add `packer-build` to the admin group before the ssh role deployed its `AllowGroups` directive. This can happen if `ADMIN_GROUP` does not match `admin_group` in `settings.yml`.

**Fix**: Ensure `admin_group` in `settings.yml` matches the `admin_group` variable in your `.pkrvars.hcl` file (default: `admins`).

### HTTP server unreachable (ISO builds)

**Symptom**: Proxmox/vSphere/VirtualBox/Hyper-V build hangs at the installer's network configuration or fails to fetch the preseed/kickstart.

**Cause**: The build VM cannot reach Packer's HTTP server on ports 8080–8090.

**Fixes**:
- **Proxmox/vSphere**: Ensure the build VM's network bridge has a route to the machine running Packer. Check that no host firewall blocks ports 8080–8090 on the Packer host.
- **VirtualBox**: The `vboxmanage` `--nat-localhostreachable1 on` setting in `virtualbox.pkr.hcl` should handle this for NAT networking. If using bridged networking, the Packer host's IP is reachable directly.
- **Hyper-V**: Use an External virtual switch connected to a physical NIC — the Default Switch (NAT) may not reliably forward inbound connections from the VM to the Packer host.

**Alternative (cd_files)**: For vSphere and Proxmox, you can embed the preseed as a mounted ISO instead of serving it via HTTP. See Packer docs: `cd_files` in vsphere-iso and proxmox-iso sources.

### cloud-init re-runs on first boot

**Symptom**: After launching a node from the golden image, cloud-init re-runs and overwrites SSH keys, hostname, or user accounts.

**Cause**: `sysprep.sh` runs `cloud-init clean --logs` which resets the cloud-init state. This is intentional — it ensures cloud-init runs fresh on each node and can inject the correct SSH key and instance metadata.

If this causes unexpected overwrites, check your cloud provider's cloud-init configuration. You may need to add a cloud-init `#cloud-config` user-data file in the launch configuration to suppress specific cloud-init modules (e.g., `module: [final, always]` vs `module: [once-per-instance]`).
