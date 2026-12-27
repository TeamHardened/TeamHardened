# SBOM Directory

This directory holds supporting files for the runtime SBOM scanning performed by the `sbom_scan` role. Runtime SBOMs (one for the host OS, one per running container's image, on Podman, Docker or Kubernetes) are generated on each managed host by `trivy` and live at `/var/lib/sbom/` — they are not committed here.

## Files

| File | Description |
|---|---|
| `galaxy-versions.txt` | Snapshot of installed collection versions from `ansible-galaxy collection list`. Commit alongside any `requirements.yml` update so there is a record of what version was actually installed. |
| `vex.cdx.json` | CycloneDX VEX (Vulnerability Exploitability Exchange) document recording confirmed false positives — vulnerabilities that trivy reports but are not present due to distro backports or configuration. |

## Keeping the Ansible collections up to date

`requirements.yml` pins each collection to one commit of its own repository, so a compromised upstream release cannot arrive until a pin is deliberately bumped. To bump one, pick a release at least 7 days old, read its changelog for breaking changes, set its commit and its release in `requirements.yml` (whose header says how to find the commit), then install, check and record it:

```bash
ansible-galaxy collection install --force -r requirements.yml
python3 ci/audit-collections.py
ansible-galaxy collection list > sbom/galaxy-versions.txt
```

Commit both files together.

## VEX: Recording false positives

When trivy reports a vulnerability that is not actually present — typically because the distribution has backported the security fix without changing the upstream version string — record it in `vex.cdx.json`.

**Confirm the false positive first.** Check the distribution's security tracker:
- Debian: [security-tracker.debian.org 🡽](https://security-tracker.debian.org/tracker/)
- Ubuntu: [ubuntu.com/security/cves 🡽](https://ubuntu.com/security/cves)
- Rocky/AlmaLinux: [errata.rockylinux.org 🡽](https://errata.rockylinux.org/) or [errata.almalinux.org 🡽](https://errata.almalinux.org/)
- openSUSE: [suse.com/security/cve 🡽](https://www.suse.com/security/cve/)

**VEX entry format (`vex.cdx.json`):**
```json
{
  "bomFormat": "CycloneDX",
  "specVersion": "1.5",
  "version": 1,
  "vulnerabilities": [
    {
      "id": "CVE-2023-XXXXX",
      "analysis": {
        "state": "not_affected",
        "justification": "vulnerable_code_not_present",
        "detail": "Debian 13 backport confirmed in DSA-XXXX-1 (openssl 3.5.1-1+deb13u1)"
      },
      "affects": [
        { "ref": "openssl" }
      ]
    }
  ]
}
```

**Justification values:**
- `vulnerable_code_not_present` — the fix has been backported; the vulnerable code no longer exists in this package version
- `vulnerable_code_not_in_execute_path` — the vulnerable code path is never reached in this configuration
- `inline_mitigations_already_exist` — compensating controls prevent exploitation

Do not suppress findings without confirming via the distro security tracker. A false positive record that turns out to be a real vulnerability is worse than the noise.

## Scanning runtime SBOMs manually

Connect to the managed host and run:

```bash
# Host OS packages
trivy sbom --severity CRITICAL,HIGH /var/lib/sbom/current.cdx.json

# One container's image (Podman projects: <project>__<container>.cdx.json)
trivy sbom --severity CRITICAL,HIGH /var/lib/sbom/images/myapp__web.cdx.json

# All images at once
for f in /var/lib/sbom/images/*.cdx.json; do
    echo "=== $f ==="; trivy sbom --severity CRITICAL,HIGH "$f"; done

# Trigger a full scan immediately
/usr/local/sbin/cve-scan.sh both
```
