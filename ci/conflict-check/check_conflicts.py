#!/usr/bin/env python3
"""
check_conflicts.py — detect conflicting or insecure configurations.

Loads every setting's default (roles/common/defaults/main/*.yml and
roles/<role>/defaults/main.yml), then, with --deployment, that deployment's
own settings on top (its group_vars/all/*.yml, the encrypted secrets.yml
aside), as Ansible would, and runs a set of conflict rules
against the result. Findings are printed with ANSI colour coding and
categorised by severity. Exits 1 if any ERROR or CRITICAL findings exist
so CI gates can block deployment of broken configurations.

Usage:
    python3 ci/conflict-check/check_conflicts.py                    (the defaults)
    python3 ci/conflict-check/check_conflicts.py --deployment inventories/production
    python3 ci/conflict-check/check_conflicts.py --deployment inventories/production --json
"""
import argparse
import glob
import json
import os
import re
import sys

import yaml  # requires PyYAML (pip install pyyaml)

# Matches a structurally valid SSH public key: key-type SP base64-body [SP comment]
# Key types covered:
#   ssh-ed25519, ssh-rsa, ecdsa-sha2-nistp{256,384,521}  — standard OpenSSH types
#   sk-ssh-ed25519@openssh.com, sk-ecdsa-sha2-nistp256@openssh.com — FIDO2 hardware keys
# The base64 body must be at least 40 characters; real keys are much longer
# (ed25519 bodies are 68 chars, RSA-4096 bodies are ~716 chars).
# The trailing comment (e.g. "user@host") is optional.
_SSH_KEY_TYPES = (
    "ssh-ed25519",
    "ssh-rsa",
    "ecdsa-sha2-nistp256",
    "ecdsa-sha2-nistp384",
    "ecdsa-sha2-nistp521",
    r"sk-ssh-ed25519@openssh\.com",
    r"sk-ecdsa-sha2-nistp256@openssh\.com",
)
SSH_KEY_RE = re.compile(
    r"^(" + "|".join(_SSH_KEY_TYPES) + r") [A-Za-z0-9+/]{40,}={0,2}( .+)?$"
)

# -----------------------------------------------------------------------------
# ANSI colour codes — used for human-readable output only (not JSON)
# -----------------------------------------------------------------------------
RED = "\033[91m"
YELLOW = "\033[93m"
GREEN = "\033[92m"
RESET = "\033[0m"
BOLD = "\033[1m"

SEVERITY_ORDER = {"CRITICAL": 0, "ERROR": 1, "WARNING": 2, "INFO": 3}
SEVERITY_COLOUR = {
    "CRITICAL": RED + BOLD,
    "ERROR": RED,
    "WARNING": YELLOW,
    "INFO": GREEN,
}

# =============================================================================
# Conflict rules
#
# Each rule is a dict with:
#   id          — short identifier for CI output and SARIF conversion
#   severity    — CRITICAL | ERROR | WARNING | INFO
#   check       — lambda(vars_dict) → True if the conflict is present
#   message     — one-line summary of the problem
#   remediation — multi-line explanation of how to fix it
#
# CRITICAL and ERROR findings cause exit code 1 (CI gate fails).
# WARNING and INFO are informational — they appear in output but do not fail CI.
# =============================================================================

