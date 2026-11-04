#!/bin/bash
# =============================================================================
# proxmox-test-vms.sh — a throwaway VM per supported distribution, on a
# Proxmox VE node, for the tests in this directory
#
# Run as root on the node (tests/kernel/README.md):
#   proxmox-test-vms.sh up <distribution> <ssh public key file>
#       creates the VM from the distribution's official cloud image (a
#       template, made once), starts it, and prints its inventory line once
#       the guest agent reports its address
#   proxmox-test-vms.sh down <distribution>     deletes the VM
#   proxmox-test-vms.sh list                    the distributions
#
# Distributions: debian13 ubuntu2604 rocky10 leap16. Each VM has the
# account "labtest" with the key and passwordless sudo (cloud-init), and
# nothing else of this playbook: tests install what they need.
#
# Environment (defaults in brackets):
#   STORAGE [local-lvm]  disks;  BRIDGE [vmbr0]  network (needs DHCP)
#   MEMORY [1536]  MiB per VM;  VMID_BASE [9900]  templates 9900+, VMs 9950+
#   KVM [1]  0 emulates the CPU, for a Proxmox VE that itself runs in a VM
#            without dependable nested virtualisation (slow, but it works)
#   IMAGES [/var/lib/vz/test-images]  downloaded cloud images, kept
#   GROW_DISK [4G]  added to each VM's disk (the image's own is nearly full)
# =============================================================================
set -euo pipefail

STORAGE=${STORAGE:-local-lvm}
BRIDGE=${BRIDGE:-vmbr0}
MEMORY=${MEMORY:-1536}
VMID_BASE=${VMID_BASE:-9900}
KVM=${KVM:-1}
IMAGES=${IMAGES:-/var/lib/vz/test-images}
GROW_DISK=${GROW_DISK:-4G}
SNIPPET=test-vm-agent.yml

# name | offset | image URL | checksum file URL | checksum command
DISTROS="
debian13|0|https://cloud.debian.org/images/cloud/trixie/latest/debian-13-genericcloud-amd64.qcow2|https://cloud.debian.org/images/cloud/trixie/latest/SHA512SUMS|sha512sum
ubuntu2604|1|https://cloud-images.ubuntu.com/releases/26.04/release/ubuntu-26.04-server-cloudimg-amd64.img|https://cloud-images.ubuntu.com/releases/26.04/release/SHA256SUMS|sha256sum
rocky10|2|https://dl.rockylinux.org/pub/rocky/10/images/x86_64/Rocky-10-GenericCloud-Base.latest.x86_64.qcow2|https://dl.rockylinux.org/pub/rocky/10/images/x86_64/CHECKSUM|sha256sum
leap16|3|https://download.opensuse.org/distribution/leap/16.0/appliances/Leap-16.0-Minimal-VM.x86_64-Cloud.qcow2|https://download.opensuse.org/distribution/leap/16.0/appliances/Leap-16.0-Minimal-VM.x86_64-Cloud.qcow2.sha256|sha256sum
"

die() { echo "proxmox-test-vms: $*" >&2; exit 1; }
row() { printf '%s\n' "$DISTROS" | awk -F'|' -v d="$1" '$1 == d' | grep . || die "unknown distribution '$1' (list: $(printf '%s\n' "$DISTROS" | cut -d'|' -f1 | xargs))"; }

