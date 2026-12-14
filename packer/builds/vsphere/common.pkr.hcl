# =============================================================================
# common.pkr.hcl — shared Packer variable declarations and locals
#
# These variables and locals are consumed by all platform build files.
# Each platform's variables.pkr.hcl (packer/builds/<platform>/) declares the
# variables only its builder uses.
#
# Edit this file, packer/variables/common.pkr.hcl, never a copy. Packer reads
# one directory per build, so each packer/builds/<platform>/ holds an
# identical copy (copies, not links: a Windows checkout turns a link into a
# text file). Refresh them after an edit, and ci/check-packer.sh fails until
# they match:
#   for d in packer/builds/*/; do cp packer/variables/common.pkr.hcl "$d"; done
# =============================================================================

# The deployment whose settings the image is built with (its admin
# accounts above all): an inventory directory, relative to the repository.
# Its group_vars/all/prompted.yml and settings.yml are passed to Ansible
# (-e @<file>), settings.yml last so it wins, as in a normal run. Every
# other setting comes from its default in the roles. The deployment's
# encrypted secrets.yml is not read: the bootstrap needs no secret.
variable "deployment" {
  type        = string
  description = "The deployment's inventory directory, relative to the repository (default: inventories/production)"
  default     = "inventories/production"
}

# The SSH port used during the Packer build.
# This is always 22 regardless of the deployment's ansible_port,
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

# Must match the deployment's admin_group (default: admins). The bootstrap-user.sh
# script adds packer-build to this group so it survives the AllowGroups sshd
# directive deployed by the ssh role.
variable "admin_group" {
  type        = string
  description = "The admin group name. Must match the deployment's admin_group (default: admins). The packer-build user is added to this group so sshd's AllowGroups directive does not block Packer mid-build."
  default     = "admins"
}

locals {
  # Absolute path to the Ansible project root (the directory containing
  # playbook.yml, ansible.cfg, roles/, inventories/, etc.).
  # path.root is the platform's directory (packer/builds/<platform>/), so
  # three levels up; abspath resolves it to the real on-disk path so Ansible
  # can find its config file and roles regardless of the working directory
  # from which packer build is invoked.
  ansible_project_root = abspath("${path.root}/../../..")

  # Timestamp in a sortable format, used as the default image tag when
  # var.image_tag is not set.
  timestamp = formatdate("YYYYMMDD-HHmmss", timestamp())

  # Resolved image tag: use the provided value (git SHA in CI) or fall back
  # to a timestamp for local builds.
  image_tag_resolved = var.image_tag != "" ? var.image_tag : local.timestamp

  # Extra arguments passed to every ansible-provisioner invocation:
  #   @prompted.yml, @settings.yml — the deployment's own settings (those
  #                        that exist), so the bootstrap roles have its
  #                        admin_users, firewall_public_ports, etc.
  # then, after them because the last -e wins, the values a build must use
  # whatever the deployment sets:
  #   ssh_port=22        — builds always use 22 (cloud default); real value
  #                        applied later. A deployment's own port would move
  #                        sshd away from Packer in the middle of the build
  #   container_platform=docker_root — the golden image runs no containers yet
  #   server_hostname=golden-image — placeholder hostname: one image serves
  #                        every host, each named by its own first run
  deployment_settings = [
    for f in ["prompted.yml", "settings.yml"] :
    "${local.ansible_project_root}/${var.deployment}/group_vars/all/${f}"
    if fileexists("${local.ansible_project_root}/${var.deployment}/group_vars/all/${f}")
  ]
  # The deployment's storage_layout, as Ansible will read it (settings.yml
  # over prompted.yml; the role's default, volumes, when neither sets it).
  # storage_layout: cis needs the installer to lay out /var and the rest
  # (packer/README.md, "The disk"): the ISO builds then serve each
  # installer's -cis twin (packer/http/*-cis.*), named with this suffix, on
  # a larger disk. Read as a line of its own at the start of the file's
  # top level ("storage_layout: cis"), not by parsing the YAML, which an
  # inline vault value or a file of comments alone would stop.
  storage_layout = try(coalesce(reverse([
    for f in local.deployment_settings :
    try(regex("(?m)^storage_layout:[ \t]*[\"']?([a-z]+)", file(f))[0], "")
  ])...), "volumes")
  installer_suffix = local.storage_layout == "cis" ? "-cis" : ""
  # The build disk when its <platform>_disk_size is not set, in MB: room
  # for the installer's volumes and the free space the base role turns into
  # the container storage's volume and the reserve.
  default_disk_mb = local.storage_layout == "cis" ? 65536 : 51200

  ansible_extra_arguments = concat(
    flatten([for f in local.deployment_settings : ["-e", "@${f}"]]),
    [
      "-e", "ssh_port=22",
      "-e", "container_platform=docker_root",
      "-e", "server_hostname=golden-image",
    ],
  )
}
