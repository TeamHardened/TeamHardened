# Role: backup

![Layer: response](../../docs/diagrams/layer-response.svg)

## In one sentence

Restic backs up the server every night, projects' data included, encrypted before it leaves the host, to a repository anywhere from S3 to a disk; and it tells you when a backup failed or stopped happening.

**Assumes:** a repository you control (a bucket, an SFTP account or a disk). **Builds on:** the base role's `host-alert` for the alerts, and the container runtime roles, whose volumes it backs up. Off by default (`backup_enabled`).

## Concepts

### Encrypted before it leaves

<details>
<summary>How a backup leaves the host</summary>

What is backed up: the project files, the container volumes (Docker’s, or each Podman project’s) and /etc, plus backup_sources; /var/log in a snapshot of its own, unless turned off. restic, on the host, deduplicates and encrypts everything before it leaves, with the password in /etc/restic, root-only and also kept in the vault. The repository (S3, B2, SFTP, a REST server or a local disk) sees only ciphertext. Timers run the backup and the prune (the retention policy) daily and a check weekly. A failed backup, prune or check, or no successful backup for 36 hours, raises an alert through host-alert. The risk to know: the host’s credentials can also delete snapshots, so root on the host can wipe the history, unless the repository is append-only (a REST server, pruned on its own side). Restore from any machine with the repository address and the password from your vault.

</details>

![How a backup leaves the host](diagrams/backup.svg)

Restic splits files into chunks, stores each distinct chunk once (so nightly backups of mostly unchanged data are small), and encrypts everything on the server before uploading it. The repository, whether a cloud bucket or someone else's server, only ever holds ciphertext. The one key to it all is the **repository password**: lose it and the backups are gone for good.

### A backup is only as good as its restore

What matters on the bad day is that the data you need is in the backup and comes back intact. So the backups include the projects' **container volumes**, where databases live; a weekly check verifies the repository, and a backup that fails, or quietly stops running, raises an alert.

### Running data and consistency

Restic copies files as they are at that moment. A database written to during the copy may not restore cleanly. Either stop the projects for the backup (`backup_stop_projects_enabled`, a short outage), or have each database dump itself to a file the backup then copies.

### The logs, a snapshot of their own

The logs (`/var/log`, the audit history included) change every night: auditd rotates its files all day long. On a host whose projects hold little, they are often most of a night's new data. So they go in a snapshot of their own, tagged `logs`, apart from the machine's, tagged `nightly`. A copy of the backups kept off site can leave them out (`restic copy --tag nightly`), and a restore of the machine doesn't bring back old logs.

If the [syslog collector](../../samples/syslog-collector/README.md) already keeps every host's logs, you can leave them out of the backups altogether ([`backup_logs_enabled: false`](defaults/main.yml#L61 "§doc backup.logs-setting")). Without a collector, though, the backup is the only copy of the logs away from the host. Someone who breaks in and deletes them there would then leave no trace anywhere, so the run warns.

### The host can delete its own history

