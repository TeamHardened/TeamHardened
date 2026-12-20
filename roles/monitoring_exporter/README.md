# Role: monitoring_exporter

![Layer: detection](../../docs/diagrams/layer-detection.svg)

## In one sentence

node_exporter publishes each server's health (disk space, memory, failed services, disk wear) for the [monitoring server](../monitoring_server/README.md) to collect, and to nobody else.

**Assumes:** a host in the `monitoring_server` inventory group, running that role. **Builds on:** [the firewall](../firewall/README.md), and [WireGuard](../wireguard/README.md) or [Tailscale](../tailscale/README.md) when one is enabled. Off by default (`monitoring_enabled`).

## Concepts

### Metrics, pulled

<details>
<summary>Who can read a host's metrics</summary>

The monitoring server’s Prometheus scrapes each managed host every 30 seconds: with a VPN over plain HTTP to the tunnel address only, without one over HTTPS with a password and a certificate from the controller’s CA. On the host, UFW allows port 9100 from the monitoring server only, and systemd’s IP filter enforces the same even if UFW is changed. node_exporter runs as an unprivileged user with no capabilities on a read-only system and reads /proc, /sys and systemd. A root timer writes S.M.A.R.T. disk health into the textfile directory, which the exporter can read but not write, so it cannot forge a healthy disk. The metrics are read-only, but they map the host, so only the monitoring server may read them.

</details>

