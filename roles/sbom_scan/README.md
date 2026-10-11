# Role: sbom_scan

Generates a Software Bill of Materials (SBOM) from installed OS packages on each managed host and scans it weekly for known CVEs. CRITICAL and HIGH findings trigger immediate alerts via email and webhook. MEDIUM findings are included in the same weekly report.

## Why this approach differs from application SBOM tooling

Most SBOM tools scan a dependency manifest (package.json , go.sum , requirements.txt). This role takes a different approach: it reads the **OS package manager database at runtime** on each managed host. This produces a ground-truth inventory of what is actually installed — including exact distribution-specific version strings that carry backported security patches not reflected in upstream version numbers.

Trivy uses distro-specific OVAL data (Debian Security Tracker, RHEL OVAL, Ubuntu Security Notices, SUSE OVAL) to resolve whether a vulnerability is actually present in the installed version. This eliminates the false positives that NVD-only scanners produce against distro-packaged software — a package showing as "openssl 3.0.2" may already have the fix backported as "3.0.2-0ubuntu1.18".

## What it installs

- **trivy** — SBOM generator and CVE scanner (Aqua Security), from Aqua's signed apt/rpm repository; kept up to date (or pinned) according to `standalone_tools_update_policy` (see [Trivy updates](#trivy-updates-auto-or-pinned))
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

- **Email** (via the [mail relay](../mail_relay/README.md) to `alert_email`) — full vulnerability table in the message body
- **Webhook** (via syslog-ng → webhook role, if `webhook_enabled: true`) — one-line summary via `logger -t cve-scanner -p daemon.crit`

## Variables

All variables are defined under `group_vars/all/` (`sbom_scan_enabled` in `features.yml`, the rest in `advanced.yml`).

