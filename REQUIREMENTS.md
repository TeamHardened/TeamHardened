# System Requirements

## Target server — at a glance

| | Minimum | Recommended |
|---|---|---|
| **CPU** | 2 cores | 4 cores |
| **RAM** | 512 MB | 2 GB |
| **Disk** | 8 GB | 20 GB |

**Operating system:** one of the releases listed under
[Target server distributions](README.md#target-server-distributions) (Debian 13,
Ubuntu Server 26.04 LTS, Rocky Linux 10 / AlmaLinux 10, openSUSE Leap 16.0).
The playbook stops on any other release unless `allow_unsupported_distro` is set.

**CPU on Rocky Linux 10:** the x86_64 build of Rocky Linux 10 (like RHEL 10)
requires an x86-64-v3 CPU (roughly Intel Haswell / AMD Excavator or newer, with
AVX2). Older hardware, and some VPS plans that expose a generic CPU model,
cannot boot it; AlmaLinux 10 also publishes an x86-64-v2 build for those cases.

The minimum covers a base hardened system with its container runtime (rootless
Podman by default) and all default security tools enabled. The recommended
figures leave headroom for container workloads running alongside scheduled
security scans, and enough disk for
1-year log retention as required by PCI-DSS 10.7, SOC 2, and ISO 27001 A.12.4.

---

## What drives resource usage

**RAM** is dominated by ClamAV's signature database (~100 MB resident when
`clamd` is running) and the container engine. Rootless Podman has no daemon,
only a small helper process per running container. Rootless Docker
(`container_runtime: docker`) runs one daemon per project, **about 200–230 MB
each**, always: ten projects need 2–2.3 GB before their containers use any (the
image-pull and build accounts' daemons run only while they work). A root Docker
daemon (`container_mode: none`, Kubernetes nodes) takes ~60–120 MB. Everything
else — auditd, fail2ban, syslog-ng, scanning tools — is collectively under
50 MB. The 2 GB recommendation leaves comfortable room for application
containers on top of system daemons.

**Disk** is dominated by three factors: the OS and playbook packages (~4–5 GB
total after provisioning), 1-year security log archives (~2–3 GB at default
weekly rotation with 52 weeks retained), and container images and logs. Each
project keeps its own image store in its account's home
(`projects_accounts_home`), plus the rollback images it holds, and its containers
log to the systemd journal, which journald caps; on a root Docker daemon, budget
~300 MB per container for logs at `max-size: 50m, max-file: 5`. The 20 GB
recommendation accommodates all three with room for a few container images.

**CPU** is not a steady-state concern. The 2-core minimum exists because AIDE
and ClamAV scans can saturate a single core during their scheduled weekly
windows; with 2 cores, scans complete in the background without impacting
running containers.

---

## Options that significantly increase requirements

| Option | Additional RAM | Additional Disk | Notes |
|---|---|---|---|
| `bunkerweb_enabled: true` | +150–350 MB | +600 MB | Runs three containers (rootless, as their own account): `bunkerweb` (NGINX + ModSecurity), `bw-scheduler` (cert renewal, config reload), and optionally `bw-ui`. Budget **1 GB RAM** if BunkerWeb is enabled alongside application containers. |
| `cloudflared_enabled: true` | +30–50 MB | +100 MB | Statically-linked Go binary; very lightweight. No steady-state CPU overhead — the tunnel is an idle persistent connection. |
| `gui_enabled: true` | +100–300 MB per active RDP session | +300 MB | Negligible when no session is connected; budget **4 GB RAM** if GUI is enabled. |
| `k8s_storage_enabled: true` | +50 MB | actual data × 2 (Longhorn replica count) | Requires `container_mode: kubernetes`. Longhorn replicates volume data across nodes. |
| `monitoring_enabled: true` | +15–30 MB (node_exporter) | negligible | Every host. The S.M.A.R.T. timer runs briefly once an hour. |
| monitoring server (`[monitoring_server]` host) | +0.7–1.5 GB (Prometheus, Alertmanager, Grafana; container limits 1 GB / 128 MB / 512 MB) | images ~1.5 GB + metrics: ~5–10 MB per host per day at the 30 s default (10 hosts × 30 days ≈ 2–3 GB, capped by `monitoring_prometheus_retention_size`) | See [roles/monitoring_server/README.md](roles/monitoring_server/README.md#retention-and-disk-sizing). |
| `backup_enabled: true` | +30–50 MB (during backup window only) | 30–50% of source data size if using a local repository | CPU-intensive during the scheduled backup window; no steady-state overhead. |
| `container_mode: kubernetes` | +50–100 MB per node (kubelet, kube-proxy) | negligible | Requires 3+ nodes for a fault-tolerant control-plane quorum. |

The monitoring server can be any host in the `[monitoring_server]` group, also one that runs other
services; add its row above to that host's budget.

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
| Galaxy collections | exact pins in `requirements.yml`, installed into `./collections` |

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

### CI/CD testing tools (optional — for local test runs)

Required only to run the CI checks locally. GitHub Actions runs these
automatically on every pull request; you do not need them installed to use
the playbook.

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
