# How Molecule works

Molecule is a testing framework for Ansible roles. It spins up throwaway machines, runs your role against them, checks that the role actually did what it was supposed to do, then tears everything down. The whole cycle takes a few minutes and leaves nothing behind.

This project uses Molecule to test the `ssh`, `users`, `firewall`, `podman`, `docker`, `bunkerweb`, `crowdsec`, `mail_relay`, `ids`, `gui`, `webhook`, `monitoring_exporter`, `monitoring_server`, `security_scanning`, `knockd`, `wazuh_agent`, `wireguard`, `tailscale`, `tor`, `strongswan`, `exit_vpn` and `backup` roles, and the base role's account and password hardening (`base`) and updaters (`updates`) — the roles whose failures are most dangerous. A broken `ssh` role could deploy a configuration that looks valid but uses weak ciphers or leaves password authentication on. A broken `firewall` role could leave ports open that should be closed, or close the SSH port before your connection finishes. A broken `mail_relay` role would silently swallow every other role's security alerts, or open an SMTP port. A broken `ids` role leaves a host that looks monitored but detects nothing. A broken `gui` role could expose a remote desktop that accepts logins without network-level authentication, or leave its private key and stored credentials behind after the desktop is switched off. A broken `webhook` role posts nothing to chat, or floods it, while email keeps working and nobody notices the gap. A broken `monitoring_exporter` role publishes a map of the host to anyone who asks, or runs a network-facing daemon outside its sandbox. A broken `monitoring_server` role shows green dashboards while no alert ever leaves the host, or exposes a web interface that can silence alerts. A broken `podman` role lets one project read another's data or reach the internet freely, while every account still looks isolated. A broken `security_scanning` role schedules scans that never run, so a replaced system file goes unreported. A broken `knockd` role leaves SSH closed to everyone, or leaves it open to an address long after the knock. A broken `wazuh_agent` role sends its events to whoever poses as the manager, or to nobody. A broken `backup` role leaves out the data that matters, or fails without anyone hearing about it. A broken `base` role lets an account with an empty password through sudo's prompt, or never locks a password after wrong guesses, while the settings files look right. A broken updater installs a fix that never runs (the service keeps the old library), or never installs Debian's minor fixes at all. A broken `wireguard` or `tailscale` role leaves every service reachable from the network instead of the tunnel, or leaves a host in the tunnel after it was taken out. A broken `tor` role publishes SSH to anyone who learns the address, or leaves it published after it was turned off. A broken `strongswan` role lets in any device the CA ever signed, or runs an IKE server with a known flaw that anyone on the internet can reach. A broken `exit_vpn` role sends an exit node's clients out through the host's own address whenever Mullvad's tunnel is down, while the tunnel looks fine whenever it is up. None of these failures causes a loud error; all would be silently wrong in production.

---

## The problem Molecule solves

Running `ansible-lint` tells you whether your task files are syntactically correct and follow safe patterns. It does not tell you whether the role actually works. The only way to know that `PasswordAuthentication no` ends up in the deployed `sshd_config` is to deploy it somewhere and check.

Before Molecule, the options were:
- Test against a real server (slow, risky, hard to clean up)
- Trust that the template is correct without verifying (the current state without tests)
- Write a custom script that spins up a VM, runs the playbook, and checks results (a lot of work)

Molecule does the third option for you. Each test scenario defines what machines to create, what role to run, and what assertions to check — and Molecule handles the lifecycle.

---

## The five stages

Every `molecule test` run goes through the same stages in order:

```
dependency → create → converge → verify → destroy
```

**dependency** — installs the Ansible collections listed in `requirements.yml`. In this project `community.general` and `ansible.posix` are needed because the roles use modules from them, like `community.general.ufw` in the firewall role; `community.docker` is needed by Molecule's own docker driver to start and connect to the test containers.

**create** — starts the test machines. In this project that means launching Docker containers. Three containers start simultaneously, one per supported family that can be tested in Docker: Debian 13, Ubuntu 26.04 and Rocky Linux 10. (openSUSE Leap 16.1 is supported by the playbook but is not part of these scenarios. The `mail_relay` scenario adds a fourth container that acts as a test mail provider. The `knockd` scenario adds a third, unconverged Debian 13 container that knocks on the other two, the `wazuh_agent` scenario a Wazuh manager container, the `wireguard`, `tor` and `strongswan` scenarios an admin workstation, and the `tailscale` scenario a Headscale coordination server. The `gui` scenario uses only the Rocky Linux 10 container, the `docker`, `webhook`, `podman`, `security_scanning`, `knockd`, `wazuh_agent`, `wireguard`, `tailscale`, `tor` and `backup` scenarios only Debian 13 and Rocky Linux 10. In the `monitoring_exporter` scenario the Debian 13 container doubles as the monitoring server; the `monitoring_server` scenario runs the monitoring services on two Debian 13 containers and a third standing in for an outside site, and a Rocky Linux 10 monitored host.) The containers use images built specifically for Ansible testing (`geerlingguy/docker-*-ansible`) that have Python and sudo pre-installed.

**converge** — runs the Ansible playbook defined in `converge.yml` against the containers. This is where the role being tested actually executes. The converge playbook is not identical to `playbook.yml` — it sets CI-safe variable values and only runs the roles needed for this test.

**verify** — runs the playbook defined in `verify.yml`. This playbook contains only `ansible.builtin.assert` tasks that read the state of the container and check it matches expectations. No role tasks run here — it is purely inspection and assertion.

**destroy** — stops and removes the containers regardless of whether any earlier stage failed. You will never be left with orphaned containers after `molecule test`.

---

## What runs inside the containers

The containers are ordinary Docker containers with one unusual requirement: they need to run `systemd` as PID 1.

That is not the default. By default, Docker containers start with whatever command you give them (`/bin/bash`, a single process, etc.) and there is no init system. That is a problem for Ansible roles that manage services with `systemctl`, because `systemctl` only works when systemd is the init system.

`molecule.yml` configures this:

```yaml
platforms:
  - name: ssh-debian13
    image: "geerlingguy/docker-debian13-ansible:latest"
    privileged: true          # systemd needs certain kernel capabilities
    cgroupns_mode: private    # systemd gets its own isolated cgroup v2 root
    command: /bin/sh -c 'umount /sys/fs/cgroup && exec /lib/systemd/systemd'
```

The `umount` is needed because these images (all three were checked with `docker inspect`) declare `VOLUME /sys/fs/cgroup`, which covers the container's own cgroup mount with an empty volume; removing it exposes that mount before systemd starts as PID 1. Many older guides instead use `cgroupns_mode: host` with a `/sys/fs/cgroup:/sys/fs/cgroup:rw` bind mount — that fails on Docker Desktop's containerized engine, and on any host it hands the container a view of the host's real cgroup tree.

With this configuration, `systemctl status sshd` works inside the container exactly as it would on a real server. The verify playbook uses `ansible.builtin.service_facts` to check service state, and `systemctl` returns accurate results.

Without `privileged: true` and its own cgroup namespace, systemd either fails to start or runs in a degraded mode where service management does not work. This is why the `geerlingguy` images are used rather than plain `debian:13` or `rockylinux/rockylinux:10` — they are purpose-built for this pattern.

---

## The converge playbook

`converge.yml` is the playbook Molecule runs to apply the role. It is not a simplified version of `playbook.yml` — it is a standalone playbook written specifically for testing that sets every variable the role needs.

The `ssh` converge (`molecule/ssh/converge.yml`) runs two roles in sequence:

```yaml
roles:
  - role: users
  - role: ssh
```

The `users` role must run first because the `ssh` role deploys an `sshd_config` with `AllowGroups admins`. Before sshd accepts that config, it validates it with `sshd -t`. If the `admins` group does not exist yet when that validation runs, sshd rejects the config and the task fails. Running `users` first creates the group.

Variable values in `converge.yml` are chosen to exercise real code paths while remaining safe for CI:

```yaml
ssh_port: 22
```

`22` is the real default — it matches what a freshly provisioned host uses before `change-ssh-port.yml` is run. The template's `validate: /usr/sbin/sshd -t -f %s` step catches hardcoded port bugs at deploy time, so testing with the actual default is correct.

```yaml
ssh_public_key: "ssh-ed25519 AAAAC3NzaC1lZDI1NTE5AAAAITestKeyMoleculeOnly testadmin@molecule"
```

This key is syntactically valid (the `users` role installs it into `authorized_keys`) but will never authenticate against any real server. It keeps the role's key-installation code path exercised without embedding a real private key anywhere in the repository.

---

## The verify playbook

`verify.yml` is an Ansible playbook that contains only assertion tasks. After `converge.yml` applies the role, `verify.yml` inspects the resulting system state and fails if anything is wrong.

A typical assertion from `molecule/ssh/verify.yml`:

```yaml
- name: Assert PasswordAuthentication is disabled
  ansible.builtin.assert:
    that: "'PasswordAuthentication no' in sshd_config"
    fail_msg: >-
      PasswordAuthentication is not set to 'no'. Password logins are enabled,
      allowing brute-force and credential-stuffing attacks against any account
      with a weak password. The ssh role must set PasswordAuthentication no
      in the sshd_config template. SSH key authentication is always required.
```

The `that:` condition is a Jinja2 expression that evaluates to true or false. The `fail_msg:` is what you see in the CI output if the assertion fails — it explains what the problem is and why it matters, not just what the raw failure was.

The `sshd_config` variable was set in an earlier task by reading the deployed file directly:

```yaml
- name: Read deployed sshd_config
  ansible.builtin.slurp:
    src: /etc/ssh/sshd_config
  register: sshd_config_b64

- name: Decode sshd_config content
  ansible.builtin.set_fact:
    sshd_config: "{{ sshd_config_b64.content | b64decode }}"
```

`slurp` reads the file content as base64; `b64decode` turns it back into a string. Subsequent assertions can then check for specific strings in that content.

This approach — reading and checking the actual deployed file — is more reliable than checking variables or template outputs. It verifies the end result, not the process that produced it.

---

## What the scenarios test

What only a real kernel can check, such as whether it accepts the auditd role's rules, is tested against throwaway VMs instead: [tests/kernel/](../tests/kernel/README.md).

### `molecule/ssh/` — the ssh role

