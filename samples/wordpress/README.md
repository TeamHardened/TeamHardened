<p align="center">
  <img src="https://raw.githubusercontent.com/homarr-labs/dashboard-icons/main/svg/wordpress.svg" alt="WordPress logo" width="96" height="96" />
</p>

<h1 align="center">WordPress</h1>

<p align="center">A hardened WordPress site, with its BunkerWeb template</p>

<p align="center">
  <img src="https://img.shields.io/badge/BunkerWeb-1.6.20-0b5577?labelColor=1d6f93&style=flat" alt="BunkerWeb 1.6.20" />
  <img src="https://img.shields.io/badge/OWASP_CRS-4-0b5577?labelColor=1d6f93&style=flat" alt="OWASP CRS 4" />
</p>

<p align="center">
  <a href="../README.md">All samples</a> ·
  <a href="#prerequisites">Prerequisites</a> ·
  <a href="#install">Install</a> ·
  <a href="#settings">Settings</a> ·
  <a href="#files">Files</a> ·
  <a href="#validation">Validation</a>
</p>

[WordPress 🡽](https://wordpress.org/) and its MariaDB database, hardened, as a Compose project, together with the BunkerWeb template for its site. It is the first project of the [example profiles](../../inventories/profiles/), and what the first run offers on a host with no projects. On a host this playbook provisions it runs rootless, behind the [BunkerWeb WAF](../../roles/bunkerweb/README.md), with a free Let's Encrypt certificate, and nothing needs preparing beyond its host name. The directory is also a template in the format of [BunkerWeb's community templates 🡽](https://github.com/bunkerity/bunkerweb-templates), so its WAF settings import into any BunkerWeb.

A host can make a container safe to run (its own unprivileged account, the WAF in front, no route around it). The host can't make the application inside it safe to reach. This sample shows the second half: the changes WordPress itself needs, each one explained where it is made.

## At a glance

| Fact        | Value                         |
| ----------- | ----------------------------- |
| Template id | `wordpress`                   |
| Tested with | BunkerWeb 1.6.20, OWASP CRS 4 |
| Configs     | 0                             |
| Upstream    | `http://wordpress`            |

## Prerequisites

- A host this playbook provisions, with `container_platform: podman` (the default) or `docker`. Or any Docker or Podman host with a BunkerWeb of its own ([elsewhere](#with-bunkerweb-elsewhere)).
- A DNS name for the site (`blog.example.com`), with an **A record pointing at the host's public address**. Let's Encrypt checks it before it issues the certificate.
- A superuser in `admin_users` with an email: they become the site's administrator.

## Install

### With the host playbook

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

The host reads [template.json](template.json) with every update, under the same rules as a project's labels ([projects role](../../roles/projects/README.md#waf-settings-from-the-projects-template)). Its host name and upstream come from the entry above, never from the template. To use another sample or your own repository instead, replace the entry ([the entry, explained](../../roles/common/defaults/main/projects.yml#L151 "§doc projects.wordpress-sample")).

### Why it is installed for you

A new WordPress site lets **whoever opens it first** create its admin account. Bots watch for new sites, for example from the public certificate logs that list every certificate Let's Encrypt issues, and claim them within minutes. They then upload a plugin that gives them a shell on the server.

So the playbook completes the installer as soon as the site runs, before the first run ends ([the task](../../roles/projects/tasks/samples.yml#L7 "§doc projects.wordpress-install")). [install.php](install.php) runs inside the container as the project's own account, and calls WordPress's own installer. Your account gets a random password that the host generated, and nothing is ever typed or sent over the network.

### Making it your own

The sample's files come from the playbook and are copied over on every run, so edits on the server don't last. To change them, copy this directory into a Git repository of your own, then replace `repo: samples/wordpress` with its URL in the entry. The host then follows your repository's commits, checked and rolled back like any project's ([projects role](../../roles/projects/README.md)).

### With BunkerWeb elsewhere

The same files run on any Docker or Podman host:

1. **Start WordPress.** Put a random password in `db_password.txt` and `admin_password.txt` (never committed: `.gitignore`), then run `docker compose up -d`. The site is on `http://127.0.0.1:20001/`. Finish its installer straight away, or run `install.php` the way the playbook does.
2. **Import the template.** Follow the community templates' [installation guide 🡽](https://github.com/bunkerity/bunkerweb-templates#install) for the web UI or a plugin bundle.
3. **Adjust the domains.** Set `SERVER_NAME` to the site's host name, and `REVERSE_PROXY_HOST` to where BunkerWeb reaches WordPress: `http://wordpress` on the same Compose network, `http://127.0.0.1:20001` from the same host.
4. **Save**, then assign the template to the site.

## Settings

[template.json](template.json) gives the site these BunkerWeb settings, on top of the WAF's defaults (on a provisioned host, [the host's](../../roles/common/defaults/main/waf.yml)):

- `REDIRECT_HTTP_TO_HTTPS` (`yes`): plain HTTP on port 80 is redirected to HTTPS, so no login or session cookie ever crosses the network unencrypted. Let's Encrypt's own challenge on port 80 still gets through.
- `LIMIT_REQ_URL_1` and `LIMIT_REQ_RATE_1` (`^/wp-login.php$`, `1r/s`): one login attempt a second per address, where passwords are guessed. The site's other URLs keep the WAF's generous default.
- `LIMIT_REQ_URL_2` and `LIMIT_REQ_RATE_2` (`^/xmlrpc.php$`, `1r/s`): the same for XML-RPC, which Apache refuses anyway ([apache/hardening.conf](apache/hardening.conf)). The limit still applies if you allow it again.
- `SERVER_NAME`, `USE_REVERSE_PROXY`, `REVERSE_PROXY_HOST`, `REVERSE_PROXY_URL` and `AUTO_LETS_ENCRYPT` are placeholders for a BunkerWeb elsewhere. A provisioned host ignores them: the `projects` entry names the site and its upstream, and the host decides certificates.

## Files

- `template.json` – the BunkerWeb template: the site's settings, and the steps BunkerWeb's web UI shows.
- `docker-compose.yml` – WordPress and MariaDB, each with only the privileges it needs.
- `apache/hardening.conf`, `php/hardening.ini` – Apache and PHP settings, mounted read-only.
- `mu-plugins/hardening.php` – a must-use plugin that the dashboard can't switch off.
- `install.php` – completes WordPress's installer, run by the playbook ([why](#why-it-is-installed-for-you)).
- `mariadb/root-socket.sql` – run once when the database is created: MariaDB's root gets no password, only a login from inside the container.
- `set-db-password.sh` – gives the database user a replaced `db_password` ([how](#replacing-the-database-password)).
- `.gitignore` – keeps the password files of a run elsewhere out of Git.

### What is hardened, and why

| Where | What | What it stops |
|---|---|---|
| [docker-compose.yml](docker-compose.yml) | every capability dropped except the few each container needs | an attacker inside a container using Linux privileges it never needed |
| [docker-compose.yml](docker-compose.yml) | the database's image read-only | a compromised database replacing its own programs |
| [mariadb/root-socket.sql](mariadb/root-socket.sql) | no password for MariaDB's root, only a login from root inside its container | a root password read from a log or a file opening the database |
| [docker-compose.yml](docker-compose.yml) | memory and process limits | a runaway request or a fork bomb starving the host's other projects |
| [docker-compose.yml](docker-compose.yml) | no theme or plugin editor (`DISALLOW_FILE_EDIT`), admin only over HTTPS | a stolen admin login being turned into PHP code from the dashboard |
| [template.json](template.json) | plain HTTP redirected to HTTPS, logins throttled, by the WAF | logins and session cookies read or changed on the network; password guessing |
| [apache/hardening.conf](apache/hardening.conf) | no PHP runs from `wp-content/uploads` | an uploaded `photo.php` being run: the most common way into a WordPress site |
| [apache/hardening.conf](apache/hardening.conf) | XML-RPC refused | hundreds of password guesses per request, and pingback attacks on others |
| [apache/hardening.conf](apache/hardening.conf), [php/hardening.ini](php/hardening.ini) | no version numbers, no errors in pages | scanners learning which known vulnerabilities to try |
| [php/hardening.ini](php/hardening.ini) | session cookies HTTPS-only, out of JavaScript's reach | stolen sessions through cross-site scripting or plain HTTP |
| [mu-plugins/hardening.php](mu-plugins/hardening.php) | account names hidden from visitors, one message for every failed login | guessing logins, half of which is the account's name |

The settings files are mounted read-only, so neither WordPress nor a plugin can change them.

### How it fits together

- **`db`, MariaDB 11.8 LTS,** keeps the content in the volume `db_data`. It publishes no port, so only WordPress, on the project's own network, can reach it. Its root has no password at all: [mariadb/root-socket.sql](mariadb/root-socket.sql) leaves it only a login from root inside the container, which only the project's own account can open. A password could leak, as the image's random one would, printed in the container's log.
- **`wordpress`, Apache and PHP,** keeps uploads, plugins and themes in the volume `wp_data`. It is published on `127.0.0.1:20001` only, where the firewall lets nothing but the WAF connect.
- **The passwords are Compose secrets, `db_password` and `admin_password`.** The entry's `secrets:` list has the host generate each once and hand it to the containers at `/run/secrets/<name>` ([projects role](../../roles/projects/README.md#generated-secrets)). WordPress keeps only a hash of the admin password: change it in your profile, and the generated file no longer opens the site.
- **Volumes and secrets are backed up together** when backups are on ([backup](../../roles/backup/README.md)), and a fresh snapshot is taken before every update.
- **Updates** come three ways. The host pulls new `wordpress:7-apache` and `mariadb:11.8` images, checks the site's health, and rolls back an update that fails ([projects role](../../roles/projects/README.md#updates-and-rollback)). WordPress updates its own core files and plugins in `wp_data`: the image only installs them on first start. A newer playbook brings newer versions of these files, and the site restarts to read them.

## Replacing the database password

A password that was seen is replaced ([why](../../roles/users/README.md#a-secret-that-was-seen-is-replaced)). `db_password` has two copies, though: the file, and the one MariaDB keeps for its `wordpress` user, set from the file only when the database was created. A new file alone locks WordPress out, so the database gets the new value too, then the site restarts. As the project's admin, on the host:

```sh
S=/var/lib/project-accounts/ct-wordpress/project-secrets
sudo -u ct-wordpress put-secret --generate $S/db_password
sudo -u ct-wordpress podman exec -i -u root wordpress-db-1 sh -s < /srv/projects/wordpress/set-db-password.sh
sudo systemctl restart project-wordpress.service
```

`put-secret` makes a new password without showing it ([users role](../../roles/users/README.md#putting-a-secret-in-place)), and the containers see the new file at once. [set-db-password.sh](set-db-password.sh) runs inside the database's container, as its root, and gives the `wordpress` user the new value, which never appears in a command line. Between the two commands WordPress cannot reach its database; the restart starts every connection afresh. With `container_platform: docker`, write `docker` for `podman`. A project with another name changes `wordpress` in the account, the path, the container and the service.

`admin_password` is simpler: it is only where WordPress's first account starts. Change that password in your WordPress profile, and the file no longer opens the site.

## Validation

Run `jq . template.json` to confirm the template is valid JSON before importing it. On a provisioned host, `curl -sI http://blog.example.com/` answers with a redirect to `https://`, and `sudo waf-log wordpress -f` shows the WAF's answers live while you log in.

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

In your own copy of the sample, the same exclusion can instead go into the template, as a file under `configs/modsec-crs/` listed in `template.json`. The bunkerweb README explains exclusions, and the Core Rule Set's WordPress exclusion plugin, which a superuser can turn on for every WordPress site ([false positives](../../roles/bunkerweb/README.md#sites)).

---

<p align="center">
  <a href="../README.md">All samples</a>
</p>
