# Plan: host devices for projects

**Status:** built (2026-12-24). The projects role gives a project the host devices its entry lists (`projects[].devices`), so a Reticulum node can reach a LoRa radio (an RNode) on USB. Tested by `molecule/projects_podman` and `molecule/projects_docker` (`devices.yml`, with the device made by hand, since udev doesn't run in their containers), and on lab VMs with udev and a real USB serial device (F6, section 3), and the role itself on Ubuntu (section 3a). How it works for users: [Host devices](../../roles/projects/README.md#host-devices).

## 1. Why

A rootless container can open only what its account can. A serial port belongs to root and the `dialout` group, mode 0660, so no project can use one. Adding the project's account to `dialout` doesn't help: a rootless container keeps its account's own UID, but not its supplementary groups. And `dialout` would give the account every serial port on the host.

Two more things were missing:

- **Nothing stopped a project from taking a device.** A Compose `devices:` entry, a bind mount from `/dev`, or `privileged: true` passes any device the account can open. Several are open to every account (`/dev/kvm`, `/dev/fuse`, `/dev/net/tun`), and the kernel driver behind each is attack surface.
- **USB devices come and go.** A container keeps the device node it was created with.

## 2. Design

- **One device, one owner.** A udev rule matches the device by its properties (`ENV{ID_SERIAL}==...`, exactly, with no wildcards). It sets the owner to the project's account (or to the host ID that a container user N maps to: the account's first subordinate ID + N − 1), mode 0600, and a link `/dev/projects/<project>/<name>`. It also sets `ID_MM_DEVICE_IGNORE` and tags the device for systemd. On SELinux hosts it labels the node `container_file_t`.
- **Mounted, not passed.** projectctl's override bind-mounts the node the link points to at the entry's path. It replaces the Compose file's own `devices:` (`!reset []`), so a file can ask for the device the way it would anywhere else.
- **Followed.** A unit per device (`project-device@<project>:<name>.service`) is started by udev when the device appears (`SYSTEMD_WANTS`) and stopped by systemd when it goes (`BindsTo=` its device unit).
  - **Started:** if the project runs, projectctl writes the override again. A label holds the node's identity (major:minor and inode), so a changed node changes the service's configuration, and the services whose devices changed are recreated.
  - **Stopped:** if the link is gone (the device was unplugged, not the unit stopped), projectctl raises an alert. It does too if the link points to a node other than the one the service was given: the device came back before systemd stopped its unit, which a quick replug does (found on Ubuntu, section 3a).
  - **Unplugged while starting:** the unit's start recreates the service, which takes seconds, and systemd skips `ExecStop` for a unit that did not finish starting. So projectctl's `device-detached` is `ExecStopPost`, and `device-attached` finishes what it began when asked to stop (`KillMode=mixed`: the Compose commands it runs are not signalled), so the service is not left stopped. A failed start (it alerted already) is not followed further.
  - **Checked again:** systemd drops udev's request to start the unit while its stop is still queued, so a device back that soon would not be followed until the next run of the playbook. When the unit stops, projectctl sets a timer for 5 seconds later (`device-recheck`), which starts the unit if systemd sees the device and the unit is not running.
  - The services keep running meanwhile. A device absent at the start is left out and given to the service when it appears.
- **Applied by the playbook.** `projectctl devices-apply` reloads udev's rules and triggers `add` for the devices the rules name and for those the projects held before. It gives a node no rule claims any more back to root, refuses a node linked from two entries, then gives each running project its devices. What the override last gave each project is kept in `/run/projects-devices` until the next boot.
- **Refused.**
  - In the settings: values that aren't strings (an unquoted `0525` is a YAML number), wildcards, a path outside `/dev`, two entries with the same match.
  - In the Compose files (the playbook and projectctl alike): a `devices:` entry at a path the entry doesn't list, a bind mount from `/dev` other than five harmless nodes, and `privileged: true`.

## 3. F6 results (2026-12-23)

**Hosts:**

- **Rocky 10.3** (lab VM): kernel 6.12.0-264, Podman 6.1.4, crun 1.30.1, container-selinux 2.250.0, with a serial port (`/dev/ttyS1`, `tty_device_t`) standing in for the USB device. No USB gadget modules: `dummy_hcd` and `g_serial` are missing, and usbip comes only from kernel-modules-extra.
- **Debian 13** (lab VM): kernel 6.12.122, Podman 5.4.2, docker.io 26.1.5 with RootlessKit. `dummy_hcd` and `g_serial` make a real USB CDC-ACM device (`/dev/ttyACM0`, with `ID_SERIAL`, `ID_PATH` and a by-id link), and its other end (`/dev/ttyGS0`) shows what the container wrote.