RULES = [
    # -------------------------------------------------------------------------
    # WAF001 — cloudflared without BunkerWeb
    #
    # cloudflared makes outbound connections to Cloudflare's edge, which then
    # forwards inbound HTTP/HTTPS requests to local services. Without BunkerWeb
    # (or another WAF), those forwarded requests reach containers with no
    # application-layer inspection: no ModSecurity CRS, no rate limiting, no
    # bot filtering. Every HTTP request from the internet, including SQLi, XSS,
    # and OWASP Top 10 attacks, passes through unexamined.
    # -------------------------------------------------------------------------
    {
        "id": "WAF001",
        "severity": "ERROR",
        "check": lambda v: v.get("cloudflared_enabled") and not v.get("bunkerweb_enabled"),
        "message": "cloudflared_enabled: true but bunkerweb_enabled: false",
        "remediation": (
            "Traffic tunnelled through Cloudflare arrives at containers with no WAF "
            "inspection. Either enable bunkerweb_enabled: true in settings.yml, or "
            "add your own application-layer security before enabling cloudflared."
        ),
    },
    # -------------------------------------------------------------------------
    # WAF002 — BunkerWeb enabled but no site to protect
    #
    # Sites come from the waf: section of projects entries. BunkerWeb is an
    # NGINX-based reverse proxy. Without hostnames to proxy,
    # it cannot generate Let's Encrypt certificates, configure virtual hosts,
    # or apply WAF rules. The stack will start but handle no traffic.
    # -------------------------------------------------------------------------
    {
        "id": "WAF002",
        "severity": "ERROR",
        "check": lambda v: v.get("bunkerweb_enabled") and not any(
            isinstance(p, dict) and p.get("waf") for p in (v.get("projects") or [])
            if isinstance(v.get("projects"), list)),
        "message": "bunkerweb_enabled: true but no projects entry has a waf: section",
        "remediation": (
            "BunkerWeb is enabled but has no hostnames to proxy. Give at least one "
            "projects entry a waf: section with its server_names (settings.yml)."
        ),
    },
    # -------------------------------------------------------------------------
    # USR001 — no admin users defined
    #
    # After the users role runs, the only way to SSH into the server is as a
    # member of admin_group (enforced by AllowGroups in sshd_config). If
    # admin_users is empty, AllowGroups will have no members and the server
    # will be completely locked out after the first provisioning run.
    # -------------------------------------------------------------------------
    {
        "id": "USR001",
        "severity": "CRITICAL",
        "check": lambda v: not v.get("admin_users"),
        "message": "admin_users is empty — no administrators configured",
        "remediation": (
            "After provisioning, nobody will be able to SSH in. Add at least one "
            "entry to admin_users in settings.yml with a valid ssh_public_key."
        ),
    },
    # -------------------------------------------------------------------------
    # USR002 — placeholder SSH key in admin_users
    #
    # The defaults (roles/common) ship with a placeholder key containing 'AAAA...'
    # as a visible reminder to replace it. If not replaced, the users role will
    # deploy the placeholder as an authorized_keys entry — it looks valid but
    # will never authenticate any real SSH client, causing effective lockout.
    #
    # Suspended accounts are skipped: a locked account cannot authenticate
    # regardless of its key, so a placeholder key there is harmless.
    # -------------------------------------------------------------------------
    {
        "id": "USR002",
        "severity": "ERROR",
        "check": lambda v: any(
            "AAAA..." in u.get("ssh_public_key", "")
            or "your-key" in u.get("ssh_public_key", "")
            for u in v.get("admin_users", [])
            if not u.get("suspended")
        ),
        "message": "admin_users contains a placeholder SSH public key",
        "remediation": (
            "Replace the placeholder ssh_public_key value in settings.yml with "
            "your real SSH public key (from ~/.ssh/id_ed25519.pub or similar)."
        ),
    },
    # -------------------------------------------------------------------------
    # USR003 — malformed SSH public key in admin_users
    #
    # A key that passes the placeholder check (USR002) may still be malformed —
    # truncated by a copy-paste, missing the key-type prefix, or containing
    # whitespace or line breaks introduced by a text editor. The users role
    # will write whatever string is provided into authorized_keys; sshd will
    # silently skip unrecognised lines, causing the admin to be locked out
    # even though their entry appears correct in the config.
    #
    # Valid format: <key-type> <base64-body> [optional-comment]
    # Example:      ssh-ed25519 AAAAC3NzaC1lZDI1NTE5AAAA... user@host
    #
    # Suspended accounts are skipped — their keys are never used for auth.
    # -------------------------------------------------------------------------
    {
        "id": "USR003",
        "severity": "ERROR",
        "check": lambda v: any(
            not SSH_KEY_RE.match(u.get("ssh_public_key", "").strip())
            for u in v.get("admin_users", [])
            if not u.get("suspended")
        ),
        "message": "admin_users contains a malformed SSH public key",
        "remediation": (
            "One or more ssh_public_key values do not match a valid SSH public key format.\n"
            "Valid key types: ssh-ed25519 (recommended), ssh-rsa, ecdsa-sha2-nistp256/384/521,\n"
            "or sk-ssh-ed25519@openssh.com (FIDO2 hardware key).\n"
            "\n"
            "The key must be a single line: <type> <base64-body> [comment]\n"
            "Copy it directly from the output of:\n"
            "  cat ~/.ssh/id_ed25519.pub\n"
            "Ensure no line breaks were introduced by your editor or clipboard."
        ),
    },
    # -------------------------------------------------------------------------
    # SSH001 — SSH on default port 22
    #
    # Port 22 is the universal default for SSH and receives constant automated
    # credential-stuffing and brute-force probes from internet-wide scanners.
    # Moving to a non-standard port reduces noise in logs and alert streams.
    # This does not stop a targeted attacker who will port-scan, but it
    # significantly reduces automated attack surface for opportunistic bots.
    # This is a WARNING not ERROR — port 22 is fine for first-run bootstrap
    # and some operators deliberately keep the default.
    # -------------------------------------------------------------------------
    {
        "id": "SSH001",
        "severity": "WARNING",
        "check": lambda v: v.get("ssh_port") == 22,
        "message": "ssh_port is 22 (the default port)",
        "remediation": (
            "Port 22 is the default SSH port and receives constant automated "
            "credential-stuffing probes. Consider changing to an unprivileged port "
            "(1024-65535) in settings.yml. Fine for a first run, not for production."
        ),
    },
    # -------------------------------------------------------------------------
    # SEC001 — IDS disabled
    #
    # ids_enabled: false skips fail2ban (brute-force banning), Suricata
    # (network IDS, opt-in), and Samhain (file
    # integrity monitoring). All three layers are disabled simultaneously. A server without these tools
    # cannot detect or respond to active attacks in progress.
    # -------------------------------------------------------------------------
    {
        "id": "SEC001",
        "severity": "WARNING",
        "check": lambda v: not v.get("ids_enabled", True),
        "message": "ids_enabled: false — intrusion detection is off",
        "remediation": (
            "fail2ban, Suricata and Samhain are disabled. Recommended for "
            "production servers. Enable ids_enabled: true in settings.yml."
        ),
    },
    # -------------------------------------------------------------------------
    # SEC002 — security scanning disabled
    #
    # security_scanning_enabled: false skips AIDE (file integrity), Lynis (CIS audit),
    # rkhunter (rootkit scanner), chkrootkit, ClamAV (malware), and Logwatch
    # (log digest). Disabling all of these removes the ability to detect
    # post-compromise indicators such as modified system binaries or new SUID
    # files installed by an attacker.
    # -------------------------------------------------------------------------
    {
        "id": "SEC002",
        "severity": "WARNING",
        "check": lambda v: not v.get("security_scanning_enabled", True),
        "message": "security_scanning_enabled: false — AIDE, Lynis, rkhunter, ClamAV are off",
        "remediation": (
            "Security scanning tools are disabled. Recommended for production. "
            "Enable security_scanning_enabled: true in settings.yml."
        ),
    },
    # -------------------------------------------------------------------------
    # CFG001 — webhooks enabled but no targets configured
    #
    # The webhook role installs and configures syslog-ng for HTTP alert delivery.
    # If webhook_targets is empty, syslog-ng is configured but has no destinations
    # to POST to. The role installation overhead runs but delivers no value,
    # and future maintenance may be confused by an installed-but-inert component.
    # -------------------------------------------------------------------------
    {
        "id": "CFG001",
        "severity": "WARNING",
        "check": lambda v: v.get("webhook_enabled") and not v.get("webhook_targets"),
        "message": "webhook_enabled: true but webhook_targets is empty",
        "remediation": (
            "Webhooks are enabled but no destinations are configured. Add at least "
            "one entry to webhook_targets in settings.yml, or set webhook_enabled: false."
        ),
    },
    # -------------------------------------------------------------------------
    # TLS001 — Let's Encrypt HTTP-01 challenge may fail with cloudflared
    #
    # BunkerWeb uses Let's Encrypt HTTP-01 challenges by default. These require
    # port 80 to be publicly reachable from Let's Encrypt's validation servers.
    # When cloudflared is the only ingress path and port 80 is not publicly
    # routed (Cloudflare tunnels do not forward port 80 by default), HTTP-01
    # challenges will fail and certificates will not be issued or renewed.
    # -------------------------------------------------------------------------
    {
        "id": "TLS001",
        "severity": "WARNING",
        "check": lambda v: (
            v.get("cloudflared_enabled")
            and v.get("bunkerweb_enabled")
            and str((v.get("bunkerweb_settings") or {}).get("AUTO_LETS_ENCRYPT", "yes")).lower()
            in ("yes", "true")
        ),
        "message": (
            "cloudflared_enabled + bunkerweb_settings AUTO_LETS_ENCRYPT: yes — "
            "Let's Encrypt HTTP-01 challenges may fail"
        ),
        "remediation": (
            "When cloudflared is the only entry point and port 80 is not publicly "
            "reachable, Let's Encrypt HTTP-01 challenges will fail. Options:\n"
            "  1. Keep ports 80/443 publicly open (BunkerWeb firewall task does this by default)\n"
            "  2. Set AUTO_LETS_ENCRYPT: \"no\" in bunkerweb_settings (settings.yml) and manage\n"
            "     TLS at the Cloudflare edge instead (set SSL/TLS mode to Full in\n"
            "     the Cloudflare dashboard)."
        ),
    },
    # -------------------------------------------------------------------------
    # FW001 — egress filtering + cloudflared (informational verification reminder)
    #
    # The firewall role auto-adds egress rules for cloudflared (TCP/UDP 443)
    # when cloudflared_enabled: true and egress_filtering_enabled: true.
    # This is a WARNING to remind operators to verify the firewall role has
    # actually run after enabling cloudflared — if it has not, cloudflared's
    # outbound connections may be silently blocked by the egress deny policy.
    # -------------------------------------------------------------------------
    {
        "id": "FW001",
        "severity": "WARNING",
        "check": lambda v: (
            v.get("egress_filtering_enabled")
            and v.get("cloudflared_enabled")
        ),
        "message": (
            "egress_filtering_enabled + cloudflared_enabled: verify firewall role "
            "has been applied"
        ),
        "remediation": (
            "The firewall role auto-adds egress rules for cloudflared (TCP/UDP 443) "
            "when cloudflared_enabled: true. This warning is informational — ensure "
            "the firewall role has run after enabling cloudflared. Check with:\n"
            "  ufw status verbose | grep cloudflared"
        ),
    },
]


