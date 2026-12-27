# Role: launch

## In one sentence

`launch.yml` creates the deployment's servers on Linode, Hetzner Cloud, Proxmox VE or vSphere from the golden images Packer built, so each new server starts with the bootstrap hardening already in place and needs only its admins' first login and the full playbook run.

**Optional.** Servers you already have need neither this role nor Packer: list them in `hosts.yml` with their `ansible_host`, and `playbook.yml` hardens them on its first run. Use this role only for servers that don't exist yet. Servers you make by hand have [scripts of their own](../../docs/servers-by-hand.md) for the hypervisor's or provider's settings.

**Assumes:** a golden image built with [packer/](../../packer/README.md) for the platform, and the platform's account. **Not run by playbook.yml:** [launch.yml](../../launch.yml) runs this role on your own machine, before the servers exist. Hosts without `launch_platform` are left alone.

## Concepts

### A server from a golden image

A golden image is a disk with the operating system and the first four roles (base, users, ssh, firewall) already applied: your admin accounts with their SSH keys, SSH that wants a key and a TOTP code, a firewall that denies everything else. Packer builds it once; a server created from it is hardened from its first second on the network.

Compare that with a fresh server from the provider's catalogue: it boots with a root password or a root SSH key and every port the distribution opens, and stays like that until someone runs the playbook. Bots scan new cloud addresses within minutes, so that gap matters.

The image is a template, not a server. This role does the next step: for each host in the inventory that should exist on a platform, it creates a server from the newest image, starts it and notes its address. Each Packer build records its image's ID in the deployment's `.packer-manifest.json`, so you never copy IDs by hand.

A server that already exists is never changed, not even when a newer image exists. Servers are replaced, not patched from images: create a new one from the new image and delete the old one when you're ready (see [Replacing a server](#replacing-a-server-with-a-newer-image)).

### The platforms

| Platform | The image | The server is found by | Its address comes from | The secret in the vault |
|---|---|---|---|---|
| Linode | a private image (`private/12345`) | its label | the Linode API | `vault_linode_token` |
| Hetzner Cloud | a snapshot (`12345`) | its name | the Hetzner API | `vault_hcloud_token` |
| Proxmox VE | a VM template (its VM ID, `9000`) | its VM name | the QEMU guest agent in the VM | `vault_proxmox_token_secret` |
| vSphere | a VM template (its name) | its VM name in the datacenter | VMware Tools in the VM | `vault_vsphere_password` |

On Proxmox and vSphere the server takes its address from DHCP, and the hypervisor learns it from the guest agent the Packer builds install. A server on these platforms therefore needs a network with DHCP; give it a DHCP reservation if its address should never change.

VirtualBox and Hyper-V images are files on your own machine; import a copy of the export for each server (`VBoxManage import`, `Import-VM -Copy -GenerateNewId`). On Hyper-V, run [Set-TeamHardenedVM.ps1](../../scripts/servers/hyperv/Set-TeamHardenedVM.ps1) on each imported VM before its first start: the export keeps Hyper-V's defaults for the settings the playbook cannot reach, such as the network guards ([Servers made by hand](../../docs/servers-by-hand.md)).

### The inventory says what should exist

You list every server in the deployment's `hosts.yml`, as for any host, and give the ones this role creates a `launch_platform`. The role compares that list with what the platform has, creates what is missing, and writes each address to `host_vars/<host>/launched.yml` in the deployment, which Ansible reads on every later run. Your `hosts.yml` stays as you wrote it.

A deployment can mix both kinds: existing VMs with their `ansible_host` and no `launch_platform`, which this role skips, beside servers it creates. A host with `launch_platform` whose server already exists under its name is adopted, not recreated; if you gave it an `ansible_host` in `hosts.yml`, the role keeps that address and writes no `launched.yml`.

## How this project hardens it

### Security threats addressed

| Threat | Mitigation |
|---|---|
| A new server is reachable before it is hardened | It is created from the golden image: key and TOTP for SSH, default-deny firewall, root login refused, from its first boot |
| Root credentials created at launch leak | Linode gets a random root password nobody sees; Hetzner gets an SSH key, so it emails no password; the full run locks root's password |
| The platform's API token is stolen from disk | Tokens and passwords are in the vault; Proxmox uses an API token with only the rights cloning needs; TLS to Proxmox and vCenter is verified |
| A typo creates (and bills) servers nobody wanted | One question lists every server about to be created; nothing is created without `yes` |
| Two servers with one name, and the wrong one provisioned | The host's name is the server's identity; two VMs of that name stop the run |
| A newer image silently rebuilds a running server | Existing servers are never changed |