# The image, downloaded once and checked against the publisher's checksum
# file (fetched over HTTPS, from the same place: "latest" images change).
image_of() {
  local url=$2 sums=$3 algo=$4 file want
  file=$IMAGES/${url##*/}
  mkdir -p "$IMAGES"
  # The checksum line for this file, in either the GNU or the BSD format.
  want=$(curl -fsSL "$sums" | grep -F "${url##*/}" | grep -o -E '[0-9a-f]{64,128}' | head -n 1)
  [ -n "$want" ] || die "no checksum for ${url##*/} in $sums"
  if [ ! -f "$file" ] || ! echo "$want  $file" | $algo -c --status -; then
    echo "Downloading ${url##*/}" >&2
    curl -fsSLo "$file.part" "$url"
    echo "$want  $file.part" | $algo -c --status - || die "checksum mismatch for ${url##*/}"
    mv "$file.part" "$file"
  fi
  printf '%s\n' "$file"
}

# Installs the QEMU guest agent at first boot, so Proxmox learns the
# address, and the SSH server, which openSUSE's minimal image does not run.
snippet() {
  local dir=/var/lib/vz/snippets
  pvesm status --content snippets 2> /dev/null | awk 'NR > 1 {print $1}' | grep -qx local ||
    die "storage 'local' does not hold snippets: Datacenter -> Storage -> local -> Content: add Snippets"
  mkdir -p "$dir"
  cat > "$dir/$SNIPPET" <<'EOF'
#cloud-config
package_update: true
packages: [qemu-guest-agent, openssh-server]
runcmd:
  - [systemctl, enable, --now, qemu-guest-agent]
  - [sh, -c, "systemctl enable --now sshd 2>/dev/null || systemctl enable --now ssh"]
EOF
}

template_of() {
  local name=$1 offset=$2 key=$3 image id
  id=$((VMID_BASE + offset))
  if ! qm status "$id" > /dev/null 2>&1; then
    image=$(image_of "${@:4}")
    snippet
    # cpu max: RHEL 10 needs x86-64-v3, which the default CPU model lacks.
    qm create "$id" --name "test-$name" --memory "$MEMORY" --cores 2 --cpu max --kvm "$KVM" \
      --net0 "virtio,bridge=$BRIDGE" --scsihw virtio-scsi-pci --agent enabled=1 \
      --serial0 socket --vga serial0 --ostype l26 > /dev/null
    qm set "$id" --scsi0 "$STORAGE:0,import-from=$image" > /dev/null
    qm set "$id" --ide2 "$STORAGE:cloudinit" --boot order=scsi0 --ipconfig0 ip=dhcp \
      --ciuser labtest --sshkeys "$key" --cicustom "vendor=local:snippets/$SNIPPET" > /dev/null
    qm template "$id" > /dev/null
  fi
  printf '%s\n' "$id"
}

address_of() {
  qm guest cmd "$1" network-get-interfaces 2> /dev/null | python3 -c '
import json, sys
for i in json.load(sys.stdin):
    if i.get("name") == "lo":
        continue
    for a in i.get("ip-addresses", []):
        if a.get("ip-address-type") == "ipv4" and not a["ip-address"].startswith("169.254."):
            print(a["ip-address"]); sys.exit(0)
' 2> /dev/null || true
}

case "${1:-}" in
  list)
    printf '%s\n' "$DISTROS" | cut -d'|' -f1 | grep .
    ;;
  up)
    name=${2:?usage: up <distribution> <ssh public key file>}; key=${3:?usage: up <distribution> <ssh public key file>}
    [ -r "$key" ] || die "cannot read $key"
    IFS='|' read -r _ offset url sums algo <<< "$(row "$name")"
    tpl=$(template_of "$name" "$offset" "$key" "$name" "$url" "$sums" "$algo")
    vm=$((VMID_BASE + 50 + offset))
    if ! qm status "$vm" > /dev/null 2>&1; then
      qm clone "$tpl" "$vm" --name "test-$name-vm" --full 0 > /dev/null
      # Cloud images leave almost no free space (openSUSE's root is under
      # 1 GiB), and auditd stops writing records on a nearly full disk.
      # cloud-init grows the root partition into the new space at boot.
      qm disk resize "$vm" scsi0 "+$GROW_DISK" > /dev/null
    fi
    qm start "$vm" > /dev/null 2>&1 || true
    for _ in $(seq 1 120); do
      ip=$(address_of "$vm")
      [ -n "$ip" ] && break
      sleep 10
    done
    [ -n "${ip:-}" ] || die "test-$name-vm reported no address within 20 minutes"
    # The agent can answer before sshd does, and both before cloud-init has
    # finished its first boot (still installing packages: a test's own
    # package install would find the package manager locked).
    for _ in $(seq 1 60); do
      timeout 3 bash -c "exec 3<>/dev/tcp/$ip/22" 2> /dev/null && break
      sleep 10
    done
    qm guest exec "$vm" --timeout 1200 -- cloud-init status --wait > /dev/null 2>&1 || true
    printf '%s ansible_host=%s ansible_user=labtest\n' "$name" "$ip"
    ;;
  down)
    name=${2:?usage: down <distribution>}
    IFS='|' read -r _ offset _ <<< "$(row "$name")"
    vm=$((VMID_BASE + 50 + offset))
    if qm status "$vm" > /dev/null 2>&1; then
      qm stop "$vm" --timeout 30 > /dev/null 2>&1 || true
      qm destroy "$vm" --purge > /dev/null
    fi
    echo "test-$name-vm deleted"
    ;;
  *)
    sed -n '/^# Run as root/,/^# Distributions/p' "$0" | sed 's/^# \{0,1\}//'
    exit 2
    ;;
esac
