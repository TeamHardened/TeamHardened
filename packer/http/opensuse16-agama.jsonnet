// =============================================================================
// opensuse16-agama.jsonnet — openSUSE Leap 16 unattended install (Agama)
//
// Leap 16 installs with Agama, which replaced YaST's installer (and with it
// AutoYaST's XML). Packer serves this file during ISO-based builds; the
// installer fetches it through the boot command's
//   inst.auto=http://{{ .HTTPIP }}:{{ .HTTPPort }}/opensuse16-agama.jsonnet
// and installs without asking, then reboots into the new system.
//
// Jsonnet rather than plain JSON only so this file can carry comments: Agama
// evaluates it to the JSON profile its schema describes.
//
// SECURITY NOTE: root's password below is build-time only. sysprep.sh
// removes it (and the root login allowed for the build) before the image
// is exported. The golden image holds no known password.
//
// REFERENCE: https://documentation.suse.com/sles/16.1/html/SLES-x86-64-agama-automated-installation/
// =============================================================================
{
  // The installer offers one product; "standard" is the ordinary read-write
  // system ("immutable" installs with transactional, atomic updates, which
  // the playbook's package tasks do not use).
  product: { id: 'openSUSE_Leap', mode: 'standard' },

  // A build-time name: the playbook sets the deployment's server_hostname.
  hostname: { static: 'golden-image' },

  // UTC: servers in different zones log in one time base, and no daylight
  // saving jump leaves a gap or an overlap in the logs.
  l10n: { locale: 'en_US.UTF-8', keymap: 'us', timezone: 'UTC' },

  // TEMPORARY BUILD-TIME PASSWORD, never reused: Packer logs in with it.
  root: { password: 'packer' },

  // Packages beyond the product's own (its "enhanced_base" pattern, and the
  // SELinux pattern, which it selects by default and the playbook expects).
  // openssh-server: Packer and Ansible connect over SSH. python3: Ansible's
  // modules run in it.
  software: { packages: ['openssh-server', 'sudo', 'python3', 'curl'] },

  // >>> storage layout: the -cis file differs only between these lines (ci/check-installer-pairs.py)
  // §doc packer.opensuse-partitions — Root of a fixed size, the rest left free
  // The only disk (the first, by name), emptied; the partitions the
  // firmware needs (boot.configure); a btrfs root of 20 GiB with snapshots,
  // as the product's own layout has; 2 GiB of swap; and the rest of the disk
  // left unpartitioned. The base role turns that space into an LVM volume
  // group on each server's first run, for the separate volumes for the
  // audit history and the container storage (storage_layout: volumes,
  // roles/base/tasks/storage.yml). A root that filled the disk could not
  // give the space back while mounted. "*" deletes whatever partitions
  // exist and, unlike an empty search, does not stop on an empty disk.
  storage: {
    drives: [
      {
        partitions: [
          { search: '*', delete: true },
          { filesystem: { path: '/', type: { btrfs: { snapshots: true } } }, size: '20 GiB' },
          { filesystem: { path: 'swap', type: 'swap' }, size: '2 GiB' },
        ],
      },
    ],
    boot: { configure: true },
  },
  // <<< storage layout

  scripts: {
    post: [
      {
        // Runs in the installed system. Leap 16's sshd refuses root's
        // password (PermitRootLogin prohibit-password); this lets Packer log
        // in with it. sysprep.sh deletes the file, and the ssh role's
        // hardened sshd_config reads no drop-ins anyway.
        name: 'build-ssh-login',
        chroot: true,
        content: |||
          #!/bin/bash
          set -eu
          cat > /etc/ssh/sshd_config.d/01-packer-build.conf <<'EOF'
          PermitRootLogin yes
          PasswordAuthentication yes
          EOF
          systemctl enable sshd.service
        |||,
      },
      {
        // Runs in the installer, with the new system mounted at /mnt.
        // Hyper-V learns a VM's address only from the KVP daemon in the
        // "hyper-v" package; without it Packer never finds the VM. The
        // offline ISO does not carry that package, so it comes from Leap's
        // online repository (signed with the key the installed system
        // already trusts), and only when the machine is a Hyper-V VM.
        name: 'hyperv-daemons',
        chroot: false,
        content: |||
          #!/bin/bash
          set -eu
          if grep -qi '^Microsoft' /sys/class/dmi/id/sys_vendor 2>/dev/null; then
            . /mnt/etc/os-release
            zypper --root /mnt --non-interactive \
              --plus-repo "https://download.opensuse.org/distribution/leap/${VERSION_ID}/repo/oss/$(uname -m)" \
              install hyper-v
          fi
        |||,
      },
    ],
  },
}
