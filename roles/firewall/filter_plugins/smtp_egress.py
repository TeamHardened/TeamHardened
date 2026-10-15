# -*- coding: utf-8 -*-
# §doc firewall.smtp-ranges — Provider ranges for the SMTP rule
"""Filters that turn a mail provider's published IP-range list into the
address ranges the SMTP egress rule may reach (firewall role, egress.yml).

Why: UFW rules take IP addresses only, never hostnames, and a provider's
SMTP host resolves to different addresses over time and by region. Pinning
the rule to today's DNS answer breaks alerting silently when it changes;
opening the port to every address lets a compromised host send mail (or
anything else on that port) anywhere. The providers below publish
authoritative, machine-readable lists of the ranges their services use, so
the rule can be limited to those.

All filters run on the Ansible controller and raise AnsibleFilterError on
malformed input, so a broken download can never turn into a broken rule set.
"""

from __future__ import annotations

import ipaddress
import socket

from ansible.errors import AnsibleFilterError


def _net(text):
    try:
        return ipaddress.ip_network(str(text).strip(), strict=True)
    except ValueError as exc:
        raise AnsibleFilterError(f"not a valid CIDR prefix: {text!r} ({exc})") from exc


def _google_prefixes(doc, what):
    try:
        entries = doc["prefixes"]
    except (KeyError, TypeError) as exc:
        raise AnsibleFilterError(f"{what}: no 'prefixes' list") from exc
    nets = []
    for entry in entries:
        value = entry.get("ipv4Prefix") or entry.get("ipv6Prefix")
        if not value:
            raise AnsibleFilterError(f"{what}: entry without a prefix: {entry!r}")
        nets.append(_net(value))
    return nets


def google_owned_prefixes(goog, cloud):
    """Prefixes from goog.json that do not overlap cloud.json at all.

    goog.json lists every range Google announces, INCLUDING the ranges it
    leases to Google Cloud customers (cloud.json). An egress rule to the
    whole of goog.json would let a compromised host reach any customer's
    VM on that port — an attacker can rent one in minutes. Google's own
    guidance is to subtract cloud.json; this keeps only the goog.json
    prefixes that contain no customer space at all (fewer, larger prefixes,
    so fewer UFW rules). ensure_covered() adds back what that drops if the
    SMTP host ever resolves into it.
    """
    goog_nets = _google_prefixes(goog, "goog.json")
    cloud_nets = _google_prefixes(cloud, "cloud.json")
    keep = [n for n in goog_nets
            if not any(n.version == c.version and n.overlaps(c) for c in cloud_nets)]
    return [str(n) for n in sorted(keep, key=lambda n: (n.version, n))]


def google_non_cloud_prefixes(goog, cloud):
    """goog.json minus cloud.json, address by address (Google's documented
    method). Used as the pool ensure_covered() picks extra prefixes from."""
    goog_nets = _google_prefixes(goog, "goog.json")
    cloud_nets = _google_prefixes(cloud, "cloud.json")
    result = []
    for net in goog_nets:
        parts = [net]
        for cnet in cloud_nets:
            if cnet.version != net.version:
                continue
            nxt = []
            for part in parts:
                if not part.overlaps(cnet):
                    nxt.append(part)
                elif part.subnet_of(cnet):
                    continue
                else:
                    nxt.extend(part.address_exclude(cnet))
            parts = nxt
        result.extend(parts)
    return [str(n) for n in ipaddress.collapse_addresses(n for n in result if n.version == 4)] + \
        [str(n) for n in ipaddress.collapse_addresses(n for n in result if n.version == 6)]


def m365_smtp_prefixes(endpoints, port):
    """Prefixes of the Microsoft 365 endpoint-service rows for Exchange
    Online that list the given TCP port (587: smtp.office365.com /
    outlook.office365.com client submission)."""
    if not isinstance(endpoints, list):
        raise AnsibleFilterError("Microsoft 365 endpoints: expected a JSON list")
    port = str(port)
    nets = []
    for row in endpoints:
        if row.get("serviceArea") != "Exchange":
            continue
        ports = [p.strip() for p in str(row.get("tcpPorts", "")).split(",")]
        if port in ports:
            nets.extend(_net(ip) for ip in row.get("ips", []))
    nets = sorted(set(nets), key=lambda n: (n.version, n))
    return [str(n) for n in nets]


def resolve_addresses(host):
    """Every IPv4/IPv6 address the controller's resolver returns for host
    (empty list if it does not resolve)."""
    try:
        infos = socket.getaddrinfo(host, None, proto=socket.IPPROTO_TCP)
    except socket.gaierror:
        return []
    return sorted({info[4][0].split("%")[0] for info in infos})


def ip_literals(values):
    """The entries of values that are IP address literals (normalised).
    Used to tell an SMTP host given as an IP address (exact rule) from a
    hostname (rules from DNS, see smtp_resolved.yml)."""
    out = []
    for text in values:
        try:
            out.append(str(ipaddress.ip_address(str(text).strip())))
        except ValueError:
            continue
    return out


def ensure_covered(selected, pool, addresses):
    """Return selected plus, for every address not inside it, the pool
    prefix that contains it. Addresses outside the pool are ignored (the
    caller reports them): they are not the provider's, per its own list."""
    nets = [_net(n) for n in selected]
    pool_nets = [_net(n) for n in pool]
    for text in addresses:
        addr = ipaddress.ip_address(text)
        if any(addr.version == n.version and addr in n for n in nets):
            continue
        for candidate in pool_nets:
            if addr.version == candidate.version and addr in candidate:
                nets.append(candidate)
                break
    nets = sorted(set(nets), key=lambda n: (n.version, n))
    return [str(n) for n in nets]


def uncovered_addresses(addresses, prefixes):
    """Addresses not inside any of the prefixes."""
    nets = [_net(n) for n in prefixes]
    out = []
    for text in addresses:
        addr = ipaddress.ip_address(text)
        if not any(addr.version == n.version and addr in n for n in nets):
            out.append(text)
    return out


class FilterModule:
    def filters(self):
        return {
            "google_owned_prefixes": google_owned_prefixes,
            "google_non_cloud_prefixes": google_non_cloud_prefixes,
            "m365_smtp_prefixes": m365_smtp_prefixes,
            "resolve_addresses": resolve_addresses,
            "ensure_covered": ensure_covered,
            "ip_literals": ip_literals,
            "uncovered_addresses": uncovered_addresses,
        }