The credentials on the server that write backups can also delete them (pruning old snapshots needs that), so an intruder with root, or ransomware, can wipe the history too. A repository that refuses deletion takes that away: the host only adds, and the backup server prunes ([append-only repositories](#append-only-repositories)).

## How this project hardens it

### Security threats addressed

| Threat | Mitigation in the code |
|---|---|
| Backups read at the destination | restic's [client-side encryption](#how-encryption-works); [the password, root-only](tasks/packages.yml#L46 "§doc backup.credentials") |
| Data that was never in the backup | [container volumes backed up](templates/restic-backup.sh.j2#L65 "§doc backup.sources") with the project files and `/etc`; [the logs in their own snapshot](templates/restic-backup.sh.j2#L126 "§doc backup.logs") |
| An inconsistent copy of a running database | [projects stopped for the backup](templates/restic-backup.sh.j2#L14 "§doc backup.stop") (optional), or dumps |
| A failing or silently stopped backup | [failure and overdue alerts](tasks/systemd.yml#L91 "§doc backup.alerts"); [a weekly repository check](tasks/systemd.yml#L23 "§doc backup.timers") |
| An unbounded or vanishing history | [the retention policy](templates/restic-prune.service.j2#L28 "§doc backup.retention") |
| An intruder on the host deleting its backups | an [append-only repository](defaults/main.yml#L76 "§doc backup.append-only-setting"): [no prune from the host](tasks/systemd.yml#L123 "§doc backup.append-only"), [the backup server's own key](tasks/repository.yml#L39 "§doc backup.prune-key") prunes |
| Credentials left on a host that no longer backs up | [removed when backups are turned off](tasks/remove.yml#L2 "§doc backup.disable"), the repository kept |

### Security measures in detail

<details id="how-encryption-works">
<summary><strong>How encryption works</strong></summary>

> **restic encrypts every chunk with AES-256 and authenticates it with Poly1305 before upload; the key is protected by the repository password.**
>
> `restic init` creates a random master key, encrypted with a key derived from `vault_backup_restic_password` (scrypt, deliberately slow to guess). Without the password the repository is unreadable, by the storage provider and by anyone who copies it. The password is in `/etc/restic/password` (root, 0600, in a 0700 directory) and in your vault; keep it also in a password manager separate from the vault password.
>
> **In the code:** [the credentials](tasks/packages.yml#L46 "§doc backup.credentials"), [the repository](tasks/repository.yml#L14 "§doc backup.init").

</details>

<details id="what-is-backed-up">
<summary><strong>What is backed up</strong></summary>

> **The project directory, `/etc` and the container volumes (each project account's volumes), and in a snapshot of their own, the logs.**
>
> Volumes are where projects keep their data; images are not backed up, they come back from the registry. Add paths with `backup_sources`, skip patterns with `backup_excludes` (the systemd journal is skipped). On a host with an [SSH onion service](../tor/README.md), its keys are backed up too: they are its `.onion` address, which a rebuilt host keeps only by restoring them.
>
> **Configurable:** `backup_sources`, `backup_excludes`, `backup_container_volumes_enabled`, `backup_logs_enabled`. **In the code:** [the sources](templates/restic-backup.sh.j2#L65 "§doc backup.sources"), [the logs](templates/restic-backup.sh.j2#L126 "§doc backup.logs").

</details>

<details id="consistency">
<summary><strong>Consistent copies of running projects</strong></summary>

> **With `backup_stop_projects_enabled: true` every project's service is stopped for the backup and started again afterwards, even if the backup fails.**
>
> That is a short outage each night. Without it (the default), have each database dump itself (`pg_dump`, `mysqldump`) into its project directory or a volume before `backup_schedule`; the backup then copies a dump that is always consistent.
>
> **Configurable:** `backup_stop_projects_enabled`. **In the code:** [stopping the projects](templates/restic-backup.sh.j2#L14 "§doc backup.stop").

</details>

<details id="schedules">
<summary><strong>Backup, prune and check on timers</strong></summary>

> **Backup and prune nightly, a repository check weekly.**
>
> Prune keeps the last 7 snapshots plus one a day for 14 days, a week for 8 weeks and a month for 6 months, and deletes the rest. The check verifies the repository's structure, so damage is found before a restore needs it.
>
> **Configurable:** `backup_schedule`, `backup_prune_schedule`, `backup_check_schedule`, and `restic_forget`, in restic's own option names (`keep-daily: 14`, `keep-yearly: 3`). **In the code:** [the timers](tasks/systemd.yml#L23 "§doc backup.timers"), [the retention policy](templates/restic-prune.service.j2#L28 "§doc backup.retention").

</details>

<details id="alerts">
<summary><strong>Failed and overdue backups alerted</strong></summary>

> **A failed backup, prune or check raises an alert at once; so does no successful backup for `backup_max_age_hours` (36).**
>
> The second matters most: a backup whose timer was disabled, or whose host was off, never fails, it just stops. Each success records its time, and a daily check alerts when that is too old. Alerts go through `host-alert`: logged, a summary emailed to the security list, the failed unit's log kept on the server.
>
> **Configurable:** `backup_max_age_hours`. **In the code:** [the alerts](tasks/systemd.yml#L91 "§doc backup.alerts").

</details>

<details id="post-quantum-cryptography-status">
<summary><strong>Post-quantum status</strong></summary>

> **AES-256 stays strong against quantum computers; the password is the weak point.**
>
> Grover's algorithm halves AES-256's strength to about 128 bits, still out of reach. A quantum computer speeds up password guessing the same way, so use a random password of 30 or more characters (`openssl rand -base64 30`), never a memorable phrase.

</details>

<details id="removal">
<summary><strong>Turning it off removes the credentials, never the repository</strong></summary>

> **With `backup_enabled: false` the timers, services, scripts, state and `/etc/restic` are removed.**
>
> A host that no longer backs up has no reason to hold the key to every snapshot. The repository and its snapshots are never touched; the password is still in your vault for restoring.
>
> **In the code:** [the removal](tasks/remove.yml#L2 "§doc backup.disable").

</details>

## On your runtime

<details>
<summary><strong>Compose hosts</strong> (Podman or Docker, rootless) — each project account's volumes</summary>

The volumes in each project account's home, `/var/lib/project-accounts/<account>/.local/share/containers/storage/volumes` on Podman or `…/.local/share/docker/volumes` on Docker, and the project directory; `backup_stop_projects_enabled` stops `project-<name>` units. Files keep the numeric owners of the account's ID range, so restore them into the same account.

</details>

<details>
<summary><strong>A root Docker daemon</strong> (<code>container_platform: docker_root</code>) — named volumes</summary>

Its named volumes (`/var/lib/docker/volumes`) are not backed up: the containers are yours, so add their data to `backup_sources`, and stop them around the backup yourself if they need it.

</details>

<details>
<summary><strong>Kubernetes</strong> — the host only</summary>

Volumes live in the cluster (for example Longhorn); this role backs up the node's own files. Give each node its own repository (`…/{{ inventory_hostname }}`) so nodes do not wait on each other's lock.

</details>

## Check it yourself

1. **The timers:**

   ```bash
   systemctl list-timers 'restic-*' --no-pager
   ```

   `restic-backup`, `restic-prune`, `restic-check` and `restic-stale-check`.

2. **The snapshots, and what the latest holds:**

   ```bash
   sudo bash -c 'set -a; . /etc/restic/env; restic snapshots; restic ls latest --tag nightly | head'
   ```

3. **The last runs:**

   ```bash
   sudo journalctl -u restic-backup.service -n 20 --no-pager
   ```

   `Sources: ...` (the volumes among them) and `Backup complete.`

## Running it

### Enabling

1. Choose a repository and set `backup_enabled: true` and [`backup_restic_repo`](defaults/main.yml#L13 "§doc backup.enable-setting"): `s3:s3.amazonaws.com/bucket`, `b2:bucket:/path`, `sftp:user@host:/path`, `rest:http://host:8000/<name>/` ([append-only](#append-only-repositories)), `rclone:remote:path` or a local path.
2. Add `vault_backup_restic_password` (`openssl rand -base64 30`) to `secrets.yml`, for S3 or B2 `vault_backup_aws_access_key_id` and `vault_backup_aws_secret_access_key`, and for a REST server `vault_backup_rest_password`. For SFTP, put **root's** SSH key in the backup account's `authorized_keys` (restic runs as root).
3. Run the playbook with `--tags backup`: the repository is created on the first run.

### Append-only repositories

restic's REST server can run **append-only**: the host may add snapshots, and every delete or overwrite is refused (`403 Forbidden`). An intruder with root on the host, or ransomware, then cannot touch the backups taken before the break-in. [samples/rest-server-backup](../../samples/rest-server-backup/README.md) is such a server, with a separate login and repository for each host.

The host cannot prune either, so with `backup_repository_append_only: true` this role leaves the daily prune out, and the backup server prunes instead, with a restic key of its own (`vault_backup_prune_key_password`). A repository can have several keys, each a password that opens it; the role adds the server's beside the host's, so the server never holds the host's password, and the key can be revoked (`restic key list`, then `restic key remove <ID>`). Without that key nothing prunes, and every run warns.

```yaml
backup_restic_repo: "rest:http://100.x.x.x:8000/{{ inventory_hostname }}/"
backup_repository_append_only: true
# secrets.yml: vault_backup_rest_password (this host's login, in host_vars), vault_backup_prune_key_password
```

The protection moves the risk rather than removing it: the server's key opens every repository it was added to, so the backup server is now the machine to guard. Keep it for backups alone.

**A REST server outside the VPN** (a NAS on the LAN) should serve HTTPS (`rest:https://…`), so its login and your data cross the network encrypted. Its certificate usually comes from a CA of your own: put that CA's certificate in `vault_backup_rest_ca_cert`, and [restic alone trusts it](tasks/packages.yml#L79 "§doc backup.rest-ca"), not the rest of the host. Adding it to the system's trust store instead would let that CA vouch for any website the host visits.

### Restoring

```bash
sudo bash -c 'set -a; . /etc/restic/env
  restic snapshots                                         # what is there
  restic restore latest --tag nightly --target /tmp/restore --include /srv/projects/myapp
  restic mount /mnt/restore'                               # browse (FUSE), Ctrl-C to leave
```

The nightly snapshots are tagged `nightly`, and the logs' `logs` (`restic restore latest --tag logs --target /tmp/restore --include /var/log/audit`). Always name the tag with `latest`: the logs' snapshot is taken last. Before every update a project gets (a new image or commit), the projects role's updater also takes a snapshot of that project alone, tagged `pre-update` and `project-<name>`: its checkout, git data and volumes as they were just before the update. Use it when an update changed data a rollback cannot change back (a database migration): `restic snapshots --tag project-myapp`, then `restic restore <id> --target /tmp/restore`. Retention keeps them apart from the nightly ones (restic groups snapshots by their paths), under the same policy.

From another machine, set `RESTIC_REPOSITORY` and `RESTIC_PASSWORD` (from your vault) and use the same commands. Restore a project's volume with its project stopped.

### Testing a restore

Restore a volume to `/tmp/restore` now and then and look at it: it is the only proof that the backups work.

## Where it lives in the code

- **Settings you change:** [the repository and the sources](defaults/main.yml#L13 "§doc backup.enable-setting"), [an append-only repository](defaults/main.yml#L76 "§doc backup.append-only-setting"), [retention (`restic_forget`), schedules, the stale-backup alert](defaults/main.yml#L97 "§doc backup.settings") (`defaults/main.yml`); on or off, exclusions, compression, volumes and stopping projects ([shared](../common/defaults/main/backup.yml), `roles/common`); the password and cloud keys (`secrets.yml`).
- **The tasks:** [what the role sets up](tasks/main.yml#L2 "§doc backup.overview") · [the repository required](tasks/main.yml#L29 "§doc backup.validate") · [credentials](tasks/packages.yml#L46 "§doc backup.credentials") · [the repository created](tasks/repository.yml#L14 "§doc backup.init") · [the backup server's key](tasks/repository.yml#L39 "§doc backup.prune-key") · [no prune from the host](tasks/systemd.yml#L123 "§doc backup.append-only") · [timers](tasks/systemd.yml#L23 "§doc backup.timers") · [alerts](tasks/systemd.yml#L91 "§doc backup.alerts") · [turning it off](tasks/remove.yml#L2 "§doc backup.disable")
- **Templates:** [the sources](templates/restic-backup.sh.j2#L65 "§doc backup.sources") · [stopping the projects](templates/restic-backup.sh.j2#L14 "§doc backup.stop") · [retention](templates/restic-prune.service.j2#L28 "§doc backup.retention")
- **Tests:** the [backup scenario](../../molecule/README.md#moleculebackup--backups-that-restore-backup-role) backs up a Podman-style and a Docker-style volume, restores and compares it, checks, prunes, raises both alerts and turns backups off.

## Trade-offs

- **The host can delete its backups**, unless the repository is [append-only](#append-only-repositories): its credentials allow `forget` and `prune`. An S3 bucket with Object Lock (B2: file lock) is another repository that refuses deletion; this role sets up only the REST server's.
- **An append-only repository's backup server holds a key to every repository it prunes.** Whoever takes it over can read and delete those backups.
- **Live copies of databases** may not restore cleanly unless projects are stopped or dump themselves.
- **A local repository on the same disk** protects against mistakes, not against losing the disk or the host. And with a repository on a removable disk, if the disk is not mounted the first run creates a new, empty repository on the root file system.
- **Losing the password loses every backup.**

## Going further

- [restic documentation 🡽](https://restic.readthedocs.io/): repositories, restores and append-only setups.
