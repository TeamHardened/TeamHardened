# Passwords and shared secrets

How to keep the passwords, keys and codes that a server depends on: in a password manager, organised so that you always know who else holds each one, and replaced in minutes when someone leaves or a secret gets out. None of it is specific to this playbook, but the playbook's own secrets are the examples. Words you may not know are in the [glossary](glossary.md).

## Why a password manager

Looking after one server means keeping a dozen secrets: the vault password, your sudo password, your SSH key's passphrase, the recovery codes of your hosting provider, registrar and git host, the mail relay's password, and whatever each project needs. Nobody remembers that many strong, different passwords, so without a manager people fall back on one of three habits, each of which has taken down real organisations:

- **The same password everywhere.** One site's breach hands the attacker every other account. Stolen password lists are tried against other sites within hours ("credential stuffing").
- **Passwords you can remember.** Short or guessable ones fall to a guessing program in minutes, and a leaked password hash, in seconds.
- **A list in a text file, a spreadsheet or a chat.** Anyone who reads the file, the laptop's backup or the chat's archive has them all, and you will never know they did.

A password manager removes the need for all three. It generates a long random password for each account, fills it in for you, and keeps everything in one encrypted file, opened by one strong passphrase that is the only one you still have to remember. It also recognises the site it fills in for, so a phishing page at a look-alike address gets nothing.

