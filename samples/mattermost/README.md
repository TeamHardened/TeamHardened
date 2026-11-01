# Mattermost — Self-hosted Slack Alternative

This directory contains a Docker Compose stack that runs Mattermost Team Edition
on the provisioned host and wires it into the playbook's webhook alert pipeline.

```
Security tool (fail2ban, AIDE, …)
  → syslog-ng (webhook role)
    → POST to Mattermost incoming webhook
      → #security-alerts channel
```

---

## Prerequisites

**Container runtime.** This stack is written for Docker Compose (`docker compose`) on a root Docker daemon. If this machine is provisioned by this playbook, it runs Compose projects rootless (on Podman by default, or Docker), so either first adapt the stack as [Writing Compose files for a rootless host](../../roles/projects/README.md#writing-compose-files-for-a-rootless-host) describes (ports below 1024, host networking and kernel tuning are what usually need changes), or give the machine `container_platform: docker_root` (in `host_vars/<host>.yml`) and run the stack yourself on the root daemon that mode installs, opening its ports with UFW route rules ([docker](../../roles/docker/README.md#published-ports)).

### On this host (via Ansible)

In the deployment's `settings.yml`:

```yaml
webhook_enabled: true

webhook_targets:
  - name: "Mattermost #security-alerts"
    url: "{{ vault_webhook_url_mattermost }}"
    type: mattermost
    alert_level: all          # or warning / critical — see roles/webhook/README.md
```

`vault_webhook_url_mattermost` is set in `secrets.yml` — you generate
the URL during Mattermost setup (step 5 below) and add it then.

---

## Setup

**1. Copy this directory into a git repo your server can clone.**

The playbook manages Compose projects as git repos (see `projects`
in the deployment's `settings.yml`). Create a private git repo, copy these files into it, and
set the `repo:` URL in `projects`.

**2. Create the environment file:**

```bash
cp .env.example .env
$EDITOR .env
```

Set `POSTGRES_PASSWORD` to a strong random value:

```bash
openssl rand -base64 32
```

Set `MATTERMOST_SITE_URL` to the address where users will reach Mattermost.
For SSH-tunnel-only access use `http://localhost:8065`. For Tailscale access
use `http://100.x.x.x:8065` (the host's Tailscale IP).

**3. Start the stack** by running the playbook: it clones the repository and runs the project as a systemd service (`project-mattermost`, on Docker and Podman alike), with auto-update and rollback:

```bash
ansible-playbook playbook.yml -i inventories/production --ask-vault-pass
```

The `.env` file is not in git: put it in the project directory on the server (`/srv/projects/mattermost/.env`) before this run.

**4. Complete initial setup via SSH tunnel:**

```bash
ssh -L 8065:localhost:8065 admin1@your-server.example.com
```

Open `http://localhost:8065` in your browser and complete the setup wizard.
Create an admin account, then create a team and a `#security-alerts` channel.

**5. Create an incoming webhook:**

Go to Main Menu → Integrations → Incoming Webhooks → Add Incoming Webhook.

- **Title:** Security Alerts
- **Channel:** #security-alerts
- **Lock to this channel:** checked

Copy the webhook URL. Add it to `secrets.yml` on the Ansible controller:

```bash
ansible-vault edit inventories/production/group_vars/all/secrets.yml
```

```yaml
vault_webhook_url_mattermost: "http://localhost:8065/hooks/xxxxxxxxxxxx"
```

If Mattermost is reachable over Tailscale, use the Tailscale IP instead of
`localhost` — the webhook role posts from the server itself, not from your
workstation.

**6. Deploy the webhook configuration:**

```bash
ansible-playbook playbook.yml --tags webhook --ask-vault-pass
```

**7. Test a webhook delivery:**

```bash
curl -X POST -H 'Content-type: application/json' \
  --data '{"text": "Test alert from Ansible playbook"}' \
  "$(ansible-vault view inventories/production/group_vars/all/secrets.yml | grep vault_webhook_url_mattermost | awk '{print $2}')"
```

---

## Directory structure

```
samples/mattermost/
├── docker-compose.yml    # Mattermost Team Edition + PostgreSQL
└── .env.example          # Copy to .env, set passwords and site URL
```

---

## Security notes

- Mattermost binds to `127.0.0.1:8065` — not reachable from the public internet.
  Access via SSH tunnel or Tailscale only.
- The PostgreSQL password is stored in `.env`, excluded from git by `.gitignore`.
  Never commit `.env`.
- Mattermost logs are sent to stdout (`MM_LOGSETTINGS_ENABLEFILE: false`) and
  captured by Docker, which rotates them at `docker_log_max_size` ×
  `docker_log_max_file` (the deployment's `settings.yml`).
- Both containers run with `no-new-privileges:true`.
