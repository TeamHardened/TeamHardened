# =============================================================================
# builds/virtualbox/build.pkr.hcl — Packer build definition for VirtualBox
#
# Creates a VirtualBox OVF/OVA artifact (golden image) with the bootstrap
# Ansible roles pre-applied. This is local-only — no cloud account required.
# Use for development, testing, or environments without cloud access.
#
# HOW VIRTUALBOX BUILDS WORK:
#   ISO-based, like Proxmox and vSphere. The key difference is that VirtualBox
#   runs locally on your workstation. Packer boots the VM, serves a preseed/
#   kickstart file via HTTP, waits for installation to complete, then runs
#   the provisioners.
#
#   NAT NETWORKING NOTE: VirtualBox's default NAT adapter does NOT allow the
#   guest to connect back to Packer's HTTP server by default. The vboxmanage
#   modifyvm command below enables natLocalHostReachable, which routes
#   connections from the guest to Packer's HTTP server (127.0.0.1 from the
#   host's perspective) via the NAT adapter. Without this, the preseed fetch
#   hangs and the installation never completes.
#
#   HEADLESS MODE: vbox_headless = true suppresses the VirtualBox GUI window.
#   Set to false if you need to see the installer console for debugging — this
#   requires a graphical desktop environment on the build machine.
#
# USAGE (from the project root):
#   packer init packer/builds/virtualbox/
#   packer build -var-file=packer/vars/virtualbox.pkrvars.hcl packer/builds/virtualbox/
# =============================================================================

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
    virtualbox = {
      version = "= 1.1.5"
      source  = "github.com/hashicorp/virtualbox"
    }
  }
}

source "virtualbox-iso" "bootstrap" {
  iso_url      = var.vbox_iso_url
  iso_checksum = var.vbox_iso_checksum

  vm_name   = var.vbox_vm_name
  cpus      = var.vbox_cpus
  memory    = var.vbox_memory
  disk_size = coalesce(var.vbox_disk_size, local.default_disk_mb)
  headless  = var.vbox_headless
  format    = var.vbox_format

  output_directory = var.vbox_output_directory

  # Guest OS type. "Debian_64" is a reasonable default for Debian 13.
  # Change for other distributions:
  #   Rocky Linux 10:    "RedHat_64"
  #   Ubuntu 26.04:      "Ubuntu_64"
  #   openSUSE Leap 16:  "openSUSE_64"
  # Run 'VBoxManage list ostypes' to see all valid values.
  guest_os_type = "Debian_64"

  # ---- HTTP server (preseed/kickstart) ----
  http_directory = "${path.root}/../../http"
  http_port_min  = 8080
  http_port_max  = 8090

  # ---- Boot sequence ----
  # NOTE: boot_command is OS-specific. See packer/builds/proxmox/ for
  # Debian 13 and Rocky Linux 10 examples.
  boot_wait = "5s"
  boot_command = [
    # TODO: Replace with OS-specific boot commands.
    # See packer/http/ for preseed/kickstart files.
    # See packer/builds/proxmox/ comments for examples.
  ]

  # ---- Communicator ----
  communicator = "ssh"
  ssh_username = "root"
  ssh_password = "packer"
  ssh_port     = 22
  ssh_timeout  = "20m"

  # Shutdown command used by Packer after provisioning.
  shutdown_command = "sudo systemctl poweroff"

  # ---- VirtualBox customization ----
  # natLocalHostReachable: enables the guest to reach 127.0.0.1 on the host
  # via the NAT adapter. This is required so the VM can fetch the preseed
  # file from Packer's HTTP server (which listens on 127.0.0.1:808x).
  # Without this, the installer cannot retrieve the preseed and hangs.
  vboxmanage = [
    ["modifyvm", "{{.Name}}", "--nat-localhostreachable1", "on"],
  ]
}

build {
  name    = "virtualbox-bootstrap"
  sources = ["source.virtualbox-iso.bootstrap"]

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
