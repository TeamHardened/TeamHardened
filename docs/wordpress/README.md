# WordPress — a first website

A ready Compose project for [WordPress 🡽](https://wordpress.org/) and its MariaDB database, written for this playbook's hosts. It runs rootless and is served through the [BunkerWeb WAF](../../roles/bunkerweb/README.md) with a free Let's Encrypt certificate. Nothing in it needs changing: the database password is generated on the host, never typed or committed.

## What you need

- A host this playbook provisions, with `container_mode: compose` (the default).
- A DNS name for the site (`blog.example.com`), with an **A record pointing at the host's public address**. Let's Encrypt checks it before it issues the certificate.
- A Git repository of your own that the host can clone. The host fetches every change you push to it, so the site's configuration is reviewed and versioned like code.

## Set it up

1. **Make the repository.** Create an empty repository (on GitHub, GitLab or your own Git server), and copy this directory's `docker-compose.yml` and `.gitignore` into it:

   ```bash
   git clone https://github.com/your-org/blog.git && cd blog
   cp /path/to/this/playbook/docs/wordpress/{docker-compose.yml,.gitignore} .
   git add -A && git commit -m "WordPress" && git push
   ```

   A private repository needs credentials the host can use to clone it; a public one needs none, and holds no secret.

2. **Run the playbook.** On a host with no projects yet, the first-run prompts offer a website after the other questions. Answer with the site's host name and the repository's `https://` URL, and press Enter to accept the defaults that fit this file:

   | Prompt | Answer for this file |
   |---|---|
   | Project name | any name (`blog`); its service is `project-blog` |
   | Upstream port | `20001`, the port `docker-compose.yml` publishes on `127.0.0.1` |
   | Secrets | `db_password` |
   | Allow outbound HTTPS | `yes`, so WordPress can update itself and install plugins and themes |

   The answers are saved in `group_vars/all/z_saved.yml` and are not asked again. Without the prompts, put the same entry in `projects` in `group_vars/all/features.yml` and set `bunkerweb_enabled: true` there ([the file's header](docker-compose.yml) shows the entry).

3. **Finish in the browser.** Open `https://blog.example.com/` and complete WordPress's five-minute installer: the site's title and the first WordPress account. Do it right away, since until then anyone who opens the site first can claim it.

## How it fits together

- **`db`, MariaDB 11.8 LTS,** keeps the content in the volume `db_data`. It publishes no port, so only WordPress, on the project's own network, can reach it. Its root password is random and never stored, because nothing needs it.
- **`wordpress`, Apache and PHP,** keeps uploads, plugins and themes in the volume `wp_data`. It is published on `127.0.0.1:20001` only, where the firewall lets nothing but the WAF connect.
- **The database password is a Compose secret, `db_password`.** The projects entry's `secrets: [db_password]` has the host generate it once and hand it to both containers at `/run/secrets/db_password`. That file takes the place of the `db_password.txt` this Compose file names, which is only used when you run the file elsewhere ([projects role](../../roles/projects/README.md#generated-secrets)).
- **Volumes and the secret are backed up together** when backups are on ([backup](../../roles/backup/README.md)), and a fresh snapshot is taken before every update.
- **Updates** come the way every project's do. The host pulls new `wordpress:7-apache` and `mariadb:11.8` images and fetches new commits from your repository, then checks the site's health, and rolls back an update that fails ([projects role](../../roles/projects/README.md#updates-and-rollback)). Use WordPress's own updater for plugins and themes, since they live in `wp_data`. WordPress's core files come from the image, so the image's updates are what keep them current.

## When the WAF blocks something WordPress needs

The Core Rule Set sometimes blocks legitimate WordPress requests, most often when saving a post that contains code or SQL-like text, or in a plugin's settings. `sudo waf-log blog --blocked` shows the rule, the path and the field. Exclude that rule for that path with a label in your repository's `docker-compose.yml`, on the `wordpress` service, then push:

```yaml
    labels:
      bunkerweb.CUSTOM_CONF_MODSEC_wpadmin: >-
        SecRule REQUEST_FILENAME "@beginsWith /wp-admin/post.php"
        "id:1000001,phase:1,pass,nolog,ctl:ruleRemoveById=941160"
```

The bunkerweb README explains this, and the Core Rule Set's WordPress exclusion plugin, which a superuser can turn on for every WordPress site ([false positives](../../roles/bunkerweb/README.md#sites)).

## Running it elsewhere

The same file runs on any Docker or Podman host: put a random password in `db_password.txt` (never committed: `.gitignore`), and `docker compose up -d`. The site is then on `http://127.0.0.1:20001/`, behind whatever proxy that host uses.
