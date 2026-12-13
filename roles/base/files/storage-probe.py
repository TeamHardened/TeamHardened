#!/usr/bin/env python3
# Managed by Ansible (base role): run by tasks/storage.yml, never installed.
#
# Reads the host's disks and LVM, and plans the storage volumes
# (storage_layout: volumes). It changes nothing: it prints one JSON object
# that the tasks act on, so every decision is made here, in one place, and
# can be tested without a disk.
#
#   storage-probe.py --audit-size 5G --containers-size auto \
#       --containers-path /var/lib/project-accounts --reserve-percent 20 \
#       --containers-min-gb 10 [--disk /dev/sdb]
#
# Where the space comes from, in this order (docs/design/storage-plan.md):
#   --disk          a whole disk named in storage_disk, used only while it
#                   is empty or already the volume group "storage";
#   the root's VG   free extents in the LVM volume group that holds /;
#   end of disk     space after the last partition of the root disk, at
#                   least 1 GiB, which the tasks turn into a partition and
#                   add to the root's volume group (or "storage" when / is
#                   not on LVM).
# Never: a disk not named, space that would put data outside an encrypted
# root, or shrinking anything.

import argparse
import json
import os
import re
import subprocess
import sys

VG_OWN = "storage"  # the volume group the playbook creates itself
MIN_PARTITION_MIB = 1024  # less space than this at the end of a disk is left alone
VOLUMES = ("audit", "containers")
AUDIT_PATH = "/var/log/audit"


def run(*cmd):
    """Run a command, return its output, or None if it failed."""
    try:
        res = subprocess.run(cmd, capture_output=True, text=True, check=False)
    except FileNotFoundError:
        return None
    return res.stdout if res.returncode == 0 else None


def size_mib(text):
    """'5G' -> 5120. Sizes are binary: M MiB, G GiB, T TiB."""
    m = re.fullmatch(r"(\d+)([MGT])", text.strip())
    if not m:
        raise ValueError("size %r is not a number followed by M, G or T" % text)
    return int(m.group(1)) * {"M": 1, "G": 1024, "T": 1024 * 1024}[m.group(2)]


def lvm_numbers(cmd):
    """Rows of an lvs/vgs/pvs call with --noheadings --units m --nosuffix."""
    out = run(*cmd)
    return [line.split() for line in (out or "").splitlines() if line.strip()]


def root_chain(root):
    """The devices under /, from / down to its disk(s): [(path, type), ...]."""
    src = (run("findmnt", "--noheadings", "--output", "SOURCE", "--mountpoint", root) or "").strip()
    src = src.split("[", 1)[0]  # btrfs: /dev/sda2[/@/.snapshots/1/snapshot]
    if not src.startswith("/dev/"):
        return src, []
    out = run("lsblk", "--json", "--inverse", "--output", "PATH,TYPE", src)
    if not out:
        return src, []
    chain = []

    def walk(nodes):
        for n in nodes:
            chain.append((n["path"], n["type"]))
            walk(n.get("children", []))

    walk(json.loads(out)["blockdevices"])
    return src, chain


def free_at_end_mib(disk):
    """Unpartitioned MiB after the last partition of a disk, and the label."""
    out = run("sfdisk", "--json", disk)
    size = run("lsblk", "--nodeps", "--noheadings", "--bytes", "--output", "SIZE", disk)
    if not out or not size:
        return 0, None, "no partition table sfdisk can read"
    table = json.loads(out)["partitiontable"]
    label, sector = table["label"], table.get("sectorsize", 512)
    parts = table.get("partitions", [])
    total = int(size) // sector
    if label == "dos":
        # An MBR table holds four partitions; an extended one holds the rest,
        # and the tasks add only a primary partition.
        if any(p["type"].lower() in ("5", "f", "85") for p in parts) or len(parts) >= 4:
            return 0, label, "an MBR disk with no free primary partition"
        last_usable = total - 1
    else:
        last_usable = total - 34  # GPT keeps a backup of its table at the end
    last_used = max((p["start"] + p["size"] - 1 for p in parts), default=2047)
    free = (last_usable - last_used) * sector // (1024 * 1024) - 1  # 1 MiB alignment
    return max(free, 0), label, ""


