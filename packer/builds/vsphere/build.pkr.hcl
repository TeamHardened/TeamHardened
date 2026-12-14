# =============================================================================
# builds/vsphere/build.pkr.hcl — Packer build definition for VMware vSphere
#
# Creates a vSphere VM template with the bootstrap Ansible roles pre-applied.
# Nodes cloned from this template skip straight to the full provisioning run.
#
# HOW VSPHERE BUILDS WORK:
#   Like Proxmox, vSphere builds are ISO-based. Packer creates a VM, boots
#   from the ISO, serves a preseed/kickstart via HTTP, then converts the VM
#   to a template.
#
#   HTTP SERVER WARNING: Packer's HTTP server runs on the machine running Packer.
#   The VM boots on an ESXi host. If the ESXi host and the Packer machine are
#   on different network segments (common in enterprise environments), the VM
#   may not be able to reach the HTTP server. Solutions:
#     Option A (simplest): Run Packer on a machine in the same network as the ESXi hosts.
#     Option B: Use cd_files to create a mounted ISO with the preseed file instead
#               of the HTTP server. See Packer docs: vsphere-iso → cd_files.
#     Option C: Upload the preseed to a web server already accessible from the ESXi network.
#
#   TEMPLATE CONVERSION: convert_to_template = true converts the finished VM to
#   a vSphere template. Templates cannot be powered on directly but can be
#   instantly cloned with right-click → Clone → Clone to Virtual Machine.
#
# USAGE:
#   packer init packer/builds/vsphere/
#   packer build -var-file=packer/vars/vsphere.pkrvars.hcl packer/builds/vsphere/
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
    vsphere = {
      version = "= 2.5.0"
      source  = "github.com/hashicorp/vsphere"
    }
  }
}

source "vsphere-iso" "bootstrap" {
  # ---- Connection ----
  vcenter_server      = var.vsphere_server
  username            = var.vsphere_username
  password            = var.vsphere_password
  insecure_connection = var.vsphere_insecure_connection

  # ---- Location ----
  datacenter = var.vsphere_datacenter
  cluster    = var.vsphere_cluster
  datastore  = var.vsphere_datastore
  folder     = var.vsphere_folder

  # ---- VM configuration ----
  vm_name = var.vsphere_vm_name
  CPUs    = var.vsphere_cpus
  RAM     = var.vsphere_memory

  # EFI firmware: required for Secure Boot and modern OS installations.
  # Legacy BIOS (firmware = "bios") works too but is not recommended for
  # new deployments on hardware that supports UEFI.
  firmware = "efi"

  # pvscsi (paravirtual SCSI) is VMware's optimized disk controller.
  # It has significantly lower CPU overhead than the emulated LSI Logic or
  # BusLogic controllers — critical for I/O-intensive workloads.
  disk_controller_type = ["pvscsi"]

  # ---- Storage ----
  storage {
    disk_size             = coalesce(var.vsphere_disk_size, local.default_disk_mb)
    disk_thin_provisioned = true
  }

  # ---- Network ----
  network_adapters {
    network      = var.vsphere_network
    network_card = "vmxnet3"
  }

  # ---- ISO ----
  iso_url      = var.vsphere_iso_url
  iso_checksum = var.vsphere_iso_checksum
  # iso_paths: leave null — using iso_url is preferred for reproducibility.
  # Set iso_paths instead if the ISO is already uploaded to a vSphere datastore:
  # iso_paths = ["[datastore1] ISOs/debian-13-amd64-netinst.iso"]

  # ---- HTTP server (preseed/kickstart) ----
  http_directory = "${path.root}/../../http"
  http_port_min  = 8080
  http_port_max  = 8090

  # ---- Boot sequence ----
  # NOTE: boot_command is OS-specific. See packer/builds/proxmox/
  # for Debian 13 and Rocky Linux 10 examples.
  # WARNING: If the VM cannot reach Packer's HTTP server, use cd_files instead.
  # See: https://developer.hashicorp.com/packer/plugins/builders/vsphere/vsphere-iso#cd-configuration
  boot_wait = "10s"
  boot_command = [
    # TODO: Replace with OS-specific boot commands.
    # See packer/http/ for preseed/kickstart files.
  ]

  # ---- Communicator ----
  communicator = "ssh"
  ssh_username = "root"
  ssh_password = "packer"
  ssh_port     = 22
  ssh_timeout  = "20m"

  # ---- Template conversion ----
  # Convert the finished VM to a vSphere template. Templates are read-only
  # and can be cloned instantly. To export to OVF instead, uncomment the
  # export block below and set convert_to_template = false.
  convert_to_template = true

  # Export to OVF (uncomment if you need a portable artifact instead of a template).
  # Remove or set convert_to_template = false when using this.
  # export {
  #   output_directory = "output-vsphere"
  # }
}

build {
  name    = "vsphere-bootstrap"
  sources = ["source.vsphere-iso.bootstrap"]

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

  # Step 3: Install open-vm-tools (VMware guest tools for Linux).
  # open-vm-tools provides:
  #   - Guest IP reporting to vCenter
  #   - Graceful shutdown/reboot from vCenter UI
  #   - Time synchronization with the ESXi host
  #   - File quiescing for vSphere snapshots
  provisioner "shell" {
    inline = [
      "set -euo pipefail",
      "echo '==> Installing open-vm-tools'",
      "if command -v apt-get &>/dev/null; then",
      "  apt-get install -y open-vm-tools",
      "elif command -v dnf &>/dev/null; then",
      "  dnf install -y open-vm-tools",
      "elif command -v zypper &>/dev/null; then",
      "  zypper install -y open-vm-tools",
      "fi",
      "systemctl enable vmtoolsd || true",
    ]
    execute_command = "sudo bash -c '{{ .Vars }} {{ .Path }}'"
  }

  # Step 4: Sysprep — clean the image before template conversion.
  provisioner "shell" {
    script          = "${path.root}/../../scripts/sysprep.sh"
    execute_command = "sudo bash '{{ .Path }}'"
  }

  # Record the image in the deployment, for launch.yml (roles/launch): each
  # build appends its image's ID to this file, and launch.yml creates
  # servers from the newest one. A dotfile, so Ansible does not read it as
  # inventory.
  post-processor "manifest" {
    output     = "${local.ansible_project_root}/${var.deployment}/.packer-manifest.json"
    strip_path = true
  }
}
