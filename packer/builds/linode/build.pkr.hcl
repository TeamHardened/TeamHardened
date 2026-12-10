# =============================================================================
# builds/linode/build.pkr.hcl — Packer build definition for Linode
#
# Creates a private Linode Image (golden image) with the bootstrap Ansible
# roles pre-applied. Nodes launched from this image skip straight to the
# full provisioning run (Docker, IDS, etc.).
#
# HOW LINODE BUILDS WORK:
#   Unlike ISO-based builds, Linode images use Linode's own base images as the
#   starting point — no preseed/kickstart or HTTP server is required. Packer
#   creates a temporary Linode instance, runs the provisioners, then converts
#   the instance disk to a private Image accessible from your account.
#
#   BILLING NOTE: Linode bills by the hour. The build VM runs for approximately
#   10–15 minutes (Ansible provisioning). You are billed a fraction of the
#   hourly rate for g6-nanode-1 (~$0.01 at 2024 pricing). The resulting private
#   Image storage is billed separately (~$0.10/GB/month).
#
#   REGIONAL NOTE: The resulting Image is stored in the region where the build
#   ran. To use the image in other regions, clone it via:
#     Linode Cloud Manager → Images → (image) → Clone
#
# USAGE:
#   packer init packer/builds/linode/
#   packer build -var-file=packer/vars/linode.pkrvars.hcl packer/builds/linode/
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
    linode = {
      version = "= 1.13.1"
      source  = "github.com/linode/linode"
    }
  }
}

source "linode" "bootstrap" {
  linode_token  = var.linode_token
  image         = var.linode_image
  region        = var.linode_region
  instance_type = var.linode_instance_type

  # Label for the temporary build instance (visible in Cloud Manager during build).
  instance_label = "packer-build-${local.image_tag_resolved}"

  # Label for the saved private Image.
  image_label = "${var.linode_image_label}-${local.image_tag_resolved}"

  # Description embedded in the Image metadata.
  image_description = "${var.linode_image_description} — built ${local.timestamp}"

  # Communicator: SSH as root (Linode base images use root SSH by default).
  # The bootstrap-user.sh provisioner creates packer-build before the ansible
  # provisioner runs. The ansible provisioner then connects as packer-build.
  communicator = "ssh"
  ssh_username = "root"
  ssh_port     = 22
  ssh_timeout  = "10m"
}

build {
  name    = "linode-bootstrap"
  sources = ["source.linode.bootstrap"]

  # Step 1: Create the packer-build user BEFORE Ansible runs.
  # This is critical: the ssh role deploys AllowGroups {{ admin_group }},
  # and if packer-build is not in that group before the reload, Packer's
  # SSH session will be rejected. See bootstrap-user.sh for full explanation.
  provisioner "shell" {
    script = "${path.root}/../../scripts/bootstrap-user.sh"
    environment_vars = [
      # build.SSHPublicKey is the ephemeral public key Packer generated for
      # this build. bootstrap-user.sh writes it to packer-build's authorized_keys.
      "BUILD_PUBLIC_KEY=${build.SSHPublicKey}",
      "ADMIN_GROUP=${var.admin_group}",
    ]
  }

  # Step 2: Run the bootstrap Ansible play (base, users, ssh, firewall roles).
  # Connects as packer-build (created above). The ANSIBLE_CONFIG env var points
  # to the project's ansible.cfg so Packer uses the same configuration as a
  # normal provisioning run.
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
  # Deletes packer-build, SSH host keys, machine-id, logs, and package cache.
  # Must run as root (the ansible provisioner connected as packer-build,
  # but shell provisioners reconnect from scratch using the source block's
  # ssh_username = "root").
  provisioner "shell" {
    script          = "${path.root}/../../scripts/sysprep.sh"
    execute_command = "sudo bash '{{ .Path }}'"
  }

  # Step 4: Check the image fits. Linode captures a disk only while the data
  # on it stays 10% under the account's image size limit (6 GB unless
  # Support raised it: techdocs.akamai.com/cloud-computing/docs/capture-an-image).
  # Over it, the capture fails after a minute or two with only "Unable to
  # create image… Please contact support", so the build stops here instead,
  # naming what takes the space.
  provisioner "shell" {
    execute_command  = "sudo env {{ .Vars }} bash '{{ .Path }}'"
    environment_vars = ["LIMIT_MB=${var.linode_image_limit_mb}"]
    inline = [
      "used_mb=$(( $(df --output=used -k / | tail -1) / 1024 ))",
      "max_mb=$(( LIMIT_MB * 9 / 10 ))",
      "echo \"==> Disk data: $${used_mb} MB of the $${max_mb} MB an image may hold\"",
      "if [ \"$${used_mb}\" -ge \"$${max_mb}\" ]; then du -xh --max-depth=2 / 2>/dev/null | sort -rh | head -15; echo \"Too large for a Linode image: raise linode_image_limit_mb after Support raises the account's limit, or install less in the image.\" >&2; exit 1; fi",
    ]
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