def disk_state(disk):
    """'missing', 'empty', 'ours' (a PV of VG_OWN) or 'in use'."""
    out = run("lsblk", "--json", "--output", "PATH,TYPE,FSTYPE,MOUNTPOINTS", disk)
    if not out:
        return "missing"
    dev = json.loads(out)["blockdevices"][0]
    # Asked of LVM and blkid's probe itself, not lsblk's FSTYPE, which comes
    # from udev's records and can lag behind the disk.
    pv = lvm_numbers(("pvs", "--noheadings", "--options", "vg_name", disk))
    if pv:
        return "ours" if pv[0] and pv[0][0] == VG_OWN else "in use"
    signatures = (run("wipefs", "--no-act", "--noheadings", disk) or "").strip()
    mounts = [m for m in (dev.get("mountpoints") or []) if m]
    if dev.get("children") or dev.get("fstype") or mounts or signatures:
        return "in use"
    return "empty"


def has_files(path):
    """True if path is a folder of / (not a mount) that holds anything."""
    if not os.path.isdir(path) or os.path.ismount(path):
        return False
    with os.scandir(path) as entries:
        return any(True for _ in entries)


def plan(facts, args):
    """Decide each volume's size: a pure function of what was read."""
    out = {"vg": facts["vg"], "warnings": [], "errors": [], "volumes": {}}
    if not facts["vg"]:
        out["warnings"].append(facts["reason"])
        return out
    extent = facts["extent_mib"] or 4
    cur = facts["lvs"]
    usable = facts["vg_free_mib"] + sum(cur.values())
    reserve = usable * args.reserve_percent // 100
    free = facts["vg_free_mib"]

    # The audit volume may use the reserve: it is the one that must not run out.
    audit_target = size_mib(args.audit_size)
    if cur["audit"] and audit_target < cur["audit"] - extent:
        out["errors"].append(
            "storage_audit_size is %s, but the audit volume already holds %d MiB: "
            "a volume never shrinks. Set it to %dM or more." % (args.audit_size, cur["audit"], cur["audit"]))
    audit_grow = max(audit_target - cur["audit"], 0) if audit_target > cur["audit"] + extent else 0
    if not cur["audit"] and audit_target > free:
        out["warnings"].append(
            "only %d MiB are free in volume group %s, less than the audit volume's %s: "
            "/var/log/audit stays on /." % (free, facts["vg"], args.audit_size))
        return out
    if audit_grow > free:
        out["errors"].append(
            "storage_audit_size %s needs %d MiB more, but volume group %s has %d MiB free."
            % (args.audit_size, audit_grow, facts["vg"], free))
        audit_grow = 0
    out["volumes"]["audit"] = {"path": AUDIT_PATH, "size_mib": cur["audit"] + audit_grow,
                               "action": "create" if not cur["audit"] else ("grow" if audit_grow else "keep"),
                               "options": "defaults,nodev,nosuid,noexec"}
    free -= audit_grow

    if not args.containers_path:
        return out
    audit_size = max(audit_target, cur["audit"])
    if args.containers_size == "auto":
        target = usable - reserve - audit_size
    else:
        target = size_mib(args.containers_size)
        if cur["containers"] and target < cur["containers"] - extent:
            out["errors"].append(
                "storage_containers_size is %s, but the container volume already holds %d MiB: "
                "a volume never shrinks. Set it to %dM, or auto." % (args.containers_size, cur["containers"], cur["containers"]))
            target = cur["containers"]
    if not cur["containers"]:
        if has_files(args.containers_path):
            out["warnings"].append(
                "%s already holds data on /, so it stays there. To move it to its own volume: stop the "
                "projects (sudo systemctl stop 'project-*.service'), move the folder aside, run the playbook, copy "
                "the data back with cp -a, and start them." % args.containers_path)
            return out
        if args.containers_size != "auto" and target > free:
            out["errors"].append(
                "storage_containers_size %s is more than the %d MiB free in volume group %s."
                % (args.containers_size, free, facts["vg"]))
            return out
        if target < args.containers_min_gb * 1024 or target > free:
            out["warnings"].append(
                "%d MiB are left for container storage in volume group %s, less than "
                "storage_containers_min_gb (%d GiB) or than what is free: %s stays on /."
                % (max(min(target, free), 0), facts["vg"], args.containers_min_gb, args.containers_path))
            return out
        out["volumes"]["containers"] = {"path": args.containers_path, "size_mib": target,
                                        "action": "create", "options": "defaults,nodev"}
        return out
    grow = target - cur["containers"] if target > cur["containers"] + extent else 0
    if grow > free:
        if args.containers_size != "auto":
            out["errors"].append(
                "storage_containers_size %s needs %d MiB more, but volume group %s has %d MiB free."
                % (args.containers_size, grow, facts["vg"], free))
        grow = 0
    out["volumes"]["containers"] = {"path": args.containers_path, "size_mib": cur["containers"] + grow,
                                    "action": "grow" if grow else "keep", "options": "defaults,nodev"}
    return out