# =============================================================================
# Core functions
# =============================================================================


def load_vars(project_root, deployment):
    """The defaults merged, then the deployment's own settings over them.

    The defaults are the shared ones (roles/common, one file per subject)
    and each role's own. A deployment's group_vars/all/*.yml load in sorted
    order, as Ansible loads them, so a later file wins (settings.yml over
    prompted.yml); its secrets.yml is encrypted and skipped.
    """
    paths = sorted(glob.glob(os.path.join(project_root, "roles/common/defaults/main/*.yml")))
    paths += sorted(glob.glob(os.path.join(project_root, "roles/*/defaults/main.yml")))
    if deployment:
        paths += [p for p in sorted(glob.glob(os.path.join(deployment, "group_vars/all/*.yml")))
                  if os.path.basename(p) != "secrets.yml"]
    merged = {}
    loaded_files = []
    for path in paths:
        try:
            with open(path) as f:
                data = yaml.safe_load(f) or {}
            if isinstance(data, dict):
                merged.update(data)
                loaded_files.append(path)
            else:
                print(
                    f"{YELLOW}[WARN] {path} did not parse to a dict — skipped{RESET}",
                    file=sys.stderr,
                )
        except yaml.YAMLError as e:
            print(f"{RED}[ERROR] Failed to parse {path}: {e}{RESET}", file=sys.stderr)
    return merged, loaded_files


