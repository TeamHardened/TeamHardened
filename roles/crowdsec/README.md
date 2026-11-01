# Role: crowdsec

![Layer: response](../../docs/diagrams/layer-response.svg)

## In one sentence

CrowdSec reads the server's logs, recognises attacks in them (password guessing, port scans, web exploits) and bans the attacking address in the firewall, so an attacker who probes one way is shut out of every service.

**Assumes:** [the firewall](../firewall/README.md) and [logging](../logging/README.md) roles, which write the logs it reads. **Builds on:** [BunkerWeb](../bunkerweb/README.md), whose web log it reads when the WAF is on, and the base role's `host-alert` for its [ban digest](#ban-digest). Off by default (`crowdsec_enabled`). It runs alongside fail2ban ([ids](../ids/README.md)), and the two never interfere.

## Concepts

### Detect, decide, enforce

<details>
<summary>From log lines to firewall bans</summary>

CrowdSec reads three sources: SSH logins from auth.log or secure, the firewall drops UFW logs to kern.log, and, with the WAF, BunkerWeb log lines from its container output, accepted only from the WAF account. The CrowdSec engine parses each line and its scenarios recognise attacks such as password guessing, port scans, web probes and CVE exploit attempts. A detection becomes a ban decision in the local API on 127.0.0.1 port 6070, which can also receive the optional community blocklist from CrowdSec Console. The firewall bouncer pulls the bans every 10 seconds into a set the firewall drops before any UFW rule. An hourly digest raises the new bans as one alert through host-alert, by email and chat. Private addresses are never banned, and the community feed is left out of the digest.

</details>

![From log lines to firewall bans](diagrams/flow.svg)

A scenario is specific: 5 failed SSH logins in a few seconds, a burst of requests for files like `/.env`, connections to many closed ports. A detection becomes a **decision** (ban this address for 4 hours), and the firewall enforces it for every port, so an address banned for web probes cannot reach SSH either.

### Behaviour, not a counter

fail2ban counts failures per service. CrowdSec's scenarios are "leaky buckets": each matching event adds to a bucket that drains over time, and a full bucket is an attack. Its scenarios cover patterns a single counter misses, such as a slow scan spread over many ports, or crawlers probing for known vulnerable paths. Addresses in private ranges (your LAN, containers) are never banned.

### A ban is only as good as the log line

Whoever can write a line CrowdSec trusts can get an address banned, including yours. So the WAF's lines are taken only from the WAF's own account: the journal records which user sent each entry, from the kernel, and no other account can fake it. SSH and firewall lines come from the system logs, which root's syslog-ng writes (see [Trade-offs](#trade-offs) for what a local user can still add there).

### The community blocklist (optional)

Enrolled in CrowdSec's Console, a server also receives addresses that other CrowdSec users saw attacking, before they ever reach it. The Console is proprietary SaaS ([NON_FOSS.md](../../NON_FOSS.md)), so it is off by default; everything above works without it.

## How this project hardens it

### Security threats addressed

