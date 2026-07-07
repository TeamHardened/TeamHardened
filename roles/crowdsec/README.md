# Role: crowdsec

CrowdSec is a collaborative intrusion prevention system. Each local agent runs behavioural detection scenarios against log sources and bans attacking IPs via a firewall bouncer. Optionally, agents share threat intelligence via CrowdSec's hosted network — giving each agent access to a community blocklist of known attackers (this optional cloud component is proprietary SaaS; see [NON_FOSS.md](../../NON_FOSS.md)).

## Threat model

This role addresses three attack classes:

| Threat | How CrowdSec mitigates it |
|---|---|
| SSH credential stuffing / brute force | `crowdsecurity/sshd` scenarios count failed auth attempts and ban source IPs at the firewall level — faster and cheaper than PAM-level blocks |
| Port scanning / reconnaissance | `crowdsecurity/iptables` collection reads UFW DROP log lines and identifies scan patterns (TCP SYN sweep, UDP probe, XMAS scan) |
| HTTP exploitation (BunkerWeb) | `crowdsecurity/nginx` + `crowdsecurity/http-cve` collections detect path traversal, login brute-force, and CVE exploitation attempts in nginx access logs |

**Layering with fail2ban** (`roles/ids`): fail2ban and CrowdSec are complementary. fail2ban uses simple threshold counting; CrowdSec uses multi-source, multi-scenario behavioural heuristics. Running both in parallel costs almost nothing and provides defence-in-depth: CrowdSec's decisions (iptables bans via the bouncer) are entirely independent from fail2ban's bans.

## How it works

```
Log files (sshd auth, kern UFW, nginx)
   ↓
crowdsec engine — runs detection scenarios
   ↓
LAPI (127.0.0.1:8080) — stores decisions in local DB
   ↓
crowdsec-firewall-bouncer — adds/removes iptables DROP rules
   ↓
iptables (via CROWDSEC_CHAIN_INPUT) — drops packets from banned IPs
   ↓
crowdsec-digest.timer — polls cscli decisions every N minutes,
   logs summary via logger -t crowdsec → webhook filter → Slack/Discord
```

The firewall bouncer inserts its `CROWDSEC_CHAIN_INPUT` chain ahead of UFW's chains. Banned IPs are dropped before any UFW ACCEPT rule is evaluated — packets never reach the service.

## Prerequisites

- Debian 12, Ubuntu 26.04 LTS, Rocky/AlmaLinux 9: fully supported.
- openSUSE Leap: **not supported** — CrowdSec does not publish an official zypper repository. The role emits a warning and skips installation.
- UFW firewall role must have run before CrowdSec (`roles/firewall` is always in the play and runs earlier).

## Enabling

In [group_vars/all/features.yml](../../group_vars/all/features.yml):

```yaml
crowdsec_enabled: true
```

That's all for local-only operation. The local agent bans IPs that attack *this* server based on locally observed behaviour.

### Optional: community blocklist (CrowdSec Console)

To also pre-ban IPs reported by the global CrowdSec network (proprietary SaaS — see [NON_FOSS.md](../../NON_FOSS.md)):

1. Register free at <https://app.crowdsec.net/> 🡽
2. Go to Security Engines → Add Security Engine → copy the enrollment key
3. Add to `vault/secrets.yml` (see [vault/secrets.yml.example](../../vault/secrets.yml.example)):
   ```yaml
   vault_crowdsec_enroll_key: "YOUR_ENROLLMENT_KEY"
   ```
4. In `features.yml`:
   ```yaml
   crowdsec_enroll: true
   ```

## Variables

All variables live in [group_vars/all/](../../group_vars/all/).

### features.yml

| Variable | Default | Description |
|---|---|---|
| `crowdsec_enabled` | `false` | Install and configure CrowdSec |
| `crowdsec_enroll` | `false` | Enroll with CrowdSec Console (community blocklist + dashboard) |

### advanced.yml

| Variable | Default | Description |
|---|---|---|
| `crowdsec_digest_interval_minutes` | `60` | How often the digest timer checks for new bans and emits a syslog line |
| `crowdsec_extra_collections` | `[]` | Additional `cscli collections install` targets (e.g. `crowdsecurity/postfix`) |

## Verification

After running the playbook with `crowdsec_enabled: true`:

```bash
# Check engine is running
sudo systemctl status crowdsec

# Check bouncer is running and connected to LAPI
sudo systemctl status crowdsec-firewall-bouncer

# List installed collections
sudo cscli collections list

# Show current bans
sudo cscli decisions list

# Show recent alerts (detection events before banning)
sudo cscli alerts list

# Verify bouncer's iptables chain
sudo iptables -L CROWDSEC_CHAIN_INPUT -n --line-numbers

# Check digest timer
sudo systemctl list-timers crowdsec-digest.timer
```

## Removal

```bash
# Remove packages (ban decisions are lifted when the bouncer stops)
sudo apt remove crowdsec crowdsec-firewall-bouncer-iptables   # Debian/Ubuntu
sudo dnf remove crowdsec crowdsec-firewall-bouncer-iptables   # RHEL

# Remove repository
sudo rm /etc/apt/sources.list.d/crowdsec.list                 # Debian/Ubuntu
sudo rm /etc/yum.repos.d/crowdsec.repo                        # RHEL

# Remove digest timer
sudo systemctl disable --now crowdsec-digest.timer
sudo rm /etc/systemd/system/crowdsec-digest.{service,timer}
```

## SELinux / AppArmor

CrowdSec's packages do not ship dedicated SELinux or AppArmor policy modules. On RHEL/Rocky/AlmaLinux with SELinux enforcing (the default), the engine and bouncer run as root and are treated as unconfined processes under the `targeted` policy — consistent with how fail2ban operates in this playbook.

If SELinux AVC denials appear in `/var/log/audit/audit.log`, inspect them with:

```bash
sudo ausearch -m avc -ts recent | audit2why
```

And generate a local allow-module if needed:

```bash
sudo ausearch -m avc -ts recent | audit2allow -M crowdsec-local
sudo semodule -i crowdsec-local.pp
```

The LAPI binds to `127.0.0.1:8080` (loopback only). Port 8080 is included in SELinux's `http_port_t` set by default, so no `semanage port` command is needed.

## Security measures in detail

### CrowdSec collaborative IDS with firewall bouncer

**Detects behavioral attack patterns and enforces bans at the firewall level, with optional community threat-intel feed.**

CrowdSec is a modern successor to fail2ban that watches multiple log sources simultaneously (SSH auth, web access, iptables drops) and uses behavioral heuristics rather than simple threshold counting — it can detect a distributed brute-force attack that stays below per-IP thresholds by correlating patterns across sources. The firewall bouncer enforces detected-attacker IPs as iptables DROP rules. Optional enrollment in the CrowdSec Console pre-bans IPs already known to the community before they probe your server.

[Read more 🡽](https://docs.crowdsec.net/)
