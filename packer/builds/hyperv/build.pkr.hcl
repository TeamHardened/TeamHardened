# =============================================================================
# builds/hyperv/build.pkr.hcl — Packer build definition for Hyper-V
#
# Creates a Hyper-V VM with the bootstrap Ansible roles pre-applied.
# This is local-only and requires a Windows host with Hyper-V enabled.
#
# NOTE: The hyperv-iso source is built into Packer — no plugin is required.
#
# REQUIREMENTS:
#   - Windows 10/11 Pro/Enterprise or Windows Server 2016+ with Hyper-V role
#   - Packer running as Administrator (Hyper-V requires elevated privileges)
#   - A virtual switch with external network access (for preseed HTTP server
#     and package downloads during Ansible provisioning)
#
# HOW HYPER-V BUILDS WORK:
#   ISO-based, like VirtualBox. The key considerations:
#
#   VIRTUAL SWITCH: The build VM must reach Packer's HTTP server. Use a Hyper-V
#   "External" virtual switch connected to a physical NIC. The "Default Switch"
#   (NAT) may work but is not guaranteed to allow inbound connections from the
#   VM back to the Packer host.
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
# USAGE (from PowerShell as Administrator):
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
  disk_size = var.hyperv_disk_size

  # The virtual switch the build VM connects to.
  # Must match exactly as shown in Hyper-V Manager → Virtual Switch Manager.
  switch_name = var.hyperv_switch_name

  # Generation 2: UEFI firmware, Secure Boot support, SCSI boot disk.
  # Required for Secure Boot. All supported Linux distros work with gen2.
  generation = var.hyperv_generation

  # UEFI Secure Boot: verifies bootloader and kernel signatures.
  enable_secure_boot   = var.hyperv_enable_secure_boot
  secure_boot_template = var.hyperv_secure_boot_template

  # ---- HTTP server (preseed/kickstart) ----
  http_directory = "${path.root}/../../http"
  http_port_min  = 8080
  http_port_max  = 8090

  # ---- Boot sequence ----
  # NOTE: boot_command is OS-specific. See packer/builds/proxmox/ for
  # Debian 13 and Rocky Linux 10 examples.
  # NOTE: Generation 2 VMs use a UEFI boot menu. The boot_command may differ
  # from BIOS-based VMs (e.g. no <esc> for GRUB, use <wait> timings that match
  # the UEFI shell startup).
  boot_wait = "5s"
  boot_command = [
    # TODO: Replace with OS-specific boot commands.
    # See packer/http/ for preseed/kickstart files.
    # See packer/builds/proxmox/ comments for examples.
    # NOTE: Adjust wait times for Hyper-V's UEFI startup sequence.
  ]

  # ---- Communicator ----
  communicator = "ssh"
  ssh_username = "root"
  ssh_password = "packer"
  ssh_port     = 22
  ssh_timeout  = "20m"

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
  provisioner "ansible" {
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
}
