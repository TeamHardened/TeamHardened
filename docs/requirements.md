# System Requirements

## At a glance

| | Minimum | Recommended |
|---|---|---|
| **CPU** | 2 cores | 4 cores |
| **RAM** | 512 MB | 2 GB |
| **Disk** | 8 GB | 20 GB |

The minimum covers a base hardened system with Docker and all default security
tools enabled. The recommended figures leave headroom for Docker container
workloads running alongside scheduled security scans, and enough disk for
1-year log retention as required by PCI-DSS 10.7, SOC 2, and ISO 27001 A.12.4.

---

## What drives resource usage

**RAM** is dominated by ClamAV's signature database (~100 MB resident when
`clamd` is running) and, if enabled, Docker's daemon (~60–120 MB). Everything
else — auditd, fail2ban, syslog-ng, scanning tools — is collectively under
50 MB. The 2 GB recommendation leaves comfortable room for application
containers on top of system daemons.

**Disk** is dominated by three factors: the OS and playbook packages (~4–5 GB
total after provisioning), 1-year security log archives (~2–3 GB at default
weekly rotation with 52 weeks retained), and Docker image and container log
storage (~300 MB per container for logs at `max-size: 50m, max-file: 5`).
The 20 GB recommendation accommodates all three with room for a few container
images.

**CPU** is not a steady-state concern. The 2-core minimum exists because AIDE
and ClamAV scans can saturate a single core during their scheduled weekly
windows; with 2 cores, scans complete in the background without impacting
running containers.

---

## Options that significantly increase requirements

| Option | Additional RAM | Additional Disk | Notes |
|---|---|---|---|
| `gui_enabled: true` | +100–300 MB per active RDP session | +300 MB | Negligible when no session is connected; budget **4 GB RAM** if GUI is enabled |
| `storage_enabled: true` | +50 MB | actual data × `storage_replica_count` | With 2 replicas, a 100 GB dataset needs 100 GB of brick space **per node**; requires `container_mode: swarm` |
| `monitoring_enabled: true` | +50–175 MB | 175 MB at default 1-day retention; ~5 GB at 30 days | Retention grows linearly — use the external Prometheus stack in `docs/monitoring-server/` for anything beyond 7 days |
| `backup_enabled: true` | +30–50 MB (during backup window only) | 30–50% of source data size if using a local repository | CPU-intensive during the scheduled backup window; no steady-state overhead |
| `container_mode: swarm` | +10–20 MB gossip overhead per node | negligible | Requires 3+ nodes for a fault-tolerant manager quorum |

The external **Prometheus + Grafana** monitoring server (`docs/monitoring-server/`)
runs on a separate host. Expect ~50 MB/day of Prometheus storage per monitored
host at the default 10-second scrape interval, and roughly 5 GB total for
90-day retention of a single host.
