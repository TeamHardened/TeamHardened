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

- Debian 13, Ubuntu 26.04 LTS, Rocky/AlmaLinux 10: fully supported (from CrowdSec's release-independent `any` / `rpm_any` repositories).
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
sudo rm /etc/apt/sources.list.d/crowdsec.sources              # Debian/Ubuntu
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

## Package updates

CrowdSec (`crowdsec` and `crowdsec-firewall-bouncer-iptables`) is installed from CrowdSec's own repository, which the distro's automatic security updates never touch. The role therefore registers both packages in `/etc/vendor-packages.d/crowdsec.list` , and the base role's [vendor package update mechanism](../base/README.md#10-vendor-package-updates) keeps them patched according to `vendor_packages_update_policy` : by default (`auto`) they are upgraded daily and you get an email listing `old → new`; with `pinned` they are installed at the exact version in `vendor_package_versions` , held, and a weekly email tells you when a newer release exists. The linked section explains how to pin a fleet and how to bump a pin.

## Security measures in detail

### Repository signing key verification

**Pins the fingerprint of CrowdSec's package signing key (hosted on packagecloud.io) and stops the play if the downloaded key does not match.**

Every package from the CrowdSec repository is trusted because it is signed with CrowdSec's GPG key. Downloading that key and trusting whatever arrives ("trust on first download") means anyone who can tamper with the download (a compromised web server or CDN, a DNS hijack, a TLS-intercepting proxy) could substitute their own key and push malicious packages that install as root. This role downloads the key to `/var/cache/repo-signing-keys/crowdsec.asc` , checks that its primary-key fingerprint(s) exactly match `crowdsec_gpg_fingerprints` in `vars/<Family>.yml` , and only then installs it (the apt keyring at `/usr/share/keyrings/crowdsec-archive-keyring.gpg` , or `/etc/pki/rpm-gpg/RPM-GPG-KEY-crowdsec` plus the RPM database on RHEL) and adds the repository. The match is exact, so a key file with an extra key appended also fails. RHEL repositories point `gpgkey=` at the verified local file rather than a URL, so dnf never imports a key straight from the network.

| Family | Pinned fingerprint | Key | Corroborated by |
|---|---|---|---|
| Debian / Ubuntu, RHEL / Rocky / Alma | `6A89 E3C2 303A 901A 8899 71D3 376E D532 6E93 CD0C` | packagecloud.io signing key for crowdsec/crowdsec, no expiry | live download on 2026-10-04 plus `dnf` output quoted in [CrowdSec issue #1110 🡽](https://github.com/crowdsecurity/crowdsec/issues/1110) (CrowdSec does not publish it) |
| RHEL / Rocky / Alma | `9082 D8CA CBBE B0DA B218 BAB0 4C3D 386C 3CDF 0DB4` | Crowdsec Rpm Archive, expires 2027-05-12 | live download on 2026-10-04; matches the RPM key in the same issue and the signatures on the current el9 packages |

On RHEL the packages themselves are signed by the second key ("Crowdsec Rpm Archive"), not by the packagecloud key, so the role verifies, installs and imports both, and the repository's `gpgkey=` lists both local files. packagecloud's generated `.repo` file also lists a third key ("Crowdsec Team", `C822EDD6B39954A1`). It expired on 2025-05-10 and signs no current package, so this role deliberately does not trust it. The RPM archive key expires on 2027-05-12: if CrowdSec extends it, the fingerprint stays the same and nothing needs changing, but if CrowdSec replaces it, the play stops until the new fingerprint is verified and pinned in `crowdsec_rpm_gpg_fingerprints` .

**If the vendor rotates its key,** the play stops with a `SECURITY CHECK FAILED` message before anything is installed. Do not copy the new fingerprint from the error message, since that is exactly what an attacker would want. Inspect the downloaded key with `gpg --show-keys /var/cache/repo-signing-keys/crowdsec.asc` , confirm the fingerprint against [CrowdSec's Linux install docs 🡽](https://docs.crowdsec.net/u/getting_started/installation/linux/) , then update `crowdsec_gpg_fingerprints` (or `crowdsec_rpm_gpg_fingerprints` for the RHEL package key, staged at `/var/cache/repo-signing-keys/crowdsec-rpm.asc`) in each affected `vars/<Family>.yml` file.

### CrowdSec collaborative IDS with firewall bouncer

**Detects behavioral attack patterns and enforces bans at the firewall level, with optional community threat-intel feed.**

CrowdSec is a modern successor to fail2ban that watches multiple log sources simultaneously (SSH auth, web access, iptables drops) and uses behavioral heuristics rather than simple threshold counting — it can detect a distributed brute-force attack that stays below per-IP thresholds by correlating patterns across sources. The firewall bouncer enforces detected-attacker IPs as iptables DROP rules. Optional enrollment in the CrowdSec Console pre-bans IPs already known to the community before they probe your server.

[Read more 🡽](https://docs.crowdsec.net/)
