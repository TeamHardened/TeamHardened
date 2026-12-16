# REST Server Backup Target — append-only storage for restic

This directory is a Docker Compose stack that runs [restic's REST server 🡽](https://github.com/restic/rest-server) on a **separate machine** (a backup server, NAS or spare host) as the `rest:` repository for the hosts' restic backups ([backup role](../../roles/backup/README.md)).

```
Backed-up host                         Backup server
─────────────────────────────          ──────────────────────────────────
restic (backup role)                   rest-server :8000   append-only,
  encrypts locally                       one private repository per host
  → rest:http://backup-server:8000/<host>/
                                       pruner (daily)      removes old
                                         snapshots, with its own key
```

Restic encrypts everything on the host before it is sent: this server stores only ciphertext.

## Why append-only

An intruder who takes over a backed-up host has that host's backup credentials. With an ordinary target (S3, SFTP) they can delete the backups too, and ransomware does exactly that before it encrypts. This server runs **append-only**: a host can add snapshots but never delete or overwrite one ("403 Forbidden"), so the backups from before the break-in survive.

Old snapshots still have to go, or the disk fills. The hosts cannot remove them, so the **pruner** does, here, once a day: it opens each repository with a restic key of its own and applies the retention policy (`restic forget --prune`). Each host's backup role adds that key to its repository; the server never holds a host's own password.

**The trade-off:** the pruner's key opens every repository it is added to, so whoever takes over this server can read and delete those backups. Keep it a machine nothing else runs on, reachable only from the hosts it serves and your admins. Without the pruner (remove its service), the server holds no key at all, and the repositories grow until you prune them by hand.

## Prerequisites

**On the backup server:** a container engine with Compose, and port 8000 reachable from the backed-up hosts (over WireGuard or Tailscale for encrypted transit: this stack speaks plain HTTP, and the logins' passwords travel in it). On a host this playbook provisions, run it as a projects entry (the example is in [docker-compose.yml](docker-compose.yml) and [projects.yml](../../roles/common/defaults/main/projects.yml)): the playbook runs it rootless on Podman, makes the pruner's key (`secrets: [prune_password]`), and opens port 8000 to the peers (`peer_ports`).

**On each backed-up host:** the backup role, with its repository on this server ([below](#3-point-each-host-at-it)).

On a home NAS, beside the monitoring, with the NAS's snapshots and a copy away from home: [the home NAS example](../../docs/examples/home-nas.md).

## Setup

### 1. A login for each host

Each host logs in with its own name and password (`--private-repos`: a login reaches only the repository named after it). Make a password per host, and put its bcrypt hash in this repository's `htpasswd`:

```bash
cp htpasswd.example htpasswd
openssl rand -hex 24                                  # the password for host1
htpasswd -nB host1 >> htpasswd                        # asks for it; appends the hash
```

(`htpasswd` is in `apache2-utils` or `httpd-tools`; without it: `docker run --rm -it --entrypoint htpasswd restic/rest-server:0.15.0 -nB host1`.) The file holds hashes only, so it can be committed. Remove the example lines.

The password goes in the deployment's vault, for that host only (`host_vars/host1/secrets.yml`, encrypted):

```yaml
vault_backup_rest_password: "the password from openssl"
```

### 2. Start the server, and give its pruner key to the vault

As a projects entry, run the playbook for the backup server. It generates the pruner's key and starts both services. Read the key once:

```bash
sudo cat /var/lib/project-accounts/ct-rest-server-backup/project-secrets/prune_password
```

and put it in the deployment's vault (`group_vars/all/secrets.yml`), so every host's backup role adds it to its repository:

```yaml
vault_backup_prune_key_password: "the key printed above"
```

Elsewhere, create the key yourself (`openssl rand -hex 20 > prune_password.txt`) and `docker compose up -d`.

### 3. Point each host at it

In the deployment's `settings.yml`:

```yaml
backup_enabled: true
backup_restic_repo: "rest:http://100.x.x.x:8000/{{ inventory_hostname }}/"
backup_repository_append_only: true
```

The repository path is the host's login name (`backup_rest_username`, the inventory name by default). `backup_repository_append_only` tells the backup role that the host cannot prune: it adds the pruner's key and leaves its own daily prune out ([backup role](../../roles/backup/README.md#append-only-repositories)). Then run the playbook for the hosts.

## Checking it

```bash
sudo project-logs rest-server-backup -c pruner      # "host1: done", or why it skipped one
```

A repository the pruner skips ("the pruner's key is not in this repository yet") belongs to a host whose backup role has not run since `vault_backup_prune_key_password` was set.

The pruner runs at `PRUNE_AT` (05:30) in the container's time zone: the server's own on a host of this playbook, UTC under a plain Docker daemon. Its retention (`PRUNE_KEEP`) is the hosts' default; change both in [docker-compose.yml](docker-compose.yml).

## Files

```
samples/rest-server-backup/
├── docker-compose.yml    # the REST server and the pruner
├── prune.sh              # the pruner's daily run
├── htpasswd.example      # copy to htpasswd: one bcrypt line per host
└── .gitignore            # prune_password.txt (outside this playbook only)
```