### Security measures in detail

**The image is the golden one.** Without `launch_image`, the image is the newest build for the platform in [`.packer-manifest.json`](vars/main.yml#L13 "§doc launch.image"), which Packer's manifest step writes after each build. A host with no image to start from [is refused](tasks/main.yml#L18 "§doc launch.validate") before any API call.

**Linode: a root password nobody knows.** Linode creates a server from an image only with a root password or a root SSH key. A key would stay in root's account; a [40-character random password](tasks/create_linode.yml#L2 "§doc launch.linode-root") is sent once and never printed or saved, and only works on Linode's web console, never over SSH (the image's sshd refuses root). The full playbook run locks it ([Root password locked](../users/README.md#root-password-locked)).

**Hetzner: a key, so nothing is emailed.** A Hetzner server created without an SSH key gets a root password that Hetzner sends by email. With a key, there is none. The role registers the first superuser's public key in the Hetzner project, and the server's first boot [deletes it from root's account](tasks/create_hetzner.yml#L2 "§doc launch.hetzner-key") once cloud-init has put it there.

**One question before anything costs money.** After every server has been looked up, [one question](tasks/main.yml#L64 "§doc launch.confirm") lists the ones about to be created, with their platform and image. Anything but `yes` stops the run with nothing created. A run without a terminal (CI) gets no answer, so it stops too, unless `launch_confirm: false`.

**The address in its own file.** The role [writes each address](tasks/main.yml#L99 "§doc launch.record") to `host_vars/<host>/launched.yml`, which Ansible ranks above `hosts.yml`, rather than editing `hosts.yml`, so your comments and layout are never rewritten. It then waits until the server's SSH answers with an OpenSSH banner.

**Least privilege for the API.** The [Proxmox settings](defaults/main.yml#L95 "§doc launch.proxmox") list the privileges a token needs, so it cannot do more than clone, start and read the VMs. TLS certificate checks are on for Proxmox and vCenter: with them off, whoever answers in their place receives the token or password.

## Check it yourself

1. **The server exists under the host's name**, on the platform:

   ```bash
   linode-cli linodes list --label node1     # Linode
   hcloud server describe node1              # Hetzner
   qm list | grep node1                      # Proxmox, on a node
   ```

   On vSphere, the VM is in the vSphere Client under the datacenter's VMs.

2. **Ansible uses the address the role found:**

   ```bash
   ansible-inventory -i inventories/production --host node1 | grep ansible_host
   ```

   The same address as `host_vars/node1/launched.yml`.

3. **The server runs the golden image:** `ssh root@<address>` is refused (`Permission denied`), and your own `ssh -t <you>@<address>` starts the TOTP enrollment.

4. **No root password is usable**, after the full run, on the server:

   ```bash
   sudo passwd -S root
   ```

   `root L …`: the password is locked.

## Running it

### Before the first launch

1. Install the platforms' libraries into the virtual environment: `pip install -r ci/requirements-launch.txt` (the collections come with `requirements.yml`). For Linode, also its collection: `ansible-galaxy collection install -r ci/requirements-linode.yml`, on its own because it installs only from Ansible Galaxy.
2. Build the golden image for the platform ([packer/README.md](../../packer/README.md)), with the same deployment (`-var deployment=inventories/<name>`), so it records the image there.
3. Put the platform's settings in `group_vars/all/settings.yml` (all of them are in [defaults/main.yml](defaults/main.yml#L41 "§doc launch.linode")), and its secret in the vault (`ansible-vault edit inventories/production/group_vars/all/secrets.yml`, names in [vault/secrets.yml.example](../../vault/secrets.yml.example)). A vault made here skips the first run's prompt for the login your alert emails are sent with, so add that too (`vault_mail_relay_smtp_user` and `vault_mail_relay_smtp_password`); without it the first run stops before it changes anything and says so. For example, for Hetzner:

   ```yaml
   launch_hetzner_location: fsn1
   launch_hetzner_server_type: cx23
   ```

4. List the servers in `hosts.yml` with their platform, without `ansible_host` (the role writes it):

   ```yaml
   all:
     hosts:
       web1: {launch_platform: hetzner, ansible_port: 22}
       web2: {launch_platform: hetzner, ansible_port: 22}
   ```

   Set `launch_platform` per host or per group, never for all hosts in `settings.yml`: every host with one is created if the platform does not have it.

### Launching

```bash
ansible-playbook launch.yml -i inventories/production --ask-vault-pass
```

Press Enter at `BECOME password` (nothing runs as root), then answer the question with `yes`. For each new server the run ends with its address and the next steps: each admin's first login (`ssh -t <name>@<address>`, which enrolls TOTP and asks superusers for their sudo password), then the full run with `scripts/ansible-connect.py` and `playbook.yml`, as for any host. `-l <host>` launches only that one.

### Replacing a server with a newer image

1. Build the new image (Packer adds it to `.packer-manifest.json`).
2. Add a host with a new name (`web3`), launch it, and provision it.
3. Move the work over, then delete the old server on the platform, and its entry in `hosts.yml` and its `host_vars/<host>/` directory.

### Deleting a server

`launch.yml` never deletes: a playbook that can delete servers can delete the wrong one. Delete it on the platform (console or CLI), then remove the host from `hosts.yml` and its `host_vars/<host>/launched.yml`.

## Where it lives in the code

- **Settings you change**, `defaults/main.yml`: [which hosts, from which image](defaults/main.yml#L12 "§doc launch.settings") · [Linode](defaults/main.yml#L41 "§doc launch.linode") · [Hetzner](defaults/main.yml#L71 "§doc launch.hetzner") · [Proxmox](defaults/main.yml#L95 "§doc launch.proxmox") · [vSphere](defaults/main.yml#L133 "§doc launch.vsphere")
- **The run**, `tasks/main.yml`: [settings checked first](tasks/main.yml#L18 "§doc launch.validate") · [the question](tasks/main.yml#L64 "§doc launch.confirm") · [the address recorded](tasks/main.yml#L99 "§doc launch.record"); each platform's lookup and creation in `tasks/find_<platform>.yml` and `tasks/create_<platform>.yml`
- **The platforms' logins**, set once for each platform's modules: the `module_defaults` in [launch.yml](../../launch.yml)
- **Where the image comes from:** the `manifest` post-processor at the end of each `packer/builds/<platform>/build.pkr.hcl`

## Trade-offs

- **Creating only.** The role does not resize, rebuild or delete servers, and does not track them the way OpenTofu or Terraform do. Deletion is by hand, on purpose (see [Deleting a server](#deleting-a-server)).
- **The name is the identity.** Renaming a server on the platform, or the host in `hosts.yml`, makes the next run create a new one.
- **Trust on first use.** Nothing checks the new server's SSH host key against the platform: the first login accepts it. Compare the fingerprint with the platform's console output if you need certainty.
- **Root on Linode keeps a random password until the full run**, usable only on Linode's web console (which already requires your Linode login); the full run locks it.
- **The first superuser's public key stays registered in the Hetzner project** (`launch-<name>`): public, and only used to create servers without an emailed password. Delete it in the console when it is no longer that person's key.
- **DHCP on Proxmox and vSphere.** A static address needs a DHCP reservation, or `ansible_host` corrected by hand after the first login.
- **The BECOME password question.** `ansible.cfg` asks it before every run; `launch.yml` does not use it.

## Going further

- [linode.cloud.instance 🡽](https://docs.ansible.com/ansible/latest/collections/linode/cloud/instance_module.html), [hetzner.hcloud.server 🡽](https://docs.ansible.com/ansible/latest/collections/hetzner/hcloud/server_module.html), [community.proxmox.proxmox_kvm 🡽](https://docs.ansible.com/ansible/latest/collections/community/proxmox/proxmox_kvm_module.html) and [vmware.vmware.deploy_folder_template 🡽](https://docs.ansible.com/ansible/latest/collections/vmware/vmware/deploy_folder_template_module.html): the modules this role uses, and every option they have.
- [Packer's manifest post-processor 🡽](https://developer.hashicorp.com/packer/docs/post-processors/manifest): the file the images are read from.
- [Proxmox VE user management 🡽](https://pve.proxmox.com/wiki/User_Management): API tokens and privileges.
