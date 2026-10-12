# Role: monitoring_exporter

Installs the Prometheus [node_exporter 🡽](https://github.com/prometheus/node_exporter) on every managed host so a monitoring server can collect host metrics: CPU, memory, disk space and I/O, network, load, failed systemd units, and S.M.A.R.T. disk health. Only the monitoring server may connect, over your VPN when one is enabled, otherwise with TLS and a password.

This is phase 1 of the monitoring design ([docs/design/monitoring-plan.md](../../docs/design/monitoring-plan.md)). The monitoring server itself (Prometheus, Alertmanager and Grafana on the host in the `monitoring_server` inventory group) is the [monitoring_server](../monitoring_server/README.md) role (phase 2).

## What it does

The role always runs and branches on `monitoring_enabled` (`features.yml`), like [cloudflared](../cloudflared/README.md) and [tailscale](../tailscale/README.md).

With `monitoring_enabled: true`:

1. **Chooses the transport** ([Transport](#transport)): the WireGuard or Tailscale address when a VPN is enabled, otherwise TLS + basic auth on all addresses.
2. **TLS mode only:** creates a small monitoring CA on the Ansible controller (once) and gives the host a certificate signed by it ([Certificates](#certificates-and-the-monitoring-ca)).
3. **Installs node_exporter from the distribution's own repository** and runs it from a role-owned, sandboxed systemd unit ([Sandboxing](#sandboxing)).
4. **S.M.A.R.T.** (`monitoring_smart_enabled`): installs smartmontools and an hourly root timer that writes disk health metrics ([S.M.A.R.T. disk health](#smart-disk-health)).
5. **Firewall:** opens the exporter port in UFW to the monitoring server only, and records the scrape target on the controller for the monitoring server role ([Firewall](#firewall)).

With `monitoring_enabled: false` it removes everything again ([Removal](#removal)).

## Security threats addressed

| Threat | Mitigation |
|---|---|
| Reconnaissance: the metrics list running services, mount points, kernel version and interfaces | UFW allows the port from the monitoring server only; systemd's `IPAddressAllow=` drops everyone else even if UFW is changed |
| Eavesdropping on, or tampering with, scrapes across an untrusted network | VPN mode: the WireGuard tunnel encrypts and authenticates. TLS mode: TLS 1.2+ with a certificate from a private CA that Prometheus pins |
| Anyone who can reach the port reading the metrics | TLS mode: HTTP basic auth (bcrypt hash on the host, password in vault). VPN mode: only the monitoring server's VPN address is accepted |
| A bug in node_exporter becoming root on the host | Unprivileged user, no capabilities, read-only file system, seccomp allow-list; `systemd-analyze security` exposure **1.5 (OK)** |
| Forged metrics (e.g. a failing disk reported healthy) by a compromised exporter | The textfile directory is root-owned and read-only to the exporter |
| TLS private key theft by the service account | The key is `root:root 0600`; systemd hands the service a private copy (`LoadCredential=`) |
| A forgotten exporter after monitoring is switched off | The removal path stops it, removes the package, keys and units, and the prune step deletes the firewall rule |

## Transport

Design decision M2 ([monitoring-plan.md](../../docs/design/monitoring-plan.md#3-decisions)):

| Mode | When | node_exporter listens on | Protocol | Who may connect |
|---|---|---|---|---|
| `wireguard` | `wireguard_enabled: true` | this host's `wireguard_ip` only | plain HTTP inside the tunnel | the monitoring server's `wireguard_ip` |
| `tailscale` | `tailscale_enabled: true` (and not WireGuard) | this host's `tailscale0` address only | plain HTTP inside the tunnel | the monitoring server's tailnet address |
| `tls` | no VPN | all addresses, port `monitoring_exporter_port` | HTTPS (TLS 1.2+) + basic auth | the monitoring server's `ansible_host` |

**Why plain HTTP inside a VPN is fine:** WireGuard (also under Tailscale) encrypts every packet and only accepts packets from peers whose public key it knows, so a scrape over the tunnel is already confidential and authenticated. Binding to the VPN address means the port does not exist on the public interface at all.

**Why all addresses in TLS mode:** on many cloud hosts the public IP is NAT'd and not on any interface, so binding to it is impossible. UFW, the IP allow-list, TLS and the password protect the port instead.

**Where the monitoring server's address comes from:** the inventory group `monitoring_server`. In WireGuard mode its `wireguard_ip` (host_vars); in Tailscale mode its `tailscale0` address from facts, or, when it is not in the current run (`--limit`), the address it recorded on the controller the last time it ran ([scrape targets](#scrape-targets-for-the-monitoring-server)); in TLS mode its `monitoring_scrape_address` host_var if set, otherwise its `ansible_host`. Both must be IP addresses. If the monitoring server connects from an address the inventory does not show (NAT, or a server outside the inventory), list it in `monitoring_allowed_sources` (`advanced.yml`) — that replaces the derived list. The play stops with an explanation when no `monitoring_server` host exists or an address cannot be determined. Several `monitoring_server` hosts (e.g. a redundant Prometheus pair) are all allowed.

Tailscale on the first run: the tailscale role enrols the host earlier in the same play, after facts were gathered, so this role re-reads the network facts to find the new `tailscale0` address.

## Firewall

One UFW rule per allowed source: `allow from <monitoring server> to <listen address or any> port 9100 proto tcp`, comment `Prometheus node_exporter scrape from the monitoring server [managed]`. The rules are recorded in `monitoring_exporter_ufw_managed_rules`, so [rule pruning](../firewall/README.md#rule-pruning) deletes them when the address, the mode or `monitoring_enabled` changes (on the next full run).

**On a monitoring server** (a host in `[monitoring_server]`) one more rule and `IPAddressAllow=` entry admit the host's **own** Prometheus container, whose connections come from its fixed address on the stack's scrape network (`.2` in `monitoring_server_scrape_subnet`), not from the host address: `allow from <that address> to <VPN address, or the scrape network's gateway .1 in TLS mode> port 9100`, comment `Prometheus node_exporter scrape from the local Prometheus container [managed]`. Only Prometheus is on that network. Why this design was chosen over host networking is in the [monitoring_server README](../monitoring_server/README.md#scraping-the-monitoring-host-itself).

**Inside a VPN, UFW is not what restricts access.** The [tailscale](../tailscale/README.md) and [wireguard](../wireguard/README.md) roles trust their whole interface in UFW, so every tailnet or mesh member passes UFW. The unit's `IPAddressDeny=any` / `IPAddressAllow=localhost <monitoring server>` (an eBPF filter systemd attaches to the service's own sockets) is what keeps other VPN members out. It is enforced regardless of UFW in every mode, and the molecule test checks it separately from UFW.

## Certificates and the monitoring CA

TLS mode only.

- **The CA** is generated once on the Ansible controller in `monitoring_pki_dir` (default `monitoring-pki/` in the repository, git-ignored): `ca.key` (ECDSA P-256, mode `0600`, directory `0700`), `ca.crt` (10 years, `CA:TRUE, pathlen:0`, may sign host certificates only). The CA key never leaves the controller. **Back it up** together with your vault password, and never commit it — whoever holds it can impersonate any host to the monitoring server.
- **Host keys** are generated on each host (`/etc/node_exporter/tls.key`, `root:root 0600`) and never copied anywhere. The host sends a certificate signing request; the controller signs it with extensions from its own file (`serverAuth` only, `CA:FALSE`, subjectAltName = the scrape address and the inventory hostname), ignoring anything the request asks for.
- **Renewal is automatic** on any run where the certificate is missing, does not chain to the current CA, does not match the host key, was issued for a different address, or expires within 30 days. Certificates are valid 825 days. The expiry is also published as the metric `node_exporter_tls_cert_not_after_timestamp_seconds`, so the monitoring server can warn about hosts the playbook has not reached in a long time.
- **Tool:** the `openssl` command line on both sides (installed on the host by the role; the controller needs it on its `PATH`). The `community.crypto` collection was not added: it would bring a new pinned collection plus the `cryptography` Python library on every host for a handful of commands that `openssl` does idempotently with `creates:` and an explicit renewal check.

### Rotating the CA

If the CA key may have leaked, or is lost: delete `monitoring_pki_dir` on the controller and run the full playbook. A new CA is created, every host's certificate fails the "chains to the current CA" check and is re-issued, and node_exporter restarts. Redeploy the monitoring server in the same run so Prometheus trusts the new `ca.crt`.

### Scrape password

`vault_monitoring_scrape_password` (vault, at least 16 characters; `openssl rand -base64 32`) with user `monitoring_scrape_username` (default `prometheus`). Hosts store only a bcrypt hash in `/etc/node_exporter/web-config.yml` (`root:root 0600`). The bcrypt salt is derived from the host name, so the file does not change on every run, while two hosts never share a hash; it is not derived from the password (that would hand an attacker a fast pre-check). Rotating: change the vault value and run the playbook for all hosts and the monitoring server.

## Sandboxing

The unit has the package's own unit name (`prometheus-node-exporter.service`, `prometheus-node_exporter.service` on openSUSE) and lives in `/etc/systemd/system/`, so it replaces the package's unit — which runs node_exporter without a sandbox, listening on every address without authentication. The role writes it **before** installing the package, so even the first start (Debian/Ubuntu start the service during installation) is the hardened one. Every setting is commented in [templates/node_exporter.service.j2](templates/node_exporter.service.j2). Check it on a host with `systemd-analyze security prometheus-node-exporter.service`.

Measured exposure: **1.5 OK** on Debian 13, Ubuntu 26.04, Rocky Linux 10 and openSUSE Leap 16 (the package's default unit: 9.0 UNSAFE, measured offline on Debian 13).

What was tested and why some options are set the way they are:

| Setting | Decision |
|---|---|
| `User=prometheus` (the package's system account) instead of `DynamicUser=yes` | The systemd collector talks to systemd over D-Bus, and Debian's and Ubuntu's `dbus-daemon` drops connections from a UID it cannot resolve. Dynamic UIDs resolve only through nss-systemd, which those distributions do not enable by default ("connection reset by peer" in testing). A system account works everywhere without changing `/etc/nsswitch.conf`; with the read-only file system it owns nothing it can write |
| `PrivateUsers=yes` | Kept: verified not to break D-Bus authentication |
| `RestrictAddressFamilies=AF_INET AF_INET6 AF_UNIX AF_NETLINK` | `AF_UNIX` is required by the systemd collector (D-Bus) and logging; `AF_NETLINK` by the netdev collector (read-only rtnetlink — without `CAP_NET_ADMIN` it cannot change anything) |
| `ProtectSystem=strict`, `PrivateDevices=yes`, `ProtectKernelTunables=yes` | Kept: the collectors only read `/proc` and `/sys` |
| `ProtectHome=read-only` (not `yes`) | The filesystem collector measures free space with `statfs()` on each mount point; a hidden `/home` would report the wrong size for a separate `/home` partition |
| `ProcSubset=pid` | Not set: collectors read `/proc/stat`, `/proc/meminfo`, `/proc/net/*` and more |
| `ProtectClock=yes` | Not set: it blocks `adjtimex()`, which the timex collector uses read-only to report NTP sync. Without `CAP_SYS_TIME` (the capability set is empty) the call cannot change the clock; only `adjtimex` is added back to the seccomp allow-list |
| `CapabilityBoundingSet=` (empty), `NoNewPrivileges`, `SystemCallFilter=@system-service ~@privileged @resources`, `MemoryDenyWriteExecute`, `ProtectProc=invisible`, `IPAddressDeny/Allow` | Kept |

The molecule test compares the collectors that fail inside the sandbox with an unsandboxed run of the same binary: only collectors for hardware a container lacks (bonding, InfiniBand, ZFS, RAPL, ...) fail, and they fail in both.

## Collectors

- **Defaults** (CPU, memory, disk I/O, filesystems, network, load, pressure, timex, ...).
- **systemd** (`--collector.systemd`): `node_systemd_unit_state` per unit, for "failed unit" alerts — which catches failing backup, scan and update timers too. Excluded via `--collector.systemd.unit-exclude`: node_exporter's defaults (`automount`, `device`, `mount`, `scope`, `slice` units, which come and go by the thousand) plus `monitoring_excluded_services` (shell globs, `*` and `?` only, translated to a regular expression; per-session units by default). Each unit costs five time series, so exclusions also keep the monitoring server's storage small.
- **textfile** (`--collector.textfile.directory=/var/lib/node_exporter/textfile_collector`): `*.prom` files written by root jobs — S.M.A.R.T. health and the certificate expiry. The directory is `root:root 0755`: readable, not writable, by the exporter. Other roles can drop their own metrics there (write a temporary file in the same directory, then rename it).

## S.M.A.R.T. disk health

With `monitoring_smart_enabled: true` (default) the role installs smartmontools and `node-exporter-smartmon.timer`, which runs [files/node-exporter-smartmon.py](files/node-exporter-smartmon.py) hourly as root. The script (standard-library Python, reviewed in this repository rather than vendored) reads `smartctl --json` for every device and writes `smartmon.prom` atomically (temporary file, then rename): overall health (`smartmon_device_smart_healthy`), temperature, power-on hours, reallocated / pending / offline-uncorrectable sectors (ATA), and NVMe critical warnings, media errors, wear and spare capacity. It does not wake sleeping disks (`--nocheck=standby`).

Why root: S.M.A.R.T. queries are raw ATA/SCSI or NVMe admin commands, which need `CAP_SYS_RAWIO` / `CAP_SYS_ADMIN`. The service keeps those two capabilities only, has no network (`PrivateNetwork=yes`), and can write only the textfile directory.

VMs and containers usually have no S.M.A.R.T.-capable disks: the script then reports `smartmon_devices 0` and nothing else — not an error. smartmontools' own `smartd` is left as the distribution configures it (its unit has `ConditionVirtualization=no`, so on VMs it is skipped, not failed).

## Scrape targets for the monitoring server

On every run the role writes `<monitoring_pki_dir>/targets/<inventory_hostname>.json` on the controller:

```json
{
  "host": "web01",
  "mode": "tls",
  "scheme": "https",
  "address": "203.0.113.10",
  "port": 9100,
  "ca_file": "/path/to/repo/monitoring-pki/ca.crt",
  "basic_auth": true
}
```

The [monitoring_server](../monitoring_server/README.md#scraping) role builds Prometheus' target list from these files, so a `--limit` run does not drop hosts, and Tailscale addresses (known only from facts) are remembered. TLS targets are scraped with `ca_file` and `monitoring_scrape_username` / `vault_monitoring_scrape_password`; VPN targets over plain HTTP. The removal path deletes the host's file.

## Variables

| Variable | File | Description |
|---|---|---|
| `monitoring_enabled` | `features.yml` | Install the exporter (default `false`). Needs a host in the `monitoring_server` inventory group. `false` removes it ([Removal](#removal)) |
| `monitoring_exporter_port` | `advanced.yml` | TCP port (default `9100`, the registered node_exporter port) |
| `monitoring_scrape_username` | `advanced.yml` | Basic-auth user in TLS mode (default `prometheus`) |
| `vault_monitoring_scrape_password` | `vault/secrets.yml` | Basic-auth password in TLS mode (16+ characters) |
| `monitoring_pki_dir` | `advanced.yml` | Controller directory for the CA, issued certificates and target records (default `monitoring-pki`, relative to the repository) |
| `monitoring_allowed_sources` | `advanced.yml` | Escape hatch: IPs/CIDRs allowed to scrape, replacing the inventory-derived list. Leave empty unless the monitoring server connects from an address the inventory does not show |
| `monitoring_scrape_address` | `host_vars/<host>.yml` (optional) | The address the monitoring server uses for this host in TLS mode, also put in its certificate (default `ansible_host`) |
| `monitoring_excluded_services` | `advanced.yml` | systemd units (globs) never reported, so they cannot raise "failed unit" alerts |
| `monitoring_smart_enabled` | `advanced.yml` | S.M.A.R.T. collector (default `true`); `false` removes the timer and script, keeps smartmontools |
| `monitoring_alert_*` | `advanced.yml` | Alert thresholds for the monitoring server's [alert rules](../monitoring_server/README.md#alert-rules) (not used by this role) |

Paths and timings that are not settings are in [vars/main.yml](vars/main.yml); package, binary and unit names per OS family in `vars/<family>.yml`.

## Packages and updates

| Distribution | Package | Repository |
|---|---|---|
| Debian 13, Ubuntu 26.04 | `prometheus-node-exporter` (installed without recommends: no `prometheus-node-exporter-collectors` timers) | Debian main / Ubuntu universe |
| Rocky Linux 10, AlmaLinux 10 | `node-exporter` | EPEL 10 (enabled with `epel-release`, as for UFW and restic) |
| openSUSE Leap 16.0 | `golang-github-prometheus-node_exporter` | repo-oss |

All are signed distribution (or EPEL) packages, so they are updated by the distribution's automatic security updates like the rest of the OS ([base role](../base/README.md#automatic-os-security-updates)) — no vendor repository is added. Versions at the time of testing: 1.9.0 (Debian), 1.12.1 (EPEL 10), 1.8.2 (Leap).

## Removal

Setting `monitoring_enabled: false` stops and disables node_exporter and the S.M.A.R.T. timer, removes the package, the role's units (including any `.service.d/` drop-in, so a local override cannot linger), the collector script, `/etc/node_exporter` (key, certificate, web config), `/var/lib/node_exporter`, and the host's target record on the controller. The UFW rule is no longer recorded, so the prune step deletes it on the same full run (on a `--tags` run it stays until the next full run). Kept: smartmontools (a generic admin tool) and the CA on the controller (shared by all hosts).

Switching from TLS to a VPN mode removes the TLS key, certificate and web config too.

## Testing

[molecule/monitoring_exporter/](../../molecule/monitoring_exporter/) runs on Debian 13, Ubuntu 26.04 and Rocky Linux 10 (the Debian container doubles as the monitoring server) and checks: non-root service with no capabilities, exposure score, 401 without or with a wrong password, 200 with the password and the CA (certificate verified for the host's IP), plain HTTP and TLS 1.1 refused, systemd/textfile/S.M.A.R.T./certificate metrics present, no collector broken by the sandbox, UFW rule from the monitoring server only, requests from another host and from another local address dropped, idempotence; then WireGuard mode on a dummy `wg0` interface and the removal path. The same playbooks were run by hand against an openSUSE Leap 16 container. See [molecule/README.md](../../molecule/README.md#moleculemonitoring_exporter--node_exporter-on-managed-hosts).

Not covered by the tests: a real WireGuard or Tailscale tunnel (the VPN mode is simulated with a dummy interface) and S.M.A.R.T. data from real disks (containers have none).