**The main passphrase** is the one to get right: at least five random words (a [diceware 🡽](https://www.eff.org/dice) passphrase), used for nothing else, and never typed on a computer you do not trust. Write it on paper once and keep it somewhere safe at home, for the day you forget it. Turn on the manager's own two-factor login, with a hardware key if it accepts one ([Tools that help](tools.md#hardware-security-keys)).

## Choosing one

Each of these also keeps your SSH key, and hands it to SSH when you connect ([below](#your-ssh-key-in-the-password-manager)), so one app holds everything you use to reach a server. What differs is where your encrypted data lives and how it reaches your other devices. [Tools that help](tools.md#on-your-phone) lists them with the rest of the apps.

| Manager | Open source | How it syncs | Sharing with a team | SSH keys |
|---|---|---|---|---|
| [Bitwarden 🡽](https://bitwarden.com/) | clients and server | its cloud, encrypted on your device before it leaves; or your own [Vaultwarden 🡽](https://github.com/dani-garcia/vaultwarden) server | an organisation with collections, each shared with the people you choose (free for two people) | an SSH key item; the desktop app is the agent |
| [KeePassXC 🡽](https://keepassxc.org/) | yes | none of its own: one `.kdbx` file that you sync yourself (below) | a separate file per group, or KeePassXC's KeeShare | a key attached to an entry, loaded into your system's agent while the file is open |
| [1Password 🡽](https://1password.com/) | **proprietary** | its cloud, end-to-end encrypted | shared vaults | an SSH key item; the desktop app is the agent |
| [Proton Pass 🡽](https://proton.me/pass) | clients; the service is **proprietary** | Proton's cloud, end-to-end encrypted | shared vaults | an SSH key item; its command-line tool is the agent, on paid plans above Essentials |

**Keeping it synced across devices.** The cloud services sync by themselves: install the app on your workstation and your phone, log in, and an entry saved on one appears on the other. A KeePass file needs a way to travel:

- **[Syncthing 🡽](https://syncthing.net/)** copies it directly between your own devices, with no cloud in between.
- **A cloud drive** (Nextcloud, or any other) works as well. The file is encrypted, so the drive's owner sees only noise; the strength of your passphrase is all that protects it there.
- Save changes on one device at a time. If two devices change the file while apart, the sync tool keeps both as a conflict copy; KeePassXC's **Database → Merge from database** combines them. [KeePassDX 🡽](https://github.com/Kunzisoft/KeePassDX) (Android) and [KeePassium 🡽](https://keepassium.com/) (iOS) open the same file on a phone.

**Back it up.** A synced copy is not a backup: a deleted entry is deleted everywhere. Export an encrypted copy now and then (Bitwarden's encrypted export, or a copy of the `.kdbx` file) to a USB stick kept offline.

## Your SSH key in the password manager

An SSH key kept as a file (`~/.ssh/id_ed25519`) is safe only while its passphrase is strong and nobody copies the file; many people leave the passphrase empty. Kept in the password manager instead, the key is encrypted with everything else, goes to your other devices by the same sync, and is usable only while the manager is unlocked. Bitwarden and 1Password also ask you to approve each program that wants to use it, so malware that starts `ssh` in the background is noticed.

A **hardware key** is stronger still (`ssh-keygen -t ed25519-sk`): its private half never leaves the device, not even into a password manager ([Tools that help](tools.md#hardware-security-keys)). Use one where you can, and the password manager's key where you cannot (a phone, a second laptop) or as the spare.

### How SSH reaches the key

SSH asks an **agent** to sign for a key, and the agent never shows the key to it. On Linux and macOS, SSH finds the agent through the `SSH_AUTH_SOCK` variable, the path of a socket; on Windows, through a named pipe, `\\.\pipe\openssh-ssh-agent`. Each manager fills that role in one of two ways:

| Manager | Turn it on | Linux and macOS | Windows |
|---|---|---|---|
| Bitwarden (desktop app) | Settings → *Enable SSH agent*; add the key as an SSH key item | `export SSH_AUTH_SOCK=~/.bitwarden-ssh-agent.sock` (the Snap and Flatpak apps keep it inside their own folders) | it answers on the OpenSSH pipe itself: first stop and disable the *OpenSSH Authentication Agent* service, which uses the same pipe |
| 1Password (desktop app) | Settings → Developer → *Use the SSH agent* | `export SSH_AUTH_SOCK=~/.1password/agent.sock` (macOS: the path its settings show) | as Bitwarden: it takes the OpenSSH pipe, with the service disabled |
| KeePassXC | Tools → Settings → SSH Agent → *Enable*; attach the key to an entry, and in that entry's SSH Agent tab tick *Add key to agent when database is opened/unlocked* and *Remove key from agent when database is closed/locked* | it loads the key into the agent your desktop already runs (`ssh-agent`, GNOME Keyring), the one `SSH_AUTH_SOCK` names | it loads the key into Windows' own agent: set the *OpenSSH Authentication Agent* service to start automatically, and choose OpenSSH in the setting (or Pageant, for PuTTY) |
| Proton Pass (`pass-cli`) | store the key as an SSH key item | `pass-cli ssh-agent start` runs an agent and prints the socket to put in `SSH_AUTH_SOCK`; or `pass-cli ssh-agent load` adds the keys to the agent you already run | the same commands, in PowerShell |

`ssh-add -l` lists the keys the agent offers: if yours is there, SSH can use it.

### Telling Ansible which key

This playbook offers each server only the key it was given (`IdentitiesOnly`, in [ansible.cfg](../ansible.cfg)), because the hosts allow three tries per connection and an agent with several keys would use them up. So save the key's **public** half in a file, and name that file where a private key file would go: SSH then asks the agent for the matching private key.

```yaml
# your deployment's hosts.yml
all:
  vars:
    ansible_ssh_private_key_file: ~/.ssh/teamhardened.pub
```

For your own `ssh` to the same hosts, the same in `~/.ssh/config` : `IdentityFile ~/.ssh/teamhardened.pub` and `IdentitiesOnly yes`.

**Never forward the agent** (`ssh -A`, `ForwardAgent yes`). Whoever is root on the server you forward it to can use your key, as you, for as long as you stay connected. The servers refuse it anyway ([the setting](../roles/ssh/templates/sshd_config.j2#L235 "§doc ssh.forwarding")); to reach one host through another, use `ProxyJump` instead.

### From WSL, with the manager on Windows

A password manager running on Windows answers on the Windows pipe, which programs inside WSL cannot open: WSL's `ssh` is Linux's, and looks for a socket. There are two ways across:

- **Windows' own `ssh.exe`**, which WSL can start (`ssh.exe admin@server`, or `git config core.sshCommand ssh.exe`). It is the simplest, and 1Password documents it. But Windows' OpenSSH cannot share one connection between many sessions (`ControlMaster`), which `ansible-playbook` and `scripts/ansible-connect.py` rely on: every task would ask for a one-time code again.
- **A relay** from a socket in WSL to the Windows pipe, so WSL's own `ssh`, and therefore Ansible, uses the manager's key. It needs `socat` in WSL (`sudo apt install socat`) and `npiperelay.exe` on the Windows side ([npiperelay 🡽](https://github.com/albertony/npiperelay), a maintained fork of the original, put on your Windows `PATH` or named by its full `/mnt/c/...` path). Add to `~/.bashrc` (or `~/.zshrc`) in WSL:

```bash
# The Windows password manager's SSH agent, relayed into WSL.
export SSH_AUTH_SOCK="$HOME/.ssh/agent.sock"    # ~/.ssh is yours alone (0700)
if ! pgrep -u "$USER" -f "UNIX-LISTEN:$SSH_AUTH_SOCK" >/dev/null; then
    rm -f "$SSH_AUTH_SOCK"
    setsid socat "UNIX-LISTEN:$SSH_AUTH_SOCK,fork" \
        EXEC:"npiperelay.exe -ei -s //./pipe/openssh-ssh-agent",nofork >/dev/null 2>&1 &
fi
```

Open a new WSL terminal and run `ssh-add -l`: it lists the key the manager holds on Windows, and a connection asks the manager for approval there. If it says it cannot connect, check that the manager is unlocked and its agent turned on, and that `npiperelay.exe` runs from WSL.

## Organising it

A password manager with two hundred entries called "login" is little better than a text file. Three habits keep it useful.

### One place per group of people

Sort entries by **who may read them**, not by subject. In Bitwarden that is a collection, in 1Password or Proton Pass a shared vault, in KeePass a separate file:

| Where | Who reads it | What goes in it |
|---|---|---|
| **Personal** | you alone | your SSH key's passphrase, your sudo password, your TOTP scratch codes, your own logins at the provider and the git host |
| **`<deployment>` superusers** (one per deployment) | every superuser of that deployment | the vault password, the provider's and registrar's recovery codes, the mail relay's password, the provider's API token |
| **`<deployment>` / `<project>`** (one per project that has outside secrets) | that project's project-admins and the superusers | the project's outside API keys and the passwords it is given from the vault |

Then the question "who else knows this?" has its answer in where the entry is. Sharing a secret is moving it into the right place, never copying it into a chat; and taking someone's access away is removing them from a collection, which takes one click. **Never put a personal secret in a shared place:** a sudo password or an SSH passphrase is yours alone, which is why every action on the server has one name on it ([Sharing the work](running-a-server.md#sharing-the-work)).

### A name and a few fields on every entry

Name each entry `<deployment> · <what> · <where it is used>`, such as `production · vault password · secrets.yml` or `production · mail relay · vault_mail_relay_smtp_password`, so a search for the deployment finds all of it. Give each shared entry these fields (Bitwarden and KeePassXC call them custom fields; a note works as well):

| Field | Example | Why |
|---|---|---|
| **Used by** | `vault_mail_relay_smtp_password` on every host; the `blog` project | what to update when it changes |
| **Revoke at** | the mail provider's dashboard, App passwords | where the old one is switched off |
| **Shared with** | the production superusers (alice, bob) | who has seen it, when one of them leaves |
| **Replaced** | 2026-11-02 | how old it is, at the [three-monthly check](running-a-server.md#the-routine) |

Most managers keep each entry's earlier values (Bitwarden's password history, KeePassXC's entry history), so a replacement can be undone if it turns out something still needed the old one.

### A list of the secrets, without the secrets

Keep a file in the deployment repository (`SECRETS.md`, say) that lists every secret the deployment uses, and none of their values: the vault variable, what it is, which password-manager entry holds it, and who can read it. The vault is encrypted whole, so nobody can see even the names inside it without the password; this list lets a reviewer, or you in a year, see what there is to replace without opening anything. [vault/secrets.yml.example](../vault/secrets.yml.example) lists every secret the playbook can use, to start from.

```markdown
| Secret | What it is | Entry | Readable by |
|---|---|---|---|
| vault password | opens secrets.yml | production · vault password | production superusers |
| vault_mail_relay_smtp_password | the mail relay's password | production · mail relay | production superusers |
| vault_chat_smtp_password | the chat project's mail password | production/chat · smtp | chat's project-admins, superusers |
| ct-blog db_password | generated on the host, typed by nobody | — | blog's project-admins, through their engine |
```

The last line matters too. A secret that [the host generates](../roles/projects/README.md#generated-secrets) was never typed, sent or stored in a manager, so no superuser's departure touches it; but a project's project-admins control its containers, and could read it there, so it is replaced when one of them leaves.

## Replacing a secret

A secret that someone might have seen is replaced, not hidden: deleting it from a chat or a log does not undo who read it ([A secret that was seen is replaced](../roles/users/README.md#a-secret-that-was-seen-is-replaced)). With the secrets organised as above, replacing one takes a few minutes, and sharing the new one takes none: you update the shared entry, and everyone who may read it has the new value the next time their manager syncs.

Whatever the secret, the steps are the same:

1. **Make the new one** with the manager's generator, and save it in the entry **first**, so you cannot lose it half-way.
2. **Put it where it is used:** the vault, or the file on the host, and the issuer (the provider, the database).
3. **Apply and check** that what uses it still works.
4. **Revoke the old one** at the issuer, where it can be, and write today's date in the entry's *Replaced* field.

Where step 2 happens depends on the kind of secret:

| Secret | How to replace it |
|---|---|
| **The vault password** | `ansible-vault rekey` on `secrets.yml`, then commit ([MULTI_ADMIN.md: Rekeying](../MULTI_ADMIN.md#rekeying-after-an-admin-leaves)). Nothing on the hosts changes. |
| **A value in the vault** (an API token, the mail relay's password, a project's outside secret) | a new one at the issuer; `ansible-vault edit` the file and put it in; commit; run the playbook, with the role's tag if you like ([MULTI_ADMIN.md: Rotating a specific secret](../MULTI_ADMIN.md#rotating-a-specific-secret)). A project given it [from the vault](../roles/projects/README.md#secrets-from-the-vault) restarts by itself with the new value. |
| **A secret the host generated for a project** | `sudo -u ct-<project> put-secret --generate …/project-secrets/<name>`, then give the application's own copy the same value, and restart the project ([Generated secrets](../roles/projects/README.md#generated-secrets)). Nobody sees the new value at all. |
| **Your sudo password** | `passwd` on each host, after saving the new one in your manager. A forgotten one is cleared by another superuser ([A forgotten sudo password](../roles/users/README.md#a-forgotten-sudo-password)). |
| **Your one-time codes** | `/usr/local/sbin/setup-totp.sh` while logged in; a lost phone, with `totp_reset` ([TOTP enrollment](../roles/ssh/README.md#totp-enrollment)). |
| **Your SSH key** | a new key (`ssh-keygen -t ed25519`), its public half in your `ssh_public_key`, a run; the old key stops working when the run ends. |
| **Recovery codes** of an outside account | generate new ones in that account's security settings; the old ones stop working. |

## When someone leaves

Whether someone changes roles, leaves on good terms or not, the steps are the same; only the speed changes. On bad terms, do them all the same day.

1. **Take away their access to secrets first:** remove them from every shared collection, and from the git host's repository, so nothing you replace next reaches them.
2. **Close their way in:** a `suspended` date on their `admin_users` entry for a superuser, or their name out of the project's `project_admins` for a project-admin, then a run ([Suspending an admin who leaves](../roles/users/README.md#suspending-an-admin-who-leaves)). The run also ends their open sessions. Remove their own logins at the hosting provider and the registrar too.
3. **Replace what they could read.** The *Shared with* fields, or your list of secrets, tell you which: for a superuser, the vault password (rekey) and every value in the vault; for a project-admin, that project's secrets, the generated ones included. Start with those that work from anywhere on the internet (the provider's API token, the registrar, the mail relay), which the person could use without any access to the server.
4. **Write it down:** the date in each entry's *Replaced* field, and a commit message that says why (`security: rekey vault after alice left`).

A secret that got out in another way (a laptop stolen, a password pasted into a chat, a provider's breach) takes the same steps 3 and 4 for what was exposed. A stolen laptop also means a new SSH key and one-time codes for its owner, and their sudo password if it was saved on it.

## Shared secrets, less of them

The fewer secrets people share, the less a departure costs. This playbook already keeps most secrets personal or unknown: each admin has their own account, key, codes and sudo password, and a project's database passwords are generated on the host, never typed or sent. The vault password is the one secret every superuser must share, and its replacement is one command. Keep it that way: when a new service offers separate logins or separate API tokens per person, use them, instead of one shared login that everyone must give up when one person goes.