def run_checks(vars_dict, rules):
    """Run each rule against the merged vars dict and collect findings."""
    findings = []
    for rule in rules:
        try:
            if rule["check"](vars_dict):
                findings.append(
                    {
                        "id": rule["id"],
                        "severity": rule["severity"],
                        "message": rule["message"],
                        "remediation": rule["remediation"],
                    }
                )
        except Exception as e:
            # A broken rule lambda should not silently pass — report it.
            findings.append(
                {
                    "id": rule["id"],
                    "severity": "ERROR",
                    "message": f"Rule {rule['id']} raised an exception: {e}",
                    "remediation": "Check the rule implementation in check_conflicts.py.",
                }
            )
    return findings


def check_vault(deployment, findings):
    """Check that the deployment's secrets.yml is encrypted.

    A secrets file that is NOT encrypted (does not start with $ANSIBLE_VAULT)
    is a critical security issue: every secret is exposed in plaintext. A
    missing one is informational: the first run creates it.
    """
    vault_path = os.path.join(deployment, "group_vars", "all", "secrets.yml")

    if not os.path.exists(vault_path):
        findings.append(
            {
                "id": "VLT001",
                "severity": "INFO",
                "message": f"{vault_path} not found",
                "remediation": (
                    "The playbook's first run asks for the SMTP login and a vault\n"
                    "password, and creates it encrypted."
                ),
            }
        )
        return

    try:
        with open(vault_path) as f:
            first_line = f.readline().strip()
    except OSError as e:
        findings.append(
            {
                "id": "VLT000",
                "severity": "ERROR",
                "message": f"Could not read {vault_path}: {e}",
                "remediation": f"Check file permissions: ls -la {vault_path}",
            }
        )
        return

    if not first_line.startswith("$ANSIBLE_VAULT"):
        findings.append(
            {
                "id": "VLT002",
                "severity": "CRITICAL",
                "message": f"{vault_path} is NOT encrypted (missing $ANSIBLE_VAULT header)",
                "remediation": (
                    "It contains plaintext secrets. Encrypt it immediately:\n"
                    f"  ansible-vault encrypt {vault_path}\n"
                    "Then verify:\n"
                    f"  head -1 {vault_path}  # Should show: $ANSIBLE_VAULT;1.1;AES256"
                ),
            }
        )