![Who can read a host's metrics](diagrams/exporter.svg)

A server that slowly fills its disk, runs out of memory, or whose backup timer has failed for weeks gives no sign until something breaks. **node_exporter** turns those facts into numbers ("metrics") on a small web page; the monitoring server's Prometheus reads ("scrapes") that page every 30 seconds, keeps the history and raises alerts. The exporter only answers; it never sends anything by itself.

### A map for an attacker

The page is read-only, but it lists running services, mount points, the kernel version, network interfaces and disks: reconnaissance gold. So only the monitoring server may read it, enforced twice: by the firewall, and by systemd's own IP filter on the service, which holds even if someone changes the firewall.

### Inside a tunnel, or behind a password

With WireGuard or Tailscale, the exporter listens on the tunnel address only, in plain HTTP: the tunnel already encrypts and authenticates every packet. Without a VPN it listens on all addresses with TLS and a password, using certificates from a small private CA the playbook keeps on the Ansible controller, so Prometheus trusts no public CA for it.

## How this project hardens it

### Security threats addressed

| Threat | Mitigation in the code |
|---|---|
| Anyone on the network reading the host's map | [the port open to the monitoring server only](tasks/firewall.yml#L22 "§doc mexp.firewall"), and [the same in systemd's IP filter](templates/node_exporter.service.j2#L158 "§doc mexp.ipfilter") |
| Scrapes read or altered on the way | [a tunnel, or TLS with a private CA](tasks/transport.yml#L27 "§doc mexp.transport"); [the CA](tasks/tls.yml#L44 "§doc mexp.ca") and [host certificates](tasks/tls.yml#L105 "§doc mexp.host-cert") |
| Anyone who reaches the port reading the metrics | [TLS and a password](templates/web-config.yml.j2#L10 "§doc mexp.web-config") without a VPN |
| A bug in node_exporter becoming root | [a role-owned unit](tasks/install.yml#L110 "§doc mexp.unit"): [no root, no capabilities, a read-only system](templates/node_exporter.service.j2#L102 "§doc mexp.sandbox") |
| A compromised exporter reporting a failing disk as healthy | [the textfile directory written by root only](tasks/install.yml#L51 "§doc mexp.textfile") |
| A forgotten exporter after monitoring is turned off | [stopped and removed](tasks/remove.yml#L22 "§doc mexp.disable"), its firewall rule pruned |

### Security measures in detail

<details id="transport">
<summary><strong>Inside a tunnel, or TLS with a password</strong></summary>

> **WireGuard or Tailscale: the tunnel address only, plain HTTP. No VPN: all addresses, HTTPS and basic auth.**
>
> | Mode | When | Listens on | Who may connect |
> |---|---|---|---|
> | `wireguard` | `wireguard_enabled` | this host's `wireguard_ip` | the monitoring server's `wireguard_ip` |
> | `tailscale` | `tailscale_enabled` (and not WireGuard) | this host's `tailscale0` address | the monitoring server's tailnet address |
> | `tls` | no VPN | all addresses (behind cloud NAT the public address is on no interface) | the monitoring server's `ansible_host` |
>
> In TLS mode Prometheus checks the certificate against the monitoring CA and sends `monitoring_scrape_username` with `vault_monitoring_scrape_password`; the host keeps only a bcrypt hash.
>
> **Configurable:** `monitoring_exporter_port`, `monitoring_scrape_address` (per host), `monitoring_allowed_sources`. **In the code:** [the choice](tasks/transport.yml#L27 "§doc mexp.transport"), [TLS and the password](templates/web-config.yml.j2#L10 "§doc mexp.web-config").

</details>

<details id="certificates-and-the-monitoring-ca">
<summary><strong>A private CA on the controller</strong></summary>

> **The CA lives in `monitoring_pki_dir` on the Ansible controller (0700, git-ignored); host keys are made on each host and never copied.**
>
> The CA (ECDSA P-256, may sign host certificates only) signs each host's certificate request with `serverAuth` only and the scrape address as subjectAltName. A certificate is reissued on any run where it is missing, does not chain to the current CA, does not match the key, names another address, or expires within 30 days; its expiry is also a metric. If the CA key may have leaked, delete `monitoring_pki_dir` and run the full playbook: every certificate is reissued.
>
> **In the code:** [the CA](tasks/tls.yml#L44 "§doc mexp.ca"), [the host certificate](tasks/tls.yml#L105 "§doc mexp.host-cert").

</details>

<details id="firewall">
<summary><strong>Only the monitoring server, twice</strong></summary>

> **UFW allows the port from the monitoring server only, and the unit's `IPAddressDeny=any` / `IPAddressAllow=` drops everyone else even if UFW changes.**
>
> The second filter matters inside a VPN: WireGuard and Tailscale trust their whole interface in UFW, so every mesh or tailnet member passes the firewall; the IP filter still admits only the monitoring server. Where the monitoring services are spread over several hosts, "the monitoring server" means each host that runs Prometheus ([services on several hosts](../monitoring_server/README.md#placement)): a host that runs only Alertmanager or Grafana never scrapes, so it is not admitted. An [outside site](../monitoring_server/README.md#outside-sites) that runs Prometheus is admitted at its VPN address, in the VPN modes only. On the monitoring server itself, its own Prometheus connects from `127.0.0.1`, where the firewall lets only Prometheus' account reach the port ([scraping the monitoring host itself](../monitoring_server/README.md#scraping-the-monitoring-host-itself)); in the VPN modes its exporter listens there as well.
>
> **In the code:** [the UFW rules](tasks/firewall.yml#L22 "§doc mexp.firewall"), [the IP filter](templates/node_exporter.service.j2#L158 "§doc mexp.ipfilter").

</details>

<details id="sandboxing">
<summary><strong>No root: a sandboxed unit of the role's own</strong></summary>

> **The role's unit replaces the package's, which runs node_exporter unsandboxed on every address without authentication.**
>
> It runs as the package's `prometheus` account with no capabilities, no new privileges, a read-only system, hidden processes, only the address families it needs, and a system call allow-list. In TLS mode systemd hands it private copies of the key and web configuration (`LoadCredential=`), so the account cannot read the root-only originals. `systemd-analyze security` rates it 1.5 ("OK"); the package's unit 9.0 ("UNSAFE"). Why each setting is as it is (D-Bus for the systemd collector, `statfs()` on `/home`, `adjtimex` for the time collector) is in the template.
>
> **In the code:** [the unit](tasks/install.yml#L110 "§doc mexp.unit"), [the sandbox](templates/node_exporter.service.j2#L102 "§doc mexp.sandbox").

</details>

<details id="smart-disk-health">
<summary><strong>S.M.A.R.T. disk health</strong></summary>

> **An hourly root timer reads each disk's health and writes it where the exporter can read but not write.**
>
> S.M.A.R.T. queries need raw disk access, so they run as root, with only those two capabilities and no network, from a script reviewed in this repository. The exporter reads the result from the textfile directory (root, 0755), so a compromised exporter cannot report a failing disk as healthy. On VMs without such disks the script reports none, which is not an error.
>
> **Configurable:** `monitoring_smart_enabled`. **In the code:** [the timer](tasks/smart.yml#L18 "§doc mexp.smart"), [the textfile directory](tasks/install.yml#L51 "§doc mexp.textfile").

</details>

<details id="removal">
<summary><strong>Turning it off closes the port</strong></summary>

> **With `monitoring_enabled: false` node_exporter and the S.M.A.R.T. timer are stopped and removed with their units, keys and metrics.**
>
> The scrape-target record on the controller is deleted, and the firewall rule by [rule pruning](../firewall/README.md#rule-pruning) on the same full run. Switching from TLS to a VPN removes the TLS files too.
>
> **In the code:** [the removal](tasks/remove.yml#L22 "§doc mexp.disable").

</details>

## On your runtime

The exporter runs on the host itself, the same with Podman, Docker or Kubernetes. Failed systemd units, including the Podman projects' units, become "failed unit" alerts.

## Check it yourself

1. **It runs, unprivileged:**

   ```bash
   ps -o user=,args= -C node_exporter -C prometheus-node-exporter
   sudo systemd-analyze security prometheus-node-exporter.service | tail -1   # prometheus-node_exporter on openSUSE
   ```

   User `prometheus`, never `root`, and an exposure around 1.5.

2. **Only the monitoring server gets in:**

   ```bash
   sudo ufw show added | grep node_exporter
   curl -sk -o /dev/null -w '%{http_code}\n' https://localhost:9100/metrics    # TLS mode
   ```

   One rule from the monitoring server; `401` without the password (VPN mode: no answer on that address).

3. **The S.M.A.R.T. results:**

   ```bash
   systemctl list-timers node-exporter-smartmon.timer --no-pager
   ls -l /var/lib/node_exporter/textfile_collector/
   ```

   The next hourly run, and `.prom` files owned by root.

## Running it

### Enabling

1. Put a host in the `[monitoring_server]` inventory group (it runs the [monitoring_server](../monitoring_server/README.md) role).
2. Set [`monitoring_enabled: true`](../common/defaults/main/monitoring.yml#L6 "§doc mon.enable-setting").
3. Without a VPN, the exporters need `vault_monitoring_scrape_password` (16+ characters) in `secrets.yml`. The first run generates it when monitoring is on as it creates the vault; for a vault that already exists, add one (`openssl rand -base64 32`).
4. Run the full playbook against all hosts: each exporter records its scrape target on the controller for the monitoring server.

### Collectors and exclusions

The default collectors, plus `systemd` (a "failed unit" alert for any failed service or timer) and `textfile`. Units in `monitoring_excluded_services` are never reported. Other roles may drop their own `*.prom` files into the textfile directory.

## Where it lives in the code

- **Settings you change:** [on or off](../common/defaults/main/monitoring.yml#L6 "§doc mon.enable-setting"); [port, scrape user, S.M.A.R.T., exclusions, alert thresholds](defaults/main.yml#L10 "§doc mexp.settings"); `vault_monitoring_scrape_password` (`secrets.yml`); `monitoring_scrape_address` (`host_vars`, optional).
- **The tasks:** [what the role sets up](tasks/main.yml#L2 "§doc mexp.overview") · [the transport](tasks/transport.yml#L27 "§doc mexp.transport") · [the CA](tasks/tls.yml#L44 "§doc mexp.ca") · [host certificates](tasks/tls.yml#L105 "§doc mexp.host-cert") · [the unit](tasks/install.yml#L110 "§doc mexp.unit") · [the textfile directory](tasks/install.yml#L51 "§doc mexp.textfile") · [S.M.A.R.T.](tasks/smart.yml#L18 "§doc mexp.smart") · [the firewall](tasks/firewall.yml#L22 "§doc mexp.firewall") · [the scrape target](tasks/firewall.yml#L51 "§doc mexp.targets") · [turning it off](tasks/remove.yml#L22 "§doc mexp.disable")
- **Templates:** [the sandbox](templates/node_exporter.service.j2#L102 "§doc mexp.sandbox") · [the IP filter](templates/node_exporter.service.j2#L158 "§doc mexp.ipfilter") · [TLS and the password](templates/web-config.yml.j2#L10 "§doc mexp.web-config")
- **Tests:** the [monitoring_exporter scenario](../../molecule/README.md#moleculemonitoring_exporter--node_exporter-on-managed-hosts) checks the sandbox, 401 without or with a wrong password, the IP filter and removal; the monitoring_server scenario scrapes a real exporter in TLS mode. A real WireGuard or Tailscale tunnel and real S.M.A.R.T. disks are not covered.

## Trade-offs

- **The metrics still map the host** for whoever controls the monitoring server; protect it like the most sensitive host.
- **A private CA on the controller** is one more secret to keep (`monitoring_pki_dir`).
- **The S.M.A.R.T. timer runs as root**, with only raw-disk capabilities and no network.
- **Plain HTTP inside a VPN** relies on the tunnel for confidentiality, by design.

## Going further

- [node_exporter 🡽](https://github.com/prometheus/node_exporter): the collectors and their metrics.
- [The monitoring design](../../docs/design/monitoring-plan.md): the decisions behind both monitoring roles.
- The [monitoring_server](../monitoring_server/README.md) role: what collects these metrics and alerts on them.
