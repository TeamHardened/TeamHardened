# Changelog

Changes that affect a provisioned host or its configuration, newest first. **Read the entries since your last run before running the playbook again**: entries marked ⚠️ need action first. The project has no version numbers; entries are dated by the day the change was committed. Smaller changes are in `git log`.

A retired setting does not need a changelog to be noticed: the role that owned it stops the run, or warns on every run, with an explanation of what replaced it.

## 2026-10-16

- **SSH is rate-limited on RHEL, Rocky and AlmaLinux.** EPEL's `ufw` package adds rules of its own, `allow SSH` and `allow mDNS`, which `ufw reset` restores. UFW stops at the first rule that matches, and `allow SSH` came before the firewall role's rate-limit rule, so SSH was never rate-limited there, and with port knocking SSH stayed open to everyone. The firewall role now deletes these rules; with port knocking, the knockd role deletes `allow SSH` once knockd is running.
- **The playbook no longer stops at the knockd role when port knocking is off** (the default). Its "Start and enable knockd service" task ran on every host, and failed where knockd is not installed.
- **SSH openings from a knock no longer outlive knockd.** knockd closes the rules it opened when it stops cleanly, but one still open when knockd died (a crash, a kill, a power cut) stayed open to that address for good, as did any rule with auto-close off. Rules knockd opens now carry the comment `knockd`, and `/usr/local/sbin/knockd-clear-rules` deletes them whenever knockd starts or stops.
- **For contributors:** a new Molecule scenario, `knockd`, knocks from a client container and connects to SSH. The firewall scenario checks the SSH rate limit with a burst of real connections.

## 2026-10-15

