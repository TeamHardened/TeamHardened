#!/usr/bin/env python3
"""Check a Linode or Hetzner Cloud server's settings at the provider.

For servers made by hand (Cloud Manager, Hetzner Console), and for servers
launch.yml created. The server's own hardening is the playbook's work; this
checks what only the provider's API can see and reports each setting:

  OK         as it should be
  FIXED      it was not; --fix changed it
  NEEDS FIX  it is not; --fix would change it
  MANUAL     it is not, and only you can change it: the message says how
  INFO       worth knowing, nothing wrong

  check-cloud-server.py linode web1          (token in LINODE_TOKEN)
  check-cloud-server.py hetzner web1 --fix   (token in HCLOUD_TOKEN)
  check-cloud-server.py linode web1 --token-file ~/.config/linode-token

Read-only tokens are enough without --fix. The token is read from the
environment or a file, never the command line, where other users of the
machine and the shell's history would see it. Standard library only.
docs/servers-by-hand.md explains each check.
"""

import argparse
import json
import os
import sys
import urllib.error
import urllib.parse
import urllib.request

RESULTS = []


def result(status, message):
    RESULTS.append(status)
    print(f"{status:<10} {message}")


class Api:
    def __init__(self, base, token):
        self.base = base
        self.token = token

    def call(self, method, path, body=None, headers=None):
        data = json.dumps(body).encode() if body is not None else None
        request = urllib.request.Request(self.base + path, data=data, method=method)
        request.add_header("Authorization", f"Bearer {self.token}")
        request.add_header("Content-Type", "application/json")
        for key, value in (headers or {}).items():
            request.add_header(key, value)
        try:
            with urllib.request.urlopen(request, timeout=30) as response:
                text = response.read().decode()
        except urllib.error.HTTPError as error:
            detail = error.read().decode(errors="replace")[:300]
            raise SystemExit(f"{method} {path}: HTTP {error.code} {detail}") from None
        except urllib.error.URLError as error:
            raise SystemExit(f"{method} {path}: {error.reason}") from None
        return json.loads(text) if text else {}


# The checks name the fix; with --fix, apply it.
def fixable(ok, what, wrong, fix, args):
    if ok:
        result("OK", what)
    elif args.fix:
        fix()
        result("FIXED", what)
    else:
        result("NEEDS FIX", f"{what} - {wrong} (--fix changes it)")


# "TCP 22 from 203.0.113.0/24" for each rule that lets traffic in. Linode's
# rules carry an action and their addresses by family; Hetzner's accept, with
# a list of sources.
def inbound_summary(rules, port_key):
    allowed = []
    for rule in rules:
        if rule.get("action", "ACCEPT") != "ACCEPT":
            continue
        sources = rule.get("source_ips")
        if sources is None:
            addresses = rule.get("addresses") or {}
            sources = (addresses.get("ipv4") or []) + (addresses.get("ipv6") or [])
        everyone = {"0.0.0.0/0", "::/0"}
        where = "anywhere" if not sources or everyone & set(sources) else ", ".join(sources)
        allowed.append(f"{rule.get('protocol', '?')} {rule.get(port_key) or 'all ports'} from {where}")
    return allowed


