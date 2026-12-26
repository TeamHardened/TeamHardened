#!/usr/bin/python3 -I
"""Probes for tests/kernel/base-hardening.yml, run as an ordinary account.

base-hardening-probe.py sockets   try a socket of each refused protocol
base-hardening-probe.py io_uring  try to set up an io_uring
base-hardening-probe.py procs     count the processes of other accounts in /proc
base-hardening-probe.py strip IN OUT  (as root) write module IN without its signature

Each probe prints one JSON object. The probes only ask; what the kernel
loaded because of them is read afterwards, as root, by the playbook.
"""
import ctypes
import errno
import json
import os
import socket
import sys

# Address family, socket type and protocol that make the kernel load each
# refused protocol's module on demand (request_module "net-pf-...").
SOCKETS = {
    "dccp": (socket.AF_INET, 6, 33),        # SOCK_DCCP, IPPROTO_DCCP
    "sctp": (socket.AF_INET, socket.SOCK_STREAM, 132),
    "rds": (21, socket.SOCK_SEQPACKET, 0),  # AF_RDS
    "tipc": (30, socket.SOCK_RDM, 0),       # AF_TIPC
    "atm": (8, socket.SOCK_DGRAM, 0),       # AF_ATMPVC
    "can": (29, socket.SOCK_RAW, 1),        # AF_CAN, CAN_RAW
    "rxrpc": (33, socket.SOCK_DGRAM, socket.AF_INET),  # AF_RXRPC
    "bluetooth": (31, socket.SOCK_RAW, 1),  # AF_BLUETOOTH, BTPROTO_HCI
}


def sockets():
    out = {}
    for name, (family, kind, proto) in SOCKETS.items():
        try:
            socket.socket(family, kind, proto).close()
            out[name] = "opened"
        except OSError as e:
            out[name] = errno.errorcode.get(e.errno, str(e.errno))
    # The kernel's cryptography for programs: the socket opens, and naming a
    # kind of cipher loads that kind's module.
    try:
        with socket.socket(socket.AF_ALG, socket.SOCK_SEQPACKET, 0) as s:
            s.bind(("aead", "gcm(aes)"))
        out["algif_aead"] = "opened"
    except OSError as e:
        out["algif_aead"] = errno.errorcode.get(e.errno, str(e.errno))
    # Loads vsock, which stays allowed (guest tools use it), and with it
    # vsock_loopback where nothing refuses that: the caller looks for the
    # module, so whether the socket opened is not reported.
    try:
        socket.socket(socket.AF_VSOCK, socket.SOCK_STREAM, 0).close()
    except OSError:
        pass
    return out


def io_uring():
    libc = ctypes.CDLL(None, use_errno=True)
    params = ctypes.create_string_buffer(120)  # struct io_uring_params, zeroed
    fd = libc.syscall(425, 1, params)          # io_uring_setup(1, &params)
    if fd >= 0:
        os.close(fd)
        return {"io_uring": "opened"}
    return {"io_uring": errno.errorcode.get(ctypes.get_errno(), "?")}


def procs():
    me, others = os.getuid(), 0
    for entry in os.listdir("/proc"):
        if entry.isdigit():
            try:
                if os.stat(f"/proc/{entry}").st_uid != me:
                    others += 1
            except OSError:
                pass  # ended meanwhile
    return {"others": others}


def strip(src, dst):
    """Cut the appended signature off a kernel module."""
    data = open(src, "rb").read()
    magic = b"~Module signature appended~\n"
    if not data.endswith(magic):
        sys.exit(f"{src} is not signed")
    # struct module_signature (12 bytes) precedes the magic; its last four
    # bytes are the signature's length, big-endian.
    sig_len = int.from_bytes(data[-len(magic) - 4:-len(magic)], "big")
    open(dst, "wb").write(data[:len(data) - len(magic) - 12 - sig_len])


if __name__ == "__main__":
    if sys.argv[1] == "strip":
        strip(sys.argv[2], sys.argv[3])
    else:
        print(json.dumps({"sockets": sockets, "io_uring": io_uring, "procs": procs}[sys.argv[1]]()))
