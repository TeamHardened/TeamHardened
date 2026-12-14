# =============================================================================
# builds/proxmox/build.pkr.hcl — Packer build definition for Proxmox VE
#
# Creates a Proxmox VM template with the bootstrap Ansible roles pre-applied.
# Nodes cloned from this template skip straight to the full provisioning run.
#
# HOW PROXMOX BUILDS WORK:
#   Unlike cloud builds, Proxmox uses an ISO-based installation. Packer:
#     1. Downloads the ISO and uploads it to Proxmox storage
#     2. Creates a VM and boots from the ISO
#     3. Serves a preseed/kickstart file via a local HTTP server (http_directory)
#     4. The VM's installer fetches the preseed via boot_command parameters
#     5. After installation, Packer connects via SSH and runs the provisioners
#     6. Packer converts the finished VM to a template
#
#   HTTP SERVER NOTE: Packer runs a small HTTP server on the Packer host's IP
#   to serve the preseed/kickstart file. The build VM must be able to reach
#   this IP on ports http_port_min–http_port_max (8080–8090). Check that:
#     - The Proxmox VM is on a network with a route to the Packer host
#     - No firewall on the Packer host blocks connections on ports 8080–8090
#
#   VM TEMPLATE ID: 9000 is conventional for templates. Ensure it does not
#   conflict with existing VMs across all Proxmox nodes.
#
#   QEMU GUEST AGENT: Installed before sysprep to enable clean shutdown
#   signalling and accurate IP reporting in the Proxmox UI.
#
# USAGE:
#   packer init packer/builds/proxmox/
#   packer build -var-file=packer/vars/proxmox.pkrvars.hcl packer/builds/proxmox/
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
    proxmox = {
      # 1.2.0: the boot_iso block below.
      version = "= 1.2.4"
      source  = "github.com/hashicorp/proxmox"
    }
  }
}

