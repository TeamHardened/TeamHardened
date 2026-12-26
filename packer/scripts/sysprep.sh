#!/usr/bin/env bash
# =============================================================================
# sysprep.sh — clean the image before snapshot
#
# Run as root by Packer's shell provisioner AFTER the ansible provisioner
# completes. Removes all build artifacts and machine-specific state so that
# every node booted from the resulting image starts with a clean slate.
#
# This script must be run with: execute_command = "sudo bash '{{ .Path }}'"
# =============================================================================
set -euo pipefail

echo "==> [1/9] Removing packer-build user"
# Delete the packer-build user and its home directory. This user was created
# by bootstrap-user.sh solely to give Packer SSH access during the build.
# Leaving it in the image would be a security liability: it has a known name,
# known sudoers entry, and (during the build) a known public key.
userdel -r packer-build || true

echo "==> [1/9] Removing packer-build sudoers entry"
# Remove the passwordless-sudo grant written by bootstrap-user.sh.
# Even if userdel succeeded, explicitly removing this file ensures no orphaned
# sudoers rule can be picked up if the username is re-created on a live node.
rm -f /etc/sudoers.d/packer-build

echo "==> [1/9] Removing root's build password"
# ISO builds log in as root with the installer's build-time password
# (packer/http/). The users role locked it, but a locked password is still
# there to unlock; '*' is no password at all. Root is reached only through
# an admin's sudo.
usermod -p '*' root
# And the drop-ins the installers wrote so Packer could log in with it
# (Rocky's kickstart, openSUSE's Agama profile). The ssh role's
# sshd_config reads no drop-ins, so they are inert; removed so nothing in
# the image says root may log in.
rm -f /etc/ssh/sshd_config.d/01-permitrootlogin.conf \
      /etc/ssh/sshd_config.d/01-packer-build.conf

echo "==> [2/9] Removing SSH host keys"
# Delete all SSH host keys. On first boot, cloud-init or the SSH service's
# sshd-keygen unit will regenerate them. Each server MUST have unique host keys
# — sharing keys across all nodes booted from the same image would allow any
# one of them to impersonate the others (man-in-the-middle via known host key).
rm -f /etc/ssh/ssh_host_*
# Something must make new ones at first boot, or sshd does not start and the
# node cannot be reached: cloud-init does on cloud images, sshd-keygen on
# RHEL, but a Debian or Ubuntu installed from an ISO has neither. This unit
# runs ssh-keygen -A before sshd whenever a host key is missing.
cat > /etc/systemd/system/ssh-host-keys.service <<'UNIT'
[Unit]
Description=Generate missing SSH host keys
Before=ssh.service sshd.service
ConditionPathExists=!/etc/ssh/ssh_host_ed25519_key

[Service]
Type=oneshot
ExecStart=/usr/bin/ssh-keygen -A

[Install]
WantedBy=multi-user.target
UNIT
systemctl enable ssh-host-keys.service

echo "==> [2/9] Resetting TOTP enrollment state"
# The ssh role opened an enrollment window for every admin during the build
# (none has a TOTP secret in the image). Kept in the image, those windows
# would date from the build and could have expired before a node is even
# launched, locking every admin out. Without state, totp-enroll-sync opens
# fresh windows a minute after each node first boots. No TOTP secret or
# sudo password may be baked in either: each node gets its own.
# Stopped first, or the timer would open the windows again before the
# snapshot; it stays enabled and starts on each node's first boot.
systemctl stop totp-enroll-sync.timer 2> /dev/null || true
rm -f /var/lib/totp-enroll/* /home/*/.totp/secret
: > /etc/security/totp-pending
printf '# Managed by totp-enroll-sync — do not edit.\n' > /etc/ssh/sshd_totp_pending.conf

echo "==> [3/9] Zeroing machine-id"
# The machine-id is a 128-bit identifier used by systemd, dbus, journald, and
# container runtimes to distinguish machines. Copying an image without clearing
# this causes all nodes to share the same machine-id, breaking:
#   - systemd's stable network interface naming (may cause eth0 → eth1 rename)
#   - journald's deduplication across boots
#   - dbus's per-machine session tracking
#   - DHCP client-id generation (nodes may fight over the same IP)
# truncate (not rm) leaves the file in place — systemd requires the file to
# exist; it regenerates the content on first boot when the file is empty.
truncate -s 0 /etc/machine-id

