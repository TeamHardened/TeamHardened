# -*- coding: utf-8 -*-
# §doc common.port-ranges — Ports and port ranges
"""Filters for the port settings: a single port (5060) or a range of ports
("10000:20000", UFW's and iptables' notation), in every firewall list and
projects entry that takes a port (public_ports, peer_ports, egress_ports,
firewall_public_ports, firewall_blocked_ports, firewall_peer_rules,
firewall_egress_allowlist).

Why ranges: some services take a whole span of ports, not one. A phone
system (Asterisk) sends each call's audio (RTP) on its own UDP port from a
range it is configured with; listing 10,000 single ports is no option, and
opening every port is no security at all. A range opens exactly the span
the service is configured for.

Why the checks live here: a range in a place that compares single ports
(the duplicate-claim check, the SSH-port guard, the loopback-only checks)
would slip past a string comparison. "10000:20000" never equals "10500",
yet claims it. Each check asks these filters whether two specs overlap or
whether a spec covers a port, so a range is held to the same rules as each
port in it.

A range given to Compose ("10000-20000:10000-20000/udp") is written with a
dash there; `port_bounds` reads both.
"""

from __future__ import annotations

import re

_SPEC = re.compile(r"^\s*(\d{1,5})(?:\s*[:-]\s*(\d{1,5}))?\s*$")


def port_bounds(value):
    """[low, high] for a port (5060) or a range ("10000:20000", "10000-20000"),
    or [] when the value is neither: not a number, 0, above 65535, or a range
    whose end comes before its start. "any" is not a port here."""
    if isinstance(value, bool):
        return []
    m = _SPEC.match(str(value))
    if not m:
        return []
    low = int(m.group(1))
    high = int(m.group(2)) if m.group(2) is not None else low
    if not 1 <= low <= high <= 65535:
        return []
    return [low, high]


def is_port_range(value):
    """True for a valid range of more than one port."""
    b = port_bounds(value)
    return bool(b) and b[0] != b[1]


def _protos(proto):
    p = str(proto or "tcp").lower()
    return {"tcp", "udp"} if p == "any" else {p}


def port_covers(spec, port, proto=None, spec_proto=None):
    """True when the port or range `spec` contains `port`. With `proto`,
    the protocols must meet too (a spec_proto of "any" covers both)."""
    b = port_bounds(spec)
    p = port_bounds(port)
    if not b or not p:
        return False
    if proto is not None and not (_protos(spec_proto) & _protos(proto)):
        return False
    return b[0] <= p[0] and p[1] <= b[1]


def published_covering(published, port, proto="tcp"):
    """How many entries of a published-ports list ("8080/tcp",
    "10000-10100/udp") include `port` for `proto`. The loopback-only checks
    compare this count on loopback with the count on every address: a
    range published beyond loopback that contains a guarded port exposes it,
    though no entry names that port alone."""
    count = 0
    for entry in published or []:
        spec, _, eproto = str(entry).partition("/")
        if port_covers(spec, port, proto, eproto or "tcp"):
            count += 1
    return count


def port_conflicts(claims):
    """Claims that overlap: each claim is {'port', 'proto', 'who'}; two
    overlap when their port spans meet and their protocols meet. Returns
    one line per overlapping pair, "10000:20000/udp (a) and 15060/udp (b)"."""
    out = []
    items = [c for c in (claims or []) if port_bounds(c.get("port"))]
    for i, a in enumerate(items):
        ba = port_bounds(a.get("port"))
        for b in items[i + 1:]:
            bb = port_bounds(b.get("port"))
            if ba[0] > bb[1] or bb[0] > ba[1]:
                continue
            if not (_protos(a.get("proto")) & _protos(b.get("proto"))):
                continue
            out.append("%s/%s (%s) and %s/%s (%s)" % (
                a.get("port"), a.get("proto") or "tcp", a.get("who"),
                b.get("port"), b.get("proto") or "tcp", b.get("who")))
    return out


class FilterModule:
    def filters(self):
        return {
            "port_bounds": port_bounds,
            "is_port_range": is_port_range,
            "port_covers": port_covers,
            "published_covering": published_covering,
            "port_conflicts": port_conflicts,
        }