def check_linode(args, token):
    api = Api("https://api.linode.com/v4", token)
    found = api.call("GET", "/linode/instances", headers={"X-Filter": json.dumps({"label": args.name})})["data"]
    if len(found) != 1:
        raise SystemExit(f"Linode has {len(found)} instances labelled '{args.name}'")
    linode = found[0]
    lid = linode["id"]
    print(f"Linode {lid} '{args.name}', {linode['type']} in {linode['region']}, image {linode.get('image')}")

    # The account: everything else depends on who can log in to it.
    profile = api.call("GET", "/profile")
    result("OK" if profile.get("two_factor_auth") else "MANUAL",
           "Your Linode login has two-factor authentication" if profile.get("two_factor_auth") else
           "Two-factor authentication - your Linode login has none: whoever has its password can read every "
           "server's disk, reset its root password and open its console. Turn it on: Cloud Manager, My Profile, Login & Authentication")
    lish = profile.get("lish_auth_method")
    result("OK" if lish in ("keys_only", "disabled") else "MANUAL",
           f"Lish console logins: {lish}" if lish in ("keys_only", "disabled") else
           "Lish console - it accepts your Linode password, so a stolen password opens every server's console. "
           "Set it to keys only: My Profile, Login & Authentication, Lish")

    # The kernel: the distribution's own, through its GRUB.
    configs = api.call("GET", f"/linode/instances/{lid}/configs")["data"]
    for config in configs:
        cid = config["id"]
        kernel = config.get("kernel")
        fixable(kernel == "linode/grub2",
                f"Configuration '{config['label']}' boots the distribution's kernel (GRUB 2)",
                f"it boots {kernel}, Linode's own kernel: the distribution's security updates never reach the running "
                "kernel, and its modules (the firewall's) do not load",
                lambda cid=cid: api.call("PUT", f"/linode/instances/{lid}/configs/{cid}", {"kernel": "linode/grub2"}),
                args)
    if args.fix and "FIXED" in RESULTS:
        result("INFO", "The kernel change takes effect at the next reboot from Cloud Manager (or linode-cli linodes reboot)")

    # The Cloud Firewall: the provider's filter in front of the host's own.
    firewalls = api.call("GET", f"/linode/instances/{lid}/firewalls")["data"]
    active = [f for f in firewalls if f.get("status") == "enabled"]
    if not active:
        result("MANUAL", "Cloud Firewall - none is attached. The host's own firewall (UFW) filters already; a Cloud "
               "Firewall adds a filter Linode runs, which nothing on a compromised host can turn off. Create one that "
               "drops inbound by default and accepts your SSH port (and 80/443 for a website), and attach it")
    for firewall in active:
        rules = firewall.get("rules", {})
        policy = rules.get("inbound_policy")
        allowed = inbound_summary(rules.get("inbound", []), "ports")
        if policy == "DROP":
            result("OK", f"Cloud Firewall '{firewall['label']}' drops inbound except: {'; '.join(allowed) or 'nothing'}")
        else:
            result("MANUAL", f"Cloud Firewall '{firewall['label']}' - its inbound policy is {policy}: set it to drop, "
                   "with rules that accept your SSH port (and 80/443 for a website)")

    # The disks: room for the playbook's volumes.
    disks = api.call("GET", f"/linode/instances/{lid}/disks")["data"]
    plan_mb = linode["specs"]["disk"]
    used_mb = sum(d["size"] for d in disks)
    free_gb = (plan_mb - used_mb) / 1024
    data_disks = [d for d in disks if d["filesystem"] == "raw"]
    if data_disks:
        names = ", ".join(f"'{d['label']}' ({d['size'] / 1024:.0f} GB)" for d in data_disks)
        result("OK", f"A raw disk for the playbook's volumes: {names}. Attach it to the configuration (e.g. as sdc) "
               "and set storage_disk to it (/dev/sdc)")
    else:
        hint = (f"{free_gb:.0f} GB of the plan's disk is unallocated: create a raw disk from it, attach it as sdc, and "
                "set storage_disk: /dev/sdc" if free_gb >= 19 else
                "with the Linode powered off, shrink its system disk to about 20 GB (Storage, Resize), create a raw disk "
                "from the rest, attach it as sdc, and set storage_disk: /dev/sdc")
        result("INFO", "No disk for the playbook's volumes: Linode's system disk has no partition table, so the "
               "containers and the audit log stay on the root file system (storage_layout volumes then says so on "
               f"every run). To separate them, {hint}")

    backups = linode.get("backups", {}).get("enabled")
    result("INFO", "Linode Backups are on" if backups else
           "Linode Backups are off: the playbook's backup role, or Linode Backups, keeps a copy elsewhere")


