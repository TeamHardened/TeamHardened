# Role: sbom_scan

Generates a Software Bill of Materials (SBOM) from installed OS packages on each managed host and scans it weekly for known CVEs. CRITICAL and HIGH findings trigger immediate alerts via email and webhook. MEDIUM findings are included in the same weekly report.

## Why this approach differs from application SBOM tooling

Most SBOM tools scan a dependency manifest (package.json , go.sum , requirements.txt). This role takes a different approach: it reads the **OS package manager database at runtime** on each managed host. This produces a ground-truth inventory of what is actually installed — including exact distribution-specific version strings that carry backported security patches not reflected in upstream version numbers.

Trivy uses distro-specific OVAL data (Debian Security Tracker, RHEL OVAL, Ubuntu Security Notices, SUSE OVAL) to resolve whether a vulnerability is actually present in the installed version. This eliminates the false positives that NVD-only scanners produce against distro-packaged software — a package showing as "openssl 3.0.2" may already have the fix backported as "3.0.2-0ubuntu1.18".

## What it installs

- **trivy** — SBOM generator and CVE scanner (Aqua Security)
- `/usr/local/sbin/cve-scan.sh` — scan script run by the systemd timer
- `cve-scan.service` + `cve-scan.timer` — weekly systemd timer unit

## What it produces on each managed host

| Path | Contents |
|---|---|
| `{{ sbom_scan_dir }}/current.cdx.json` | CycloneDX JSON SBOM — all installed OS packages with exact versions and PURLs |
| `{{ sbom_scan_dir }}/images/<name>.cdx.json` | One CycloneDX SBOM per running Docker container (when `sbom_scan_images_enabled: true` and `container_mode != kubernetes`) |
| `{{ sbom_scan_dir }}/k8s-last-alert.sha256` | Hash of the last K8s scan alert sent — used for deduplication (`container_mode: kubernetes` only) |
| `/var/log/cve-scan.log` | Scan run log — timestamps, finding counts, send confirmations |

All SBOM files are overwritten on each weekly scan run. They are not committed to the Ansible repository. See `sbom/README.md` in the playbook root for VEX false-positive suppressions and Galaxy collection version tracking.

### Container scan modes

The `sbom_scan_images_enabled` variable controls container/workload scanning in addition to the host OS SBOM scan. Its behaviour differs by `container_mode`:

| `container_mode` | `sbom_scan_images_enabled: true` behaviour |
|---|---|
| `compose` or `none` | `docker ps --filter status=running` → per-container CycloneDX SBOM → `trivy sbom` |
| `kubernetes` | `trivy k8s cluster` — Kubernetes API enumerates all pods cluster-wide; no intermediate SBOM files |

**Why `trivy k8s` on Kubernetes nodes?** Modern Kubernetes uses containerd as the container runtime (Docker support was removed in K8s 1.24). `docker ps` returns empty on containerd-backed nodes, and `crictl ps` only sees pods on the local node. `trivy k8s` queries the Kubernetes API and covers the entire cluster from a single control-plane node — it also deduplicates shared images across pods and maps findings to namespace/deployment/pod for triage.

**Worker node behaviour:** The scan script detects control-plane nodes at runtime by checking for a readable kubeconfig at the standard paths (`/etc/kubernetes/admin.conf` for kubeadm, `/etc/rancher/k3s/k3s.yaml` for k3s, `/etc/rancher/rke2/rke2.yaml` for RKE2, `/root/.kube/config` as a fallback). On worker nodes where none of these exist, the K8s scan function logs a message and returns cleanly — no error, no alert. Running the scan on multiple control-plane nodes is harmless (read-only API calls) but redundant; HA setups can optionally pin the cron to one node.

### Docker container SBOM naming

Container names are sanitised for use as filenames by replacing `/`, `:`, `.`, and `@` with `_`. The SBOM filename uses the container name, not the image name, so the alert identifies the service:

| Container name | SBOM filename |
|---|---|
| `nginx-proxy` | `nginx-proxy.cdx.json` |
| `project_web_1` | `project_web_1.cdx.json` |

## Alerts

Alerts follow the same pattern as all other security tools in this playbook:

- **Email** (via nullmailer to `alert_email`) — full vulnerability table in the message body
- **Webhook** (via syslog-ng → webhook role, if `webhook_enabled: true`) — one-line summary via `logger -t cve-scanner -p daemon.crit`

## Variables

All variables are defined in `group_vars/all.yml`.

