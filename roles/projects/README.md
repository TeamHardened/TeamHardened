# Role: projects

![Layer: workloads](../../docs/diagrams/layer-workloads.svg)

## In one sentence

Every project runs its containers as its own unprivileged account, on rootless Podman or rootless Docker, so a project that is broken into cannot reach the other projects, their data or the host's root account.

**Assumes:** [least privilege](../../README.md#principle-of-least-privilege) and [attack surfaces](../../README.md#attack-surfaces). **Builds on:** the [users](../users/README.md) role (project-admins), the [firewall](../firewall/README.md) role (where each project's outgoing traffic is limited) and the [base](../base/README.md) role (alerts). It runs the projects of every Compose host, the hosts whose `container_platform` is `podman` (the default) or `docker`: the engine it picks. The [docker](../docker/README.md) role installs a root Docker daemon only where one is needed: Kubernetes nodes, `container_platform: docker_root` and the monitoring server's own stack.

## Concepts

### Why rootless

<details>
<summary>One daemon as root, or one account per project</summary>

Two ways to run containers. With Docker, one daemon, dockerd, runs as root and serves every project through one socket; whoever can use the socket is effectively root. Projects A and B both run under that daemon, so an escape from project A's containers reaches root: every project and the whole host. With rootless Podman, root only runs projectctl, which switches between accounts and runs no container itself. Each project runs as its own account, ct-a and ct-b, each with its own range of user IDs and a private home. An escape from ct-a's containers lands in the account ct-a: it reaches no other project and not root.

</details>

![One daemon as root, or one account per project](diagrams/accounts.svg)

A container is a process with a private view of the system. The question is what it can do if it breaks out. With Docker's usual setup, every container is started by one daemon running as root, and anything that can talk to that daemon's socket can start a container with full access to the host: one compromised project, or one person with access to the socket, is root. **Rootless** containers have no such daemon. Each project here runs as an ordinary account (`ct-<project>`), so a container that breaks out lands in that account, which owns its own project and nothing else.

### Two engines, one model

Both engines run the same `projects` the same way: the same accounts, ID ranges, image checks, firewall rules, updates and project-admin rights. They differ in one place. **Podman** has no daemon: each container is a child of the account's own systemd user manager. **Docker** always needs a daemon, so each project account runs its **own** `dockerd`, as that account, inside its user namespace. That daemon can only do what the account can, and it serves that one project.

The price of Docker's daemons is memory: **about 110–145 MB per project** while several run (they share program code), 200–230 MB for a lone one, always, against ~20–35 MB per project for Podman ([REQUIREMENTS.md](../../REQUIREMENTS.md#what-each-project-costs)). Ten projects need about 1.1–1.5 GB on Docker before their containers use anything, against 0.2–0.35 GB on Podman. Choose Docker when an image or tool needs Docker's own behaviour; otherwise Podman is lighter.

### User namespaces

Inside a rootless container there still is a "root" and other users. A **user namespace** maps them onto the account: container root is the account itself, and every other container user maps into a range of 65,536 IDs reserved for that account alone (its **subordinate IDs**). No two accounts share a range, so files one project writes are foreign to every other project, and none of them is the host's root.

### Where images come from

<details>
<summary>How an image reaches a project</summary>

Pulled images: the pull account ct-pull downloads images from the registries, such as Docker Hub or GHCR, and the registry checks any digest pins in the Compose file. ct-pull runs no containers and may reach only tcp/443. It saves each image as an archive in the shared hand-off area, named by its image ID. Built images: the project's builder account, ct-build-project, builds from the Dockerfile in that project's repository only and saves the archive in that project's own directory. In both cases root loads the archive into the project account ct-project and checks that the loaded image ID equals the ID that was pulled or built, or refuses it. The project account runs that image ID and pulls nothing itself. The image ID is the hash of the image's configuration, which lists every layer's hash, so a swapped archive cannot pass.

</details>

![How an image reaches a project](diagrams/image-handoff.svg)

A project's account never downloads anything, so a compromised project cannot fetch a tool or replace its own image. What it is handed is checked by its **ID**, a hash over the image's configuration and every layer.

### Each project calls out only where it should

Because each project's traffic leaves the server as that project's account, the firewall can tell projects apart: each one may reach only its own list of outgoing ports, plus DNS. A compromised project cannot reach a database or a server it has no business with, even when another project on the same server may.

## How this project hardens it

### Security threats addressed

| Threat | Mitigation in the code |
|---|---|
| A container escape reaching root or other projects | [one account per project](tasks/accounts.yml#L2 "§doc projects.accounts"), [its own ID range](tasks/accounts.yml#L240 "§doc projects.subids"), [a private home](tasks/accounts.yml#L82 "§doc projects.homes"); [root runs no container](files/projectctl.py#L5 "§doc projects.helper") |
| A root Docker daemon next to the projects | [stopped and masked](tasks/install.yml#L11 "§doc projects.docker-engine"); each account's [own daemon](tasks/dockerd.yml#L2 "§doc projects.dockerd") |
| A container engine socket handed to a container | [refused in Compose files](tasks/inspect.yml#L338 "§doc projects.no-socket") |
| A project taking a host device it was not given (`privileged`, a device in its Compose file, one mounted from `/dev`) | [refused](tasks/inspect.yml#L373 "§doc projects.devices-model"), [and `privileged` with it](tasks/inspect.yml#L352 "§doc projects.no-privileged"); [each listed device its project account's alone](tasks/devices.yml#L2 "§doc projects.devices") |
| A project reaching other projects' services on the host | [no host networking](tasks/inspect.yml#L297 "§doc projects.no-host-net") or [network options](tasks/inspect.yml#L315 "§doc projects.network-modes"); [only DNS, its links and public ports on loopback](../firewall/templates/ufw-owner-rules.j2#L116 "§doc firewall.loopback-only"); [the WAF's upstreams guarded](../firewall/tasks/owner_rules.yml#L2 "§doc firewall.owner-rules"), and [each linked port](tasks/firewall.yml#L63 "§doc projects.link-guards") |
| A broken configuration file taking a service down | [checked in the service's own image before it is used](files/projectctl.py#L2425 "§doc projects.config-check") |
| A swapped or tampered image | [the image ID check](files/projectctl.py#L644 "§doc projects.hand-over"); [the override](files/projectctl.py#L429 "§doc projects.override") runs only verified IDs |
| A look-alike image on another registry | [short names resolve on Docker Hub only](tasks/install.yml#L188 "§doc projects.short-names") |
| A project's WAF labels reaching other sites (their upstreams, names, keys) | [an allowlist with a grammar per value](files/projectctl.py#L970 "§doc projects.waf-labels"), ModSecurity text only as rule removals; [applied and rolled back](files/projectctl.py#L1560 "§doc projects.waf-apply") like a commit |
| A project's BunkerWeb template doing what its labels may not, or reading host files through a symbolic link | [the labels' rules, rule removals only, read without following links](files/projectctl.py#L1219 "§doc projects.waf-template") |
| A compromised project calling out | [per-account egress rules](../firewall/tasks/owner_rules.yml#L2 "§doc firewall.owner-rules"), from [the firewall data](tasks/firewall.yml#L2 "§doc projects.firewall") |
| A setuid program inside a container gaining privileges | [no-new-privileges on every service](files/projectctl.py#L429 "§doc projects.override") |
| A bad image update taking a project down | [health checks, rollback and holds](files/projectctl.py#L2083 "§doc projects.update") |
| A project-admin deleting the root-owned Compose file and writing their own, which the service would run without git | [the Compose files locked (immutable) on production hosts](tasks/lock.yml#L2 "§doc projects.lock"), [unlocked only while git moves them](files/projectctl.py#L802 "§doc projects.unlock") |
| A project-admin planting code that root runs (a git hook) | [git data outside the checkout, root-only](tasks/project_repos.yml#L48 "§doc projects.git-dir") |
| A project-admin's log reader opening a root shell | [a log helper with fixed options and no pager](files/project-logs.py#L5 "§doc projects.logs") |

### Security measures in detail

<details id="separate-accounts">
<summary><strong>One account per project</strong></summary>

> **Each project runs as `ct-<project>`, with its own subordinate ID range and a home only it can read.**
>
> The account owns the project's image store, named volumes and `podman secret`s in `/var/lib/project-accounts/ct-<project>` (mode 0700): Podman's under `.local/share/containers`, Docker's under `.local/share/docker`. Ranges come from a counter that only grows, starting at `projects_subid_base`: two accounts never share IDs, and a deleted account's range is never reused, because files owned by its IDs can outlive it. None of these accounts can log in. Lingering starts each account's systemd user manager, which owns its containers, at boot. Root runs `projectctl`, which only switches between accounts and never runs a container itself.
>
> **Configurable:** `projects_accounts_home`, `projects_subid_base`. **In the code:** [the accounts](tasks/accounts.yml#L2 "§doc projects.accounts"), [ID ranges](tasks/accounts.yml#L240 "§doc projects.subids"), [private homes](tasks/accounts.yml#L82 "§doc projects.homes"), [projectctl](files/projectctl.py#L5 "§doc projects.helper").

</details>

<details id="docker-engine">
<summary><strong>The Docker engine: one rootless daemon per account</strong></summary>

> **Each account's `dockerd` runs as that account, and no root daemon runs beside them.**
>
> Docker CE and its rootless extras come from Docker's repository (Leap: the distribution's packages), with the signing key checked as for the root daemon. The packages also start a root `dockerd`; the role stops and masks it, because a root socket next to rootless projects would undo them. Each account gets a user unit, `docker.service`, that starts `dockerd-rootless.sh` under the account's user manager, with **pasta** networking, which keeps clients' addresses on all four distributions. Its `daemon.json` sends logs to the journal, adds `no-new-privileges`, turns off traffic between containers on the default bridge and Docker's userland proxy, and gives the bridges their own ranges (`projects_docker_bridge`, `projects_docker_address_pool`) so they never collide with a network the host uses. Docker's own iptables rules stay on: in rootless mode they live in the account's network namespace, not the host's. Project accounts' daemons run always; `ct-pull`'s and the builders' run only while they pull or build.
>
> **Configurable:** `container_platform`, `projects_docker_bridge`, `projects_docker_address_pool`, `projects_docker_registry_mirrors`. **In the code:** [the packages, and no root daemon](tasks/install.yml#L11 "§doc projects.docker-engine"), [each account's daemon](tasks/dockerd.yml#L2 "§doc projects.dockerd"), [its unit](templates/dockerd-user.service.j2#L8 "§doc projects.dockerd-unit").

</details>

<details id="verified-images">
<summary><strong>Verified images</strong></summary>

> **A project runs only an image whose ID root checked after the hand-over.**
>
> `ct-pull` pulls every image (a digest-pinned reference, `name:tag@sha256:…`, is checked by the pull itself); a project's builder builds its `build:` services from its own checkout only. Each image is saved as an archive and loaded into the project account, and root checks that the loaded ID equals the pulled or built one. The override root writes for each project points every service at its verified ID, forbids pulls and adds `no-new-privileges`; your Compose file is never changed. (Digests do not survive the hand-over, since saving an image re-encodes its manifest; image IDs do, which is why the override names IDs.)
>
> Docker shows image IDs with a `sha256:` prefix and Podman without; the check compares the same hash either way.
>
> **Configurable:** `containers_no_new_privileges_enabled`; `projects_start_timeout_minutes`, how long a first start, which pulls every image, may take (`auto`, the default: at least 60 minutes, more on a slow host or one whose projects took longer to start before; [the design](../../docs/design/resource-plan.md)). **In the code:** [the supply steps](files/projectctl.py#L631 "§doc projects.image-supply"), [the ID check](files/projectctl.py#L644 "§doc projects.hand-over"), [the override](files/projectctl.py#L429 "§doc projects.override"), [short names](tasks/install.yml#L188 "§doc projects.short-names").

</details>

<details id="firewall">
<summary><strong>Firewall: egress, low ports and the WAF's upstreams</strong></summary>

> **Each account reaches only its own ports, ports below 1024 are redirected, and only the WAF reaches a protected project.**
>
> The rules sit in a block in UFW's `before.rules`, ahead of UFW's own output chain, so a host-wide egress allowance can never open anything for a project; blocked attempts are logged as `[UFW PROJECTS EGRESS BLOCK]` and reported by the [logging](../logging/README.md) role. This applies whatever `firewall_egress_enabled` says; `egress_ports: [{port: any}]` lifts it for one project. An unprivileged account cannot bind a port below 1024, so each such `public_ports` entry is redirected to the port plus `projects_low_port_offset` (443 → 8443), and the target accepts only redirected traffic. A project behind the WAF publishes its upstream on `127.0.0.1`, which only `ct-bunkerweb`, the project's own account and root may reach; `ct-bunkerweb` in turn may reach nothing else on loopback but DNS. Every project account is held to the same: on the host's loopback, and on the host's own addresses (also routed through loopback), it reaches DNS, the ports it links to, and the projects' public ports (a site may call its own public address), and nothing else ([the rule](../firewall/templates/ufw-owner-rules.j2#L116 "§doc firewall.loopback-only")). Services there trust their callers to be local (CrowdSec's API, projects' loopback-only ports), and a project-admin's own `podman run` as the project's account would otherwise reach them. Published ports are not opened by themselves: list them in `public_ports` or `peer_ports`. The block is loaded into a throwaway network namespace before UFW sees it, since a block UFW cannot load would leave the server without a firewall at the next boot.
>
> DNS goes only to the host's own resolver, over loopback, with a `dns_provider`: Podman and rootless Docker give every container the host's address for it, and DNS from an account to any other server is refused, so an image cannot send plain lookups out ([containers' DNS](../dns/README.md#on-your-runtime)).
>
> Two settings narrow it further. `egress_dns: false` takes DNS away too (it can carry data out), so with no `egress_ports` the account sends nothing at all. `public_ports[].interfaces` opens a port, and its redirect, on the listed interfaces alone (a VPN's `wg0` or `tailscale0`, or a LAN interface), so it is invisible from the internet. A public port may belong to one project only, counting the WAF's and `firewall_public_ports`, and never be the SSH port: both are refused.
>
> A service that needs a whole span of ports, such as a phone system sending each call's audio on a port of its own, lists a range (`port: "10000:10999"`, `proto: udp`) in `public_ports`, `peer_ports` or `egress_ports`, and publishes it with Compose's own notation (`"10000-10999:10000-10999/udp"`). Every port in a range counts: a range that overlaps another project's port, or contains the SSH port, is refused like a single port ([the checks](tasks/validate.yml#L666 "§doc projects.public-ports-check"), [how ranges are compared](../common/filter_plugins/ports.py#L2 "§doc common.port-ranges")). Keep a range as small as the service is configured to use: each port in it is open to whoever may reach it.
>
> **Configurable:** `projects[].egress_ports`, `egress_dns`, `public_ports` (and their `interfaces`), `peer_ports`, `projects_low_port_offset`. **In the code:** [no port claimed twice](tasks/validate.yml#L52 "§doc projects.port-claims"), [the firewall data](tasks/firewall.yml#L2 "§doc projects.firewall"), [the rules](../firewall/tasks/owner_rules.yml#L2 "§doc firewall.owner-rules"), [no low ports in Compose files](tasks/inspect.yml#L279 "§doc projects.no-low-ports").

</details>

<details id="updates-and-rollback">
<summary><strong>Updates, rollback and cleanup</strong></summary>

> **Every change reaches a project the same way: checked, backed up, applied under health checks, and rolled back and held if it fails. Cleanup never removes a rollback target.**
>
> The playbook [clones a project's repository](tasks/project_repos.yml#L67 "§doc projects.clone") once, a [sample](../../samples/README.md) like any other, so a fork replaces it by its URL alone; after that, only the updater moves the checkout, every `projects_update_interval_minutes`, without a playbook run. It follows the entry's `branch`, or with none the repository's default branch (main or master); a tag (`branch: v1.0.1`) holds it at that release. Whoever may merge to the project's branch decides what the host runs, so a project-admin's own repository works as well as a superuser's with pull requests. The updater:
>
> 1. **Fetches** the branch and **checks** a new commit's Compose file before anything runs it: no host networking or network options, no engine sockets, no ports below 1024, the WAF's upstream on loopback only, the same refusals a playbook run makes. A commit that fails is **refused**: the checkout stays on the commit applied before, and the commit is **held** (never tried again) until the branch gets a newer one.
> 2. **Pulls and builds** the images, which changes nothing yet.
> 3. If a service's image or its Compose definition changed, **backs up** the project's data first (`backup_enabled`): its checkout, git data and volumes, as a restic snapshot tagged `pre-update`. No backup, no update: the update waits for the next run, with one alert a day while the backup fails.
> 4. **Recreates** each changed service, one at a time in dependency order. Each must pass its health check before the check itself gives up (its `start_period`, then one more try than its `retries`, each an `interval` plus its `timeout`), and never sooner than `rollback_wait_seconds`; a service without a health check only has to be running by then. If one fails, a new commit is rolled back as a whole: the checkout goes back to the commit before, the project with it, and the commit is held. A new image under the same tag (no new commit) rolls back that one service, and the image is held until a different one is published.
>
> Every refusal, rollback and deferral alerts the security list and the project's project-admins. A project-admin's `systemctl restart` runs the last commit applied, and the same checks refuse to start anything else. Root-owned state files record the running image set, `projects_rollback_generations` previous sets, the applied commit and any held one; cleanup removes only images outside those sets, never with the engine's own `image prune`, and volumes are never touched. A data change a new version makes (a database migration) is not undone by a rollback: restore it from the `pre-update` snapshot ([backup role](../backup/README.md#restoring)).
>
> **Configurable:** `projects_update_interval_minutes`, `projects[].update_enabled`, `projects[].rollback_wait_seconds`, `projects_rollback_generations`; `backup_enabled` turns on the backup before updates. **In the code:** [the update and rollback](files/projectctl.py#L2083 "§doc projects.update"), [how long it waits for health](files/projectctl.py#L1856 "§doc projects.health-wait"), [new commits](files/projectctl.py#L779 "§doc projects.commits"), [the Compose checks](files/projectctl.py#L900 "§doc projects.compose-checks"), [the backup before an update](files/projectctl.py#L1627 "§doc projects.pre-update-backup"), [what cleanup keeps](files/projectctl.py#L2042 "§doc projects.cleanup"), [the timer](tasks/services.yml#L36 "§doc projects.update-timer").

</details>

<details id="honeypots-and-log-alerts">
<summary><strong>Honeypots and alerts from a project's log</strong></summary>

> **A project can be a honeypot: warned about when it shares a host, its events banned by CrowdSec and turned into alerts.**
>
> The [honeypot guide](../../samples/honeypot/README.md) runs Cowrie and OpenCanary this way. `exposed_to_attackers: true` makes every run warn while such a project shares the host with others. `crowdsec: cowrie` (or `opencanary`) has CrowdSec read the account's journal lines and ban on the first event ([crowdsec](../crowdsec/README.md)). `log_alerts: {mode, source_field}` has a small helper, run every minute, read the project's JSON events (by its account's UID, so no other account can fake them) and raise alerts through `host-alert`: `immediate`, one per new source address, at most once a day each; `digest`, one summary a day; `report`, one per line in which the project reports something itself (a JSON object with `summary`, and optionally `severity` and `detail`), as the Headscale sample's watch does when someone gains access.
>
> **Configurable:** `projects[].exposed_to_attackers`, `crowdsec`, `log_alerts`. **In the code:** [the placement warning](tasks/inspect.yml#L536 "§doc projects.exposed"), [the alert helper](files/project-log-alerts.py#L3 "§doc projects.log-alerts").

</details>

<details id="waf-labels">
<summary><strong>WAF settings from the project's labels</strong></summary>

> **A project behind the WAF tunes its own site with BunkerWeb's documented labels; anything that could reach other sites is ignored.**
>
> BunkerWeb's documentation configures a site with `bunkerweb.<SETTING>` labels on the application's service ("autoconf"). The same labels work here, on the service that publishes the site's upstream (`waf.upstream_port`, on 127.0.0.1), and reach the WAF the way the rest of a commit reaches the host: checked, then applied by the updater, and rolled back and held if the WAF stops serving the site. Nothing watches a container engine for them: projectctl reads them from the checked Compose model. A label on any other service is ignored, with a note in the update log.
>
> ```yaml
> services:
>   app:
>     labels:
>       bunkerweb.USE_ANTIBOT: "no"                       # an API: clients cannot run JavaScript
>       bunkerweb.MAX_CLIENT_SIZE: "50m"
>       # rule 942100 (SQL injection) misfires on the search form, under /search only:
>       bunkerweb.CUSTOM_CONF_MODSEC_search: >-
>         SecRule REQUEST_FILENAME "@beginsWith /search"
>         "id:1000001,phase:1,pass,nolog,ctl:ruleRemoveById=942100"
>       # a stricter Core Rule Set for this site:
>       bunkerweb.CUSTOM_CONF_MODSEC_CRS_strict: >-
>         SecAction "id:1000002,phase:1,pass,nolog,setvar:tx.blocking_paranoia_level=2"
> ```
>
> One WAF serves every site on the host, holds every site's certificates and reaches every protected upstream, and BunkerWeb puts setting values into its NGINX and Lua configuration as they are. So only these settings are accepted, each value checked against a pattern of its own (numbers within bounds, fixed choices, no quotes, `$`, braces or line breaks where they do not belong):
>
> | Need | Labels |
> |---|---|
> | Bots, bans, rate limits | `USE_ANTIBOT` (`no`, `cookie`, `javascript`, `captcha`), `ANTIBOT_IGNORE_URI`, `USE_BAD_BEHAVIOR`, `BAD_BEHAVIOR_STATUS_CODES`, `_THRESHOLD`, `_COUNT_TIME`, `_BAN_TIME`, `USE_LIMIT_REQ`, `LIMIT_REQ_URL[_n]`, `LIMIT_REQ_RATE[_n]`, `LIMIT_CONN_MAX_HTTP1`/`2`/`3` |
> | Requests | `MAX_CLIENT_SIZE` (up to 10g), `ALLOWED_METHODS`, `REVERSE_PROXY_WS`, `REVERSE_PROXY_BUFFERING`, `REVERSE_PROXY_CONNECT`/`READ`/`SEND_TIMEOUT` |
> | Headers, HTTPS | `CONTENT_SECURITY_POLICY`, `PERMISSIONS_POLICY`, `REFERRER_POLICY`, `X_FRAME_OPTIONS`, `STRICT_TRANSPORT_SECURITY`, `REDIRECT_HTTP_TO_HTTPS` (`yes` only), CORS (`USE_CORS`, `CORS_ALLOW_ORIGIN`, `_METHODS`, `_HEADERS`, `_CREDENTIALS`, `CORS_EXPOSE_HEADERS`, `CORS_MAX_AGE`) |
> | Countries, compression | `WHITELIST_COUNTRY`, `BLACKLIST_COUNTRY`, `USE_GZIP`, `USE_BROTLI` |
> | ModSecurity | `MODSECURITY_SEC_RULE_ENGINE` (`On`, or `DetectionOnly`: logs without blocking, warned about on every playbook run); `CUSTOM_CONF_MODSEC_<name>`: `SecRuleRemoveById <ids>`, `SecRuleUpdateTargetById <id> "!ARGS:<name>"`, or one `SecRule` on `REQUEST_FILENAME`/`REQUEST_URI` with `@beginsWith`, `@streq` or `@endsWith` whose only actions are `id`, `phase`, `pass`, `nolog` and `ctl:ruleRemoveById`, `ctl:ruleRemoveTargetById` or `ctl:ruleRemoveByTag`; `CUSTOM_CONF_MODSEC_CRS_<name>`: a `SecAction` raising `tx.blocking_paranoia_level` |
>
> **Every other label is ignored, never an error:** the same Compose file may run elsewhere, behind another WAF that takes it. The site's names, upstream and certificates (`SERVER_NAME`, `REVERSE_PROXY_HOST`, `AUTO_LETS_ENCRYPT`, …), whitelists (`WHITELIST_*`: they skip every check, not one rule), ModSecurity or its rule sets off (`USE_MODSECURITY`, `USE_MODSECURITY_CRS`, plugins) and every other custom configuration are a superuser's settings here (the inventory's `waf:` section), and get one notice naming them all. A value outside this host's bounds, ModSecurity text outside the forms above (removing the Core Rule Set's setup or blocking rules among them) and any other setting each get a note of their own. The notices are in the update log, in the change alert (or an alert of their own when only they changed), and in `project-help`.
>
> **The superuser's settings win.** A setting the site's `waf.settings` names is not taken from a label. The paranoia level can only be raised: a label below the site's minimum (the paranoia directive in its `waf.settings`, else in `bunkerweb_settings`, 1) is ignored, and the site keeps its minimum. Each rule a label adds gets an ID of its own, so two sites' rules never clash.
>
> **BunkerWeb's own services are ignored.** A Compose file copied from BunkerWeb's examples includes the WAF, its scheduler and autoconf; here [they never start](files/projectctl.py#L343 "§doc projects.ignored-services") (their images are not pulled, they are not checked, and another service's dependency on them is dropped), so the same file still runs elsewhere with a WAF of its own. A host's additions, such as the upstream port on 127.0.0.1, go in a second file: `compose_file` may list several, merged by Compose in order.
>
> Every applied change alerts the security list and the project's admins with the settings before and after, as a warning when it lowers the site's protection (a rule removal, `DetectionOnly`, the antibot challenge, bans or rate limits off). `project-help` shows each site's settings by source; `sudo waf-log <project>` shows what the WAF blocked, by which rule.
>
> **Configurable:** the labels in the project's Compose files; `projects[].waf.settings` (inventory) and `bunkerweb_settings` (the deployment's settings.yml), the paranoia directive in either. **In the code:** [the labels and their checks](files/projectctl.py#L970 "§doc projects.waf-labels"), [applying them](files/projectctl.py#L1560 "§doc projects.waf-apply"), [BunkerWeb's own services ignored](files/projectctl.py#L343 "§doc projects.ignored-services"), [the DetectionOnly warning](tasks/services.yml#L247 "§doc projects.waf-detection-only").

</details>

<details id="waf-settings-from-the-projects-template">
<summary><strong>WAF settings from the project's template</strong></summary>

> **A project may also carry its site's WAF settings as a BunkerWeb template, held to the same rules as its labels.**
>
> BunkerWeb's [community templates 🡽](https://github.com/bunkerity/bunkerweb-templates) describe a site's WAF side in a directory: `template.json`, with the site's `settings` and the `configs` it needs, and those files under `configs/<type>/`. With `template.json` at the root of its repository, a project is such a directory too: its WAF settings import into any BunkerWeb's web UI, and on this host the updater reads them with every commit, as it reads labels. The [WordPress sample](../../samples/wordpress/README.md) is one.
>
> ```text
> template.json                            settings, configs, the web UI's steps
> configs/modsec-crs/app_false_positives.conf
> docker-compose.yml                       the project, as before
> ```
>
> **The labels' rules apply, and the labels win.** A setting from the template is taken only where a label of that name would be, and a label of the same name replaces it. The routing every template carries as a placeholder (`SERVER_NAME`, `USE_REVERSE_PROXY`, `REVERSE_PROXY_HOST`, `REVERSE_PROXY_URL`, `AUTO_LETS_ENCRYPT`) is skipped without a note: the `waf:` section names the site and its upstream. The template's other superuser settings (a whitelist, NGINX snippets in `configs/server-http/`) are ignored with the labels' notice.
>
> **Its ModSecurity files hold rule removals only.** A file in `configs/modsec-crs/` (loaded before the Core Rule Set) may hold rules that remove rules for one path, and the paranoia level (raised, never lowered). A file in `configs/modsec/` (loaded after it) may also hold `SecRuleRemoveById` and `SecRuleUpdateTargetById`. Rules may be written as the templates' guide writes them: over several lines, one action per line, with chained conditions on a query or form field, its name, or the method. Each accepted rule is rebuilt from what the check allows, with an ID of the host's own (so two sites using the same template never clash). Every other directive (widening the content types, other `setvar`s, regular expressions) is ignored, each with a note naming its file and line.
>
> **Only the checkout is read.** Each file is opened without following a symbolic link, so a link in the repository cannot make root read a file elsewhere on the host. Files over 256 KB, or not UTF-8 text, are ignored with a note.
>
> **A superuser's template** is another thing: one the inventory names (`waf.template`, for example a copy of a community template in the deployment's own repository), which is trusted as written, below the site's `waf.settings` ([bunkerweb role](../bunkerweb/README.md#sites)).
>
> **Configurable:** `template.json` and `configs/` in the project's repository. **In the code:** [the template and its checks](files/projectctl.py#L1219 "§doc projects.waf-template"), [labels and template together](files/projectctl.py#L970 "§doc projects.waf-labels").

</details>

<details id="pasta-signal">
<summary><strong>Podman may stop pasta (AppArmor, Ubuntu)</strong></summary>

> **pasta's AppArmor profile gets one rule: it may receive SIGTERM from Podman.**
>
> pasta is the network stack of rootless Podman, one process per account. Podman stops it when the last container on the account's networks stops. The `passt` package's profile for pasta accepts no signal from Ubuntu 26.04's `podman` profile, so Podman can't stop it ("rootless netns: kill network process: permission denied"). Restarting, stopping or recreating a project's only container then fails, and leaves the service down. The rule lets in that one signal from that one sender; what pasta itself may do is unchanged.
>
> The profile reads no local override file, so the rule is added to the packaged profile, between `TeamHardened` markers, and only where both profiles exist. When an update of `passt` changes the profile, the package's new one is left beside it as `usr.bin.pasta.dpkg-dist`, and each run warns until you take it: compare the two, move the `.dpkg-dist` file over the profile, and run the playbook, which adds the rule back.
>
> **In the code:** [the rule and why](tasks/apparmor.yml#L2 "§doc projects.pasta-signal").

</details>

## On your runtime

This role **is** the runtime of every Compose host, on either engine. On Kubernetes nodes, `projects` entries with a `kubernetes:` section describe what the cluster runs (its firewall rules and WAF sites); `container_platform: docker_root` runs no projects.

## Check it yourself

These commands only read.

1. **Each project has its own account and ID range:**

   ```bash
   getent passwd | grep '^ct-' | cut -d: -f1,3,6
   grep '^ct-' /etc/subuid
   ```

   One `ct-<project>` per project (and `ct-pull`, `ct-build-<project>` for building projects), each with its own home under `/var/lib/project-accounts` and its own, non-overlapping range.

2. **Container root is the account, not the host's root:**

   ```bash
   sudo -u ct-<project> podman ps --format '{{.Names}}'      # Podman
   ps -o user= -C conmon | sort | uniq -c
   sudo -u ct-<project> docker ps --format '{{.Names}}'      # Docker
   ps -o user= -C dockerd,containerd | sort | uniq -c
   ```

   The project's containers, and every `conmon` (each Podman container's monitor) or `dockerd` owned by a `ct-…` account, none by `root`.

3. **Each project's outgoing traffic is limited:**

   ```bash
   sudo iptables -S ufw-projects-output | grep -- '-j ufw-projects-uid-'
   sudo iptables -S ufw-projects-uid-$(id -u ct-<project>)
   ```

   One jump per account (`-m owner --uid-owner <uid> -j ufw-projects-uid-<uid>`), and in the project's chain its allowed ports and DNS, then everything else logged (`[UFW PROJECTS EGRESS BLOCK]`) and refused.

4. **The project runs, and its logs are readable:**

   ```bash
   systemctl status project-<project> --no-pager | head -n 3
   sudo project-logs <project> -n 5
   ```

   `active (exited)` or `active (running)`, and the last lines its containers wrote.

5. **A host device belongs to its project** (on a host whose projects list `devices`):

   ```bash
   ls -lL /dev/projects/*/*
   systemctl list-units 'project-device@*' --no-pager
   ```

   Each listed device that is plugged in, owned by its project's account (or the ID its container user maps to), mode `crw-------`, and its unit `active (exited)`.

## Running it

### Writing Compose files for a rootless host

Most Compose files run unchanged. The role checks the rest and stops with an explanation:

| Not allowed | Why | Instead |
|---|---|---|
| A published port below 1024 (`"443:443"`) | An unprivileged account cannot bind it | Publish `"8443:443"` and list 443 in `public_ports` |
| `ssh_port` in `public_ports` or `peer_ports`, or as the target a low port is redirected to | SSH would go to the project: the admins' connections too, a lockout | Move SSH first (`change-ssh-port.yml`), or use another port |
| A port range in `public_ports` that starts below 1024, or has no `proto` (`tcp` or `udp`) | A range is never redirected, and UFW opens a range for one protocol only | Move the range to 1024 or above, and list each protocol on its own entry |
| `network_mode: host` | Rootless host networking shares the host's loopback, where other projects' services listen | Publish the ports it needs |
| `network_mode` with options (`"pasta:-T,9090"`, `"slirp4netns:allow_host_loopback=true"`, `ns:<path>`) | The options can forward containers to services that listen on the host's loopback only ([the check](tasks/inspect.yml#L315 "§doc projects.network-modes")) | Use `connects_to` to reach another project's port |
| Mounting `docker.sock` / `podman.sock` | It would let a container start containers with any setting | Remove the mount |
| `privileged: true` | It would give the containers every device the account can open, and turn off their seccomp filter and SELinux or AppArmor confinement ([the check](tasks/inspect.yml#L352 "§doc projects.no-privileged")) | List a device in the entry's `devices`, a capability in `cap_add` |
| A `devices:` entry the projects entry doesn't list, or a bind mount from `/dev` (but `/dev/null`, `/dev/zero`, `/dev/full`, `/dev/random`, `/dev/urandom`) | A device's driver is kernel code a container could attack; only listed devices reach a project | List it in the entry's `devices` ([Host devices](#host-devices)) |
| `build:` with `dockerfile_inline`, or a context outside the project | The builder reads only the project's checkout | Commit a Dockerfile in the repository |

Also:

- **The checkout is read-only to the project**; keep writable data in named volumes, which live in the account's private home.
- **Keep secrets out of the repository.** Files in the checkout stay world-readable inside the project directory (rootless containers read bind-mounted files through those bits). List them in the entry's `secrets` instead ([Generated secrets](#generated-secrets)), or keep them in named volumes.
- **On SELinux hosts (Rocky, AlmaLinux, openSUSE), the checkout and the generated secrets are labelled for containers** ([the labels](tasks/selinux.yml#L2 "§doc projects.selinux")), so their bind mounts need no `:z` or `:Z`. A file mounted from anywhere else on the host is refused.
- **On SELinux hosts, add `:Z` to a named volume mounted where the image already has files** (`data:/data:Z`). SELinux gives each container a random pair of categories (such as `c438,c477`), and a container may touch only files labelled with its own pair or with none.
  - **The problem:** the first time a volume is empty, Podman fills it with the image's files at that path and labels them with that first container's pair. Files the container writes later get no pair and stay usable. When the container is recreated (after an image update, for example), it gets a new pair and is refused the copied files. It typically fails, or restarts forever, and `sudo ausearch -m AVC` shows "denied".
  - **What `:Z` changes:** at each start, Podman relabels the whole volume with the current container's pair. The files always match the container that uses them, and a process that breaks out of another container still cannot touch them.
  - **When to use `:z` instead:** `:Z` makes a volume private to the container that started last. If two containers mount the same volume, use `:z`, which removes the pair so every container can use it. Other projects still can't reach it, because the volume lives in the project account's private home.
  - Without SELinux (Debian, Ubuntu), both options do nothing. The [WAF](../bunkerweb/README.md) mounts its storage volume with `:Z` for this reason.
- **Mounting the whole project directory** (`./:/app`) into a container running as a non-root user fails: that user cannot enter the directory. Mount a subdirectory.
- **Container logs go to the journal**, which the accounts cannot read, so `podman logs` and `docker logs` show nothing: use `sudo project-logs <project> [-c <container>]`.
- **`build_network: false`** runs a project's `RUN` steps with no network.
- **On a host with more than one network**, give each port its `interfaces`, bind it to its network's address in the Compose file, and name each outbound destination exactly: [A Compose project on more than one network](../../docs/multiple-networks.md#a-compose-project-on-more-than-one-network).
- **Ping and traceroute** (a monitoring project): list each destination in `egress_ports` with `proto: icmp` and no port ([the rule](../firewall/templates/ufw-owner-rules.j2#L194 "§doc firewall.egress-icmp")), and for traceroute also udp `"33434:33534"`. In the Compose file, the service needs `sysctls: {net.ipv4.ping_group_range: "<gid> <gid>"}` with the group ID its user runs as: a rootless container lets no one but root ping, and a range wider than the container's own groups is refused. Traceroute also needs `cap_add: [NET_RAW]` and runs in its UDP mode; the capability holds only inside the container's network namespace, and what leaves still goes through pasta as the project's account. ICMP-mode traceroute (`-I`) shows only the target.
- **On Podman, a container behind a Compose network sees Podman's gateway address**, not the client's. Only `pasta` networking keeps the real address; the [WAF](../bunkerweb/README.md#on-your-runtime) uses it. Docker's daemons use pasta for every published port, so its containers see the client.

### Values for the Compose file

A Compose file often leaves a few values to the host it runs on, such as `${TZ}`, the site's address or a port of the host's choosing. Elsewhere they come from a `.env` file beside it. Here the project's entry gives them, so they live in your deployment with the host's other settings, and changing one takes no fork and no file edited on the server:

```yaml
projects:
  - name: i2pd
    env:
      I2PD_PORT: "24713"
      TZ: Europe/Berlin
```

Compose gets them as its environment, both when the playbook reads the Compose file and whenever projectctl starts or updates the project. They win over the project's own `.env`, whose other values still apply. A changed value restarts the project, since only new containers get it.

They are settings, not secrets: every account on the host can read them in `/etc/projects/projects.json`, and they show in each container's description (`podman inspect`). The playbook refuses ([the check](tasks/validate.yml#L226 "§doc projects.env-check")):

- **a name that looks like a password** (`DB_PASSWORD`, `API_TOKEN`): make it a [secret](#generated-secrets) instead, or one [from the vault](#secrets-from-the-vault);
- **the names Compose and the engine read for themselves** (`COMPOSE_PROFILES`, `DOCKER_HOST`, `LD_PRELOAD`, `PATH`, …): they would change what Compose does, rather than a value in the file;
- **an unquoted `true` or `false`**, which YAML reads as a boolean. Quote those, and numbers with a leading zero, which YAML reads as something else.

### Generated secrets

A database password, an API key between two of the project's own containers: secrets the project needs but no person ever has to know. List their names in the project's entry, and the host makes each one once, at random, before the project first starts ([the code](tasks/accounts.yml#L97 "§doc projects.secrets")):

```yaml
projects:
  - name: blog
    secrets: [db_password]
```

The Compose file uses them as ordinary [Compose secrets 🡽](https://docs.docker.com/compose/how-tos/use-secrets/), mounted read-only at `/run/secrets/<name>`. Most official images read a password from such a file (`MARIADB_PASSWORD_FILE`, `WORDPRESS_DB_PASSWORD_FILE`, `POSTGRES_PASSWORD_FILE`):

```yaml
services:
  db:
    environment:
      MARIADB_PASSWORD_FILE: /run/secrets/db_password
    secrets: [db_password]
secrets:
  db_password:
    file: ./db_password.txt     # elsewhere; on this host, the generated one
```

Whatever source the Compose file gives a listed secret, this host's file replaces it (the projects override), so the same file still runs on another machine with a `db_password.txt` of its own. A secret a service uses that the entry doesn't list must have its file in the checkout: one missing would stop the project at its start, so the run [refuses it first](tasks/inspect.yml#L227 "§doc projects.secret-files"). Each secret is 40 letters and digits, kept in the account's private home (`project-secrets/`, which no other account can open), backed up with the project's volumes, and never changed by the role once made: a database initialised with it would be locked out otherwise. It goes with the account when the project is removed. The [WordPress sample](../../samples/wordpress/README.md) uses two.

A value of your own (a mail provider's password, an API key) belongs in the vault ([below](#secrets-from-the-vault)). To replace a generated one that was exposed ([A secret that was seen is replaced](../users/README.md#a-secret-that-was-seen-is-replaced)), put a new one in place as the project's account with `put-secret`. A superuser or one of the project's project-admins can do this; nothing is shown or recorded:

```bash
sudo -u ct-blog put-secret /var/lib/project-accounts/ct-blog/project-secrets/db_password             # typed at a hidden prompt
sudo -u ct-blog put-secret --generate /var/lib/project-accounts/ct-blog/project-secrets/db_password  # or a new random one
```

If the application keeps its own copy, give it the same new value before restarting. A database, for example, stores its user's password when it is first initialised, and reads the secret file only then. Change that password inside the database to the value now in the file, then restart the project (`sudo systemctl restart project-blog.service`). The [WordPress sample](../../samples/wordpress/README.md#replacing-the-database-password) shows each step for MariaDB. Otherwise the restarted application presents a password the database no longer accepts, or the other way round.

### Secrets from the vault

A secret only you can supply, a mail provider's password or an outside API key, comes from the deployment's vault. The entry names the variable that holds it, and the host writes its value where the project's containers read it ([the code](tasks/accounts.yml#L136 "§doc projects.secrets-given")):

```yaml
projects:
  - name: chat
    secrets:
      - db_password                                             # made on the host
      - { name: smtp_password, var: vault_chat_smtp_password }  # from the vault
```

```bash
ansible-vault edit inventories/production/group_vars/all/secrets.yml
#   vault_chat_smtp_password: "the provider's password"
```

The Compose file uses it as any other secret, at `/run/secrets/smtp_password`. Unlike a generated secret, the vault decides it: each run writes the vault's value, and a changed one restarts the project so its containers get it. A value changed on the host (`put-secret`) is therefore replaced on the next run; change it in the vault instead.

A secret reaches the services whose Compose file names it. To give it to a service whose file doesn't, without forking the file, list that service: `{ name: smtp_password, var: vault_chat_smtp_password, services: [app] }` mounts it into `app` too, at the same path ([the code](files/projectctl.py#L429 "§doc projects.override")). The monitoring server's Grafana gets its [databases' passwords](../monitoring_server/README.md#more-databases-for-grafana) this way. A service the Compose files don't have stops the run.

The entry holds the variable's name, not `"{{ vault_chat_smtp_password }}"`. Ansible prints a whole entry when a check on it fails, and a name in it shows nothing. The value is read only by the task that writes it, which prints nothing about it, even with `-vvv`. The run stops before anything else reads the projects if a variable is missing, empty, or written as `"{{ … }}"` by mistake, naming the project and the secret but not what `var` holds ([the check](tasks/secret_vars.yml#L2 "§doc projects.secret-vars")).

### Configuration files from the host

A service's configuration can come from the deployment rather than from the project's repository: a file the playbook writes from your settings (Prometheus' targets, an application's settings for this host). The entry lists them per service, with the directory where the service reads them ([the setting](../common/defaults/main/projects.yml#L8 "§doc projects.projects-setting")):

```yaml
projects:
  - name: metrics
    configs:
      - service: prometheus
        mount: /etc/prometheus          # replaces the project's own files there
        files:
          prometheus.yml:
            src: metrics/prometheus.yml.j2            # a template in the deployment directory
            check: [promtool, check, config, --syntax-only, /check/file]
          rules/node.yml:
            content: "{{ my_node_rules }}"            # or the text itself
            check: [promtool, check, rules, /check/file]
        on_change: reload               # reload (SIGHUP), restart (the default) or none
```

The host writes them to a directory of the account's home that only root can change, and mounts it read-only where the Compose file mounts its own files, so the same Compose file still runs elsewhere with the repository's. Each file with a `check` is checked before it replaces the one the service reads: the command runs in the service's own verified image (or, with `check_in: <service>`, in another service's of the project: a server image with no shell or writable path cannot check its own file), as the project's account, with no network and no capabilities, on the new file mounted at `/check/file` ([the check](files/projectctl.py#L2425 "§doc projects.config-check")). A file that fails never reaches the service, and the run stops with the checker's message, so a typo in a rule file cannot take Prometheus down. A file that passes is renamed into place, so the service never reads half of one; the service is then reloaded or restarted ([applied](tasks/services.yml#L190 "§doc projects.configs-apply")). A run that stops before that (a failed restart, a lost connection) leaves the change recorded on the host, and the next run applies it ([retried](tasks/configs.yml#L172 "§doc projects.configs-pending")).

A whole directory is mounted, not single files: a file renamed into a mounted directory shows at once, while a single-file mount (what Compose's own `configs:` are, outside Swarm) keeps showing the old file until the container is recreated. Keep passwords out of these files: the playbook prints an entry, its files' text included, when a check on it fails, so give the service its passwords as [secrets from the vault](#secrets-from-the-vault).

**In the code:** [what is checked](tasks/validate.yml#L272 "§doc projects.configs-check"), [the files written](tasks/configs.yml#L2 "§doc projects.configs"), [each checked, then put in place](tasks/configs.yml#L86 "§doc projects.configs-write").

### Links between projects

A project can reach another project's port on this host, such as a dashboard reading a database or Prometheus, without either one opening it to anything else:

```yaml
projects:
  - name: metrics                       # publishes "127.0.0.1:9090:9090"
  - name: dashboard
    connects_to:
      - { project: metrics, port: 9090 }
```

The dashboard's services reach it as `http://metrics:9090` (or `host-loopback:9090`), on either engine ([the override](files/projectctl.py#L512 "§doc projects.links")). The provider must publish the port on `127.0.0.1` only; the firewall then lets only the provider's own account, each project linked to it and root connect to it ([the guard](tasks/firewall.yml#L63 "§doc projects.link-guards")), and the linked project's account reaches no other port on the host's loopback. Every service of the project reaches it, and its services still reach each other on their Compose networks as usual: the account's own network connection to the host (pasta on Podman, the daemon's on rootless Docker) maps an address to the host's loopback, and only an account with links gets that mapping ([pasta's mapping](tasks/accounts.yml#L325 "§doc projects.links-pasta"), [checked against the Compose files](tasks/inspect.yml#L434 "§doc projects.links-model")). The connection then leaves as the project's account, which is what the firewall checks.

A port that is not linked is refused: a service that cannot reach another may simply be missing from `connects_to`. A change to a project's links restarts it, since only new containers get the new address.

The [monitoring samples](../../samples/monitoring/README.md) use both: Prometheus' and Alertmanager's configuration from the host, and Grafana linked to the other two.

### Links to another host, over the VPN

A link can also reach a project on another host of the deployment, when the two hosts share a VPN ([WireGuard](../wireguard/README.md) with a `wireguard_ip` on both, or [Tailscale](../tailscale/README.md) on both):

```yaml
projects:
  - name: dashboard                     # on web1
    connects_to:
      - { project: metrics, port: 9090, host: mon1 }
```

The dashboard's services still reach it as `http://metrics:9090`, which now resolves to `mon1`'s VPN address, so a configuration doesn't change when the provider moves. On `mon1`, `metrics` publishes the port on `127.0.0.1` as for any link; the host adds its own VPN address to that publication ([the override](files/projectctl.py#L534 "§doc projects.vpn-ports")), and its firewall admits each linked host's VPN address to the port, and nothing else. On `web1`, only the dashboard's account (and root) may connect to it: [a guard](tasks/firewall.yml#L73 "§doc projects.remote-link-guards") refuses every other account there, the admins' included, since `mon1` sees only the host's address. A project the consumer's own host runs is always linked on loopback, `host:` or not.

The project linked to must run on a Podman host (`container_platform: podman`, the default); a project on a Docker host may link to it. A rootless Docker daemon binds its ports inside a network namespace of its own, where the host's VPN address doesn't exist, and passes traffic from outside to that namespace's own address, never to a publication on loopback. A Docker project could only be offered to another host by publishing it on every address, so the playbook refuses the link.

Without a shared VPN the playbook refuses the link: the services' passwords, and everything else they send, would cross the internet in plain text ([the check](tasks/validate.yml#L385 "§doc projects.remote-links-check")). Both hosts must be in the same run when they use Tailscale, whose address is read from the host. The provider's VPN address may not exist yet when the project starts at boot, so a host that provides such a link lets ports be bound on an address it doesn't have yet (`net.ipv4.ip_nonlocal_bind`, [why](tasks/firewall.yml#L152 "§doc projects.vpn-bind")); the port answers once the VPN is up, and never listens on a public address.

### Admin ports through an SSH tunnel

A web interface that only admins should use (a dashboard, a database console) is published on `127.0.0.1` and listed in the entry's `admin_ports`:

```yaml
projects:
  - name: dashboard                     # publishes "127.0.0.1:3000:3000"
    project_admins: [alice]
    admin_ports: [3000]
```

An admin then forwards it over SSH from their own computer and opens `http://localhost:3000` there (`project-help` shows the command for each port):

```text
ssh -p <ssh port> -L 3000:127.0.0.1:3000 alice@<host>
```

The port gets a guard like a linked port's: the firewall lets only the superusers, the project's own project-admins, the project's account (and the projects linked to it) and root connect ([the guard](tasks/firewall.yml#L66 "§doc projects.admin-port-guards")). The tunnel's connection is made on the host by the admin's own SSH session, as the admin, so the guard admits them by group. Every other account on the host, a service's or another project's, is refused, so the interface's own password is not the only thing between it and anything else that runs here. The port must be published on `127.0.0.1` only.

### Host devices

A project can be given a device plugged into the host: a LoRa radio on USB (an RNode), a serial adapter, a Zigbee stick. List it in the project's entry, found by what the device says about itself:

```yaml
projects:
  - name: mesh
    devices:
      - name: rnode                 # its name here: a-z, 0-9 and _
        service: rnsd               # the service that opens it
        path: /dev/ttyRNODE         # where the service finds it (default /dev/<name>)
        match:                      # its udev properties, each matched exactly
          ID_SERIAL: "RAK_Wireless_RAK4631_0123456789ABCDEF"
```

`udevadm info /dev/ttyACM0` (or a name from `ls /dev/serial/by-id/`) lists a device's properties. `ID_SERIAL` (vendor, model and serial number) usually names one device; add `ID_USB_INTERFACE_NUM` when one device shows up as two serial ports. Quote every value, since YAML reads an unquoted `0525` as a number ([the checks](tasks/validate.yml#L452 "§doc projects.devices-check")). `subsystem` (default `tty`, a serial port) says what kind of device it is, such as `hidraw`. A Compose file may ask for the device itself (`devices: ["/dev/ttyUSB0:/dev/ttyRNODE"]`), so that it runs elsewhere too; on this host, the entry's device takes its place at that path.

What the host does with it ([the code](tasks/devices.yml#L2 "§doc projects.devices")):

- **The device is its project's alone.** Whenever it is plugged in, udev makes its project's account the node's owner, with mode 0600 ([the rule](tasks/devices.yml#L162 "§doc projects.device-rules")), so no other project, service or admin can open it. A container keeps its account's own ID but not the account's groups, so the owner, not a group such as `dialout`, is what lets the service in. A service that runs as a container user other than root sets `user:` to that user's ID. The device is then owned by the ID that user maps to on the host, and the container's root no longer opens it.
- **On SELinux hosts** (Rocky, AlmaLinux, openSUSE), the node also gets the label that containers may open. It's set on that one device; no host-wide setting lets containers at every device.
- **The service finds it at `path`.** projectctl mounts the device there ([the override](files/projectctl.py#L478 "§doc projects.devices-override")).
- **When the device is unplugged and plugged in again, the service is recreated.** The device gets a new node, but a running container keeps the old one. Unplugging it raises an alert for the security list and the project's admins, and so does a device that comes back at once, as on a loose cable; the service keeps running without the device meanwhile. A device missing when the project starts is left out, and given to the service when it appears ([what follows it](files/projectctl.py#L2493 "§doc projects.devices-follow")).

A node that any account may open, such as `/dev/net/tun` (a VPN's) or `/dev/fuse`, is passed as it is, at the same path unless `path` says otherwise, and nothing changes its owner: `{name: tun, service: vpn, node: /dev/net/tun}`.

Only listed devices reach a project: a Compose `devices:` entry at another path, a device bind-mounted from `/dev`, and `privileged: true` are refused ([the check](tasks/inspect.yml#L373 "§doc projects.devices-model")). A device's driver is kernel code a container could attack, and what a radio receives belongs to its project.

**What the match is not:** a device's properties are what it claims about itself. Anything plugged in that claims the same serial number gets the same access, so the match keeps your devices apart but doesn't authenticate them. Someone who can plug a device into the host can do much worse anyway; [USBGuard](../base/README.md#usb-devices-nobody-planned-for) (`usbguard_enabled`) limits which devices the kernel accepts at all. With it on, a device plugged in after the run that switched it on is blocked and never reaches its project: allow it once (`sudo usbguard allow-device -p <number>`).

### Project-admins

A project-admin assigned to a project (`projects[].project_admins`) sees their projects when they log in, and `project-help` lists the commands below for their own projects, on this host's engine ([users](../users/README.md#a-command-guide-at-login) role). They may run:

```text
sudo -u ct-<project> podman …                     # the engine (podman or docker),
sudo -u ct-<project> docker …                     #   as that project's account only
sudo systemctl start|stop|restart project-<project>.service
sudo project-logs <project> [-n LINES] [-f] [-c CONTAINER] [-s SINCE]
sudo projectctl update <project>                  # apply the newest commit and images now
sudo waf-log <project> [-n LINES] [-f] [-s SINCE] [--blocked]   # behind the WAF: what it blocked, by which rule
sudo waf-log <project> --request <ID>                         # why the request with that ID (its 403 page) was refused
sudo waf-unban <project> <address>                            # lift a WAF ban on the project's site
```

They reach that project's containers, images, volumes and secrets, and nothing else (on Docker, the account's own daemon, which serves no other project); they cannot run other programs as the account or gain root ([users](../users/README.md) role). Compose changes still go through the project's git branch: on a production host the project's Compose files are immutable (`lsattr` shows an `i`), so not even a project-admin who may write the project's directory can delete one and write their own. It keeps what the project's service runs equal to what git holds, not what a project-admin can do by hand with their engine. To delete a project's directory, clear the flag first (`sudo chattr -i docker-compose.yml .git`). `projectctl update` takes the same steps as the timer's update ([Updates, rollback and cleanup](#updates-and-rollback)), checks, backup and rollback included, for that project only, and only where `update_enabled` is on; it waits while another update or start runs. [`waf-log`](files/waf-log.py#L5 "§doc projects.waf-log") shows the WAF's lines for the project's own host names only (requests, the rules they matched with the field, blocks), never the raw request headers and bodies ModSecurity's audit log keeps. [`waf-unban`](files/waf-unban.py#L5 "§doc projects.waf-unban") lifts a ban on the project's own site only; the [WAF walkthrough](../bunkerweb/README.md#when-the-waf-blocks-someone-it-should-not) puts the steps together.

A project whose start fails is taken down as a whole, so `systemctl stop` always stops everything it runs, and is started again by systemd: a minute later at first, then less and less often, up to once an hour. Its project-admins and the security list get [one alert when it fails](templates/project-notify.j2#L7 "§doc projects.failure-alerts"), another once a day while it keeps failing, and one when it starts again.

### Private registries

Put a registry credentials file (the format `podman login --authfile` and `docker login` write, `{"auths": {…}}`) at `/etc/projects/registry-auth/<project>.json`, owner `root:ct-pull`, mode 0640. That project's images are then pulled with it and handed over through the project's own directory, never the shared one.

### Removing a project

Removing an entry from `projects` and running the playbook stops the project and deletes its accounts **with their homes** (image store, named volumes and secrets), and its checkout and git data. Export what you want to keep first: on Podman `sudo -u ct-<project> podman volume export <volume> > backup.tar`; on either engine, the application's own backup (a database dump), or the [backup](../backup/README.md) role's snapshots.

To take a project off for a while and keep its data, set `keep_data_on_removal: true` in its entry and run the playbook once, **before** removing the entry ([the code](tasks/remove.yml#L14 "§doc projects.keep-data")). Once the entry is gone, nothing says how it was set, so the host records the setting while the project runs. A removed project then loses its service, checkout and builder account, and nothing of it runs, but its account stays, locked as always, with its home and its ID range. Added back under the same name, it finds its volumes and secrets with the same owners. The nightly backup keeps saving them. To delete them for good, list the name in `projects_purge_kept_data` and run the playbook:

```yaml
projects_purge_kept_data: [chat]
```

Kept data belongs to its engine: a project added back after `container_platform` changed is refused, since it would start on empty volumes ([the check](tasks/validate.yml#L559 "§doc projects.keep-data-check")).

### Changing a host's engine

A project's entry is the same on both engines, and so are its account, directory (`projects_dir/<name>`), service (`project-<name>`) and groups. Its images and volumes are not: each engine keeps its own store. The playbook therefore refuses to change `container_platform` while the host has projects. To move them:

1. Back up each project's data the application's own way (a database dump, an export from its admin page).
2. Remove the projects from `projects` and run the playbook: their accounts are deleted, volumes included.
3. Set `container_platform`, add the projects back, run the playbook, and restore the data.

A fresh host with the other engine, with the data restored there, works the same way and keeps the old host running until the new one is ready.

Docker's packages stay installed after a move to Podman, with the root daemon masked so nothing starts it; the run removes what conflicts with Podman (Docker's Compose plugin on Debian and Ubuntu, Docker's files in the accounts' homes).

## Where it lives in the code

- **Settings you change:** [`projects`, the same on every runtime](../common/defaults/main/projects.yml#L8 "§doc projects.projects-setting") and [`container_platform`](../common/defaults/main/host.yml#L16 "§doc projects.platform-setting"); [the project settings](defaults/main.yml#L10 "§doc projects.settings").
- **The tasks:** [settings checked](tasks/validate.yml#L2 "§doc projects.validate") · [Compose files checked](tasks/inspect.yml#L2 "§doc projects.inspect") · [the accounts](tasks/accounts.yml#L2 "§doc projects.accounts") · [SELinux labels](tasks/selinux.yml#L2 "§doc projects.selinux") · [host devices](tasks/devices.yml#L2 "§doc projects.devices") · [locked Compose files](tasks/lock.yml#L2 "§doc projects.lock") · [ID ranges](tasks/accounts.yml#L240 "§doc projects.subids") · [private homes](tasks/accounts.yml#L82 "§doc projects.homes") · [short names](tasks/install.yml#L188 "§doc projects.short-names") · [Docker CE, and no root daemon](tasks/install.yml#L11 "§doc projects.docker-engine") · [each account's dockerd](tasks/dockerd.yml#L2 "§doc projects.dockerd") · [firewall data](tasks/firewall.yml#L2 "§doc projects.firewall") · [configuration files](tasks/configs.yml#L2 "§doc projects.configs") · [the update timer](tasks/services.yml#L36 "§doc projects.update-timer") · [removing a project](tasks/remove.yml#L2 "§doc projects.remove")
- **projectctl** (`files/projectctl.py`): [overview](files/projectctl.py#L5 "§doc projects.helper") · [the override](files/projectctl.py#L429 "§doc projects.override") · [devices followed](files/projectctl.py#L2493 "§doc projects.devices-follow") · [image supply](files/projectctl.py#L631 "§doc projects.image-supply") · [the ID check](files/projectctl.py#L644 "§doc projects.hand-over") · [what cleanup keeps](files/projectctl.py#L2042 "§doc projects.cleanup") · [updates and rollback](files/projectctl.py#L2083 "§doc projects.update"); [the log helper](files/project-logs.py#L5 "§doc projects.logs"); [host-wide Podman settings](templates/containers-hardening.conf.j2#L3 "§doc projects.containers-conf"); [a rootless dockerd's unit](templates/dockerd-user.service.j2#L8 "§doc projects.dockerd-unit")
- **Elsewhere:** [the firewall rules](../firewall/tasks/owner_rules.yml#L2 "§doc firewall.owner-rules") (firewall role), [project-admins' sudo](../users/templates/sudoers_admins.j2#L138 "§doc users.sudo-projects") (users role), [the projects' audit rules](../auditd/templates/audit.rules.j2#L547 "§doc auditd.rules-projects") (auditd role).

| Distribution | Podman | docker-compose (Podman) | Docker (with Compose) |
|---|---|---|---|
| Debian 13 | 5.4 | distribution package | Docker CE from Docker's repository |
| Ubuntu 26.04 | 5.7 | distribution package `docker-compose-v2`, without recommended packages (they would add the Docker engine) | Docker CE from Docker's repository |
| Rocky Linux 10 | 6.1 (10.3) | upstream release, pinned and SHA-256-checked | Docker CE from Docker's repository |
| openSUSE Leap 16.1 | 5.8 | upstream release, pinned and SHA-256-checked | the distribution's `docker`, `docker-rootless-extras` and `docker-compose` |

On Leap the role restores the CPU and memory controls SUSE withholds from user managers, for either engine.

Containers start with **crun** on Debian, Ubuntu and Rocky, on either engine: each Docker daemon is told to use the distribution's crun instead of Docker's own runc. Leap ships only **runc**. Rootless runc looks for the account's systemd user manager through `/proc`, so it starts no container while `/proc` hides other accounts' processes, and on a Leap host with projects the [base role](../base/README.md#each-account-sees-its-own-processes) leaves `/proc` open.

## Trade-offs

- **On Podman, clients' addresses are hidden behind Compose networks**: a container sees Podman's gateway unless it uses `pasta` networking.
- **Docker costs about 110–230 MB of memory per project**, for its daemon; Podman ~20–35 MB.
- **`no-new-privileges` breaks images that need setuid tools** (ping, sudo, mount); `containers_no_new_privileges_enabled: false` turns it off for every project.
- **Updates use `projectctl`, not Podman's own auto-update**, whose rollback on Debian 13's Podman leaves a failed service down.
- **A deleted project loses its volumes** with its account, unless its entry has `keep_data_on_removal: true`; export them first.
- **On Ubuntu, pasta's AppArmor profile is changed** to let Podman stop it ([why](#pasta-signal)): `passt` updates to that profile then wait for you to take them.
- **A host device's service restarts each time the device is plugged in**, since only a new container gets its new node. Devices were tested on Debian (Podman and rootless Docker) and Rocky (SELinux); not yet on Ubuntu or openSUSE.

## Going further

- [Podman rootless tutorial 🡽](https://github.com/containers/podman/blob/main/docs/tutorials/rootless_tutorial.md): how rootless Podman works.
- [Run the Docker daemon as a non-root user 🡽](https://docs.docker.com/engine/security/rootless/): rootless Docker.
- [user_namespaces(7) 🡽](https://man7.org/linux/man-pages/man7/user_namespaces.7.html): the kernel feature behind it.
- [docs/design/podman-plan.md](../../docs/design/podman-plan.md) and [docs/design/rootless-docker-plan.md](../../docs/design/rootless-docker-plan.md): the designs, their decisions and the tests they were built from.
