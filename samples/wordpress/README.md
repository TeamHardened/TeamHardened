# WordPress — a hardened sample project

A hardened sample project: [WordPress 🡽](https://wordpress.org/) and its MariaDB database, shipped with the playbook. It is the first project of the [example profiles](../../inventories/profiles/), and what the first run offers on a host with no projects. It runs rootless, behind the [BunkerWeb WAF](../../roles/bunkerweb/README.md), with a free Let's Encrypt certificate. Nothing needs preparing beyond its host name.

A host can make a container safe to run (its own unprivileged account, the WAF in front, no route around it). The host can't make the application inside it safe to reach. This sample shows the second half: the changes WordPress itself needs, each one explained where it is made.

## What you need

- A host this playbook provisions, with `container_platform: podman` (the default) or `docker`.
- A DNS name for the site (`blog.example.com`), with an **A record pointing at the host's public address**. Let's Encrypt checks it before it issues the certificate.
- A superuser in `admin_users` with an email: they become the site's administrator.

## Set it up

1. **Point the DNS name at the server**, then run the playbook. The site is this `projects` entry, which comes one of two ways:
   - **From a profile:** its `settings.yml` already lists it, with the placeholder host name `www.example.com`. The first run asks for the real one and writes it there.
   - **From the first run's offer**, on a host with no projects: give the host name, then press Enter for the sample. The run saves the entry in `group_vars/all/prompted.yml`.

   ```yaml
   projects:
     - name: wordpress
       repo: samples/wordpress      # these files, from the playbook
       secrets: [db_password, admin_password]
       egress_ports:
         - {port: 443, proto: tcp, dest: any, comment: "HTTPS: WordPress updates, plugins, themes"}
       waf:
         server_names: [blog.example.com]
         upstream_port: 20001
   ```

2. **Log in.** The run ends by naming the file with your password. Read it with `sudo cat`, keep it in your password manager, and log in at `https://blog.example.com/wp-admin/` with your own user name.

To use another sample or your own repository instead, replace the entry ([the entry, explained](../../roles/common/defaults/main/projects.yml#L135 "§doc projects.wordpress-sample")).

## Why it is installed for you

A new WordPress site lets **whoever opens it first** create its admin account. Bots watch for new sites, for example from the public certificate logs that list every certificate Let's Encrypt issues, and claim them within minutes. They then upload a plugin that gives them a shell on the server.

So the playbook completes the installer as soon as the site runs, before the first run ends ([the task](../../roles/projects/tasks/samples.yml#L7 "§doc projects.wordpress-install")). [install.php](install.php) runs inside the container as the project's own account, and calls WordPress's own installer. Your account gets a random password that the host generated, and nothing is ever typed or sent over the network.

## What is hardened, and why

| Where | What | What it stops |
|---|---|---|
| [docker-compose.yml](docker-compose.yml) | every capability dropped except the few each container needs | an attacker inside a container using Linux privileges it never needed |
| [docker-compose.yml](docker-compose.yml) | the database's image read-only | a compromised database replacing its own programs |
| [docker-compose.yml](docker-compose.yml) | memory and process limits | a runaway request or a fork bomb starving the host's other projects |
| [docker-compose.yml](docker-compose.yml) | no theme or plugin editor (`DISALLOW_FILE_EDIT`), admin only over HTTPS | a stolen admin login being turned into PHP code from the dashboard |
| [docker-compose.yml](docker-compose.yml) | plain HTTP redirected to HTTPS, by the WAF (a label) | logins and session cookies read or changed on the network |
| [apache/hardening.conf](apache/hardening.conf) | no PHP runs from `wp-content/uploads` | an uploaded `photo.php` being run: the most common way into a WordPress site |
| [apache/hardening.conf](apache/hardening.conf) | XML-RPC refused | hundreds of password guesses per request, and pingback attacks on others |
| [apache/hardening.conf](apache/hardening.conf), [php/hardening.ini](php/hardening.ini) | no version numbers, no errors in pages | scanners learning which known vulnerabilities to try |
| [php/hardening.ini](php/hardening.ini) | session cookies HTTPS-only, out of JavaScript's reach | stolen sessions through cross-site scripting or plain HTTP |
| [mu-plugins/hardening.php](mu-plugins/hardening.php) | account names hidden from visitors, one message for every failed login | guessing logins, half of which is the account's name |

The settings files are mounted read-only, so neither WordPress nor a plugin can change them. The plugin is a "must-use" plugin, which the dashboard can't switch off.

## How it fits together

- **`db`, MariaDB 11.8 LTS,** keeps the content in the volume `db_data`. It publishes no port, so only WordPress, on the project's own network, can reach it. Its root password is random and never stored, because nothing needs it.
- **`wordpress`, Apache and PHP,** keeps uploads, plugins and themes in the volume `wp_data`. It is published on `127.0.0.1:20001` only, where the firewall lets nothing but the WAF connect.
- **The passwords are Compose secrets, `db_password` and `admin_password`.** The entry's `secrets:` list has the host generate each once and hand it to the containers at `/run/secrets/<name>` ([projects role](../../roles/projects/README.md#generated-secrets)). WordPress keeps only a hash of the admin password: change it in your profile, and the generated file no longer opens the site.
- **Volumes and secrets are backed up together** when backups are on ([backup](../../roles/backup/README.md)), and a fresh snapshot is taken before every update.
- **Updates** come three ways. The host pulls new `wordpress:7-apache` and `mariadb:11.8` images, checks the site's health, and rolls back an update that fails ([projects role](../../roles/projects/README.md#updates-and-rollback)). WordPress updates its own core files and plugins in `wp_data`: the image only installs them on first start. A newer playbook brings newer versions of these files, and the site restarts to read them.

## When the WAF blocks something WordPress needs

The Core Rule Set sometimes blocks legitimate WordPress requests, most often when saving a post that contains code or SQL-like text, or in a page builder's editor. The 403 page shows a Request ID: `sudo waf-log <project> --request <Request ID>` says why that request was refused and what to change, and `sudo waf-unban <project> <address>` lifts a ban ([the whole walkthrough](../../roles/bunkerweb/README.md#when-the-waf-blocks-someone-it-should-not)). For a ModSecurity rule, exclude that rule for that path in the entry's `waf.settings`:

```yaml
       waf:
         server_names: [blog.example.com]
         upstream_port: 20001
         settings:
           CUSTOM_CONF_MODSEC_wpadmin: >-
             SecRule REQUEST_FILENAME "@beginsWith /wp-admin/post.php"
             "id:1000001,phase:1,pass,nolog,ctl:ruleRemoveById=941160"
```

The bunkerweb README explains this, and the Core Rule Set's WordPress exclusion plugin, which a superuser can turn on for every WordPress site ([false positives](../../roles/bunkerweb/README.md#sites)).

## Making it your own

The sample's files come from the playbook and are copied over on every run, so edits on the server don't last. To change them, copy this directory into a Git repository of your own, then replace `repo: samples/wordpress` with its URL in the entry. The host then follows your repository's commits, checked and rolled back like any project's ([projects role](../../roles/projects/README.md)).

## Running it elsewhere

The same files run on any Docker or Podman host. Put a random password in `db_password.txt` and `admin_password.txt` (never committed: `.gitignore`), then run `docker compose up -d`. The site is then on `http://127.0.0.1:20001/`, behind whatever proxy that host uses. Finish its installer straight away, or run `install.php` the way the playbook does.
