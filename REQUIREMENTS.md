# System Requirements

How much CPU, memory and disk a server needs: the base, what each project adds on each engine, and the optional features that cost the most. The figures marked *measured* come from the Molecule test hosts (Debian 13 and Rocky Linux 10, 2026-10-22) as proportional set size (PSS), which splits memory that processes share between them, so the figures add up. The others are estimates.

Every run of the playbook checks the server against these figures and warns when the features you enabled need more memory or disk than it has. It keeps its own copy of them in [roles/common/defaults/main/resources.yml](roles/common/defaults/main/resources.yml) (`resource_estimates`), so a change here belongs there too.

## Target server — at a glance

| | Minimum | Recommended |
|---|---|---|
| **CPU** | 2 cores | 4 cores |
| **RAM** | 3 GB; 2 GB with no website, 1 GB also with `clamav_enabled: false` | 4 GB, plus what your other projects need |
| **Disk** | 15 GB; 10 GB with no website | 20 GB, plus your projects' images and data |

**To install,** give the server more memory than it needs to run, and lower it afterwards if you like. Every family's installer needs more than the system it installs:

| Distribution | Memory to install |
|---|---|
| Debian 13 | 2 GB; its text installer needs far less |
| Ubuntu Server 26.04 | 2 GB at least. Its installer finished without an error at 1.5 GB, but each server then failed at its first boot ("Unable to mount root fs"), probably short of memory as it wrote the start-up image (initramfs) |
| Rocky Linux 10 / AlmaLinux 10 | 2 GB from the minimal or DVD ISO; 3 GB from the boot ISO, which downloads the packages as it installs ([Red Hat's minimums 🡽](https://docs.redhat.com/en/documentation/Red_Hat_Enterprise_Linux/10/html/automatically_installing_rhel/system-requirements-and-supported-architectures)) |
| openSUSE Leap 16.1 | 2 GB from the offline ISO: the golden image's unattended install with Agama, its new installer, passed at 2 GB. Someone could not install Leap 16.0 at 2 GB ([LWN 🡽](https://lwn.net/Articles/1107830/)), without saying how; if an install runs short, retry with 4 GB |

The golden image builds ([packer/](packer/README.md)) install with 2 GB, and 4 GB on Hyper-V.

**Disk, installed by hand:** with the default `storage_layout: volumes`, leave at least 19 GB of the disk unallocated in the installer ([Installing by hand](roles/base/README.md#separate-volumes-for-what-can-fill-the-disk)).

These cover the defaults: rootless Podman, the security tools that are on out of the box (AIDE, rkhunter, chkrootkit, Lynis, Logwatch, ClamAV, fail2ban, Samhain, auditd, syslog-ng, Postfix), and the WordPress sample the profiles start with, with its WAF (~0.6–0.7 GB of memory, ~4–6 GB of images, estimates from the WAF's figures below). Add [what each project costs](#what-each-project-costs) and the [optional features](#options-that-significantly-increase-requirements) you turn on.

**Operating system:** one of the [supported releases](README.md#requirements)
(Debian 13, Ubuntu Server 26.04 LTS, Rocky Linux 10 / AlmaLinux 10, openSUSE Leap 16.1).
The playbook stops on any other release unless `unsupported_distro_enabled` is set.

**CPU on Rocky Linux 10:** the x86_64 build of Rocky Linux 10 (like RHEL 10)
requires an x86-64-v3 CPU (roughly Intel Haswell / AMD Excavator or newer, with
AVX2). Older hardware, and some VPS plans that expose a generic CPU model,
cannot boot it; AlmaLinux 10 also publishes an x86-64-v2 build for those cases.

---

## What drives resource usage

**RAM, steady:** the operating system and the always-on services (sshd, auditd, syslog-ng, Postfix, fail2ban ~20–25 MB *measured*, Samhain ~11 MB *measured* on Debian/Ubuntu) take a few hundred MB before any project runs.

**RAM, peaks:** the scheduled jobs set the minimum, not the steady state. A job that runs out of memory is killed, and its scan simply does not happen.

| Job | When | Peak (*measured*) |
|---|---|---|
| ClamAV scan (`clamscan`) | weekly | **~1 GB**: it loads the whole signature database |
| ClamAV signature update (`freshclam`) | several times a day | ~650 MB, for a few seconds while it test-loads the new signatures |
| AIDE check | daily | ~90–140 MB on the test hosts; more on a host with many files |
| rkhunter + chkrootkit | weekly | ~20 MB |
| Package updates (unattended-upgrades, dnf-automatic, zypper) | daily | ~100–200 MB (estimate) |

ClamAV is why the minimum is 2 GB: with `clamav_enabled: false` (settings.yml), 1 GB is enough for the base.

**Disk** is dominated by the OS and the playbook's packages (~4–5 GB after provisioning), a year of security logs (~2–3 GB at 52 weekly rotations, for PCI-DSS 10.7, SOC 2 and ISO 27001 A.12.4), ClamAV's signatures (a few hundred MB), and container images: see [disk per project](#disk-per-project).

**CPU** is not a steady-state concern. The 2-core minimum exists because AIDE and ClamAV can saturate a core during their windows; with 2 cores they finish in the background without slowing the projects.

---

## What each project costs

Every project runs as its own account with its own user manager, on the engine `container_platform` picks. What the engine adds per project, on top of the project's own containers (*measured*):

| | Rootless Podman (default) | Rootless Docker |
|---|---|---|
| **Engine, per project** | **~20–35 MB**: the account's user manager (~5 MB), pasta networking (~12–15 MB), and ~1–3 MB per container (conmon, port and DNS helpers) | **~110–145 MB** while several projects run (their daemons share program code); about **200–230 MB** for the first one, which shares nothing: dockerd, containerd, RootlessKit and pasta, plus a containerd shim of ~4–15 MB per container |
| **Pull and builder accounts** | ~5 MB each, idle; the engine only while they pull or build | ~4 MB each, idle; their own daemon (~200 MB) only while they pull or build |
| **The WAF** (a project with a `waf:` section) | its containers (below) | its containers plus one more daemon |
| **Ten projects, engine only** | ~0.2–0.35 GB | ~1.1–1.5 GB |

The containers themselves cost what they cost on any engine: a database is a database. Their output goes to the systemd journal, which journald caps.

### Disk per project

Accounts share no image layers. An image is stored once in the pull account's download cache and once in each project that runs it, plus the previous generation of every updated image (`projects_rollback_generations`, kept for rollback); a builder keeps its project's current builds. An update briefly needs room for one hand-over archive of the image's size. So ten projects that use the same 200 MB base image store it eleven times, about 2.2 GB, and up to twice that across an update. Named volumes (your data) live in each account's home under `projects_accounts_home`.

A root Docker daemon (`container_platform: docker_root`, Kubernetes nodes) takes ~60–120 MB (estimate) and keeps container logs in its own files: budget ~300 MB per container at `max-size: 50m, max-file: 5`.

---

## Options that significantly increase requirements

Memory marked *measured* was measured as above; the disk figures are estimates.

| Option | Additional RAM | Additional disk | Notes |
|---|---|---|---|
| The WAF, with SQLite (a project with a `waf:` section) | **~280–310 MB** *measured*: BunkerWeb ~150–220 MB, its scheduler ~90–140 MB | ~1–2 GB of images, stored twice (pull account and WAF account) | On rootless Docker, add one daemon (~140 MB). |
| `bunkerweb_database: mariadb` | **+~550–680 MB** *measured* | +~0.5 GB of images, the database | MariaDB with its default buffer sizes. |
| `bunkerweb_ui_enabled: true` | **+~130 MB** *measured*, with one worker process | +~0.3 GB of images | `bunkerweb_ui_workers` (settings.yml, 1); the UI's own default, one worker per CPU, took ~820 MB on a 20-CPU host. |
| Honeypots ([samples/honeypot/](samples/honeypot/README.md), as projects) | **~90 MB** *measured* for Cowrie (~73 MB, plus its pasta networking) and **~60 MB** for OpenCanary on Podman; on rootless Docker, one daemon each (~140 MB) | Cowrie ~0.3 GB of images plus its session logs (30 days); OpenCanary ~1.2 GB of images; both stored twice (pull account and project account) | A log alerts helper runs once a minute, briefly. |
| `suricata_enabled: true` | **~500–540 MB** *measured*, with one worker thread | ~100 MB of rules | Mostly the loaded ET Open rule set, so it holds on small servers too. More threads (`suricata_af_packet_threads`) for busy links cost more. |
| `crowdsec_enabled: true` | **~190 MB** *measured*: the agent ~170 MB, its firewall bouncer ~20 MB | ~100 MB | |
| `falco_enabled: true` | **~220 MB** *measured*: Falco ~140 MB, its rules follower falcoctl ~80 MB | ~100 MB | |
| `sbom_scan_enabled: true` | weekly: ~50 MB *measured* that cannot be reclaimed, plus 0.5–1.8 GB of cache for Trivy's database while it scans (the most on the first run, which downloads it) | ~1 GB (Trivy's database) | The cache is given back as soon as other processes need memory. |
| `backup_enabled: true` | ~70 MB *measured* on a small host, during the backup window only; restic keeps its index in memory, so it grows with the amount of data | 30–50% of the source data with a local repository | CPU-intensive during the window; no steady-state overhead. |
| `wazuh_agent_enabled: true` | ~35–60 MB (estimate) | ~200 MB | |
| `cloudflared_enabled: true` | ~30–50 MB (estimate) | ~100 MB | An idle persistent connection; no steady CPU. |
| `gui_enabled: true` | ~100–300 MB per active RDP session (estimate) | ~300 MB–1 GB | Negligible while no session is connected; budget **4 GB RAM** with a desktop. |
| `monitoring_enabled: true` | ~15–30 MB per host (node_exporter, estimate) | negligible | The S.M.A.R.T. timer runs briefly once an hour. |
| monitoring server (`[monitoring_server]` host) | ~0.7–1.5 GB (Prometheus, Alertmanager, Grafana; container limits 1 GB / 128 MB / 512 MB) | images ~1.5 GB, plus ~5–10 MB of metrics per host per day at the 30 s default (10 hosts × 30 days ≈ 2–3 GB, capped by `monitoring_prometheus_retention_size`) | See [roles/monitoring_server/README.md](roles/monitoring_server/README.md#retention-and-disk-sizing). Any host in the group, also one that runs projects: add this row to its budget, or, where the services are spread across hosts (`monitoring_services`), each service's share to its host's. |
| `k8s_storage_enabled: true` | ~50 MB (estimate) | your data × the Longhorn replica count | Requires `container_platform: kubernetes`. |
| `container_platform: kubernetes` | ~50–100 MB per node for kubelet and kube-proxy (estimate) | negligible | Three or more nodes for a fault-tolerant control plane. |

---

## Control machine requirements

The control machine is the workstation or CI runner that runs `ansible-playbook`,
`packer build`, and the CI testing tools. It does not need to be a server —
a developer laptop is fine. The target server requirements above do not apply
here.

### Ansible (required)

| Requirement | Version |
|---|---|
| Python | 3.12 – 3.14 |
| ansible-core | 2.21 (exact pin in `ci/requirements.txt`); 2.18 minimum if you use a distribution package |
| Ansible collections | exact pins in `requirements.yml`, installed into `./collections` with `git` |

Install into a project-local virtual environment after cloning (see the
[README quick start](README.md#quick-start) for per-OS prerequisites):

```bash
python3 -m venv .venv
. .venv/bin/activate
pip install -r ci/requirements.txt
ansible-galaxy collection install -r requirements.yml
```

Every pin is exact so that every workstation and CI run uses identical tool
and module versions, and so a compromised upstream release cannot reach this
project until someone deliberately bumps a pin and reviews the change.

### Packer (optional — for building golden images)

Required only if you are building VM images with the templates in `packer/`.
Not needed for normal playbook runs.

| Requirement | Version | Notes |
|---|---|---|
| Packer | 1.11+ | Download from [developer.hashicorp.com/packer/install 🡽](https://developer.hashicorp.com/packer/install) |
| Platform API access | — | Cloud builds (Linode, Hetzner) need an API token; local builds (Proxmox, VirtualBox, Hyper-V) need network access to the hypervisor |
| Ansible | same as above | Packer's Ansible provisioner invokes `ansible-playbook` on the control machine |

Cloud builds (Linode, Hetzner) create a temporary VM, run the provisioner,
and take a snapshot. You are billed for the build time (typically 10–15 minutes
at the smallest instance size). No local disk or RAM overhead beyond Packer
itself (~100 MB RAM).

ISO-based builds (Proxmox, vSphere, VirtualBox, Hyper-V) run on the control
machine or a machine with hypervisor access. VirtualBox and Hyper-V builds run
locally and require enough RAM to run the VM during the build (2 GB minimum
allocated to the build VM, so 3+ GB free on the host).

### Creating servers (optional — launch.yml)

Required only to create servers from the golden images with `launch.yml`
([roles/launch/README.md](roles/launch/README.md)): the platforms' Python
libraries, `pip install -r ci/requirements-launch.txt` in the same virtual
environment (a few MB; the collections come with `requirements.yml`), and an
API token or account for the platform (Linode, Hetzner Cloud, Proxmox VE or
vSphere).

### CI/CD testing tools (optional — for local test runs)

Required only to run the CI checks locally. CI runs these automatically
on every pull request (Molecule on pushes to `main`, on a runner of your
own: ci/README.md, "Where Molecule runs"); you do not need them installed
to use the playbook.

The same virtual environment used to run the playbook (above) already
includes them — `ci/requirements.txt` pins `ansible-core`, `ansible-lint`,
`yamllint`, `molecule`, and `molecule-plugins[docker]` (which brings the
`docker` Python library).

| Tool | Purpose | Install |
|---|---|---|
| `ansible-lint` | Catches risky Ansible patterns before they reach a server | via `ci/requirements.txt` |
| `yamllint` | Validates YAML structure across all config files | via `ci/requirements.txt` |
| `molecule` | Unit-tests individual Ansible roles in Docker containers | via `ci/requirements.txt` |
| `shellcheck` | Static analysis for `packer/scripts/*.sh` | `apt install shellcheck` / `brew install shellcheck` |
| `gitleaks` | Scans git history for accidentally committed secrets | [github.com/gitleaks/gitleaks/releases 🡽](https://github.com/gitleaks/gitleaks/releases) |
| `packer` | HCL syntax validation (`packer validate`) | same as above |
| Docker | Required by Molecule to run test containers | [docs.docker.com/get-docker 🡽](https://docs.docker.com/get-docker/) |

Molecule tests spin up Docker containers with systemd (`geerlingguy/docker-*-ansible`
images). Each container requires ~200–400 MB RAM. The `ssh` and `firewall`
scenarios each start three containers simultaneously (Debian 13, Ubuntu 26.04 and
Rocky Linux 10), so 1.5–2 GB free RAM is needed during a `molecule test` run.

See [ci/README.md](ci/README.md) for how to run each tool locally, and
[molecule/README.md](molecule/README.md) for how Molecule works.
