# Storage: separate volumes for what can fill the disk

**Status:** proposed (2026-12-13); steps 1 and 2 built (the `/var/tmp` bind mount; the volumes in the base role, tested on loop devices, not yet on the lab's VMs), the installers of step 3, and the `cis` layout (its installers and the base role's checks; tested on loop devices, the installers not yet built in the lab). The lab test is [tests/kernel/storage.yml](../../tests/kernel/storage.yml). Decided so far: three layouts are offered as one setting, separate volumes are the default, and `/var/log/audit` gets a volume of its own in that default. `nosuid` on container storage is not offered: overlayfs ignores it (tested 2026-12-13), and `no-new-privileges` already does what it would. A golden image's build makes no volumes: each server makes its own on its first run. Under `cis`: fixed sizes, a second installer file per distribution, and a host not installed that way stops the run. The remaining [open questions](#open-questions) need answers before building what they concern.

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
| `single` | One root file system. `/var/tmp` and `/var/log` bind-mounted onto themselves with `nodev,nosuid,noexec`, `/home` with `nodev,nosuid`, like `/tmp` and `/dev/shm`. | Mount options everywhere they matter; no protection from a full disk beyond the alerts. | Nothing to size or grow. Works on any host. |
| `volumes` (default) | `single`, plus an LVM volume for container storage and one for `/var/log/audit`, from free space the host was built with. | A project cannot fill the disk auditd, syslog-ng and Postfix write to; auditing cannot be stopped by filling the disk from a container. | Two volume sizes to choose; volumes grow by a setting and a run. |
| `cis` | The CIS layout: `/var`, `/var/tmp`, `/var/log`, `/var/log/audit` and `/home` each a volume, with CIS's mount options, plus the container storage's volume. ISO installs only (built). | Every CIS 1.1 partition check met. Each area fills on its own. | Fixed sizes, each grown by a setting when it runs short, and four more installer files to keep, checked against their base files. |

A host that cannot have the layout asked for (no free space, a provider image nobody prepared) gets the nearest one it can and a warning on every run that names the reason and the fix. It never stops the run: the mount options are still applied, and `single` is no less safe than today. The one exception is `cis`: a deployment that asks for it must meet the benchmark, so a host not installed with it stops the run, with the steps (reinstall from a cis image, or give that host `storage_layout: volumes`).

### Mount options

| Path | Options | Not |
|---|---|---|
| `/tmp` | tmpfs, `nodev,nosuid` (as built) | `noexec`: installers run scripts from it, and a file there runs through an interpreter anyway |
| `/dev/shm` | `nodev,nosuid,noexec` (as built) | |
| `/var/tmp` | `nodev,nosuid,noexec` (built) | to test: a builder's `RUN` step that runs a script from its build context, which Podman 6 lays over `/var/tmp` |
| `/var/log`, `/var/log/audit` | `nodev,nosuid,noexec` | |
| `/home` | `nodev,nosuid` | `noexec`: admins run their own scripts |
| `/var` | `nodev,nosuid` | `noexec`: `/var/lib` holds programs that run (container layers, package scripts) |
| container storage | `nodev` | `noexec`: every container's programs run from there. `nosuid`: overlayfs ignores it, see [Container storage and nosuid](#container-storage-and-nosuid) |
| `/boot` | unchanged | only root writes there, and root can remount it (as [docs/compliance.md](../compliance.md) says) |

In `single` and `volumes`, a path that is not its own file system (`/var/tmp`, `/var/log`, `/home`) gets its options from a recursive bind mount onto itself in `/etc/fstab` (built, [tasks/bind_mount.yml](../../roles/base/tasks/bind_mount.yml)): recursive, so the audit volume mounted under `/var/log` stays visible through it. A path that already has a file system of its own (an installer's partition, openSUSE's `/home` subvolume) gets the missing options added to its own line instead, and keeps any it already had. In `cis`, each is a volume with the same options.

### Where the free space comes from

