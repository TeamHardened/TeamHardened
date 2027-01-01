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

Any of these is a sound choice. What differs is where your encrypted data lives and how it reaches your other devices. [Tools that help](tools.md#on-your-phone) lists them with the rest of the apps.

| Manager | Open source | How it syncs | Sharing with a team |
|---|---|---|---|
| [Bitwarden 🡽](https://bitwarden.com/) | clients and server | its cloud, encrypted on your device before it leaves; or your own [Vaultwarden 🡽](https://github.com/dani-garcia/vaultwarden) server | an organisation with collections, each shared with the people you choose (free for two people) |
| [KeePassXC 🡽](https://keepassxc.org/) | yes | none of its own: one `.kdbx` file that you sync yourself (below) | a separate file per group, or KeePassXC's KeeShare |
| [Proton Pass 🡽](https://proton.me/pass) | clients; the service is **proprietary** | Proton's cloud, end-to-end encrypted | shared vaults |
| [1Password 🡽](https://1password.com/) | **proprietary** | its cloud, end-to-end encrypted | shared vaults |
| [pass 🡽](https://www.passwordstore.org/) | yes | a git repository of GPG-encrypted files | encrypt a folder to several people's GPG keys; for the command line only |

**Keeping it synced across devices.** The cloud services sync by themselves: install the app on your workstation and your phone, log in, and an entry saved on one appears on the other. A KeePass file needs a way to travel:

- **[Syncthing 🡽](https://syncthing.net/)** copies it directly between your own devices, with no cloud in between.
- **A cloud drive** (Nextcloud, or any other) works as well. The file is encrypted, so the drive's owner sees only noise; the strength of your passphrase is all that protects it there.
- Save changes on one device at a time. If two devices change the file while apart, the sync tool keeps both as a conflict copy; KeePassXC's **Database → Merge from database** combines them. [KeePassDX 🡽](https://github.com/Kunzisoft/KeePassDX) (Android) and [KeePassium 🡽](https://keepassium.com/) (iOS) open the same file on a phone.

**Back it up.** A synced copy is not a backup: a deleted entry is deleted everywhere. Export an encrypted copy now and then (Bitwarden's encrypted export, or a copy of the `.kdbx` file) to a USB stick kept offline.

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
