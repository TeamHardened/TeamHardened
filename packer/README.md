# Packer — Golden Image Builds

## What this directory does

This directory builds **golden images**: pre-configured machine images that have the four bootstrap Ansible roles baked in. When you launch a new server from a golden image, it already has base OS hardening, your admin accounts, hardened SSH, and the firewall configured. You skip straight to the remaining provisioning steps.

### The two-phase approach

1. **Image build** (Packer + bootstrap.yml): runs once when bootstrap roles change. Produces a cloud image, snapshot, or VM template depending on the platform.

2. **Full provisioning run** (ansible-playbook + playbook.yml): runs on every new node. Installs the container runtime (rootless Podman by default), IDS, scanning tools, and any feature roles. Consumes the golden image as its starting point.

This separation means spinning up a new server takes minutes instead of 20+ minutes — the slow, idempotent OS-hardening work is pre-baked.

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

---

## Prerequisites

- **Packer** ≥ 1.11: https://developer.hashicorp.com/packer/install
- **Ansible**: `pip install ansible`
- **Ansible collections**: `ansible-galaxy collection install -r requirements.yml`
- **group_vars/all/quickstart.yml** configured: specifically `admin_users` (with real SSH public keys) and `admin_group`

Platform-specific prerequisites:
- **Linode**: Linode API token (scopes: Linodes:read_write, Images:read_write)
- **Hetzner**: Hetzner Cloud API token (Read/Write)
- **Proxmox**: Proxmox VE API access; the build machine must be routable to Proxmox; network path from the build VM to Packer's HTTP server
- **vSphere**: vCenter credentials; same HTTP server reachability requirement as Proxmox
- **VirtualBox**: VirtualBox installed locally (not available in CI)
- **Hyper-V**: Windows host with Hyper-V enabled; run Packer as Administrator (not available in CI)

---

## Quick start — per platform

### Linode

```bash
# 1. Copy and fill in credentials
cp packer/vars/linode.pkrvars.hcl.example packer/vars/linode.pkrvars.hcl
# Edit packer/vars/linode.pkrvars.hcl: set linode_token, region, image

# 2. Ensure admin_users is configured in group_vars/all/quickstart.yml

# 3. Initialise Packer (downloads the Linode plugin)
packer init packer/builds/linode.pkr.hcl

# 4. Build the image
packer build -var-file=packer/vars/linode.pkrvars.hcl packer/builds/linode.pkr.hcl

# 5. Note the image label in the output — find it in Linode Cloud Manager → Images
```

### Hetzner Cloud

```bash
cp packer/vars/hetzner.pkrvars.hcl.example packer/vars/hetzner.pkrvars.hcl
# Edit: set hcloud_token, location, server_type

packer init packer/builds/hetzner.pkr.hcl
packer build -var-file=packer/vars/hetzner.pkrvars.hcl packer/builds/hetzner.pkr.hcl
# Note the snapshot name in the output — visible in Hetzner Cloud Console → Images (Snapshots)
```

### Proxmox VE

Additional prerequisites:
- Download the OS ISO to your Proxmox server's ISO storage, or provide a URL in `proxmox_iso_url`
- The machine running Packer must be reachable from the Proxmox build VM on ports 8080–8090 (HTTP preseed server)
- Customize the `boot_command` in `packer/builds/proxmox.pkr.hcl` for your chosen OS

```bash
cp packer/vars/proxmox.pkrvars.hcl.example packer/vars/proxmox.pkrvars.hcl
# Edit: proxmox_api_url, proxmox_username, proxmox_password, proxmox_node,
#        proxmox_storage_pool, proxmox_iso_url, proxmox_iso_checksum

packer init packer/builds/proxmox.pkr.hcl
packer build -var-file=packer/vars/proxmox.pkrvars.hcl packer/builds/proxmox.pkr.hcl
# The result is a VM template in Proxmox — clone it to create new nodes
```

### vSphere

Additional prerequisites:
- Packer must be running on a machine in the same network as your ESXi hosts
- Customize `boot_command` in `packer/builds/vsphere.pkr.hcl` for your chosen OS

```bash
cp packer/vars/vsphere.pkrvars.hcl.example packer/vars/vsphere.pkrvars.hcl
# Edit: vsphere_server, vsphere_username, vsphere_password, vsphere_datacenter,
#        vsphere_cluster, vsphere_datastore, vsphere_iso_url, vsphere_iso_checksum

packer init packer/builds/vsphere.pkr.hcl
packer build -var-file=packer/vars/vsphere.pkrvars.hcl packer/builds/vsphere.pkr.hcl
# The result is a vSphere VM template — clone to create new VMs
```

### VirtualBox (local)

Additional prerequisites:
- VirtualBox installed on the build machine
- Customize `boot_command` in `packer/builds/virtualbox.pkr.hcl`

```bash
cp packer/vars/virtualbox.pkrvars.hcl.example packer/vars/virtualbox.pkrvars.hcl
# Edit: vbox_iso_url, vbox_iso_checksum

packer init packer/builds/virtualbox.pkr.hcl
packer build -var-file=packer/vars/virtualbox.pkrvars.hcl packer/builds/virtualbox.pkr.hcl
# Result: OVF/OVA in packer/output-virtualbox/
```

