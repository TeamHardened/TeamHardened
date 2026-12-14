# =============================================================================
# builds/hyperv/build.pkr.hcl — Packer build definition for Hyper-V
#
# Creates a Hyper-V VM with the bootstrap Ansible roles pre-applied.
# This is local-only and requires a Windows host with Hyper-V enabled.
#
# REQUIREMENTS:
#   - Windows 10/11 Pro/Enterprise or Windows Server 2016+ with Hyper-V role
#   - Packer run by a member of the "Hyper-V Administrators" group (or from
#     an elevated prompt): an administrator's ordinary, unelevated programs
#     have no Hyper-V rights
#   - WSL, with this repository and its toolchain (.venv) in the default
#     distribution: Ansible does not run on Windows (see the ansible
#     provisioner below)
#   - A virtual switch with internet access (for the HTTP server serving the
#     install answers, and package downloads)
#
# HOW HYPER-V BUILDS WORK:
#   ISO-based, like VirtualBox. The key considerations:
#
#   VIRTUAL SWITCH: The build VM must reach Packer's HTTP server. The
#   "Default Switch" (NAT) works once Windows' firewall lets packer.exe accept
#   connections (it asks the first time); an "External" switch on a physical
#   NIC puts the VM on your LAN instead.
#
#   GENERATION 2 / UEFI: hyperv_generation = 2 enables UEFI firmware and
#   Secure Boot. Generation 2 VMs cannot use legacy BIOS boot and require
#   the Secure Boot template to match the OS (MicrosoftUEFICertificateAuthority
#   for Linux).
#
#   LINUX INTEGRATION SERVICES: All supported distributions ship with
#   Linux Integration Services (LIS) in the kernel as of kernel 4.x and later.
#   No additional driver installation is required.
#
# USAGE (from PowerShell, in the repository: \\wsl.localhost\<distribution>\...):
#   packer init packer/builds/hyperv/
#   packer build -var-file=packer/vars/hyperv.pkrvars.hcl packer/builds/hyperv/
# =============================================================================

# hyperv-iso is a plugin of its own since Packer 1.10, as is the ansible
# provisioner.
packer {
  # Exact versions, never ">=": `packer init` installs the newest release a
  # constraint allows, so a range takes whatever was published last, unseen.
  # (In December 2026 HashiCorp's release-signing keys were reported stolen,
  # so a signature alone no longer proves a new release is HashiCorp's.) To
  # upgrade a plugin, read its release notes, then change its version here
  # and in every other build that uses it (ci/README.md, "Upgrading Packer
  # and its plugins").
  required_plugins {
    # The ansible provisioner is a plugin of its own since Packer 1.10.
    ansible = {
      version = "= 1.1.6"
      source  = "github.com/hashicorp/ansible"
    }
    hyperv = {
      version = "= 1.1.5"
      source  = "github.com/hashicorp/hyperv"
    }
  }
}

