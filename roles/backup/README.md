# Role: backup

Configures encrypted, deduplicated backups using [Restic 🡽](https://restic.net/). All data is encrypted client-side with AES-256 before leaving the host — the backup destination never sees plaintext.

## How encryption works

Restic generates a master key on `restic init`, then encrypts it with a passphrase (stored in `vault/secrets.yml` as `vault_backup_restic_password`). Every backup chunk is encrypted with AES-256-CTR and authenticated with Poly1305 before upload. The repository contains only ciphertext — without the passphrase, no data can be recovered even with full access to the storage backend.

**Passphrase loss is permanent and unrecoverable.** Store `vault_backup_restic_password` in a password manager completely independent of the ansible-vault password. Losing both means losing all backups.

### Post-quantum cryptography status

| Layer | Algorithm | Quantum status |
|---|---|---|
| Chunk encryption | AES-256-CTR + Poly1305 | **Safe** — symmetric cipher; Grover's algorithm halves effective strength to ~128 bits, which remains infeasible |
| Master key derivation | PBKDF2 (implicit — Restic default) | **Partially vulnerable** — PBKDF2 is not post-quantum-resistant; passphrase brute-force is faster on a CRQC |

**The practical risk is passphrase strength.** If `vault_backup_restic_password` is a weak or memorable phrase, a CRQC can brute-force the PBKDF2-derived master key and decrypt all backup archives. With a passphrase of 20+ random characters the brute-force cost remains infeasible even with quantum speedup.

**Recommendation:** Generate the passphrase with a Cryptographically Secure Pseudorandom Number Generator (CSPRNG), not a human-memorable phrase. Human-chosen passphrases have far less entropy than they appear — common words, patterns, and substitutions are predictable. A CSPRNG pulls from the OS entropy pool (`/dev/urandom`) and produces output with no exploitable patterns:
```bash
openssl rand -base64 30   # generates a 40-character random passphrase
```

**Migration path:** Track Restic upstream for post-quantum KDF support (e.g. Argon2 + ML-KEM hybrid). Until then, passphrase strength is the only mitigation. See `PQC_ROADMAP.md` at the repository root.

## Enabling

Set in `group_vars/all/features.yml`:
```yaml
backup_enabled: true
backup_restic_repo: "s3:s3.amazonaws.com/my-backup-bucket"
```

Add credentials to `vault/secrets.yml`:
```yaml
vault_backup_restic_password: "a-strong-random-passphrase"
vault_backup_aws_access_key_id: "AKIAIOSFODNN7EXAMPLE"    # if using S3/B2
vault_backup_aws_secret_access_key: "wJalrXUtnFEMI..."    # if using S3/B2
```

Run:
```bash
ansible-playbook playbook.yml --tags backup --ask-vault-pass
```

## Repository URI formats

| Destination | URI format |
|---|---|
| Local path | `/mnt/backup-disk` |
| SFTP | `sftp:user@backup-host:/path/to/repo` |
| AWS S3 | `s3:s3.amazonaws.com/bucket-name` |
| Wasabi | `s3:s3.wasabisys.com/bucket-name` |
| Backblaze B2 | `b2:bucket-name:/path` |
| Any rclone target | `rclone:remote:path` |

## What is backed up

Controlled by `backup_sources` in `group_vars/all/features.yml` . Defaults:

| Path | What it contains |
|---|---|
| `/opt/docker-projects` | Compose project files and git repos |
| `/etc` | System configuration |
| `/var/log` | Audit and security logs |

Projects' named volumes are not in the defaults. If services keep data in them, add them to `backup_sources`: `/var/lib/docker/volumes` on Docker hosts; on Podman hosts each project account's `/var/lib/podman-accounts/ct-<project>/.local/share/containers/storage/volumes` (or `/var/lib/podman-accounts` as a whole, which also holds the images).

## Scheduled operations

Three systemd timer pairs run automatically:

| Timer | Schedule | What it does |
|---|---|---|
| `restic-backup.timer` | `backup_schedule` | Runs the backup script |
| `restic-prune.timer` | `backup_prune_schedule` | Removes snapshots outside the retention policy |
| `restic-check.timer` | `backup_check_schedule` | Verifies repository structural integrity |

Check timer status:
```bash
systemctl list-timers 'restic-*'
```

View backup logs:
```bash
journalctl -u restic-backup.service
```

### Alerts

A backup nobody hears about failing is discovered on the day a restore is needed. Two alerts go to `alert_email` through the [mail relay](../mail_relay/README.md):

- **Failed run.** `restic-backup`, `restic-prune` and `restic-check` each have `OnFailure=restic-notify@%n.service` , which emails the failed unit's last 50 journal lines. restic's exit code 3 (snapshot written, but some files could not be read) counts as a failure.
- **Overdue backup.** A backup that never runs (timer disabled or masked, host switched off at backup time, a run that hangs) never *fails*, so it produces no failure alert. After every successful backup the script touches `/var/lib/restic/last-success` ; `restic-stale-check.timer` checks it daily at 09:00 and emails when it is older than `backup_max_age_hours` (default 36). On a new host the clock starts when the playbook first deploys the role.

Test the alert path by hand: `sudo /usr/local/sbin/restic-alert.sh restic-backup.service` .

## Application-consistent backups

Restic copies files as they exist on disk at backup time. For running databases, this may produce an inconsistent snapshot. Two approaches:

**Option 1 — Stop the projects** (`backup_stop_compose: true`): The backup script stops the service of every running `docker_projects` entry before backing up (`docker-project-<name>` on Docker hosts, `podman-project-<name>` on Podman hosts) and restarts them after (a `trap` ensures restart even on backup failure). A project you stopped by hand stays stopped. The WAF is not stopped. Causes a brief outage of every project during the backup window.

**Option 2 — Database dumps** (`backup_stop_compose: false`, default): Add a pre-backup script (cron or systemd) that runs `pg_dump` / `mysqldump` into a directory under `/opt/docker-projects/<name>/dumps/`. Restic captures the dump without stopping the service. No outage, but requires per-database configuration.

## Restoring

List snapshots:
```bash
export RESTIC_REPOSITORY=<your-repo>
export RESTIC_PASSWORD_FILE=/etc/restic/password
restic snapshots
```

Browse a snapshot (FUSE mount — most user-friendly):
```bash
mkdir /mnt/restic-restore
restic mount /mnt/restic-restore
# Navigate with any file manager or shell
# Ctrl-C to unmount when done
```

Restore a specific path from a snapshot:
```bash
restic restore latest --target /tmp/restore --path /opt/docker-projects/myapp
```

Restore everything from a snapshot:
```bash
restic restore latest --target /
```

## Multi-node Kubernetes: one repository per node

If multiple cluster nodes back up to the same repository concurrently, restic uses
a lock file to prevent corruption — one backup will block until the other releases
it. Avoid contention with either:

- **Separate repositories per node** (recommended): `backup_restic_repo: "s3:s3.amazonaws.com/bucket/{{ inventory_hostname }}"` in `host_vars/<hostname>.yml`
- **Offset schedules**: set different `backup_schedule` times per host via `host_vars/`

## Variables

| Variable | Default | Description |
|---|---|---|
| `backup_enabled` | `false` | Master switch |
| `backup_restic_repo` | `""` | Repository URI (required when enabled) |
| `backup_sources` | see all.yml | List of paths to back up |
| `backup_excludes` | see all.yml | Glob patterns to exclude |
| `backup_keep_last` | `7` | Always keep N most recent snapshots |
| `backup_keep_daily` | `14` | Keep one snapshot per day for N days |
| `backup_keep_weekly` | `8` | Keep one snapshot per week for N weeks |
| `backup_keep_monthly` | `6` | Keep one snapshot per month for N months |
| `backup_schedule` | `*-*-* 02:30:00` | systemd OnCalendar expression for backup timer |
| `backup_prune_schedule` | `*-*-* 03:00:00` | systemd OnCalendar expression for prune timer |
| `backup_check_schedule` | `Sun *-*-* 04:00:00` | systemd OnCalendar expression for check timer |
| `backup_max_age_hours` | `36` | Email an alert when no backup has succeeded for this many hours |
| `backup_compression` | `auto` | `auto`, `zstd`, `zlib`, or `off` |
| `backup_stop_compose` | `false` | Stop the projects' services (Docker or Podman) before backup for consistency |

## Vault secrets

| Variable | Required | Description |
|---|---|---|
| `vault_backup_restic_password` | Always | Repository encryption passphrase |
| `vault_backup_aws_access_key_id` | S3/B2 only | AWS or compatible access key |
| `vault_backup_aws_secret_access_key` | S3/B2 only | AWS or compatible secret key |
