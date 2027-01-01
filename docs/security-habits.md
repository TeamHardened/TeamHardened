# Habits that keep a server safe

The playbook hardens the server. Most break-ins, though, come through the people around it: a password typed into the wrong page, a laptop left unlocked, a backup nobody tried, an alert nobody read. This page covers the habits that close those doors. Each section says why the habit matters, what to do, and where this playbook already helps. Words you may not know are in the [glossary](glossary.md); how to keep the passwords and keys themselves is in [Passwords and shared secrets](passwords-and-secrets.md).

## Phishing and look-alike logins

**Why.** The easiest way into your server is through your hosting provider's account, and the easiest way into that is to ask you for the password. A phishing email looks like the provider's own ("your server was suspended", "confirm your payment"), and its link leads to a copy of the login page at an address that differs by a letter (`hetzner-cloud.com`, `linode.co`). Whatever you type there, the attacker types into the real page, one-time code included, within the 30 seconds the code is valid.

**What to do:**

- **Go to important sites yourself,** from a bookmark or by typing the address, never from a link in an email or a chat, however urgent it sounds. Urgency is the tool phishing uses most.
- **Let the password manager fill in logins.** It checks the address, so on a look-alike page it offers nothing. When it does not offer your login where you expected it, stop and read the address bar.
- **Use a hardware key** for the accounts that matter (provider, registrar, git host, password manager). A hardware key checks the site's address itself and signs only for the real one, so a phishing page cannot use it even when you are fooled. One-time codes from an app can be typed into a fake page; a hardware key cannot ([Tools that help](tools.md#hardware-security-keys)).
- **Be suspicious of calls and messages too:** a "support" person who asks for a code, a password or to install a remote-access program is not support.

