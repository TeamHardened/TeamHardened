# Role: wazuh_agent

Installs and enrolls the [Wazuh 🡽](https://wazuh.com/) HIDS/SIEM agent on every provisioned host. The agent streams security events to a central Wazuh manager, which correlates events across all hosts, runs detection rules, and stores findings in an OpenSearch-based indexer.

For the Wazuh server itself (Manager + Indexer + Dashboard), see [docs/wazuh-server/](../../docs/wazuh-server/).

---

## Threat model

| Threat | How Wazuh addresses it |
|--------|----------------------|
| **Post-compromise evidence** | Streams logs and FIM events off-host in real time — an attacker who compromises a host cannot destroy evidence by deleting local logs |
| **Unauthorised file changes** | File Integrity Monitoring (FIM) detects modifications to system binaries, configs, SSH keys, and sudo rules within seconds (realtime inotify) |
| **Lateral movement** | Authentication events (SSH, sudo, su, PAM failures) are correlated across all hosts — a credential stuffing run that hits 10 servers appears as a single pattern |
| **Vulnerability exposure** | Syscollector inventories installed packages; the manager cross-references against a CVE database and alerts on vulnerable versions |
| **Compliance** | Built-in rule sets for PCI DSS, GDPR, NIST 800-53, CIS — findings map to requirement IDs in the dashboard |

### How Wazuh compares to other roles in this playbook

| Tool | Layer | What it sees |
|------|-------|-------------|
| **fail2ban** (`roles/ids`) | Prevention | Auth log thresholds → ban IPs |
| **CrowdSec** (`roles/crowdsec`) | Prevention | Multi-source heuristics → ban IPs |
| **auditd** (`roles/auditd`) | Detection | Syscall-level audit trail (local) |
| **Falco** (`roles/falco`) | Detection | eBPF runtime events inside containers |
| **Wazuh agent** (this role) | Detection + Correlation | All of the above, forwarded to a SIEM for cross-host analysis and long-term retention |

Wazuh complements, not replaces, the other tools. Run all of them simultaneously.

---

## Prerequisites

- A running Wazuh manager — deploy the server stack from [docs/wazuh-server/](../../docs/wazuh-server/) on a host in the `[monitoring_server]` or `[log_server]` inventory group.
- Network connectivity from each provisioned host to the manager on ports **1514/tcp** (agent communication) and **1515/tcp** (enrollment). Using a Tailscale or WireGuard IP is strongly recommended — traffic is encrypted end-to-end and the manager is never reachable from the public internet.

---

## Enabling

In `group_vars/all/features.yml`:

```yaml
wazuh_agent_enabled: true
wazuh_manager_host: "100.x.x.x"   # Tailscale or WireGuard IP of your Wazuh server
```

Add the enrollment password to `vault/secrets.yml`:

```bash
ansible-vault edit vault/secrets.yml
```

```yaml
vault_wazuh_agent_enrollment_password: "your-strong-random-password"
```

The same password must be set on the Wazuh manager — see [docs/wazuh-server/README.md](../../docs/wazuh-server/README.md#setup).

Run the playbook:

```bash
ansible-playbook playbook.yml --tags wazuh_agent --ask-vault-pass
```

---

## Variables

### features.yml

| Variable | Default | Description |
|----------|---------|-------------|
| `wazuh_agent_enabled` | `false` | Master toggle — enables this role |
| `wazuh_manager_host` | `""` | **Required.** IP or hostname of the Wazuh manager. Tailscale/WireGuard IP strongly recommended |

### advanced.yml

| Variable | Default | Description |
|----------|---------|-------------|
| `wazuh_manager_port` | `1514` | Agent-manager communication port (TCP) |
| `wazuh_manager_enrollment_port` | `1515` | authd enrollment port (TCP) — must be reachable on first run |
| `wazuh_agent_groups` | `[]` | Wazuh agent groups for policy classification. Groups are created on the manager and control which `shared/agent.conf` policies are pushed to this host. Example: `["linux", "web-server"]` |
| `wazuh_fim_extra_dirs` | `[]` | Additional filesystem paths to monitor with FIM. Example: `["/opt/myapp", "/srv/data"]` |

### vault/secrets.yml

| Variable | Description |
|----------|-------------|
| `vault_wazuh_agent_enrollment_password` | Pre-shared password for agent auto-enrollment via authd. Must match the password set on the manager. Generate with: `openssl rand -base64 32` |

---

## How enrollment works

On first start after this role runs:

1. The agent reads `wazuh_manager_host` and `authd.pass` from `/var/ossec/etc/`
2. Connects to port **1515** on the manager (authd)
3. Authenticates with the enrollment password
4. Receives a unique **agent ID** and **shared secret key** (stored in `/var/ossec/etc/client.keys`)
5. Connects to port **1514** and begins streaming events encrypted with the shared key

Subsequent playbook runs are idempotent — an already-enrolled agent retains its ID and key. Re-enrollment only happens if `client.keys` is deleted or the agent is removed from the manager.

---

## Verification

```bash
# Check agent status on the managed host
sudo /var/ossec/bin/wazuh-control status

# Check enrollment and connection state
sudo /var/ossec/bin/agent_control -i 001   # replace 001 with this agent's ID

# Tail the agent log
sudo tail -f /var/ossec/logs/ossec.log

# On the manager (via docs/wazuh-server/ stack):
docker exec -it wazuh-manager /var/ossec/bin/agent_control -l   # list all agents
docker exec -it wazuh-manager /var/ossec/bin/agent_control -i   # agent info
```

A healthy agent shows `Status: Active` in the manager's agent list.

---

## Supported distributions

| Distribution | Support |
|---|---|
| Debian 12 "Bookworm" | Supported — official apt repository |
| Ubuntu Server 26.04 LTS | Supported — official apt repository |
| Rocky Linux 9.5 / AlmaLinux 9.5 | Supported — official dnf/yum repository |
| openSUSE Leap 16.0 | **Not supported** — no official zypper repository. See `vars/Suse.yml` for details |

---

## SELinux / AppArmor notes

**SELinux (RHEL/Rocky/AlmaLinux):** The Wazuh agent package ships with an SELinux policy module that is installed automatically. If you see AVC denials after installation, check:

```bash
ausearch -m avc -ts recent | grep wazuh
```

The most common cause is a non-standard audit log path. File a note in `host_vars/<hostname>.yml` and override `wazuh_agent_wazuh_auth_log` / `wazuh_agent_wazuh_package_log` if needed.

**AppArmor (Debian/Ubuntu):** No AppArmor profile is shipped by the Wazuh agent package — it runs unconfined by default. This is consistent with the posture of other tools in this playbook (fail2ban, CrowdSec) that require broad read access to system logs and `/proc`.

---

## Removal

```bash
# Disable and remove the agent
ansible-playbook playbook.yml --tags wazuh_agent -e wazuh_agent_enabled=false

# Or manually on the host:
sudo systemctl stop wazuh-agent && sudo apt remove wazuh-agent  # Debian
sudo systemctl stop wazuh-agent && sudo dnf remove wazuh-agent  # RHEL

# Remove the agent from the manager:
docker exec -it wazuh-manager /var/ossec/bin/manage_agents -r <agent-id>
```

## Security measures in detail

### Wazuh HIDS agent enrollment

**Connects each host to a central Wazuh manager for cross-host security event correlation and centralized log retention.**

Wazuh is an open-source host-based intrusion detection system (HIDS) and SIEM agent. Each managed host runs a lightweight agent that enrolls with the manager automatically on first start using a pre-shared enrollment password. The manager correlates events across all connected hosts — detecting lateral movement patterns (a brute-force attempt against host A followed by a successful login to host B from the same IP) that per-host tools miss.

[Read more 🡽](https://documentation.wazuh.com/)

### Wazuh realtime file integrity monitoring

**Watches high-value directories with inotify for instant alerts on changes, without waiting for the next scheduled scan.**

The Wazuh agent's FIM module watches `/etc/ssh`, `/etc/sudoers.d`, `/etc/pam.d`, and `/etc/sudoers` with realtime inotify monitoring — any write to these paths fires an alert to the manager within seconds, independent of the 12-hour full scan cycle. On Kubernetes nodes, `/etc/kubernetes/`, `/var/lib/kubelet/pki/`, and `/etc/containerd/` are added as realtime targets because certificate or kubeconfig changes are cluster-level security events that demand immediate attention.

[Read more 🡽](https://documentation.wazuh.com/)

### Centralized authentication and audit log forwarding

**Streams SSH, sudo, PAM, and auditd events to the Wazuh manager for long-term retention and compliance reporting.**

Local logs can be deleted by an attacker with root access. Wazuh forwards authentication events, sudo logs, PAM events, and auditd records to the central manager in real time. The manager stores them independently of the source host — even a fully-compromised and wiped host leaves its security events in the manager's database. This satisfies the "log integrity" requirement of PCI-DSS 10.5 and similar frameworks.

[Read more 🡽](https://documentation.wazuh.com/)

### Active response disabled by default

**Automated remediation is off to prevent false positives from locking out administrators.**

Wazuh's active response feature can automatically block IPs, kill processes, or run scripts in response to detected threats. This is disabled by default because a misconfigured rule or a false positive during a legitimate maintenance window can lock administrators out of their own servers. CrowdSec and fail2ban (always-on roles) handle automated blocking. Active response can be enabled selectively once you have tuned the Wazuh ruleset for your environment.

[Read more 🡽](https://documentation.wazuh.com/)
