#!/usr/bin/env python3
# =============================================================================
# ansible-connect.py — log in to each host once, with your TOTP code, so
# ansible-playbook can run
#
# WHY THIS EXISTS:
#   Every SSH login to a provisioned host needs the key AND a 6-digit TOTP
#   code (roles/ssh/README.md). ansible-playbook cannot type the code: without
#   a password it runs ssh with KbdInteractiveAuthentication=no, so the
#   server's code prompt is never answered and the login is refused
#   ("Permission denied (keyboard-interactive)"). Turning the second factor
#   off for Ansible would make its key a single-factor way in as root.
#
#   Instead, this script opens one SSH "master" connection per host, in your
#   terminal, where you type each host's code once. It puts the master's
#   socket exactly where Ansible looks for one (control_path in ansible.cfg),
#   and Ansible's ssh then runs every task through it without logging in
#   again (ControlMaster=auto). Two-factor stays in force: the socket is
#   yours alone (0600, in /tmp), only usable from this workstation, and
#   closes on its own once idle for the --persist time.
#
# USAGE (from the repository root, with the virtual environment active):
#   scripts/ansible-connect.py [-i inventory] [-l limit]       open
#   ansible-playbook playbook.yml -i inventories/production --ask-vault-pass
#   scripts/ansible-connect.py --close [-i inventory] [-l limit]
#
#   --persist 60m   how long an idle master stays open (default 60m; a run
#                   can leave one host idle while others work for a while)
#   --ask-vault-pass, --vault-password-file  for the deployment's encrypted
#                   vault, which Ansible decrypts when it reads the
#                   inventory; without either, the script asks when needed
#   --status        show which hosts have an open master
#
#   It connects to each host exactly as Ansible would: ansible_host,
#   ansible_port, ansible_user, ansible_ssh_private_key_file and the
#   ansible_ssh_*_args from your inventory and group_vars, or the defaults
#   in ansible.cfg, resolved by Ansible itself. With port knocking on, knock
#   first (scripts/ansible-knock.sh). Each host has its own TOTP entry in
#   your app (named after the host).
#
#   Not needed for the very first run (-k), when nobody has enrolled yet:
#   Ansible's own master from that run carries it through.
# =============================================================================
import argparse
import json
import os
import shlex
import shutil
import subprocess
import sys

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))

# Everything Ansible's ssh connection would use, rendered by Ansible for each
# host (so group_vars, host_vars and Jinja in them count, as in a real run).
RESOLVE = (
    'msg={{ {'
    '"host": ansible_host | default(inventory_hostname), '
    # A host launch.yml creates has no address until launch.yml records it.
    # (Read through hostvars: while templating, ansible_host is always
    # defined, falling back to the host's name.)
    '"unlaunched": launch_platform is defined and hostvars[inventory_hostname].ansible_host is not defined, '
    '"port": ansible_port | default(lookup("config", "port", plugin_type="connection", plugin_name="ssh")), '
    '"user": ansible_user | default(lookup("config", "remote_user", plugin_type="connection", plugin_name="ssh")), '
    '"key": ansible_ssh_private_key_file | default(ansible_private_key_file'
    ' | default(lookup("config", "private_key_file", plugin_type="connection", plugin_name="ssh"))), '
    '"common": ansible_ssh_common_args | default(lookup("config", "ssh_common_args", plugin_type="connection", plugin_name="ssh")), '
    '"extra": ansible_ssh_extra_args | default(lookup("config", "ssh_extra_args", plugin_type="connection", plugin_name="ssh")), '
    '"control_path": ansible_control_path | default(lookup("config", "control_path", plugin_type="connection", plugin_name="ssh")), '
    '"control_path_dir": ansible_control_path_dir | default(lookup("config", "control_path_dir", plugin_type="connection", plugin_name="ssh"))'
    '} | to_json }}'
)


def resolve(inventory, limit, password_args):
    cmd = ['ansible', 'all', '--playbook-dir', REPO, '-m', 'ansible.builtin.debug', '-a', RESOLVE]
    if inventory:
        cmd += ['-i', inventory]
    if limit:
        cmd += ['-l', limit]
    # The lookup connects nowhere and needs no sudo: never prompt for the
    # become password ansible.cfg asks for on real runs.
    env = dict(os.environ, ANSIBLE_LOAD_CALLBACK_PLUGINS='1', ANSIBLE_STDOUT_CALLBACK='json',
               ANSIBLE_BECOME_ASK_PASS='False')
    out = run_ansible(cmd + password_args, env, '--ask-vault-pass' in password_args)
    # An encrypted vault (the deployment's secrets.yml, once the first run
    # has created it) is decrypted when Ansible reads the inventory, even
    # for this lookup: ask for its password, as ansible-playbook would.
    if 'no vault secrets found' in out.stderr and not password_args:
        print('ansible-connect: the inventory has an encrypted vault; Ansible asks for its password', file=sys.stderr)
        out = run_ansible(cmd + ['--ask-vault-pass'], env, True)
    # Other callbacks enabled in ansible.cfg (task timers) may print around
    # the JSON document: read the first one.
    text = out.stdout[out.stdout.find('{'):] if '{' in out.stdout else ''
    try:
        hosts = json.JSONDecoder().raw_decode(text)[0]['plays'][0]['tasks'][0]['hosts']
    except (ValueError, KeyError, IndexError):
        sys.exit(f'ansible-connect: could not read the inventory:\n{out.stderr or out.stdout}')
    found = {}
    for name, result in sorted(hosts.items()):
        if 'msg' not in result:
            sys.exit(f'ansible-connect: {name}: {result}')
        found[name] = json.loads(result['msg'])
    return found


