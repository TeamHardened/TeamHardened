# Role: wazuh_agent

![Layer: detection](../../docs/diagrams/layer-detection.svg)

## In one sentence

The Wazuh agent sends this server's security logs, file changes and software inventory to a Wazuh manager on another machine, which correlates them across all your servers and keeps the evidence where an intruder on this one cannot erase it.

**Assumes:** a Wazuh manager, deployed from [samples/wazuh-server](../../samples/wazuh-server/README.md) on its own server. **Builds on:** [logging](../logging/README.md) and [auditd](../auditd/README.md), whose logs it reads, and the [firewall](../firewall/README.md), which opens its two ports under egress filtering. Off by default (`wazuh_agent_enabled`). Not on openSUSE, which Wazuh publishes no repository for.

## Concepts

### One place to look, off the host

<details>
<summary>What the Wazuh agent sends, and to whom</summary>

On this server the Wazuh agent collects three things: logs (SSH, sudo, packages, kernel, syslog and auditd), file integrity changes (system configuration and binaries, with SSH, sudo and PAM files reported at once), and a weekly inventory of packages, ports and processes. The agent only collects and sends; active response is off, so it takes no orders from the manager. First it enrolls with the manager on port 1515 over TLS: it checks the manager's certificate first and only then sends the enrollment password. Then it sends its events on port 1514, encrypted with the key it received. The manager runs on its own server (samples/wazuh-server), correlates every host, matches CVEs against the inventory, and keeps the evidence off this host. Through a Tailscale or WireGuard address the manager is never on the internet; egress filtering opens ports 1514 and 1515 to it.

</details>

![What the Wazuh agent sends, and to whom](diagrams/agent.svg)

Each server already logs logins, sudo, package changes and audit events, and the other detection roles watch it in their own way. The agent forwards all of it to the **manager**, which runs Wazuh's rules across every server at once: ten servers each seeing two failed logins from one address is one attack, not twenty unrelated lines. Everything arrives at the manager within seconds, so an intruder who deletes the logs here has not deleted the evidence.

### File integrity and inventory

The agent also checks system files: configuration in `/etc` and the programs in `/usr/bin`, `/usr/sbin` and `/boot`, every 12 hours, and the files that grant access (SSH, sudo, PAM) the moment they change. It sends a weekly **inventory** of installed packages, open ports and processes, which the manager compares with published vulnerabilities.

### Trusting the manager

An agent sends everything to whatever it believes is its manager. Before it receives the key that encrypts its events, it **enrolls**: it connects to the manager's enrollment service over TLS and presents a shared password. Before sending the password, the agent checks the manager's certificate against a copy you give it, and checks that the certificate names the address it connected to, as a browser does. So someone on the network path cannot pose as the manager, collect the password and receive the server's events. The manager in turn accepts only agents that know the password.

## How this project hardens it

### Security threats addressed

