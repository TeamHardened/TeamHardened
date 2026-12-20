#!/bin/bash
# =============================================================================
# th-vm.sh — create a Proxmox VE VM for a TeamHardened server, or check (and
# fix) an existing one
#
# For servers installed by hand from a distribution's ISO, without Packer.
# Run it as root on a Proxmox VE node (8 or later). With no VM of that name it
# creates one with the settings below, the ISO attached, and stops: start it,
# install the distribution, shut it down from inside, then run this again
# with --installed. On an existing VM it checks each setting and reports it:
#
#   OK         as it should be
#   FIXED      it was not; this run changed it
#   PENDING    changed, but it takes effect only once the VM is stopped and
#              started (a reboot from inside is not enough)
#   NEEDS FIX  it is not; --check-only left it
#   STOP VM    it is not, and changing it needs the VM stopped
#   MANUAL     it is not, and this script cannot change it: the message says how
#   FAILED     the change was refused
#
# The settings, and why (docs/servers-by-hand.md explains them):
#   - UEFI (OVMF) with Secure Boot and the pre-enrolled Microsoft keys, which
#     sign the Linux boot loaders (shim): the firmware refuses a boot loader
#     or kernel nobody signed.
#   - Static memory (ballooning off). The playbook sizes its services by the
#     memory the guest sees; a balloon changes it underneath. Installers need
#     more memory than the system they install (REQUIREMENTS.md, "To
#     install"): --install-memory until --installed, --memory afterwards.
#   - CPU type x86-64-v3 (or host): Rocky Linux and AlmaLinux 10 refuse older
#     CPUs, and the default x86-64-v2-AES is one.
#   - The QEMU guest agent on: launch.yml and Proxmox learn the VM's address
#     from it, and backups freeze its file systems through it.
#   - The VM's Proxmox firewall on, with its guards: a VM taken over cannot
#     send as another machine (MAC filter), announce itself as the router
#     (router advertisements dropped) or answer DHCP requests (DHCP server
#     replies dropped). Traffic is otherwise allowed both ways: the host's
#     own firewall (UFW, set up by the playbook) does the filtering. These
#     guards act only while the datacenter firewall is on.
#   - No USB tablet: a server has no use for the pointer device, one less
#     emulated device to attack.
#   - No snapshots with the VM's memory, which holds its keys and passwords.
#   - Once --installed: the ISO ejected and the disk alone in the boot
#     order, so the installer cannot start again. Only while the VM is
#     stopped: ejecting while the installer runs leaves it unable to restart.
#
# Pass the same options every time (a small wrapper per deployment keeps
# them): --memory, --cores and --vlan are only checked when given.
#
# Not yet tried on a real Proxmox VE node: report what goes wrong.
# =============================================================================
set -euo pipefail

usage() {
  cat <<'EOF'
Usage: th-vm.sh --name NAME [options]

  --name NAME            the VM's name: the host's name in hosts.yml
  --vmid ID              the VM ID for a new VM (default: the next free one)
  --iso STORAGE:iso/FILE the installer ISO, as Proxmox names it (needed to create)
  --storage STORAGE      where the new VM's disks go (default: local-lvm)
  --bridge BRIDGE        the network bridge (default: vmbr0)
  --vlan TAG             the VLAN tag (default: none, unchecked)
  --memory GB            memory once installed (default 4)
  --install-memory GB    memory while installing (default 4, at least 2)
  --cores N              CPU cores (default 2)
  --disk GB              the system disk's size (default 40)
  --data-disk GB         a second disk for the playbook's volumes (storage_disk)
  --installed            the distribution is installed: eject the ISO, boot
                         the disk only, lower the memory
  --check-only           report only; change nothing
  --start                start the VM afterwards, if stopped
EOF
}

NAME="" VMID="" ISO="" STORAGE=local-lvm BRIDGE=vmbr0 VLAN="" MEMORY_GB=4
INSTALL_MEMORY_GB=4 CORES=2 DISK_GB=40 DATA_DISK_GB=0 INSTALLED=0 CHECK_ONLY=0
START=0 GIVEN_MEMORY=0 GIVEN_CORES=0
while [ $# -gt 0 ]; do
  case "$1" in
    --name) NAME="$2"; shift ;;
    --vmid) VMID="$2"; shift ;;
    --iso) ISO="$2"; shift ;;
    --storage) STORAGE="$2"; shift ;;
    --bridge) BRIDGE="$2"; shift ;;
    --vlan) VLAN="$2"; shift ;;
    --memory) MEMORY_GB="$2"; GIVEN_MEMORY=1; shift ;;
    --install-memory) INSTALL_MEMORY_GB="$2"; shift ;;
    --cores) CORES="$2"; GIVEN_CORES=1; shift ;;
    --disk) DISK_GB="$2"; shift ;;
    --data-disk) DATA_DISK_GB="$2"; shift ;;
    --installed) INSTALLED=1 ;;
    --check-only) CHECK_ONLY=1 ;;
    --start) START=1 ;;
    -h | --help) usage; exit 0 ;;
    *) echo "Unknown option: $1" >&2; usage >&2; exit 2 ;;
  esac
  shift