| Threat | Mitigation in the code |
|---|---|
| SSH password guessing | [SSH logins](templates/acquis.yaml.j2#L11 "§doc crowdsec.source-ssh") read with the [sshd collection](tasks/configure.yml#L89 "§doc crowdsec.collections") |
| Port scans | [the firewall's dropped packets](templates/acquis.yaml.j2#L23 "§doc crowdsec.source-ufw") |
| Web attacks on the projects behind the WAF | [BunkerWeb's log](templates/acquis.yaml.j2#L38 "§doc crowdsec.source-waf"), with BunkerWeb's own parser and the HTTP and CVE scenarios |
| Attackers who touched a honeypot | [the honeypot projects' own logs](templates/acquis.yaml.j2#L63 "§doc crowdsec.source-projects"), with [this role's parsers and a ban on the first touch](tasks/configure.yml#L29 "§doc crowdsec.project-sources") |
| Forged lines getting an address banned | [only the WAF's account counts](tasks/configure.yml#L6 "§doc crowdsec.waf-account"), and each honeypot's own |
| Detections that are never enforced | [bans in the firewall](tasks/install.yml#L377 "§doc crowdsec.bouncer"), with [the bouncer registered](tasks/install.yml#L337 "§doc crowdsec.bouncer-key") |
| CrowdSec unable to start next to the WAF | [the local API on its own port](tasks/install.yml#L306 "§doc crowdsec.lapi-port") |
| Bans nobody hears about | [the ban digest](templates/crowdsec-digest.sh.j2#L5 "§doc crowdsec.digest") |
| A tampered CrowdSec package | [the signing key checked](tasks/install.yml#L96 "§doc crowdsec.key") against [a pinned fingerprint](vars/Debian.yml#L29 "§doc crowdsec.fingerprint") |

### Security measures in detail

<details id="watching-the-logs">
<summary><strong>Watching SSH, the firewall and the WAF</strong></summary>

> **Three sources: SSH logins, the firewall's dropped packets, and BunkerWeb's log when the WAF is on.**
>
> SSH logins come from `auth.log` (`secure` on RHEL) and dropped packets from `kern.log`, both written by the logging role. BunkerWeb writes no log file on the host: its log is its container's output, read from the journal. BunkerWeb puts the site's name and a request ID in front of nginx's usual fields, so the `bunkerity/bunkerweb` collection from BunkerWeb's makers parses it, and brings the nginx and HTTP scenarios; `crowdsecurity/http-cve` adds exploit attempts for known CVEs.
>
> **Configurable:** `crowdsec_extra_collections`. **In the code:** [SSH](templates/acquis.yaml.j2#L11 "§doc crowdsec.source-ssh"), [the firewall](templates/acquis.yaml.j2#L23 "§doc crowdsec.source-ufw"), [the WAF](templates/acquis.yaml.j2#L38 "§doc crowdsec.source-waf"), [the collections](tasks/configure.yml#L89 "§doc crowdsec.collections").

</details>

<details id="only-the-wafs-lines">
<summary><strong>Only the WAF's own lines count</strong></summary>

> **A line counts only if the WAF's account sent it, not just if it carries the WAF's container name.**
>
> Any local user can write a journal entry with any container name (`logger --journald`). The UID of the sender is set by journald from the kernel, so the role looks up the WAF account's UID and CrowdSec reads only entries with both the WAF's container name and that UID.
>
> **In the code:** [the account looked up](tasks/configure.yml#L6 "§doc crowdsec.waf-account"), [the WAF source](templates/acquis.yaml.j2#L38 "§doc crowdsec.source-waf").

</details>

<details id="crowdsec-collaborative-ids-with-firewall-bouncer">
<summary><strong>Bans enforced in the firewall</strong></summary>

> **The bouncer drops banned addresses in its own chain, before UFW's rules.**
>
> The `CROWDSEC_CHAIN` chain is jumped to from `INPUT` and drops sources in the `crowdsec-blacklists-*` sets, so a banned address reaches no service. The bouncer needs an API key: when the package's install script could not create one (it happens on RHEL), the role registers the bouncer itself, since a bouncer without a key is refused and nothing is ever banned.
>
> **In the code:** [the bouncer](tasks/install.yml#L377 "§doc crowdsec.bouncer"), [its key](tasks/install.yml#L337 "§doc crowdsec.bouncer-key").

</details>

<details id="local-api-port">
<summary><strong>The local API on its own port</strong></summary>

> **The local API listens on 127.0.0.1:6070, not CrowdSec's usual 8080.**
>
> On a Compose host BunkerWeb holds 8080, and web projects often publish 80xx ports. The port is set in `.local` files next to CrowdSec's own configuration, which CrowdSec merges over it and package upgrades leave alone. Loopback only: nothing outside the server can reach it.
>
> **Configurable:** [`crowdsec_lapi_port`](defaults/main.yml#L16 "§doc crowdsec.settings"). **In the code:** [the override](tasks/install.yml#L306 "§doc crowdsec.lapi-port").

</details>

<details id="ban-digest">
<summary><strong>The ban digest</strong></summary>

> **Every hour, one alert lists the new bans CrowdSec's own scenarios decided.**
>
> Raised with `host-alert`: logged, the full list saved on the server, a summary emailed to the security list and posted to chat. Each ban is reported once (the digest remembers the last decision it reported). Community blocklist decisions are left out: there can be thousands, and none is about this server.
>
> **Configurable:** `crowdsec_digest_interval_minutes`. **In the code:** [the digest](templates/crowdsec-digest.sh.j2#L5 "§doc crowdsec.digest").

</details>

<details id="community-blocklist">
<summary><strong>Community blocklist (optional)</strong></summary>

> **With `crowdsec_enroll_enabled`, the server joins CrowdSec's Console and receives its community blocklist.**
>
> Enrollment happens once, with the key in `vault_crowdsec_enroll_key`. In exchange the engine shares the addresses it bans with CrowdSec. See [Enrolling](#enrolling-in-the-community-blocklist).
>
> **Configurable:** `crowdsec_enroll_enabled`. **In the code:** [the enrollment](tasks/configure.yml#L118 "§doc crowdsec.enroll").

</details>

<details id="repository-signing-key-verification">
<summary><strong>Repository signing key verification</strong></summary>

> **The play stops before installing CrowdSec if the downloaded signing key does not match the pinned fingerprint.**
>
> Whoever could swap the key during download could push packages that install as root. The role checks the key's fingerprint against the one pinned in `vars/`, and only then installs it and adds the repository; RHEL repositories point at the verified local file.
>
> | Family | Pinned fingerprint | Key |
> |---|---|---|
> | Debian / Ubuntu, RHEL | `6A89 E3C2 303A 901A 8899 71D3 376E D532 6E93 CD0C` | packagecloud.io key for crowdsec/crowdsec, no expiry |
> | RHEL | `9082 D8CA CBBE B0DA B218 BAB0 4C3D 386C 3CDF 0DB4` | Crowdsec Rpm Archive (signs the RPMs), expires 2027-05-12 |
>
> CrowdSec does not publish these on its site; how each was corroborated is in the vars files. A third key in packagecloud's generated `.repo` file ("Crowdsec Team") expired in 2025 and signs nothing current, so it is not trusted. If a key is rotated, the play stops with `SECURITY CHECK FAILED`: inspect the downloaded key with `gpg --show-keys /var/cache/repo-signing-keys/crowdsec.asc`, confirm it against [CrowdSec's install docs 🡽](https://docs.crowdsec.net/u/getting_started/installation/linux/) (never from the error), then update the pin.
>
> **In the code:** [the check](tasks/install.yml#L96 "§doc crowdsec.key"), [the pin](vars/Debian.yml#L29 "§doc crowdsec.fingerprint"), [the RHEL pins](vars/RedHat.yml#L31 "§doc crowdsec.fingerprint-rpm").

</details>

## On your runtime

<details>
<summary><strong>Compose hosts</strong> (Podman or Docker) — the WAF's log from the journal</summary>

CrowdSec reads the journal entries of the container `bunkerweb-bunkerweb-1` sent by the WAF's account (`ct-bunkerweb`): its conmon on Podman, its own rootless daemon on Docker.

</details>

<details>
<summary><strong>Kubernetes</strong> — SSH and firewall only</summary>

The WAF runs in the cluster and its log stays there, so CrowdSec on a node sees SSH and the firewall only.

</details>

## Check it yourself

These commands only read.

1. **The engine and the bouncer run:**

   ```bash
   systemctl is-active crowdsec crowdsec-firewall-bouncer
   ```

   `active` twice.

2. **What CrowdSec reads:**

   ```bash
   sudo cscli metrics show acquisition
   ```

   A row per source with its lines read and parsed. On a Compose host, one is `journalctl:journalctl-CONTAINER_NAME=bunkerweb-bunkerweb-1._UID=<n>`. Lines from private addresses count as "whitelisted".

3. **The bouncer pulls the bans:**

   ```bash
   sudo cscli bouncers list
   ```

   One bouncer, `✔️` under Valid, and a "Last API pull" within the last few seconds.

4. **What is banned, and why:**

   ```bash
   sudo cscli decisions list
   sudo cscli alerts list
   sudo iptables -S CROWDSEC_CHAIN
   ```

   The current bans with their scenario, and `DROP` rules matching the `crowdsec-blacklists-*` sets.

5. **The digest is scheduled:**

   ```bash
   systemctl list-timers crowdsec-digest.timer --no-pager
   ```

   The next run, within the hour (`crowdsec_digest_interval_minutes`).

## Running it

### Unbanning an address

```bash
sudo cscli decisions delete --ip <address>
```

If your own address keeps getting banned, whitelist it in `/etc/crowdsec/parsers/s02-enrich/my-whitelist.yaml` (see [whitelists 🡽](https://docs.crowdsec.net/docs/whitelist/intro)) and restart CrowdSec.

### Enrolling in the community blocklist

1. Register at [app.crowdsec.net 🡽](https://app.crowdsec.net/) and copy an enrollment key (Security Engines → Add).
2. Add `vault_crowdsec_enroll_key` to `secrets.yml` ([example](../../vault/secrets.yml.example)).
3. Set [`crowdsec_enroll_enabled: true`](../common/defaults/main/detection.yml#L20 "§doc crowdsec.enable-setting") and run the playbook with `--tags crowdsec`.

### Removing CrowdSec

`crowdsec_enabled: false` stops managing it but does not uninstall it. To remove it (the bans go when the bouncer stops):

```bash
sudo systemctl disable --now crowdsec-digest.timer
sudo apt remove crowdsec crowdsec-firewall-bouncer-iptables   # dnf remove on RHEL
sudo rm /etc/apt/sources.list.d/crowdsec.sources              # /etc/yum.repos.d/crowdsec.repo on RHEL
sudo rm /etc/systemd/system/crowdsec-digest.{service,timer} /etc/vendor-packages.d/crowdsec.list
```

### Package updates

CrowdSec's packages come from its own repository, which distribution updates never touch, so they are kept current by the base role's [vendor package updates](../base/README.md#vendor-package-updates) (`vendor_packages_update_policy`).

## Where it lives in the code

- **Settings you change:** [on or off, and the community blocklist](../common/defaults/main/detection.yml#L20 "§doc crowdsec.enable-setting"); [the digest, the API port and extra collections](defaults/main.yml#L16 "§doc crowdsec.settings").
- **Installation**, `tasks/install.yml`: [what the role sets up](tasks/main.yml#L2 "§doc crowdsec.overview") · [the key check](tasks/install.yml#L96 "§doc crowdsec.key") · [the pin](vars/Debian.yml#L29 "§doc crowdsec.fingerprint") · [the RHEL pins](vars/RedHat.yml#L31 "§doc crowdsec.fingerprint-rpm") · [the API port](tasks/install.yml#L306 "§doc crowdsec.lapi-port") · [the bouncer's key](tasks/install.yml#L337 "§doc crowdsec.bouncer-key") · [the bouncer](tasks/install.yml#L377 "§doc crowdsec.bouncer")
- **What it reads**, `templates/acquis.yaml.j2` and `tasks/configure.yml`: [SSH](templates/acquis.yaml.j2#L11 "§doc crowdsec.source-ssh") · [the firewall](templates/acquis.yaml.j2#L23 "§doc crowdsec.source-ufw") · [the WAF](templates/acquis.yaml.j2#L38 "§doc crowdsec.source-waf") · [the WAF's account](tasks/configure.yml#L6 "§doc crowdsec.waf-account") · [the collections](tasks/configure.yml#L89 "§doc crowdsec.collections") · [enrollment](tasks/configure.yml#L118 "§doc crowdsec.enroll")
- **Reporting:** [the ban digest](templates/crowdsec-digest.sh.j2#L5 "§doc crowdsec.digest")
- **Tests:** the [projects_podman](../../molecule/README.md#moleculeprojects_podman--rootless-podman-projects-and-the-bunkerweb-waf-users--firewall--projects--crowdsec-roles) scenario bans an address from WAF lines and checks the bouncer's set.

## Trade-offs

- **A local user can add lines to the system logs.** `logger -t sshd "Failed password … from <address>"` lands in `auth.log`, so any account on the server could get an outside address banned (fail2ban has the same limit). Private addresses are never banned; whitelist the addresses you administer from.
- **Bans are reported hourly**, though they apply at once; lower `crowdsec_digest_interval_minutes` to hear sooner.
- **The BunkerWeb collection is young** (version 0.2), from BunkerWeb's makers through the CrowdSec Hub, which reviews what it publishes.
- **No WAF log on Kubernetes.**
- **Not on openSUSE:** CrowdSec publishes no zypper repository, so the role warns and skips.
- **The community blocklist is proprietary** and shares your bans with CrowdSec.
- **On SELinux**, CrowdSec ships no policy and runs unconfined, like fail2ban.

## Going further

- [CrowdSec documentation 🡽](https://docs.crowdsec.net/): scenarios, parsers, the local API and bouncers.
- [CrowdSec Hub 🡽](https://hub.crowdsec.net/): collections to add with `crowdsec_extra_collections`.
- The [ids](../ids/README.md) role: fail2ban, Suricata and Samhain, which run alongside.
