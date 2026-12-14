# =============================================================================
# builds/virtualbox/variables.pkr.hcl — VirtualBox-specific Packer variable declarations
# =============================================================================

# URL to the OS ISO file.
# Can be an https:// URL (Packer will download it) or a file:// URL pointing
# to a locally downloaded ISO (faster and avoids re-downloading each build):
#   vbox_iso_url = "file:///home/user/isos/debian-13-amd64-netinst.iso"
variable "vbox_iso_url" {
  type        = string
  description = "URL or file:// path to the OS ISO. Use file:// for a locally cached ISO to avoid re-downloading."
}

# SHA256 checksum for the ISO.
variable "vbox_iso_checksum" {
  type        = string
  description = "Checksum for the ISO. Format: sha256:<hex-hash>. Find on the OS distribution's download page."
}

# Name for the resulting VM export.
variable "vbox_vm_name" {
  type        = string
  description = "Name for the VirtualBox VM and the exported OVF/OVA artifact."
  default     = "golden-bootstrap"
}

# CPU count for the build VM.
variable "vbox_cpus" {
  type        = number
  description = "Number of vCPUs for the build VM."
  default     = 2
}

# RAM in MB for the build VM.
variable "vbox_memory" {
  type        = number
  description = "RAM in MB for the build VM."
  default     = 2048
}

# Disk size in MB for the build VM.
variable "vbox_disk_size" {
  type        = number
  description = "Disk size in MB for the build VM. Unset: 51200 (50 GB), or 65536 (64 GB) with storage_layout: cis."
  default     = null
}

# Output directory for the exported OVF/OVA artifact.
variable "vbox_output_directory" {
  type        = string
  description = "Directory where the exported VM artifact (OVF/OVA) is written."
  default     = "output-virtualbox"
}

# When true, the VirtualBox GUI window is suppressed during the build.
# When false, a VirtualBox window opens and shows the VM console — useful for
# debugging preseed/kickstart issues, but requires a graphical desktop environment.
variable "vbox_headless" {
  type        = bool
  description = "Run the build VM headlessly (no GUI window). Set false to see the VM console for debugging — requires a graphical desktop."
  default     = true
}

# Export format for the built VM.
# ovf  — Open Virtualization Format (directory with .ovf + .vmdk files)
# ova  — single-file OVA archive (tar of ovf + vmdk)
# vagrant — Vagrant box format (for use with HashiCorp Vagrant)
variable "vbox_format" {
  type        = string
  description = "Export format. Options: ovf (directory), ova (single archive), vagrant (Vagrant box)."
  default     = "ovf"
}
