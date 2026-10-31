# Role: falco

![Layer: detection](../../docs/diagrams/layer-detection.svg)

## In one sentence

Falco watches every program the server runs, as it runs, and reports behaviour that suggests someone is already inside: a shell opened in a container, a read of `/etc/shadow`, a new program dropped into a container and run.

**Assumes:** [logging](../logging/README.md), which receives what Falco reports. **Builds on:** the base role's `host-alert` for the [email digest](#reported-by-email-and-chat), and [webhook](../webhook/README.md) for chat. Off by default (`falco_enabled`). Not on openSUSE, which Falco publishes no repository for.

## Concepts

### Watching system calls

<details>
<summary>What Falco watches and where its reports go</summary>

Programs on the host and in containers make system calls to the same kernel, such as opening a file, starting a program or connecting to an address. An eBPF probe in the kernel copies each call to Falco, whose rules describe what intruders do; it reports warnings and above and never blocks anything. Its default rules are updated weekly by falcoctl. Falco writes each detection to syslog under the program name falco, where chat posts each one; every 15 minutes falco-digest raises the new ones as one alert by email through host-alert. Falco's own start-up and error messages go to the journal. Only lines root sent through syslog as falco count; another account's logger -t falco is ignored.

</details>

![What Falco watches and where its reports go](diagrams/falco.svg)

Every program, inside a container or not, asks the kernel to do things: open a file, start a program, connect to an address. These requests are **system calls**. Falco loads a small **eBPF** program into the kernel that copies each system call to Falco, with the process, its user and, for a container, which one. Because it watches the kernel and not the programs, an attacker cannot hide from it by replacing a tool on the server; only by stopping Falco itself, which root can do.

### Detection after the break-in

The firewall, SSH hardening and the WAF try to keep attackers out. Falco assumes one got in, and looks for what intruders do next: open a shell, read credentials, wipe logs, run a program they brought, escape a container. Its **rules** describe that behaviour; the default rules come from the Falco project and are updated weekly.

### Reports, not blocks

Falco only reports, it never stops anything, so a false alarm costs attention, not an outage. Each detection has a priority from debug to emergency; this project reports warnings and above. Chat gets each one as it happens, and email a digest every 15 minutes, so a burst of detections is one email.

## How this project hardens it

### Security threats addressed

