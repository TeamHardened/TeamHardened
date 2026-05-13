# SBOM Directory

This directory holds supporting files for the runtime SBOM scanning performed by the `sbom_scan` role. Runtime SBOMs (one for the host OS, one per Docker image) are generated on each managed host by `trivy` and live at `/var/lib/sbom/` — they are not committed here.

## Files

| File | Description |
|---|---|
| `galaxy-versions.txt` | Snapshot of installed Galaxy collection versions from `ansible-galaxy collection list`. Commit alongside any `requirements.yml` update so there is a record of what version was actually installed. |
| `vex.cdx.json` | CycloneDX VEX (Vulnerability Exploitability Exchange) document recording confirmed false positives — vulnerabilities that trivy reports but are not present due to distro backports or configuration. |

## Keeping Galaxy collections up to date

`requirements.yml` specifies minimum version constraints for each collection. To update to the latest compatible versions:

```bash
ansible-galaxy collection install -r requirements.yml --upgrade
ansible-galaxy collection list > sbom/galaxy-versions.txt
```

Review changelogs for breaking changes before upgrading, then commit both files.

## VEX: Recording false positives

When trivy reports a vulnerability that is not actually present — typically because the distribution has backported the security fix without changing the upstream version string — record it in `vex.cdx.json`.

**Confirm the false positive first.** Check the distribution's security tracker:
- Debian: https://security-tracker.debian.org/tracker/
- Ubuntu: https://ubuntu.com/security/cves
- Rocky/AlmaLinux: https://errata.rockylinux.org/ or https://errata.almalinux.org/
- openSUSE: https://www.suse.com/security/cve/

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
        "detail": "Debian 12 backport confirmed in DSA-XXXX-1 (openssl 3.0.2-0+deb12u3)"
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

# A specific Docker image
trivy sbom --severity CRITICAL,HIGH /var/lib/sbom/images/nginx_latest.cdx.json

# All images at once
for f in /var/lib/sbom/images/*.cdx.json; do
    echo "=== $f ==="; trivy sbom --severity CRITICAL,HIGH "$f"; done

# Trigger a full scan immediately
/usr/local/sbin/cve-scan.sh both
```
