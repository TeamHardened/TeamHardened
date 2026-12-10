# =============================================================================
# builds/linode/variables.pkr.hcl — Linode-specific Packer variable declarations
# =============================================================================

# Linode Personal Access Token.
# Required API token scopes:
#   Linodes:read_write  — create/delete the temporary build instance
#   Images:read_write   — save the finished build as a private image
#
# Create a token at:
#   Linode Cloud Manager → Profile (top-right) → API Tokens → Create Token
#
# Set via pkrvars.hcl (preferred) or the LINODE_TOKEN environment variable.
variable "linode_token" {
  type        = string
  description = "Linode Personal Access Token. Required scopes: Linodes:read_write, Images:read_write. Create at: Linode Cloud Manager → Profile → API Tokens."
  sensitive   = true
  default     = env("LINODE_TOKEN")
}

# Linode region where the build instance is created.
# The image is stored in this region (or the nearest one with Object Storage),
# and can create Linodes in any region.
# Other common values:
#   us-central  (Dallas)
#   us-west     (Fremont)
#   eu-west     (London)
#   eu-central  (Frankfurt)
#   ap-southeast (Singapore)
variable "linode_region" {
  type        = string
  description = "Linode region for the build instance. The image can create Linodes in any region. See: https://api.linode.com/v4/regions"
  default     = "us-east"
}

# Linode instance type used for the build.
# g6-nanode-1 is the cheapest instance type (1 vCPU, 1 GB RAM) and is
# sufficient for a Packer build — Ansible only installs packages and copies
# config files. Note: Linode bills by the hour, so a ~10-minute build costs
# a fraction of a cent at nanode pricing.
variable "linode_instance_type" {
  type        = string
  description = "Linode instance type for the build VM. g6-nanode-1 (1 vCPU, 1 GB RAM) is cheapest and sufficient. Billing applies during the build (~10 minutes)."
  default     = "g6-nanode-1"
}

# Base image to build from.
# Other supported values:
#   linode/rocky10         — Rocky Linux 10
#   linode/almalinux10     — AlmaLinux 10
#   linode/ubuntu26.04     — Ubuntu 26.04 LTS
#   linode/opensuse16.0    — openSUSE Leap 16.0
variable "linode_image" {
  type        = string
  description = "Linode base image slug. See: https://api.linode.com/v4/images (filter type=public). Common values: linode/debian13, linode/rocky10, linode/ubuntu26.04. Only releases listed in the README support table pass the playbook's distribution check."
  default     = "linode/debian13"
}

# Label for the saved private image.
variable "linode_image_label" {
  type        = string
  description = "Label for the saved Linode private image. Visible in Linode Cloud Manager → Images."
  default     = "golden-bootstrap"
}

# Description embedded in the saved private image metadata.
variable "linode_image_description" {
  type        = string
  description = "Description embedded in the Linode image metadata."
  default     = "Bootstrap golden image built by Packer"
}

variable "linode_image_limit_mb" {
  type        = number
  description = "The account's image size limit in MB: 6144 (6 GB) unless Linode Support raised it. The build stops before the capture when the disk's data is not 10% under it, which Linode requires."
  default     = 6144
}
