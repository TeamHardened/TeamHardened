#!/usr/bin/env python3
"""Start QEMU's guest agent as its unit does and ask it, as a hypervisor would.

Prints JSON: for each command "answered" or "refused", and under "ran"
whether the command it was asked to run was run.
"""
import json
import os
import re
import shlex
import socket
import subprocess
import time

SOCK = "/run/guest-agent-test.sock"
MARK = "/run/guest-agent-test.ran"

unit = subprocess.run(["systemctl", "cat", "qemu-guest-agent.service"],
                      capture_output=True, text=True, check=True).stdout
# The last ExecStart= is the one in force; "-" ignores a failed start.
command = re.findall(r"^ExecStart=-?(\S.*)$", unit, re.M)[-1]
argv = [a for a in shlex.split(command) if "FSFREEZE_HOOK" not in a]
agent = subprocess.Popen(argv + ["--method=unix-listen", "--path=" + SOCK],
                         stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
try:
    for _ in range(50):
        if os.path.exists(SOCK):
            break
        time.sleep(0.1)
    s = socket.socket(socket.AF_UNIX)
    s.settimeout(10)
    s.connect(SOCK)
    f = s.makefile("rwb")
    ask = {
        "guest-ping": None,
        "guest-network-get-interfaces": None,
        "guest-fsfreeze-status": None,
        "guest-exec": {"path": "/bin/touch", "arg": [MARK]},
        "guest-file-open": {"path": "/etc/shadow"},
        "guest-set-user-password": {"username": "root", "password": "eA==", "crypted": False},
        "guest-ssh-add-authorized-keys": {"username": "root", "keys": ["ssh-ed25519 AAAA test"]},
    }
    result = {}
    for name, args in ask.items():
        q = {"execute": name}
        if args:
            q["arguments"] = args
        f.write(json.dumps(q).encode() + b"\n")
        f.flush()
        reply = json.loads(f.readline())
        error = reply.get("error", {}).get("desc", "")
        result[name] = ("answered" if "return" in reply else
                        "refused" if "disabled" in error or "not allowed" in error else error)
    time.sleep(1)
    result["ran"] = "yes" if os.path.exists(MARK) else "no"
    print(json.dumps(result))
finally:
    agent.kill()
    for p in (SOCK, MARK):
        if os.path.exists(p):
            os.unlink(p)
