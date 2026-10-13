# Role: bunkerweb

Deploys [BunkerWeb 🡽](https://www.bunkerweb.io/), an NGINX-based Web Application Firewall, in front of your `docker_projects`. It provides the OWASP ModSecurity Core Rule Set, automatic Let's Encrypt TLS, rate limiting, bad-behaviour bans, bot challenges, an optional CrowdSec feed, an optional admin UI, and an optional database server for its settings. The design and its decisions are in [docs/design/bunkerweb-plan.md](../../docs/design/bunkerweb-plan.md) .

It runs on both Compose runtimes and on Kubernetes:

- **Docker hosts** (`container_runtime: docker`): this role runs the WAF on the host's network.
- **Podman hosts** (`container_runtime: podman`): the [podman role](../podman/README.md#the-bunkerweb-waf) runs it rootless, as its own account `ct-bunkerweb`, and calls this role only to check and render the configuration.
- **Kubernetes** (`container_mode: kubernetes`): this role installs it into the cluster from BunkerWeb's Helm chart, without the chart's Ingress controller ([Kubernetes](#kubernetes)).

## Security threats addressed

| Threat | Mitigation |
|---|---|
| OWASP Top 10 (SQLi, XSS, RCE, path traversal, …) | ModSecurity + OWASP CRS, every request inspected |
| Application-layer DDoS and floods | Rate limiting (`LIMIT_REQ_RATE`), bad-behaviour bans (`BAD_BEHAVIOR_THRESHOLD`) |
| Bot scraping, credential-stuffing bots | JavaScript challenge (`USE_ANTIBOT`) |
| Known malicious IPs | CrowdSec community threat feed (optional) |
| Oversized bodies, disallowed methods | `MAX_CLIENT_SIZE`, `ALLOWED_METHODS` |
| Expired or self-signed TLS | Automatic Let's Encrypt issuance and renewal |
| Scanners probing by IP address | `DISABLE_DEFAULT_SERVER`: requests for host names that are not a site are refused |
| A project reached around the WAF | Projects publish their upstream on `127.0.0.1` only, and the firewall lets only the WAF (and root) connect to it |
| A project claiming another's host name | Host names are set in the inventory, not in project labels; each name belongs to one site |
| A compromised WAF reading the cluster's Secrets (Kubernetes) | No Ingress controller; the chart's ClusterRole deleted; no API token in any pod |
| A compromised WAF pod moving through the cluster (Kubernetes) | NetworkPolicies: each component reaches only what it needs; DNS through CoreDNS only |
| A compromised WAF taking over the host | No container-engine socket in any WAF container; all capabilities dropped, `no-new-privileges`; on Podman hosts an unprivileged account |
| Admin UI exposed | Off by default; on, it listens on `127.0.0.1` (or the Tailscale interface only) and needs a password |

## Sites

The WAF's sites are the `docker_projects` entries with a `waf:` section, not container labels. Each protected project publishes its service on loopback only:

```yaml
docker_projects:
  - name: shop
    repo: "https://github.com/your-org/shop.git"
    waf:
      server_names: [shop.example.com, www.shop.example.com]
      upstream_port: 20001          # the compose file publishes "127.0.0.1:20001:<container port>"
      settings:                     # optional: BunkerWeb settings for this site only
        USE_ANTIBOT: "no"
```

The same `waf:` section works on Docker and Podman hosts. The role refuses:

- a host name used by two sites;
- an upstream port used twice, below 1024, or equal to the WAF's own 8080/8443;
- setting names that are not BunkerWeb settings (`A-Z0-9_`).

On Podman hosts it also refuses an upstream published anywhere but loopback.

Every site gets the global WAF settings below, plus its own `waf.settings`. Requests for any other host name are refused.

**Why no autodiscovery:**

- **No API access.** BunkerWeb's autoconf watches one container API, so it would need the Docker socket (root-equivalent) or a socket proxy. A Podman host has one API per project, and autoconf couldn't see them at all.
- **No hostname hijacking.** With labels, any project's repository could claim any host name. Here only the inventory can, and only superusers edit it.

## How it runs

| | Docker hosts | Podman hosts |
|---|---|---|
| Runs as | Containers on the host's network; processes are UID 101 on the host | The rootless account `ct-bunkerweb`; UID 101 inside maps to an unprivileged ID |
| Reaches upstreams | `127.0.0.1:<upstream_port>` directly | `127.0.0.1:<upstream_port>` through `pasta` forwards (`-T`) |
| Client addresses | Real (host network) | Real (`pasta`) |
| Public ports | 80/tcp, 443/tcp, 443/udp redirected to 8080/8443 by the firewall | The same |
| Upstream guard | Only UID 101 and root may connect to an upstream port | Only `ct-bunkerweb`, the project's own account and root |
| BunkerWeb API | `127.0.0.1:5000`, token required, reachable by UID 101 and root only | Inside the WAF's own network namespace, token required |
| Egress | DNS and tcp/443 (Let's Encrypt, rule and blocklist updates, CrowdSec), plus the database server with `external` | The same |
| Files | `/opt/bunkerweb/` (root only) | `/etc/podman-host/bunkerweb/` (root:ct-bunkerweb) |
| Updates | `systemctl restart bunkerweb` after a role change pins new images | The podman role's update timer, with rollback |

**Accepted trade-off on Docker:** on the host's network, a compromised WAF can reach other services on the host's loopback. Podman hosts don't have this: the WAF has its own network namespace and account. If the host also runs a service as UID 101, the role warns, because the firewall's WAF rules would apply to it too.

The firewall rules live in UFW's `before.rules` (the `ufw-waf` block on Docker hosts, the `ufw-podman` block on Podman hosts), written through the firewall role's [shared account-rules task](../firewall/tasks/owner_rules.yml) and tested in a throwaway network namespace before UFW loads them.

## Kubernetes

On `container_mode: kubernetes`, the role installs BunkerWeb from its official [Helm chart 🡽](https://github.com/bunkerity/bunkerweb-helm) (pinned version, archive checked against its SHA-256) from the **first host of the `[kube_control_plane]` inventory group**, with the cluster-admin kubeconfig it finds there (`/etc/kubernetes/admin.conf`, `/etc/rancher/k3s/k3s.yaml`, `/etc/rancher/rke2/rke2.yaml`, `/root/.kube/config`) or `bunkerweb_k8s_kubeconfig`. The playbook does not create the cluster.

**Sites come from `bunkerweb_k8s_sites`, not from Ingress objects.** The chart's Ingress controller watches Secrets in every namespace and cannot run with less, so a compromised controller could read every Secret in the cluster. The role doesn't install it. Each site names the Service it protects:

```yaml
bunkerweb_k8s_sites:
  - server_names: [shop.example.com, www.shop.example.com]
    service: shop          # the Service in front of the app
    namespace: shop
    port: 80               # the Service's port
    settings: {}           # extra BunkerWeb settings for this site only
```

**How it runs:**

- BunkerWeb is a StatefulSet of `bunkerweb_k8s_replicas` pods, at most one per node, each listening on its node's ports 80/443 (hostPort). Point the sites' DNS at those nodes. Client addresses are kept.
- The scheduler configures each pod by its stable name (`bunkerweb-0.bunkerweb-internal.bunkerweb.svc…`) and keeps the settings in the database. Redis shares bans and rate-limit counters between the pods.
- `bunkerweb_database` must be `mariadb` (the chart's MariaDB, with a persistent volume) or `external`. SQLite is refused: the chart gives the scheduler no persistent volume, so certificates would be lost on every restart.
- The admin UI is a ClusterIP Service only: `kubectl -n bunkerweb port-forward svc/ui-bunkerweb 7000:7000` on the control-plane host, then an SSH tunnel to it.

**What the role changes in the chart** (a Helm post-renderer, [k8s-kustomization.yaml.j2](templates/k8s-kustomization.yaml.j2)):

- deletes the chart's ClusterRole and its binding: they grant read access to Secrets, Pods and ConfigMaps in every namespace, even with the controller off, and nothing the release runs uses the Kubernetes API;
- mounts no API token in any pod;
- adds the hostPorts, and lets pods have DNS names before they are ready (BunkerWeb is ready only once the scheduler has configured it);
- runs Redis and MariaDB as their images' unprivileged users, like the other components (UID 101): no capabilities, no privilege escalation, the runtime's seccomp profile.

**NetworkPolicies** ([k8s-network-policies.yaml.j2](templates/k8s-network-policies.yaml.j2)): everything in the `bunkerweb` namespace is denied except what each component needs. The policies need a network plugin that enforces them (k3s's built-in one does; plain flannel does not):

| Component | May receive | May reach |
|---|---|---|
| BunkerWeb | the web ports from anywhere; its API from the scheduler and UI | the sites' namespaces, Redis, tcp/443 on the internet |
| Scheduler | nothing | BunkerWeb's API, the database, Redis, tcp/443 on the internet |
| MariaDB | the scheduler and UI | nothing |
| Redis | BunkerWeb and the scheduler | nothing |
| UI | nothing (port-forward only) | BunkerWeb's API, the database |

DNS goes to `kube-system` only, and "the internet" excludes private and link-local ranges, so no component can reach other Services in the cluster, the Kubernetes API or your LAN.

**Protect the sites' backends too.** The role does not touch the applications' namespaces. A site's Service is still reachable by any pod that may reach it, which would bypass the WAF. A NetworkPolicy in each application's namespace closes that:

```yaml
apiVersion: networking.k8s.io/v1
kind: NetworkPolicy
metadata: {name: only-the-waf, namespace: shop}
spec:
  podSelector: {matchLabels: {app: shop}}
  policyTypes: [Ingress]
  ingress:
    - from:
        - namespaceSelector: {matchLabels: {kubernetes.io/metadata.name: bunkerweb}}
          podSelector: {matchLabels: {bunkerweb.io/component: bunkerweb}}
```

**UFW does not control the hostPorts.** Traffic to a node's port 80/443 is redirected to the BunkerWeb pod in `PREROUTING` and passes the cluster's own `FORWARD` rules (kube-proxy, the network plugin), which come before UFW's chains. The ports are open as soon as a BunkerWeb pod runs on the node, whatever `ufw status` says (tested with k3s and UFW active). To keep a node's 80/443 closed, keep BunkerWeb off it with `bunkerweb_k8s_node_selector`.

**Pod Security:** the namespace is labelled `enforce: privileged` because the "baseline" level forbids hostPorts; the pods themselves run unprivileged, and `warn`/`audit: baseline` report anything else.

**Re-runs** change nothing: `helm upgrade` runs only when the chart, the values or the post-renderer changed, or the release is not in the `deployed` state. Secrets (the API token, Redis's password, the UI's session and 2FA keys) are generated once on the control-plane host under `/opt/bunkerweb-k8s/` (root only); a changed Secret restarts the pods that read it.

## The database (`bunkerweb_database`)

| Value | What it is | When to use |
|---|---|---|
| `mariadb` (default) | A MariaDB 11.8 container next to the WAF, run by this role | Most hosts; needed for the admin UI |
| `sqlite` | A file in the scheduler's private volume | One WAF without the admin UI, when you would rather not keep a database password |
| `external` | An existing MariaDB/MySQL server | A shared or managed database (several WAFs, the Kubernetes WAF) |

`mariadb` and `external` need `vault_bunkerweb_db_password`; the role stops with instructions when it is missing. A WAF that used the earlier `sqlite` default moves to MariaDB on its next run: its settings come from `group_vars` as before, but nothing in the SQLite file is carried over (it stays in the scheduler's volume, unused), so Let's Encrypt certificates may be requested again. Set `bunkerweb_database: sqlite` to keep it.

**The managed MariaDB has no network at all.** It runs with `network_mode: none` and `--skip-networking`, and serves the scheduler and the UI through a Unix socket in a volume that only they mount. No port is open anywhere, so nothing can connect to it, and it cannot connect anywhere. It runs directly as the image's `mysql` user (UID 999), so it needs no capabilities. Its root password is random and never stored, because nothing needs it. The BunkerWeb account's password is `vault_bunkerweb_db_password`.

**An external server** is reached over TLS with certificate and host-name verification. Set:

- `bunkerweb_database_host` — the name its certificate is issued for, or its IP address if the certificate has an IP SAN;
- `bunkerweb_database_address` — its IP address or network. The firewall opens it for the WAF only; UFW loads rules before DNS works, so no host names;
- `bunkerweb_database_port`, `bunkerweb_database_name`, `bunkerweb_database_user`;
- `bunkerweb_database_ca_file` — the CA certificate on the control machine;
- `vault_bunkerweb_db_password`.

**Each container holds only the secrets it needs.** The WAF, the scheduler, the database and the UI each get their own env file (`bunkerweb.env`, `scheduler.env`, `db.env`, `ui.env`):

- the API token: the WAF and the scheduler;
- the database connection: the scheduler and the UI;
- the Let's Encrypt contact and the CrowdSec key: the scheduler;
- the UI's admin password: the UI;
- MariaDB's own setup values: the database, which sees nothing else.

## The admin UI (`bunkerweb_ui_enabled`)

The UI needs `bunkerweb_database: mariadb` or `external`, because it shares the scheduler's database. It listens on `127.0.0.1:<bunkerweb_ui_port>`. With `tailscale_enabled` and `bunkerweb_ui_open_on_tailscale`, it listens on all interfaces and UFW opens its port on `tailscale0` alone. Log in with `vault_bunkerweb_ui_user` / `vault_bunkerweb_ui_password`. The password needs lowercase, uppercase, a digit and a special character other than a single quote, 12 characters to 72 bytes. Turn on 2FA in the UI. Its session secret and 2FA keys are kept in their own volume, so recreating the container signs nobody out.

```bash
ssh -L 7000:localhost:7000 admin@your-server.example.com   # then open http://localhost:7000
```

## Variables

All in `group_vars/all/` (`bunkerweb_enabled` in `features.yml`, the rest in `advanced.yml`).

| Variable | Default | Description |
|---|---|---|
| `bunkerweb_enabled` | `false` | Master switch |
| `bunkerweb_auto_lets_encrypt` | `true` | Let's Encrypt for every `waf.server_names` entry (public port 80 must reach the host) |
| `bunkerweb_use_modsecurity` / `_crs` | `true` | ModSecurity engine / OWASP Core Rule Set |
| `bunkerweb_use_bad_behavior` / `_threshold` | `true` / `10` | Ban IPs that produce too many errors |
| `bunkerweb_use_antibot` | `true` | JavaScript challenge (turn off per site for APIs: `waf.settings: {USE_ANTIBOT: "no"}`) |
| `bunkerweb_use_limit_req` / `bunkerweb_limit_req_rate` | `true` / `2r/s` | Per-IP rate limit |
| `bunkerweb_allowed_methods` | `GET POST HEAD` | Allowed HTTP methods, separated by spaces; every other method gets 405 |
| `bunkerweb_max_client_size` | `10m` | Max request body |
| `bunkerweb_use_gzip` | `true` | Compression |
| `bunkerweb_blacklist_countries` | `[]` | ISO 3166-1 alpha-2 codes to block |
| `bunkerweb_use_crowdsec` | `false` | CrowdSec feed (`vault_bunkerweb_crowdsec_api_key`) |
| `bunkerweb_database` | `mariadb` | `mariadb`, `sqlite` or `external` (see above) |
| `bunkerweb_database_*` | | `name`, `user`; for `external`: `host`, `address`, `port`, `ca_file` |
| `bunkerweb_ui_enabled` | `false` | The admin UI (needs a database server) |
| `bunkerweb_ui_port` | `7000` | UI port |
| `bunkerweb_ui_open_on_tailscale` | `true` | Open the UI on `tailscale0` when `tailscale_enabled` |
| `bunkerweb_k8s_sites` | `[]` | Kubernetes: the protected Services (`features.yml`, see [Kubernetes](#kubernetes)) |
| `bunkerweb_k8s_namespace` | `bunkerweb` | Kubernetes: the WAF's namespace |
| `bunkerweb_k8s_replicas` | `1` | Kubernetes: BunkerWeb pods, at most one per node |
| `bunkerweb_k8s_node_selector` | `{}` | Kubernetes: the nodes BunkerWeb may run on (their 80/443 are opened) |
| `bunkerweb_k8s_kubeconfig` | `""` | Kubernetes: cluster-admin kubeconfig on the control-plane host (empty: found automatically) |
| `bunkerweb_k8s_storage_class` | `""` | Kubernetes: StorageClass for the MariaDB and Redis volumes (empty: the default) |
| `bunkerweb_k8s_cluster_domain` | `cluster.local` | Kubernetes: the cluster's DNS domain |
| `helm_version` / `helm_checksum_*` | | Kubernetes: the pinned Helm release (advanced.yml, "Standalone tools") |

Retired: `bunkerweb_server_names` (use `waf:` sections), `bunkerweb_version` and `bunkerweb_auto_update_*` (versions are pinned in `vars/main.yml`), `bunkerweb_log_to_volume` and `bunkerweb_cloudflared_real_ip_from`. The role stops with an explanation if `bunkerweb_server_names` or `bunkerweb_version` is still set.

## Vault secrets (`vault/secrets.yml`)

| Variable | Required when | Description |
|---|---|---|
| `vault_bunkerweb_le_email` | `bunkerweb_auto_lets_encrypt` | Let's Encrypt contact (expiry warnings) |
| `vault_bunkerweb_db_password` | `bunkerweb_database: mariadb` or `external` | 16–128 of `A-Z a-z 0-9 _ . ~ + = -` |
| `vault_bunkerweb_ui_user` / `_password` | `bunkerweb_ui_enabled` | Admin UI login |
| `vault_bunkerweb_crowdsec_api_key` | `bunkerweb_use_crowdsec` | From [app.crowdsec.net 🡽](https://app.crowdsec.net/) |

## Behind a Cloudflare Tunnel (`cloudflared_enabled: true`)

Point each hostname's tunnel route at `http://localhost:80` in the Cloudflare dashboard ([cloudflared role](../cloudflared/README.md#routing-is-configured-in-the-cloudflare-dashboard)). The firewall's local redirect delivers it to the WAF. BunkerWeb trusts the `CF-Connecting-IP` header (the real visitor) only from loopback and the host's own addresses. A route pointed straight at a project's port can't reach it: the upstream guard refuses cloudflared's account.

## Upgrading BunkerWeb

Versions are pinned, image by image, with their digests: [vars/main.yml](vars/main.yml) and `ci/image-digests.lock`. To upgrade:

1. Change the tags in `vars/main.yml`.
2. Run `ci/check-image-digests.sh update <image:tag>` for each image.
3. Review the result, and commit both files together.
4. Run the playbook.

On Podman hosts the update timer then also restarts the WAF with rollback.

## Migrating a Docker host from earlier versions

The earlier layout (sites from `bunkerweb_server_names` and project labels, Docker publishing 80/443, a Docker socket in the scheduler) is replaced in place on the next run:

- **Sites:** add a `waf:` section to each protected project, and publish its service on `127.0.0.1:<upstream_port>` instead of joining the `bw-services` network.
- **Certificates:** the `bw-data` volume is kept, and the new layout uses it.
- **Removed:** the old UFW route rules for container ports 8080/8443, the auto-update timer and the old `bw.env`. Left in place, those route rules would open any other container that publishes 8080 or 8443.

## Backup

The WAF's data volumes hold certificates and (with SQLite) its settings: `bw-data` on Docker hosts, `bunkerweb_bw-storage` (and `bunkerweb_bw-db` with the managed MariaDB) under `/var/lib/podman-accounts/ct-bunkerweb` on Podman hosts.
