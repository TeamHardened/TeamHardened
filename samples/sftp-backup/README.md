# SFTP Backup Server — SSH File Transfer for Restic

This directory contains a Docker Compose stack that runs an SFTP server on a
**separate machine** (backup server, NAS, or spare host) to serve as the
`sftp:` backend for Restic encrypted backups.

```
Backed-up host                   Backup server
──────────────────────────────   ─────────────────────────────
Restic (backup role)             atmoz/sftp :2222
  encrypts locally                 stores ciphertext in /backups/
  → sftp:backupuser@backup-server:/backups/hostname
```

Restic encrypts all data client-side before it leaves the host. The SFTP
server stores only ciphertext.

---

## Prerequisites

**Container runtime.** This stack is written for Docker Compose (`docker compose`) on a root Docker daemon. If this machine is provisioned by this playbook, it runs Compose projects rootless (on Podman by default, or Docker), so either first adapt the stack as [Writing Compose files for a rootless host](../../roles/projects/README.md#writing-compose-files-for-a-rootless-host) describes (ports below 1024, host networking and kernel tuning are what usually need changes), or give the machine `container_platform: docker_root` (in `host_vars/<host>.yml`) and run the stack yourself on the root daemon that mode installs, opening its ports with UFW route rules ([docker](../../roles/docker/README.md#published-ports)).

### On the backup server

- Docker Engine 24+ and the Compose plugin (`docker compose`)
- Port 2222 reachable from the backed-up host (LAN, or Tailscale for
  encrypted transit)

### On the backed-up host (via Ansible)

Set in the deployment's `settings.yml`:

```yaml
backup_enabled: true
backup_restic_repo: "sftp:backupuser@100.x.x.x:/backups/{{ inventory_hostname }}"
```

Use the backup server's Tailscale IP for encrypted transit. The
`{{ inventory_hostname }}` template keeps each host's snapshots separate in
the same SFTP root.

---

## Setup

**1. Generate a dedicated SSH key for Restic on the backed-up host:**

```bash
ssh-keygen -t ed25519 -f ~/.ssh/id_ed25519_restic -C "restic@$(hostname)" -N ""
```

Keep the private key; copy the public key:

```bash
cat ~/.ssh/id_ed25519_restic.pub
```

**2. Copy this directory into a git repo the backup server can run.**

**3. Populate `authorized_keys`:**

```bash
cp authorized_keys.example authorized_keys
$EDITOR authorized_keys
```

Paste the public key from step 1. This file is bind-mounted read-only into the
container — the SFTP user can connect but cannot modify its own `authorized_keys`.

**4. Start the SFTP server:**

```bash
docker compose up -d
```

**5. Add the private key to secrets.yml on the Ansible controller:**

```bash
ansible-vault edit inventories/production/group_vars/all/secrets.yml
```

```yaml
vault_backup_sftp_key: |
  -----BEGIN OPENSSH PRIVATE KEY-----
  ...contents of ~/.ssh/id_ed25519_restic...
  -----END OPENSSH PRIVATE KEY-----
```

**6. Initialise the Restic repository on the backed-up host:**

```bash
# SSH config entry for convenience (add to ~/.ssh/config on the backed-up host):
# Host backup-server
#   HostName 100.x.x.x
#   Port 2222
#   User backupuser
#   IdentityFile ~/.ssh/id_ed25519_restic

restic -r sftp:backupuser@100.x.x.x:/backups/$(hostname) init
```

Restic prompts for a repository password — store it in a password manager.
Add it to `secrets.yml` as `vault_backup_restic_password`.

**7. Deploy the backup configuration:**

```bash
ansible-playbook playbook.yml --tags backup --ask-vault-pass
```

---

## Directory structure

```
samples/sftp-backup/
├── docker-compose.yml        # atmoz/sftp stack
└── authorized_keys.example   # Copy to authorized_keys, paste public key(s)
```

---

## Security notes

- Port 2222 is used instead of 22 to reduce automated scan and brute-force
  noise. If this backup server is also managed by this playbook, add
  `{ port: 2222, proto: tcp, comment: "SFTP backup" }` to `firewall_public_ports`
  in the deployment's `settings.yml`.
- The SFTP container runs as UID 1001 and `no-new-privileges:true`. The backup
  user can only read and write files in its own home directory.
- The private key is stored in `secrets.yml` (encrypted). It never
  appears in plaintext on the Ansible controller's filesystem.
- Restic encrypts all data before it leaves the backed-up host. Without the
  repository password, backup contents are unreadable even with direct SFTP
  access.
