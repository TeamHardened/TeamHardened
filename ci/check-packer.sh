#!/bin/sh
# =============================================================================
# check-packer.sh — every Packer build is formatted and valid, for every
# operating system family
#
# WHY THIS EXISTS:
#   A Packer template that does not validate fails only when someone builds
#   an image, usually months after the change that broke it. Packer reads
#   either one file or every .pkr.hcl in one directory, so each platform is a
#   directory (packer/builds/<platform>/) holding a copy of the shared
#   packer/variables/common.pkr.hcl, and is checked as Packer will read it.
#   Copies, not links: Git for Windows checks a link out as a text file
#   unless links are enabled. A copy someone forgot to refresh would build
#   that one platform with old shared settings, so the copies are checked.
#
# WHAT IT CHECKS:
#   0. Each platform's common.pkr.hcl is identical to
#      packer/variables/common.pkr.hcl, and each installer in packer/http/
#      differs from its -cis twin only in its storage block
#      (ci/check-installer-pairs.py).
#   1. packer fmt: every .pkr.hcl under packer/ is in Packer's canonical style
#      (recursive: the builds are in subdirectories).
#   2. For each platform: packer init (its plugins, ansible included), then
#      packer validate once per os_family (debian, ubuntu, rhel, suse), with
#      the platform's example var file and placeholders for what an example
#      cannot hold (API tokens, passwords, the ISO's real checksum). Validation
#      creates nothing and logs in nowhere.
#
# USAGE:
#   sh ci/check-packer.sh            # from the repository root; needs packer
#   Exit 0 = all valid; exit 1 = the first failure is printed.
# =============================================================================
set -eu

work=$(mktemp -d)
trap 'rm -rf "$work"' EXIT
checksum="sha256:0000000000000000000000000000000000000000000000000000000000000000"

stale=""
for d in packer/builds/*/; do
  cmp -s packer/variables/common.pkr.hcl "${d}common.pkr.hcl" || stale="$stale ${d}common.pkr.hcl"
done
if [ -n "$stale" ]; then
  echo "FAIL: not the same as packer/variables/common.pkr.hcl:$stale"
  echo 'Edit packer/variables/common.pkr.hcl, then refresh every copy:'
  # shellcheck disable=SC2016  # the command to run, printed as written
  echo '  for d in packer/builds/*/; do cp packer/variables/common.pkr.hcl "$d"; done'
  exit 1
fi

python3 ci/check-installer-pairs.py

packer fmt -check -diff -recursive packer/

# platform:secret variable:checksum variable (empty where there is none)
for spec in linode:linode_token: hetzner:hcloud_token: \
            proxmox:proxmox_password:proxmox_iso_checksum \
            vsphere:vsphere_password:vsphere_iso_checksum \
            virtualbox::vbox_iso_checksum hyperv::hyperv_iso_checksum; do
  platform=${spec%%:*}; rest=${spec#*:}; secret=${rest%%:*}; sum=${rest#*:}
  dir="packer/builds/$platform/"
  # Packer reads var files by suffix: .hcl, not .hcl.example.
  cp "packer/vars/$platform.pkrvars.hcl.example" "$work/$platform.pkrvars.hcl"
  packer init "$dir" >/dev/null
  for family in debian ubuntu rhel suse; do
    set -- -var-file="$work/$platform.pkrvars.hcl" -var "os_family=$family"
    [ -n "$secret" ] && set -- "$@" -var "$secret=ci-placeholder"
    [ -n "$sum" ] && set -- "$@" -var "$sum=$checksum"
    # Hyper-V runs Ansible through a Windows wrapper, which cannot run here.
    [ "$platform" = hyperv ] && set -- "$@" -var "hyperv_ansible_command=ansible-playbook"
    if ! out=$(packer validate "$@" "$dir" 2>&1); then
      echo "FAIL: $platform ($family):"
      echo "$out"
      exit 1
    fi
  done
  echo "OK: $platform (debian, ubuntu, rhel, suse)"
done