def check_hetzner(args, token):
    api = Api("https://api.hetzner.cloud/v1", token)
    found = api.call("GET", "/servers?" + urllib.parse.urlencode({"name": args.name}))["servers"]
    if len(found) != 1:
        raise SystemExit(f"Hetzner has {len(found)} servers named '{args.name}' in this project")
    server = found[0]
    sid = server["id"]
    image = (server.get("image") or {}).get("name") or (server.get("image") or {}).get("description")
    print(f"Hetzner server {sid} '{args.name}', {server['server_type']['name']} in "
          f"{server['datacenter']['name']}, image {image}")

    result("INFO", "Hetzner's API cannot show your account's login: make sure it has two-factor authentication "
           "(Hetzner Accounts, Security). Whoever has the login can open every server's console and rescue system")

    protection = server.get("protection", {})
    fixable(protection.get("delete") and protection.get("rebuild"),
            "Protected from deletion and rebuilding",
            "a mistaken click or a stolen API token could delete the server or reinstall it from another image",
            lambda: api.call("POST", f"/servers/{sid}/actions/change_protection", {"delete": True, "rebuild": True}),
            args)

    fixable(not server.get("rescue_enabled"),
            "Rescue system off",
            "the next reboot starts Hetzner's rescue system, which can read and change the disk",
            lambda: api.call("POST", f"/servers/{sid}/actions/disable_rescue"),
            args)

    applied = [f for f in server.get("public_net", {}).get("firewalls", []) if f.get("status") == "applied"]
    if not applied:
        result("MANUAL", "Hetzner Firewall - none is applied. The host's own firewall (UFW) filters already; a Hetzner "
               "Firewall adds a filter Hetzner runs, which nothing on a compromised host can turn off. Create one "
               "that accepts your SSH port (and 80/443 for a website) and apply it to the server")
    for entry in applied:
        firewall = api.call("GET", f"/firewalls/{entry['id']}")["firewall"]
        rules = [r for r in firewall.get("rules", []) if r.get("direction") == "in"]
        allowed = inbound_summary(rules, "port")
        result("OK", f"Hetzner Firewall '{firewall['name']}' drops inbound except: {'; '.join(allowed) or 'nothing'}")

    volumes = server.get("volumes") or []
    if volumes:
        for vid in volumes:
            volume = api.call("GET", f"/volumes/{vid}")["volume"]
            result("OK", f"Volume '{volume['name']}' ({volume['size']} GB) for the playbook's volumes: set "
                   f"storage_disk: {volume.get('linux_device') or f'/dev/disk/by-id/scsi-0HC_Volume_{vid}'} "
                   "(left unformatted: no automount)")
    else:
        result("INFO", "No volume for the playbook's volumes: Hetzner's images give the root file system the whole "
               "disk, so the containers and the audit log stay on it (storage_layout volumes then says so on every "
               "run). To separate them, create a Volume of 20 GB or more without formatting or automount, attach it, "
               "and set storage_disk to its /dev/disk/by-id/scsi-0HC_Volume_<id> path")

    result("INFO", "Backups are on" if server.get("backup_window") else
           "Backups are off: the playbook's backup role, or Hetzner's Backups, keeps a copy elsewhere")


def main():
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("platform", choices=["linode", "hetzner"])
    parser.add_argument("name", help="the server's label (Linode) or name (Hetzner): the host's name in hosts.yml")
    parser.add_argument("--fix", action="store_true", help="change what can be changed safely (a token with write access)")
    parser.add_argument("--token-file", help="read the API token from this file (default: LINODE_TOKEN or HCLOUD_TOKEN)")
    args = parser.parse_args()

    env = {"linode": "LINODE_TOKEN", "hetzner": "HCLOUD_TOKEN"}[args.platform]
    if args.token_file:
        with open(os.path.expanduser(args.token_file), encoding="utf-8") as handle:
            token = handle.read().strip()
    else:
        token = os.environ.get(env, "").strip()
    if not token:
        raise SystemExit(f"No API token: set {env}, or give --token-file")

    (check_linode if args.platform == "linode" else check_hetzner)(args, token)
    print()
    counts = {s: RESULTS.count(s) for s in dict.fromkeys(RESULTS)}
    print(", ".join(f"{n} {s}" for s, n in counts.items()))
    return 1 if "NEEDS FIX" in RESULTS else 0


if __name__ == "__main__":
    sys.exit(main())