def print_findings(findings, use_json):
    """Print findings to stdout in human-readable or JSON format."""
    if use_json:
        print(json.dumps(findings, indent=2))
        return

    if not findings:
        print(f"{GREEN}✓ No configuration conflicts detected.{RESET}")
        return

    # Sort by severity (CRITICAL first) then by ID for consistent output
    findings_sorted = sorted(
        findings,
        key=lambda f: (SEVERITY_ORDER.get(f["severity"], 99), f["id"]),
    )

    for f in findings_sorted:
        colour = SEVERITY_COLOUR.get(f["severity"], "")
        print(f"\n{colour}[{f['severity']}] {f['id']}: {f['message']}{RESET}")
        for line in f["remediation"].splitlines():
            print(f"  {line}")

    errors = [f for f in findings if f["severity"] in ("CRITICAL", "ERROR")]
    warnings = [f for f in findings if f["severity"] == "WARNING"]
    infos = [f for f in findings if f["severity"] == "INFO"]

    print(f"\n{'─' * 60}")
    if errors:
        print(
            f"{RED}{BOLD}{len(errors)} error(s), {len(warnings)} warning(s) — "
            f"fix errors before deploying.{RESET}"
        )
    elif warnings:
        print(
            f"{YELLOW}{len(warnings)} warning(s) — review before production deployment.{RESET}"
        )
    else:
        print(f"{GREEN}✓ {len(infos)} info finding(s) only — no blocking issues.{RESET}")


def main():
    parser = argparse.ArgumentParser(
        description="Detect conflicting or insecure Ansible configurations.",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog=__doc__,
    )
    parser.add_argument(
        "--deployment",
        default="",
        help="A deployment's inventory directory (inventories/<name>), whose settings "
        "are checked over the defaults, and whose secrets.yml must be encrypted",
    )
    parser.add_argument(
        "--project-root",
        default=".",
        help="Path to the playbook's root, where the roles are (default: current directory)",
    )
    parser.add_argument(
        "--json",
        action="store_true",
        help="Output findings as JSON instead of human-readable text",
    )
    args = parser.parse_args()

    if not args.json:
        print(f"{BOLD}Configuration conflict check{RESET}")
        print(f"Deployment: {os.path.abspath(args.deployment) if args.deployment else '(defaults only)'}")

    vars_dict, loaded = load_vars(args.project_root, args.deployment)

    if not args.json and loaded:
        print(f"Loaded {len(loaded)} file(s): {', '.join(os.path.basename(p) for p in loaded)}")

    findings = run_checks(vars_dict, RULES)
    if args.deployment:
        check_vault(args.deployment, findings)
    print_findings(findings, args.json)

    has_errors = any(f["severity"] in ("CRITICAL", "ERROR") for f in findings)
    sys.exit(1 if has_errors else 0)


if __name__ == "__main__":
    main()
