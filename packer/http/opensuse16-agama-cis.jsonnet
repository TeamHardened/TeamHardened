// =============================================================================
// opensuse16-agama-cis.jsonnet — openSUSE Leap 16 unattended install (Agama)
//
// Leap 16 installs with Agama, which replaced YaST's installer (and with it
// AutoYaST's XML). Packer serves this file during ISO-based builds; the
// installer fetches it through the boot command's
//   inst.auto=http://{{ .HTTPIP }}:{{ .HTTPPort }}/opensuse16-agama-cis.jsonnet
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
  // §doc packer.opensuse-cis-partitions — The CIS layout: a volume for each area
  // storage_layout: cis. The only disk (the first, by name), emptied; the
  // partitions the firmware needs (boot.configure); one LVM physical volume
  // over the rest of the disk ("min" without "max": it grows to fill it);
  // and in its group "system" a volume of a fixed size for each area the
  // CIS benchmark separates, so one that fills fills only itself. Root keeps
  // btrfs with snapshots, as the product's own layout has; the others are
  // ext4, which can still shrink unmounted if a size was badly chosen. The
  // base role checks them on every run, grows each to its setting
  // (storage_cis_sizes, storage_audit_size) and gives each CIS's mount
  // options (roles/base/tasks/storage_cis.yml); the rest of the group stays
  // free for the container storage's volume and the reserve. The volumes'
  // names are the ones the role looks for. "*" deletes whatever partitions
  // exist and, unlike an empty search, does not stop on an empty disk.
  storage: {
    drives: [
      {
        partitions: [
          { search: '*', delete: true },
          { alias: 'pv', id: 'lvm', size: { min: '1 GiB' } },
        ],
      },
    ],
    volumeGroups: [
      {
        name: 'system',
        physicalVolumes: ['pv'],
        logicalVolumes: [
          { name: 'root', size: '10 GiB', filesystem: { path: '/', type: { btrfs: { snapshots: true } } } },
          { name: 'var', size: '10 GiB', filesystem: { path: '/var', type: 'ext4' } },
          { name: 'var_tmp', size: '2 GiB', filesystem: { path: '/var/tmp', type: 'ext4' } },
          { name: 'var_log', size: '4 GiB', filesystem: { path: '/var/log', type: 'ext4' } },
          { name: 'audit', size: '5 GiB', filesystem: { path: '/var/log/audit', type: 'ext4' } },
          { name: 'home', size: '2 GiB', filesystem: { path: '/home', type: 'ext4' } },
          { name: 'swap', size: '2 GiB', filesystem: { path: 'swap', type: 'swap' } },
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