| Variable | Default | Description |
|---|---|---|
| `sbom_scan_enabled` | `false` | Master switch. Must be explicitly set to `true`. |
| `sbom_scan_images_enabled` | `true` | Scan running Docker containers and generate per-container SBOMs. Only containers with `status=running` at scan time are included — cached or stopped images are skipped. Set `false` on hosts where Docker is not in use. |
| `sbom_scan_severity_alert` | `CRITICAL,HIGH` | CVE severity levels that trigger an immediate email + webhook alert |
| `sbom_scan_severity_digest` | `MEDIUM` | Severity level included in the weekly digest (lower urgency, same email) |
| `sbom_scan_dir` | `/var/lib/sbom` | Directory on each managed host where SBOMs are written |
| `sbom_scan_schedule` | `Mon *-*-* 07:00:00` | systemd OnCalendar expression for the weekly scan timer |

## Checking scan status

```bash
# Show the next scheduled run and the last run time
systemctl list-timers cve-scan.timer

# View recent scan output
journalctl -u cve-scan.service -n 50

# Run manually
/usr/local/sbin/cve-scan.sh both

# Inspect the host OS SBOM
trivy sbom --severity CRITICAL,HIGH /var/lib/sbom/current.cdx.json

# Inspect a specific Docker image SBOM
trivy sbom --severity CRITICAL,HIGH /var/lib/sbom/images/nginx_latest.cdx.json

# List all image SBOMs
ls -lh /var/lib/sbom/images/
```

## Handling false positives

Trivy uses distro OVAL data and will correctly mark patched packages as unaffected in most cases. If you encounter a genuine false positive (a CVE reported against a package version that your distribution has patched):

1. Confirm the fix by checking the distro's security tracker directly.
2. Record the suppression in `sbom/vex.cdx.json` in the playbook repository (see `sbom/README.md`).

Do not suppress findings without confirming via the distro security tracker. A false positive record that turns out to be a real vulnerability is worse than the noise.

## Relationship to security_scanning

The `security_scanning` role uses behavioural tools (AIDE, rkhunter, ClamAV) that detect anomalies at runtime — modified files, rootkits, malware. This role is complementary: it tracks known software vulnerabilities by version. They address different threat models and should both be enabled.

## Post-quantum status

Trivy communicates with its CVE database mirrors over HTTPS using the system TLS library. No post-quantum specific concerns apply to this role's own operation. For PQC status of the packages that trivy scans, see `PQC_ROADMAP.md`.

## Security measures in detail

### Weekly SBOM CVE scan — running Docker containers

**Generates a software bill of materials for each running container and scans for known vulnerabilities weekly.**

Trivy generates a CycloneDX SBOM (Software Bill of Materials) from each running container's image layer database and scans it against distro-specific vulnerability data (Debian Security Tracker, RHEL OVAL (Open Vulnerability and Assessment Language), Ubuntu Security Notices). Using running containers rather than all pulled images means only actively-running services are scanned — a stopped container is not a live risk. The scan uses distro OVAL data to avoid false positives from packages where the distribution has backported a fix without changing the version number.

[Read more ↗](https://trivy.dev/)

### Weekly SBOM CVE scan — Kubernetes cluster services

**Uses trivy k8s to scan every pod across the entire cluster via the Kubernetes API from a single control-plane node.**

On Kubernetes nodes, `docker ps` returns nothing because Docker is not the container runtime — containerd is. `trivy k8s cluster` uses the Kubernetes API to enumerate all running pods across all namespaces, identifies the unique images in use, scans each against the CVE database, and reports findings grouped by namespace/deployment/pod. A single invocation covers the whole cluster. Worker nodes without a kubeconfig skip the scan cleanly; control-plane nodes run it for the entire cluster.

[Read more ↗](https://trivy.dev/)

### CRITICAL/HIGH CVE immediate alert

**Emails and fires a webhook the moment a critical or high-severity CVE is found in any installed package or container image.**

Not all CVEs require the same urgency, ranked with the Common Vulnerability Scoring System. CRITICAL (CVSS 9.0–10.0) and HIGH (CVSS 7.0–8.9) vulnerabilities in production software typically have exploits available within days of disclosure. The scan script sends an immediate email and (if configured) a webhook notification to Slack/Discord the moment any of these are found, distinct from the weekly digest. A deduplication hash prevents the same finding from firing an alert every week — you hear about new findings, not repeated ones.

[Read more ↗](https://trivy.dev/)