### Hyper-V (Windows, local)

Additional prerequisites:
- Windows host with Hyper-V role enabled
- An external virtual switch with internet access
- Run PowerShell as Administrator
- Customize `boot_command` in `packer/builds/hyperv.pkr.hcl`

```powershell
Copy-Item packer\vars\hyperv.pkrvars.hcl.example packer\vars\hyperv.pkrvars.hcl
# Edit: hyperv_iso_url, hyperv_iso_checksum, hyperv_switch_name

packer build -var-file=packer/vars/hyperv.pkrvars.hcl packer/builds/hyperv.pkr.hcl
```

---

## After launching a node from the image

The golden image gives you a hardened baseline. Finish provisioning each node:

1. **Launch a server** from the image/snapshot/template using your cloud provider's UI or API
2. **Note the new server's IP address**
3. **Update `inventory/hosts.ini`** with the new IP. Use port 22 until the full provisioning run completes:
   ```ini
   [servers]
   192.168.1.10 ansible_port=22
   ```
4. **Each admin enrolls first**, at their first login: the node opens an enrollment window a minute after it first boots (`ssh_totp_enroll_window_days`), and the server runs the TOTP setup itself, then asks superusers for their sudo password (see [TOTP enrollment](../roles/ssh/README.md#totp-enrollment)):
   ```bash
   ssh -t admin1@192.168.1.10
   ```
   Then **run the full playbook** as your admin account (this installs the container runtime, IDS, etc.):
   ```bash
   scripts/ansible-connect.py -l <node>
   ansible-playbook playbook.yml -i inventory/hosts.ini --ask-vault-pass
   ```
5. **Later runs** go through your own TOTP login on each node: see [Running the playbook after enrollment](../roles/ssh/README.md#running-the-playbook-after-enrollment).

---

## The SSH port note

The golden image is built with `ssh_port=22` (standard port). Here is what happens step by step:

1. **Golden image**: SSH runs on port 22 (the build default)
2. **After launch**: your new node is reachable on port 22
3. **Full provisioning run**: the ssh role re-applies `ssh_port` from `group_vars/all/quickstart.yml`
4. **After provisioning**: if you changed `ssh_port` from 22, SSH is now on the new port
5. **Update inventory**: change `ansible_port` in `inventory/hosts.ini` to the new port for future runs

If `ssh_port: 22` in `group_vars/all/quickstart.yml`, nothing changes and you never need to update the port. Changing the port from the default is optional — it reduces SSH scan noise but does not stop a targeted attacker.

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

`packer/bootstrap.yml` has no `vars_files:` block — it does not load `vault/secrets.yml`. The bootstrap roles (`base`, `users`, `ssh`, `firewall`) do not use any vault variables:

- `base`: reads sysctl settings and package lists from `group_vars/all/*.yml`
- `users`: reads `admin_users` and `admin_group` from `group_vars/all/quickstart.yml`
- `ssh`: reads `ssh_port` and `admin_group` from `group_vars/all/quickstart.yml`
- `firewall`: reads `ufw_allowed_ports` and `ssh_port` from `group_vars/all/quickstart.yml`

Secrets (SMTP credentials, API tokens, etc.) are only needed by feature roles (mail_relay, tailscale, cloudflared, bunkerweb) which run during the full provisioning run, not during the image build.

---

## OS × platform matrix

| OS | Linode | Hetzner | Proxmox | vSphere | VirtualBox | Hyper-V |
|---|---|---|---|---|---|---|
| Debian 13 | ✓ | ✓ | ✓ | ✓ | ✓ | ✓ |
| Rocky Linux 10 / AlmaLinux 10 | ✓ | ✓ (Rocky) | ✓ | ✓ | ✓ | ✓ |
| Ubuntu 26.04 LTS | ✓ | check availability | ✓ | ✓ | ✓ | ✓ |
| openSUSE Leap 16.0 | ✓ | — (not in Hetzner catalog) | ✓ | ✓ | ✓ | ✓ |

Notes:
- Cloud platforms (Linode, Hetzner) use their own base images and do not require preseed files
- ISO-based platforms (Proxmox, vSphere, VirtualBox, Hyper-V) use the files in `packer/http/`
- Ubuntu 26.04 and openSUSE 16.0 availability on cloud platforms depends on provider release schedules

---

## Updating images

When bootstrap roles change (new sysctl settings, package list changes, SSH hardening updates), rebuild the golden image:

```bash
# Rebuild Linode image (example)
packer build \
  -var-file=packer/vars/linode.pkrvars.hcl \
  -var "image_tag=$(git rev-parse --short HEAD)" \
  packer/builds/linode.pkr.hcl
```

Old nodes keep running. New nodes are launched from the updated image. This is the standard immutable infrastructure pattern: update the image, replace nodes incrementally rather than patching in place.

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

**Cause**: `bootstrap-user.sh` failed to add `packer-build` to the admin group before the ssh role deployed its `AllowGroups` directive. This can happen if `ADMIN_GROUP` does not match `admin_group` in `group_vars/all/quickstart.yml`.

**Fix**: Ensure `admin_group` in `group_vars/all/quickstart.yml` matches the `admin_group` variable in your `.pkrvars.hcl` file (default: `admins`).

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