| Threat | Mitigation in the code |
|---|---|
| Evidence deleted on a compromised host | [the logs sent to the manager](templates/ossec.conf.j2#L158 "§doc wazuh.logs") as they are written |
| A changed system file or new access rule | [file integrity monitoring](templates/ossec.conf.j2#L54 "§doc wazuh.fim"), [and on Kubernetes nodes the cluster's credentials](templates/ossec.conf.j2#L77 "§doc wazuh.fim-k8s") |
| A known vulnerability in an installed package | [the inventory](templates/ossec.conf.j2#L139 "§doc wazuh.inventory"), matched by the manager |
| Someone posing as the manager | [its certificate pinned](tasks/configure.yml#L13 "§doc wazuh.manager-cert"), and [required](tasks/main.yml#L53 "§doc wazuh.ca-required") |
| A rogue agent enrolling | [the enrollment password](tasks/configure.yml#L72 "§doc wazuh.password"), which the manager [must require](../../samples/wazuh-server/README.md) |
| The manager running commands on this server | [active response off](templates/ossec.conf.j2#L125 "§doc wazuh.active-response") |
| An agent cut off by egress filtering | [its two ports opened to the manager](../firewall/tasks/egress.yml#L371 "§doc firewall.egress-wazuh") |
| An agent newer than the manager going silent | [the agent pinned to the manager's version](tasks/install.yml#L207 "§doc wazuh.version") |
| A tampered Wazuh package | [the signing key checked](tasks/install.yml#L98 "§doc wazuh.key") against [a pinned fingerprint](vars/Debian.yml#L17 "§doc wazuh.fingerprint") |

### Security measures in detail

<details id="wazuh-hids-agent-enrollment">
<summary><strong>Enrollment with a verified manager</strong></summary>

> **The agent enrolls only with a manager whose certificate matches `wazuh_manager_ca_cert`, and only with the password.**
>
> At its first start the agent connects to the manager's authd (port 1515) over TLS, checks the certificate against `/var/ossec/etc/manager-ca.pem` and that it names `wazuh_manager_host`, then sends the password from `authd.pass` and receives its ID and key (`client.keys`). Later starts reuse the key. The certificate the manager makes for itself names only its container's host name, so the manager needs one made for its address ([step 6](../../samples/wazuh-server/README.md)). The role stops before changing anything when the certificate is missing or does not name `wazuh_manager_host`; otherwise the agent would only log "Unable to verify server certificate" and retry forever.
>
> **Configurable:** `wazuh_manager_host`, `wazuh_manager_ca_cert`, `vault_wazuh_agent_enrollment_password`, `wazuh_agent_groups`. **In the code:** [the enrollment settings](templates/ossec.conf.j2#L7 "§doc wazuh.enrollment"), [the certificate](tasks/configure.yml#L13 "§doc wazuh.manager-cert"), [the password](tasks/configure.yml#L72 "§doc wazuh.password").

</details>

<details id="centralized-authentication-and-audit-log-forwarding">
<summary><strong>Logs forwarded as they are written</strong></summary>

> **Authentication, package, kernel, system and audit logs go to the manager.**
>
> The agent reads `auth.log` (`secure` on RHEL), the package manager's log, `kern.log`, `syslog` (`messages`) and `/var/log/audit/audit.log`, written by the logging and auditd roles, and sends each line to the manager encrypted with its key (port 1514).
>
> **In the code:** [the log sources](templates/ossec.conf.j2#L158 "§doc wazuh.logs").

</details>

<details id="wazuh-realtime-file-integrity-monitoring">
<summary><strong>File integrity monitoring</strong></summary>

> **System files are checked every 12 hours; SSH, sudo and PAM files are reported the moment they change.**
>
> Hashes of `/etc`, `/usr/bin`, `/usr/sbin`, `/bin`, `/sbin` and `/boot` are compared on each scan. `/etc/ssh`, `/etc/sudoers`, `/etc/sudoers.d` and `/etc/pam.d` are watched in real time, because a change there grants access. On Kubernetes nodes, the cluster's certificates and kubeconfigs, the kubelet's certificate and containerd's configuration are watched in real time too.
>
> **Configurable:** `wazuh_fim_extra_dirs`. **In the code:** [the scans](templates/ossec.conf.j2#L54 "§doc wazuh.fim"), [Kubernetes nodes](templates/ossec.conf.j2#L77 "§doc wazuh.fim-k8s").

</details>

<details id="inventory">
<summary><strong>Software inventory</strong></summary>

> **Weekly, and at each start: hardware, the operating system, packages, network, listening ports and processes.**
>
> The manager matches the packages against published vulnerabilities, across every server, alongside this project's own [CVE scan](../sbom_scan/README.md).
>
> **In the code:** [the inventory](templates/ossec.conf.j2#L139 "§doc wazuh.inventory").

</details>

<details id="active-response-disabled-by-default">
<summary><strong>Active response off</strong></summary>

> **The manager cannot make this agent block addresses or run commands.**
>
> A rule firing on a false positive, or a manager in the wrong hands, could otherwise lock out administrators or run commands as root on every server. Blocking is left to CrowdSec and fail2ban, which act on this server's own evidence.
>
> **In the code:** [active response](templates/ossec.conf.j2#L125 "§doc wazuh.active-response").

</details>

<details id="egress">
<summary><strong>Through egress filtering</strong></summary>

> **With `firewall_egress_enabled`, the firewall role opens TCP 1514 and 1515 to the manager.**
>
> Scoped to the manager when `wazuh_manager_host` is an IP address; a host name cannot be a firewall destination, so the ports are then open to any address.
>
> **In the code:** [the egress rules](../firewall/tasks/egress.yml#L371 "§doc firewall.egress-wazuh").

</details>

<details id="version-pinned">
<summary><strong>The agent pinned to the manager's version</strong></summary>

> **The agent is always installed at exactly `wazuh_agent_version`, and held.**
>
> Wazuh managers accept agents of their own version or older, never newer, so an agent that upgraded itself ahead of the manager would stop reporting. A weekly email says when a newer agent exists; upgrade the manager first ([Upgrading](#upgrading)).
>
> **Configurable:** `wazuh_agent_version`. **In the code:** [the pin](tasks/install.yml#L207 "§doc wazuh.version").

</details>

<details id="repository-signing-key-verification">
<summary><strong>Repository signing key verification</strong></summary>

> **The play stops before installing the agent if the downloaded signing key does not match the pinned fingerprint.**
>
> Whoever could swap the key during download could push packages that install as root. The role checks the key's fingerprint against the one pinned in `vars/`, and only then installs it and adds the repository. If the key is rotated, the play stops with `SECURITY CHECK FAILED`: confirm the new fingerprint with Wazuh (never from the error), then update `wazuh_agent_wazuh_gpg_fingerprints`.
>
> **In the code:** [the check](tasks/install.yml#L98 "§doc wazuh.key"), [the pin](vars/Debian.yml#L17 "§doc wazuh.fingerprint"), [RHEL](vars/RedHat.yml#L18 "§doc wazuh.fingerprint-rpm").

</details>

## On your runtime

The agent watches the server itself, so it works the same with Podman, Docker or Kubernetes. On Kubernetes nodes it also watches the cluster's credential files.

## Check it yourself

1. **The agent runs and has its key** (on the server):

   ```bash
   systemctl is-active wazuh-agent
   sudo grep -c . /var/ossec/etc/client.keys
   ```

   `active`, and `1`.

2. **It enrolled with the verified manager:**

   ```bash
   sudo grep -E "manager's certificate|server certificate|Connected to the server" /var/ossec/logs/ossec.log | tail -5
   ```

   `Verifying manager's certificate`, then `Connected to the server`. `Unable to verify server certificate` means the manager presented another certificate, or one that does not name `wazuh_manager_host`.

3. **The manager sees it** (on the manager):

   ```bash
   docker exec wazuh-manager /var/ossec/bin/agent_control -l
   ```

   This server's name with `Active`.

4. **With egress filtering, its two ports are open to the manager:**

   ```bash
   sudo ufw show added | grep 'Wazuh agent'
   ```

## Running it

### Enabling

1. Deploy the manager ([samples/wazuh-server](../../samples/wazuh-server/README.md)), including requiring the enrollment password.
2. Set [`wazuh_agent_enabled: true`](../common/defaults/main/detection.yml#L65 "§doc wazuh.enable-setting"), `wazuh_manager_host` (a Tailscale or WireGuard address keeps the manager off the internet) and `wazuh_manager_ca_cert`.
3. Add `vault_wazuh_agent_enrollment_password` to `secrets.yml` ([example](../../vault/secrets.yml.example)), the same as on the manager.
4. Run the playbook with `--tags wazuh_agent`.

### Upgrading

Manager first: upgrade it, then set [`wazuh_agent_version`](defaults/main.yml#L20 "§doc wazuh.settings") to its new version and run with `--tags wazuh_agent`; the role releases the hold, upgrades and holds again. If an agent is already newer than the pin, the play stops rather than downgrade it.

### When the manager's certificate or address changes

The manager keeps `sslmanager.cert` in its `wazuh-manager-etc` volume, valid for ten years. Agents that are already enrolled keep working when it changes (they use their key), but no new agent enrolls until `wazuh_manager_ca_cert` holds the new one. A new manager address needs a new certificate that names it ([step 6](../../samples/wazuh-server/README.md)).

### Removing the agent

`wazuh_agent_enabled: false` skips the role but does not uninstall the agent:

```bash
sudo systemctl disable --now wazuh-agent
sudo apt remove wazuh-agent        # dnf remove wazuh-agent on RHEL
docker exec wazuh-manager /var/ossec/bin/manage_agents -r <agent-id>   # on the manager
```

## Where it lives in the code

- **Settings you change:** [on or off, the manager, its certificate](../common/defaults/main/detection.yml#L65 "§doc wazuh.enable-setting"); [ports, version, groups, extra directories](defaults/main.yml#L20 "§doc wazuh.settings"); `vault_wazuh_agent_enrollment_password` (`secrets.yml`).
- **Installation:** [what the role sets up](tasks/main.yml#L2 "§doc wazuh.overview") · [the certificate required](tasks/main.yml#L53 "§doc wazuh.ca-required") · [the key check](tasks/install.yml#L98 "§doc wazuh.key") · [the pin](vars/Debian.yml#L17 "§doc wazuh.fingerprint") · [RHEL](vars/RedHat.yml#L18 "§doc wazuh.fingerprint-rpm") · [the version pin](tasks/install.yml#L207 "§doc wazuh.version")
- **Configuration:** [the manager's certificate](tasks/configure.yml#L13 "§doc wazuh.manager-cert") · [the password](tasks/configure.yml#L72 "§doc wazuh.password") · `templates/ossec.conf.j2`: [enrollment](templates/ossec.conf.j2#L7 "§doc wazuh.enrollment") · [file integrity](templates/ossec.conf.j2#L54 "§doc wazuh.fim") · [Kubernetes nodes](templates/ossec.conf.j2#L77 "§doc wazuh.fim-k8s") · [active response](templates/ossec.conf.j2#L125 "§doc wazuh.active-response") · [inventory](templates/ossec.conf.j2#L139 "§doc wazuh.inventory") · [log sources](templates/ossec.conf.j2#L158 "§doc wazuh.logs")
- **Firewall:** [the egress rules](../firewall/tasks/egress.yml#L371 "§doc firewall.egress-wazuh")
- **Tests:** the [wazuh_agent scenario](../../molecule/README.md#moleculewazuh_agent--enrollment-with-a-real-manager-firewall--wazuh_agent-roles) enrolls two agents with a real manager through egress filtering, and checks the refusals.

## Trade-offs

- **A second system to run.** The manager, its indexer and dashboard need their own server with several gigabytes of memory.
- **Overlap with other roles:** file integrity also comes from AIDE ([security_scanning](../security_scanning/README.md)) and Samhain ([ids](../ids/README.md)), and the CVE match from [sbom_scan](../sbom_scan/README.md). Wazuh adds the cross-server view and the off-host copy.
- **The manager sees everything** this server logs; protect it like the most sensitive server you have.
- **A host-name manager address opens the two ports to any destination** under egress filtering; use an IP address.
- **The manager's certificate must name the address agents use**, and replacing it (or recreating its volume) stops new agents from enrolling until `wazuh_manager_ca_cert` is updated.

## Going further

- [Wazuh documentation 🡽](https://documentation.wazuh.com/): rules, file integrity and vulnerability detection.
- [Agent enrollment 🡽](https://documentation.wazuh.com/current/user-manual/agent/agent-enrollment/index.html): the options behind the certificate and password checks.
- [samples/wazuh-server](../../samples/wazuh-server/README.md): the manager this role enrolls with.
