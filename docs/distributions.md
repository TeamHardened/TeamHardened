# Supported distributions

The playbook supports five Linux distributions from one code base. About 95% of it (the SSH and TOTP setup, the project-admins' scoped sudo, the per-project accounts, the alert path, the audit rules, and the documentation) is the same on all of them, so a fix written for one reaches every one. What differs is kept in a few files per distribution family, which is what lets someone look after one distribution without having to follow all of them.

This page says how well each distribution is tested, which files belong to it, who looks after it, and how a distribution is added or retired.

## Support tiers

| Tier | What it means for you |
|---|---|
| **1: tested in CI** | Every change runs the role tests ([Molecule](../molecule/README.md)) on this distribution, so a change that breaks it fails the pipeline before it is merged. |
| **2: tested by hand** | The same code, accepted by the release check, but CI has no container for it. Maintainers test it on throwaway VMs ([the kernel tests](../tests/kernel/README.md), the [Packer builds](../packer/README.md)), so a breakage can reach the main branch and be found later. |
| **Retiring** | Still accepted and still fixed, with a removal date announced in [CHANGELOG.md](../CHANGELOG.md) (see [Retiring a distribution](#retiring-a-distribution)). Plan your move. |

| Distribution | Family | Tier | Role tests in CI | Maintainers |
|---|---|---|---|---|
| [Debian 13 "Trixie"](#debian-13-trixie) | Debian | 1 | 21 of 21 | Open |
| [Ubuntu Server 26.04 LTS](#ubuntu-server-2604-lts) | Debian | 1 | 6 of 21 | Open |
| [Rocky Linux 10](#rocky-linux-10) | RedHat | 1 | 19 of 21 | Open |
| [AlmaLinux 10](#almalinux-10) | RedHat | 2 | none (Rocky's cover its code) | Open |
| [openSUSE Leap 16.1](#opensuse-leap-161) | Suse | 2 | none (no test container) | Open |

*Open* means nobody has adopted the distribution yet: the project's maintainers look after it until someone does ([Adopting a distribution](#adopting-a-distribution)). Every distribution gets the same security fixes, whatever its tier: the tier says how early a breakage is caught, not how much a distribution matters.

## Each distribution

### Debian 13 "Trixie"

AppArmor; security updates through unattended-upgrades. Every Molecule scenario runs on it, so it is the best-tested distribution. Golden image answer file: [debian13-preseed.cfg](../packer/http/debian13-preseed.cfg).

### Ubuntu Server 26.04 LTS

AppArmor; security updates through unattended-upgrades. It shares the Debian family's files, so most of its code is tested on Debian 13, but only six scenarios run on Ubuntu itself (ssh, firewall, mail_relay, ids, monitoring_exporter, updates): the place where a contributor's tests would help most. The easiest starting point, with the largest community. Golden image: [ubuntu26-cloud-init/](../packer/http/ubuntu26-cloud-init/user-data).

### Rocky Linux 10

SELinux; security updates through dnf-automatic. UFW comes from EPEL. Every scenario but two (first_site and bunkerweb_k8s, which run on Debian only) runs on it. Golden image answer file: [rocky10-ks.cfg](../packer/http/rocky10-ks.cfg).

### AlmaLinux 10

Like Rocky Linux 10, a rebuild compatible with Red Hat Enterprise Linux 10, run by the same RedHat family code, which CI tests on Rocky. Nothing in the playbook treats it differently; it is Tier 2 only because no test runs on AlmaLinux itself.

### openSUSE Leap 16.1

SELinux; security updates through a daily `zypper patch` timer. No Molecule container exists for it, so it is tested on VMs. Leap 16.0 is still accepted until its end of life (31 October 2027). One difference worth knowing: openSUSE's default audit rules switch syscall auditing off, and the auditd role removes that rule ([distro_rules.yml](../roles/auditd/tasks/distro_rules.yml)). Golden image answer file: [opensuse16-agama.jsonnet](../packer/http/opensuse16-agama.jsonnet) (Agama, the installer that replaced YaST in Leap 16).

## Which files belong to a distribution

Roles read their distribution's differences from one file per family, chosen by the host's `ansible_facts.os_family`: `roles/<role>/vars/Debian.yml`, `RedHat.yml` or `Suse.yml` (package names, service names, paths). The golden images have one answer file per distribution in [packer/http/](../packer/http/).

| Family | Distributions | Its files |
|---|---|---|
| Debian | Debian, Ubuntu | `roles/*/vars/Debian.yml`, `packer/http/debian13-preseed.cfg`, `packer/http/ubuntu26-cloud-init/` |
| RedHat | Rocky Linux, AlmaLinux | `roles/*/vars/RedHat.yml`, `packer/http/rocky10-ks.cfg` |
| Suse | openSUSE Leap | `roles/*/vars/Suse.yml`, `packer/http/opensuse16-agama.jsonnet` |

The rest are tasks that branch on the family where a variable is not enough (a SELinux policy, an AppArmor profile): about 300 lines in shared task files. A change to one of those is reviewed by every family it touches. When you write new code, put what differs in the family's `vars/` file whenever a variable can carry it; branch in a task only for steps that exist on one family alone.

## Adopting a distribution

You can look after one distribution and ignore the others: review changes to its files, run its tests before a change is merged, and answer its issues (labelled `distro:debian`, `distro:ubuntu`, `distro:rocky`, `distro:alma` or `distro:opensuse`). To adopt one, open an issue saying which, and you are added to the table above. Once the project's home is chosen, maintainers are also named in a `CODEOWNERS` file, so the forge asks them to review every change to their family's files.

The most useful work for a Tier 2 distribution is moving it to Tier 1: a container image that runs systemd for Molecule (openSUSE), or its own Molecule platform (AlmaLinux). For Ubuntu, adding it to more Molecule scenarios.

## Adding a distribution or a release

A new release of a supported distribution (Debian 14, say) and a new distribution both need, in one change:

1. The release check's `_supported_releases` in [playbook.yml](../playbook.yml), and the tables in the [README](../README.md#requirements) and on this page.
2. For a new family: `vars/<Family>.yml` in every role that has one, and its branches in the shared tasks.
3. A Molecule platform, if a test container exists for it, and a VM for the [kernel tests](../tests/kernel/README.md).
4. A golden image answer file in `packer/http/`, if images are built for it.
5. The compliance scans, in `roles/security_scanning/vars/<Family>.yml`: cinc-auditor's platform name for the release, and its SCAP Security Guide content in `security_scanning_openscap_datastreams` if the distribution ships one for it ([Compliance](compliance.md#openscap)). Then scan a VM, and waive with a reason whatever the release does differently by design.
6. A [CHANGELOG.md](../CHANGELOG.md) entry.

## Retiring a distribution

A distribution is retired when its vendor's free security updates end (the Support EOL date in the [README](../README.md#requirements)), or when it has had no maintainer and failing tests for six months. Retiring takes two steps:

1. **Announce it.** It moves to the Retiring tier, and a ⚠️ CHANGELOG entry gives the removal date (at least six months ahead, or the vendor's end of life if that is sooner) and how to move a host to another distribution: rebuild it from a golden image and restore its data from backup.
2. **Remove it**, on that date: from the release check (a host on it then stops at the check, which explains how to rebuild, unless `unsupported_distro_enabled: true`), the tables, Molecule, the kernel tests and `packer/http/`; and, when it was the last of its family, the family's `vars/` files and task branches. A ⚠️ CHANGELOG entry records it.