def run_ansible(cmd, env, prompt):
    # Ansible prompts for the vault password on the terminal (stdin), so it
    # needs ours then; otherwise nothing may wait for input.
    return subprocess.run(cmd, cwd=REPO, env=env, capture_output=True, text=True,
                          stdin=None if prompt else subprocess.DEVNULL)


def ssh_base(h):
    """ssh, pointed at the socket Ansible will look for."""
    cpdir = os.path.expanduser(h['control_path_dir'] or '~/.ansible/cp')
    # Ansible expands the configured path with Python %-formatting (which
    # also turns ansible.cfg's %% into ssh's %), then ssh fills in %h %p %r.
    control_path = (h['control_path'] or '%(directory)s/%%C') % {'directory': cpdir}
    os.makedirs(cpdir, mode=0o700, exist_ok=True)
    cmd = ['ssh', '-o', f'ControlPath={control_path}']
    if h['port']:
        cmd += ['-p', str(h['port'])]
    if h['key']:
        cmd += ['-i', os.path.expanduser(h['key'])]
    for extra in (h['common'], h['extra']):
        if extra:
            cmd += shlex.split(extra)
    if h['user']:
        cmd += ['-l', h['user']]
    return cmd


def is_open(base, h):
    return subprocess.run(base + ['-O', 'check', h['host']], capture_output=True).returncode == 0


def main():
    ap = argparse.ArgumentParser(description='Open (or close) one TOTP-authenticated SSH master per host for Ansible.')
    ap.add_argument('-i', '--inventory')
    ap.add_argument('-l', '--limit')
    ap.add_argument('--persist', default='60m')
    ap.add_argument('--close', action='store_true')
    ap.add_argument('--status', action='store_true')
    # As ansible-playbook takes them; without either, an inventory with an
    # encrypted vault is retried with --ask-vault-pass.
    ap.add_argument('--ask-vault-pass', '-J', action='store_true')
    ap.add_argument('--vault-password-file')
    args = ap.parse_args()
    if not shutil.which('ansible'):
        sys.exit('ansible-connect: ansible not found; activate the virtual environment (. .venv/bin/activate)')

    failed = []
    unlaunched = []
    password_args = (['--ask-vault-pass'] if args.ask_vault_pass else []) + \
        (['--vault-password-file', args.vault_password_file] if args.vault_password_file else [])
    for name, h in resolve(args.inventory, args.limit, password_args).items():
        if h.get('unlaunched') and not args.close:
            print(f'{name}: not launched yet (launch_platform is set, but no address is recorded'
                  f' in host_vars/{name}/launched.yml): run launch.yml first, or leave it out with -l', flush=True)
            unlaunched.append(name)
            continue
        base = ssh_base(h)
        who = f"{h['user']}@{h['host']}:{h['port'] or 22}"
        if args.status:
            print(f"{name} ({who}): {'open' if is_open(base, h) else 'closed'}")
        elif args.close:
            if is_open(base, h):
                subprocess.run(base + ['-O', 'exit', h['host']], capture_output=True)
            print(f'{name}: closed')
        elif is_open(base, h):
            print(f'{name}: already open')
        else:
            print(f'{name} ({who}): log in with your SSH key and the TOTP code for this host', flush=True)
            # -f: background after authentication (after the code prompt);
            # -N: no remote command, the connection only carries Ansible's.
            rc = subprocess.run(base + ['-o', 'ControlMaster=yes', '-o', f'ControlPersist={args.persist}',
                                        '-f', '-N', h['host']]).returncode
            print(f'{name}: open' if rc == 0 else f'{name}: FAILED (ssh exit {rc})', flush=True)
            if rc != 0:
                failed.append(name)
    if unlaunched and not failed:
        sys.exit(f"ansible-connect: {', '.join(unlaunched)} not launched; ansible-playbook will fail there")
    if failed:
        # ssh has already printed its own reason above; these are what it
        # usually means here, each with what to do.
        print("""
What ssh said above usually means:
  - The verification code was rejected: TOTP codes follow the clock, so check that
    your phone's time is right, and the server's (a server resumed from hibernation
    or a snapshot keeps its old time until it syncs; at its console:
    sudo systemctl restart systemd-timesyncd). Wait for the next code before retrying.
  - "Password change required but no TTY available": log in with a terminal,
    ssh -t <user>@<host>, choose a new one, and run this again.
  - "Connection refused" or "timed out": the server or its SSH port cannot be
    reached (still booting, the firewall, or fail2ban banned your address).
  - "Permission denied (publickey)": the wrong SSH key or user (ansible_user).""", file=sys.stderr)
        sys.exit(f"ansible-connect: no connection to {', '.join(failed + unlaunched)}; ansible-playbook will fail there")


if __name__ == '__main__':
    main()
