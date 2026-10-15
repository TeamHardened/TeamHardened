# Role: bunkerweb

![Layer: network edge](../../docs/diagrams/layer-network-edge.svg)

## In one sentence

A web application firewall (WAF) stands between the internet and your web applications, reads every request, and turns away the ones that look like attacks, so a flaw in an application is much harder to reach. This role deploys [BunkerWeb 🡽](https://www.bunkerweb.io/), an NGINX-based WAF, in front of your `docker_projects`.

**Assumes:** [attack surfaces](../../README.md#attack-surfaces) and [defence in depth](../../README.md#defence-in-depth). **Builds on:** the [firewall](../firewall/README.md) (which hands ports 80/443 to the WAF) and the [podman](../podman/README.md) or [docker](../docker/README.md) role (which runs the projects behind it). The design and its decisions are in [docs/design/bunkerweb-plan.md](../../docs/design/bunkerweb-plan.md) .

## Concepts

### What a WAF does that a firewall cannot

The host firewall sees addresses and ports. To it, an order placed in an online shop and an SQL injection attack are the same thing: a connection to port 443. A web application firewall works one level up. It ends the visitor's HTTPS connection itself, reads the whole request (address, headers, body) as the application would, checks it, and only then passes it on. Its checks come in four kinds:

- **Signatures:** patterns of known attacks. The [OWASP Core Rule Set 🡽](https://coreruleset.org/) recognizes SQL injection, cross-site scripting, path traversal and the rest of the OWASP Top 10.
- **Behaviour:** too many requests from one address (rate limits), or too many errors, which is what scanners produce (bad-behaviour bans).
- **Reputation:** addresses that other servers have already seen attacking (the optional CrowdSec feed).
- **Bots:** a small JavaScript challenge that a browser solves without the visitor noticing, and most scripts cannot.

A WAF does not fix a vulnerable application; it makes the vulnerability much harder to reach, and buys time to patch it.

### One address, many sites

The WAF is a **reverse proxy**: visitors connect to it, and it opens its own connection to the application, the **upstream**. One WAF serves many applications at one address by looking at the host name each request asks for (each name is a **site**) and refuses names it does not know. For the WAF to be worth anything, it must be the only way in: here each upstream listens only on the server's loopback address (`127.0.0.1`), where the internet cannot reach it, and the firewall lets only the WAF connect to it.

### Walkthrough: a visitor loads a website

![A visitor loads a website, step by step](diagrams/request.svg)

A request passes six controls before the application sees it:

1. **Firewall** ([firewall](../firewall/README.md)): public port 443 (and 80) is redirected to the WAF's unprivileged port 8443 (8080); every port nothing serves stays closed.
2. **TLS:** BunkerWeb ends the HTTPS connection with the site's certificate, which it obtains and renews from Let's Encrypt.
3. **Site:** a request for a host name that is not one of your sites is refused, which turns away scanners that try every IP address.
4. **Rules:** ModSecurity checks the request against the OWASP Core Rule Set; a match gets `403 Forbidden`. A method you did not allow gets `405`.
5. **Limits:** rate limits, bad-behaviour bans, the bot challenge and (optionally) CrowdSec.
6. **Guard:** the clean request goes to `127.0.0.1:<upstream_port>`, which the firewall opens to the WAF alone; a request that tries to skip the WAF is refused here.

The project then receives the request in its own unprivileged account ([podman](../podman/README.md)). With a [Cloudflare tunnel](#behind-a-cloudflare-tunnel-cloudflared_enabled-true), requests arrive from `cloudflared` on the server itself and still pass steps 2–6.

## How this project hardens it

### Security threats addressed

| Threat | Mitigation in the code |
|---|---|
| OWASP Top 10 (SQLi, XSS, RCE, path traversal, …) | ModSecurity + the OWASP Core Rule Set inspect every request ([global WAF settings](vars/main.yml#L84 "§doc bw.global-settings")) |
| Application-layer floods, scanners, bots | rate limits, bad-behaviour bans and the JavaScript challenge (same settings) |
| Known malicious IPs | the CrowdSec community feed (optional) |
| Scanners probing by IP address | only [known host names](templates/waf-compose.yml.j2#L103 "§doc bw.compose-sites") are served |
| A project reached around the WAF | upstreams on `127.0.0.1` only, and the firewall lets only the WAF connect ([Docker](tasks/docker.yml#L67 "§doc bw.docker-firewall"), [Podman](../podman/tasks/waf.yml#L17 "§doc bw.podman")) |
| A project claiming another's host name | host names come from the inventory, and [each belongs to one site](tasks/sites.yml#L37 "§doc bw.site-checks") |
| A compromised WAF taking over the host | no container-engine socket, every capability dropped, `no-new-privileges` ([the WAF container](templates/waf-compose.yml.j2#L52 "§doc bw.compose-waf")); on Podman hosts an unprivileged account |
| A stolen database password reaching the database | [MariaDB has no network at all](templates/waf-compose.yml.j2#L165 "§doc bw.compose-mariadb") |
| One container's leak exposing every secret | [one secrets file per container](tasks/settings.yml#L84 "§doc bw.secrets") |
| A compromised WAF reading the cluster's Secrets (Kubernetes) | no Ingress controller, [the chart's ClusterRole deleted](templates/k8s-kustomization.yaml.j2#L39 "§doc bw.k8s-clusterrole"), [no API token in any pod](templates/k8s-kustomization.yaml.j2#L57 "§doc bw.k8s-tokens") |
| A compromised WAF pod moving through the cluster (Kubernetes) | [NetworkPolicies](templates/k8s-network-policies.yaml.j2#L23 "§doc bw.k8s-netpol"): each component reaches only what it needs |
| A tampered image or chart | [images pinned by digest](vars/main.yml#L21 "§doc bw.images"), [the chart by SHA-256](vars/main.yml#L66 "§doc bw.chart") |
| Admin UI exposed | off by default; on, it listens on `127.0.0.1` (or the Tailscale interface only) and needs a password |

### Sites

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

The same section works on Docker and Podman hosts. The role [checks every site](tasks/sites.yml#L37 "§doc bw.site-checks") before deploying: a host name belongs to one site only, upstream ports are unique, above 1023 and not the WAF's own, settings are real BunkerWeb setting names, and on Podman hosts the upstream is published on loopback only. Every site gets the [global WAF settings](vars/main.yml#L84 "§doc bw.global-settings") plus its own `settings`.

**Why no autodiscovery:** BunkerWeb can also find sites by watching container labels, but that needs the Docker API (root-equivalent) or a socket proxy, cannot see a Podman host's per-project APIs at all, and would let any project's repository claim any host name. Here only the inventory can, and only superusers edit it.

### The database

BunkerWeb keeps its settings and the admin UI's accounts in a database. The default, `mariadb`, is a MariaDB container next to the WAF [with no network at all](templates/waf-compose.yml.j2#L165 "§doc bw.compose-mariadb"): it talks to the scheduler and the UI through a Unix socket that only they mount, so nothing can connect to it and it cannot connect anywhere. `sqlite` keeps a file instead (no admin UI); `external` uses an existing server over verified TLS. The three choices and their settings are explained [in advanced.yml](../../group_vars/all/advanced.yml#L1011 "§doc bw.database-settings"); the role [checks them](tasks/validate.yml#L36 "§doc bw.validate") before deploying anything.

A WAF that used the earlier `sqlite` default moves to MariaDB on its next run; nothing in the SQLite file is carried over, so Let's Encrypt certificates may be requested again. Set `bunkerweb_database: sqlite` to keep it.

### The admin UI

Off by default. On ([settings](../../group_vars/all/advanced.yml#L1030 "§doc bw.ui-settings")), it needs a database server, listens on `127.0.0.1` (or on the Tailscale interface alone) and asks for the vault credentials; turn on 2FA in the UI. Reach it through an SSH tunnel:

```bash
ssh -L 7000:localhost:7000 admin@your-server.example.com   # then open http://localhost:7000
```

## On your runtime

On every runtime the WAF is the only way in to a protected site: public 80/443 reach BunkerWeb and nothing else, client addresses reach it unchanged (so bans and rate limits hit the real visitor), its processes run as an unprivileged user (UID 101) with every capability dropped, no WAF container holds a container-engine socket, and its outbound traffic is limited to DNS and tcp/443 (Let's Encrypt, rule and blocklist updates, CrowdSec), plus the database server with `external`. How each runtime achieves that differs:

<details>
<summary><strong>Podman</strong> (default) — its own rootless account and network namespace</summary>

The podman role [runs the WAF as an internal project](../podman/tasks/waf.yml#L17 "§doc bw.podman"), `bunkerweb`, under the rootless account `ct-bunkerweb`; UID 101 inside the container maps to an unprivileged ID on the host. The WAF has its own network namespace and reaches each upstream on the host's loopback through a `pasta` forward, [so the connection belongs to its account](templates/waf-compose.yml.j2#L52 "§doc bw.compose-waf"). The firewall's upstream guard then admits `ct-bunkerweb`, the project's own account and root, and nothing else. Updates run through the podman role's update timer, with rollback.

</details>

<details>
<summary><strong>Docker</strong> — on the host's network, guarded by UID</summary>

The WAF runs with Docker Compose on the host's network, so its processes are UID 101 on the host itself and reach upstreams on `127.0.0.1` directly. [The firewall rules](tasks/docker.yml#L67 "§doc bw.docker-firewall") redirect public 80/443 to it, let only UID 101 and root connect to an upstream port or to BunkerWeb's API, and limit its egress. A role change that pins new images takes effect with `systemctl restart bunkerweb`.

</details>

<details id="kubernetes">
<summary><strong>Kubernetes</strong> — from the Helm chart, without its Ingress controller</summary>

The role installs BunkerWeb from its official [Helm chart 🡽](https://github.com/bunkerity/bunkerweb-helm) into an existing cluster, from [the first host of the `[kube_control_plane]` group](tasks/k8s_install.yml#L104 "§doc bw.k8s-kubeconfig"). The playbook does not create the cluster.

**No Ingress controller.** The chart's controller reads Secrets in every namespace and cannot run with less, so a compromised controller could read every Secret in the cluster. Sites therefore come from `bunkerweb_k8s_sites` ([features.yml](../../group_vars/all/features.yml#L451 "§doc bw.feature")), each naming the Service it protects.

**How it runs:** a StatefulSet of BunkerWeb pods, at most one per node, each on its node's ports 80/443 ([hostPort](templates/k8s-kustomization.yaml.j2#L11 "§doc bw.k8s-hostports")); point the sites' DNS at those nodes. The scheduler configures each pod by its stable name and keeps the settings in the database (MariaDB or external; SQLite is refused, because the chart gives the scheduler no persistent volume). Redis shares bans and counters between the pods. The admin UI is a ClusterIP Service only, reached with `kubectl port-forward` and an SSH tunnel.

**What the role changes in the chart**, through a Helm post-renderer: [deletes the ClusterRole](templates/k8s-kustomization.yaml.j2#L39 "§doc bw.k8s-clusterrole") the chart creates even with the controller off, [mounts no API token in any pod](templates/k8s-kustomization.yaml.j2#L57 "§doc bw.k8s-tokens"), and [runs Redis and MariaDB unprivileged](templates/k8s-kustomization.yaml.j2#L71 "§doc bw.k8s-unprivileged") like the other components. [NetworkPolicies](templates/k8s-network-policies.yaml.j2#L23 "§doc bw.k8s-netpol") deny everything in the namespace except each component's own connections; they need a network plugin that enforces them (k3s's built-in one does; plain flannel does not).

**Protect the sites' backends too.** The role does not touch the applications' namespaces. A site's Service is still reachable by any pod that may reach it, which would bypass the WAF. A NetworkPolicy in each application's namespace closes that:

```yaml
apiVersion: networking.k8s.io/v1
kind: NetworkPolicy
metadata: {name: only-the-waf, namespace: shop}
spec:
  podSelector: {matchLabels: {app: shop}
  policyTypes: [Ingress]
  ingress:
    - from:
        - namespaceSelector: {matchLabels: {kubernetes.io/metadata.name: bunkerweb}
          podSelector: {matchLabels: {bunkerweb.io/component: bunkerweb}
```

Re-runs change nothing: [Helm runs only when something changed](tasks/k8s_install.yml#L301 "§doc bw.k8s-upgrade"), and the [cluster secrets are generated once](tasks/k8s_install.yml#L189 "§doc bw.k8s-secrets"). The namespace carries [Pod Security labels](templates/k8s-namespace.yaml.j2#L15 "§doc bw.k8s-podsecurity") that allow the hostPorts and report anything else.

</details>

## Check it yourself

These commands only read or send harmless test requests; they are safe on a production server. Replace `shop.example.com` with one of your sites.

1. **The site is served through the WAF:**

   ```bash
   curl -sI https://shop.example.com/ | head -1
   ```

   Expect your application's normal status line (often `HTTP/2 200` or a redirect).

2. **An attack is refused.** A harmless cross-site-scripting probe:

   ```bash
   curl -s -o /dev/null -w '%{http_code}\n' 'https://shop.example.com/?q=<script>alert(1)</script>'
   ```

   Expect `403`: the OWASP Core Rule Set matched it.

3. **Only the methods you allowed:**

   ```bash
   curl -s -o /dev/null -w '%{http_code}\n' -X QUERY https://shop.example.com/
   ```

   Expect `405` (with the default `bunkerweb_allowed_methods: "GET POST HEAD"`).

4. **Unknown host names get nothing.** From any other machine, using the server's IP address instead of a site name:

   ```bash
   curl -sk -o /dev/null -w '%{http_code}\n' https://203.0.113.10/
   ```

   Expect anything but your site: a `403`, or `000` when the connection is closed.

5. **Nobody skips the WAF.** On the server, as an account that is neither the WAF nor the project (`20001` is the site's `upstream_port`):

   ```bash
   sudo -u nobody curl -s -m 5 http://127.0.0.1:20001/ || echo refused
   ```

   Expect `refused`: the firewall lets only the WAF (and the project's own account on Podman hosts) connect.

6. **What the WAF saw:**

   <details>
   <summary><strong>Podman</strong> (default)</summary>

   ```bash
   sudo podman-project-logs bunkerweb -c bunkerweb-bunkerweb-1 -n 50
   ```

   </details>

   <details>
   <summary><strong>Docker</strong></summary>

   ```bash
   sudo docker logs --tail 50 bunkerweb-bunkerweb-1
   ```

   </details>

   <details>
   <summary><strong>Kubernetes</strong></summary>

   ```bash
   sudo kubectl -n bunkerweb logs bunkerweb-0 --tail 50
   ```

   </details>

   Each request is one line with the visitor's real address and the response code, so the `403`s from step 2 show up here too.

## Running it

### Behind a Cloudflare Tunnel (`cloudflared_enabled: true`)

Point each hostname's tunnel route at `http://localhost:80` in the Cloudflare dashboard ([cloudflared role](../cloudflared/README.md#routing-is-configured-in-the-cloudflare-dashboard)). The firewall's local redirect delivers it to the WAF. BunkerWeb trusts the `CF-Connecting-IP` header (the real visitor) only from loopback and the host's own addresses. A route pointed straight at a project's port can't reach it: the upstream guard refuses cloudflared's account.

### Upgrading BunkerWeb

Versions are pinned, image by image, with their digests: [vars/main.yml](vars/main.yml) and `ci/image-digests.lock`. To upgrade:

1. Change the tags in `vars/main.yml`.
2. Run `ci/check-image-digests.sh update <image:tag>` for each image.
3. Review the result, and commit both files together.
4. Run the playbook.

On Podman hosts the update timer then also restarts the WAF with rollback.

### Migrating a Docker host from earlier versions

The earlier layout (sites from `bunkerweb_server_names` and project labels, Docker publishing 80/443, a Docker socket in the scheduler) is replaced in place on the next run:

- **Sites:** add a `waf:` section to each protected project, and publish its service on `127.0.0.1:<upstream_port>` instead of joining the `bw-services` network.
- **Certificates:** the `bw-data` volume is kept, and the new layout uses it.
- **Removed:** the old UFW route rules for container ports 8080/8443, the auto-update timer and the old `bw.env`. Left in place, those route rules would open any other container that publishes 8080 or 8443.

### Backup

The WAF's data volumes hold certificates and (with SQLite) its settings: `bw-data` on Docker hosts, `bunkerweb_bw-storage` (and `bunkerweb_bw-db` with the managed MariaDB) under `/var/lib/podman-accounts/ct-bunkerweb` on Podman hosts.

## Where it lives in the code

Every setting and implementation detail is explained where it is set.

- **Settings you change:** [turning the WAF on, and Kubernetes sites](../../group_vars/all/features.yml#L451 "§doc bw.feature") (`features.yml`); [WAF tuning](../../group_vars/all/advanced.yml#L958 "§doc bw.settings"), [the database](../../group_vars/all/advanced.yml#L1011 "§doc bw.database-settings"), [the admin UI](../../group_vars/all/advanced.yml#L1030 "§doc bw.ui-settings") and [Kubernetes options](../../group_vars/all/advanced.yml#L1039 "§doc bw.k8s-settings") (`advanced.yml`); [the secrets](../../vault/secrets.yml.example#L158 "§doc bw.vault") (`vault/secrets.yml`); sites in each project's `waf:` section (above).
- **What becomes a BunkerWeb setting:** [the global settings, one per bunkerweb_* variable](vars/main.yml#L84 "§doc bw.global-settings"), with the reason for each.
- **The Compose project** (Docker and Podman), `templates/waf-compose.yml.j2`: [the WAF](templates/waf-compose.yml.j2#L52 "§doc bw.compose-waf") · [the scheduler](templates/waf-compose.yml.j2#L89 "§doc bw.compose-scheduler") · [sites](templates/waf-compose.yml.j2#L103 "§doc bw.compose-sites") · [global settings](templates/waf-compose.yml.j2#L126 "§doc bw.compose-settings") · [Cloudflare real addresses](templates/waf-compose.yml.j2#L136 "§doc bw.compose-cloudflare") · [MariaDB](templates/waf-compose.yml.j2#L165 "§doc bw.compose-mariadb") · [the UI](templates/waf-compose.yml.j2#L192 "§doc bw.compose-ui")
- **The tasks:** [site checks](tasks/sites.yml#L37 "§doc bw.site-checks") · [database, UI and secret checks](tasks/validate.yml#L36 "§doc bw.validate") · [secrets per container](tasks/settings.yml#L84 "§doc bw.secrets") · [Docker hosts: firewall](tasks/docker.yml#L67 "§doc bw.docker-firewall") · [Podman hosts: the WAF project](../podman/tasks/waf.yml#L17 "§doc bw.podman")
- **Kubernetes:** [chart values](templates/k8s-values.yaml.j2#L27 "§doc bw.k8s-values") · [hostPorts](templates/k8s-kustomization.yaml.j2#L11 "§doc bw.k8s-hostports") · [ClusterRole](templates/k8s-kustomization.yaml.j2#L39 "§doc bw.k8s-clusterrole") · [API tokens](templates/k8s-kustomization.yaml.j2#L57 "§doc bw.k8s-tokens") · [unprivileged Redis and MariaDB](templates/k8s-kustomization.yaml.j2#L71 "§doc bw.k8s-unprivileged") · [NetworkPolicies](templates/k8s-network-policies.yaml.j2#L23 "§doc bw.k8s-netpol") · [Pod Security](templates/k8s-namespace.yaml.j2#L15 "§doc bw.k8s-podsecurity") · [which cluster](tasks/k8s_install.yml#L104 "§doc bw.k8s-kubeconfig") · [secrets](tasks/k8s_install.yml#L189 "§doc bw.k8s-secrets") · [install and upgrade](tasks/k8s_install.yml#L301 "§doc bw.k8s-upgrade")
- **Versions:** [images, pinned by digest](vars/main.yml#L21 "§doc bw.images") · [the Helm chart, pinned by SHA-256](vars/main.yml#L66 "§doc bw.chart")

Retired settings (`bunkerweb_server_names`, `bunkerweb_version`, `bunkerweb_crs_paranoia_level` and others) stop the run with an explanation ([validate.yml](tasks/validate.yml#L36 "§doc bw.validate")).

## Trade-offs

- **Docker hosts share the host's network.** On Docker the WAF runs on the host's network, so a compromised WAF can reach other services on the host's loopback. Podman hosts don't have this: the WAF has its own network namespace and account.
- **Kubernetes hostPorts bypass UFW.** A node running a BunkerWeb pod has 80/443 open whatever UFW says; choose those nodes with `bunkerweb_k8s_node_selector`.
- **The bot challenge breaks non-browser clients.** APIs, webhooks and monitoring probes cannot run JavaScript: turn `USE_ANTIBOT` off for those sites in `waf.settings`.
- **Country blocking is coarse.** CDN edges and corporate VPNs can appear to come from a blocked country.
- **A false positive is a rule exclusion, not an off switch.** Turning off the Core Rule Set removes protection from every site; exclude the one rule that misfires instead.

## Going further

- [BunkerWeb documentation 🡽](https://docs.bunkerweb.io/): every setting the `settings` maps accept.
- [OWASP Core Rule Set 🡽](https://coreruleset.org/): what the signatures look for, and how to write an exclusion.
- [OWASP Top 10 🡽](https://owasp.org/www-project-top-ten/): the classes of attack the rules target.
- [docs/design/bunkerweb-plan.md](../../docs/design/bunkerweb-plan.md): the design decisions, and what the tests found.