def read_facts(args):
    """What the disks and LVM hold now."""
    facts = {"vg": None, "reason": "", "pvs": [], "new_partition_disk": None,
             "vg_free_mib": 0, "extent_mib": 0, "lvs": {v: 0 for v in VOLUMES}}
    root_src, chain = root_chain(args.root)
    facts["root_source"] = root_src
    types = [t for _, t in chain]
    disks = [p for p, t in chain if t in ("disk", "loop")]  # loop: a disk image (tests)
    root_vg = None
    if "lvm" in types:
        row = lvm_numbers(("lvs", "--noheadings", "--options", "vg_name", root_src))
        root_vg = row[0][0] if row and row[0] else None

    if args.disk:
        state = disk_state(args.disk)
        facts["disk_state"] = state
        if state in ("missing", "in use"):
            facts["reason"] = ("storage_disk %s is %s: it is used only while it is empty "
                               "(no partition table, file system or other signature)." % (args.disk, state))
            return facts
        facts["vg"] = VG_OWN
        facts["pvs"] = [args.disk]
    else:
        vg_own_exists = bool(lvm_numbers(("vgs", "--noheadings", "--options", "vg_name", VG_OWN)))
        facts["vg"] = root_vg or (VG_OWN if vg_own_exists else None)
        if len(disks) == 1:
            free, label, why = free_at_end_mib(disks[0])
            if "crypt" in types:
                why = "/ is encrypted, and a partition added beside it would not be"
            elif free >= MIN_PARTITION_MIB:
                facts["new_partition_disk"] = disks[0]
                facts["new_partition_label"] = label
                facts["vg"] = facts["vg"] or VG_OWN
            facts["free_at_end_mib"] = free if not why else 0
            facts["free_at_end_note"] = why
        if not facts["vg"]:
            facts["reason"] = (
                "no free space for separate volumes: / is not on LVM, the root disk has no "
                "unpartitioned space at its end (%s), and storage_disk names no disk."
                % (facts.get("free_at_end_note") or "%d MiB" % facts.get("free_at_end_mib", 0)))
            return facts

    vg = facts["vg"]
    row = lvm_numbers(("vgs", "--noheadings", "--units", "m", "--nosuffix",
                       "--options", "vg_free,vg_extent_size", vg))
    if row and len(row[0]) == 2:
        facts["vg_free_mib"] = int(float(row[0][0]))
        facts["extent_mib"] = int(float(row[0][1]))
        facts["pvs"] = sorted(set(facts["pvs"]) | {r[0] for r in lvm_numbers(
            ("pvs", "--noheadings", "--options", "pv_name", "--select", "vg_name=" + vg)) if r})
        for name, size in (r for r in lvm_numbers(("lvs", "--noheadings", "--units", "m", "--nosuffix",
                                                   "--options", "lv_name,lv_size", vg)) if len(r) == 2):
            if name in VOLUMES:
                facts["lvs"][name] = int(float(size))
    elif args.disk:
        # An empty disk: the whole of it, less LVM's metadata, will be free.
        size = run("lsblk", "--nodeps", "--noheadings", "--bytes", "--output", "SIZE", args.disk)
        facts["vg_free_mib"] = int(size or 0) // (1024 * 1024) - 4
    return facts


def main():
    p = argparse.ArgumentParser()
    p.add_argument("--disk", default="")
    p.add_argument("--audit-size", required=True)
    p.add_argument("--containers-size", required=True)
    p.add_argument("--containers-path", default="")
    p.add_argument("--reserve-percent", type=int, required=True)
    p.add_argument("--containers-min-gb", type=int, required=True)
    p.add_argument("--root", default="/", help="the root file system's mount point (tests use another)")
    p.add_argument("--facts", help="read the facts from this JSON file instead (tests)")
    args = p.parse_args()
    if args.facts:
        with open(args.facts) as f:
            facts = json.load(f)
    else:
        facts = read_facts(args)
    try:
        result = plan(facts, args)
    except ValueError as e:
        result = {"vg": None, "warnings": [], "errors": [str(e)], "volumes": {}}
    result["facts"] = facts
    json.dump(result, sys.stdout, indent=2)
    print()


if __name__ == "__main__":
    main()