source "hyperv-iso" "bootstrap" {
  iso_url      = var.hyperv_iso_url
  iso_checksum = var.hyperv_iso_checksum

  vm_name   = var.hyperv_vm_name
  cpus      = var.hyperv_cpus
  memory    = var.hyperv_memory
  disk_size = coalesce(var.hyperv_disk_size, local.default_disk_mb)

  # Where the finished VM is exported. On a Windows disk: Hyper-V's own
  # service writes it, and cannot reach \\wsl.localhost\ paths. Unset,
  # output-<build name> in the directory Packer runs in.
  output_directory = var.hyperv_output_directory

  # The virtual switch the build VM connects to.
  # Must match exactly as shown in Hyper-V Manager → Virtual Switch Manager.
  switch_name = var.hyperv_switch_name

  # Generation 2: UEFI firmware, Secure Boot support, SCSI boot disk.
  # Required for Secure Boot. All supported Linux distros work with gen2.
  generation = var.hyperv_generation

  # UEFI Secure Boot: verifies bootloader and kernel signatures.
  enable_secure_boot   = var.hyperv_enable_secure_boot
  secure_boot_template = var.hyperv_secure_boot_template

  # 1 MiB blocks, as Microsoft recommends for Linux guests: the default
  # 32 MiB makes the dynamic VHDX grow by 32 MiB for every small write.
  disk_block_size = 1

  # ---- HTTP server (preseed/kickstart) ----
  http_directory = "${path.root}/../../http"
  http_port_min  = 8080
  http_port_max  = 8090

  # ---- Boot sequence ----
  # Keys typed at the installer's boot menu, so it installs unattended from
  # the answers Packer serves (http://{{ .HTTPIP }}:{{ .HTTPPort }}/).
  # Chosen by os_family. Generation 2 boots the ISO's GRUB (UEFI), not the
  # BIOS menus the Proxmox build types into: "c" opens GRUB's command line, where each one
  # loads the installer's kernel with its unattended-install arguments.
  # Ubuntu 26.04: "autoinstall" (install without asking) and NoCloud's
  # address for packer/http/ubuntu26-cloud-init/ (quoted: GRUB would end the
  # command at the ";").
  # Debian 13: "auto=true priority=critical" asks nothing and reads the
  # preseed from url=. The host name is given here too: the installer sets
  # up the network before it reads the preseed, so the preseed's netcfg
  # answers come too late.
  # Rocky Linux 10 (and AlmaLinux 10): inst.ks names the kickstart, and
  # inst.repo=cdrom finds the installer and its packages on the ISO whatever
  # its volume label, which changes with each point release.
  # openSUSE Leap 16: inst.auto names Agama's profile, which it installs
  # from without asking, then reboots (the offline installer ISO).
  boot_wait = "10s"
  boot_command = lookup({
    ubuntu = [
      "c<wait2>",
      "linux /casper/vmlinuz autoinstall 'ds=nocloud;s=http://{{ .HTTPIP }}:{{ .HTTPPort }}/ubuntu26-cloud-init${local.installer_suffix}/' ---<enter><wait2>",
      "initrd /casper/initrd<enter><wait5>",
      "boot<enter>",
    ]
    debian = [
      "c<wait2>",
      "linux /install.amd/vmlinuz auto=true priority=critical url=http://{{ .HTTPIP }}:{{ .HTTPPort }}/debian13-preseed${local.installer_suffix}.cfg hostname=golden-image domain=localdomain ---<enter><wait2>",
      "initrd /install.amd/initrd.gz<enter><wait5>",
      "boot<enter>",
    ]
    rhel = [
      "c<wait2>",
      "linux /images/pxeboot/vmlinuz inst.repo=cdrom inst.ks=http://{{ .HTTPIP }}:{{ .HTTPPort }}/rocky10-ks${local.installer_suffix}.cfg inst.text<enter><wait2>",
      "initrd /images/pxeboot/initrd.img<enter><wait10>",
      "boot<enter>",
    ]
    suse = [
      "c<wait2>",
      "linux /boot/x86_64/loader/linux inst.auto=http://{{ .HTTPIP }}:{{ .HTTPPort }}/opensuse16-agama${local.installer_suffix}.jsonnet<enter><wait2>",
      "initrd /boot/x86_64/loader/initrd<enter><wait10>",
      "boot<enter>",
    ]
  }, var.os_family, [])

  # ---- Communicator ----
  communicator = "ssh"
  ssh_username = "root"
  ssh_password = "packer"
  ssh_port     = 22
  # The whole OS install happens before SSH answers. Ubuntu's installer
  # downloads its security updates as it installs, through Hyper-V's NAT:
  # more than 20 minutes on a workstation.
  ssh_timeout = "45m"

  # Shutdown command after provisioning.
  shutdown_command = "sudo systemctl poweroff"
}

build {
  name    = "hyperv-bootstrap"
  sources = ["source.hyperv-iso.bootstrap"]

  # Step 1: Create the packer-build user BEFORE Ansible runs.
  provisioner "shell" {
    script = "${path.root}/../../scripts/bootstrap-user.sh"
    environment_vars = [
      "BUILD_PUBLIC_KEY=${build.SSHPublicKey}",
      "ADMIN_GROUP=${var.admin_group}",
    ]
  }

  # Step 2: Run the bootstrap Ansible play.
  # Ansible does not run on Windows: this runs it in WSL, through
  # packer/scripts/ansible-playbook-wsl.cmd (which explains how). Ansible
  # talks to Packer's SSH proxy, as in the other builds (the proxy logs in
  # with Packer's own password login; a password build has no key Ansible
  # could use directly). The proxy listens on Windows' 127.0.0.1, which WSL
  # cannot reach, so the wrapper sends ssh through Windows (tcp-relay.ps1).
  provisioner "ansible" {
    command       = coalesce(var.hyperv_ansible_command, abspath("${path.root}/../../scripts/ansible-playbook-wsl.cmd"))
    playbook_file = "${path.root}/../../bootstrap.yml"
    user          = var.build_username
    ansible_env_vars = [
      "ANSIBLE_CONFIG=${local.ansible_project_root}/ansible.cfg",
      # packer/bootstrap.yml is outside the repository root, where Ansible
      # finds roles/ by itself (a roles_path in ansible.cfg would point
      # Molecule's scenarios at their own directory instead).
      "ANSIBLE_ROLES_PATH=${local.ansible_project_root}/roles",
      "ANSIBLE_BECOME_ASK_PASS=False",
      "ANSIBLE_FORCE_COLOR=1",
    ]
    extra_arguments = local.ansible_extra_arguments
  }

  # Step 3: Sysprep — clean the image before export.
  provisioner "shell" {
    script          = "${path.root}/../../scripts/sysprep.sh"
    execute_command = "sudo bash '{{ .Path }}'"
  }

  # The deployment's record of its images (packer/README.md): each build
  # appends where its exported VM is. A dotfile, so Ansible does not read it
  # as inventory.
  post-processor "manifest" {
    output     = "${local.ansible_project_root}/${var.deployment}/.packer-manifest.json"
    strip_path = true
  }
}
