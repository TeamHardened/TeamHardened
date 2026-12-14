# =============================================================================
# builds/proxmox/variables.pkr.hcl — Proxmox VE-specific Packer variable declarations
# =============================================================================

# Proxmox VE API URL.
# Format: https://<proxmox-host>:8006/api2/json
# Replace proxmox.lan with your Proxmox server's hostname or IP address.
variable "proxmox_api_url" {
  type        = string
  description = "Proxmox VE API URL. Format: https://<host>:8006/api2/json"
  default     = "https://proxmox.lan:8006/api2/json"
}

# Proxmox API username in the format user@realm.
# It is strongly recommended to create a dedicated API user with minimal
# permissions rather than using root@pam:
#   pveum useradd packer@pve
#   pveum roleadd PackerRole -privs "Datastore.AllocateSpace Datastore.AllocateTemplate VM.Allocate VM.Audit VM.Clone VM.Config.CDROM VM.Config.CPU VM.Config.Cloudinit VM.Config.Disk VM.Config.HWType VM.Config.Memory VM.Config.Network VM.Config.Options VM.Monitor VM.PowerMgmt"
#   pveum acl modify / -user packer@pve -role PackerRole
variable "proxmox_username" {
  type        = string
  description = "Proxmox API username in user@realm format. Create a dedicated API user — see comments for required permissions."
  default     = "packer@pve"
}

# Proxmox API password or API token secret.
# Set via the PROXMOX_PASSWORD environment variable:
#   export PROXMOX_PASSWORD="your-password"
#   packer build ...
# Or pass as -var 'proxmox_password=...' (avoid — visible in process list).
variable "proxmox_password" {
  type        = string
  description = "Proxmox API password for the proxmox_username account. Set via PROXMOX_PASSWORD env var or pkrvars.hcl."
  sensitive   = true
  default     = env("PROXMOX_PASSWORD")
}

# Set to true when your Proxmox server uses a self-signed TLS certificate.
# Only disable TLS verification in isolated lab environments — in production,
# install a valid certificate from a trusted CA or your own internal CA.
variable "proxmox_tls_insecure" {
  type        = bool
  description = "Skip TLS certificate verification. Set true only for self-signed certs in lab environments."
  default     = false
}

# The Proxmox cluster node name where the VM will be created.
# Find your node name in Proxmox UI → Datacenter view (left panel shows node names).
variable "proxmox_node" {
  type        = string
  description = "Proxmox cluster node name where the build VM will be created. Visible in Proxmox UI → Datacenter → left panel."
  default     = "pve"
}

# Storage pool for the VM disk. Common values:
#   local-lvm  — LVM thin-pool (default on most installations)
#   local-zfs  — ZFS dataset
#   ceph       — Ceph distributed storage
# Check available pools: Proxmox UI → Datacenter → Storage.
variable "proxmox_storage_pool" {
  type        = string
  description = "Proxmox storage pool for the build VM disk. Common values: local-lvm, local-zfs. Check available pools in Proxmox UI → Datacenter → Storage."
  default     = "local-lvm"
}

# VM ID for the build VM and resulting template.
# 9000 is conventional for templates. Ensure it does not conflict with
# existing VMs — check Proxmox UI → Datacenter → all nodes for used IDs.
variable "proxmox_vm_id" {
  type        = number
  description = "VM ID for the build VM and resulting template. 9000 is conventional for templates. WARNING: must not conflict with existing VMs — check all nodes."
  default     = 9000
}

# Name for the resulting VM template.
variable "proxmox_template_name" {
  type        = string
  description = "Name for the resulting Proxmox VM template."
  default     = "golden-bootstrap"
}

# URL to download the ISO image. Examples:
#   Debian 13:  https://cdimage.debian.org/debian-cd/current/amd64/iso-cd/debian-13.x.x-amd64-netinst.iso
#   Rocky 10:   https://download.rockylinux.org/pub/rocky/10/isos/x86_64/Rocky-10.x-x86_64-minimal.iso
# Must be reachable from the Proxmox node (not Packer's host).
variable "proxmox_iso_url" {
  type        = string
  description = "URL to download the OS ISO. Must be reachable from the Proxmox node. See packer/vars/proxmox.pkrvars.hcl.example for OS-specific URLs."
}

# SHA256 checksum of the ISO for integrity verification.
# Format: sha256:<hex-hash>
# Find the checksum on the OS download page (usually a SHA256SUMS file).
variable "proxmox_iso_checksum" {
  type        = string
  description = "SHA256 checksum of the ISO. Format: sha256:<hex-hash>. Find on the OS download page."
}

# Proxmox storage pool where the downloaded ISO is stored.
# Usually local (default Proxmox ISO store). The ISO is downloaded once and
# cached; subsequent builds reuse the cached ISO.
variable "proxmox_iso_storage" {
  type        = string
  description = "Proxmox storage pool where the ISO is stored after download. Usually 'local'."
  default     = "local"
}

# Number of virtual CPU cores for the build VM.
variable "proxmox_cores" {
  type        = number
  description = "Number of vCPU cores for the build VM."
  default     = 2
}

# RAM in MB for the build VM.
variable "proxmox_memory" {
  type        = number
  description = "RAM in MB for the build VM."
  default     = 2048
}

# Disk size for the build VM (and resulting template).
variable "proxmox_disk_size" {
  type        = string
  description = "Disk size for the build VM. Becomes the template disk size. Format: 50G, 80G, etc. Unset: 50G, or 64G with storage_layout: cis."
  default     = null
}

# Run the build VM without KVM, with QEMU emulating the CPU (much slower).
# Only for Proxmox VE that itself runs in a VM without dependable nested
# virtualisation (a test lab in a VM in a VM), where KVM can stop the build
# VM with "internal-error". A Proxmox VE on hardware never needs it.
variable "proxmox_disable_kvm" {
  type        = bool
  description = "Emulate the build VM's CPU instead of using KVM: only for a nested Proxmox VE without dependable nested virtualisation."
  default     = false
}
