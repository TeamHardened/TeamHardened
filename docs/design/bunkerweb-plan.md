# Plan: BunkerWeb on every runtime, with an optional database

**Status:** decided (2026-10-12). Phase 1 (Docker, the database option, the UI) and phase 2 (Kubernetes, without the Ingress controller) implemented and tested. Also settles decision P7 of [podman-plan.md](podman-plan.md): Docker hosts get no label autodiscovery and no Docker socket proxy.

## 1. Why

- **Docker hosts** still run the old role: the scheduler mounts `/var/run/docker.sock` (root-equivalent, and BunkerWeb 1.6's scheduler never uses it), the label autodiscovery the README promises does not run in 1.6, and a comment claims `:ro` makes the socket safe.
- **Podman hosts** (phase 2 of the Podman plan) already generate the WAF's sites from `docker_projects[].waf` and need no socket. Autodiscovery cannot work there: every rootless project has its own container API.
- BunkerWeb keeps its settings in a database (SQLite by default). The admin UI needs that database shared with the scheduler, and a Kubernetes deployment needs a real database server.

## 2. Decisions

| # | Decision |
|---|---|
| B1 | **Docker hosts use the Podman design:** sites from `docker_projects[].waf` (no labels, no socket), multisite settings on the scheduler. |
| B2 | **On Docker, the WAF uses host networking**, so the `waf:` contract is identical on both runtimes: a protected project publishes its upstream on `127.0.0.1:<upstream_port>`. The firewall is the Podman one: public 80/443 redirected to 8080/8443, each upstream accepts only the WAF (UID 101, BunkerWeb's container user, which is the host UID on Docker) and root, and the WAF's egress is DNS + tcp/443. Because the WAF shares the host's network, BunkerWeb's API (127.0.0.1:5000) is protected by an API token and the owner guard. Accepted trade-off: a compromised WAF can reach other services on host loopback. |
| B3 | **Database option** `bunkerweb_database`: `mariadb` (a hardened MariaDB container run by the role; the default since 2026-10-13, `sqlite` before), `sqlite`, or `external` (an existing MariaDB/MySQL server, TLS required). |
| B4 | **Engine: MariaDB** (BunkerWeb's documented default). |
| B5 | **Kubernetes: no Ingress controller.** BunkerWeb runs from its official Helm chart (pinned), but sites come from an Ansible variable (`bunkerweb_k8s_sites`: host names → Service, namespace, port), the same model as `waf:` on Docker and Podman. Replaces the first decision (BunkerWeb as the Ingress controller, 2026-10-12): the chart's controller watches Secrets in every namespace (`list_secret_for_all_namespaces`, whatever `NAMESPACES` says) and crash-loops without that right, so a compromised controller could read every Secret in the cluster. The user chose the variable model over accepting that or carrying a patched controller image (2026-10-13). |
| B6 | **Kubernetes is tested** with a single-node k3s cluster inside a molecule container. |

## 3. Design

### 3.1 The managed MariaDB (`bunkerweb_database: mariadb`)

- **No network at all.** MariaDB runs with `--skip-networking` and `network_mode: none`. It serves BunkerWeb only through a Unix socket in a volume mounted by the scheduler and the UI and nothing else. No port is open on the host, in a pod, or anywhere; the database cannot make or accept a connection.
- **Unprivileged.** Runs directly as the image's `mysql` user (UID 999; `user:`), so it needs no capabilities (the image's entrypoint would otherwise start as root and drop privileges with `gosu`). `cap_drop: ALL`, `no-new-privileges`, pinned by digest.
- **Secrets.** `vault_bunkerweb_db_password` (the BunkerWeb user; since 2026-10-27 generated on the host when the vault has none); the root password is random and never stored (`MARIADB_RANDOM_ROOT_PASSWORD`), because nothing needs it.
- **Data** in a named volume in the WAF account's private home (Podman) or Docker's volume store.

### 3.2 An external database (`bunkerweb_database: external`)

- `vault_bunkerweb_database_uri`: `mariadb+pymysql://user:password@host:port/database`. The role refuses a URI without TLS verification parameters and mounts the server's CA certificate (`bunkerweb_database_ca_file`).
- The firewall needs the server's address: `bunkerweb_database_address` (an IP or CIDR) and port, added to the WAF's egress allow-list. UFW loads rules before DNS works, so no host names.

### 3.3 The admin UI

Allowed when the database is `mariadb` or `external` (it shares the scheduler's database); refused with SQLite, with the explanation. Listens on 127.0.0.1 (or the Tailscale interface with `bunkerweb_ui_open_on_tailscale`); login with the vault credentials.

### 3.4 Kubernetes

Spike (2026-10-13, k3s v1.36.5 in a container, chart 1.1.0): without the controller, the scheduler drives BunkerWeb through `BUNKERWEB_INSTANCES` (a list of host names, one API endpoint each), served the site (200), blocked an XSS probe (403), refused an unknown host name (403), kept the client's address in the log, and re-sent its configuration by itself after the BunkerWeb pod was recreated.

- **Where it runs.** On the first host of the inventory group `kube_control_plane`, with the cluster-admin kubeconfig found there (`/etc/kubernetes/admin.conf`, k3s, RKE2, `/root/.kube/config`, as the CVE scan looks for it) or `bunkerweb_k8s_kubeconfig`. The playbook does not bootstrap clusters.
- **Helm** is installed by the role: a pinned release, checked against its published SHA-256. The chart archive is downloaded by version and checked against the SHA-256 recorded in the role, then installed from the local file. `helm upgrade --install` runs only when the archive, the values or the post-renderer changed (or the release is missing), so re-runs change nothing.
- **BunkerWeb is a StatefulSet** (`bunkerweb_k8s_replicas` pods, at most one per node), so each pod has a stable name the scheduler can list: `bunkerweb-<n>.bunkerweb-internal.<namespace>.svc.<cluster domain>`. It listens on hostPorts 80/443 of its node: a DaemonSet would give its pods no stable names.
- **Post-renderer** (a script using `kubectl kustomize`), for what the chart cannot set:
  - hostPorts 80/443 on the StatefulSet (the chart sets them only on a DaemonSet);
  - `publishNotReadyAddresses` on the headless Service: a pod has no DNS name until it is ready, and BunkerWeb becomes ready only once the scheduler has configured it (in the spike the scheduler could not resolve the pod until this was set);
  - delete the ClusterRole and its binding: the chart creates them even without the controller and binds them to the scheduler's service account (Secrets cluster-wide), and nothing it runs uses them;
  - `automountServiceAccountToken: false` on every pod: none of them calls the Kubernetes API.
- **Images** pinned by digest (the chart writes `repository:tag`, so the tag carries `@sha256:…`), including Redis.
- **Database.** `mariadb` is the chart's MariaDB with a persistent volume, reachable by the scheduler and the UI only (NetworkPolicy); `external` the same external server over verified TLS (CA in a Secret mounted into the scheduler and UI). `sqlite` is refused: the chart gives the scheduler no persistent volume, so certificates and settings would be lost on every restart.
- **Secrets** in one Secret the role applies (`settings.existingSecret`); each pod reads only the keys its manifest references. The API token is generated once and kept.
- **NetworkPolicies by the role** (the chart's own one lets every component reach the internet and does not restrict who reaches MariaDB or Redis): deny all ingress and egress in the namespace, then allow DNS; the web ports of BunkerWeb from anywhere; BunkerWeb's API from the scheduler (and UI); MariaDB from the scheduler and UI; Redis from BunkerWeb and the scheduler; egress from BunkerWeb to each site's namespace and to tcp/443 (rule updates, Let's Encrypt), from the scheduler to tcp/443 and the external database.
- **Not done by the role:** protecting the sites' backends from the rest of the cluster. A Service a site points to is still reachable by any pod allowed to reach it; the README shows a NetworkPolicy for the application's namespace that accepts traffic from the WAF only.
- **UI** optional (needs a database), as a ClusterIP Service only, reached with `kubectl port-forward`.

## 4. Phases

1. **Docker + database option + UI** (Docker and Podman): shared WAF compose template, host networking and firewall on Docker, MariaDB container, external database, UI with a database. Molecule: the `docker` and `podman` scenarios gain the WAF, the database option and the UI.
2. **Kubernetes:** Helm deployment without the controller (B5, §3.4), a new molecule scenario with k3s.

### Findings from phase 1

- MariaDB's `healthcheck.sh --connect` always tries TCP, so it fails when the server runs with `--skip-networking`; the health check is `mariadb-admin ping` over the socket, with its credentials in an option file inside the data volume.
- Podman's Docker-compatible API splits a health-check argument that contains spaces (`-e "SELECT 1"`), so the check takes no such argument.
- Compose merges `security_opt` lists and rejects duplicates: `podman-project` adds `no-new-privileges` only when the service does not set it already.
- On a Docker host, a unit with `Requires=docker.service` is stopped with Docker and not started again when Docker restarts. BunkerWeb's unit and the projects' units are now also `WantedBy=docker.service` (re-enabled when the unit changes).
- Docker rewrites a loopback-published port to the container's address before the output chain sees it, so the loopback guards match conntrack's original destination.
- The Helm chart (1.1.0) grants its controller get/watch/list on Secrets in every namespace, with no option to narrow it, and the controller needs it (see B5).

## 5. Breaking change for Docker hosts

`bunkerweb_server_names` and project labels no longer configure sites on Docker hosts. A host that enables BunkerWeb without any `waf:` section stops with a message explaining the new `waf:` section. The old role's `bw-data` volume (certificates) is not migrated automatically; the README says how to keep it.

### Findings from phase 2

- The chart creates its ClusterRole (Secrets, Pods, Services, ConfigMaps in every namespace) even with the controller disabled, bound to the scheduler's service account, whose token is mounted. The post-renderer deletes both and mounts no token anywhere.
- The StatefulSet template ignores `bunkerweb.hostPorts` (only the DaemonSet sets them), and the headless Service publishes no names for unready pods; both are post-rendered (§3.4).
- **hostPorts bypass UFW.** The hostPort DNAT happens in `PREROUTING` and the forwarded packets are accepted by kube-router/flannel `FORWARD` rules ahead of UFW's chains, so a node's 80/443 are open while a BunkerWeb pod runs there, with UFW active and `routed: deny`. Hence `bunkerweb_k8s_node_selector`, and the README says so.
- `kubectl apply` of a Secret written with `stringData` reports "configured" on every run (the write-only field is always in the patch); the role writes `data` (base64), or every run would restart every pod.
- The test needs a second container as the client: with Docker Desktop on WSL the machine running molecule cannot reach container addresses.
- A fresh cluster refuses pods until the namespace's `default` service account exists, a few seconds after the node is ready.
- BunkerWeb ignores a setting it does not know or whose value fails its regex, with only a warning in the scheduler's log. Two global settings carried over from the 1.4-era role were ignored that way on every runtime: `ALLOWED_METHODS` needs `|` between the methods (the role now joins `bunkerweb_allowed_methods` with it; BunkerWeb's own default also allows `QUERY`), and `MODSECURITY_CRS_PARANOIA_LEVEL` does not exist in 1.6 (`bunkerweb_crs_paranoia_level` is retired, and the role refuses it).