| Assertion | Why it matters |
|---|---|
| sshd is running | A role that applies config but fails to restart sshd leaves the old config in effect |
| Listening on port 22 (default `ssh_port`) | Verifies the ssh role applies the Port directive correctly |
| `PasswordAuthentication no` | Password login allows brute-force attacks |
| `PermitRootLogin no` (or `prohibit-password`) | Direct root login bypasses per-user audit logging |
| `X11Forwarding no` | X11 forwarding can be exploited to capture keystrokes on the client |
| `AllowGroups admins` present | Without this, any service account with a shell can attempt SSH login |
| No `-cbc` ciphers | CBC-mode ciphers are vulnerable to POODLE and BEAST padding oracle attacks |
| `admins` group exists | A prerequisite for AllowGroups to be meaningful |
| `testadmin` user exists | The users role created the expected account |
| `~/.ssh` is mode `0700` | sshd's `StrictModes` refuses `authorized_keys` in directories with wider permissions |
| `authorized_keys` is mode `0600` | A group-writable `authorized_keys` lets group members add their own keys |
| TOTP step is the enrollment-window stack (a `pam_listfile` jump, `required pam_google_authenticator nullok` for admins in `/etc/security/totp-pending`, the strict module for everyone else, `required pam_permit`; no `user=root`), `pam_loginuid` is in the session stack, `sshd -t` passes | `sufficient` + `pam_deny` locks out admins who have not enrolled, `user=root` rejects every admin-owned secret; without `pam_loginuid` auditd cannot attribute actions to the admin who logged in |
| sshd's banner is `SSH-2.0-OpenSSH_<version> molecule-test`, without the Debian or Ubuntu package release | The release tells a scanner which security fixes the host has (`DebianBanner no`) |
| `/etc/ssh/sshd_config.d` is `0700`, and the installer's `01-permitrootlogin.conf` (written by `prepare.yml`) is gone | Rocky's installer leaves `PermitRootLogin yes` there; the drop-ins say how sshd is configured |
| `ssh -G` for another host: no password authentication, no agent or X11 forwarding, hashed known hosts, `StrictHostKeyChecking ask`, and the server's own ciphers, MACs and key exchange | Connections from this server use the same algorithms, and a compromised server cannot use a forwarded agent |
| Real SSH logins as `testadmin` over localhost, through the TOTP enrollment lifecycle: a new admin is pending, listed for PAM and forced to `totp-first-login` by sshd; their key-only login reaches only that command; after `setup-totp.sh` (file owned by the admin, `0400`) the window closes, key + correct code succeeds with `/proc/self/loginuid` = the admin's UID, a wrong code is refused, and a lost secret means no login; a `totp_reset` opens a new window, a backdated one expires, `sudo totp-enroll` enrolls again; each step raises its alert (to a `host-alert` stand-in) | The only check that proves `sshd_config` and every PAM phase work together, and that a key alone never gets more than enrollment; `prepare.yml` creates a throwaway keypair, and the code comes from a fixed test secret through `SSH_ASKPASS` |
| An admin suspended, one whose entry was deleted and one suspended before the host existed (users role) end with `/sbin/nologin`, no key, no groups and their own UID; a service left to start without a login is stopped, and a project-admin cannot turn that on again | Whoever leaves must leave nothing behind, however their entry was changed |

### `molecule/firewall/` — the firewall role

