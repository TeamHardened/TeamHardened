# group_vars_without_vault — Ansible's own group_vars and host_vars loader
# (host_group_vars), except that it leaves out files encrypted whole with
# ansible-vault, such as a deployment's group_vars/all/secrets.yml.
#
# Used only by scripts/ansible-connect.py, to read each host's connection
# settings (address, port, login, key, control path) without the vault
# password: none of those is secret, and asking for the password there
# meant typing it twice more per run. The playbook itself never uses this
# loader. Values encrypted inline (!vault) still load; they are decrypted
# only if read, and a connection setting that reads a vaulted value makes
# ansible-connect fall back to asking for the password.
from __future__ import annotations

DOCUMENTATION = """
    name: group_vars_without_vault
    short_description: host_group_vars without whole-file vaults
    description:
        - Loads group_vars and host_vars as host_group_vars does, skipping files encrypted with ansible-vault.
    options:
      stage:
        ini:
          - key: stage
            section: vars_group_vars_without_vault
        env:
          - name: ANSIBLE_VARS_PLUGIN_STAGE
      _valid_extensions:
        default: [".yml", ".yaml", ".json"]
        env:
          - name: ANSIBLE_YAML_FILENAME_EXT
        ini:
          - key: yaml_valid_extensions
            section: defaults
        type: list
        elements: string
    extends_documentation_fragment:
      - vars_plugin_staging
"""

from ansible.parsing.vault import is_encrypted_file
from ansible.plugins.vars.host_group_vars import VarsModule as HostGroupVars


def _encrypted(path):
    with open(path, 'rb') as f:
        return is_encrypted_file(f)


class VarsModule(HostGroupVars):

    def load_found_files(self, loader, data, found_files):
        return super().load_found_files(loader, data, [f for f in found_files if not _encrypted(f)])
