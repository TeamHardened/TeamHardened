#!/usr/bin/env bash
# =============================================================================
# bootstrap-user.sh — create the packer-build user before Ansible runs
#
# Run as root by Packer's shell provisioner before the ansible provisioner.
#
# WHY THIS USER MUST EXIST:
#   The ssh role deploys a hardened sshd_config that sets:
#     AllowGroups {{ admin_group }}   (e.g. AllowGroups admins)
#   This directive restricts SSH login to members of the admin group only.
#   If the packer-build user does not exist in the admin group before the
#   ssh role runs, sshd will reload with AllowGroups set, and Packer's SSH
#   communicator (which connects as packer-build) will be locked out
#   mid-build — causing the build to hang and then fail with a timeout.
#
#   Adding packer-build to the admin group ensures it survives the sshd reload.
#
# WHY THIS IS DELETED LATER:
#   sysprep.sh removes this user (and its sudoers entry) before the snapshot
#   is taken. The resulting golden image contains no Packer-specific accounts.
#
# ENVIRONMENT VARIABLES (injected by Packer):
#   BUILD_PUBLIC_KEY  — the ephemeral SSH public key Packer generated for this
#                       build session. Written to packer-build's authorized_keys
#                       so Packer can authenticate as this user.
#   ADMIN_GROUP       — the group name used in AllowGroups (default: admins).
#                       Must match the deployment's admin_group (default: admins).
# =============================================================================
set -euo pipefail

ADMIN_GROUP="${ADMIN_GROUP:-admins}"
BUILD_USER="packer-build"

echo "==> Creating admin group '${ADMIN_GROUP}' (if it does not exist)"
# Create the admin group. The || true prevents the script from failing if the
# group already exists — groupadd exits non-zero when the group is present.
groupadd "${ADMIN_GROUP}" || true

echo "==> Creating build user '${BUILD_USER}'"
# Create the packer-build user with a home directory and bash shell.
# useradd exits non-zero if the user already exists, so || true makes this
# safe to run on images where the user might have been pre-created.
useradd -m -s /bin/bash "${BUILD_USER}" || true

echo "==> Adding '${BUILD_USER}' to required groups"
# Add the user to the admin group (satisfies AllowGroups in sshd_config),
# sudo (Debian/Ubuntu privilege escalation), and wheel (RHEL/SUSE privilege
# escalation). Groups that do not exist on the target OS are silently ignored
# by usermod — the || true below handles the case where both sudo AND wheel
# are absent (unlikely, but defensive).
usermod -aG "${ADMIN_GROUP}" "${BUILD_USER}" || true
usermod -aG sudo "${BUILD_USER}" || true     # Debian/Ubuntu
usermod -aG wheel "${BUILD_USER}" || true    # RHEL/SUSE

echo "==> Setting up SSH authorized_keys for '${BUILD_USER}'"
# Create the .ssh directory with strict permissions.
# mode 700: only the owner can read/write/execute — required by sshd's
# StrictModes check. If this directory is group- or world-writable, sshd
# will refuse to read authorized_keys.
install -d -m 700 -o "${BUILD_USER}" -g "${BUILD_USER}" "/home/${BUILD_USER}/.ssh"

# Write Packer's ephemeral public key to authorized_keys.
# mode 600: only the owner can read/write — also required by StrictModes.
# The BUILD_PUBLIC_KEY variable is injected by Packer via environment_vars
# using the ${build.SSHPublicKey} Packer build variable.
echo "${BUILD_PUBLIC_KEY}" > "/home/${BUILD_USER}/.ssh/authorized_keys"
chmod 600 "/home/${BUILD_USER}/.ssh/authorized_keys"
chown "${BUILD_USER}:${BUILD_USER}" "/home/${BUILD_USER}/.ssh/authorized_keys"

echo "==> Writing passwordless sudo entry for '${BUILD_USER}'"
# Grant unconditional sudo to the build user so Ansible's become: true tasks
# can escalate without a password prompt (there is no TTY during Packer builds,
# so interactive sudo would hang indefinitely).
# mode 440: sudoers files must be read-only and not world-writable, or sudo
# will refuse to read them (security check by sudo itself).
echo "${BUILD_USER} ALL=(ALL) NOPASSWD:ALL" > "/etc/sudoers.d/${BUILD_USER}"
chmod 440 "/etc/sudoers.d/${BUILD_USER}"

echo "==> bootstrap-user.sh complete — '${BUILD_USER}' is ready for Ansible"