| Assertion | Why it matters |
|---|---|
| UFW status shows `active` | Rules are only enforced when UFW is active |
| Default incoming policy is `deny` | Default-allow means every new service is publicly reachable until explicitly blocked |
| Default routed policy is `deny` | Without this, the server could be used to pivot to other hosts on the network |
| Port 22 is open | SSH must be open before UFW is enabled, or the Ansible control connection is lost mid-run |
| Of 8 quick connections from one host to the next one's port 22 (a test listener), 5 open and the rest are rejected; no `allow SSH` or `mDNS` rule from EPEL's `ufw` package is left (Rocky) | UFW stops at the first matching rule: a plain `ALLOW` before the `LIMIT` rule would switch the rate limit off |
| Port 80 is NOT open | Port 80 should only be opened by the BunkerWeb role — not by the firewall role itself |
| Port 443 is NOT open | Same reasoning as port 80 |
| UFW systemd unit is enabled | Firewall rules must survive a reboot |
| After `side_effect.yml` removes port 8443 from `firewall_public_ports`: its rule is gone, while a hand-made rule, a `[managed]` rule another role still records, the rules for a server that took no part in the run, and the SSH LIMIT rule remain; a second prune deletes nothing | [Rule pruning](../roles/firewall/README.md#rule-pruning) must close removed ports without touching anything it does not own |

### `molecule/mail_relay/` — the mail_relay role

This scenario starts a **fourth container**, `mail-sink`, that plays the external SMTP provider: a small [aiosmtpd 🡽](https://aiosmtpd.aio-libs.org/) server (`molecule/mail_relay/files/mail-sink.py`) that demands STARTTLS on 587 or implicit TLS on 465 and SMTP AUTH, and saves every accepted message with its envelope. `prepare.yml` creates a throwaway CA, issues the sink a certificate for the name `mail-sink` , and installs the CA in the clients' system trust store, so the role's production setting (certificate verification on) is tested for real. All four containers share a Docker network, whose DNS resolves the sink by container name. The Debian 13 and Rocky Linux 10 clients relay over STARTTLS on 587; Ubuntu 26.04 uses implicit TLS on 465.

| Assertion | Why it matters |
|---|---|
| Postfix is running | Nothing moves queued mail to the relay otherwise |
| Nothing listens on 25/465/587, and Postfix's `master` holds no socket | A send-only relay must accept mail only through `sendmail`; a listener is attack surface |
| Every `inet` service in `master.cf` is commented out | That is what keeps `smtpd` from binding a port |
| `postconf -n` shows the null-client settings | `relayhost`, `inet_interfaces = loopback-only`, empty `mydestination`, `local_transport = error:…`, TLS level `secure`, SASL on, wrapper mode only for implicit TLS, 7-day queue lifetime |
| `sasl_passwd` and its compiled map are `root:root 0600` | They hold the SMTP password |
| `sendmail -t` to `root`, and a header-less `sendmail root`, arrive at the sink | Proves end-to-end delivery over authenticated, verified TLS |
| …addressed to both `alert_email` recipients, from `alert_email_from` | Proves root's mail is redirected and the sender rewritten (providers reject other senders) |
| The queue drains | Nothing is stuck retrying |
| No second MTA (exim4, nullmailer, sendmail) is installed | Two MTAs would fight over `/usr/sbin/sendmail` |

### `molecule/ids/` — the ids role (Suricata, Samhain, fail2ban) and the Falco digest

Converges the role with the real defaults, overriding only `suricata_enabled: true` (opt-in in production). Suricata captures on the container's `eth0` with `AF_PACKET` (the privileged containers have `CAP_NET_RAW`/`CAP_NET_ADMIN`). The Emerging Threats Open rule set is downloaded for real, so this scenario **needs internet access**. Verify runs one host at a time (`serial: 1`) because every rule test or reload briefly loads a second ~500 MB copy of the rules. No mail is sent: `HOST_ALERT_DRY_RUN=1` makes `host-alert` print the email and report the scripts would raise.

| Assertion | Why it matters |
|---|---|
| Suricata and fail2ban are running; Suricata's main process runs as `suricata` | A parser of hostile traffic must not run as root |
| More than 10 000 enabled ET rules; rule files `root:suricata 0640` | Without rules the IDS is silent; the engine must be able to re-read them after dropping root |
| `suricata -T` passes on the deployed config; `logrotate -d` parses the managed file | The config that will be loaded at the next restart is valid |
| A rule update with a broken rule exits 1, raises a `rule update FAILED` alert (logged on `local3` with its report), restores the previous rule file and leaves the engine's PID unchanged (also for `--reload-only`) | A bad rule set must never take the engine down |
| A valid update reloads the engine (`SIGUSR2`) without mail | The success path of the daily timer |
| A local test rule fires on a DNS query leaving `eth0` and appears in `eve.json`, `fast.log` and the journal with facility `local5` | Proves capture, detection and syslog routing end to end |
| The alert digest mails the alert (From/To/Subject) once; a second run sends nothing | Digest state prevents resending |
| Samhain (Debian/Ubuntu): daemon running, baseline present, built-in mailer off, no "Invalid input" config errors | The old config was silently rejected line by line |
| `logrotate -d /etc/logrotate.conf` reports no configuration error; `/etc/logrotate.d/fail2ban` keeps 52 rotations | A duplicate stanza makes logrotate skip a whole file |
| A binary planted in `/usr/local/bin` is reported in Samhain's log and syslog (`local4`), mailed once by the digest | End-to-end integrity alerting through the relay |
| Falco digest (falco role, Falco itself not installed: it needs its eBPF probe in the shared kernel): two events logged as root with the program name `falco` are raised as one alert, at the higher event's severity (`crit`); one logged by `nobody` under the same name is left out; a second run raises nothing | Falco's detections reach email, only Falco's own lines count, and each is reported once |

Container caveat: on Docker's overlay filesystem Samhain also reports `subdirectory count != hardlinks` for some directories; that does not happen on a real filesystem.

### `molecule/gui/` — the gui role (XFCE + xrdp on Debian 13, GNOME on Rocky Linux 10)

Converges the `firewall` and `gui` roles with `gui_enabled: true`, `gui_remote_access: xrdp`, `gui_local_login_enabled: false`, `gui_rdp_public_enabled: true` and `gui_rdp_allowed_sources: ["10.0.0.0/8"]`, using test gateway credentials from `molecule/gui/vars.yml`. `prepare.yml` installs the FreeRDP client and sets the default target to `multi-user.target`, as on a minimal server. The scenario's `test_sequence` adds `side_effect` after `verify`: `side_effect.yml` re-runs the role with `gui_enabled: false` and checks the removal. The GNOME install is about 700 MB inside the container, so allow a few minutes and about 2 GB of free disk.

| Assertion | Why it matters |
|---|---|
| `gnome-remote-desktop` and `gdm` running and enabled; default target `graphical.target` | Remote login needs both, and both are `WantedBy=graphical.target`, so a reboot would otherwise disable it |
| `grdctl --system status`: RDP enabled, expected port, cert/key paths, a real TLS fingerprint | `grdctl` accepts an unreadable certificate with exit code 0, and the daemon then fails every connection |
| TLS key owned by `gnome-remote-desktop`, mode `0600` | Anyone who can read the key can impersonate the server |
| Wrong gateway password → `ERRCONNECT_AUTHENTICATION_FAILED`; right password passes NLA | The gateway check actually guards the login screen |
| TLS-only and classic-RDP clients → `ERRCONNECT_SECURITY_NEGO_CONNECT_FAILED` | Without NLA the login screen would be shown to unauthenticated clients |
| UFW: `3389/tcp LIMIT 10.0.0.0/8` and no rule open to Anywhere | Port exposure is source-restricted and rate-limited (the substitute for fail2ban on this stack) |
| First `auth` rule in `/etc/pam.d/gdm-password` refuses root | Root never logs in remotely |
| Debian (XFCE + xrdp): `xrdp` runs as the `xrdp` account (`xrdp-sesman` as root) with `NoNewPrivileges` and `ProtectSystem=full`; its key is a regular file `root:xrdp 0640` and its own certificate, not the package's link to the shared snakeoil one, whose key keeps group `ssl-cert` | xrdp parses every connection from the network; Debian ships no AppArmor profile for it |
| Debian: real FreeRDP logins under Xvfb, each over TLS 1.2/1.3 with only TLS configured: an admin gets a session; a non-admin is refused (`not in TerminalServerUsers group`); root and a wrong password fail PAM | Only admins log in, and never in clear |
| `gui_rdp_public_enabled: true` without `gui_rdp_password_only_accepted` stops the role with an explanation | A password-only login is not opened to the network by accident |
| No local login and no remote access stops the role with an explanation | A desktop nothing can reach is a mistake, not a configuration |
| Remote access turned off with the desktop kept (Rocky: `none`; Debian: `x11`): gnome-remote-desktop or xrdp removed, with its secrets or key, its listener and its UFW rule; GNOME and GDM, or XFCE, still installed | Remote access is a separate choice, undone on its own |
| After removal: packages gone, nothing on 3389, key/cert/credentials/`grd.conf`/state file deleted, `multi-user.target` restored, UFW rule gone, `gdm-password` removed with its package (not left as `.rpmsave`) | Switching the feature off must not leave secrets or an open port behind |

Not covered: an actual graphical session. FreeRDP's `/auth-only` stops after NLA, so the GDM login screen, the user login and the handover into GNOME are untested here; on Debian the session is started but not looked at. The xrdp fail2ban jail (the ids role is not run), Ubuntu and openSUSE are not covered. On Debian removal is checked too: xrdp, its sandbox drop-in, its listener and its UFW rule are gone.

### `molecule/docker_root/` — the root Docker daemon and UFW (firewall + logging + docker roles)

Runs Docker *inside* the Debian 13 and Rocky Linux 10 test containers ("Docker in Docker": privileged systemd containers, `/var/lib/docker` on an anonymous volume because overlay2 cannot stack on the outer overlay filesystem; `molecule destroy` deletes them with the containers) as `container_platform: docker_root` hosts. Converges the `firewall`, `logging` and `docker` roles with `firewall_egress_enabled: true` (host default-deny outbound **and** the container allow-list, Mode B, with one `process: docker_user` port, tcp/4443). Then, as an admin of such a host would, verify starts a Compose file by hand that publishes `8081:80`, `127.0.0.1:8090:80` and `9100:81` (9100 in `firewall_blocked_ports`), and adds one route rule. The two hosts are each other's "internet": each runs HTTP listeners on tcp/4443 and tcp/4444 and curls the other's published ports. Needs internet access (Docker CE packages, the busybox image). Projects never run on this daemon: `molecule/projects_podman/` and `molecule/projects_docker/` test them.

| Assertion | Why it matters |
|---|---|
| No route rule after converge, and 8081 unreachable from the peer until the admin adds the rule for container port 80 | The route rule, not Docker, opens a port, and the playbook opens none by itself |
| Docker's jump to `DOCKER-USER` is the first `FORWARD` rule; the chain holds the UFW block (IPv4 and IPv6) exactly once | UFW owns the chain, with no duplicates after reloads |
| Peer reaches published port 8081; not 9100 (`firewall_blocked_ports`), not the loopback-only 8090 | Published ports follow UFW, a blocked port really is closed |
| The host itself reaches its loopback-published 8090 (with host egress filtering on) | Local reverse proxies / `cloudflared` → `localhost` keep working |
| A container reaches peer tcp/4443 (reply received) but not tcp/4444, while the host itself does reach tcp/4444 | Container egress allow-list works, replies pass, and the drop is the container filter |
| All of the above again after: `ufw reload`, `systemctl restart docker`, `systemctl restart ufw`, and two boot replays (ruleset flushed, then UFW → Docker, and Docker → UFW; the containers come back by their restart policy) | The rules survive every restart order a real host goes through |
| With egress filtering, the host reaches Cloudflare's tunnel endpoint on 7844 with the cloudflared rule and not without it | The firewall's cloudflared rule is what lets the tunnel out |
| Idempotence; the firewall prune step finds nothing to delete | Re-runs change nothing (the firewall's merged egress rules used to flap) |

Not covered: the `[UFW DOCKER BLOCK]` / `[UFW DOCKER EGRESS BLOCK]` log lines (the kernel does not log netfilter `LOG` rules from a container's network namespace by default) and openSUSE Leap 16 (no systemd test image; checked by hand with the same rendered block).

### `molecule/webhook/` — alerts to chat webhooks (logging + ids + webhook roles)

Converges the `logging`, `webhook` and `ids` roles (fail2ban only) in playbook order on Debian 13 and Rocky Linux 10, with two webhook targets on a local HTTP sink (`files/webhook-sink.py`, started by `prepare.yml`, records every POST): `all` (generic JSON, no `alert_level`) and `warn` (Slack JSON, `alert_level: warning`). `webhook_grouping_window_seconds` is 10 so the test does not wait minutes for summaries. auditd cannot run in a container (the kernel accepts its netlink socket only from the initial PID namespace), so `files/audit-replay.sh` plays auditd's part: it appends records in auditd's log format to `/var/log/audit/audit.log`, which syslog-ng reads as on a real host.

| Assertion | Why it matters |
|---|---|
| syslog-ng, fail2ban and the sink are running; `syslog-ng --check-startup` passes | The combined configuration (s_fail2ban, db-parser, grouping-by, http) loads |
| `all` receives: the `pam-generic` ban at once; one sshd summary listing both banned addresses; one "Privileged command" alert each for alice and bob; exactly one digest for alice (4 commands, 3 programs, `/usr/bin/dpkg x2`) and none for bob; the `identity` audit event, but not a day-old one nor a `local6` "audispd" line forged by an unprivileged account; a crit and an info scan line | Bans reach chat (fail2ban never writes to syslog); privileged commands are first-alert + digest, not one message each; only real, new audit records alert; counts are right |
| `warn` receives only the `pam-generic` ban, the `identity` event and the crit line, each prefixed with the host name | `alert_level` filters per target; Slack payloads carry the message, not just the host name |
| After `logrotate -f /etc/logrotate.d/fail2ban`, a new ban still arrives | syslog-ng follows fail2ban to the new file after `flushlogs` |
| `--check-startup` passes without the webhook drop-in, without `/var/log/fail2ban.log`, and with the drop-in but no log | Every combination of webhook and fail2ban on/off loads |
| The webhook role with `alert_level: security` stops at the validation task, naming the allowed values | A typo cannot silently send a target everything or nothing |
| With `webhook_enabled: false`, the role deletes its drop-in and pattern database, syslog-ng's configuration stays valid, and a critical alert reaches neither target | Turning webhooks off stops the posts and removes the stored URLs |

Not covered: a real auditd (records are replayed through the real plugin instead) and openSUSE Leap 16 (no public systemd test image; the same prepare/converge/verify playbooks were run by hand against a local Leap 16 systemd container with `ansible-playbook -i <inventory> molecule/webhook/<playbook>.yml`).

### `molecule/monitoring_exporter/` — node_exporter on managed hosts

Converges the `firewall` and `monitoring_exporter` roles on Debian 13, Ubuntu 26.04 and Rocky Linux 10 with `monitoring_enabled: true` and no VPN (TLS + basic auth), then runs the prune step as `playbook.yml` does. The Debian 13 container is also in the `monitoring_server` inventory group, so the role derives the allowed scrape source from the inventory, and the "monitoring server" requests in `verify.yml` are made from that container with `files/probe.py` (a one-request HTTP(S) client that can bind a chosen source address). The CA is generated in the scenario's ephemeral directory, not in the repository. `prepare.yml` runs `mount --make-rshared /`: inside Docker the root mount is private, and systemd 257 (Debian 13, Rocky 10) then never shows a service its `LoadCredential=` files; on a real host systemd makes `/` shared at boot. The sequence adds `side_effect` after `verify`.

| Assertion | Why it matters |
|---|---|
| Service active from the role-owned unit, as `prometheus`, UID/GID not 0, all capability sets empty, `NoNewPrivs` 1, seccomp on; `systemd-analyze security` ≤ 2.0 (measured 1.5) | A bug in the exporter cannot become root |
| Key, certificate and web config `root:root 0600`; CA key `0600` on the controller | Neither the service account nor other users can read the key or password hash |
| From the monitoring server: 401 without credentials and with a wrong password; 200 with the password, certificate verified against the monitoring CA for the host's IP; plain HTTP is not served metrics | TLS and basic auth are enforced, and the certificate is what Prometheus will check |
| TLS 1.1 handshake refused, TLS 1.2 accepted | `min_version: TLS12` is applied |
| Metrics include `node_systemd_unit_state` (services), the textfile collector's `smartmon.prom`, `smartmon_*` and the certificate expiry; no `mount`/`device`/`scope`/`slice` units | The systemd and textfile collectors work and the exclusions apply |
| Collectors failing in the sandbox ⊆ collectors failing in an unsandboxed run of the same binary | The sandbox breaks no collector (hardware-specific ones fail in containers either way) |
| UFW has exactly one rule for the port: from the monitoring server's address | Nobody else is allowed |
| A request from another test host times out; a request from a non-allowed address on the host itself (loopback, which UFW trusts) times out | UFW drops other hosts, and systemd's `IPAddressAllow=` drops what UFW lets through |
| S.M.A.R.T. timer active, `smartmon.prom` `root 0644`; the controller's target record describes the HTTPS endpoint | The textfile collector is fed; the monitoring server role gets correct targets |
| Idempotence | The CA, certificate, bcrypt hash and unit do not change on a re-run |
| Side effect, WireGuard mode on a dummy `wg0`: listens only on the `wg0` address; 200 over plain HTTP from the monitoring server's VPN address, timeout from another VPN address, refused on the public address; the TLS-mode UFW rule is pruned and the new rule is pinned to the `wg0` address; no TLS files, no `LoadCredential`/web config in the unit | VPN binding, IP allow-list and rule pruning across a mode change |
| Side effect, `monitoring_enabled: false`: package, units, script, `/etc/node_exporter`, `/var/lib/node_exporter`, listener, UFW rule and the controller's target record are all gone | Switching monitoring off really closes it |

Not covered: a real WireGuard/Tailscale tunnel (simulated with a dummy interface), S.M.A.R.T. data from real disks (containers have none; the script reports zero devices), and openSUSE Leap 16 in CI (no public systemd test image; `prepare`, `converge` twice (idempotent), `verify` and `side_effect` were run by hand against a local Leap 16 systemd container with `ansible-playbook -i <inventory> molecule/monitoring_exporter/<playbook>.yml`, the container in `monitoring_server` itself, which skips the other-host check).

---

### `molecule/monitoring_server/` — Prometheus, Alertmanager, Grafana and the alert bridge

Four containers. `monserver-debian13` (in `monitoring_server`, `monitoring_services: [prometheus]`, `container_platform: podman`) converges `users` (one superuser), `firewall` (with `firewall_egress_enabled: true`), `logging`, `monitoring_exporter`, `monitoring_server` (with the alert bridge, for the site's Alertmanager, and the site's bundle), `projects` (which runs Prometheus; the accounts' image stores on a disk-backed volume) and `webhook` (targets `all` and `warn` with `alert_level: warning`, both on the local sink from `molecule/webhook/files/webhook-sink.py`); `mongrafana-debian13` (in `monitoring_server`, `monitoring_services: [grafana]`) converges the same roles and runs Grafana alone. `monsite-debian13` (in `outside_sites`) is the outside site `home-nas` (`monitoring_outside_sites`), running Alertmanager: no role runs there; `prepare.yml` installs Debian's Docker and Compose, and the last converge play copies the bundle from the controller and runs `sh check.sh && docker compose up -d --wait`, as its `README.txt` says. The two monitoring hosts get a `wireguard_ip` (their own address) as a fact, so their links cross a stand-in VPN as links to another host do, without a tunnel, and their exporters run in WireGuard mode (plain HTTP on that address); the Rocky host's stays in TLS mode. `monhost-rockylinux10` converges `users`, `firewall`, `monitoring_exporter` (TLS) and `monitoring_server` (its no-op removal path). There is no mail relay: a drop-in set in `prepare.yml` gives the alert mail service `HOST_ALERT_DRY_RUN=1`, so every alert email is printed to the journal. `prepare.yml` installs Postfix for local delivery only on the monitoring hosts, so the heartbeat reads a real queue, and the heartbeat's URL points at the sink. Docker Hub images come through `mirror.gcr.io`. Prometheus and Alertmanager intervals are shortened. The sequence adds `side_effect` after `verify`. Needs internet access (packages, images).

| Assertion | Why it matters |
|---|---|
| Each monitoring host runs the projects of its `monitoring_services` and has no account or unit of the others; the bridge and its copy of the password only on the site's `alert_bridge_host`, that copy the password generated on the controller | Each service runs where it is placed, and nowhere else |
| Each host's project services active; each container healthy, running the image the projects role checked against the pinned digest, read-only root, no effective capabilities, `no-new-privileges`; `/proc/<pid>` of each container process: not owned by root on the host, `CapEff`/`CapBnd` zero, `NoNewPrivs: 1`, seccomp filter on | The hardening is really applied, as the kernel sees it |
| Prometheus API: 401 without the password; with it, all five targets up: the server itself via `http://host-loopback:9100`, the Grafana host via `http://<VPN address>:9100`, the Rocky host via `https://<ip>:9100`, and the site's Alertmanager (`home-nas:alertmanager`) through the link | Self-scrape over the host's loopback works in VPN mode, scraping over the VPN works, remote TLS + basic auth + CA verification works |
| The Rocky exporter: 401 for Prometheus' account, no answer for `nobody` | Egress filtering opens the exporter port to Prometheus alone |
| Grafana, on the other host: anonymous and a wrong password get 401; the vault password works; after its admin password is changed in Grafana, the role's check sets it back (the vault's 200, the other 401); sign-up, anonymous access and plugin installs off; Prometheus data source health OK; Alertmanager reachable through its data source; dashboard provisioned | Grafana is locked down, wired correctly across the hosts, and its password follows the vault |
| On the Grafana host, the linked ports (Prometheus on the other host, Alertmanager at the site): 401 for Grafana's account, no answer for `nobody` | A link to another place is open to the linked project alone |
| Bridge: 401 for the site's Alertmanager container without the token; no answer on the bridge host's `127.0.0.1` or for its own address, root included, nor from Prometheus' container; Grafana/Prometheus/Alertmanager/bridge ports on either monitoring host unreachable from the Rocky host | Only the site's Alertmanager, with the token, can submit alerts; nothing is exposed beyond the linked places |
| The site: its bundle on the controller `0700` with `0644` passwords and `0755` folders, a `.gitignore` of `*`, no `.previous` after the idempotence run; its Alertmanager healthy, read-only, capabilities dropped, `no-new-privileges`, the sample's image pinned by digest, published on the site's VPN address and loopback only | The bundle stays private and stable, and runs with the samples' hardening |
| `systemd-analyze security monitoring-alert-bridge@x.service` ≤ 1.0 (measured 0.2; the mail service's 5.0 is printed) | The bridge stays sandboxed |
| The heartbeat: the site's Alertmanager delivers this Prometheus' `Watchdog` to the bridge's `/heartbeat` over the stand-in VPN, and no `Watchdog` appears among the alert lines; the heartbeat's egress rule is in UFW; with a fresh record the heartbeat sends one `GET` to the sink; with the record aged 20 minutes it sends none and says why; with a stand-in `postqueue -j` listing mail deferred for two hours the check refuses (exit 1) and names it; the heartbeat unit's `systemd-analyze security` score is printed (measured 1.5) | The ping leaves only while the whole alert path works, and Watchdog is never mailed |
| A transient unit failing on the Rocky host (plus an `info` test alert): `[FIRING]` line on both webhook targets, the `info` alert only on the `all` target, a `crit` syslog line tagged `monitoring-alert`, and an email with `From`/`To`/prefix/`Auto-Submitted`; after `reset-failed`, `[RESOLVED]` on the webhook and by email | The whole path node_exporter → Prometheus → Alertmanager → bridge → mail + webhooks works, including severity mapping and resolution |
| Idempotence; the prune step finds nothing to delete | Re-runs change nothing; recorded firewall rules match |
| The placement checks, given a placement as parameters: two Alertmanagers, a misspelt service, two linked hosts without a shared VPN, a site named after an inventory host, and the bridge's host without a heartbeat URL are each refused with their reason | A placement that cannot work stops the run instead of half-running |
| Side effect, `monitoring_enabled: false` on both monitoring hosts: the project services, the bridge's and the heartbeat's units and accounts and `/etc/monitoring-server` gone, nothing listening on the four ports, each host's accounts kept with their data | Removal is real, and data survives unless purged |

Not covered: a real mail relay (the mail is captured, and mail deferred in Postfix's queue is a stand-in), a real check service, a real VPN tunnel between the monitoring hosts (the stand-in's address is the container's own), two Prometheus servers, Prometheus or Grafana at a site (and so a site file checked on a monitoring host), a real NAS, rootless Docker and openSUSE as a monitoring host.

### `molecule/projects_podman/` — rootless Podman projects and the BunkerWeb WAF (users + firewall + projects + crowdsec roles)

Two containers, Debian 13 and Rocky Linux 10, each converging `users` (a superuser and the project-admin `padmin`), `firewall` and `projects` with `container_platform: podman` and two projects from local git repositories. `webtest` names no `branch`, so its clone and the updater follow the repository's default branch (`projects_docker` names `main`). It has a web service (published on `127.0.0.1:20001` only, behind the BunkerWeb WAF through its `waf:` section), a `build:` service and an idle probe, with one egress port (tcp/4443 to the other host). Its `waf:` section runs the WAF as the internal project `ct-bunkerweb`, over HTTP only (Let's Encrypt off: the test names do not resolve publicly), with the antibot challenge and rate limits off so plain `curl` requests pass; Rocky runs it with the managed MariaDB and the admin UI, Debian with an external database (`prepare.yml` starts a TLS-only MariaDB on Rocky, as the test project `_extdb`). `second` is a probe with no egress at all. Each host serves the other HTTP listeners on tcp/4443 and tcp/4444. `prepare.yml` makes `/` a shared mount and, on Rocky, restores newuidmap/newgidmap's file capabilities (rpm cannot set them inside an image build). `/var/lib/project-accounts` is an anonymous volume, because the accounts' overlay stores cannot stack on the container's overlay filesystem and the BunkerWeb images are too large for a RAM-backed tmpfs; `molecule destroy` deletes these volumes with the containers. The sequence adds `side_effect` after `verify`. Needs internet access (packages, busybox/alpine images, the pinned docker-compose binary on Rocky).

| Assertion | Why it matters |
|---|---|
| `ct-pull`, `ct-webtest`, `ct-build-webtest`, `ct-second`, `ct-bunkerweb`: marked, `nologin`, lingering, home 0700, each its own 65,536-ID range at or above the base, no two ranges overlapping | A container escape lands in an account that owns one project only |
| All containers running; the web container's host process belongs to `ct-webtest`; `no-new-privileges` in its security options; read-only root, no capabilities; the `build:` service contains the builder's output; `ct-pull` and the builder run no containers | Projects really run unprivileged, hardened by the override, and the helper accounts only produce images |
| Every service runs exactly the image ID recorded in the root-only state file, present in the project's own storage; `ct-pull` holds the same ID; state dir 0700 root, shared archives `ct-pull:ct-images 2750`, override `root:ct-webtest 0640` | The ID-checked hand-off is what runs, and nobody but root can rewrite it |
| From containers: `webtest` reaches tcp/4443 but not 4444; `second` reaches nothing; `ct-webtest` cannot pull; `ct-pull` reaches the registry but not tcp/4443; the host itself reaches 4444 (`firewall_egress_enabled: false`) | Per-project egress applies whatever the host policy, and only `ct-pull` downloads |
| From the other host, once BunkerWeb has generated its configuration: port 80 with the site's host name serves the project; an XSS probe gets 403; a `QUERY` request (a method outside `bunkerweb_allowed_methods`) gets 405; an unknown host name is not answered with a page; 8080 directly and the upstream port are refused | The project is reachable from outside only through the WAF, which filters attacks |
| The WAF's log contains the other host's address; `localhost:80` on the host reaches the project; the upstream port 127.0.0.1:20001 refuses `ct-second`, `ct-pull` and `nobody` but serves `ct-webtest` and root; `ct-bunkerweb` cannot reach tcp/4443 | `pasta` keeps client addresses for bans and rate limits; host processes (cloudflared) reach the WAF; nothing on the host bypasses it; the WAF's own egress is DNS + 443 only |
| After two `ufw reload`s, a UFW restart, `ufw disable` and `enable`: exactly one hook each (nat PREROUTING and OUTPUT, input and output, all IPv4 and IPv6) while UFW is on, none while it is off; the per-account chain is the first rule of UFW's output chain | The hooks never pile up, the redirect follows the firewall, and host-wide egress rules cannot bypass a project's |
| No configuration change is left recorded for a retry after the run; where pasta's and Podman's AppArmor profiles both exist, pasta's holds the rule that lets Podman stop it | A failed restart is retried by the next run, and Podman can stop the last container on an account's networks ([pasta-signal](../roles/projects/README.md#pasta-signal); only a VM loads the profile: [tests/kernel](../tests/kernel/README.md)) |
| `ct-second` cannot read webtest's compose file or home; `ct-webtest` reads its own compose file but cannot write its checkout or the shared archives | Projects cannot read each other or change what they run |
| From the peer, an SQL-injection probe passes under `/search` (rule 942100 excluded there by a `CUSTOM_CONF_MODSEC_` site setting) and is blocked elsewhere; `padmin`'s `sudo waf-log webtest --blocked` shows the matched rules with their field and the block, for webtest's host name only and without audit-log headers, and `waf-log second` is refused; `project-help` shows the WAF section with the site's own settings | A superuser's rule exclusion works for one path only, and project-admins can find the rule to exclude without seeing other sites or visitors' headers |
| `padmin`: `sudo -u ct-webtest podman ps`/`exec`, restarting `project-webtest` and `sudo projectctl update webtest` work; `sudo -u ct-second podman`, `sudo podman` (root), `sudo -u ct-webtest /bin/sh`, restarting `second`, and `projectctl` for another project, for all of them or for anything but `update` are denied | The project-admin controls exactly their own project |
| `padmin` can write in webtest's checkout but not its `.git` pointer file or the git data it points to (`/var/lib/projects-git/webtest`: config, hooks) | Root runs git there on every update; a hook or a filter in the git config would be a root shell |
| The failure notifier's email has the subject `Service FAILED: second on <host>` and systemd reports no unset variables | Alerts name the failed project (systemd expands `$VAR` in `ExecStart=`; unescaped, the subject was empty) |
| Rocky (managed MariaDB + UI): the database has no network, runs as 999:999 and listens on no TCP port; BunkerWeb's tables exist; each container holds only its own secrets; the UI answers on 127.0.0.1:7000, redirects to `/login`, and logs a failed login with the connection's address, not a forged `X-Forwarded-For`. Debian (external database: a MariaDB on the Rocky host that requires TLS, with a certificate from a test CA made in `prepare.yml`): BunkerWeb's tables appear in that server; `ct-bunkerweb` reaches its port 3306 and `ct-webtest` does not | Both database modes work, the external one over verified TLS, and only the WAF's account may reach it; a client cannot dodge the UI's per-address login lockout |
| CrowdSec: its local API listens on 127.0.0.1:6070, not BunkerWeb's 8080; a test ban reaches the bouncer's firewall set; a real request through the WAF is read and parsed by `bunkerity/bunkerweb-logs`; a burst of probe lines in the journal under the WAF's container name gets the address banned when written as the WAF's account, and is ignored when written as `nobody`; the ban digest raises one alert for the ban, and nothing on a second run | CrowdSec could not start next to the WAF, and any local user can write journal entries with any container name |
| Idempotence | Re-runs change nothing |
| Side effect: a commit moving web to an image without httpd fails, and is rolled back as a whole (checkout and image) and held; re-running does not retry it; three good updates later (busybox 1.34 is a Docker-format image, so the hand-off of both formats is covered), the running set and one previous set are kept, the image from two updates ago and the failed one are removed, no archives remain; then `second` removed from `projects`: its account, group, subordinate IDs, unit, state, home and firewall chain are gone, `webtest` keeps running | Updates roll back, holds work, cleanup keeps exactly what a rollback needs, and removal leaves nothing behind |
| `plain`, a second site behind the WAF whose Compose file never mentions BunkerWeb: it serves through the WAF with exactly its inventory setting (`MAX_CLIENT_SIZE: 2k`, a 4 KB body gets 413, a 1 KB one does not) and the host's defaults (an XSS probe is blocked); webtest's rule exclusions (the inventory's under `/search`, its label's under `/find`) do not apply to it; projectctl writes no settings for it, and a commit to it leaves the WAF untouched | A project that knows nothing of the WAF gets the superuser's settings and nothing from another site |
| `vpnsite`, a site for VPN users only (`waf.networks: [wireguard]`, the peer's address standing in for the VPN, as no VPN runs in the containers): the peer gets `/inside/`, a WebSocket handshake is passed on, `/` answers 404 (`waf.paths`); this host itself gets 403; the allow-list lists the VPN's addresses alone; the WAF's port 443 is redirected on `eth0` (`bunkerweb_interfaces`) and `wg0` only. Ten `waf:` sections are refused, each by the check meant for it (an unknown network, a VPN the host does not run, the HTTP challenge for a VPN-only site, the DNS challenge without a provider or credentials, a path without its slash, an unknown interface, …), and two accepted | A page for VPN users is reachable from the VPN alone, and only the part of the application it names |
| webtest's Compose file includes BunkerWeb's own WAF and autoconf (with an engine socket mount), and a second file (`compose_file` lists both) adds its upstream port: the project runs, those two services never start nor are pulled, and probe runs without its dependency on them | A file copied from BunkerWeb's examples, or shared with other hosts, runs here unchanged |
| Side effect, new commits (`commits.yml`): a Compose-only change that breaks web's health check is rolled back and held, web serving again; its revert is applied without recreating anything; a commit putting probe on the host's network is refused before it runs and held, and a restart runs the commit before; a good Compose-only change recreates probe alone; with backups on and no repository the update is deferred and nothing changes, with one a `pre-update` snapshot of the project's checkout and git data comes first; WAF labels on web apply (a rule removed under `/find` only), the inventory's `MAX_CLIENT_SIZE` wins over the label's, a label on probe is ignored, `project-help` shows them; a `REVERSE_PROXY_HOST` label and a paranoia level below the site's minimum are ignored with a notice, the commit applied; a higher level applies (a paranoia level 2 rule matches); a commit whose web exits at once under a restart policy is rolled back and held, its revert clearing the hold | Every commit is checked, backed up and health-checked before it stays, whoever owns the repository |

Not covered: client source IPs through the redirect (the projects use Compose networks, which hide them), SELinux enforcing and AppArmor's user-namespace restriction (the containers share the workstation's kernel), Ubuntu 26.04 and openSUSE Leap 16 in CI (the whole scenario, side effect included, passed by hand on both with a copy of `molecule.yml` that swaps the two platforms for `geerlingguy/docker-ubuntu2604-ansible` and a local Leap 16 systemd image), and a real mail relay (the notifier's mail is captured).

### `molecule/projects_docker/` — rootless Docker projects and the BunkerWeb WAF (users + firewall + projects + sbom_scan + crowdsec roles)

The projects_podman scenario's checks with Docker as the engine (`container_platform: docker`), on Debian 13 and Rocky Linux 10: each project account runs its own rootless `dockerd`. Two projects from local git repositories: `webtest` with a web service published on `127.0.0.1:20001` only, behind the BunkerWeb WAF (its `waf:` section), a `build:` service and one egress port (tcp/4443 to the other host); `second` with no egress at all. Its `waf:` section runs the WAF as the internal project `ct-bunkerweb`, with its own daemon that maps the host's loopback in, over HTTP only, antibot, rate limits and bad-behaviour bans off: Debian with SQLite, Rocky with the managed MariaDB and the admin UI. `prepare.yml` makes `/` a shared mount and restores newuidmap/newgidmap's file capabilities on Rocky; `/var/lib/project-accounts` is an anonymous volume; Docker Hub is reached through `mirror.gcr.io` (`projects_docker_registry_mirrors`). Each daemon takes about 200 MB and the WAF a few hundred more, so the scenario needs about 3.5 GB of free memory. The sequence adds `side_effect` after `verify`. Needs internet access (Docker CE packages, busybox/alpine images).

| Assertion | Why it matters |
|---|---|
| Each project account runs its own daemon, in rootless mode; `ct-pull`'s and the builder's daemons are stopped; no root `dockerd` runs, the root `docker.service` is masked, no `docker0` bridge exists; the accounts' CLI uses their own socket | One daemon per project, none of them root; the helper daemons cost memory only while they work |
| Both projects run as their accounts with `no-new-privileges`, and every service runs exactly the image ID recorded in the root-only state file | The ID-checked hand-off works with Docker's IDs, and the override hardens every service |
| `webtest` reaches tcp/4443 but not 4444; `second` reaches nothing; project accounts cannot pull; `ct-pull` reaches the registry but not tcp/4443 | Per-account egress applies to a rootless daemon's traffic as to Podman's, and only `ct-pull` downloads |
| From the other host, port 80 reaches the project through the redirect, and the container's log shows the other host's own address | pasta keeps the client's address, which bans and rate limits need |
| From the other host, once BunkerWeb has generated its configuration: port 80 with the site's host name serves the project; an XSS probe gets 403; an unknown host name is not answered with a page; 8080 directly and the upstream port are refused | The project is reachable from outside only through the WAF, which filters attacks |
| The WAF's log contains the other host's address; `localhost:80` reaches the project; the upstream 127.0.0.1:20001 refuses `ct-second`, `ct-pull` and `nobody` but serves `ct-webtest`, `ct-bunkerweb` and root; `ct-bunkerweb` cannot reach tcp/4443, nor CrowdSec's 127.0.0.1:6070, from the host or from inside the WAF's network namespace (10.0.2.2:6070), where 10.0.2.2:20001 is open | pasta keeps client addresses; nothing on the host bypasses the WAF; the host loopback mapped into the WAF's daemon reaches its upstream and nothing else |
| Rocky: the WAF's database has no network and runs as 999:999, BunkerWeb's tables exist, each container holds only its own secrets, the UI redirects to `/login` and ignores a forged `X-Forwarded-For` | As on Podman |
| CrowdSec reads and parses the WAF's lines from the journal (written by the account's daemon); a burst of probe lines is banned when written as the WAF's account and ignored as `nobody`; the digest raises one alert | The journald source's UID check holds for a rootless daemon's log driver |
| `padmin`: `sudo -u ct-webtest docker ps` works and shows only webtest; `ct-second`'s and the root `docker` are refused; restart, logs and `projectctl update` for webtest only; `padmin` cannot write the project's git data or its `.git` pointer | The project-admin drives exactly their own project's daemon, and cannot plant code that root runs |
| A CVE scan exports every running project container's image through its account and writes its SBOM | The scan reads rootless Docker stores too |
| Idempotence | Re-runs change nothing |
| Side effect: a failing commit is rolled back and held, and not retried; good updates keep the running set and one previous set; the projects_podman scenario's new-commit cases (`commits.yml`); `second` removed: its account, group, ID range, unit, state, home (its daemon's store with it) and firewall chain are gone, `webtest` keeps serving | Updates, holds, cleanup and removal work on this engine |

Not covered: BunkerWeb's external database (engine-neutral, covered by `molecule/projects_podman/`), SELinux enforcing and AppArmor's user-namespace restriction, Ubuntu 26.04 and openSUSE Leap 16 in CI (Leap's pasta networking was checked by hand in the design's spike).

### `molecule/honeypot/` — Cowrie and OpenCanary as projects (users + firewall + projects + crowdsec roles)

The [honeypot guide](../samples/honeypot/README.md)'s two Compose projects, cloned from the sample's repository at the commit this playbook pins (each its own directory's Compose file), on Debian 13 (Podman) and Rocky Linux 10 (rootless Docker). Each host sits on two networks: `hp-public` (172.30.10.0/24) stands for the internet, `hp-lan` (172.30.20.0/24) for a VPN or LAN, and each host attacks the other. Cowrie takes public port 22 (the real sshd moves to 2200) with a daily digest; OpenCanary is open on the lan interface only, with immediate alerts; both have no egress and no DNS, and CrowdSec reads both. `prepare.yml` is the `projects_docker` scenario's, plus an SSH client. Docker Hub is reached through `mirror.gcr.io`. Needs internet access (Docker CE packages, the Cowrie, OpenCanary and busybox images; OpenCanary's is about 1.2 GB).

| Assertion | Why it matters |
|---|---|
| The peer logs in to public port 22 with a guessed password and gets Cowrie's disguised host name; Cowrie's login event carries the peer's own address | The redirect reaches the honeypot, and the attacker's address survives it (pasta on Podman), which bans and alerts need |
| OpenCanary answers on the lan address (Redis, FTP) and not on the public one; its event carries the peer's address | `public_ports[].interfaces` keeps a tripwire off the internet |
| `ct-cowrie` and `ct-opencanary` cannot connect to the peer nor resolve a name; root and `ct-pull` can | `egress_dns: false` with no `egress_ports`: a compromised honeypot sends nothing |
| A Cowrie event written as its account gets its address banned (`host/honeypot-touch`); the same line written as `nobody` does not | CrowdSec reads the project by its UID, so another account cannot get addresses banned |
| OpenCanary's touch raises an immediate alert; a due Cowrie digest raises its summary | `log_alerts` in both modes, through `host-alert` |
| The retention service deletes a session log older than 30 days and keeps a new one | Attackers' input is not kept for good |
| A second project on public port 22 is refused, with the explanation | No public port is claimed twice |
| Idempotence | Re-runs change nothing |

Not covered: a real VPN interface (the lan network stands for it; `molecule/wireguard/` tests WireGuard), the placement warning's text, Telnet and port forwarding (off in the Compose files).

### `molecule/monitoring_samples/` — the monitoring samples as projects (users + firewall + projects roles)

The [monitoring samples](../samples/monitoring/README.md) (Prometheus, Alertmanager and Grafana), each a project of its own cloned from the sample's repository at the commit this playbook pins (`compose_file: <service>/docker-compose.yml`), on Debian 13 (Podman) and Rocky Linux 10 (rootless Docker), configured as the samples' README shows: Prometheus' and Alertmanager's files from the host with the password turned on, the password from the inventory, Grafana's admin password generated, Grafana linked to the other two and Prometheus to Alertmanager, no egress and no DNS. Docker Hub is reached through `mirror.gcr.io`. Needs internet access (Docker CE packages, the three images).

| Assertion | Why it matters |
|---|---|
| The three projects run; both Prometheus targets are up and Watchdog reaches Alertmanager | Prometheus reaches Alertmanager by its project name, signed in, and rules are evaluated |
| Grafana's Prometheus data source is healthy, its Alertmanager data source shows Watchdog, and the starter dashboard is there, asked through the admin port as the superuser | Grafana's links and the shared password work, and an admin reaches it through the guard |
| Without the password Prometheus and Alertmanager answer 401; `nobody`, and project accounts that aren't linked, get no answer from 9090, 9093 or 3000; Grafana's account reaches 9093 | The configuration from the host turns the password on, and each port admits its linked accounts only |
| A rule file with a broken expression fails `projectctl check` in Prometheus' image; the live rule file passes | A configuration that would break Prometheus never reaches it |
| Idempotence | Re-runs change nothing; the configuration files are not rewritten |

Not covered: scraping other hosts and an alert delivered to a receiver (`molecule/monitoring_server/` runs the samples through the monitoring_server role and covers both).

### `molecule/first_site/` — a first website from the prompts alone (playbook.yml: users + firewall + projects + mail_relay roles)

The real `playbook.yml`, on Debian 13, as a new admin would run it, with no file prepared in advance: `-i` names a deployment directory that does not exist yet (in the scenario's temporary directory; Molecule recreates its own inventory directory before every step), and the playbook's first play creates it from the answers. Ansible reaches the container through Docker as root (`ANSIBLE_TRANSPORT`), where a real first run uses SSH with `-u root -k`, so the host key check is skipped. `prepare.yml` answers the playbook's first-run prompts in a terminal, as a person would: `files/answer-prompts.py` runs `ansible-playbook playbook.yml --tags always` under a pseudo-terminal, answers each prompt by its wording, and stops on any prompt it does not know. The website answers are its host name, then Enter twice: the [WordPress sample](../samples/wordpress/README.md), named after the host name. `converge.yml` then runs `playbook.yml` itself, with the files the answers wrote in that deployment and the vault password chosen there (`vault-pass`). It runs the roles a site needs, and the mail relay, which uses the vault's SMTP login: a container cannot run every role. Test-only, in `tests/overrides.yml`: no Let's Encrypt (the name does not resolve publicly), and no JavaScript challenge, rate limits or bad-behaviour bans, so plain requests pass. Needs internet access (packages, the WordPress, MariaDB and BunkerWeb images).

| Assertion | Why it matters |
|---|---|
| The first play's `hosts.yml` lists the one server (its address, port 22 and `server_hostname`), beside a `settings.yml` to fill in later; `prompted.yml` does not repeat the host name | The prompts alone create the deployment, and the host name stays the host's own |
| `prompted.yml` holds the website (one `projects` entry: the WordPress sample's repository URL with no `branch`, the host name, `secrets: [db_password, admin_password]`, outbound HTTPS) and the admin account, and no WAF switch: the entry's `waf:` section is what runs it | The prompts' answers are a complete configuration |
| The site's checkout is the sample's pinned commit, cloned through that URL (git fetches it from a repository built from the submodule: `first_site/sample-repos.yml`, which the honeypot and monitoring scenarios use too), its git data in `/var/lib/projects-git/blog` | Hosts clone a sample like any project, so a fork replaces it by its URL alone, and tests run the release the playbook pins, offline |
| `secrets.yml` starts with `$ANSIBLE_VAULT;`, does not contain the SMTP password, and decrypts with the chosen password to the SMTP login | The vault is created encrypted, and later runs can open it |
| `db_password` is 40 letters and digits, 0644 in a 0700 directory owned by `ct-blog`, and the containers read the same value at `/run/secrets/db_password` | A generated secret reaches the containers in place of the repository's file, and no other account can read it |
| The WAF's database password was generated root-only (`/etc/projects/bunkerweb/db-password`, 0600) | The WAF needs no vault value |
| Plain HTTP is redirected to the same path over HTTPS (the sample's `REDIRECT_HTTP_TO_HTTPS` label); the WAF serves the installed site over HTTPS (a self-signed certificate in the test), titled with its host name, its links on `https://<host>/`; the installer says it is already installed; the first superuser logs in with the generated `admin_password` (WordPress's own `wp_authenticate`) and is the site's admin | The playbook completed the installer: no visitor can claim the site |
| `xmlrpc.php` gets `403`, the REST user list `404`, `?author=1` a redirect home; a PHP file put in `uploads/` gets `403` and is not run; no `X-Powered-By` header; each container has only the capabilities its Compose file adds, the database a read-only image | The sample's hardening works as written |
| An XSS probe gets `403`; `nobody` cannot connect to `127.0.0.1:20001` | The site is protected, and the WAF is the only way in |
| Idempotence (of the real playbook's run) | Re-runs change nothing, and no prompt is asked again |
| A `--check --diff` run of the same playbook on the converged host passes (Molecule's check step, before verify) | The preview an admin runs before a full run works: a read-only command that check mode skips, while a later check reads its answer, would fail every host there though real runs pass |

Not covered: Let's Encrypt, the roles a container cannot run (base, ssh, auditd and the rest; their own scenarios test them), Proton Mail's prompt variant.

### `molecule/bunkerweb_k8s/` — BunkerWeb on Kubernetes (firewall + bunkerweb roles)

Two containers. `k8s-debian13` (group `kube_control_plane`) runs a single-node k3s cluster that `prepare.yml` installs as a test fixture (pinned release, checked against its SHA-256; Traefik, the service load balancer and the metrics server off, because the WAF owns ports 80/443), with a busybox web app behind the Service `app/web` and an idle `probe` pod in `default`. Converge runs `firewall` (UFW active, SSH only) and `bunkerweb` with `container_platform: kubernetes`, a `projects` entry whose `kubernetes:` section names `app/web` and whose `waf:` serves it, the chart's MariaDB and the admin UI, HTTP only, antibot and rate limit off. `k8s-client` is the "internet": the outside requests come from it, because the machine running molecule cannot reach container addresses everywhere (Docker Desktop on WSL). `/var/lib/rancher` and `/var/lib/kubelet` are anonymous volumes (containerd's overlay snapshotter cannot stack on the container's overlay filesystem); `molecule destroy` deletes them with the containers. Needs internet access (k3s, Helm, the chart, Docker Hub images) and about 2.5 GB of free memory.

| Assertion | Why it matters |
|---|---|
| Exactly BunkerWeb, the scheduler, MariaDB, Redis and the UI run, all ready; no controller | The release works without the Ingress controller |
| From `k8s-client`, with UFW active: the site's host name on the node's port 80 serves the app; an XSS probe gets 403; an unknown host name is not served | The WAF is reachable through the hostPort and filters attacks |
| The WAF's log shows `k8s-client`'s own address | hostPort keeps client addresses for bans and rate limits |
| No `bunkerweb` ClusterRole or ClusterRoleBinding; no API token in any pod; the service account's `automountServiceAccountToken` is false | The post-renderer removed the chart's cluster-wide Secrets access |
| The `probe` pod reaches `app/web` but not MariaDB, Redis, BunkerWeb's API or the UI; BunkerWeb reaches its site; neither BunkerWeb nor the scheduler reaches the Kubernetes API | The NetworkPolicies allow only the WAF's own connections |
| BunkerWeb, the scheduler and the UI run as UID 101; MariaDB and Redis as 999 | No component runs as root |
| The scheduler configured `bunkerweb-0` through its stable name and does not use SQLite | The StatefulSet naming and the database work |
| `kubectl port-forward` to the UI answers with a redirect to `/login`; a failed login is logged with the connection's address, not a forged `X-Forwarded-For` | The UI works, reachable only through the API server, and a client cannot dodge its per-address login lockout |
| Idempotence | A re-run does not upgrade the release, re-apply the Secret or restart pods |

Not covered: `bunkerweb_database: external` on Kubernetes (the projects_podman scenario tests the external database itself), several nodes and replicas, other network plugins.

## Running molecule

Always run Molecule from the project root and name the scenario with `-s` (short for `--scenario-name`). Molecule 25 and later find scenarios by looking for `molecule/*/molecule.yml` relative to the current directory, so starting it inside `molecule/ssh/` fails with `'molecule/*/molecule.yml' glob failed`. A `'molecule/default/molecule.yml' glob failed` line at the top of every run is harmless: this project has no `default` scenario. No `ANSIBLE_ROLES_PATH` is needed, because Molecule adds the project's `roles/` directory to the roles path itself.

**Full test cycle** (create, converge, verify, destroy) — exactly what CI runs:

```bash
molecule test -s ssh
```

The other scenarios are `firewall`, `projects_podman`, `projects_docker`, `honeypot`, `monitoring_samples`, `first_site`, `docker_root`, `bunkerweb_k8s`, `mail_relay`, `ids`, `gui`, `webhook`, `monitoring_exporter`, `monitoring_server`, `security_scanning`, `knockd`, `wazuh_agent`, `wireguard`, `tailscale`, `tor`, `strongswan`, `backup`, `base` and `updates`; each has its own section below.

**Which scenarios a change needs**, as CI chooses them: `python3 ci/molecule-ci.py select changed` lists the scenarios that run the files your branch changed, and why each was chosen. `ci/molecule-run.sh <scenario>` runs one scenario the way a CI job does (its own virtualenv and Molecule state, cleaned up afterwards; after a failure, the containers' failed units and journals, printed before they are destroyed). CI runs Molecule on a runner of your own, not on the forge's: see [Where Molecule runs](../ci/README.md#where-molecule-runs). If that runner is this machine, don't start a scenario by hand while a CI job runs the same one: both would use the same container names (the job refuses to start in that case, but cannot stop you from starting second).

**Step-by-step for debugging:**

```bash
# Start containers and apply the role; the containers stay up afterwards
molecule converge -s ssh

# Run only the assertion playbook (repeat as often as you like)
molecule verify -s ssh

# Open a shell inside the Debian 13 container to investigate manually
molecule login -s ssh --host ssh-debian13

# Check things manually inside the container, for example:
#   cat /etc/ssh/sshd_config
#   systemctl status sshd
#   ss -tlnp
#   ufw status verbose

# When done
molecule destroy -s ssh
```

**Faster iteration on one failing assertion** — `molecule verify` does not pass extra arguments through to Ansible, so there is no `--tags` shortcut. Keep the containers from `molecule converge -s <scenario>` running and re-run `molecule verify -s <scenario>` after each change; it skips container creation and the role run, so it takes seconds rather than minutes.

---

## Adding a new assertion

When you change a role in a way that affects its security properties, add an assertion to the relevant `verify.yml`. The pattern is always the same:

1. **Gather the state** — read a file, run a command, call a fact-gathering module
2. **Register the output** — store it in a variable with `register:`
3. **Assert** — check the variable with `ansible.builtin.assert`

Example: adding a check that `PermitEmptyPasswords` is disabled.

```yaml
# In molecule/ssh/verify.yml, after the sshd_config is already read:

- name: Assert PermitEmptyPasswords is disabled
  ansible.builtin.assert:
    that: "'PermitEmptyPasswords no' in sshd_config"
    fail_msg: >-
      PermitEmptyPasswords is not set to 'no'. Accounts with no password set
      could be logged into without any credentials. The ssh role must set
      PermitEmptyPasswords no in the sshd_config template.
```

The `sshd_config` variable is already set by an earlier task in the same verify playbook, so this assertion slots in alongside the existing ones without any additional setup.

Keep the `fail_msg` specific: name the setting, explain what it controls, and say which file to look at to fix it. A vague message like "assertion failed" forces the reader to figure out the meaning from context. A good message explains the problem in the CI log without requiring the reader to open any other file.

---

## What Molecule cannot test

Some things can only be verified on a real host:

- **SELinux and AppArmor enforcement** — containers share the host kernel's MAC policy (or have none). An Ansible task that sets an SELinux boolean will run inside a container, but SELinux is not actually enforcing anything. Testing that the right SELinux contexts are applied requires a real VM running with SELinux in enforcing mode.
- **Firewall log lines from containers' netfilter rules** — the kernel only logs `LOG` rules in the host's own network namespace by default, so UFW's `[UFW BLOCK]` lines (and the docker role's `[UFW DOCKER …]` lines) do not appear in the test containers. Traffic behaviour itself, including UFW with a root Docker daemon, is tested for real by `molecule/docker_root/`.
- **Network-level firewall behaviour** — an assertion that checks `ufw status` confirms the rules are registered. It does not confirm that a TCP connection to a closed port is actually refused. That requires a real network test from outside the host.

For these cases, the attack-surface scripts in `ci/attack-surface/` are designed to be run against a real host after provisioning. See [ci/README.md](../ci/README.md) for how to use them.


### `molecule/security_scanning/` — scheduled scans and their alerts (security_scanning role)

Converges the role on Debian 13 and Rocky Linux 10 with AIDE, rkhunter, chkrootkit, Lynis and Logwatch; ClamAV, maldet and kube-bench are off, since their downloads and full scans would dominate the run. The base role's `host-alert` is installed first, as in the playbook. Prepare removes cron from the Rocky container, so the role is tested starting without it (logwatch and rkhunter then pull cron in as a dependency).

| Assertion | Why it matters |
|---|---|
| Each enabled scan has a `security-scan-<name>.timer` at its configured time; the malware and kube-bench timers do not exist | A scan that is never scheduled fails silently |
| Root's crontab holds no scan | Scans run only from their timers, never twice |
| A file planted in `/usr/bin` after the baseline raises an `AIDE INTEGRITY VIOLATION` alert, whose saved report names the file | The daily check detects a change and reaches the alert path |
| The weekly rootkit scan runs to its end from its service | The scan script works under systemd |
| Logwatch's digest is raised with `host-alert` (logged on `local3` with its summary) | Logwatch's own mailer would bypass the logs |
| The compliance scans are scheduled (OpenSCAP on Rocky only) and their script, settings and state are root's alone; a DevSec baselines scan, a Lynis scan and (Rocky) an OpenSCAP scan each run, raise their first findings with `host-alert`, keep `0600` reports, and no waived check is among the failures they remember | A scan that cannot run, or alerts on what [docs/compliance.md](../docs/compliance.md) waived, is ignored before long |

### `molecule/base/` — accounts, passwords, services, setuid and the hosting platform (base role)

Runs the parts of the base role a container can hold, on Debian 13, Ubuntu 26.04 and Rocky Linux 10: `accounts`, `pam`, `services`, `setuid`, `platform`, `boot_check` and (Rocky) `crypto_policy`. The kernel's own settings would change the kernel the containers share with the test machine; [tests/kernel/base-hardening.yml](../tests/kernel/README.md) checks those on VMs. Prepare installs what the packages task would (pam_pwquality, sudo, cron; authselect's local profile on Rocky), QEMU's guest agent, the real `rpcbind` with its socket open, and a stand-in `avahi-daemon` that runs. The password prompts are tested through sudo's PAM stack, with `files/pamauth.py`.

| Assertion | Why it matters |
|---|---|
| A new account's home is `0700` and its login session's umask `0027`; `login.defs` holds the PATHs, `LOGIN_RETRIES 5`, `LOGIN_TIMEOUT 60` and `PASS_WARN_AGE 7`; `/etc/shadow` and `/etc/gshadow` are not readable by others | Other accounts cannot read an admin's files, or the files an account creates |
| `crontab -l` as an ordinary account is refused; `cron.allow` and `at.allow` hold only root, the deny files are gone, cron's own files are `0600` and `0700` | A job scheduled by a compromised account would run long after it logged out |
| An account with an empty password is refused at the prompt | Without `nullok` an empty password matches nothing |
| The right password works; after the configured number of wrong ones the right one is refused too; `faillock --reset` lets it in again | Guessing a sudo or console password stops after a few tries |
| `chpasswd` refuses an earlier password | Password history cannot be skipped by setting the old one back |
| The stand-in `avahi-daemon` is masked and inactive and `systemctl start` fails; `ctrl-alt-del.target` and `debug-shell.service` are masked; `CtrlAltDelBurstAction=none` | A disabled service still starts when its socket is used; a console key press would reboot the host |
| `rpcbind.service` and `rpcbind.socket` are masked and port 111 is closed | systemd holds a service's port open through its socket, whether the service can start or not |
| QEMU's guest agent, started with its unit's own arguments, answers `guest-ping`, `guest-network-get-interfaces` and `guest-fsfreeze-status` and refuses `guest-exec`, `guest-file-open`, `guest-set-user-password` and `guest-ssh-add-authorized-keys`; Hyper-V's file copy is masked; VMware Tools' and cloud-init's settings refuse commands | The hypervisor, and whoever got into it, would otherwise have root in the VM without a login |
| `boot-check`, given records of another boot: a notice after a proper shutdown, a warning after a stop without one or on another machine, and nothing the second time | A restart is often the only sign that someone took the server down to reach its disk |
| After `mount`'s package is installed again, `mount`, `umount`, `chfn`, `chsh`, `chage`, `gpasswd`, `newgrp` and `crontab` have neither setuid nor setgid; `sudo`, `su` and `passwd` keep setuid | A setuid program with a bug (pkexec's PwnKit) hands root to any account, and a package update would otherwise put the bits back |
| Rocky: the crypto policy is `DEFAULT:NO-SSHCBC:NO-SSHWEAKCIPHERS:NO-SSHWEAKMACS:NO-WEAKMAC`, and OpenSSH's back-end lists no CBC cipher or weak MAC | The CIS modules take effect where programs read them |
| Idempotence | A re-run changes nothing, PAM stacks included |

### `molecule/updates/` — updates, restarts and reboot alerts (base role)

Converges the distribution updater and `restart-check` on Debian 13, Ubuntu 26.04 and Rocky Linux 10 (with `host-alert`, as in the playbook). Two test services run copies of bash whose files the test replaces the way a package update does; one of them is on the skip list. Ubuntu's Pro warning shows in converge (the containers are not attached).

| Assertion | Why it matters |
|---|---|
| unattended-upgrade reports Debian's point releases as allowed, and Ubuntu's not | Debian's minor fixes arrive only in point releases |
| The service running a replaced program is restarted; the skipped one keeps running and is listed with its file; a reboot a package asked for is named; one alert says all three | An installed fix runs only after a restart, and nobody restarts what nobody lists |
| A second run raises no alert for the same pending list | One reminder, not an alert on every run |
| Under `update_restart_policy: alert` the service is listed, not restarted | The setting that avoids restarts really avoids them |
| An updater's unit starts the check when it ends, and the service then runs the new file | The restart follows every update run, not only the daily check |
| A settled host raises nothing and forgets the pending list | The alert stops once the work is done |

### `molecule/knockd/` — SSH opened by a knock, and closed again (knockd role)

Converges the firewall and knockd roles with port knocking on Debian 13 and Rocky Linux 10, with a 20-second auto-close window. Prepare installs a plain SSH server, since the ssh role is not part of the scenario. A third container, not converged, is the client: every check is a real connection from it to a server's SSH port.

| Assertion | Why it matters |
|---|---|
| SSH does not answer before the knock | Port knocking is pointless if the port is already open |
| After the open sequence SSH answers, and UFW holds a rule for the client's address only, commented `knockd` | The knock opens SSH, and only for the address that knocked |
| After knockd is killed and started again, that rule is gone, and the cleanup's log says so | A knockd that dies forgets its auto-close timers, so without the cleanup the rule would stay open |
| After the auto-close window SSH no longer answers and the rule is gone | An opened port closes itself even if you never knock the close sequence |

### `molecule/wazuh_agent/` — enrollment with a real manager (firewall + wazuh_agent roles)

A Wazuh manager container from [samples/wazuh-server](../samples/wazuh-server/README.md) (same image and version, without the indexer and dashboard) and two agents, Debian 13 and Rocky Linux 10. Prepare sets the manager up as its README says: the enrollment password, and `use_password`. Converge reads the manager's address and enrollment certificate, as an operator would, and runs the `firewall` role with egress filtering on, then `wazuh_agent`. Needs internet access (the Wazuh packages, the manager image).

| Assertion | Why it matters |
|---|---|
| The manager lists both agents as Active | They enrolled through the verified certificate and send events through default-deny egress |
| Each agent holds one key, and UFW allows out only to the manager on 1514 and 1515 | Egress filtering does not cut the agent off, and opens nothing else |
| `agent-auth` with a certificate that is not the manager's is refused for the certificate; with a wrong password, for the password; neither is registered | Nobody can pose as the manager, and the password is what admits an agent |
| An enrollment request with no password is refused by the manager | Without `use_password`, authd enrolls anyone who asks |

### `molecule/wireguard/` — a real WireGuard mesh (firewall + wireguard roles)

Two servers, Debian 13 and Rocky Linux 10, converge the `firewall` role with egress filtering and the `wireguard` role, with one admin workstation peer; the Debian server is also an exit node (`wireguard_exit_node`, with the base role's forwarding task), and the workstation's `exit_via` names it. A third Debian 13 container is that workstation: prepare makes its key pair, and verify uses the client config the role wrote on the controller, with the private key pasted in as the README says. The containers share a Docker network so they reach each other by name. Needs the `wireguard` kernel module on the machine running the containers (`sudo modprobe wireguard` once on WSL2).

| Assertion | Why it matters |
|---|---|
| `/etc/wireguard` is 0700, the private key and `wg0.conf` 0600, root's | The private key never leaves the host and no local user reads it |
| Each server pings the other's tunnel address | The mesh is built from the exchanged public keys, through egress filtering |
| A test port answers over the tunnel and not on the other server's own address | `wg0` is trusted, the physical interface stays default-deny |
| The workstation, with its generated client config, pings both servers | The admin path works as documented |
| Through the exit node, the workstation reaches an internet address, and is refused at once the metadata address (169.254.169.254) and a private network; the exit node answers DNS on its tunnel address and IPv6 in the tunnel works | Everything goes into the tunnel, out to the internet only, and DNS stays inside it |
| The exit node forwards, has its NAT rule, and its forward block counted both an accept and a refusal; the other server has no exit node settings | The traffic really took that path; no other host becomes a router |
| A run on one server alone (as `--limit`, or with the other one down) leaves `wg0.conf` as it was, and the tunnel still answers | The other server's key is unknown in such a run; written anyway, the configuration would lose it |
| `wireguard_endpoint` set to the server's own tunnel address or an onion address is refused; an IPv6 one is published in brackets | The peers would dial the server inside its own tunnel, a lockout where SSH is open only there |
| `wireguard_enabled: false` on one server: `wg0` is gone, `/etc/wireguard` is empty, the tools are removed, and the other server no longer reaches it | Turning WireGuard off closes the tunnel and deletes the key |

### `molecule/tailscale/` — a Headscale tailnet (firewall + tailscale roles)

A [Headscale 🡽](https://github.com/juanfont/headscale) container (pinned by digest) is the coordination server; two nodes, Debian 13 and Rocky Linux 10, converge the `firewall` role with egress filtering and the `tailscale` role, enrolling with a fresh pre-auth key (`tailscale_login_server: http://headscale:8080`). Needs internet access (the Tailscale packages).

| Assertion | Why it matters |
|---|---|
| Headscale lists both nodes online | Enrollment works, through egress filtering, with a login server on its own port |
| `tailscale ping --until-direct` reaches the other node over a direct path, not a relay | Egress filtering lets WireGuard out from port 41641 and STUN out |
| A test port answers over the tailnet and not on the other node's own address | `tailscale0` is trusted, the physical interface stays default-deny |
| `tailscale_enabled: false` on one node: the package, `/var/lib/tailscale` (the node key) and `tailscale0` are gone, and Headscale shows the node offline and expired | Turning Tailscale off takes the host out of the tailnet |

### `molecule/tor/` — a real onion service (firewall + tor roles)

Two servers, Debian 13 (the Tor Project's package) and Rocky Linux 10 (EPEL's), converge the `firewall` role with egress filtering and the `tor` role, publishing their sshd (installed by prepare) as onion services for one admin key. A third Debian 13 container is the admin's workstation: prepare makes its key pair with `scripts/onion-client-key.py`, and verify runs two Tor clients there, one with the key and one without. Needs internet access: Tor joins the real Tor network.

| Assertion | Why it matters |
|---|---|
| `tor-onion-check --print` reports the service up, with its address | Tor joined the Tor network through egress filtering, and the check that alerts on a down service reads it right |
| Tor listens on no port, and only the admin's key is in `authorized_clients/` | No SOCKS or control port for other programs; only listed admins can find the service |
| Only Tor's account has the egress rule (`ufw-tor-output`, its UID) | Egress filtering stays on for everything else |
| The workstation's Tor with the key reaches each server's SSH banner over the Tor network | The onion service works end to end, on both families |
| Without the key, no banner, and its Tor logs that it cannot decrypt the descriptor | Restricted discovery: the address alone leads nowhere |
| No admin key, a malformed key, or `tor_implementation: arti` stops the role | A run that nobody could log in after, or with a Tor that is not packaged, never starts |
| `tor_ssh_onion_enabled: false` on one server: Tor, its configuration, the service's keys and its egress chain are gone | Turning it off unpublishes the address for good |

### `molecule/strongswan/` — a real IKEv2 VPN (firewall + strongswan roles)

A Debian 13 server converges the `firewall` role with egress filtering and the `strongswan` role as an exit node (with the base role's forwarding task), for two devices: `alice-laptop`, whose `exit_via` names it, and `bob-phone`. A second Debian 13 container is the devices' Linux client: verify loads the profiles the role wrote on the controller into its strongSwan, one device at a time. Ubuntu 26.04 and Rocky Linux 10 containers run only the role's install and security-fixes check, which must refuse them: their packages lack fixes the role lists. Needs internet access and XFRM interfaces in the kernel that runs the containers (`CONFIG_XFRM_INTERFACE`). WSL2's kernel has none: from WSL2, point `DOCKER_HOST` at a Linux VM's Docker, through an SSH-forwarded socket.

| Assertion | Why it matters |
|---|---|
| `ipsec0` exists with its own `if_id` and the server's addresses; one connection per device; the service runs in its sandbox (`ProtectSystem=strict`); the server's key is 0600 | The route-based tunnel and the hardening are what the README describes |
| The profiles on the controller parse (the `.mobileconfig` as a property list, the `.sswan` as JSON) | A profile a phone cannot import is a device locked out |
| `alice-laptop` connects with AES-GCM-256, SHA-384 and X25519, gets an exit address, pings the server, reaches the internet, and is refused the metadata address; the exit node's forward block counted both | The full path works through egress filtering, and the exit goes to the internet only |
| `bob-phone`, asking for all traffic, is narrowed to the server's address | A device without `exit_via` reaches only the host, whatever its profile asks for |
| A device whose certificate the CA signed but the list does not name is refused | Each connection accepts only its own device's certificate |
| No device, a bad or repeated name, `exit_via` naming no server, a public subnet, or a server name inside the tunnel stops the role | A run that would build a VPN nobody can use, route the internet into a private range, or reissue the certificate for an address no device dials, never starts |
| On Ubuntu 26.04 and Rocky Linux 10 the role stops, naming a missing CVE, and the service is not running | Only a server with every listed fix answers the internet |
| `strongswan_enabled: false`: the service, `ipsec0`, the keys, the certificates and the configuration are gone | Turning it off closes the VPN and deletes the server's key |

### `molecule/exit_vpn/` — the exit VPN without a Mullvad account (firewall + exit_vpn roles)

Debian 13, Ubuntu 26.04 and Rocky Linux 10 converge the `firewall` role with egress filtering and the `exit_vpn` role as WireGuard exit nodes (with the base role's forwarding task), with its test switch `exit_vpn_test_no_mullvad`: everything but the daemon, which never starts and never logs in. The wireguard role does not run (only its firewall rules, which trust `wg0`): prepare joins a client network namespace to each host by a veth pair whose host end is named `wg0`, with IPv4 and IPv6 addresses, which the role routes and filters like a WireGuard client. The exit VPN's own Tailscale exit node runs too (`clients_from` lists `tailscale`; prepare installs Tailscale's package as the tailscale role does), but never enrolls: there is no tunnel and no tailnet. Connecting through Mullvad needs an account and one of its device slots, so the daemon's part is tested in the lab ([the role's README](../roles/exit_vpn/README.md)). Needs internet access: Mullvad's package comes from GitHub.

| Assertion | Why it matters |
|---|---|
| Mullvad's command line runs from `/opt/mullvad/<version>/`, the downloads are gone, the account file is root's and 0600 | The package passed its pinned hash and signature check through egress filtering, and only root holds the account number |
| The routing and namespace units run; the daemon's unit is in the namespace; the policy rules (IPv4 and IPv6), the table's two routes, the NAT rules and the `networkd` drop-in are in place | Every piece the README describes exists, on every family |
| The namespace's forward policy is `DROP`, accepting only what leaves through Mullvad's tunnel; the firewall's jump to the exit VPN's chain comes before the exit-node block | Each layer fails closed on its own, without Mullvad's firewall |
| The client's HTTPS and HTTP reach the namespace and are dropped there; its DNS is redirected towards Mullvad's resolver; the host's own route is unchanged | With the tunnel down the clients get nothing, never the host's address, and only the clients are rerouted |
| The client's lookups to the host's tunnel addresses never reach the host's resolver (a stand-in that records every query): IPv4 is sent on towards Mullvad's resolver, IPv6 is refused at once, and IPv4 is refused too with the routing unit stopped; without the exit VPN's refusals, the stand-in answers all four | The host never answers the clients' DNS itself, outside the tunnel, over IPv6 or with the redirect missing; the control shows the test would see it if it did |
| The Tailscale exit node runs in the namespace as its own account, with no capability and no tunnel device, and reads Mullvad's resolver; its account's connections to the internet and to the host's end of the veth are refused, while root's from the same namespace get out | Tailscale devices' traffic and lookups leave only through Mullvad's tunnel, never directly, and a flaw in the node holds no privilege; the control shows the refusal is the firewall's chain for that account |
| With the namespace stopped, the client's route is unreachable and its HTTPS gets no answer; started again, the route comes back | A namespace that is missing (at boot, after a crash) does not open a way out |
| Another provider (`nym`), an unknown key, no client sources, a source that is no exit node, Tailscale's clients beside the host's own Tailscale exit node, or without Tailscale or an auth key, an option in `location`, or a missing or short account number stops the role | A run that would route nobody, or pass a value on to Mullvad's command line, never starts |
| `exit_vpn: {}`: no unit, namespace, link, rule, route, NAT rule, firewall block or chain, no file of it and no Tailscale node account left | Turning it off gives the clients back the host's plain exit |

### `molecule/backup/` — backups that restore (backup role)

Debian 13 and Rocky Linux 10 converge the base role's `host-alert` and the backup role with a local repository. Debian plays a Podman host and Rocky a Docker host: prepare writes test data where a project account's volume and a Docker named volume would be (no container runtime is installed).

| Assertion | Why it matters |
|---|---|
| The four timers are enabled; `/etc/restic` is 0700 and its files 0600, root's | Backups run, and only root holds the key |
| Three backups give three snapshots, each holding the volume, the project file and `/etc` | Container volumes, where databases live, are in the backup |
| The volume restored from the latest snapshot is identical to the original | A backup is only as good as its restore |
| The weekly check passes and pruning leaves `restic_forget`'s `keep-last` (2) snapshots | The retention policy works |
| A backup with a wrong password fails and raises an alert; an overdue last success raises another | Failed and silently stopped backups are both noticed |
| `backup_enabled: false`: no `restic-*` units left, `/etc/restic` gone, the snapshots still in the repository | Turning backups off removes the credentials, never the backups |
| Against restic's REST server, append-only (side effect, run twice): the repository has exactly two keys, the host's and the pruner's; no prune units; no key left in `/run` | The backup server can prune without the host's password, and the host does not try to |
| A delete through the REST server fails with `403` and removes nothing; the pruner's key, on the server's side, prunes | An intruder on the host cannot wipe its history, and old snapshots still go |
