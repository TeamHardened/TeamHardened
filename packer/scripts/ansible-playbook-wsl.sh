#!/usr/bin/env bash
# =============================================================================
# ansible-playbook-wsl.sh — run Packer's Ansible step inside WSL
#
# Packer's Hyper-V builder runs only on Windows, and Ansible does not run on
# Windows. So packer.exe starts ansible-playbook-wsl.cmd (the ansible
# provisioner's `command`, in packer/builds/hyperv/build.pkr.hcl), which
# hands its arguments to this script inside WSL, which runs the real
# ansible-playbook.
#
# What it changes on the way:
#   - Windows paths (C:\..., \\wsl.localhost\...) become WSL paths: the
#     inventory, the playbook, -e @<deployment's settings>.
#   - The private key Packer wrote: copied to a mode-0600 file, because ssh
#     refuses a key that others can read, and every file under /mnt/c looks
#     world-readable from WSL.
#   - SSH connects through Windows: Packer's SSH proxy listens on Windows'
#     127.0.0.1, which is not WSL's (and a VM on Hyper-V's Default Switch is
#     out of WSL's reach too: two NATs that Windows does not forward
#     between). tcp-relay.ps1, started by ssh's ProxyCommand, opens the
#     connection from Windows and pipes it through.
#
# Uses the repository's .venv when there is one (CLAUDE.md, "Commands"),
# else ansible-playbook from PATH.
# =============================================================================
set -euo pipefail

here=$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)
repo=$(cd "$here/../.." && pwd)

ansible_playbook=ansible-playbook
[ -x "$repo/.venv/bin/ansible-playbook" ] && ansible_playbook="$repo/.venv/bin/ansible-playbook"

# Packer asks for the version first, to choose its inventory format.
if [ "${1:-}" = "--version" ]; then
  exec "$ansible_playbook" --version
fi

keydir=$(mktemp -d)
trap 'rm -rf "$keydir"' EXIT

is_windows_path() {
  case $1 in
    [A-Za-z]:[\\/]* | \\\\* | //*) return 0 ;;
    *) return 1 ;;
  esac
}

args=()
for arg in "$@"; do
  case $arg in
    ansible_ssh_private_key_file=*)
      key=${arg#*=}
      is_windows_path "$key" && key=$(wslpath -u "$key")
      install -m 0600 "$key" "$keydir/key"
      arg="ansible_ssh_private_key_file=$keydir/key"
      ;;
    @*)
      is_windows_path "${arg#@}" && arg="@$(wslpath -u "${arg#@}")"
      ;;
    *)
      is_windows_path "$arg" && arg=$(wslpath -u "$arg")
      ;;
  esac
  args+=("$arg")
done

# The build's ANSIBLE_CONFIG and ANSIBLE_ROLES_PATH are Windows paths too
# (Packer's abspath, with / appended: \\wsl.localhost\...\repo/roles); without
# them, the repository's own.
for var in ANSIBLE_CONFIG ANSIBLE_ROLES_PATH; do
  if [ -n "${!var:-}" ] && is_windows_path "${!var}"; then
    export "$var=$(wslpath -u "${!var}")"
  fi
done
export ANSIBLE_CONFIG=${ANSIBLE_CONFIG:-$repo/ansible.cfg}
export ANSIBLE_ROLES_PATH=${ANSIBLE_ROLES_PATH:-$repo/roles}

# Forward slashes (//wsl.localhost/...): Ansible splits these arguments as a
# shell would, which would halve the backslashes of \\wsl.localhost\...
relay=$(wslpath -m "$here/tcp-relay.ps1")
exec "$ansible_playbook" \
  --ssh-common-args "-o ProxyCommand=\"powershell.exe -NoLogo -NoProfile -NonInteractive -ExecutionPolicy Bypass -File '$relay' %h %p\"" \
  "${args[@]}"
