# If you've always done it another way

If you have run servers before, some of this playbook will feel slower than what you are used to: a code at every login, no root, changes through git. This page puts the habits side by side with what replaces them, and shows what each extra step buys, from attacks that really happened. Words you may not know are in the [glossary](glossary.md).

## Habits, and what replaces them

<details>
<summary>Two ways to change a server</summary>

Two ways to change a server. By hand: you log in and edit a file; it works on that one server, nobody else knows why it changed, and the next run of the playbook puts the file back. Through the playbook: you change settings.yml in your deployment repository; a second admin reviews the change; the playbook checks it and applies it; every server gets the same, and the next run keeps it.

</details>

![Two ways to change a server](diagrams/two-ways.svg)

Most rows below follow from this picture: the server's configuration lives in git, and the server follows it. A change made by hand is not lost to carelessness; it is undone on purpose, because nobody reviewed it and no other server has it.

| You may be used to | Here | Why it is worth the extra step |
|---|---|---|
| `ssh root@server` with a password | Your own account, an SSH key and a one-time code, then `sudo` | A password can be guessed, and a shared root login names nobody. Here a stolen password opens nothing, and every root command carries your name. |
| One admin account that everyone shares | One account each, in `admin_users` | When someone leaves, one change closes their access and nobody else's, and the records still say who did what ([users](../roles/users/README.md#one-person-one-account)). |
| Editing a file on the server (`nano /etc/ssh/sshd_config`) | Change `settings.yml`, have it reviewed, run the playbook | The next run puts a hand-edited file back. A change in git is explained, reviewed, applied to every server alike, and checked first: a broken `sshd_config` is refused before it can lock anyone out. |
| `ufw allow 8080` | The port in its project's `public_ports` | A rule added by hand stays after its reason is gone, and nobody remembers why it is there. A listed port opens with its project and closes when the project goes ([firewall](../roles/firewall/README.md#public-port-allowlist)). |
| Joining the `docker` group, or `sudo docker …` for everything | Each project in its own account; `project-logs`, `sudo -u ct-<project> podman …` | Control of a root Docker daemon is control of the host: [Docker's own documentation 🡽](https://docs.docker.com/engine/security/) says only trusted users should have it. A rootless project that is broken into is one ordinary account ([projects](../roles/projects/README.md#why-rootless)). |
| Copying files over and running `docker compose up -d` | A git repository per project, which the host fetches | Every version is in git. Updates arrive without anyone logging in, a backup comes first, and a version that turns unhealthy is rolled back by itself ([projects](../roles/projects/README.md#updates-and-rollback)). |
| `apt upgrade` when you remember | Security updates every night; [`emergency-patch.yml`](security-updates.md#when-a-vulnerability-is-announced) for an urgent one, on every host at once | A fix only protects a host that has installed it, and attacks start soon after a flaw is published. |
| `setenforce 0` when something will not start | SELinux or AppArmor always enforcing; the playbook sets what each service needs | It is the wall that still stands when a service running as root is broken into ([base](../roles/base/README.md#selinux-or-apparmor-always-enforcing)). |
| `privileged: true` when a container wants a device | The device listed in the project's entry, for that service alone | A privileged container gets every device the account can open, without its seccomp filter or SELinux and AppArmor confinement ([projects](../roles/projects/README.md#host-devices)). |
| Backups on the same server, or a copy now and then | Encrypted backups off the server every night, append-only where the backup server allows it, and a restore tested | Ransomware looks for the backups it can reach and destroys them first ([backup](../roles/backup/README.md#append-only-repositories)). |
| Logging in to each server to read its logs | Logs copied off the server; alerts by email | An intruder's first step is to clean the logs of the server they broke into. A copy elsewhere keeps the record ([logging](../roles/logging/README.md)). |

Where a step costs more than it is worth to you, each role's README ends with its **Trade-offs**: what each setting gives up, and how to relax it safely. The [profiles](../README.md#quick-start) make those choices for three common situations.

## What the friction buys

Each of these happened, to servers run by people who meant well.

- **A login flaw in OpenSSH, 2024 ("regreSSHion").** Anyone who could reach SSH could become root on a Linux server with a recent OpenSSH, without logging in. It took about 10,000 attempts, some 6 to 8 hours on Debian 12 ([Qualys's advisory 🡽](https://www.qualys.com/2024/07/01/cve-2024-6387/regresshion.txt)). *What helps here:* SSH reachable only over a VPN, a knock or an onion service cannot be attempted at all; rate limits slow every attempt; nightly updates install the fix.
- **A backdoor in xz, 2024.** A compression library that sshd loads on some distributions had a backdoor in its upstream release. It was caught because logins grew slower, before most stable distributions shipped it ([the report 🡽](https://www.openwall.com/lists/oss-security/2024/03/29/4)). *What helps here:* stable distributions; this repository waits 7 days before it pins a new release ([why](security-updates.md#how-fast)); SSH that the internet cannot reach.
- **Log4Shell, 2021.** A Java logging library ran code from any server named in the text it logged: "An attacker who can control log messages or log message parameters can execute arbitrary code loaded from LDAP servers" ([Apache 🡽](https://logging.apache.org/security.html)). *What helps here:* a project may connect out only where its entry allows, so it cannot fetch the attacker's code ([projects](../roles/projects/README.md#firewall)); the WAF refuses many such requests before they reach the application.
- **Mirai, 2016.** A botnet took over devices across the internet with "a short list of 62 common default usernames and passwords" ([CISA 🡽](https://www.cisa.gov/news-events/alerts/2016/10/14/heightened-ddos-threat-posed-mirai-and-other-botnets)). *What helps here:* no password is accepted at all, only a key and a code.
- **Ransomware**, every year: "many ransomware variants attempt to find and subsequently delete or encrypt accessible backups" ([CISA 🡽](https://www.cisa.gov/stopransomware/ransomware-guide)). *What helps here:* encrypted backups off the server, which an append-only backup server will not let the host delete, and a restore you have tested.

A code at each login costs seconds, and a reviewed change minutes. One of these incidents costs days of work, your users' data, and their trust.
