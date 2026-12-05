<p align="center">
  <img src="https://raw.githubusercontent.com/homarr-labs/dashboard-icons/main/svg/mattermost.svg" alt="Mattermost logo" width="96" height="96" />
</p>

<h1 align="center">Mattermost</h1>

<p align="center">A self-hosted chat for the host's alerts, private by default</p>

<p align="center">
  <img src="https://img.shields.io/badge/BunkerWeb-1.6.19-0b5577?labelColor=1d6f93&style=flat" alt="BunkerWeb 1.6.19" />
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

[Mattermost Team Edition 🡽](https://mattermost.com/) and its PostgreSQL database as a Compose project, wired into the playbook's webhook alerts, instead of a third-party chat service. By default it listens on the host's loopback only, reached through an SSH tunnel or the VPN. Its BunkerWeb template is for the other choice: serving it on the internet through the WAF, so that phones and laptops reach it from anywhere.

```
Security tool (fail2ban, AIDE, …)
  → syslog-ng (webhook role)
    → POST to Mattermost incoming webhook
      → #security-alerts channel
```

## At a glance

| Fact        | Value                         |
| ----------- | ----------------------------- |
| Template id | `mattermost`                  |
| Tested with | not yet tested behind a WAF   |
| Configs     | 0                             |
| Upstream    | `http://mattermost:8065`      |

## Prerequisites

**Container runtime.** This stack is written for Docker Compose (`docker compose`) on a root Docker daemon. If this machine is provisioned by this playbook, it runs Compose projects rootless (on Podman by default, or Docker), so either first adapt the stack as [Writing Compose files for a rootless host](../../roles/projects/README.md#writing-compose-files-for-a-rootless-host) describes (ports below 1024, host networking and kernel tuning are what usually need changes), or give the machine `container_platform: docker_root` (in `host_vars/<host>.yml`) and run the stack yourself on the root daemon that mode installs, opening its ports with UFW route rules ([docker](../../roles/docker/README.md#published-ports)).

**The webhook role**, on this host, in the deployment's `settings.yml`:

```yaml
webhook_enabled: true

webhook_targets:
  - name: "Mattermost #security-alerts"
    url: "{{ vault_webhook_url_mattermost }}"
    type: mattermost
    alert_level: all          # or warning / critical — see roles/webhook/README.md
```

`vault_webhook_url_mattermost` is set in `secrets.yml`: you generate the URL during Mattermost setup (step 5 below) and add it then.

**Served through the WAF** (optional): a DNS name for the chat (`chat.example.org`) with an A record pointing at the host's public address.

## Install

**1. Copy this directory into a git repo your server can clone.**

The playbook manages Compose projects as git repos (see `projects` in the deployment's `settings.yml`). Create a private git repo, copy these files into it, and set the `repo:` URL in `projects`.

**2. Create the environment file:**

```bash
cp .env.example .env
$EDITOR .env
```

Set `POSTGRES_PASSWORD` to a strong random value:

```bash
openssl rand -base64 32
```

Set `MATTERMOST_SITE_URL` to the address where users will reach Mattermost. For SSH-tunnel-only access use `http://localhost:8065`. For Tailscale access use `http://100.x.x.x:8065` (the host's Tailscale IP). Served through the WAF: `https://chat.example.org`.

**3. Start the stack** by running the playbook: it clones the repository and runs the project as a systemd service (`project-mattermost`, on Docker and Podman alike), with auto-update and rollback:

```bash
ansible-playbook playbook.yml -i inventories/production --ask-vault-pass
```

The `.env` file is not in git: put it in the project directory on the server (`/srv/projects/mattermost/.env`) before this run.

**4. Complete initial setup via SSH tunnel:**

```bash
ssh -L 8065:localhost:8065 admin1@your-server.example.com
```

Open `http://localhost:8065` in your browser and complete the setup wizard. Create an admin account, then create a team and a `#security-alerts` channel. Do this before the chat is served through the WAF: until then, whoever opens it first can create the admin account.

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

If Mattermost is reachable over Tailscale, use the Tailscale IP instead of `localhost`: the webhook role posts from the server itself, not from your workstation. Through the WAF, `localhost` still works and keeps the alerts off the internet.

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

### Through the WAF (optional)

> [!WARNING]
> Served on the internet, the chat's login page is open to everyone, and so is every flaw in Mattermost itself. Keep it updated, turn on multi-factor authentication for every account (System Console → Authentication → MFA), and close open sign-up. The tunnel needs none of this.

To serve it, give its `projects` entry a `waf:` section. The service already listens on the host's loopback (`127.0.0.1:8065`), which is where the WAF reaches it:

```yaml
projects:
  - name: mattermost
    repo: "https://git.example.org/you/mattermost.git"
    egress_ports:
      - {port: 443, proto: tcp, dest: any, comment: "HTTPS: push notifications, plugins"}
    waf:
      server_names: [chat.example.org]
      upstream_port: 8065
```

The host then applies [template.json](template.json) with every update, under the same rules as a project's labels ([projects role](../../roles/projects/README.md#waf-settings-from-the-projects-template)). With a BunkerWeb of your own instead, import the template as the community templates' [installation guide 🡽](https://github.com/bunkerity/bunkerweb-templates#install) describes, then set `SERVER_NAME` and `REVERSE_PROXY_HOST`.

## Settings

[template.json](template.json) gives the site these BunkerWeb settings, on top of the WAF's defaults (on a provisioned host, [the host's](../../roles/common/defaults/main/waf.yml)):

- `REVERSE_PROXY_WS` (`yes`): Mattermost pushes new messages over a WebSocket, which the WAF otherwise closes.
- `USE_ANTIBOT` (`no`): the desktop and mobile apps, and the webhooks' callers, cannot solve a JavaScript challenge. The rate limits and bans still apply.
- `ALLOWED_METHODS` (`GET|POST|HEAD|PUT|PATCH|DELETE|OPTIONS`): the methods of Mattermost's REST API, which its apps use for editing and deleting.
- `MAX_CLIENT_SIZE` (`100m`): Mattermost's own default limit for an attachment.
- `REDIRECT_HTTP_TO_HTTPS` (`yes`), and `LIMIT_REQ_URL_1` with `LIMIT_REQ_RATE_1` (`^/api/v4/users/login$`, `1r/s`): HTTPS only, and one login attempt a second per address.
- `SERVER_NAME`, `USE_REVERSE_PROXY`, `REVERSE_PROXY_HOST`, `REVERSE_PROXY_URL` and `AUTO_LETS_ENCRYPT` are placeholders for a BunkerWeb elsewhere. A provisioned host ignores them: the `projects` entry names the site and its upstream.

## Files

- `template.json` – the BunkerWeb template: the site's settings, and the steps BunkerWeb's web UI shows.
- `docker-compose.yml` – Mattermost Team Edition and PostgreSQL, Mattermost on the host's loopback only.
- `.env.example` – copy to `.env`, then set the database password and the site's URL.

## Validation

Run `jq . template.json` to confirm the template is valid JSON before importing it. Through the WAF, `sudo waf-log mattermost -f` shows its answers live while you log in and post: a 403 there names the rule that blocked a real request.

## Security notes

- Mattermost binds to `127.0.0.1:8065`, not reachable from the public internet except through the WAF when you choose to serve it. Otherwise access it via SSH tunnel or Tailscale only.
- The PostgreSQL password is stored in `.env`, excluded from git by `.gitignore`. Never commit `.env`.
- Mattermost logs are sent to stdout (`MM_LOGSETTINGS_ENABLEFILE: false`) and captured by Docker, which rotates them at `docker_log_max_size` × `docker_log_max_file` (the deployment's `settings.yml`).
- Both containers run with `no-new-privileges:true`.
- Behind the WAF, messages that contain code or SQL can trip the Core Rule Set: `sudo waf-log mattermost --request <Request ID>` names the rule, and the [bunkerweb README](../../roles/bunkerweb/README.md#when-the-waf-blocks-someone-it-should-not) shows how to exclude it for one path.

---

<p align="center">
  <a href="../README.md">All samples</a>
</p>
