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
#   --ask-vault-pass, --vault-password-file  only if a connection setting
#                   reads a vaulted value: the script reads the inventory
#                   without files encrypted whole (the deployment's
#                   secrets.yml), and asks for the password only if a
#                   setting turns out to need it
#   --status        show which hosts have an open master
#
#   It connects to each host exactly as Ansible would: ansible_host,
#   ansible_port, ansible_user, ansible_ssh_private_key_file and the
#   ansible_ssh_*_args from your inventory and group_vars, or the defaults
#   in ansible.cfg, resolved by Ansible itself. With port knocking on, knock
#   first (scripts/ansible-knock.sh). Each host has its own TOTP entry in
#   your app (named after the host).
#
#   With a jump host (ssh_jump_host in settings.yml), only the jump host
#   asks for a code: its connection is opened first, and every other host's
#   goes through it, where the host lets the key in alone (roles/ssh/README.md,
#   "One code for every host"). A host that does not trust the jump host yet
#   (the playbook has not run there since ssh_jump_host was set) asks for
#   its own code, as before.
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
    # The name the server gave itself (base role), which names the admin's
    # entry in the authenticator app (<admin>@<name>).
    '"server_hostname": server_hostname | default(""), '
    # The jump host's inventory name (roles/common/defaults/main/ssh.yml).
    '"jump": ssh_jump_host | default(""), '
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
    if not password_args:
        # First without the vault: the connection settings are never secret,
        # so read group_vars and host_vars with Ansible's own loader minus the
        # files encrypted whole (scripts/vars_plugins/), and no password is
        # asked for, here or by --close.
        found = parse(run_ansible(cmd, dict(env, ANSIBLE_VARS_PLUGINS=os.path.join(REPO, 'scripts', 'vars_plugins'),
                                            ANSIBLE_VARS_ENABLED='group_vars_without_vault'), False))
        if isinstance(found, dict):
            return found
        # A connection setting that reads a vaulted value (a password in
        # ansible_ssh_common_args, say) needs the vault after all.
        print('ansible-connect: a connection setting reads the vault; Ansible asks for its password', file=sys.stderr)
        password_args = ['--ask-vault-pass']
    found = parse(run_ansible(cmd + password_args, env, '--ask-vault-pass' in password_args))
    if not isinstance(found, dict):
        sys.exit(f'ansible-connect: {found}')
    return found


def parse(out):
    """Each host's connection settings, or the reason they could not be read."""
    # Other callbacks enabled in ansible.cfg (task timers) may print around
    # the JSON document: read the first one.
    text = out.stdout[out.stdout.find('{'):] if '{' in out.stdout else ''
    try:
        hosts = json.JSONDecoder().raw_decode(text)[0]['plays'][0]['tasks'][0]['hosts']
    except (ValueError, KeyError, IndexError):
        return f'could not read the inventory:\n{out.stderr or out.stdout}'
    found = {}
    for name, result in sorted(hosts.items()):
        if result.get('failed') or result.get('unreachable') or 'msg' not in result:
            return f'{name}: {result.get("msg") or result}'
        found[name] = json.loads(result['msg'])
    return found


def run_ansible(cmd, env, prompt):
    # Ansible prompts for the vault password on the terminal (stdin), so it
    # needs ours then; otherwise nothing may wait for input.
    return subprocess.run(cmd, cwd=REPO, env=env, capture_output=True, text=True,
                          stdin=None if prompt else subprocess.DEVNULL)


def ssh_base(h, jump=None):
    """ssh, pointed at the socket Ansible will look for; through the jump
    host's open connection when jump (its own ssh_base and settings) is given."""
    cpdir = os.path.expanduser(h['control_path_dir'] or '~/.ansible/cp')
    # Ansible expands the configured path with Python %-formatting (which
    # also turns ansible.cfg's %% into ssh's %), then ssh fills in %h %p %r.
    control_path = (h['control_path'] or '%(directory)s/%%C') % {'directory': cpdir}
    os.makedirs(cpdir, mode=0o700, exist_ok=True)
    cmd = ['ssh', '-o', f'ControlPath={control_path}']
    if jump:
        jump_base, jump_host = jump
        # The proxy is the jump host's ssh, sent through its open connection
        # (ControlMaster=no: never a login of its own, so never a second
        # code), forwarding to this host. ssh expands %-tokens in a
        # ProxyCommand with THIS host's values before running it, so the
        # jump host's own (its ControlPath's %h %p %r) are escaped as %%.
        proxy = [a.replace('%', '%%') for a in jump_base + ['-o', 'ControlMaster=no']]
        cmd += ['-o', 'ProxyCommand=' + shlex.join(proxy + ['-W', '%h:%p', jump_host.replace('%', '%%')])]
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


