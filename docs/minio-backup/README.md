# MinIO Backup Server — S3-compatible Restic Backend

This directory contains a Docker Compose stack that runs MinIO on a **separate
machine** (backup server, NAS, or spare host) to serve as the S3 backend for
Restic encrypted backups.

```
Monitored host                        Backup server
──────────────────────────────        ──────────────────────────
Restic (backup role)                  MinIO :9000  (S3 API)
  encrypts locally                      stores ciphertext only
  → PUT s3:http://backup-server:9000/restic-bucket
```

Restic encrypts all data client-side before it leaves the host being backed up.
MinIO stores only ciphertext — the backup server never has access to plaintext.

---

## Prerequisites

**Container runtime.** This stack is written for Docker Compose (`docker compose`) on a root Docker daemon. If this machine is provisioned by this playbook, it runs Compose projects rootless (on Podman by default, or Docker), so either first adapt the stack as [Writing Compose files for a rootless host](../../roles/projects/README.md#writing-compose-files-for-a-rootless-host) describes (ports below 1024, host networking and kernel tuning are what usually need changes), or give the machine `container_mode: none` (in `host_vars/<host>.yml`) and run the stack yourself on the root daemon that mode installs, opening its ports with UFW route rules ([docker](../../roles/docker/README.md#published-ports)).

### On the backup server

- Docker Engine 24+ and the Compose plugin (`docker compose`)
- A dedicated data volume or directory with adequate free space

### On the backed-up host (via Ansible)

Set in `features.yml`:

```yaml
backup_enabled: true
backup_restic_repo: "s3:http://100.x.x.x:9000/restic-bucket"
```

Use the backup server's Tailscale IP (`100.x.x.x`) so traffic is
WireGuard-encrypted in transit. For LAN-only access, the LAN IP works too.

Set in `vault/secrets.yml`:

```yaml
vault_backup_aws_access_key_id: "restic-access-key-id"      # created in step 5
vault_backup_aws_secret_access_key: "restic-secret-key"     # created in step 5
```

---

## Setup

**1. Copy this directory into a git repo the backup server can run.**

**2. Create the environment file:**

```bash
cp .env.example .env
$EDITOR .env
```

Set `MINIO_ROOT_USER` and `MINIO_ROOT_PASSWORD` to strong random values
(these are the root console credentials — a scoped Restic key is created later):

```bash
openssl rand -base64 32   # run twice — once for each value
```

**3. Start MinIO:**

```bash
docker compose up -d
```

**4. Open the web console via SSH tunnel:**

```bash
ssh -L 9001:localhost:9001 user@backup-server
```

Open `http://localhost:9001` and log in with the root credentials from `.env`.

**5. Create a bucket and a scoped access key:**

In the console:

- **Buckets → Create Bucket:** name it `restic-bucket`. Leave versioning off.
- **Access Keys → Create Access Key:** give it a description (`restic`), then
  click **Create**. Copy both the Access Key and Secret Key — they are shown
  only once.

Add the keys to `vault/secrets.yml` on the Ansible controller:

```yaml
vault_backup_aws_access_key_id: "ACCESS_KEY_SHOWN_ABOVE"
vault_backup_aws_secret_access_key: "SECRET_KEY_SHOWN_ABOVE"
```

**6. Initialise the Restic repository on the backed-up host:**

```bash
# From the backed-up host, or run via Ansible:
restic -r s3:http://100.x.x.x:9000/restic-bucket init
```

Restic prompts for a repository password — store it in a password manager.
Add it to `vault/secrets.yml` as `vault_backup_restic_password`.

**7. Deploy the backup configuration:**

```bash
ansible-playbook playbook.yml --tags backup --ask-vault-pass
```

---

## Directory structure

```
docs/minio-backup/
├── docker-compose.yml    # MinIO stack
└── .env.example          # Copy to .env, set root credentials
```

---

## Storage sizing

Restic stores deduplicated, encrypted chunks. With default compression
(`backup_compression: auto` in `advanced.yml`) expect roughly:

| Backup source      | Compressed ratio | Notes                          |
|--------------------|-----------------|--------------------------------|
| Docker project files | 3–5×          | Text/YAML compresses well      |
| `/etc`             | 3–5×            |                                |
| `/var/log`         | 5–10×           | Logs compress extremely well   |
| Docker volumes     | Varies          | Depends on content type        |

With 7 daily + 8 weekly snapshots (defaults in `advanced.yml`) and a 10 GB
source, expect 15–30 GB of Restic repository storage.

---

## Security notes

- MinIO's S3 API and console bind to `127.0.0.1` — not directly reachable
  from the public internet. Access via Tailscale or SSH tunnel only.
- The root credentials and Restic access key are in `.env`, excluded from git
  by `.gitignore`. Never commit `.env`.
- Restic encrypts all data before it leaves the backed-up host. Even with
  full access to the MinIO bucket, an attacker cannot read backup contents
  without the Restic repository password.
- Use a scoped MinIO access key for Restic (step 5) rather than the root
  credentials. The scoped key can be revoked without affecting the console.