done
[ -n "$NAME" ] || { usage >&2; exit 2; }
for n in "$MEMORY_GB" "$INSTALL_MEMORY_GB" "$CORES" "$DISK_GB" "$DATA_DISK_GB"; do
  [[ "$n" =~ ^[0-9]+$ ]] || { echo "Sizes and counts are whole numbers: '$n'" >&2; exit 2; }
done
[ "$INSTALL_MEMORY_GB" -ge 2 ] || { echo "--install-memory must be at least 2 (REQUIREMENTS.md, \"To install\")" >&2; exit 2; }
command -v qm >/dev/null || { echo "Run this on a Proxmox VE node (qm not found)" >&2; exit 2; }

NODE="$(hostname)"
FAILED=0 PENDING_FIX=0
result() {
  printf '%-10s %s\n' "$1" "$2"
  case "$1" in
    FAILED) FAILED=1 ;;
    "NEEDS FIX" | "STOP VM") PENDING_FIX=1 ;;
  esac
}

# The VM's ID from its name; two VMs of one name stop the script.
find_vmid() {
  local ids
  ids="$(qm list | awk -v n="$NAME" 'NR > 1 && $2 == n { print $1 }')"
  if [ "$(printf '%s' "$ids" | grep -c .)" -gt 1 ]; then
    echo "More than one VM is named '$NAME' (IDs $(echo $ids)); rename all but one." >&2
    exit 2
  fi
  printf '%s' "$ids"
}

config() { qm config "$ID"; }
value() { config | sed -n "s/^$1: //p"; }
running() { [ "$(qm status "$ID" | awk '{print $2}')" = running ]; }

# One setting: TEST (a command) says whether it is right, FIX changes it.
# With needs_off, the change waits for the VM to be stopped; with pending,
# Proxmox keeps the change until the VM is next started.
check() {
  local what="$1" test="$2" fix="$3" wrong="$4" mode="${5:-}"
  if eval "$test"; then result OK "$what"; return; fi
  if [ "$mode" = manual ]; then result MANUAL "$what - $wrong"; return; fi
  if [ "$CHECK_ONLY" = 1 ]; then result "NEEDS FIX" "$what - $wrong"; return; fi
  if [ "$mode" = needs_off ] && running; then
    result "STOP VM" "$what - $wrong; changing it needs the VM stopped"
    return
  fi
  if ! eval "$fix" >/dev/null 2>"$ERR"; then
    result FAILED "$what - $(tr '\n' ' ' <"$ERR")"
    return
  fi
  if [ "$mode" = pending ] && running; then
    result PENDING "$what (once the VM is stopped and started)"
  elif eval "$test"; then
    result FIXED "$what"
  else
    result FAILED "$what - still $wrong after the change"
  fi
}
ERR="$(mktemp)"
trap 'rm -f "$ERR"' EXIT

ID="$(find_vmid)"

# --- Create the VM, when there is none ---------------------------------------
if [ -z "$ID" ]; then
  if [ "$CHECK_ONLY" = 1 ]; then result "NEEDS FIX" "There is no VM named '$NAME'."; exit 1; fi
  [ -n "$ISO" ] || { echo "To create '$NAME', give --iso STORAGE:iso/FILE (pvesm list <storage> lists them)." >&2; exit 2; }
  pvesm path "$ISO" >/dev/null 2>&1 || { echo "Proxmox does not know the ISO '$ISO'." >&2; exit 2; }
  ID="${VMID:-$(pvesh get /cluster/nextid)}"
  net="virtio,bridge=${BRIDGE},firewall=1${VLAN:+,tag=$VLAN}"
  echo "Creating VM $ID '$NAME'"
  # The disk first: empty, it boots nothing, and the firmware goes on to the
  # ISO; once installed it boots the system, and the ISO only has to go.
  qm create "$ID" --name "$NAME" --ostype l26 --machine q35 \
    --bios ovmf --efidisk0 "${STORAGE}:1,efitype=4m,pre-enrolled-keys=1" \
    --cpu x86-64-v3 --cores "$CORES" \
    --memory "$((INSTALL_MEMORY_GB > MEMORY_GB ? INSTALL_MEMORY_GB * 1024 : MEMORY_GB * 1024))" --balloon 0 \
    --scsihw virtio-scsi-single --scsi0 "${STORAGE}:${DISK_GB},discard=on,iothread=1" \
    --ide2 "${ISO},media=cdrom" --boot "order=scsi0;ide2" \
    --net0 "$net" --agent enabled=1 --tablet 0 \
    --rng0 source=/dev/urandom
  if [ "$DATA_DISK_GB" -gt 0 ]; then
    qm set "$ID" --scsi1 "${STORAGE}:${DATA_DISK_GB},discard=on,iothread=1" >/dev/null
  fi
  result FIXED "Created VM $ID '$NAME' (UEFI with Secure Boot keys, ${DISK_GB} GB disk, ISO attached)"
