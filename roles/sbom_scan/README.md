# Role: sbom_scan

![Layer: detection](../../docs/diagrams/layer-detection.svg)

## In one sentence

A weekly scan lists every software package on the server and in its running containers, and reports the ones with a published vulnerability, so you learn about a known hole before an attacker uses it.

**Assumes:** [patching](../../README.md#patching-and-updates). **Builds on:** the [base](../base/README.md) role (Trivy's updates, and `host-alert` for the findings) and the roles whose containers it reads ([projects](../projects/README.md), [docker](../docker/README.md)). Off by default (`sbom_scan_enabled`).

## Concepts

### A software bill of materials

<details>
<summary>What the CVE scan reads</summary>

The weekly CVE scan reads four sources. The host's installed packages, from the dpkg or rpm database. On Docker hosts, the image of each running container. On Podman hosts, each running container's image, exported through its project's account. Each becomes an SBOM, a list of every package and version, which Trivy checks against the distributions' security advisories. On Kubernetes, Trivy reads every pod through the cluster API from a control-plane node. CRITICAL or HIGH findings raise an alert, also posted to chat and sent to the affected project's project-admins (for the host and the cluster only when they changed since the last scan); everything else goes into the weekly digest. Advisories know a distribution's backported fixes, so a patched package is not reported as vulnerable.

</details>

![What the CVE scan reads](diagrams/scan-sources.svg)

Patching keeps the server's own packages current, but it cannot fix what is inside a container image, and it says nothing about what is still vulnerable today. A **software bill of materials** (SBOM) is the full list of packages and their exact versions. This role builds one for the server's installed packages and one for every running container, then checks each against published vulnerabilities (CVEs). Only running containers are scanned: a stopped one is not exposed.

### Distribution advisories, not version numbers

Distributions often fix a vulnerability without changing the upstream version: a patched `openssl 3.0.2` stays `3.0.2`, with a distribution suffix. A scanner that compares upstream versions with a vulnerability list reports such packages as vulnerable when they are not. [Trivy 🡽](https://trivy.dev/) reads the distributions' own security advisories, which know each backported fix, so its findings are the ones that are still open.

### Alert on what is urgent, digest the rest

CRITICAL and HIGH findings usually have working exploits within days, so they raise an alert at once; MEDIUM findings go into a weekly digest. For the server's own packages and for a Kubernetes cluster, an alert is raised only when the findings changed since the last scan, so an unchanged finding does not train you to ignore the alert.

### The scanner itself is a target

Trivy runs as root and reads every package and container on the server, so a malicious Trivy release would be as dangerous as a compromised daemon. That happened: in March 2026 attackers pushed a malicious release through Trivy's own pipeline. You can therefore let Trivy update itself, or pin it to a version you reviewed.

## How this project hardens it

### Security threats addressed

| Threat | Mitigation in the code |
|---|---|
| Known vulnerabilities in the server's packages | [the host SBOM](templates/cve-scan.sh.j2#L58 "§doc sbom.host"), scanned weekly |
| Known vulnerabilities in running containers | [containers on a root Docker daemon](templates/cve-scan.sh.j2#L316 "§doc sbom.docker"), [projects](templates/cve-scan.sh.j2#L388 "§doc sbom.podman"), [the Kubernetes cluster](templates/cve-scan.sh.j2#L167 "§doc sbom.k8s") |
| An urgent finding lost in routine noise | [alerts for CRITICAL/HIGH, a digest for the rest](templates/cve-scan.sh.j2#L36 "§doc sbom.alerts") |
| A tampered Trivy package | [the repository key checked](tasks/install.yml#L62 "§doc sbom.key") against [a pinned fingerprint](vars/Debian.yml#L13 "§doc sbom.fingerprint") |
| A malicious Trivy release | [auto or pinned](tasks/install.yml#L2 "§doc sbom.install"); [openSUSE's own package](tasks/install.yml#L237 "§doc sbom.opensuse") |

### Security measures in detail

<details id="weekly-sbom-cve-scan--running-docker-containers">
<summary><strong>Weekly scan of the server and its containers</strong></summary>

> **Every week, an SBOM of the server's packages and of each running container's image, checked against distribution advisories.**
>
> The host SBOM is read from the package database. On a root Docker daemon each running container's image is read directly. On a Compose host each project's images live in that project account's private store (Podman's, or its own Docker daemon's), so each running container's image is exported through the account into a file only root can read and scanned as root; the account never runs Trivy. SBOMs are kept in `/var/lib/sbom`, rebuilt on every run, so a container that stopped no longer reports. Findings in a project's containers also reach that project's project-admins.
>
> **Configurable:** `sbom_scan_enabled`, `sbom_scan_images_enabled`, `sbom_scan_schedule`. **In the code:** [the overview](tasks/main.yml#L3 "§doc sbom.overview"), [the host](templates/cve-scan.sh.j2#L58 "§doc sbom.host"), [a root Docker daemon](templates/cve-scan.sh.j2#L316 "§doc sbom.docker"), [projects](templates/cve-scan.sh.j2#L388 "§doc sbom.podman"), [the settings](defaults/main.yml#L10 "§doc sbom.settings").

</details>

<details id="weekly-sbom-cve-scan--kubernetes-cluster-services">
<summary><strong>Weekly scan of a Kubernetes cluster</strong></summary>

> **On Kubernetes, one scan covers every pod in the cluster, through the Kubernetes API.**
>
> Container runtimes on Kubernetes nodes are not Docker, and a node sees only its own pods, so the role uses `trivy k8s`, which lists every pod's image through the API and reports findings by namespace and workload. It runs where a cluster admin kubeconfig exists (a control-plane node); worker nodes skip it quietly.
>
> **In the code:** [the cluster scan](templates/cve-scan.sh.j2#L167 "§doc sbom.k8s").

</details>

<details id="criticalhigh-cve-immediate-alert">
<summary><strong>CRITICAL/HIGH alert, digest for the rest</strong></summary>

> **CRITICAL and HIGH findings raise an alert (also posted to chat); MEDIUM ones go into the weekly digest.**
>
> Both are raised with `host-alert`, so they are logged, the full Trivy table is kept on the server, and the email carries a count and where to look. For the host and the cluster, a hash of the findings suppresses the alert while they are unchanged (the digest still lists them); container findings raise the alert on every weekly scan while they remain.
>
> **Configurable:** `sbom_scan_alert_severities`, `sbom_scan_digest_severities`. **In the code:** [alerts and digests](templates/cve-scan.sh.j2#L36 "§doc sbom.alerts").

</details>

<details id="repository-signing-key-verification">
<summary><strong>Repository signing key verification</strong></summary>

> **The play stops before installing Trivy if Aqua's signing key does not match the pinned fingerprint.**
>
> Whoever could swap the key during download could push packages that install as root. The role checks the downloaded key's fingerprint against the one pinned in `vars/`, then installs it and adds the repository; RHEL repositories point at the verified local file. If Aqua rotates its key, the play stops with `SECURITY CHECK FAILED`: confirm the new fingerprint in [Aqua's announcements 🡽](https://github.com/aquasecurity/trivy/discussions), never from the error, then update `sbom_scan_trivy_gpg_fingerprints`. openSUSE installs its own `trivy` package, signed with the key the system already trusts.
>
> **In the code:** [the check](tasks/install.yml#L62 "§doc sbom.key"), [the pin](vars/Debian.yml#L13 "§doc sbom.fingerprint"), [openSUSE](tasks/install.yml#L237 "§doc sbom.opensuse").

</details>

<details id="why-pinned-mode-exists-the-march-2026-trivy-compromise">
<summary><strong>Trivy updates: auto or pinned</strong></summary>

> **`auto` keeps Trivy current; `pinned` runs only a version you reviewed.**
>
> On 2026-03-19 attackers with stolen credentials pushed a malicious Trivy v0.69.4 through Aqua's own release pipeline, signed with Aqua's real key, so no signature check could stop it ([GHSA-69fq-xp46-6x23 🡽](https://github.com/advisories/GHSA-69fq-xp46-6x23)). Under `standalone_tools_update_policy: auto` Trivy is upgraded daily and each upgrade is emailed; under `pinned` exactly `trivy_version` is installed and held, and a weekly email says when a newer one exists. **Never pin 0.69.4.** On openSUSE neither applies: the distribution's package is patched with the system.
>
> **Configurable:** `standalone_tools_update_policy`, `trivy_version`. **In the code:** [the install](tasks/install.yml#L2 "§doc sbom.install").

</details>

## On your runtime

<details>
<summary><strong>Compose hosts</strong> (Podman or Docker, rootless) — each project's images, through its account</summary>

Images are exported through each project account's own engine (Podman, or the account's Docker daemon) and scanned as root; SBOMs are named `<project>__<container>`, and the project's project-admins receive its findings.

</details>

<details>
<summary><strong>A root Docker daemon</strong> (<code>container_platform: docker_root</code>, the monitoring server) — each running container's image</summary>

Trivy reads each running container's image from the root daemon. On the monitoring server, whose projects run rootless, both are scanned.

</details>

<details>
<summary><strong>Kubernetes</strong> — the whole cluster, from a control-plane node</summary>

`trivy k8s` scans every pod's image through the API; worker nodes skip the cluster scan. When the findings change, each `projects` entry with a `kubernetes:` section and project-admins gets the findings in its namespace, as a Compose project gets those in its containers ([per-namespace alerts](templates/cve-scan.sh.j2#L202 "§doc sbom.k8s-projects")).

</details>

## Check it yourself

These commands only read, apart from the last, which runs a scan.

1. **The scan is scheduled:**

   ```bash
   systemctl list-timers cve-scan.timer --no-pager
   ```

   The next run, weekly (`sbom_scan_schedule`).

2. **What was inventoried:**

   ```bash
   sudo ls /var/lib/sbom /var/lib/sbom/images
   ```

   `current.cdx.json` for the server, and one `<name>.cdx.json` per running container (for projects, `<project>__<container>.cdx.json` and `projects.map`).

3. **What the last scan found:**

   ```bash
   sudo journalctl -u cve-scan.service -n 20 --no-pager
   ```

   One line per part of the scan: `Clean — no CRITICAL,HIGH ...`, or `ALERT raised` with the alert in your inbox.

4. **Scan now, and see what would be sent:**

   ```bash
   sudo HOST_ALERT_DRY_RUN=1 /usr/local/sbin/cve-scan.sh both
   ```

   The emails it would raise, each followed by its full report.

## Running it

### Handling a finding

Look the CVE up in your distribution's security tracker. If a fixed package exists, update (the base role's updates usually have, by the next day); for a container, rebuild or update its image. A genuine false positive, a fix your distribution backported that Trivy does not know about, is recorded in [`sbom/vex.cdx.json`](../../sbom/README.md#vex-recording-false-positives); never suppress a finding without confirming it in the tracker.

### Bumping the Trivy pin

With `standalone_tools_update_policy: pinned`:

1. Read the [Trivy release notes 🡽](https://github.com/aquasecurity/trivy/releases), and wait until a release has been out a while without incident reports.
2. Check what the repository offers: `apt-cache policy trivy` or `dnf list --showduplicates trivy`.
3. Set `trivy_version: "<version>"` and run the playbook with `--tags sbom_scan`; the role releases the hold, upgrades and holds again.

Aqua's repository keeps only its newest release: an older pin keeps working where it is installed, but a new server cannot install it, so bump the pin to provision one.

## Where it lives in the code

- **Settings you change:** [on or off](../common/defaults/main/detection.yml#L7 "§doc sbom.enable-setting"); [severities, schedule, Trivy pin](defaults/main.yml#L10 "§doc sbom.settings").
- **Installation:** [Trivy, auto or pinned](tasks/install.yml#L2 "§doc sbom.install") · [the key check](tasks/install.yml#L62 "§doc sbom.key") · [the pin](vars/Debian.yml#L13 "§doc sbom.fingerprint") · [openSUSE](tasks/install.yml#L237 "§doc sbom.opensuse") · [what the role sets up](tasks/main.yml#L3 "§doc sbom.overview")
- **The scan**, `templates/cve-scan.sh.j2`: [alerts and digests](templates/cve-scan.sh.j2#L36 "§doc sbom.alerts") · [the host](templates/cve-scan.sh.j2#L58 "§doc sbom.host") · [the cluster](templates/cve-scan.sh.j2#L167 "§doc sbom.k8s") · [a root Docker daemon](templates/cve-scan.sh.j2#L316 "§doc sbom.docker") · [projects](templates/cve-scan.sh.j2#L388 "§doc sbom.podman")

## Trade-offs

- **Only known vulnerabilities**: a CVE not yet published is not found; the [security_scanning](../security_scanning/README.md) and [ids](../ids/README.md) roles look for behaviour instead.
- **Only running containers** are scanned; an image you are about to start is checked at its first scan after it starts.
- **Container findings alert every week** while they remain; the host and cluster ones only when they change.
- **The scan is heavy** for a few minutes a week: Trivy refreshes its database and reads every image.
- **A pinned Trivy needs bumping by hand**, and new servers cannot install an old pin.

## Going further

- [Trivy documentation 🡽](https://trivy.dev/): SBOMs, scanners and the vulnerability database.
- [CycloneDX 🡽](https://cyclonedx.org/): the SBOM format used here.
- [sbom/README.md](../../sbom/README.md): this project's own SBOM and VEX false-positive records.
