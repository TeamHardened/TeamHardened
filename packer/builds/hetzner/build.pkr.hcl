# =============================================================================
# builds/hetzner/build.pkr.hcl — Packer build definition for Hetzner Cloud
#
# Creates a Hetzner Cloud snapshot (golden image) with the bootstrap Ansible
# roles pre-applied. Nodes launched from this snapshot skip straight to the
# full provisioning run (Docker, IDS, etc.).
#
# HOW HETZNER BUILDS WORK:
#   Like Linode, Hetzner builds start from a base system image — no preseed
#   or HTTP server is required. Packer creates a temporary server, runs the
#   provisioners, then converts the server disk to a snapshot.
#
#   SNAPSHOT vs IMAGE: Hetzner calls the artifact a "snapshot" (not an image).
#   Snapshots are usable across all server types in the same project and are
#   not location-specific — you can boot a snapshot in any Hetzner location.
#
#   BILLING NOTE: Hetzner bills by the minute for the build server. A ~15-minute
#   build on cx22 costs less than €0.01. Snapshots are billed at €0.0119/GB/month.
#
# USAGE:
#   packer init packer/builds/hetzner/
#   packer build -var-file=packer/vars/hetzner.pkrvars.hcl packer/builds/hetzner/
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
    hcloud = {
      version = "= 1.8.2"
      source  = "github.com/hetznercloud/hcloud"
    }
  }
}

source "hcloud" "bootstrap" {
  token       = var.hcloud_token
  location    = var.hcloud_location
  server_type = var.hcloud_server_type
  image       = var.hcloud_base_image

  # Name for the temporary build server.
  server_name = "packer-build-${local.image_tag_resolved}"

  # Name for the saved snapshot.
  snapshot_name = "${var.hcloud_snapshot_name}-${local.image_tag_resolved}"

  # Labels applied to the snapshot for filtering and discovery.
  # Visible in Hetzner Cloud Console → Images (Snapshots tab) → Labels.
  snapshot_labels = {
    "built-by"  = "packer"
    "os-family" = var.os_family
  }

  # Communicator: SSH as root (Hetzner base images use root SSH by default).
  communicator = "ssh"
  ssh_username = "root"
  ssh_port     = 22
  ssh_timeout  = "10m"
}

build {
  name    = "hetzner-bootstrap"
  sources = ["source.hcloud.bootstrap"]

  # Step 1: Create the packer-build user BEFORE Ansible runs.
  # This is critical: the ssh role deploys AllowGroups {{ admin_group }},
  # and if packer-build is not in that group before the reload, Packer's
  # SSH session will be rejected. See bootstrap-user.sh for full explanation.
  provisioner "shell" {
    script = "${path.root}/../../scripts/bootstrap-user.sh"
    environment_vars = [
      "BUILD_PUBLIC_KEY=${build.SSHPublicKey}",
      "ADMIN_GROUP=${var.admin_group}",
    ]
  }

  # Step 2: Run the bootstrap Ansible play (base, users, ssh, firewall roles).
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

  # Step 3: Sysprep — clean the image before the snapshot is taken.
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
