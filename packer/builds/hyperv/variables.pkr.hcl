# =============================================================================
# builds/hyperv/variables.pkr.hcl — Hyper-V-specific Packer variable declarations
#
# NOTE: Hyper-V builds require a Windows host with Hyper-V enabled.
# =============================================================================

# URL to the OS ISO file.
variable "hyperv_iso_url" {
  type        = string
  description = "URL or file:// path to the OS ISO."
}

# SHA256 checksum for the ISO.
variable "hyperv_iso_checksum" {
  type        = string
  description = "Checksum for the ISO. Format: sha256:<hex-hash>."
}

# Name of the Hyper-V virtual switch to connect the build VM to.
# IMPORTANT: The switch must have external network access so the build VM can:
#   1. Reach Packer's HTTP server (hosting the preseed/kickstart file) on
#      ports 8080–8090 during installation.
#   2. Reach the internet for package downloads during Ansible provisioning.
#
# The switch name must exactly match what is shown in:
#   Hyper-V Manager → Virtual Switch Manager → switch name
# Common switch names: "Default Switch", "External Switch", "LAN"
variable "hyperv_switch_name" {
  type        = string
  description = "Hyper-V virtual switch name. Must have external network access for Packer's HTTP server and package downloads. Must match exactly as shown in Hyper-V Manager → Virtual Switch Manager."
}

# Where the exported VM goes: a directory that does not exist yet, on a
# Windows disk (Hyper-V's service cannot write to \\wsl.localhost\ paths).
variable "hyperv_output_directory" {
  type        = string
  description = "Directory for the exported VM, on a Windows disk; it must not exist yet. Default: output-<build name> in the directory Packer runs in."
  default     = null
}

# The command Packer runs Ansible with. Unset: the WSL wrapper
# (packer/scripts/ansible-playbook-wsl.cmd), since Packer's Hyper-V builder
# runs only on Windows and Ansible does not. CI's checks validate this build
# on Linux, where the wrapper cannot run, and set ansible-playbook.
variable "hyperv_ansible_command" {
  type        = string
  description = "Command that runs Ansible. Default: packer/scripts/ansible-playbook-wsl.cmd (Ansible in WSL). ci/check-packer.sh sets ansible-playbook."
  default     = null
}

# Name for the resulting VM.
variable "hyperv_vm_name" {
  type        = string
  description = "Name for the Hyper-V build VM."
  default     = "golden-bootstrap"
}

# CPU count for the build VM.
variable "hyperv_cpus" {
  type        = number
  description = "Number of vCPUs for the build VM."
  default     = 2
}

# RAM in MB for the build VM.
variable "hyperv_memory" {
  type        = number
  description = "RAM in MB for the build VM."
  default     = 2048
}

# Disk size in MB for the build VM.
variable "hyperv_disk_size" {
  type        = number
  description = "Disk size in MB for the build VM. Unset: 51200 (50 GB), or 65536 (64 GB) with storage_layout: cis."
  default     = null
}

# Hyper-V generation. Generation 2 (the default) uses UEFI firmware and
# supports Secure Boot. Generation 1 uses legacy BIOS and does not support
# Secure Boot. Generation 2 is required when hyperv_enable_secure_boot is true.
variable "hyperv_generation" {
  type        = number
  description = "Hyper-V VM generation. 2 = UEFI (supports Secure Boot, required for hyperv_enable_secure_boot). 1 = legacy BIOS."
  default     = 2
}

# Enable Secure Boot on the build VM. Only available with Generation 2.
# Ensures the bootloader and kernel are signed by a trusted authority.
variable "hyperv_enable_secure_boot" {
  type        = bool
  description = "Enable UEFI Secure Boot. Requires hyperv_generation = 2."
  default     = true
}

# The Secure Boot template specifies which signing certificate authorities are
# trusted. MicrosoftUEFICertificateAuthority is the correct value for Linux
# distributions — it includes the Microsoft UEFI CA which signs the shim
# bootloader used by all major Linux distributions (Debian, Ubuntu, Rocky, SUSE).
# Do NOT use MicrosoftWindows8 (Windows-only).
variable "hyperv_secure_boot_template" {
  type        = string
  description = "Secure Boot template. Use MicrosoftUEFICertificateAuthority for Linux (includes shim signing CA). Do not use MicrosoftWindows8."
  default     = "MicrosoftUEFICertificateAuthority"
}