fi
echo "VM $ID '$NAME' on node $NODE"

# --- Firmware ----------------------------------------------------------------
check "UEFI firmware (OVMF)" '[ "$(value bios)" = ovmf ]' false \
  "it boots with SeaBIOS, which has no Secure Boot. Changing the firmware of an installed system stops it booting: create a new VM and reinstall" manual
check "Secure Boot keys enrolled" 'value efidisk0 | grep -q "pre-enrolled-keys=1"' false \
  "the EFI disk has no Microsoft keys, so Secure Boot is off. With the VM stopped: remove the EFI disk and add one with 'Pre-Enroll keys' (Hardware, Add, EFI Disk); the distribution's boot entry must then be added again (or boot it once from the ISO's rescue mode)" manual

# --- Memory and processors -------------------------------------------------------
check "Static memory (ballooning off)" '[ "$(value balloon)" = 0 ]' \
  'qm set "$ID" --balloon 0' "the balloon may shrink the memory the guest sees" pending
if [ "$INSTALLED" = 1 ]; then want_gb="$MEMORY_GB"; phase=installed
else want_gb=$((INSTALL_MEMORY_GB > MEMORY_GB ? INSTALL_MEMORY_GB : MEMORY_GB)); phase="while installing"; fi
if [ "$GIVEN_MEMORY" = 1 ] || [ "$INSTALLED" = 0 ]; then
  check "Memory ${want_gb} GB (${phase})" '[ "$(value memory)" = "$((want_gb * 1024))" ]' \
    'qm set "$ID" --memory "$((want_gb * 1024))"' "it has $(value memory) MB" pending
fi
if [ "$GIVEN_CORES" = 1 ]; then
  check "$CORES CPU cores" '[ "$(value cores)" = "$CORES" ]' 'qm set "$ID" --cores "$CORES"' \
    "it has $(value cores)" pending
fi
check "CPU type x86-64-v3 or newer" \
  'case "$(value cpu | cut -d, -f1)" in host | x86-64-v3 | x86-64-v4 | *-v3 | *-v4) true ;; *) false ;; esac' \
  'qm set "$ID" --cpu x86-64-v3' \
  "it is '$(value cpu | cut -d, -f1)'; Rocky Linux and AlmaLinux 10 refuse CPUs older than x86-64-v3 (on a host whose CPU lacks it, keep yours)" pending

# --- Devices -------------------------------------------------------------------
check "QEMU guest agent on" 'value agent | grep -qE "(^|enabled=)1"' 'qm set "$ID" --agent enabled=1' \
  "it is off; also install qemu-guest-agent in the guest" pending
check "No USB tablet" '[ "$(value tablet)" = 0 ]' 'qm set "$ID" --tablet 0' "an emulated pointer device is attached" pending

# --- Network and the VM's firewall -----------------------------------------------
for nic in $(config | sed -n 's/^\(net[0-9]*\): .*/\1/p'); do
  check "$nic Proxmox firewall flag" 'value "$nic" | grep -q "firewall=1"' \
    'qm set "$ID" --"$nic" "$(value "$nic" | sed "s/,firewall=0//"),firewall=1"' \
    "the VM's firewall does not see this adapter's traffic" pending
  if [ -n "$VLAN" ]; then
    check "$nic VLAN $VLAN" 'value "$nic" | grep -qE "(^|,)tag=${VLAN}(,|$)"' \
      'qm set "$ID" --"$nic" "$(value "$nic" | sed -E "s/,tag=[0-9]+//"),tag=${VLAN}"' \
      "it is on another VLAN or none" pending
  fi