**Where the playbook helps:** every SSH login needs a key and a one-time code ([ssh](../roles/ssh/README.md#proving-who-you-are-a-key-and-a-second-factor)), so a stolen password alone does not open the server.

## Your own workstation

**Why.** Your laptop holds your SSH key, your deployment directory, an unlocked password manager and open sessions to every server. Whoever controls it controls all of those, without breaking anything on the server.

**What to do:**

- **Encrypt the disk** (BitLocker on Windows, FileVault on macOS, LUKS on Linux, usually a choice at install). A stolen laptop is then a lost laptop, not a breach.
- **Install updates** for the system, the browser and the password manager promptly; turn on automatic updates.
- **Lock the screen** when you step away (Win+L, Ctrl+Cmd+Q, Super+L), and let it lock by itself after a few minutes.
- **Keep admin work apart** from everyday browsing: a separate browser profile (or browser) for the provider, registrar and git host, with no extensions you do not need. Extensions can read every page you open.
- **Install software only from its official source**, and be wary of pasting commands from a web page into a terminal: what you copy can differ from what you see.
- **Never do admin work from a shared or borrowed computer.** You cannot know what it records.

**Where the playbook helps:** an idle SSH session on the server [closes after 15 minutes](../roles/users/README.md#idle-shells-close), and nothing on your workstation needs the vault password stored on disk ([MULTI_ADMIN.md: The vault password](../MULTI_ADMIN.md#the-vault-password)).

## SSH keys

**Why.** Your SSH key is how the server knows it is you. A copy of it, with its passphrase, is half of your login; a key shared by several people makes every login anonymous.

**What to do:**

- **One key per person, and ideally one per device,** so a lost laptop means replacing one key, not everyone's. Never share a key with a colleague; each admin lists their own.
- **Protect the private half:** on a hardware key (best), in your password manager, or in a file with a strong passphrase ([Your SSH key in the password manager](passwords-and-secrets.md#your-ssh-key-in-the-password-manager)). A key file with no passphrase is a password written on a sticky note.
- **Check the server's fingerprint** the first time you connect. SSH asks "Are you sure you want to continue connecting?" with a fingerprint: compare it with the one the provider's console or a colleague shows you. Answering *yes* blindly lets a machine in between pretend to be your server. A warning later that the host key has *changed* means stop and find out why ([ssh: host keys](../roles/ssh/README.md#proving-the-server-is-the-server-host-keys)).
- **Never forward your agent** (`ssh -A`); use `ProxyJump` to reach one host through another.
- **Replace a key you suspect,** and list the new one in your `admin_users` entry ([Replacing a secret](passwords-and-secrets.md#replacing-a-secret)).

## Least privilege

**Why.** Every right someone has is a right an attacker gets if they take over that person's account, or that a mistake can use. An account that can do only its job limits both.

**What to do:**

- **Give the smallest role that does the job.** Someone who looks after one website is a project-admin of that project, not a superuser ([users: Two kinds of administrator](../roles/users/README.md#two-kinds-of-administrator)). A developer needs no account on the server at all.
- **Widen access when a need comes up, not in advance,** and narrow it again when the need is over.
- **Use your everyday account for everyday things.** Become root (`sudo`) for the one command that needs it, not for a whole session.
- **Review who has access** every month ([The routine](running-a-server.md#the-routine)): is everyone in `admin_users` still around, and do they still need what they have?
- **The same goes for outside accounts:** give a colleague their own login at the provider with the role they need, rather than sharing the owner's login; create API tokens limited to what the tool needs.

**Where the playbook helps:** nobody logs in as root, each project runs as its own unprivileged account, and project-admins' sudo rights reach their own projects only.

## Backups you have restored

**Why.** Disks fail, people delete the wrong directory, and ransomware encrypts what it finds, backups included if it can reach them. A backup protects you only if it is somewhere the disaster cannot reach, and you know it restores.

**What to do:**

- **Follow the 3-2-1 rule:** three copies of your data, on two different kinds of storage, one of them in another place. The server, the backup server, and an offsite copy make three.
- **Keep one copy the server cannot delete.** An intruder with root can delete whatever the server is allowed to delete. This playbook's backups go to an [append-only repository](../roles/backup/README.md#append-only-repositories): the server adds snapshots but cannot remove them.
- **Restore something regularly** to a spare directory, and once a year rebuild a whole server from its backup and your deployment repository ([backup: Testing a restore](../roles/backup/README.md#testing-a-restore)). A backup nobody has restored is a hope, not a backup.
- **Keep the backup's password apart from the backup.** It is in the vault; the vault password is in your password manager, which has a backup of its own ([Passwords and shared secrets](passwords-and-secrets.md#choosing-one)).

## When something looks wrong

**Why.** What you do in the first hour after noticing a break-in decides whether you find out how it happened. Rebooting, deleting the suspicious file or reinstalling at once feels like fixing it, but it destroys the evidence of how they got in, and without that they can get in again the same way.

**What to do:**

1. **Stay calm and write things down:** the time, what you saw, what you did. Every step, as you take it.
2. **Tell someone:** another superuser, and whoever you agreed would be told (the organisation's owner, a customer). Decide together; one person alone at 3 a.m. makes mistakes.
3. **Do not wipe, reboot or "clean up" yet.** If the server is attacking others or leaking data, cut it off instead: the provider's console can disconnect its network, or take a snapshot of the disk, which keeps the evidence.
4. **Look, without changing:** who is logged in (`who`, `last`), what runs (`ps aux`, `ss -tlnp`), what the audit log and the remote log collector recorded. The copies on the collector are the ones an intruder could not edit ([logging](../roles/logging/README.md)).
5. **Replace the secrets** the server held or could read ([When someone leaves](passwords-and-secrets.md#when-someone-leaves) lists which, and the order).
6. **Rebuild rather than repair.** Once someone had root, you can no longer trust anything on that server. Build a new one from the golden image and the deployment repository ([MULTI_ADMIN.md: Golden images](../MULTI_ADMIN.md#golden-images-and-new-nodes)), restore the data from a backup made before the break-in, and close the way they came in.
7. **Afterwards, write up what happened** and what you will change, without blame: the aim is the next fix, not a culprit.

Agree now, before anything happens, who is told and how to reach them, and write it where everyone can find it offline ([below](#when-the-one-person-is-unreachable)).

## Reviewing changes

**Why.** Most outages are caused by a change: a typo in a setting, a firewall rule that locks everyone out. A second pair of eyes catches most of them, and a record of each change tells you what to undo.

**What to do:**

- **Change the servers only through the deployment repository:** a branch, a pull request, a review by another superuser, then the run ([MULTI_ADMIN.md: Pull request conventions](../MULTI_ADMIN.md#pull-request-conventions)). Protect the main branch so nobody merges alone ([Branch protection](../MULTI_ADMIN.md#branch-protection)).
- **As a reviewer,** read the diff, not the description: what does this actually change, on which hosts, and can someone still log in afterwards? Ask for the dry run's output (`--check --diff`).
- **Never commit a secret in the clear,** even for a moment: git keeps every version. Secrets go in the vault. If one slipped in, [replace it](passwords-and-secrets.md#replacing-a-secret) first, then clean up.
- **Fix drift, don't live with it.** A change made by hand on a server is undone by the next run; the weekly dry run shows it ([Detecting and correcting drift](../MULTI_ADMIN.md#detecting-and-correcting-drift)). When a change is urgent, make it in the repository anyway, and review it afterwards ([Urgent changes](../MULTI_ADMIN.md#urgent-changes)).

## Alerts worth reading

**Why.** An alert that arrives every day and never needs anything is soon ignored, and then so is the one that matters. Alerts stay useful only while each one means something.

**What to do:**

- **Act on every alert, or change it.** Each one should end in one of three ways: you did what it asked, you fixed its cause so it stops, or you decided it is not worth an email and lowered it. Never just delete it.
- **Read the digests** once a day or once a week, as they are meant to be read: look for what is new or unusual ([The routine](running-a-server.md#the-routine)).
- **Send each alert to the person who can act on it.** A project's alerts go to its project-admins; `alert_level` in each admin's entry chooses the lowest severity they are emailed, and [alert groups](../roles/mail_relay/README.md#how-alerts-leave-the-host) send alerts to people who are not admins.
- **Test the path now and then** with a test alert ([mail_relay: Check it yourself](../roles/mail_relay/README.md#check-it-yourself)): silence can mean all is well, or that no mail gets out.

## When the one person is unreachable

**Why.** Many small teams have one person who holds the registrar login, the provider's recovery codes or the vault password. When that person is ill, on holiday or gone, nobody can renew the domain or get back into the server, and an expired domain or a lost account can end a project as surely as an attack.

**What to do:**

- **Share every team secret with at least two people,** in the team's shared collection ([Organising it](passwords-and-secrets.md#organising-it)), and check once a year that both can really open it.
- **Give a second person their own access** to the provider, the registrar and the git host, as an owner or administrator, not the first person's login.
- **Keep a "break glass" sheet,** printed and sealed, or in a safe: how to open the password manager in an emergency (its emergency-access feature, or the main passphrase), who to call at the provider, and where the recovery codes are. Update it when any of them changes.
- **Write down how things are set up** in the deployment repository: which hosts exist, what each runs, where the backups are. The playbook's settings already say most of it; a short README beside them says the rest.
- **Plan for yourself leaving too:** the steps in [When someone leaves](passwords-and-secrets.md#when-someone-leaves) work best when everything was already shared properly.
