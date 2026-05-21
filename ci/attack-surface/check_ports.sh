#!/usr/bin/env bash
# =============================================================================
# check_ports.sh — enumerate all listening ports and categorise by exposure
#
# Usage: check_ports.sh
# Output: structured list of external-facing and loopback-only listening ports
# Exit code: 0 always (informational only — CI compares against expected_ports.yml)
#
# Run this script on the target host AFTER provisioning to verify the attack
# surface matches the expectations defined in expected_ports.yml. An unexpected
# external-facing port indicates a service was installed or started that was
# not anticipated by the provisioning plan.
#
# WHY LOOPBACK PORTS ARE CATEGORISED SEPARATELY:
#   Ports bound to 127.0.0.1 (IPv4 loopback) or ::1 (IPv6 loopback) are only
#   reachable from processes running on the same host. They cannot be reached
#   from the network and are not part of the external attack surface. Treating
#   them as separate avoids false-positive alerts for services like nullmailer
#   (local SMTP submission on port 25) that are deliberately loopback-only.
#
# HOW THE OUTPUT IS USED:
#   CI runs this script after molecule/packer provisioning and compares the
#   external port list against expected_ports.yml for the active scenario.
#   Any port in the actual output but not in expected_ports.yml is flagged
#   as an attack surface regression that must be reviewed before merging.
# =============================================================================
set -euo pipefail

echo "=== Listening TCP ports ==="
echo ""

echo "EXTERNAL (reachable from network — 0.0.0.0 or ::):"
# ss -tlnp: TCP, listening, numeric ports, show process
# awk: skip the header (NR>1), filter for non-loopback and non-null addresses
# 0.0.0.0:0 appears in the Local Address column for unbound sockets — skip those
ss -tlnp | awk 'NR>1 && $4 !~ /^(127\.|::1|0\.0\.0\.0:0$)/ {print "  TCP " $4}' | sort -u || true

echo ""
echo "LOOPBACK ONLY (127.0.0.1 / ::1 — not reachable from network):"
ss -tlnp | awk 'NR>1 && $4 ~ /^(127\.|::1)/ {print "  TCP " $4}' | sort -u || true

echo ""
echo "=== Listening UDP ports ==="
echo ""

echo "EXTERNAL:"
# Same logic as TCP — ss -ulnp for UDP
ss -ulnp | awk 'NR>1 && $4 !~ /^(127\.|::1|0\.0\.0\.0:0$)/ {print "  UDP " $4}' | sort -u || true

echo ""
echo "LOOPBACK ONLY:"
ss -ulnp | awk 'NR>1 && $4 ~ /^(127\.|::1)/ {print "  UDP " $4}' | sort -u || true

echo ""
echo "=== Summary ==="

# Count external-facing ports (non-loopback listening sockets)
external_tcp=$(ss -tlnp | awk 'NR>1 && $4 !~ /^(127\.|::1|0\.0\.0\.0:0$)/' | wc -l || echo 0)
external_udp=$(ss -ulnp | awk 'NR>1 && $4 !~ /^(127\.|::1|0\.0\.0\.0:0$)/' | wc -l || echo 0)

echo "External TCP: ${external_tcp} port(s)"
echo "External UDP: ${external_udp} port(s)"
echo ""
echo "Compare against expected_ports.yml for the active scenario."
echo "Unexpected external ports indicate an unplanned service is listening."