def login_name(base, h):
    """The account ssh logs in as: ansible_user, else what ssh itself would
    use (~/.ssh/config's User, or the local account), as ssh -G reports it."""
    if h['user']:
        return h['user']
    out = subprocess.run(base + ['-G', h['host']], capture_output=True, text=True).stdout
    for line in out.splitlines():
        if line.startswith('user '):
            return line.split(' ', 1)[1]
    return os.environ.get('USER', '?')


def heading(text):
    """A line that stands out before each code prompt (bold on a terminal)."""
    return f'\033[1m{text}\033[0m' if sys.stdout.isatty() else text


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
    hosts = resolve(args.inventory, args.limit, password_args)
    # The jump host first, so the others can go through its connection; it
    # is opened even when --limit leaves it out (but closed only with it).
    jumps = {h['jump'] for n, h in hosts.items() if h.get('jump') and h['jump'] != n}
    for jump in sorted(jumps - set(hosts)):
        if args.close:
            continue
        found = resolve(args.inventory, jump, password_args)
        if jump not in found:
            sys.exit(f'ansible-connect: the jump host {jump} (ssh_jump_host) is not in the inventory')
        hosts[jump] = found[jump]
    order = sorted(hosts, key=lambda n: (n not in jumps, n))
    for name in order:
        h = hosts[name]
        if h.get('unlaunched') and not args.close:
            print(f'{name}: not launched yet (launch_platform is set, but no address is recorded'
                  f' in host_vars/{name}/launched.yml): run launch.yml first, or leave it out with -l', flush=True)
            unlaunched.append(name)
            continue
        jump = h.get('jump') if h.get('jump') and h.get('jump') != name else None
        if jump and not args.close and not args.status:
            if jump in failed or jump in unlaunched:
                print(f'{name}: skipped, its jump host {jump} has no connection', flush=True)
                failed.append(name)
                continue
        base = ssh_base(h, (ssh_base(hosts[jump]), hosts[jump]['host']) if jump in hosts else None)
        user = login_name(base, h)
        who = f"{user}@{h['host']}:{h['port'] or 22}" + (f' through {jump}' if jump else '')
        # The admin's entry in the authenticator app, as setup-totp.sh named
        # it: <admin>@<the server's host name>.
        entry = f"{user}@{h['server_hostname'] or name}"
        if args.status:
            print(f"{name} ({who}): {'open' if is_open(base, h) else 'closed'}")
        elif args.close:
            if is_open(base, h):
                subprocess.run(base + ['-O', 'exit', h['host']], capture_output=True)
            print(f'{name}: closed')
        elif is_open(base, h):
            print(f'{name}: already open')
        else:
            # ssh's own code prompt names only the address: say which host,
            # and which entry in the app, before it.
            if jump:
                print(f'\n{heading(f"━━ {name} ━━ through the jump host {jump}: the key alone")}'
                      f'\n   (login {who}; a code prompt here means {name} does not trust'
                      f' {jump} yet: give the code from {entry}, then run the playbook)', flush=True)
            else:
                print(f'\n{heading(f"━━ {name} ━━ the code from your authenticator entry {entry}")}'
                      f'\n   (SSH key and login {who})', flush=True)
            # -f: background after authentication (after the code prompt);
            # -N: no remote command, the connection only carries Ansible's.
            rc = subprocess.run(base + ['-o', 'ControlMaster=yes', '-o', f'ControlPersist={args.persist}',
                                        '-f', '-N', h['host']]).returncode
            if rc == 0:
                print(f'{name}: open', flush=True)
            else:
                print(f'{name}: FAILED (ssh exit {rc}). If the code was refused: was it from the entry'
                      f' {entry}? Wait for the next code before trying again: a code is accepted once.',
                      flush=True)
                failed.append(name)
    if unlaunched and not failed:
        sys.exit(f"ansible-connect: {', '.join(unlaunched)} not launched; ansible-playbook will fail there")
    if failed:
        # ssh has already printed its own reason above; these are what it
        # usually means here, each with what to do.
        print("""
What ssh said above usually means:
  - "Connection closed" right after a correct code: the login took longer than the
    server allows (60 seconds from connecting). Wait for the next code and try again.
  - The verification code was rejected: TOTP codes follow the clock, so check that
    your phone's time is right, and the server's (one that was paused or restored
    from a snapshot wakes up with the old time, and corrects it only slowly; at its
    console: sudo systemctl restart chronyd). Wait for the next code before retrying.
  - "Password change required but no TTY available": log in with a terminal,
    ssh -t <user>@<host>, choose a new one, and run this again.
  - "Connection refused" or "timed out": the server or its SSH port cannot be
    reached (still booting, the firewall, or fail2ban banned your address).
  - "Permission denied (publickey)": the wrong SSH key or user (ansible_user).""", file=sys.stderr)
        sys.exit(f"ansible-connect: no connection to {', '.join(failed + unlaunched)}; ansible-playbook will fail there")


if __name__ == '__main__':
    main()