source "proxmox-iso" "bootstrap" {
  # ---- Connection ----
  proxmox_url              = var.proxmox_api_url
  username                 = var.proxmox_username
  password                 = var.proxmox_password
  insecure_skip_tls_verify = var.proxmox_tls_insecure
  node                     = var.proxmox_node

  # ---- VM identity ----
  vm_id   = var.proxmox_vm_id
  vm_name = var.proxmox_template_name

  # ---- Resources ----
  cores  = var.proxmox_cores
  memory = var.proxmox_memory

  # Emulated CPU for a nested lab (see the variable); qemu64 is a CPU model
  # QEMU's emulator supports in full.
  disable_kvm = var.proxmox_disable_kvm
  cpu_type    = var.proxmox_disable_kvm ? "qemu64" : null

  # os = "l26" tells Proxmox this is a Linux 2.6+ kernel — enables virtio
  # balloon, paravirtual clocksource, and other optimizations.
  os = "l26"

  # ---- Boot disk ----
  # virtio-scsi-pci is the preferred SCSI controller for Linux VMs — it uses
  # the paravirtual driver (lower CPU overhead than emulated SCSI) and
  # supports hotplug and discard (TRIM).
  scsi_controller = "virtio-scsi-pci"

  disks {
    type         = "scsi"
    storage_pool = var.proxmox_storage_pool
    disk_size    = coalesce(var.proxmox_disk_size, "${floor(local.default_disk_mb / 1024)}G")
    # raw format: no snapshot/copy-on-write overhead; best performance on LVM
    format = "raw"
    # Pass the guest's discards (fstrim) to the storage, so blocks it frees
    # are freed in a thin pool too: sysprep.sh trims instead of writing
    # zeros, and the template takes only what it uses.
    discard = true
  }

  # ---- Network ----
  network_adapters {
    model  = "virtio"
    bridge = "vmbr0"
  }

  # ---- ISO ----
  # The installer ISO, attached as an IDE CD-ROM (as Proxmox attaches one by
  # default), checked against its checksum, and detached once installed.
  # The Proxmox node downloads it into iso_storage_pool and checks it
  # (iso_download_pve), so the ISO is not downloaded here (into
  # downloaded_iso_path/ in the current directory) and uploaded again.
  boot_iso {
    type             = "ide"
    iso_url          = var.proxmox_iso_url
    iso_checksum     = var.proxmox_iso_checksum
    iso_storage_pool = var.proxmox_iso_storage
    iso_download_pve = true
    unmount          = true
  }

  # ---- HTTP server (preseed/kickstart) ----
  # Packer serves files from this directory via a temporary HTTP server.
  # boot_command below instructs the installer to fetch the preseed from
  # http://{{ .HTTPIP }}:{{ .HTTPPort }}/<filename>
  http_directory = "${path.root}/../../http"
  http_port_min  = 8080
  http_port_max  = 8090

  # ---- Boot sequence ----
  # Keys typed at the installer's boot menu, so it installs unattended from
  # the preseed/kickstart Packer serves (http://{{ .HTTPIP }}:{{ .HTTPPort }}/).
  # Chosen by os_family; only Debian 13 is written (and tested) so far. For
  # the others, write the sequence their installer needs here, from the
  # files in packer/http/:
  #   Rocky Linux 10: "<up><wait>", "e<wait>", "<down><down><end>",
  #     " inst.ks=http://{{ .HTTPIP }}:{{ .HTTPPort }}/rocky10-ks.cfg<wait>", "<F10><wait>"
  # Debian 13 (BIOS, isolinux): Esc leaves the graphical menu for the boot:
  # prompt; "auto" installs with the preseed, asking nothing. The host name
  # is given here too: "auto" sets up the network before it reads the
  # preseed, so the preseed's netcfg answers come too late.
  boot_wait = "10s"
  boot_command = lookup({
    debian = [
      "<esc><wait>",
      "auto url=http://{{ .HTTPIP }}:{{ .HTTPPort }}/debian13-preseed${local.installer_suffix}.cfg hostname=golden-image domain=localdomain<enter>",
    ]
  }, var.os_family, [])

  # ---- Communicator ----
  communicator = "ssh"
  ssh_username = "root"
  # NOTE: The root password here must match the password set in the
  # preseed/kickstart file. For production use, consider ssh_private_key_file
  # instead: inject a temporary public key via the preseed late_command and
  # reference its private key here.
  ssh_password = "packer"
  ssh_port     = 22
  # The whole OS install happens before SSH answers: much longer with an
  # emulated CPU (proxmox_disable_kvm).
  ssh_timeout = var.proxmox_disable_kvm ? "90m" : "20m"

  # ---- Template ----
  template_name        = var.proxmox_template_name
  template_description = "Bootstrap golden image — built by Packer on ${local.timestamp}"

  # Enable the QEMU guest agent. Allows Proxmox to:
  #   - Properly shut down the VM (via guest agent, not ACPI power off)
  #   - Read the VM's IP address from inside the guest
  #   - Quiesce the filesystem before snapshots
  qemu_agent = true
}

build {
  name    = "proxmox-bootstrap"
  sources = ["source.proxmox-iso.bootstrap"]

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

  # Step 3: Install QEMU guest agent.
  # Must run after Ansible (which may have changed the package lists) and
  # before sysprep (which cleans up). Uses command -v guards to detect the
  # package manager, supporting all four target distributions.
  provisioner "shell" {
    inline = [
      "set -euo pipefail",
      "echo '==> Installing QEMU guest agent'",
      "if command -v apt-get &>/dev/null; then",
      "  apt-get install -y qemu-guest-agent",
      "elif command -v dnf &>/dev/null; then",
      "  dnf install -y qemu-guest-agent",
      "elif command -v zypper &>/dev/null; then",
      "  zypper install -y qemu-guest-agent",
      "fi",
      "systemctl enable qemu-guest-agent || true",
    ]
    execute_command = "sudo bash -c '{{ .Vars }} {{ .Path }}'"
  }

  # Step 4: Sysprep — clean the image before the template snapshot.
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
