# Infisical — Self-Hosted Secrets Manager

This directory contains a Docker Compose stack that runs
[Infisical 🡽](https://infisical.com) (MIT licence) as a self-hosted alternative
to distributing the ansible-vault password as a shared credential.

---

## Why bother?

ansible-vault encrypts secrets at rest, but the vault password itself must be
distributed — shared in a team password manager, stored as a CI secret, or
memorised. Every person who knows it can decrypt every secret simultaneously,
there is no audit trail of who read what, and rotating one secret means
re-encrypting the whole file.

Infisical replaces this with per-secret access control, a full audit log, and
a machine identity system for automated pipelines. The Ansible integration is a
one-line wrapper around your existing playbook invocation.

> **Teams with more complex requirements** — multi-environment promotion,
> dynamic database credentials, hardware security module backends — should
> evaluate [HashiCorp Vault 🡽](https://www.vaultproject.io) instead. Vault is
> the industry standard and has a first-class `community.hashi_vault` Ansible
> collection. The trade-off is operational complexity: Vault requires an
> "unseal" procedure every time its process restarts, and operating it reliably
> (auto-unseal via a cloud KMS, HA standby nodes, snapshot backups) is a
> significant commitment. For a single admin or small team, Infisical is the
> lower-friction path.

---

## Prerequisites

**Container runtime.** This stack is written for Docker Compose (`docker compose`) on a root Docker daemon. If this machine is provisioned by this playbook, it runs Compose projects rootless (on Podman by default, or Docker), so either first adapt the stack as [Writing Compose files for a rootless host](../../roles/projects/README.md#writing-compose-files-for-a-rootless-host) describes (ports below 1024, host networking and kernel tuning are what usually need changes), or give the machine `container_platform: docker_root` (in `host_vars/<host>.yml`) and run the stack yourself on the root daemon that mode installs, opening its ports with UFW route rules ([docker](../../roles/docker/README.md#published-ports)).

- Docker Engine 24+ and the Compose plugin on the server running Infisical
- The `infisical` CLI on every machine that runs Ansible (Ansible controller
  and any CI runner). Install it:
  ```bash
  # Linux (amd64)
  curl -1sLf 'https://dl.cloudsmith.io/public/infisical/infisical-cli/setup.deb.sh' \
    | sudo bash
  sudo apt-get install infisical
  ```
  See https://infisical.com/docs/cli/overview for other platforms.

---

## Setup

**1. Copy this directory into a git repo the server can run.**

**2. Create the environment file:**

```bash
cp .env.example .env
$EDITOR .env
```

Generate the required values:

```bash
openssl rand -hex 16      # → ENCRYPTION_KEY  (keep a copy outside the server)
openssl rand -base64 32   # → AUTH_SECRET
openssl rand -base64 32   # → DB_PASSWORD
```

Set `SITE_URL` to `http://localhost:8080` for SSH-tunnel access, or
`http://100.x.x.x:8080` if this server is on your Tailscale network.

**3. Start Infisical:**

```bash
docker compose up -d
```

**4. Complete initial setup via SSH tunnel:**

```bash
ssh -L 8080:localhost:8080 admin1@your-server.example.com
```

Open `http://localhost:8080` in your browser. Create an admin account, then
create an **organisation** and a **project** (e.g. named after your inventory
group or server hostname).

**5. Create a `prod` environment in the project**  
(Infisical creates `development`, `staging`, and `production` by default —
rename or use `production`, or create a custom `prod` environment.)

**6. Populate secrets** — see the [Secret names](#secret-names) section below.

**7. Create a Machine Identity for Ansible:**

Go to Organisation → Access Control → Machine Identities → Create. Give it
a descriptive name (`ansible-controller`). Under the project, grant it
`Member` role (read-only on secrets is sufficient for playbook runs).

Generate a **Universal Auth** client ID and client secret. Store these
somewhere safe — you will need them in step 3 of the
[Ansible integration](#ansible-integration) section.

---

## Secret names

Infisical stores secrets as `KEY=value` pairs (uppercase by convention).
The table below maps each `vault_*` variable in `vault/secrets.yml.example`
to the Infisical secret name to use when populating the project.

| `secrets.yml` variable | Infisical secret name |
|---|---|
| `vault_mail_relay_smtp_user` | `VAULT_MAIL_RELAY_SMTP_USER` |
| `vault_mail_relay_smtp_password` | `VAULT_MAIL_RELAY_SMTP_PASSWORD` |
| `vault_protonmail_email` | `VAULT_PROTONMAIL_EMAIL` |
| `vault_protonmail_bridge_password` | `VAULT_PROTONMAIL_BRIDGE_PASSWORD` |
| `vault_backup_restic_password` | `VAULT_BACKUP_RESTIC_PASSWORD` |
| `vault_backup_aws_access_key_id` | `VAULT_BACKUP_AWS_ACCESS_KEY_ID` |
| `vault_backup_aws_secret_access_key` | `VAULT_BACKUP_AWS_SECRET_ACCESS_KEY` |
| `vault_tailscale_authkey` | `VAULT_TAILSCALE_AUTHKEY` |
| `vault_cloudflared_tunnel_token` | `VAULT_CLOUDFLARED_TUNNEL_TOKEN` |
| `vault_syslog_ca_cert` | `VAULT_SYSLOG_CA_CERT` |
| `vault_syslog_client_cert` | `VAULT_SYSLOG_CLIENT_CERT` |
| `vault_syslog_client_key` | `VAULT_SYSLOG_CLIENT_KEY` |
| `vault_webhook_url_slack` | `VAULT_WEBHOOK_URL_SLACK` |
| `vault_webhook_url_discord` | `VAULT_WEBHOOK_URL_DISCORD` |
| `vault_webhook_url_mattermost` | `VAULT_WEBHOOK_URL_MATTERMOST` |
| `vault_webhook_url_siem` | `VAULT_WEBHOOK_URL_SIEM` |
| `vault_bunkerweb_le_email` | `VAULT_BUNKERWEB_LE_EMAIL` |
| `vault_bunkerweb_ui_user` | `VAULT_BUNKERWEB_UI_USER` |
| `vault_bunkerweb_ui_password` | `VAULT_BUNKERWEB_UI_PASSWORD` |
| `vault_bunkerweb_crowdsec_api_key` | `VAULT_BUNKERWEB_CROWDSEC_API_KEY` |
| `vault_monitoring_scrape_password` | `VAULT_MONITORING_SCRAPE_PASSWORD` |

Only populate the secrets that correspond to features you have enabled.

---

## Ansible integration

Infisical wraps your existing playbook invocation and injects secrets as
environment variables at runtime. Ansible reads them via `lookup('env', ...)`.
No secrets ever touch disk on the control machine.

**Step 1 — Authenticate the CLI:**

```bash
infisical login --method=universal-auth \
  --client-id=<client-id> \
  --client-secret=<client-secret>
```

Or set environment variables for CI runners:

```bash
export INFISICAL_CLIENT_ID=<client-id>
export INFISICAL_CLIENT_SECRET=<client-secret>
```

**Step 2 — Replace `secrets.yml` with an env-lookup file:**

Replace the deployment's `group_vars/all/secrets.yml` with a plain file
(it can be committed to the deployment's repository: it holds no secrets,
only lookup expressions, and needs no vault password):

```yaml
---
# Secrets sourced from Infisical at runtime via the infisical CLI wrapper.
# Run the playbook with: infisical run -- ansible-playbook playbook.yml ...
# See samples/infisical/README.md for setup.

vault_mail_relay_smtp_user:     "{{ lookup('env', 'VAULT_MAIL_RELAY_SMTP_USER') }}"
vault_mail_relay_smtp_password: "{{ lookup('env', 'VAULT_MAIL_RELAY_SMTP_PASSWORD') }}"

# Add one line per secret from the table above, for each feature you use:
# vault_backup_restic_password:        "{{ lookup('env', 'VAULT_BACKUP_RESTIC_PASSWORD') }}"
# vault_backup_aws_access_key_id:      "{{ lookup('env', 'VAULT_BACKUP_AWS_ACCESS_KEY_ID') }}"
# vault_backup_aws_secret_access_key:  "{{ lookup('env', 'VAULT_BACKUP_AWS_SECRET_ACCESS_KEY') }}"
# vault_tailscale_authkey:             "{{ lookup('env', 'VAULT_TAILSCALE_AUTHKEY') }}"
# vault_webhook_url_mattermost:        "{{ lookup('env', 'VAULT_WEBHOOK_URL_MATTERMOST') }}"
```

**Step 3 — Run the playbook with the Infisical wrapper:**

```bash
infisical run \
  --projectId <your-project-id> \
  --env prod \
  -- \
  ansible-playbook playbook.yml -i inventories/production
```

Drop `--ask-vault-pass` from all invocations — it is no longer needed.

For CI/CD pipelines, set `INFISICAL_CLIENT_ID` and `INFISICAL_CLIENT_SECRET`
as CI secrets, then use the same `infisical run --` prefix in your pipeline
script.

---

## Migrating from ansible-vault

1. Decrypt the existing vault file on the Ansible controller:
   ```bash
   ansible-vault decrypt inventories/production/group_vars/all/secrets.yml
   ```
2. Open the decrypted file and add each value to Infisical under the
   corresponding secret name from the [table above](#secret-names).
3. Shred the decrypted file:
   ```bash
   shred -u inventories/production/group_vars/all/secrets.yml
   ```
4. Create the deployment's `group_vars/all/secrets.yml` as shown in step 2 above.
5. Test with `infisical run -- ansible-playbook playbook.yml -i inventories/production --check`.

---

## Directory structure

```
samples/infisical/
├── docker-compose.yml    # Infisical + PostgreSQL + Redis
└── .env.example          # Copy to .env, generate ENCRYPTION_KEY / AUTH_SECRET
```

---

## Security notes

- Infisical binds to `127.0.0.1:8080` — not reachable from the public internet.
  Access via SSH tunnel or Tailscale only.
- **Back up `ENCRYPTION_KEY` independently of the server.** It is not stored
  inside the database — losing it makes all secrets permanently unreadable, even
  with a complete database restore. Store it in a password manager alongside the
  old ansible-vault password.
- Back up the `infisical-postgres` Docker volume with the same Restic job that
  covers `/srv/projects`. A database restore without the `ENCRYPTION_KEY`
  is worthless, so back them up together.
- Machine identity client secrets should be rotated periodically. Infisical logs
  every secret access with timestamp and identity — review the audit log
  (Organisation → Audit Logs) after any suspected compromise.
- `.env` is excluded from git by `.gitignore`. Never commit it.