done
fw="/nodes/${NODE}/qemu/${ID}/firewall"
fwopt() { pvesh get "$fw/options" --output-format json | python3 -c "import json,sys; print(json.load(sys.stdin).get('$1', '$2'))"; }
check "VM firewall on, traffic allowed both ways" \
  '[ "$(fwopt enable 0)" = 1 ] && [ "$(fwopt policy_in DROP)" = ACCEPT ] && [ "$(fwopt policy_out ACCEPT)" = ACCEPT ]' \
  'pvesh set "$fw/options" --enable 1 --policy_in ACCEPT --policy_out ACCEPT' \
  "the guards below need it on; the guest's own firewall does the filtering"
check "VM firewall: MAC filter on" '[ "$(fwopt macfilter 1)" = 1 ]' 'pvesh set "$fw/options" --macfilter 1' \
  "the VM may send as another machine"
check "VM firewall: router advertisements dropped" '[ "$(fwopt radv 0)" = 0 ]' 'pvesh set "$fw/options" --radv 0' \
  "the VM may announce itself as the network's router"
dhcp_rule='pvesh get "$fw/rules" --output-format json | python3 -c "import json,sys; sys.exit(0 if any(r.get(\"type\")==\"out\" and r.get(\"action\")==\"DROP\" and str(r.get(\"sport\"))==\"67\" and r.get(\"enable\",1)==1 for r in json.load(sys.stdin)) else 1)"'
check "VM firewall: DHCP server replies dropped" "$dhcp_rule" \
  'pvesh create "$fw/rules" --type out --action DROP --proto udp --sport 67 --enable 1 --comment "TeamHardened: the VM answers no DHCP requests"' \
  "the VM could answer other machines as a DHCP server"
dc_on="$(pvesh get /cluster/firewall/options --output-format json | python3 -c "import json,sys; print(json.load(sys.stdin).get('enable', 0))")"
check "Datacenter firewall on" '[ "$dc_on" = 1 ]' false \
  "the VM firewall's guards do nothing while it is off. Before turning it on (Datacenter, Firewall, Options), allow the nodes' web interface (8006) and SSH from your admin network: its input policy is DROP" manual

# --- Snapshots with memory ---------------------------------------------------------
mem_snaps="$(sed -n '/^\[/,$p' "/etc/pve/qemu-server/${ID}.conf" 2>/dev/null | grep -c '^vmstate:' || true)"
check "No snapshots holding the VM's memory" '[ "${mem_snaps:-0}" = 0 ]' false \
  "${mem_snaps} hold it, with the keys and passwords in it: delete them once not needed (qm delsnapshot)" manual

# --- After the install: the ISO out, the disk alone ----------------------------------
for cd in $(config | sed -n 's/^\(ide[0-9]*\|sata[0-9]*\|scsi[0-9]*\): \(.*media=cdrom.*\)/\1/p'); do
  if [ "$INSTALLED" = 1 ]; then
    check "$cd ejected" 'value "$cd" | grep -q "^none,"' 'qm set "$ID" --"$cd" none,media=cdrom' \
      "an ISO is still attached" needs_off
  else
    result OK "$cd: the installer ISO stays until --installed"
  fi
done
if [ "$INSTALLED" = 1 ]; then
  # The system disk: the first device in the boot order that is no CD drive
  # (scsi0 in a VM this script created).
  sysdisk=scsi0
  for dev in $(value boot | sed -n 's/^order=//p' | tr ';' ' '); do
    if ! value "$dev" | grep -q 'media=cdrom'; then sysdisk="$dev"; break; fi
  done
  check "The system disk ($sysdisk) alone in the boot order" '[ "$(value boot)" = "order=$sysdisk" ]' \
    'qm set "$ID" --boot "order=$sysdisk"' "the order is '$(value boot)'" needs_off
fi

# --- Start --------------------------------------------------------------------------
if [ "$START" = 1 ] && [ "$CHECK_ONLY" = 0 ] && ! running; then
  qm start "$ID" && result FIXED "Started"
fi

echo
if [ "$INSTALLED" = 0 ]; then
  echo "Next: start the VM, install the distribution (leave the disk space the playbook needs, docs/servers-by-hand.md), shut it down from inside, then run this again with --installed."
fi
if config | grep -q '^scsi1:'; then
  echo "A second disk: set storage_disk for this host to it (usually /dev/sdb; check with lsblk)."
fi
[ "$FAILED" = 0 ] || exit 2
[ "$PENDING_FIX" = 0 ] || exit 1
exit 0