| Variable | Default | Description |
|---|---|---|
| `sbom_scan_enabled` | `false` | Master switch. Must be explicitly set to `true`. |
| `sbom_scan_images_enabled` | `true` | Scan running Docker containers and generate per-container SBOMs. Only containers with `status=running` at scan time are included — cached or stopped images are skipped. Set `false` on hosts where Docker is not in use. |
| `sbom_scan_severity_alert` | `CRITICAL,HIGH` | CVE severity levels that trigger an immediate email + webhook alert |
| `sbom_scan_severity_digest` | `MEDIUM` | Severity level included in the weekly digest (lower urgency, same email) |
| `sbom_scan_dir` | `/var/lib/sbom` | Directory on each managed host where SBOMs are written |
| `sbom_scan_schedule` | `Mon *-*-* 07:00:00` | systemd OnCalendar expression for the weekly scan timer |
| `standalone_tools_update_policy` | `auto` | `auto`: Trivy is upgraded daily and each upgrade is emailed. `pinned`: exactly `trivy_version` is installed and held. Not used for Trivy on openSUSE ([distribution package](#opensuse-the-distributions-trivy-package)). Shared with kube-bench, Proton Mail Bridge and cloudflared (openSUSE). Defined in `group_vars/all/advanced.yml` . |
| `trivy_version` | `"0.75.0"` | Trivy version installed and held when `standalone_tools_update_policy: pinned` (ignored in `auto`). Always quoted. |

## Trivy updates: auto or pinned

Trivy is a scanner that runs weekly **as root** and reads every package and container on the host, so a compromised Trivy is as dangerous as a compromised daemon. Which Trivy version runs is set by `standalone_tools_update_policy` in `group_vars/all/advanced.yml` (independent of `vendor_packages_update_policy`, which governs Docker, Tailscale and the other vendor daemons).

| | `auto` (default) | `pinned` |
|---|---|---|
| Install | Latest version from Aqua's repository | Exactly `trivy_version`, then held (`apt-mark hold` / `dnf versionlock`) |
| Afterwards | Upgraded **daily** by `vendor-package-update.timer`; every upgrade is emailed (old → new version) | Never upgraded; the weekly `vendor-package-check.timer` emails you when a newer version exists |
| Registered in | `/etc/vendor-packages.d/auto/sbom_scan.list` | `/etc/vendor-packages.d/pinned-always/sbom_scan.list` |
| Protects against | Trivy's own CVEs staying unpatched | A malicious or broken release reaching the host before you have reviewed it |

Both modes reuse the base role's shared pin/hold logic (`roles/base/tasks/vendor_package.yml`, see "Vendor package updates" in the [base role README](../base/README.md)). Switching modes on the next playbook run moves the list file and adds or releases the hold.

### openSUSE: the distribution's Trivy package

On openSUSE Leap the role installs openSUSE's own `trivy` package from the standard `repo-oss` repository instead, and neither `standalone_tools_update_policy` nor `trivy_version` applies. Aqua's RPM repository does not work with zypper: its metadata is unsigned (zypper refuses it) and its package locations rely on an `xml:base` redirect to `get.trivy.dev` that dnf follows but zypper ignores, so every download fails. openSUSE's package is built from source by openSUSE, signed with the openSUSE key the system already trusts, and patched through the base role's daily `zypper-security-update` timer. It can trail Aqua's newest release by a version or two; that does not age the findings, because Trivy downloads its vulnerability database separately and refreshes it before each scan. A release pushed through Aqua's compromised pipeline (below) would also have had to pass openSUSE packaging before reaching these hosts. On hosts provisioned by an earlier version of this role, the broken `trivy` zypper repository is removed.

### Why pinned mode exists: the March 2026 Trivy compromise

On 2026-03-19 attackers with stolen credentials pushed a malicious **Trivy v0.69.4** through Aqua Security's own release pipeline. It was distributed through Trivy's regular channels, including the deb/rpm repository this role uses, and Docker Hub images 0.69.5 and 0.69.6 were poisoned afterwards ([CVE-2026-33634 / GHSA-69fq-xp46-6x23 🡽](https://github.com/advisories/GHSA-69fq-xp46-6x23) ; [Aqua incident write-up 🡽](https://github.com/aquasecurity/trivy/discussions/10425)). The packages were signed with Aqua's real key, so the [repository signing key verification](#repository-signing-key-verification) below could not stop them: signature checks prove a package came from the vendor, not that the vendor was uncompromised. A host on `auto` that upgraded during that window ran attacker code as root; a host on `pinned` did not move until an admin bumped the pin.

**Never pin 0.69.4.** The default pin, `0.75.0`, was the newest release on 2026-10-04 (published 2026-10-01).

### Bumping the Trivy pin

1. Read the [Trivy release notes 🡽](https://github.com/aquasecurity/trivy/releases) and check that the release has been out for a while without incident reports.
2. Check which version Aqua's repository offers: `apt-cache policy trivy` (Debian/Ubuntu) or `dnf list --showduplicates trivy` (RHEL).
3. Set `trivy_version: "<version>"` in `group_vars/all/advanced.yml` and run `ansible-playbook playbook.yml --tags sbom_scan --ask-vault-pass` . The role releases the hold, upgrades, and holds again. No checksum is needed: the repository is GPG-verified.

> ⚠️ **Aqua's repository keeps only the newest Trivy release.** An older pin keeps working on hosts that already have it, but a **new** host cannot install it; the play stops with "not offered by the configured repository" (apt) or "No package trivy-<version> available" (dnf). Bump the pin to the current release (after reviewing it) to provision new hosts. Downgrades are refused on purpose.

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

### Repository signing key verification

**Pins the fingerprint of Aqua Security's package signing key and stops the play if the downloaded key does not match.**

Every package from the Trivy repository is trusted because it is signed with Aqua Security's GPG key. Downloading that key and trusting whatever arrives ("trust on first download") means anyone who can tamper with the download (a compromised web server or CDN, a DNS hijack, a TLS-intercepting proxy) could substitute their own key and push malicious packages that install as root. This role downloads the key to `/var/cache/repo-signing-keys/trivy.asc` , checks that its primary-key fingerprint(s) exactly match `sbom_scan_trivy_gpg_fingerprints` in `vars/<Family>.yml` , and only then installs it (the apt keyring at `/usr/share/keyrings/trivy-archive-keyring.gpg` , or `/etc/pki/rpm-gpg/RPM-GPG-KEY-trivy` plus the RPM database on RHEL) and adds the repository. The match is exact, so a key file with an extra key appended also fails. RHEL repositories point `gpgkey=` at the verified local file rather than a URL, so dnf never imports a key straight from the network. openSUSE uses no Aqua repository (see below), so there is no key to verify there.

| Family | Pinned fingerprint | Key | Corroborated by |
|---|---|---|---|
| All families | `825A D903 6F7C 850E 6A6F ED49 35B8 ACA4 4FD9 CA9F` | trivy-repo <oss@aquasec.com>, expires 2029-04-15 | [Aqua Security key-rotation announcement 🡽](https://github.com/aquasecurity/trivy/discussions/10549) |

On RHEL the repository is now written by `yum_repository` instead of downloading Aqua's `.repo` file (a downloaded `.repo` file is itself unverified, and the old URL no longer exists).

**If the vendor rotates its key,** the play stops with a `SECURITY CHECK FAILED` message before anything is installed. Do not copy the new fingerprint from the error message, since that is exactly what an attacker would want. Inspect the downloaded key with `gpg --show-keys /var/cache/repo-signing-keys/trivy.asc` , confirm the fingerprint against Aqua Security's announcements in the [Trivy GitHub discussions 🡽](https://github.com/aquasecurity/trivy/discussions) , then update `sbom_scan_trivy_gpg_fingerprints` in each affected `vars/<Family>.yml` file.

### Weekly SBOM CVE scan — running Docker containers

**Generates a software bill of materials for each running container and scans for known vulnerabilities weekly.**

Trivy generates a CycloneDX SBOM (Software Bill of Materials) from each running container's image layer database and scans it against distro-specific vulnerability data (Debian Security Tracker, RHEL OVAL (Open Vulnerability and Assessment Language), Ubuntu Security Notices). Using running containers rather than all pulled images means only actively-running services are scanned — a stopped container is not a live risk. The scan uses distro OVAL data to avoid false positives from packages where the distribution has backported a fix without changing the version number.

[Read more 🡽](https://trivy.dev/)

### Weekly SBOM CVE scan — Kubernetes cluster services

**Uses trivy k8s to scan every pod across the entire cluster via the Kubernetes API from a single control-plane node.**

On Kubernetes nodes, `docker ps` returns nothing because Docker is not the container runtime — containerd is. `trivy k8s cluster` uses the Kubernetes API to enumerate all running pods across all namespaces, identifies the unique images in use, scans each against the CVE database, and reports findings grouped by namespace/deployment/pod. A single invocation covers the whole cluster. Worker nodes without a kubeconfig skip the scan cleanly; control-plane nodes run it for the entire cluster.

[Read more 🡽](https://trivy.dev/)

### CRITICAL/HIGH CVE immediate alert

**Emails and fires a webhook the moment a critical or high-severity CVE is found in any installed package or container image.**

Not all CVEs require the same urgency, ranked with the Common Vulnerability Scoring System. CRITICAL (CVSS 9.0–10.0) and HIGH (CVSS 7.0–8.9) vulnerabilities in production software typically have exploits available within days of disclosure. The scan script sends an immediate email and (if configured) a webhook notification to Slack/Discord the moment any of these are found, distinct from the weekly digest. A deduplication hash prevents the same finding from firing an alert every week — you hear about new findings, not repeated ones.

[Read more 🡽](https://trivy.dev/)
