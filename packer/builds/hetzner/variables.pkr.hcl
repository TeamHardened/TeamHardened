# =============================================================================
# builds/hetzner/variables.pkr.hcl — Hetzner Cloud-specific Packer variable declarations
# =============================================================================

# Hetzner Cloud API Token.
# Create at:
#   Hetzner Cloud Console → Project → Security → API Tokens → Generate API Token
# The token needs Read/Write access to create servers and snapshots.
variable "hcloud_token" {
  type        = string
  description = "Hetzner Cloud API Token with Read/Write permissions. Create at: Hetzner Cloud Console → Project → Security → API Tokens."
  sensitive   = true
  default     = env("HCLOUD_TOKEN")
}

# Hetzner Cloud location for the build server.
# Other available locations:
#   fsn1  — Falkenstein, Germany
#   hel1  — Helsinki, Finland
#   ash   — Ashburn, VA (USA)
#   sin   — Singapore
# Note: Hetzner snapshots are not location-specific — a snapshot created in
# nbg1 can be used to create servers in any Hetzner location.
variable "hcloud_location" {
  type        = string
  description = "Hetzner Cloud location for the build server. Options: nbg1 (Nuremberg), fsn1 (Falkenstein), hel1 (Helsinki), ash (Ashburn), sin (Singapore)."
  default     = "nbg1"
}

# Hetzner Cloud server type for the build.
# cx22 is the cheapest x86 type (2 vCPU, 4 GB RAM).
# For ARM64 builds, use cax11 (2 ARM64 vCPU, 4 GB RAM) — cheaper and faster
# for ARM-native workloads. Note that ARM images cannot boot on x86 servers.
variable "hcloud_server_type" {
  type        = string
  description = "Hetzner Cloud server type for the build VM. cx22 is cheapest x86 (2 vCPU, 4 GB RAM). Use cax11 for ARM64 builds."
  default     = "cx22"
}

# Hetzner Cloud base image to build from.
# Other supported values:
#   rocky-10     — Rocky Linux 10
#   ubuntu-26.04 — Ubuntu 26.04 LTS (check current Hetzner availability)
#   opensuse-15.6 — openSUSE Leap 15.6 (check current Hetzner availability)
variable "hcloud_base_image" {
  type        = string
  description = "Hetzner Cloud base image name. See available images via: hcloud image list --type system. Common values: debian-13, rocky-10, ubuntu-26.04. Only releases listed in the README support table pass the playbook's distribution check."
  default     = "debian-13"
}

# Name for the saved snapshot.
variable "hcloud_snapshot_name" {
  type        = string
  description = "Base name for the Hetzner Cloud snapshot. A timestamp or image_tag is appended to make it unique."
  default     = "golden-bootstrap"
}
