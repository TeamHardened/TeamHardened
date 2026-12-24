#!/usr/bin/env python3
# =============================================================================
# onion-client-key.py — your key for the hosts' SSH onion services
#
# WHY THIS EXISTS:
#   A host with tor_ssh_onion_enabled publishes its SSH as a Tor onion
#   service that only the listed admins can find (restricted discovery, Tor's
#   "client authorization"): the service's descriptor, which tells Tor how to
#   reach it, is encrypted to each admin's x25519 public key. Your Tor needs
#   the matching private key to read it; without it the .onion address leads
#   nowhere. The private half never leaves your workstation; the public half
#   goes in your admin_users entry, as onion_client_key.
#   (roles/tor/README.md, "Connecting over the onion")
#
# USAGE (from the repository root, with the virtual environment active):
#   scripts/onion-client-key.py new
#       Make your key pair, once. Saves the private key (only you can read
#       it) and prints the public half for onion_client_key.
#   scripts/onion-client-key.py public
#       Print the public half again.
#   scripts/onion-client-key.py auth-file <host>.onion [--dir DIR]
#       After the first run, write the file your Tor reads for that host
#       (ClientOnionAuthDir, default ~/.tor/onion-auth/).
#   scripts/onion-client-key.py auth-file <host>.onion --print-private
#       Print the private key instead, for Tor Browser's "enter your key"
#       prompt (its SOCKS port is 9150).
#
#   --key FILE  where the private key is kept
#               (default ~/.config/teamhardened/onion-client.key)
#
# One key pair serves every host: each lists the same public half.
# =============================================================================

import argparse
import base64
import os
import re
import sys
from pathlib import Path

try:
    from cryptography.hazmat.primitives import serialization
    from cryptography.hazmat.primitives.asymmetric.x25519 import X25519PrivateKey
except ImportError:
    sys.exit("onion-client-key.py needs the 'cryptography' library: activate the "
             "repository's virtual environment (. .venv/bin/activate) first.")

DEFAULT_KEY = Path.home() / ".config" / "teamhardened" / "onion-client.key"
DEFAULT_AUTH_DIR = Path.home() / ".tor" / "onion-auth"
# A v3 onion address: 56 characters of base32, then .onion
ONION = re.compile(r"^([a-z2-7]{56})(\.onion)?$")


def b32(raw: bytes) -> str:
    """Tor's form: base32, upper case, without the trailing = padding."""
    return base64.b32encode(raw).decode().rstrip("=")


def raw_private(key: X25519PrivateKey) -> bytes:
    return key.private_bytes(serialization.Encoding.Raw,
                             serialization.PrivateFormat.Raw,
                             serialization.NoEncryption())


def raw_public(key: X25519PrivateKey) -> bytes:
    return key.public_key().public_bytes(serialization.Encoding.Raw,
                                         serialization.PublicFormat.Raw)


def load(path: Path) -> X25519PrivateKey:
    try:
        text = path.read_text().strip()
    except FileNotFoundError:
        sys.exit(f"No key at {path} . Make one first: scripts/onion-client-key.py new")
    raw = base64.b32decode(text + "=" * (-len(text) % 8))
    return X25519PrivateKey.from_private_bytes(raw)


def write_private(path: Path, content: str) -> None:
    """Create a file only its owner can read, refusing to replace one."""
    path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    with os.fdopen(fd, "w") as f:
        f.write(content)


def main() -> None:
    p = argparse.ArgumentParser(description="Your key for the hosts' SSH onion services.")
    p.add_argument("--key", type=Path, default=DEFAULT_KEY, help=f"private key file (default {DEFAULT_KEY})")
    sub = p.add_subparsers(dest="cmd", required=True)
    sub.add_parser("new", help="make your key pair and print the public half")
    sub.add_parser("public", help="print the public half")
    a = sub.add_parser("auth-file", help="write your Tor's key file for one host")
    a.add_argument("address", help="the host's onion address (tor_onion_address)")
    a.add_argument("--dir", type=Path, default=DEFAULT_AUTH_DIR, help=f"your Tor's ClientOnionAuthDir (default {DEFAULT_AUTH_DIR})")
    a.add_argument("--print-private", action="store_true", help="print the private key (for Tor Browser) instead")
    args = p.parse_args()

    if args.cmd == "new":
        if args.key.exists():
            sys.exit(f"{args.key} exists already; its public half: "
                     "scripts/onion-client-key.py public . Delete it first only if "
                     "you mean to replace your key (then update onion_client_key and run the playbook).")
        key = X25519PrivateKey.generate()
        write_private(args.key, b32(raw_private(key)) + "\n")
        print(f"Private key saved in {args.key} (only you can read it; keep a copy in your password manager).")
        print("Your onion_client_key (the public half, for your admin_users entry):")
        print(b32(raw_public(key)))
        return

    key = load(args.key)
    if args.cmd == "public":
        print(b32(raw_public(key)))
        return

    m = ONION.match(args.address.strip().lower())
    if not m:
        sys.exit(f"{args.address!r} is not a v3 onion address (56 characters of a-z and 2-7, then .onion).")
    host = m.group(1)
    if args.print_private:
        print(b32(raw_private(key)))
        return
    # The format Tor reads in ClientOnionAuthDir: <address without .onion>:descriptor:x25519:<private key>
    path = args.dir / f"{host[:16]}.auth_private"
    try:
        write_private(path, f"{host}:descriptor:x25519:{b32(raw_private(key))}\n")
    except FileExistsError:
        sys.exit(f"{path} exists already.")
    print(f"Wrote {path} . Your Tor reads it with this line in its torrc:")
    print(f"  ClientOnionAuthDir {args.dir}")
    print("then reload it (roles/tor/README.md, \"Connecting over the onion\").")


if __name__ == "__main__":
    main()
