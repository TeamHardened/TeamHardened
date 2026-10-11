#!/usr/bin/python3 -I
# =============================================================================
# probe.py — one HTTP(S) request to node_exporter, optionally from a chosen
# local source address. Test helper for molecule/monitoring_exporter only.
#
#   probe.py <scheme> <dest-ip> <port> [--source IP] [--ca FILE]
#            [--user U --password P] [--timeout S]
#
# Prints one line: "status <code> <bytes>" (and, with --body, the body after
# it), "timeout", "refused" or "error <text>". Always exits 0 — the caller
# asserts on the output. --source binds the client socket to a local
# address, which is how the tests make a request "from" another IP.
# =============================================================================
import argparse
import base64
import http.client
import socket
import ssl
import sys

p = argparse.ArgumentParser()
p.add_argument('scheme', choices=['http', 'https'])
p.add_argument('host')
p.add_argument('port', type=int)
p.add_argument('--source')
p.add_argument('--ca')
p.add_argument('--user')
p.add_argument('--password')
p.add_argument('--timeout', type=float, default=5)
p.add_argument('--body', action='store_true')
a = p.parse_args()

src = (a.source, 0) if a.source else None
headers = {}
if a.user is not None:
    token = base64.b64encode(f'{a.user}:{a.password}'.encode()).decode()
    headers['Authorization'] = f'Basic {token}'
try:
    if a.scheme == 'https':
        ctx = ssl.create_default_context(cafile=a.ca) if a.ca else ssl._create_unverified_context()
        conn = http.client.HTTPSConnection(a.host, a.port, timeout=a.timeout,
                                           source_address=src, context=ctx)
    else:
        conn = http.client.HTTPConnection(a.host, a.port, timeout=a.timeout, source_address=src)
    conn.request('GET', '/metrics', headers=headers)
    resp = conn.getresponse()
    body = resp.read().decode(errors='replace')
    print(f'status {resp.status} {len(body)}')
    if a.body:
        print(body)
except (socket.timeout, TimeoutError):
    print('timeout')
except ConnectionRefusedError:
    print('refused')
except Exception as exc:  # noqa: BLE001 — report anything else as data
    print(f'error {type(exc).__name__}: {exc}')
sys.exit(0)
