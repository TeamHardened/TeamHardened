# Monitoring server — moved

The hand-run Prometheus + Grafana Compose stack that used to live here has been replaced by two roles that the playbook runs for you:

- [monitoring_exporter](../../roles/monitoring_exporter/README.md) — node_exporter on every host, reachable only from the monitoring server (VPN, or TLS + basic auth)
- [monitoring_server](../../roles/monitoring_server/README.md) — Prometheus, Alertmanager and Grafana as hardened containers on the host(s) in the `[monitoring_server]` inventory group, with alert rules and alert delivery by email and webhooks

To use them: add the monitoring host to `[monitoring_server]` in `inventory/hosts.ini`, give it `container_mode: compose`, set `monitoring_enabled: true`, put `vault_monitoring_grafana_admin_password` (and, without a VPN, `vault_monitoring_scrape_password`) in the vault, and run the full playbook. If you ran the old stack as a `docker_projects` entry, remove that entry and its containers first. The design is in [docs/design/monitoring-plan.md](../design/monitoring-plan.md).
