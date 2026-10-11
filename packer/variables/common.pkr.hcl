# =============================================================================
# common.pkr.hcl — shared Packer variable declarations and locals
#
# These variables and locals are consumed by all platform build files.
# Platform-specific variable files (linode.pkr.hcl, hetzner.pkr.hcl, etc.)
# declare additional variables used only by their respective builders.
# =============================================================================

# Extra variable files to pass to Ansible via -e @<file>. Defaults to all
# three group_vars/all/*.yml files so the bootstrap play receives the same
# variable set that a normal ansible-playbook run would see.
variable "ansible_extra_vars_files" {
  type        = list(string)
  description = "Paths to group_vars/all/*.yml files passed to Ansible via -e @<file>. Relative to path.root/.."
  default     = []
  # Overridden by the locals block below — the default is not used directly
  # because locals can compute the absolute path using path.root.
}

# The SSH port used during the Packer build.
# This is always 22 regardless of the ssh_port set in group_vars/all/quickstart.yml,
# because the image is built on a fresh cloud instance with the default port.
# The ssh role will apply the configured ssh_port during the full provisioning
# run after a node is launched from this image.
variable "ssh_port" {
  type        = number
  description = "SSH port used during the Packer build. Always 22 — the real value is applied by the full provisioning run."
  default     = 22
}

# The temporary user created by bootstrap-user.sh that Ansible connects as.
variable "build_username" {
  type        = string
  description = "Username of the temporary build account created by bootstrap-user.sh and deleted by sysprep.sh."
  default     = "packer-build"
}

# The OS family being built. Used to set metadata labels on the resulting image
# so operators can find images by family without parsing the image name.
variable "os_family" {
  type        = string
  description = "OS family for this image build. One of: debian, ubuntu, rhel, suse. Used for image metadata labels."
  default     = "debian"
}

# Override with the git commit SHA in CI so images are traceable to the exact
# code revision that built them. Leave blank to use a timestamp (default).
variable "image_tag" {
  type        = string
  description = "Version tag embedded in the image name. Set to git SHA in CI (e.g. var.image_tag = \"$GITHUB_SHA\"). Defaults to a timestamp when blank."
  default     = ""
}

# Must match admin_group in group_vars/all/quickstart.yml. The bootstrap-user.sh
# script adds packer-build to this group so it survives the AllowGroups sshd
# directive deployed by the ssh role.
variable "admin_group" {
  type        = string
  description = "The admin group name. Must match admin_group in group_vars/all/quickstart.yml. The packer-build user is added to this group so sshd's AllowGroups directive does not block Packer mid-build."
  default     = "admins"
}

locals {
  # Absolute path to the Ansible project root (the directory containing
  # playbook.yml, ansible.cfg, group_vars/, roles/, etc.).
  # abspath resolves packer/../ to the real on-disk path so Ansible can find
  # its config file and group_vars regardless of the working directory from
  # which packer build is invoked.
  ansible_project_root = abspath("${path.root}/..")

  # Timestamp in a sortable format, used as the default image tag when
  # var.image_tag is not set.
  timestamp = formatdate("YYYYMMDD-HHmmss", timestamp())

  # Resolved image tag: use the provided value (git SHA in CI) or fall back
  # to a timestamp for local builds.
  image_tag_resolved = var.image_tag != "" ? var.image_tag : local.timestamp

  # Extra arguments passed to every ansible-provisioner invocation.
  # These override variables that differ between a normal playbook run and a
  # Packer build:
  #   ssh_port=22        — builds always use 22 (cloud default); real value applied later
  #   container_mode=none — no orchestration is configured in the golden image
  #   server_hostname=golden-image — placeholder hostname for the build VM
  #   @*.yml             — load all group_vars/all/* files so bootstrap roles
  #                        have admin_users, ssh_port, ufw_allowed_ports, etc.
  ansible_extra_arguments = [
    "-e", "ssh_port=22",
    "-e", "container_mode=none",
    "-e", "server_hostname=golden-image",
    "-e", "@${local.ansible_project_root}/group_vars/all/quickstart.yml",
    "-e", "@${local.ansible_project_root}/group_vars/all/features.yml",
    "-e", "@${local.ansible_project_root}/group_vars/all/advanced.yml",
  ]
}