**Rocky, SELinux and ownership** (rootless Podman, `podman run --device`):

| Node owner | Node label | Container user | Result |
|---|---|---|---|
| the account | `tty_device_t` (unchanged) | root | refused by SELinux |
| the account | `container_file_t` | root | opened |
| the account | `container_file_t` | 1000 | refused (permissions) |
| first subordinate ID + 999 | `container_file_t` | 1000 | opened |
| first subordinate ID + 999 | `container_file_t` | root | refused |

- **The label is the narrowest setting that works.** `container_use_devices` is off, and turning it on would let every container open every device its account can. The policy already allows `svirt_sandbox_domain` to read and write `container_file_t` character devices, so a per-node `SECLABEL{selinux}` is enough.
- **When udev applies the label:** udev applies `SECLABEL` only together with an owner or mode change, or on an `add` event.
- **Removing a rule:** then triggering `add` restores the mode (0660, `dialout`) and the label (`tty_device_t`), but not the owner, which needs a `chown root`.

**Debian, the real USB device:**

- **Rootless Podman:** with the rule's owner and mode, the container's root wrote to the device and the text arrived on `ttyGS0`, AppArmor permitting it. User 1000 was refused.
- **Unplugging and replugging:**
  - After unplugging, the running container fails on the device. After plugging it back in, it still fails: it holds the old, deleted node.
  - `podman restart` fails ("conmon exited prematurely"). `podman stop` reports an error but the container does stop.
  - Removing the container and creating a new one works. So the service must be recreated, stopped and removed first.
- **Rootless Docker:** `--device /dev/projects/x:/dev/ttyX` fails: runc reads the device from the container's path on the host. The same path on both sides works. A bind mount (`-v /dev/projects/x:/dev/ttyX`) works on Docker and on Podman (devtmpfs has no `nodev`), so the override mounts.

**Compose** (docker-compose 2.26.1 on Debian, 5.8.1): `config --format json` gives `devices` as `{source, target, permissions}`. An override's entries merge with the file's by target path, and `!reset []` removes them.

## 3a. The playbook on Ubuntu 26.04 (2026-12-24)

The projects role on a lab VM made from the Ubuntu golden image (kernel 7.0.0-48, Podman 5.7.0, docker-compose 2.40.3), with a project whose Compose file asks for `/dev/ttyUSB0` and whose entry gives it a device. Ubuntu's kernel has no `dummy_hcd`, and the gadget over USB/IP on loopback (`usbip-vudc`, `vhci-hcd`) attached but never enumerated, so the VM's second serial port stood in (`match: {DEVPATH: ...}`). Unbinding and binding the `serial8250` platform device removed its ports and made them again under new nodes, which stood in for unplugging and replugging.

- **The rule:** the node became the account's (mode 0600), with the link and the unit. Another account was refused. The container's root opened the node at `/dev/ttyRADIO`, the Compose file's own entry was gone (`!reset`), and AppArmor denied nothing.
- **Replugging** found three gaps, each fixed and tested again:
  - **Back before the unit stopped:** `device-detached` saw the link and took it for a plain stop, with no alert. It now compares the link's node with the one the service was given.
  - **Back while the unit was stopping:** systemd dropped udev's start ("Transaction ... is destructive", "Failed to enqueue SYSTEMD_WANTS job"), and the device was not followed again. `device-recheck` now starts the unit 5 seconds later.
  - **Gone while the unit was starting:** systemd stopped `device-attached` mid-recreate, skipped `ExecStop`, and left the service stopped, with no alert. It is now `ExecStopPost`, and `device-attached` finishes first (`KillMode=mixed`).
  - After the fixes, four cycles each ended with the unit active, the service on the new node and the container opening it, including an unplug 3 seconds into a recreate.
- **Removal:** with the device dropped from the Compose file and the entry, the run removed the rule, the unit and the link, the node went back to `root:dialout` 0660, and no alert was raised. Removing the project left nothing behind.

## 4. Not covered yet

- **openSUSE Leap 16.1 is untested with a device.** It uses the same container-selinux policy as Rocky. On Ubuntu a serial port stood in for USB (section 3a).
- **`user:` assumes the default user namespace.** A service with `userns_mode: keep-id` maps its IDs differently.
- **The match is not authentication.** Anything that claims the same serial number gets the same access. USBGuard (the base role's `usbguard_enabled`) limits which devices the kernel accepts at all, and blocks a project's device plugged in after it was switched on until an admin allows it.
