# Plan: BunkerWeb on every runtime, with an optional database

**Status:** decided (2026-10-12). Phase 1 (Docker, the database option, the UI) implemented and tested; phase 2 (Kubernetes) not started. Supersedes the draft [bunkerweb-rootless-plan.md](bunkerweb-rootless-plan.md) (its findings F1–F3 and decision P7 of [podman-plan.md](podman-plan.md)).

## 1. Why

- **Docker hosts** still run the old role: the scheduler mounts `/var/run/docker.sock` (root-equivalent, and BunkerWeb 1.6's scheduler never uses it), the label autodiscovery the README promises does not run in 1.6, and a comment claims `:ro` makes the socket safe.
- **Podman hosts** (phase 2 of the Podman plan) already generate the WAF's sites from `docker_projects[].waf` and need no socket. Autodiscovery cannot work there: every rootless project has its own container API.
- BunkerWeb keeps its settings in a database (SQLite by default). The admin UI needs that database shared with the scheduler, and a Kubernetes deployment needs a real database server.

## 2. Decisions

| # | Decision |
|---|---|
| B1 | **Docker hosts use the Podman design:** sites from `docker_projects[].waf` (no labels, no socket), multisite settings on the scheduler. |
| B2 | **On Docker, the WAF uses host networking**, so the `waf:` contract is identical on both runtimes: a protected project publishes its upstream on `127.0.0.1:<upstream_port>`. The firewall is the Podman one: public 80/443 redirected to 8080/8443, each upstream accepts only the WAF (UID 101, BunkerWeb's container user, which is the host UID on Docker) and root, and the WAF's egress is DNS + tcp/443. Because the WAF shares the host's network, BunkerWeb's API (127.0.0.1:5000) is protected by an API token and the owner guard. Accepted trade-off: a compromised WAF can reach other services on host loopback. |
| B3 | **Database option** `bunkerweb_database`: `sqlite` (default, as today), `mariadb` (a hardened MariaDB container run by the role), or `external` (an existing MariaDB/MySQL server, TLS required). |
| B4 | **Engine: MariaDB** (BunkerWeb's documented default). |
| B5 | **Kubernetes:** BunkerWeb as the cluster's Ingress controller, installed with its official Helm chart (pinned), with the same `bunkerweb_*` WAF settings and the same database option. Sites come from Ingress resources (`ingressClassName: bunkerweb`, `bunkerweb.io/…` annotations): workloads on a cluster are not playbook-managed, and Kubernetes RBAC decides who may create an Ingress. |
| B6 | **Kubernetes is tested** with a single-node k3s cluster inside a molecule container. |

## 3. Design

### 3.1 The managed MariaDB (`bunkerweb_database: mariadb`)

- **No network at all.** MariaDB runs with `--skip-networking` and `network_mode: none`. It serves BunkerWeb only through a Unix socket in a volume mounted by the scheduler and the UI and nothing else. No port is open on the host, in a pod, or anywhere; the database cannot make or accept a connection.
- **Unprivileged.** Runs directly as the image's `mysql` user (UID 999; `user:`), so it needs no capabilities (the image's entrypoint would otherwise start as root and drop privileges with `gosu`). `cap_drop: ALL`, `no-new-privileges`, pinned by digest.
- **Secrets.** `vault_bunkerweb_db_password` (the BunkerWeb user); the root password is random and never stored (`MARIADB_RANDOM_ROOT_PASSWORD`), because nothing needs it.
- **Data** in a named volume in the WAF account's private home (Podman) or Docker's volume store.

### 3.2 An external database (`bunkerweb_database: external`)

- `vault_bunkerweb_database_uri`: `mariadb+pymysql://user:password@host:port/database`. The role refuses a URI without TLS verification parameters and mounts the server's CA certificate (`bunkerweb_database_ca_file`).
- The firewall needs the server's address: `bunkerweb_database_address` (an IP or CIDR) and port, added to the WAF's egress allow-list. UFW loads rules before DNS works, so no host names.

### 3.3 The admin UI

Allowed when the database is `mariadb` or `external` (it shares the scheduler's database); refused with SQLite, with the explanation. Listens on 127.0.0.1 (or the Tailscale interface with `bunkerweb_ui_open_on_tailscale`); login with the vault credentials.

### 3.4 Kubernetes

- Installed from the first host in the `kube_control_plane` group (or a configured kubeconfig) with `kubernetes.core.helm`, after the cluster exists (this playbook does not bootstrap clusters).
- BunkerWeb as a DaemonSet with hostPorts 80/443, the controller (RBAC limited to what the chart requires), the scheduler, Redis/Valkey (required by BunkerWeb for several instances), and the database: the chart's MariaDB or the external one.
- The same `bunkerweb_*` WAF settings as the other runtimes become the chart's global settings.

## 4. Phases

1. **Docker + database option + UI** (Docker and Podman): shared WAF compose template, host networking and firewall on Docker, MariaDB container, external database, UI with a database. Molecule: the `docker` and `podman` scenarios gain the WAF, the database option and the UI.
2. **Kubernetes:** Helm deployment, a new molecule scenario with k3s.

### Findings from phase 1

- MariaDB's `healthcheck.sh --connect` always tries TCP, so it fails when the server runs with `--skip-networking`; the health check is `mariadb-admin ping` over the socket, with its credentials in an option file inside the data volume.
- Podman's Docker-compatible API splits a health-check argument that contains spaces (`-e "SELECT 1"`), so the check takes no such argument.
- Compose merges `security_opt` lists and rejects duplicates: `podman-project` adds `no-new-privileges` only when the service does not set it already.
- On a Docker host, a unit with `Requires=docker.service` is stopped with Docker and not started again when Docker restarts. BunkerWeb's unit and the projects' units are now also `WantedBy=docker.service` (re-enabled when the unit changes).
- Docker rewrites a loopback-published port to the container's address before the output chain sees it, so the loopback guards match conntrack's original destination.
- The Helm chart (1.1.0) grants its controller get/watch/list on Secrets in every namespace, with no option to narrow it: a decision for phase 2.

## 5. Breaking change for Docker hosts

`bunkerweb_server_names` and project labels no longer configure sites on Docker hosts. A host that enables BunkerWeb without any `waf:` section stops with a message explaining the new `waf:` section. The old role's `bw-data` volume (certificates) is not migrated automatically; the README says how to keep it.
