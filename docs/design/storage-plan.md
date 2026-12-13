# Storage: separate volumes for what can fill the disk

**Status:** proposed (2026-12-13); step 1 built (the `/var/tmp` bind mount, as `base_var_tmp_options`). Decided so far: three layouts are offered as one setting, separate volumes are the default, and `/var/log/audit` gets a volume of its own in that default. `nosuid` on container storage is the admins' choice, off by default. The [open questions](#open-questions) need answers before building.

## The problem

Older hardening guides (CIS 1.1, and the Security Stack Exchange advice of the early 2010s) give `/tmp`, `/var`, `/var/tmp`, `/var/log`, `/var/log/audit` and `/home` each their own partition, mounted `nodev`, `nosuid` and where possible `noexec`. They had three reasons:

| Reason | Still needs a partition? |
|---|---|
| **Hard links.** A user hard-links a setuid program into `/tmp` or `/home` and keeps the old copy after it gets a security fix. | No. The kernel's `fs.protected_hardlinks`, `protected_symlinks`, `protected_fifos` and `protected_regular` stop this, and the base role sets them ([sysctl-hardening.conf.j2](../../roles/base/templates/sysctl-hardening.conf.j2#L280)). |
| **Mount options** on folders every account can write to. | No. `nodev`, `nosuid` and `noexec` belong to a mount, not to a disk: a tmpfs or a folder bind-mounted onto itself carries them as well as a partition does. The base role already mounts `/tmp` and `/dev/shm` this way ([mounts.yml](../../roles/base/tasks/mounts.yml)). |
| **A full disk.** Logs, an audit flood or a project's data fill `/`, and the host stops working or stops auditing. | **Yes.** Only a separate file system (or a quota) keeps one area from taking the space another needs. An attacker who can fill the disk can stop auditd from recording what they do next. |

Today every host has one root file system that holds all of it:

- **ISO installs** (Hyper-V, Proxmox, vSphere, VirtualBox): LVM on Rocky, Debian and Ubuntu, with the whole volume group given to root ([rocky10-ks.cfg](../../packer/http/rocky10-ks.cfg#L93), the Debian preseed's `atomic` recipe, Ubuntu's `lvm` layout). openSUSE gets a btrfs root with snapshots, and swap.
- **Hetzner and Linode:** the provider's image, one ext4 root that grows to fill the disk at first boot.
- **Container storage:** project accounts' homes are under `/var/lib/project-accounts`, so a project's images and volumes grow on `/`. So does `/var/lib/docker` on root-daemon hosts.
- **Defences that exist:** auditd keeps its history within `auditd_disk_share_percent` of its file system ([auditd defaults](../../roles/auditd/defaults/main.yml#L50)), and `disk-space-alert` warns at 90% for the paths in `alert_disk_paths`. Both warn or limit; neither stops a project from filling the disk auditd writes to.

## The design

### One setting, three layouts

`storage_layout` in the common role's defaults (`roles/common/defaults/main/storage.yml`), read by the installers' build, the launch role and the base role:

| `storage_layout` | What it does | Security | Maintenance |
|---|---|---|---|
| `single` | One root file system. `/var/tmp` bind-mounted onto itself with `nodev,nosuid,noexec`, like `/tmp` and `/dev/shm`. | Mount options everywhere they matter; no protection from a full disk beyond the alerts. | Nothing to size or grow. Works on any host. |
| `volumes` (default) | `single`, plus an LVM volume for container storage and one for `/var/log/audit`, from free space the host was built with. | A project cannot fill the disk auditd, syslog-ng and Postfix write to; auditing cannot be stopped by filling the disk from a container. | Two volume sizes to choose; volumes grow by a setting and a run. |
| `cis` | The CIS layout: `/var`, `/var/tmp`, `/var/log`, `/var/log/audit` and `/home` each a volume, with CIS's mount options. ISO installs only. | Every CIS 1.1 partition check met. Each area fills on its own. | Seven sizes to guess per deployment, each grown by hand when it runs short, and four installer recipes to keep. |

A host that cannot have the layout asked for (no free space, a provider image nobody prepared) gets the nearest one it can and a warning on every run that names the reason and the fix. It never stops the run: the mount options are still applied, and `single` is no less safe than today.

### Mount options

| Path | Options | Not |
|---|---|---|
| `/tmp` | tmpfs, `nodev,nosuid` (as built) | `noexec`: installers run scripts from it, and a file there runs through an interpreter anyway |
| `/dev/shm` | `nodev,nosuid,noexec` (as built) | |
| `/var/tmp` | `nodev,nosuid,noexec` (built) | to test: a builder's `RUN` step that runs a script from its build context, which Podman 6 lays over `/var/tmp` |
| `/var/log`, `/var/log/audit` | `nodev,nosuid,noexec` | |
| `/home` | `nodev,nosuid` | `noexec`: admins run their own scripts |
| `/var` | `nodev,nosuid` | `noexec`: `/var/lib` holds programs that run (container layers, package scripts) |
| container storage | `nodev`; `nosuid` only if the admins choose it | `noexec`: every container's programs run from there. `nosuid` by default: see [Container storage and nosuid](#container-storage-and-nosuid) |
| `/boot` | unchanged | only root writes there, and root can remount it (as [docs/compliance.md](../compliance.md) says) |

In `single` and `volumes`, a path that is not its own file system (`/var/log`, `/home`) gets its options from a bind mount onto itself in `/etc/fstab`. In `cis`, it is a volume with the same options.

### Where the free space comes from

The playbook never shrinks a file system. XFS (Rocky's root) cannot shrink at all, and ext4 shrinks only while unmounted, which for root means a rescue boot with nobody at the console. The space is set aside when the host is built, and the base role uses one of three sources, in this order:

1. **Free extents in the root's LVM volume group.** The ISO installers leave them.
2. **Unpartitioned space after the last partition on the root disk.** A clone grown larger than its template (Proxmox, vSphere), or an openSUSE install whose Agama layout stops short of the disk's end. The role adds a partition there and makes it an LVM physical volume (`community.general.parted`, `community.general.lvg`).
3. **A whole disk named in `storage_disk`.** Never one it finds by itself: an empty-looking disk can be another system's. The launch role writes this setting into `host_vars/<host>/launched.yml` when it creates the disk, so a launched host still needs no manual step.

How each platform gets there:

| Platform | How the space is set aside | Work |
|---|---|---|
| Rocky (kickstart) | `part /boot`, `part pv.01 --grow`, `volgroup`, `logvol /` and `logvol swap` with fixed sizes, the rest of the group left free | replace `autopart` |
| Debian (preseed) | `partman-auto-lvm/guided_size` set to the root size, which leaves the rest of the volume group free | one line, to verify |
| Ubuntu (autoinstall) | an explicit `storage: config:` with the root volume's size, in place of `layout: lvm` (whose default sizing policy is to verify) | a storage section |
| openSUSE (Agama) | a `storage` section: btrfs root of a fixed size with its snapshots, swap, the rest of the disk unpartitioned (source 2) | a storage section |
| Proxmox, vSphere | the template's own free space, plus whatever the clone adds (source 2). The launch role may grow the clone's disk to `launch_disk_gb`. | a launch setting |
| Linode | A Linode can hold several local disks within its plan's storage. The launch role creates the instance without its default disk, then a root disk from the image (`storage_root_gb`) and a second disk with the rest, and records it as `storage_disk`. No extra cost. | launch role |
| Hetzner | The local disk is one partition that cloud-init grows at first boot. Either the Packer build shrinks the snapshot's root and turns off cloud-init's `growpart` (open question 1), or the launch role attaches a Hetzner Volume (network storage, billed separately, slower) and records it as `storage_disk`. Until one of them is built, Hetzner hosts warn and run `single`. | to prototype |

`storage_root_gb` (default 20) sizes the root file system wherever the playbook decides it: the installers, the Linode root disk, the Hetzner shrink. 20 GB holds the operating system, the packages, AIDE's and the scanners' databases, the journal and `/var/log`.

### The volumes

The base role creates the volumes, so they exist before the auditd and projects roles put anything there. In `volumes`:

| Volume | Mounted at | Size (default) | Why this size |
|---|---|---|---|
| `audit` | `/var/log/audit` | 5 GiB | auditd's default history is 3.7 GiB (75 files of 50 MiB); the rest leaves room above `space_left` and `admin_space_left` |
| `containers` | Compose hosts: `/var/lib/project-accounts`; `docker_root` and the monitoring server: `/var/lib/docker`; Kubernetes nodes: `/var/lib/containerd` | 80% of what is free after `audit` | the rest is the reserve (below) |

Sizes are settings, in `storage_volumes`, in LVM's own units (`5G`, `80%FREE`). The volumes are ext4 on every distribution: ext4 can still shrink unmounted if a size was badly chosen, XFS never.

**The reserve.** `storage_reserve_percent` (default 20) of the volume group stays unallocated. It is what a volume grows into without new hardware, and what the audit volume can always take, whatever the others have used.

**Too little space.** If the free space is smaller than the audit volume plus `storage_containers_min_gb` (default 10), the container storage stays on root and only the audit volume is made. If it is smaller than the audit volume alone, the host runs `single`. Each case warns on every run.

**When the audit history has its own volume,** `auditd_disk_share_percent` no longer needs to leave room for everything else on the disk. Its default becomes 80% when `/var/log/audit` is its own file system, and stays 20% otherwise.

**SELinux.** A new mount point starts without the labels the old folder had: the role runs `restorecon -R` on each one after mounting it (`/var/log/audit` must be `auditd_log_t`, or auditd cannot write).

### Moving what is already there

The first run after the image was built finds data in `/var/log/audit` (the build's own records). The role stops auditd (through `auditctl --signal stop` or `service auditd stop`, because on Rocky systemd refuses to stop it), copies the files to the new volume with their owners, modes and labels, mounts it, and starts auditd again. The time auditd is stopped is itself recorded in the journal.

The container storage is empty on a first run: base runs before projects. A host whose layout changes later, with projects running, is not migrated by the role. It refuses, and the message gives the steps (stop the projects, move the folder, run again): moving a running project's storage is not something to do unattended.

### Growing a volume

Every volume can grow while mounted: `community.general.lvol` with `resizefs: true` grows ext4 in place.

- **By a setting.** An admin raises the size in `storage_volumes` and runs the playbook. A size smaller than the volume is refused with the volume's current size: the role never shrinks.
- **By the alert.** `alert_disk_paths` gains every volume's mount point. When one passes `alert_disk_threshold_percent`, the email names the setting to raise and how much of the reserve is left.
- **By the host itself, if chosen.** `storage_autogrow: false` by default. When true, a timer grows a volume that passes the threshold by 10%, never past its `max` in `storage_volumes`, and never into the part of the reserve kept for the audit volume (the audit volume's own size again). Each growth raises an alert. Off by default because a project that grows its volume without limit is what separate volumes exist to prevent.
- **When the reserve is gone,** the disk itself grows on the provider's side (a larger Hetzner Volume or virtual disk while the host runs; a larger Linode disk while it is powered off). The next run's `pvresize` (`community.general.lvg` with `pvresize: true`) makes the new space usable, while mounted.

### Container storage and nosuid

`nosuid` on the container storage would make setuid programs and file capabilities inside every container do nothing. Many images never use them, but some do (`ping` with a file capability, `su` or `sudo` inside an image), and which ones a deployment runs is known only to its admins. No test of the samples can answer that for them: the samples are examples, not the images a deployment will run.

So `nosuid` there is an option, `storage_containers_nosuid: false` by default. A superuser who has checked their own projects' images turns it on in `settings.yml`. The setting's comment says what breaks (a program inside a container that needs a setuid bit or a file capability fails, often with "Operation not permitted"), how to tell (`find / -xdev -perm /6000` and `getcap -r /` inside each image), and how to turn it off again. A run that changes it remounts the volume and restarts the projects.

What is tested is the option itself, not the images: a Molecule check that with it on, a setuid program and a file capability inside a container give no extra rights, with native overlay and with fuse-overlayfs. Whether overlayfs applies the underlying mount's `nosuid` to the files it shows is not assumed; if it does not, the option would promise what it cannot do, and it is not offered.

Under `cis`, the container storage stays its own volume: otherwise it would inherit `/var`'s `nosuid` without anyone choosing it.

### Compliance

Which CIS 1.1 partition checks each layout meets is to be measured with the OpenSCAP scan on Rocky and Ubuntu, then written into [docs/compliance.md](../compliance.md):

- `cis` should meet all of them.
- `volumes` meets `/var/log/audit`'s; the others fail. Each failing check becomes a waiver whose reason names the setting that meets it (`storage_layout: cis`) and the risk the default covers instead.
- A bind mount may satisfy a check that only looks for a mount point. If it does, the report must not call that a separate partition: the waiver text says so.

## Settings

```yaml
storage_layout: volumes          # single | volumes | cis
storage_root_gb: 20              # root's size wherever the playbook sets it
storage_disk: ""                 # a whole disk for the volumes (the launch role fills it)
storage_reserve_percent: 20      # of the volume group, left unallocated
storage_containers_min_gb: 10    # smaller than this, container storage stays on root
storage_autogrow: false
storage_containers_nosuid: false  # only after checking your own images
storage_volumes:                 # grow only; sizes in LVM units
  audit: { size: 5G, max: 20G }
  containers: { size: 80%FREE, max: "" }
  # cis adds: var, var_tmp, var_log, home
```

The `cis` sizes, and whether `storage_root_gb` means the same there (where `/var` leaves root much smaller), are open question 3.

## Left out

- **Shrinking a live root.** Explained above: XFS cannot, ext4 cannot while mounted, and a failed attempt leaves a host that does not boot.
- **btrfs subvolumes as the separation.** They share one pool of space, so they stop nothing from filling the disk unless btrfs quotas are on, which have a history of slowing the file system badly. openSUSE keeps its btrfs root; the volumes beside it are LVM.
- **XFS project quotas** in place of volumes. They need a mount option set when the root file system is created, which puts them back in the installers' hands, and they do not exist on ext4 roots.
- **Encryption at rest (LUKS).** A separate subject: a server must unlock its disk at boot with nobody there (TPM or a network key server), and it protects against a stolen disk, not a full one.
- **Swap.** Left as each installer makes it. Whether swap is encrypted or a file belongs with encryption.
- **Finding empty disks by itself.** A disk that looks empty may belong to something else; only `storage_disk` names one.

## Open questions

1. **Hetzner.** Can the Packer build shrink the snapshot's ext4 root unattended (boot the build server into Hetzner's rescue system after the provisioners, `resize2fs` and `parted`, back to the snapshot), and does turning off `growpart` keep the rest of the disk free on every server created from it? If not: is a Hetzner Volume acceptable as the default, given its cost?
2. **Linode.** Does `linode.cloud.instance` create the instance with an explicit list of disks and a configuration profile, or does the launch role need separate calls for the disks?
3. **`cis` sizes.** Fixed sizes per volume, or shares of the disk? The second suits every disk size but makes a template's layout depend on the disk it was built on.
4. **Debian's `guided_size` and Ubuntu's sizing policy.** Do they leave the free space in the volume group as described? To verify on the Hyper-V lab before writing the recipes around them.
5. **Changing layout later.** Is refusing with the steps enough, or should a run with the projects stopped by hand move the container storage itself?

## Building it, in order

1. `single`: the `/var/tmp` bind mount in the base role's [mounts.yml](../../roles/base/tasks/mounts.yml) (built, 2026-12-13: `base_var_tmp_options`, which `storage_layout` will set). The `/var/log` and `/home` bind mounts follow with `cis`. Useful on its own, and every other layout builds on it.
2. The volumes in the base role, sources 1 to 3, with the audit move, `restorecon`, the growth rules and the alerts; tested in the Hyper-V lab with a template that leaves free space.
3. The four installer recipes, then the launch role (Linode disks, Proxmox and vSphere disk growth), then Hetzner after open question 1.
4. The `storage_containers_nosuid` option and its Molecule check, then `cis`, then the compliance results and waivers.
5. The base role's README: what each layout protects against and what it costs, linked to the code section by section.