- **Alerts get one way in: `host-alert`.** The base role installs `/usr/local/sbin/host-alert`, which records an alert and its report in syslog (facility `local3`, reserved for alerts) and mails it. The remote collector now receives `local3`, so every alert raised this way is kept off the host as well. Alert scripts move to it in the following changes.
- **Alerts are emailed from what syslog-ng recorded.** With the logging role, `host-alert` only logs; syslog-ng collects the alerts into `/var/log/host-alerts.log` (kept for a year) and the new `host-alert-mail` service emails each one, retrying while Postfix refuses mail and resuming where it stopped after a restart. At most `alert_mail_max_per_hour` (30) alert emails are sent an hour; the rest stay in the log and one summary lists them. Hosts with `logging_enabled: false` keep mailing directly.
- **Only genuine alerts count.** Any local account could write a `local3` line with `logger` and so fake an alert, choose its own recipients and send mail through the host's SMTP account, or post to chat. Alerts are now accepted, mailed and forwarded only from root and the service accounts listed in `/etc/syslog-ng/host-alert-trusted-uids` (the monitoring server adds its alert bridge), going by the sender UID journald takes from the kernel, which cannot be forged.
- **The remote collector can send the alert email** (`alert_email_source: collector`, needs `syslog_remote_host`). The host then records and forwards its alerts but no longer mails them (except a full disk or a failed syslog-ng), so an intruder with root on the host cannot stop an alert that reached the collector. The collector example (`docs/syslog-collector/`) gains a daily alert file and an optional `alert-mailer` service that sends over verified TLS, mails explicit recipients only from `ALERT_TO_ALLOWED`, and runs the same mailer as the hosts.
- ⚠️ **The collector example stored the hosts' logs garbled.** It listened with `network()`, which expects newline-separated messages, while the hosts send length-framed RFC 5425 messages (`syslog()`), so messages were stored run together. It now uses `syslog()` and keeps each host's name; recreate the container with the new `syslog-ng.conf`. Its images are pinned by digest (`balabit/syslog-ng:4.11.0`, `python:3.14.8-slim`), and its certificate instructions now produce ECDSA P-384 certificates with the collector's name (subjectAltName, which the hosts verify) and CA extensions; certificates made with the old instructions may fail verification.
- **The CVE scanner scans Podman projects' images** (role `sbom_scan`). It scanned only Docker containers, so on Podman hosts (the default) no project image was scanned. Each running container's image is now exported through its project's account and scanned as root; findings reach the project's project-admins as on Docker. Per-project alert messages also lost their line breaks (a literal `$'\n'`); fixed.
- **Security scans run from systemd timers** (role `security_scanning`), not cron: no role installs a cron daemon, and a server without one silently ran no AIDE check, rootkit or malware scan, Lynis audit or Logwatch digest. Each scan is `security-scan-<name>.timer`, at the same configured times; a scan missed while the server was off runs when it is back. The old cron entries are removed.
- **Logwatch works on Debian and Ubuntu.** Its working directory (`/var/cache/logwatch`) was never created there, so it stopped at once and no daily digest was ever sent.
- **Disk space and a failed syslog-ng are alerted directly.** A new check (`disk-space-alert.timer`, every 15 minutes) mails at once when a file system holding `/`, `/var/lib`, `/var/log`, `/var/log/audit` or `/var/spool` passes `alert_disk_threshold_percent` (90) of its space or inodes, reminds daily while it stays there, and says when it is back below. When syslog-ng fails for good, `service-failure-alert@` mails that directly. Both are logged too, but do not depend on syslog-ng. auditd's own low-space email is unchanged.
- ⚠️ **Alert emails carry a summary, not the report.** A report can list unpatched vulnerabilities, changed system files and banned addresses, which should not sit in plain text in a mailbox. Each email now holds the report's first paragraph (or a summary the script gives) and where to read the rest: the full report is saved on the host, root only, in `/var/lib/host-alert/reports/<id>.txt` for `alert_report_keep_days` (90) days, and is in the logs and on the remote collector up to `alert_report_max_lines`. Read reports with `sudo less` over SSH.
- **Update reports go to the security list.** `unattended_upgrades_email` defaults to `alert_email` instead of the ops list (`alert_email_ops`), so the update reports reach the same admins as every other alert.
- **Every alert script raises its alerts with `host-alert`**, so each alert and its report is in syslog and reaches the remote collector, whether or not the email arrives. This covers the ban, Suricata, Samhain and egress digests, the AIDE, rootkit, malware, kube-bench and CVE scans, the backup, Docker and Podman project notices, the vendor package and distribution update reports (dnf-automatic, unattended-upgrades, openSUSE's patch script), logwatch, the SMTP relay address check and the monitoring server's alerts. What changes for you:
  - kube-bench findings and held vendor packages were only logged; they are now emailed as well.
  - maldet no longer sends its own email; the weekly malware scan reports its findings as before.
  - unattended-upgrades no longer mails directly (`Unattended-Upgrade::Mail ""`); a report step after each run raises the same information when packages were upgraded or something failed.
  - Chat posts for scan findings, CVE alerts, vendor package updates and failed IDS rule updates show the alert's subject. Unchanged CVE findings and digests use the tag `cve-digest` and stay email-only.
  - The CVE, Suricata-rules and vendor-package scripts no longer log a separate `daemon` line next to the alert.
- **The alert mailer service no longer sets options that imply `NoNewPrivileges`**, which would have stopped Postfix's setgid `postdrop` helper and with it the mail. (Introduced the same day; checked against a real Postfix.)
- **`syslog-ng-ctl` keeps working after a playbook run.** The configuration check (`syslog-ng --check-startup`) took over the running daemon's control socket, so `syslog-ng-ctl` failed until syslog-ng restarted; log rotation still worked only through its fallback to a reload. The check now uses a socket of its own.

## 2026-10-14

- **Blocked outgoing connections from Podman projects and the WAF are reported.** Their egress rules always run, but the egress digest and the webhook matched only `[UFW BLOCK]` and `[UFW DOCKER EGRESS BLOCK]`, so a project's blocked call-out was logged by the kernel and nobody was told. Both now match every `[UFW … EGRESS BLOCK]` line, and the egress block log and its daily digest are deployed on Podman hosts and with the WAF, not only with `egress_filtering_enabled`. The filters' text match was also a regular expression by accident (`"[UFW BLOCK]"` is a character class); it is now an explicit one.
- ⚠️ **auditd records Podman activity.** Podman hosts had only Docker's rules, for paths that do not exist there. They now record changes to `/etc/containers`, `/etc/podman-host`, the `podman-project` helpers, `/etc/subuid`/`/etc/subgid` and the verified-image records, and every `podman` command a person runs (keys `podman-*`). The audit rules are locked until reboot, so on existing Podman hosts the new rules take effect at the next reboot after the playbook runs.
- **Retired BunkerWeb settings warn.** `bunkerweb_auto_update_enabled`, `bunkerweb_auto_update_schedule`, `bunkerweb_log_to_volume` and `bunkerweb_cloudflared_real_ip_from` had been ignored silently since 2026-10-12; the role now names each one on every run and says what replaced it.
- **For contributors:** alert scripts must raise alerts with `host-alert`; `ci/check-alert-path.py` fails on code that runs `sendmail`, `mail -s` or `mailx`, or logs to `local3` itself.
- **For contributors:** Molecule's systemd test containers no longer clear the host kernel's `binfmt_misc` table, which removed WSL2's Windows interop until WSL restarted. Documentation links, anchors and diagrams are checked in CI (`ci/check-doc-links.py`).

## 2026-10-13

- ⚠️ **Podman is the default runtime for Compose hosts.** `container_runtime` now resolves to `podman` when `container_mode: compose`, and to `docker` on Kubernetes nodes, with `container_mode: none` and on the monitoring server. A host that still runs Docker projects stops before anything changes: set `container_runtime: docker` to keep Docker, or migrate the projects ([podman README](roles/podman/README.md#moving-a-docker-host-to-podman)).
- ⚠️ **BunkerWeb stores its settings in MariaDB by default.** `bunkerweb_database` defaults to `mariadb`, which needs `vault_bunkerweb_db_password` (the role stops with instructions without it). A WAF that used SQLite moves to MariaDB on its next run; nothing in the SQLite file is carried over, so Let's Encrypt certificates may be requested again. Set `bunkerweb_database: sqlite` to keep the old behaviour.
- ⚠️ **`bunkerweb_crs_paranoia_level` is retired.** BunkerWeb 1.6 has no such setting, so the Core Rule Set always ran at level 1 whatever it said; the role now refuses it, with instructions for a stricter level.
- **BunkerWeb applies `bunkerweb_allowed_methods`.** The space-separated list was ignored by BunkerWeb, whose own default also allows `QUERY`. Methods outside the list now get `405`.
- **`backup_stop_compose` stops Podman projects too**, and only the services of `docker_projects` entries (not the WAF or the failure notifiers). A project stopped by hand stays stopped.
- **BunkerWeb on Kubernetes**, from its Helm chart without the Ingress controller (`bunkerweb_k8s_sites`).
- **Monitoring data volumes have a new label.** Volumes created before this date are not found by `monitoring_server_purge_data: true`; delete them with `docker volume rm` if you want them gone.
- **Settings removed because they changed nothing** (safe to delete from your `group_vars`): `k8s_storage_mode`, `k8s_storage_volumes`, `gui_desktop` and `syslog_remote_facilities`. `ufw_allowed_ports` defaults to `[]`: its SSH entry was always skipped, since SSH has its own rate-limited rule.

## 2026-10-12

- ⚠️ **BunkerWeb rewritten for BunkerWeb 1.6.** Sites now come from a `waf:` section in each protected `docker_projects` entry instead of `bunkerweb_server_names` and container labels; public 80/443 are redirected to the WAF by the firewall instead of published by Docker; no WAF container mounts the Docker socket. On a Docker host the old layout is replaced in place on the next run:
  - **Sites:** add a `waf:` section to each protected project, and publish its service on `127.0.0.1:<upstream_port>` instead of joining the `bw-services` network.
  - **Certificates:** the `bw-data` volume is kept, and the new layout uses it.
  - **Removed by the role:** the old UFW route rules for container ports 8080/8443, the auto-update timer and the old `bw.env`. Left in place, those route rules would open any other container that publishes 8080 or 8443.
  - **Settings:** `bunkerweb_server_names` and `bunkerweb_version` stop the run (versions are pinned in `roles/bunkerweb/vars/main.yml`); `bunkerweb_auto_update_*`, `bunkerweb_log_to_volume` and `bunkerweb_cloudflared_real_ip_from` no longer do anything.
- **Rootless Podman runtime** (`container_runtime: podman`): each project as its own unprivileged account, with BunkerWeb as an internal project.
- **BunkerWeb database option and admin UI** (`bunkerweb_database`, `bunkerweb_ui_enabled`).
- **Monitoring server**: Prometheus, Alertmanager and Grafana on the `[monitoring_server]` host (`monitoring_enabled`).

## 2026-10-11

- **Monitoring exporter**: a sandboxed node_exporter on every host when `monitoring_enabled: true`, reachable only by the monitoring server.

## 2026-10-10

- **openSUSE installs its own `docker` package** (role `docker`). Docker publishes no x86_64 packages for openSUSE, so the Docker CE repository (`docker-ce-stable`) and any Docker CE packages are removed from existing hosts; Docker's security fixes arrive as openSUSE patches.
- **The egress block digest runs from a systemd timer** (`ufw-egress-alert.timer`) instead of `/etc/cron.daily`, which minimal Rocky, AlmaLinux and openSUSE installs lack. The old cron script is removed, so digests are not sent twice.
- ⚠️ **Firewall rules are pruned.** Every rule the playbook creates is marked `[managed]`, and a full run deletes managed rules nothing asks for any more. The first full run after this change marked the rules the configuration still creates; rules for ports removed before it carry no marker and stay open. Find them with `sudo ufw status numbered` and delete them with `sudo ufw delete <number>`.
- **Webhook egress rules follow each target's URL** (its port, and its address when the URL names one). Before, they followed the target's `type`: Slack and Discord rules named a host name, which UFW rejects, so the run failed, and other types got no rule and were blocked.
- **The mail relay's egress rule follows its DNS answers** when the provider publishes no address ranges, refreshed daily by `smtp-egress-refresh.timer`.

## 2026-10-09

- **auditd rotates its own log.** The logrotate stanza for `/var/log/audit/audit.log` in `/etc/logrotate.d/security` is removed, because two rotators of one file lose history. Old archives (`audit.log.N.gz`) are left in place as evidence; delete them by hand once you no longer need them.
- **PSAD is removed** (role `ids`). Behind UFW it never saw enough dropped packets to reach an alert: UFW's `low` logging allows about 3 lines a minute, psad's levels count thousands. Port scans are detected by CrowdSec and Suricata instead. The role flushes psad's blocks, stops it and purges the package; `/var/log/psad` is kept as evidence, and a leftover `psad_*` setting warns.
- **UFW owns container traffic on Docker hosts.** Published ports are opened by route rules in Docker's `DOCKER-USER` chain. Earlier versions added plain `ufw allow <host port>` rules (comment "Compose: …"); they never governed the container and are left in place, since UFW identifies rules by port and deleting them could remove another role's rule; remove them by hand after `sudo ufw status numbered`. Services that fought UFW over the rules are removed: `iptables-persistent`/`netfilter-persistent` (Debian, Ubuntu), `iptables-nft-services` (Rocky, AlmaLinux) and a custom `iptables-restore.service` (openSUSE).

## 2026-10-05

- **Postfix replaces nullmailer for alert email** (role `mail_relay`). nullmailer is not packaged for Rocky/AlmaLinux 10 or openSUSE Leap 16, so those hosts sent no alerts at all. The role removes nullmailer and its configuration where it finds them. Alert scripts now pipe complete messages to `sendmail -t -i` instead of `mail -a "From: …"`, whose `-a` attaches a file on RHEL-family hosts and made their alerts vanish.
- **Suricata replaces Snort** (role `ids`, opt-in with `suricata_enabled`), since no supported release packages Snort any more. `snort_*` settings warn.
- ⚠️ **Samhain monitors again.** Its configuration used numeric severities, inline comments and an unsupported `dir=-1/...` form, which Samhain rejected, so it had been monitoring nothing. If you accepted Samhain's silence as "no changes", review its first reports after this run.
- **The Proton Mail Bridge RPM is installed with GPG checks on**, after its signature is verified against Proton's pinned key. Earlier versions installed it with GPG checks disabled.