The playbook never shrinks a file system. XFS (Rocky's root) cannot shrink at all, and ext4 shrinks only while unmounted, which for root means a rescue boot with nobody at the console. The space is set aside when the host is built, and the base role uses one of three sources, in this order:

1. **Free extents in the root's LVM volume group.** The ISO installers leave them.
2. **Unpartitioned space after the last partition on the root disk.** A clone grown larger than its template (Proxmox, vSphere), or an openSUSE install whose Agama layout stops short of the disk's end. The role adds a partition there and makes it an LVM physical volume (`community.general.parted`, `community.general.lvg`).
3. **A whole disk named in `storage_disk`.** Never one it finds by itself: an empty-looking disk can be another system's. The launch role writes this setting into `host_vars/<host>/launched.yml` when it creates the disk, so a launched host still needs no manual step.

How each platform gets there:

| Platform | How the space is set aside | Work |
|---|---|---|
| Rocky (kickstart) | `reqpart --add-boot`, `part pv.01 --grow`, `volgroup rl`, `logvol /` (20 GiB XFS) and `logvol swap` (2 GiB), the rest of the group left free | built, to verify in the lab |
| Debian (preseed) | `partman-auto-lvm/guided_size` 22 GB, which `atomic` divides between root and swap; the rest of the volume group should stay free | built, to verify (open question 4) |
| Ubuntu (autoinstall) | `layout: lvm` with `sizing-policy: scaled` (Subiquity's default): root gets half of a 20–200 GiB volume group, the rest stays free. An exact root size would need the full action list, one per firmware | built, to verify in the lab |
| openSUSE (Agama) | a `storage` section: btrfs root of 20 GiB with snapshots, 2 GiB swap, `boot.configure`, the rest of the disk unpartitioned (source 2) | built, to verify in the lab |
| Proxmox, vSphere | the template's own free space, plus whatever the clone adds (source 2). The launch role may grow the clone's disk to `launch_disk_gb`. | a launch setting |
| Linode | A Linode can hold several local disks within its plan's storage. The launch role creates the instance without its default disk, then a root disk from the image (`storage_root_gb`) and a second disk with the rest, and records it as `storage_disk`. No extra cost. | launch role |
| Hetzner | The local disk is one partition that cloud-init grows at first boot. Either the Packer build shrinks the snapshot's root and turns off cloud-init's `growpart` (open question 1), or the launch role attaches a Hetzner Volume (network storage, billed separately, slower) and records it as `storage_disk`. Until one of them is built, Hetzner hosts warn and run `single`. | to prototype |

The installers give root 20 GiB (Ubuntu: half the volume group), which holds the operating system, the packages, AIDE's and the scanners' databases, the journal and `/var/log`. Their files are static, served as they are by Packer, so the size is written in each; `storage_root_gb` (default 20) will size root where the playbook itself decides it: the Linode root disk, the Hetzner shrink, and the installers too if Packer comes to render their files from the deployment's settings.

The ISO builds' disks are 50 GB by default (thin), so a server made from the template unchanged has room for both volumes: about 27 GiB free, of which a fifth is kept in reserve, 5 GiB go to the audit volume and the rest (over the 10 GiB minimum) to the container storage.

**The image build makes no volumes.** `packer/bootstrap.yml` sets `base_image_build`, and the base role leaves the free space as the installer left it. Volumes made in the template would be sized for the build's disk and copied into every server, and the audit volume would carry the build's records. Each server makes its own on its first run, sized for its own disk, the same way whether it was made from a template or installed by hand.

### The volumes

The base role creates the volumes, so they exist before the auditd and projects roles put anything there. In `volumes`:

| Volume | Mounted at | Size (default) | Why this size |
|---|---|---|---|
| `audit` | `/var/log/audit` | 5 GiB | auditd's default history is 3.7 GiB (75 files of 50 MiB); the rest leaves room above `space_left` and `admin_space_left` |
| `containers` | Compose hosts: `/var/lib/project-accounts`; `docker_root`: `/var/lib/docker`; Kubernetes nodes: `/var/lib/containerd`. The monitoring server's root Docker daemon keeps `/var/lib/docker` on `/`. | `auto`: what is left after `audit` and the reserve | grows by itself on the next run once the disk is larger |

Sizes are settings, `storage_audit_size` and `storage_containers_size`, in binary units (`5G`; `auto` for the containers). The volumes are ext4 on every distribution: ext4 can still shrink unmounted if a size was badly chosen, XFS never.

**The reserve.** `storage_reserve_percent` (default 20) of the volume group stays unallocated. It is what a volume grows into without new hardware, and what the audit volume can always take, whatever the others have used.

**Too little space.** If the free space is smaller than the audit volume plus `storage_containers_min_gb` (default 10), the container storage stays on root and only the audit volume is made. If it is smaller than the audit volume alone, the host runs `single`. Each case warns on every run.

**When the audit history has its own volume,** `auditd_disk_share_percent` no longer needs to leave room for everything else on the disk. Its default is `auto`: 80% when `/var/log/audit` is its own file system, 20% otherwise.

**SELinux.** A new mount point starts without the labels the old folder had: the role runs `restorecon -R` on each one after mounting it (`/var/log/audit` must be `auditd_log_t`, or auditd cannot write).

### Moving what is already there

The first run after the image was built finds data in `/var/log/audit` (the build's own records). The role stops auditd (through `auditctl --signal stop`, because systemd refuses to stop it), copies the files to the new volume with their owners, modes and labels, mounts it, and starts auditd again. The time auditd is stopped is itself recorded in the journal.

The container storage is empty on a first run: base runs before projects. A host where the container folder already holds data on `/` (its layout changed later, or it gained free space after its projects started) is not migrated by the role. It keeps the folder on `/` and warns on every run with the steps (stop the projects, move the folder aside, run again, copy the data back): moving a running project's storage is not something to do unattended, and a warning, unlike a refusal, does not stop the rest of the run.

### Growing a volume

Every volume can grow while mounted: `community.general.lvol` with `resizefs: true` grows ext4 in place.

- **By a setting** (built). An admin raises `storage_audit_size` or `storage_containers_size` and runs the playbook. A size smaller than the volume stops the run with the volume's current size: the role never shrinks. At `auto`, the container volume grows on the next run once the volume group has more space.
- **By the alert** (built). The disk space alert watches the container folder as well as `alert_disk_paths`. When a volume passes `alert_disk_threshold_percent`, the email names the setting to raise and how much the volume group has free.
- **By the host itself, if chosen** (not built). `storage_autogrow: false` by default. When true, a timer grows a volume that passes the threshold by 10%, never past a maximum per volume, and never into the part of the reserve kept for the audit volume (the audit volume's own size again). Each growth raises an alert. Off by default because a project that grows its volume without limit is what separate volumes exist to prevent.
- **When the reserve is gone,** the disk itself grows on the provider's side (a larger Hetzner Volume or virtual disk while the host runs; a larger Linode disk while it is powered off). The next run's `pvresize` (`community.general.lvg` with `pvresize: true`) makes the new space usable, while mounted.

### Container storage and nosuid

`nosuid` on the container storage would make setuid programs and file capabilities inside every container do nothing. Many images never use them, but some do (`ping` with a file capability, `su` or `sudo` inside an image), and which ones a deployment runs is known only to its admins. No test of the samples can answer that for them: the samples are examples, not the images a deployment will run.

So `nosuid` there was to be an option, `storage_containers_nosuid: false` by default, for a superuser who had checked their own projects' images, provided the option itself worked: that with it on, a setuid program and a file capability inside a container give no extra rights.

**It does not, and it is not offered** (tested 2026-12-13, kernel 6.18). With the storage on a `nosuid` mount, a setuid-root copy of `id` run by an ordinary account through a kernel overlay mount still reported euid 0, and a copy of `capsh` with `cap_net_raw` still gained it; fuse-overlayfs behaved the same. Run straight from the `nosuid` mount, the same `id` reported the account's own euid. The kernel checks `nosuid` on the mount a program is run from, and a container's root file system is the overlay mount, not the volume beneath it. The option would only reach what is bind-mounted into a container from the volume (named volumes), not the image's own programs: it would promise what it cannot do.

What it was meant to do is done already, per process rather than per mount: `no-new-privileges` on every container (`containers_no_new_privileges_enabled: true`, [the projects role](../../roles/projects/README.md); the root Docker daemon's `daemon.json` alike). Under it, a setuid bit or a file capability gives no rights wherever the program lives, overlay or volume.

Under `cis`, the container storage stays its own volume: otherwise it would inherit `/var`'s `nosuid`, which does nothing for the overlays and would only break named volumes' setuid programs without anyone choosing it.

### Compliance

Built (2026-12-13), in [docs/compliance.md](../compliance.md#the-storage-layout-and-ciss-partition-checks), with the waivers in [roles/security_scanning/vars/main.yml](../../roles/security_scanning/vars/main.yml):

- CIS's partition checks are Level 2 only (the RHEL 10 control file), and their mount option checks Level 1, applying where the folder is mounted on its own. The bind mounts meet the option checks.
- `cis` meets every partition check. `volumes` meets `/var/log/audit`'s; `single` none. Each one not met is waived when that layout is chosen, with a reason that names `storage_layout: cis`.
- OpenSCAP's partition rules look only for a mount point, so a bind mount would pass them. They are waived under `single` and `volumes` too, so the report never counts a bind mount as a partition.
- On openSUSE, the DevSec `nosuid`/`nodev` checks now include `/home`, whose own fstab line gets both options, and `/var` under `cis`.
- Not measured yet: a scan with `cis_server_l2` on a Rocky lab VM per layout, as docs/compliance.md describes.

## Settings

Built, in [roles/common/defaults/main/storage.yml](../../roles/common/defaults/main/storage.yml):

```yaml
storage_layout: volumes          # single | volumes | cis
storage_disk: ""                 # a whole disk for the volumes (the launch role will fill it)
storage_audit_size: 5G           # grows when raised, never shrinks
storage_containers_size: auto    # what is left after audit and the reserve, or a size
storage_reserve_percent: 20      # of the volumes' space, left unallocated
storage_containers_min_gb: 10    # smaller than this, container storage stays on root
storage_cis_sizes:               # cis only: what each volume grows to; the installers make these
  var: 10G
  var_tmp: 2G
  var_log: 4G
  home: 2G
```

To come:

```yaml
storage_root_gb: 20              # root's size wherever the playbook sets it
storage_autogrow: false          # with a maximum per volume
```

### The `cis` layout, as built

- **Fixed sizes** (open question 3): root 10 GiB, `/var` 10 GiB, `/var/tmp` 2 GiB, `/var/log` 4 GiB, `/var/log/audit` 5 GiB (`storage_audit_size`), `/home` 2 GiB, swap 2 GiB, on LVM. A template's layout does not depend on its build disk; each volume grows by its setting, like the audit volume. The ISO build disk is 64 GB under `cis` (50 GB otherwise), which leaves room for the container storage's 10 GiB minimum and the reserve.
- **A second installer file per distribution** (`packer/http/*-cis.*`), served when the deployment's settings say `cis` (Packer reads the line from `settings.yml` or `prompted.yml`). Each is its base file with only the block between `>>> storage layout` and `<<< storage layout` changed; `ci/check-installer-pairs.py` fails on any other difference and `--fix` copies the rest. Firmware: Rocky's `reqpart` and Agama's `boot.configure` choose by themselves; Debian's expert recipe is set when partman starts, with an EFI partition on UEFI machines only; Ubuntu's action list is written for UEFI and rewritten for BIOS by an early command. Debian's partman gives leftover space to the last volume, so its recipe ends with an empty `unallocated` volume, which the base role removes.
- **The base role** ([storage_cis.yml](../../roles/base/tasks/storage_cis.yml)) stops the run when any of the five is not a logical volume of its own, removes Debian's placeholder while it is empty, grows each volume to its setting (never shrinks: a smaller size stops the run), writes CIS's options into `/etc/fstab` (keeping the installer's source) and remounts with them. The audit volume and the container storage go through the `volumes` tasks, which find the installer's `audit` volume and make the container one from the free space. Tested on loop devices in a privileged container: options set and kept, `/var/tmp` grown, an option taken away and restored, a smaller size and a missing volume refused, each second run changed nothing.
- **Not tested yet:** the four installers themselves, on UEFI and BIOS, in the Hyper-V lab and on Proxmox. Points to watch there: that Debian's `unallocated` volume is created and takes the rest; that Subiquity re-reads `/autoinstall.yaml` after the BIOS rewrite, and how it handles the swap volume's `path: none`; that Agama makes the boot partitions with an LVM root, and that its physical volume fills the disk while the group keeps the rest free.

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
3. ~~**`cis` sizes.**~~ Decided: fixed sizes ([as built](#the-cis-layout-as-built)).
4. **Debian's `guided_size`.** Its documentation says only that it is "the amount of space that will be used for the LVM volume group": whether the rest of the group stays free, and whether swap is inside it, is to verify in the Hyper-V lab. (Ubuntu's `scaled` policy is documented: half of a 20–200 GiB volume group.)
5. ~~**Changing layout later.**~~ Decided: the run warns with the steps and keeps the folder on `/` ([Moving what is already there](#moving-what-is-already-there)).

## Building it, in order

1. `single`: the `/var/tmp` bind mount in the base role's [mounts.yml](../../roles/base/tasks/mounts.yml) (built, 2026-12-13: `base_var_tmp_options`, which `storage_layout` will set). The `/var/log` and `/home` bind mounts followed (built, 2026-12-13: `base_var_log_options`, `base_home_options`), all three through one task file. Useful on its own, and every other layout builds on it.
2. The volumes in the base role ([storage.yml](../../roles/base/tasks/storage.yml), planned by [storage-probe.py](../../roles/base/files/storage-probe.py)), sources 1 to 3, with the audit move, `restorecon`, growth by setting and the alerts (built, 2026-12-13). Tested on loop devices in a privileged container: an LVM root with free extents, the same disk grown by 10 GB (GPT backup moved, a partition added, the container volume grown while mounted), a root not on LVM, and a named disk refused while it held a file system; each second run changed nothing. Still to test in the Hyper-V lab, with a template that leaves free space, and with SELinux enforcing.
3. The four installer recipes (built, 2026-12-13, with 50 GB build disks and no volumes in the image; to verify in the lab with [tests/kernel/storage.yml](../../tests/kernel/storage.yml)), then the launch role (Linode disks, Proxmox and vSphere disk growth), then Hetzner after open question 1.
4. ~~The `storage_containers_nosuid` option~~: not offered, overlayfs ignores `nosuid` ([why](#container-storage-and-nosuid)). Then `cis` (built, 2026-12-13, [as built](#the-cis-layout-as-built)), then the compliance results and waivers (built, 2026-12-13, [as built](#compliance); still to be measured).
5. The base role's README: what each layout protects against and what it costs, linked to the code section by section.
