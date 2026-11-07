#!/usr/bin/python3 -I
# /usr/local/sbin/waf-unban
# Managed by Ansible (projects role) — do not edit manually.
#
# §doc projects.waf-unban — Lifting a WAF ban
# BunkerWeb bans an address that behaves like a scanner (bad behavior:
# many error answers in a minute), or that a ModSecurity or rate-limit rule
# keeps hitting, for a while: every request from it then gets 403, the
# site's own pages included. When the address is a person's (an admin
# whose page builder tripped a limit, an office behind one address), this
# lifts the ban, as BunkerWeb's own `bwcli unban` does, in the WAF's
# scheduler container (projectctl exec, as the WAF's own account).
#
#   waf-unban <project> <address>   lift the ban on that project's site:
#                                    for its project-admins (scoped sudo
#                                    rule, users role) and superusers
#   waf-unban --all <address>        lift it on every site and globally:
#                                    superusers only
#
# Find the address and why it was banned first (waf-log <project>
# --request <id>, the ID on the 403 page), or the ban comes straight back.
# The address is checked as an IP address, the project against the host's
# projects: nothing from the command line reaches a shell.

import ipaddress
import json
import subprocess
import sys

CONFIG = "/etc/projects/projects.json"
WAF_PROJECT = "bunkerweb"
PROJECTCTL = "/usr/local/sbin/projectctl"
USAGE = "usage: waf-unban <project> <address> | waf-unban --all <address>"


def fail(msg):
    print(msg, file=sys.stderr)
    sys.exit(2)


def unban(address, service=None):
    """bwcli unban, for one site (its first host name, BunkerWeb's name for
    it) or globally."""
    cmd = [PROJECTCTL, "exec", WAF_PROJECT, "bw-scheduler", "bwcli", "unban", address]
    if service:
        cmd += ["-service", service]
    res = subprocess.run(cmd, capture_output=True, text=True, errors="replace", check=False)
    if res.returncode != 0:
        fail("the WAF did not lift the ban (%s):\n%s" % (
            "site " + service if service else "globally", (res.stderr or res.stdout).strip()[-600:]))


def main(argv):
    if len(argv) != 3:
        fail(USAGE)
    which, address = argv[1], argv[2]
    try:
        address = str(ipaddress.ip_address(address))
    except ValueError:
        fail("not an IP address: %s (the address the 403 page or waf-log shows)" % address)
    try:
        with open(CONFIG, encoding="utf-8") as f:
            projects = json.load(f)["projects"]
    except (OSError, ValueError):
        fail("no projects on this host")
    if WAF_PROJECT not in projects:
        fail("this host runs no WAF (no projects entry has a waf: section)")
    sites = {name: (p.get("waf_server_names") or [None])[0]
             for name, p in projects.items() if p.get("waf_server_names")}
    if which == "--all":
        unban(address)
        for service in sites.values():
            unban(address, service)
        print("Ban on %s lifted on every site: %s" % (address, ", ".join(sorted(sites.values()))))
    elif which in sites:
        unban(address, sites[which])
        print("Ban on %s lifted for %s (%s)." % (address, which, sites[which]))
    elif which in projects:
        fail("project %s has no WAF site (no waf: section)" % which)
    else:
        fail("unknown project: %s" % which)


if __name__ == "__main__":
    main(sys.argv)
