# Running a server: the first day, and every week after

What looking after a server provisioned by this playbook involves: what to set up before the first run, how to prove it works, the routine that follows, and how to share the work with other admins. [Habits that keep a server safe](security-habits.md) covers the precautions around it, for you and your workstation. Words you may not know are in the [glossary](glossary.md).

## Setting it up

<details>
<summary>Setting up a server, step by step</summary>

Setting up a server takes six steps, in order. One: accounts, each with two-factor login: the hosting provider, the domain registrar and the mail relay that sends alerts. Two: your workstation, with an SSH key, Ansible, a password manager and an authenticator app. Three: the first run, as the provider's account, which asks for what it needs and creates your deployment directory. Four: each admin's first login, which sets up their one-time code and, for superusers, a sudo password. Five: proof that it works: a test alert reaches you, and a file comes back from a backup. Six: from then on, the routine: runs as your own account, after pulling a new version and reading the changelog.

</details>

![Setting up a server, step by step](diagrams/setup-steps.svg)

**1. The accounts come first.** A server is only as safe as the accounts that control it from outside. Whoever gets into your hosting provider's account can open a root console or delete the server; whoever gets into your registrar's can send your visitors and your email somewhere else. None of this playbook's hardening reaches those accounts, so protect them before the server:

| Account | Why it matters | Turn on |
|---|---|---|
| Hosting provider | its console is root on your server, and your way back in when SSH fails | two-factor login; its recovery codes in your password manager |
| Domain registrar | decides where your name, and its email, points | two-factor login, the transfer lock, auto-renew, DNSSEC where offered |
| Mail relay | sends every alert | a password used for this server alone |
| The inbox alerts go to | how you hear anything at all | two-factor login |
| Git host for your deployment directory | holds your settings and the encrypted vault | two-factor login, a private repository, [branch protection](../MULTI_ADMIN.md#branch-protection) |

[Tools that help](tools.md) suggests apps and registrars for each.

**2. Your workstation** needs Ansible ([the README's prerequisites](../README.md#requirements)), a password manager for the vault password and the recovery codes, an authenticator app for the one-time codes ([Passwords and shared secrets](passwords-and-secrets.md) helps you choose and organise them), and an SSH key: `ssh-keygen -t ed25519`, or better, one held on a hardware key (`ssh-keygen -t ed25519-sk`), which malware on the laptop cannot copy.

**3. The first run** is one command, in the [quick start](../README.md#quick-start). It asks for what it needs and writes your deployment directory, which goes into the private repository.

**4. Each admin logs in once** (`ssh -t <name>@<server>`) to scan the one-time code into their app and, for superusers, set a sudo password. Until then, for a few days, their key alone lets them in, and only to do this ([why](../roles/ssh/README.md#enrolling-the-one-moment-the-key-is-enough)).

**5. Prove it works before you rely on it.** Send yourself a test alert ([mail_relay: Check it yourself](../roles/mail_relay/README.md#check-it-yourself)). Turn on [backups](../roles/backup/README.md) and restore one file: a backup nobody restored is a hope, not a backup.

## The routine

<details>
<summary>A server's routine</summary>

A server's routine, by how often each task comes. On each alert: read its summary; most say what to do, such as reboot, restart a service or look at a login. Every week: read the digests of logins, bans and scans, and make a dry run, whose diff shows anything that drifted. Every month: pull the playbook, read the changelog since your last run, make a dry run and then the run, and check who has access. Every three months: restore a backup to prove it works, replace the secrets that are due, and check that your recovery codes still work. Every year: renew the domain, check each distribution's end of life, and read your profile again: are its threats still yours?

</details>

![A server's routine](diagrams/server-routine.svg)

The server does the daily work itself: it installs security updates every night, checks its files against their fingerprints (AIDE) every night, and scans for rootkits and malware every week. What is left for a person:

- **Alerts.** Each email is a summary, with the ID of its full report, which stays on the server (`project-help` shows where). Most say what to do. *Reboot needed* means a kernel update is waiting; *Services still run replaced code* names what to restart. [Keeping up with security fixes](security-updates.md#routine) lists the rest, and what to do when a vulnerability makes the news.
- **Digests.** One email a day summarises the logs (Logwatch); bans and detections come as digests instead of one email each. Skim them for what is new: a login from a country you have never been to, a ban list ten times longer than usual.
- **A dry run** (`ansible-playbook playbook.yml -i inventories/production --check --diff --ask-vault-pass`) shows what the next run would change. On a server nobody touched, it shows nothing; anything else is drift: a change made by hand, which the run would undo ([MULTI_ADMIN.md](../MULTI_ADMIN.md#detecting-and-correcting-drift)).
- **Updating the playbook.** `git pull`, then read [CHANGELOG.md](../CHANGELOG.md) from the date of your last run: entries marked ⚠️ need a step from you first. Then the dry run, then the run.
- **Who has access.** Read `admin_users` in your settings: is everyone listed still around, and still needs what they have? Someone who left gets a `suspended` date ([users: Suspending an admin](../roles/users/README.md#suspending-an-admin-who-leaves)).
- **A restore**, now and then, to a spare directory ([backup: Testing a restore](../roles/backup/README.md#testing-a-restore)).

## Sharing the work

<details>
<summary>Who does what on a server</summary>

Three kinds of people change a server, each by their own path. A superuser, with full sudo behind their own password, proposes a change to the deployment repository (settings.yml) as a pull request, which a second superuser reviews; once merged, ansible-playbook, run as that superuser, applies it to the whole host, every root command recorded under their name. A project-admin, named in a project's project_admins, logs in with their key and one-time code and reaches their own projects only, through scoped sudo commands: logs, restart, the .env file, updating now, the WAF's log and unbans. A developer needs no account on the host: they push to the project's repository, and the host fetches each new commit, checks it, backs the project up, applies it, and rolls it back if its health check fails. Every alert goes to the security list, and a project's own alerts to its project-admins too.

</details>

![Who does what on a server](diagrams/who-does-what.svg)

Nobody shares an account or a password: each person has their own login, so every action has a name on it, and taking one person's access away leaves everyone else's alone.

**Another superuser** is someone you would trust with the whole server. Add them to `admin_users` with `role: superuser` ([MULTI_ADMIN.md](../MULTI_ADMIN.md#adding-an-administrator) walks through it, from their public key to their first login). With two or more, let each change go through a pull request that another superuser approves: a second pair of eyes catches the typo that would lock everyone out, and nobody can quietly change the server alone.

**A project-admin** looks after one application, such as the person who runs a club's website. Add them with `role: project-admin` and name them in that project's `project_admins`. They get its logs, restarts, configuration and alerts, and nothing else: no root, no other project, and no way to change what the project runs except through its git repository ([users: Two kinds of administrator](../roles/users/README.md#two-kinds-of-administrator)). At login, `project-help` lists their commands.

**A developer** needs no account on the server. They push to the project's repository, and the server takes each new commit with checks, a backup first, and a rollback if the new version turns unhealthy ([projects: Updates and rollback](../roles/projects/README.md#updates-and-rollback)).

Taking access away is one change: the person's `suspended` date, or their name out of `project_admins`, then a run. Their keys, groups and sudo rights go at once. The secrets they could read are replaced next ([When someone leaves](passwords-and-secrets.md#when-someone-leaves)).