# The dbus copy of machine-id is a symlink on modern systems and a file on
# older ones. Remove it; dbus will recreate it from /etc/machine-id on first use.
rm -f /var/lib/dbus/machine-id

echo "==> [3/9] Removing other values each node must have for itself"
# The random seed a host saves for its next boot, so its random numbers never
# start from the same place twice: from one image, every node's would. The
# service is stopped first (which saves the seed) and stays stopped, or the
# shutdown before the snapshot would write it again.
systemctl stop systemd-random-seed.service 2> /dev/null || true
rm -f /var/lib/systemd/random-seed
# The key systemd encrypts service credentials with (systemd-creds), made on
# its first use. Shared, any node could read another's.
rm -f /var/lib/systemd/credential.secret
# The addresses the build VM was given: a node that asks for the same one
# again can take it from another node.
rm -f /var/lib/NetworkManager/*.lease /var/lib/NetworkManager/secret_key \
      /var/lib/dhcp/*.leases /var/lib/dhclient/*.lease* 2> /dev/null || true

echo "==> [4/9] Cleaning cloud-init state"
# cloud-init stores instance data in /var/lib/cloud/. Without cleaning this,
# cloud-init may detect that it has already run (instance already initialized)
# and skip critical first-boot tasks like SSH key injection, user creation,
# and hostname setting on new nodes booted from the image.
if command -v cloud-init &>/dev/null; then
  cloud-init clean --logs
fi

echo "==> [5/9] Truncating log files"
# Truncate (not delete) log files so logrotate and rsyslog find the expected
# paths. Large logs from the Ansible provisioning run waste image space and
# may contain sensitive information (package lists, configuration details,
# hostnames) that does not belong in a generic golden image.
find /var/log -type f -exec truncate -s 0 {} \;

echo "==> [6/9] Removing shell history"
# Shell history files contain every command run during the build — including
# any credentials that may have been typed interactively, the Packer build
# commands, and Ansible debug output. These must not appear in the image.
rm -f /root/.bash_history
rm -f /home/*/.bash_history 2>/dev/null || true

echo "==> [7/9] Cleaning package manager cache"
# Package caches waste image space and contain stale metadata that will be
# outdated the moment the image is booted. Each node's first provisioning run
# will refresh the cache anyway. We detect which package manager is present
# using command -v to support all four target distributions.
if command -v apt-get &>/dev/null; then
  # Debian / Ubuntu — removes downloaded .deb files from /var/cache/apt/archives
  apt-get clean -y
elif command -v dnf &>/dev/null; then
  # RHEL / Rocky Linux / AlmaLinux — removes cached packages and metadata
  dnf clean all
elif command -v zypper &>/dev/null; then
  # openSUSE Leap — removes all cached packages and repository metadata
  zypper clean --all
fi

echo "==> [8/9] Zeroing free space for better compression"
# Writing zeros to all free space and then removing the file causes the
# underlying block device's free blocks to contain zeros instead of old data.
# This allows the cloud provider's snapshot compression (and local image
# compression tools like qemu-img convert) to achieve much better compression
# ratios. The 2>/dev/null silences the "No space left on device" error which
# is the expected termination condition — we intentionally fill the disk.
# The || true prevents set -e from aborting the script on that expected error.
#
# On thin storage (Proxmox LVM-thin, vSphere thin disks) zeros would instead
# allocate every block: the template would take its disk's full size, and a
# full pool stops the VM mid-write. Where the disk accepts discard, fstrim
# hands the free blocks back (they then read as zeros), which is all the
# zeros were for; only a disk without discard is filled with zeros.
if fstrim -v / 2>/dev/null; then
  fstrim -av 2>/dev/null || true
else
  dd if=/dev/zero of=/EMPTY bs=1M 2>/dev/null || true
  rm -f /EMPTY
fi

# Sync to flush the write buffer before the snapshot is taken.
sync

echo "==> [9/9] sysprep.sh complete — image is ready for snapshot"
