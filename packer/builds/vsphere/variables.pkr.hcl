# =============================================================================
# builds/vsphere/variables.pkr.hcl — VMware vSphere-specific Packer variable declarations
# =============================================================================

# vCenter Server hostname or IP address.
# This is the vCenter Server Appliance (VCSA) FQDN or IP — not the ESXi host directly.
# Example: vcenter.corp.example.com or 192.168.1.10
variable "vsphere_server" {
  type        = string
  description = "vCenter Server FQDN or IP address. This is the VCSA endpoint, not an individual ESXi host."
}

# vSphere/vCenter username.
# The account needs these minimum permissions:
#   Datastore: Allocate space, Browse datastore, Low level file operations
#   Network: Assign network
#   Resource: Assign virtual machine to resource pool
#   vApp: Import
#   Virtual Machine: All privileges under Configuration, Interaction, Inventory, Provisioning
# Dedicated service accounts are strongly preferred over using administrator@vsphere.local.
variable "vsphere_username" {
  type        = string
  description = "vCenter username. Requires VM creation, configuration, and template conversion permissions. Use a dedicated service account."
  default     = "packer@vsphere.local"
}

# vCenter password.
# Set via the VSPHERE_PASSWORD environment variable:
#   export VSPHERE_PASSWORD="your-password"
#   packer build ...
variable "vsphere_password" {
  type        = string
  description = "vCenter password. Set via VSPHERE_PASSWORD env var or pkrvars.hcl."
  sensitive   = true
  default     = env("VSPHERE_PASSWORD")
}

# Set to true when your vCenter uses a self-signed or internal CA certificate.
variable "vsphere_insecure_connection" {
  type        = bool
  description = "Skip TLS certificate verification. Set true only for self-signed/internal CA certs in lab environments."
  default     = false
}

# vSphere datacenter name.
# Find it in vCenter UI → Hosts and Clusters → datacenter name in the tree.
variable "vsphere_datacenter" {
  type        = string
  description = "vSphere datacenter name as shown in vCenter UI → Hosts and Clusters."
}

# vSphere cluster or host where the VM will be created.
variable "vsphere_cluster" {
  type        = string
  description = "vSphere cluster name where the build VM will be created."
}

# vSphere datastore for the VM disk.
variable "vsphere_datastore" {
  type        = string
  description = "vSphere datastore for the build VM disk."
}

# vSphere portgroup/network for the build VM.
# IMPORTANT: The VM must be able to reach the machine running Packer on the
# configured http_port range (8080–8090) for the preseed/kickstart HTTP server.
# If Packer and the VM are on different network segments, either use a shared
# segment or pass the preseed via a mounted ISO (cd_files) instead.
variable "vsphere_network" {
  type        = string
  description = "vSphere portgroup name for the build VM network adapter. The VM must reach Packer's HTTP server on ports 8080-8090."
  default     = "VM Network"
}

# vSphere folder where the template will be placed.
variable "vsphere_folder" {
  type        = string
  description = "vSphere inventory folder path for the resulting template. Created automatically if it doesn't exist."
  default     = "Templates"
}

# Name for the resulting VM template.
variable "vsphere_vm_name" {
  type        = string
  description = "Name for the vSphere VM and resulting template."
  default     = "golden-bootstrap"
}

# CPU count for the build VM.
variable "vsphere_cpus" {
  type        = number
  description = "Number of vCPUs for the build VM."
  default     = 2
}

# RAM in MB for the build VM.
variable "vsphere_memory" {
  type        = number
  description = "RAM in MB for the build VM."
  default     = 2048
}

# Disk size in MB for the build VM.
variable "vsphere_disk_size" {
  type        = number
  description = "Disk size in MB for the build VM. Unset: 51200 (50 GB), or 65536 (64 GB) with storage_layout: cis."
  default     = null
}

# URL to download the OS ISO.
variable "vsphere_iso_url" {
  type        = string
  description = "URL or datastore path to the OS ISO. Can be https:// or a vSphere datastore path like [datastore1] ISOs/debian-13.iso."
}

# Checksum for the ISO.
variable "vsphere_iso_checksum" {
  type        = string
  description = "Checksum for the ISO. Format: sha256:<hex-hash>."
}