| Threat | Mitigation in the code |
|---|---|
| An intruder acting inside a container or on the host | [Falco's runtime monitoring](tasks/install.yml#L225 "§doc falco.driver") with the default rules |
| A detection nobody reads | [the email digest](templates/falco-digest.sh.j2#L5 "§doc falco.digest"), and chat |
| A forged detection, or real ones lost in Falco's own messages | [only Falco's own syslog lines count](templates/falco-digest.sh.j2#L5 "§doc falco.digest"); [its own messages go elsewhere](templates/falco-host.yaml.j2#L22 "§doc falco.output") |
| Detections drowned in routine events | [warnings and above only](templates/falco-host.yaml.j2#L14 "§doc falco.priority") |
| A Falco that silently does not start | [the package's configuration kept](tasks/configure.yml#L10 "§doc falco.config") |
| A tampered Falco package | [the signing key checked](tasks/install.yml#L86 "§doc falco.key") against [a pinned fingerprint](vars/Debian.yml#L26 "§doc falco.fingerprint") |

### Security measures in detail

<details id="falco-ebpf-runtime-monitoring">
<summary><strong>Runtime monitoring with the modern eBPF probe</strong></summary>

> **Falco runs with the eBPF probe built into its binary: no kernel module, no compiler, no kernel headers.**
>
> The modern eBPF probe needs kernel 5.8 or later, which every supported distribution has, and is loaded by Falco itself as root. The base role's `kernel.unprivileged_bpf_disabled = 1` blocks eBPF for other users only. The default rules (`falco_rules.yaml`, 25 rules) cover shells in containers and for system accounts, reads of sensitive files and searches for private keys, cleared logs and bulk deletions, new programs dropped into a container and run, reverse shells, kernel modules loaded, and container escapes.
>
> **In the code:** [the service](tasks/install.yml#L225 "§doc falco.driver"), [what the role sets up](tasks/main.yml#L2 "§doc falco.overview").

</details>

<details id="container-escape-detection">
<summary><strong>Container escapes</strong></summary>

> **The default rules report the known ways out of a container into the host.**
>
> A process escaping a container gains the host. The rules watch for its steps: writing a cgroup `release_agent` (a classic escape), starting `debugfs` in a privileged container, loading a kernel module, attaching to another process with `ptrace`, and running code from `/dev/shm` or from memory only. More rules, for your own containers, go in `rules.d` (see [Running it](#running-it)).
>
> **In the code:** [the rule files](templates/falco-host.yaml.j2#L37 "§doc falco.rules").

</details>

<details id="package-configuration-kept">
<summary><strong>The package's configuration kept, with an override</strong></summary>

> **This project's settings go in `/etc/falco/config.d/zz-host-hardening.yaml`; the package's `falco.yaml` stays as shipped.**
>
> Falco reads `config.d` after `falco.yaml`, so upgrades bring their new defaults while these settings still apply. Falco 0.41 and later cannot start without the container plugin that the package's own configuration loads: a role that replaced `falco.yaml` would leave Falco stopped, which is why this one never does.
>
> **In the code:** [the configuration](tasks/configure.yml#L10 "§doc falco.config").

</details>

<details id="warnings-and-above">
<summary><strong>Warnings and above only</strong></summary>

> **Only detections at `falco_alert_min_priority` (warning) or higher are reported.**
>
> The package reports from debug, which floods the logs with routine events. Raise it to `error` for a quieter server, or lower it while you tune.
>
> **Configurable:** [`falco_alert_min_priority`](defaults/main.yml#L10 "§doc falco.settings"). **In the code:** [the priority](templates/falco-host.yaml.j2#L14 "§doc falco.priority").

</details>

<details id="reported-by-email-and-chat">
<summary><strong>Reported by email and chat</strong></summary>

> **Falco writes each detection to syslog; chat posts it at once, and `falco-digest.timer` emails the new ones every 15 minutes.**
>
> The digest raises one `host-alert` at the most serious detection's severity, with the detections in the saved report. It counts only entries that root sent through syslog under the name `falco`: journald records the sender's UID from the kernel, so `logger -t falco` from another account adds nothing. Falco's own start-up and error messages go to the journal through standard error instead, so they are not mistaken for detections. Each detection is reported once (the digest keeps its place in the journal).
>
> **Configurable:** `falco_digest_interval_minutes`. **In the code:** [the digest](templates/falco-digest.sh.j2#L5 "§doc falco.digest"), [the output settings](templates/falco-host.yaml.j2#L22 "§doc falco.output").

</details>

<details id="rules">
<summary><strong>Rules kept current, with room for yours</strong></summary>

> **`falcoctl-artifact-follow`, which starts with Falco, updates the default rules weekly; your additions go in `falco_rules.local.yaml` or `rules.d`.**
>
> The follower downloads the newest `falco-rules` 5.x from the Falco project's registry. Files you add there are never overwritten, and `falco_custom_rules` loads more files.
>
> **Configurable:** `falco_custom_rules`. **In the code:** [the rule files](templates/falco-host.yaml.j2#L37 "§doc falco.rules").

</details>

<details id="repository-signing-key-verification">
<summary><strong>Repository signing key verification</strong></summary>

> **The play stops before installing Falco if the downloaded signing key does not match the pinned fingerprint.**
>
> Whoever could swap the key during download could push packages that install as root. The role checks the key's fingerprint, and only then installs it and adds the repository; on RHEL the repository is written by the role, not downloaded as a `.repo` file, which would itself be unverified.
>
> | Family | Pinned fingerprint | Key |
> |---|---|---|
> | Debian / Ubuntu, RHEL | `478B 2FBB C75F 4237 B731 DA43 6510 6822 B35B 1B1F` | Falcosecurity Package Signing, expires 2028-12-10 |
>
> If the key is rotated, the play stops with `SECURITY CHECK FAILED`: inspect it with `gpg --show-keys /var/cache/repo-signing-keys/falco.asc`, confirm it against [Falco's package docs 🡽](https://falco.org/docs/setup/packages/) (never from the error), then update `falco_gpg_fingerprints`.
>
> **In the code:** [the check](tasks/install.yml#L86 "§doc falco.key"), [the pin](vars/Debian.yml#L26 "§doc falco.fingerprint").

</details>

## On your runtime

<details>
<summary><strong>Podman</strong> (default) — the system calls, container names not verified</summary>

Rootless containers' system calls go through the same kernel, so Falco sees them. Whether a detection names the container and its image depends on Falco's container plugin finding each project account's own Podman socket; that is not verified in this project.

</details>

<details>
<summary><strong>Docker</strong> — the system calls, with container names</summary>

Falco's container plugin reads container names and images from Docker. Like everything Falco does here, not covered by the tests (see [Trade-offs](#trade-offs)).

</details>

<details>
<summary><strong>Kubernetes</strong> — the node's system calls</summary>

On a Kubernetes node Falco sees every pod on it. On openSUSE nodes, which this role skips, the Falco Helm chart is the alternative.

</details>

## Check it yourself

These commands only read.

1. **Falco runs, and accepts its configuration:**

   ```bash
   systemctl is-active falco-modern-bpf
   sudo falco -c /etc/falco/falco.yaml --dry-run 2>&1 | grep -E 'schema validation|Error'
   ```

   `active`, and `schema validation: ok` for `zz-host-hardening.yaml`, `falco.yaml` and `falco_rules.yaml`. (`--dry-run` loads the configuration and the rules and stops before watching anything.)

2. **What Falco reported today:**

   ```bash
   sudo journalctl -t falco _UID=0 _TRANSPORT=syslog --since today --no-pager
   ```

   One line per detection, starting with its priority.

3. **The digest is scheduled:**

   ```bash
   systemctl list-timers falco-digest.timer --no-pager
   ```

4. **Falco's own messages:**

   ```bash
   sudo journalctl -u falco-modern-bpf -n 20 --no-pager
   ```

## Running it

### Silencing a false alarm

Add an exception to `/etc/falco/falco_rules.local.yaml` (or a file in `/etc/falco/rules.d`), for example for a trusted image:

```yaml
- rule: Terminal shell in container
  exceptions:
    - name: trusted_image
      fields: [container.image.repository]
      values: [[registry.example.com/maintenance]]
  override:
    exceptions: append
```

Check it with `sudo falco -c /etc/falco/falco.yaml --dry-run`, then `sudo systemctl restart falco-modern-bpf`. See [adding exceptions 🡽](https://falco.org/docs/concepts/rules/exceptions/).

### Removing Falco

`falco_enabled: false` stops managing it but does not uninstall it:

```bash
sudo systemctl disable --now falco-modern-bpf falco-digest.timer
sudo apt remove falco      # dnf remove falco on RHEL
sudo rm /etc/apt/sources.list.d/falco.sources /etc/vendor-packages.d/falco.list   # /etc/yum.repos.d/falcosecurity-rpm.repo on RHEL
sudo rm /etc/systemd/system/falco-digest.{service,timer}
```

### Package updates

Falco comes from its project's own repository, which distribution updates never touch, so it is kept current by the base role's [vendor package updates](../base/README.md#vendor-package-updates) (`vendor_packages_update_policy`).

## Where it lives in the code

- **Settings you change:** [on or off](../common/defaults/main/detection.yml#L41 "§doc falco.enable-setting"); [priority, digest and rule files](defaults/main.yml#L10 "§doc falco.settings").
- **Installation**, `tasks/install.yml`: [what the role sets up](tasks/main.yml#L2 "§doc falco.overview") · [the key check](tasks/install.yml#L86 "§doc falco.key") · [the pin](vars/Debian.yml#L26 "§doc falco.fingerprint") · [the service](tasks/install.yml#L225 "§doc falco.driver")
- **Configuration:** [the package's file kept, the override](tasks/configure.yml#L10 "§doc falco.config") · [priority](templates/falco-host.yaml.j2#L14 "§doc falco.priority") · [output](templates/falco-host.yaml.j2#L22 "§doc falco.output") · [rule files](templates/falco-host.yaml.j2#L37 "§doc falco.rules")
- **Reporting:** [the digest](templates/falco-digest.sh.j2#L5 "§doc falco.digest")
- **Tests:** the [ids scenario](../../molecule/README.md#moleculeids--the-ids-role-suricata-samhain-fail2ban-and-the-falco-digest) installs the role with a stand-in for Falco's unit, checks the configuration with `falco --dry-run`, the restore of the package's file, and the digest.

## Trade-offs

- **Falco itself is not tested here.** Its probe loads into the kernel, which test containers share with the machine running them, so the tests check its installation, configuration and digest, but never a real detection.
- **Container names on rootless Podman are not verified** (see [On your runtime](#on-your-runtime)).
- **Rules update weekly from the Falco project, without a cooldown or a pin.** That brings new detections quickly; a bad rules release could also silence some until it is fixed. Mask `falcoctl-artifact-follow.service` to take rules from the package only.
- **Falco only reports.** Responding is up to you; the digest tells you within 15 minutes.
- **Root can stop it**, like any monitor on the same machine; the [remote collector](../logging/README.md) keeps what was already reported.
- **Some CPU and memory** on busy servers, for copying every system call.

## Going further

- [Falco documentation 🡽](https://falco.org/docs/): rules, fields and outputs.
- [Falco rules 🡽](https://github.com/falcosecurity/rules): the default rules and what each detects.
- The [ids](../ids/README.md) role: network and file-integrity detection, which complement it.
