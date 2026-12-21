# Plan: ChirpStack, Node-RED and TimescaleDB as sample projects

**Status:** proposed (2026-12-20). D1, D2, D3 and D5 decided as recommended, D4 defaults to the recommendation, D6 (SNMP traps) is snmptrapd beside Node-RED (section 7). Phase 0 is done: rootless Node-RED can ping, traceroute (UDP), poll SNMP and receive traps, on Ubuntu and on Rocky with SELinux (section 6). Phases 2 to 4 are built, tested with Docker on a workstation, and published on Codefloe (v1.0.0; Node-RED v1.0.1 local), not yet submodules here (section 6).

## 1. Why

A LoRaWAN network server, a flow engine that turns its sensor readings and the network's own health into rows, and a time-series database that Grafana reads. Together they make an IoT and network-monitoring stack that is often run with every default left open: anonymous MQTT, a database password in the Compose file, an editor that runs arbitrary JavaScript reachable by anyone on the LAN. As samples, they show how the projects role contains each part, and they give a deployment a monitored LAN and multi-WAN gateway without a third-party service.

What it must do, at a minimum:

- Receive LoRaWAN uplinks from gateways on the LAN and store their decoded readings.
- Ping hosts on each LAN segment and probe each WAN of a multi-WAN gateway (ICMP).
- Poll devices' status by SNMP.
- Store all of it in TimescaleDB, on the same host or on a separate server such as the monitoring server, where Grafana reads it.
- Optional: discovery, DNS checks, TCP port checks, traceroute, SNMP traps.

## 2. The parts

| Part | Upstream | What we found (2026-12-20) | Fit |
|---|---|---|---|
| **ChirpStack** | [chirpstack-docker 🡽](https://github.com/chirpstack/chirpstack-docker) (MIT) | No tags or releases. Services: chirpstack, gateway-bridge (Semtech UDP, 1700/udp), gateway-bridge-basicstation (3001/tcp), chirpstack-rest-api (`--insecure`), postgres 14, redis 7, mosquitto 2. Images float on major tags (`:4`). Mosquitto is `allow_anonymous true` on 1883 with no TLS; Postgres's password is `chirpstack` in the Compose file; the API secret is a placeholder in `chirpstack.toml`; 15 regions enabled. Basic Station has `tls_cert`/`tls_key`/`ca_cert` keys, empty by default. | **Fork** (as you suggested), and harden: section 3. |
| **Node-RED** | [nodered/node-red 🡽](https://hub.docker.com/r/nodered/node-red) | The editor runs any JavaScript a user types (function nodes, the exec node), as the container's user. | A **sample of its own**, built from a pinned image with pinned nodes: section 4. |
| ChirpStack nodes | [@chirpstack/node-red-contrib-chirpstack 🡽](https://github.com/chirpstack/node-red-contrib-chirpstack) (MIT, 4.1.1) | `device-event` decodes the MQTT integration's JSON events (`application/+/device/+/event/+`); `device-downlink` enqueues over gRPC with an API token. No native modules. | In the image. |
| Network nodes | [node-red-contrib-network-tools (BRDC) 🡽](https://github.com/CervezaStallone/node-red-contrib-brdc-network-tools) (GPL-3.0-only, 3.0.0 published, 3.1.1 in the repository) | Nine nodes: ping, enhanced ping, discovery (ping, TCP connect, reverse DNS, mDNS; no ARP), performance, DNS lookup, TCP port check, traceroute, bandwidth, SNMP poll. Ping and traceroute run the system binaries. SNMP: v1 and v2c only (community strings in plain text), no trap receiver. 2 stars, about 56 downloads a week, one maintainer. | **Optional** (D3): useful breadth, but a thin maintenance base for a package that runs in the image. |
| | [node-red-node-ping 🡽](https://flows.nodered.org/node/node-red-node-ping) (Apache-2.0, Node-RED project) | Runs the system `ping`. About 3,000 downloads a week; last release several years ago (it is small). | The minimum's ping. |
| | node-red-node-snmp (Node-RED project) | Not yet read: its version, SNMPv3 support and trap receiving are phase 0 questions. | The minimum's SNMP, if it does SNMPv3. |
| | [node-red-contrib-postgresql 🡽](https://flows.nodered.org/node/node-red-contrib-postgresql) (Apache-2.0, 0.16.2) | node-postgres; parameterised queries (`$1` with `msg.params`); TLS; credentials encrypted in `flows_cred.json`. Its query template's `{{{ }}}` is unescaped, so the example flows use parameters only. | Writes to TimescaleDB. |
| **TimescaleDB** | [timescale/timescaledb 🡽](https://hub.docker.com/r/timescale/timescaledb) | Two editions: Apache 2 and Community (the Tiger Data License, TSL, the extension's default). Retention policies, compression (columnstore) and continuous aggregates are TSL-only. TSL allows self-hosting, not offering it as a database service. | A **sample of its own**, so it runs beside Node-RED or on the monitoring server: section 5. |

## 3. The ChirpStack fork

`codefloe.com/TeamHardened/chirpstack`, forked with history, with an `upstream` remote; our own `v*` tags (upstream has none), and each merge from upstream recorded in its CHANGELOG.

| Upstream | Here | Why |
|---|---|---|
| Images on major tags (`:4`, `:14-alpine`) | Exact versions, moved by a sample release | A host runs what was tested; the checked update rolls back a bad one |
| Postgres password `chirpstack` in Compose; API secret placeholder | Generated secrets (`secrets: [db_password, api_secret, mqtt_*]`), read from `/run/secrets` by a small entrypoint that exports what the TOML's `$VARIABLE` substitution expects | Nothing secret in the repository or typed by hand |
| Mosquitto anonymous, 1883 plain | A user per client (chirpstack, gateway bridge, node-red) from generated secrets, with an ACL each (the bridge `gateway/#`; Node-RED reads `application/+/device/+/event/#` and writes `.../command/down` only); 1883 on loopback for links; an 8883 TLS listener only when gateways outside the host speak MQTT | An unauthenticated broker lets anyone on the LAN inject uplinks or send downlinks to devices |
| REST API with `--insecure` | Dropped (Node-RED uses gRPC); an opt-in Compose profile without `--insecure` for those who need REST | One less listener |
| 15 regions | One, chosen in `.env` (`CHIRPSTACK_REGION`, default `eu868`), with the matching bridge topics | Less configuration to read and check |
| UI and gRPC on 0.0.0.0:8080 | `127.0.0.1:8080`: an admin port by default (SSH tunnel), optionally through the WAF; linked for Node-RED's gRPC | The UI manages devices' keys |
| Semtech UDP 1700 to anyone | `public_ports` with `interfaces:` the gateways' LAN only; the README says the protocol has no authentication and recommends Basic Station | A forged UDP packet forwarder can inject traffic |
| Basic Station 3001, no TLS | TLS with the host's certificate, client certificates optional (`tls_cert`, `tls_key`, `ca_cert`) | Gateways across untrusted networks |
| Default web login | Replaced on first start, like the WordPress sample's claim, detected from the project's files, never its name (CLAUDE.md) | A known password on a UI that holds device keys |

Its account needs almost no egress: none for LoRaWAN itself; 443 only for an integration that calls out.

## 4. The Node-RED sample

`codefloe.com/TeamHardened/node-red`, useful alone for network monitoring, with ChirpStack or without.

**Image.** A `build:` service: `FROM nodered/node-red:<exact version>`, the system `ping`, `traceroute` and (for checks) `dig`, and the nodes from a committed `package.json` and `package-lock.json` (`npm ci --omit=dev`, integrity-checked). It is built by the project's build account, so the running account needs no route to the npm registry. The palette manager is off (`editorTheme.palette.editable: false`) and `functionExternalModules: false`: a new node comes through a commit, checked and rolled back like any change.

**Editor and access.**

- `adminAuth` from a generated secret, hashed at start.
- `credentialSecret` from another, so `flows_cred.json` stays encrypted.
- The exec node is excluded (`nodesExcludes`).
- The editor listens on `127.0.0.1:1880` as an admin port. It is code execution in the container, so it is never public.
- `httpNodeAuth` covers any HTTP endpoint the flows publish, through the WAF if public.

**Example flows,** each writing to TimescaleDB with parameterised queries:

1. LAN segments: ping a list of hosts per segment; latency, loss and up/down per target.
2. Multi-WAN: one probe target per WAN (D5), and the gateway's interfaces by SNMP (`ifOperStatus`, `ifHCInOctets`).
3. SNMP status: poll a list of devices (SNMPv3 authPriv in the example, v2c as a fallback).
4. ChirpStack: `device-event` uplinks into a readings table, decoded by the device profile's codec.
5. SNMP traps, received by the sample's `snmptrapd` service (D6), into an events table.
6. Optional, with the BRDC nodes (D3): discovery, DNS, TCP port checks, traceroute.

**Its network, chosen by the admin in the `projects` entry:**

```yaml
- name: node-red
  repo: https://codefloe.com/TeamHardened/node-red.git
  secrets: [admin_password, credential_secret, db_password]
  admin_ports: [1880]
  connects_to:
    - { project: chirpstack, port: 1883 }              # MQTT events
    - { project: chirpstack, port: 8080 }              # gRPC, downlinks
    - { project: timescaledb, port: 5432, host: mon1 } # or the same host, without host:
  egress_ports:
    - { proto: icmp, dest: 192.168.10.0/24, comment: "LAN pings" }        # new: section 6, P1
    - { proto: icmp, dest: 9.9.9.9, comment: "WAN1 probe" }
    - { port: 161, proto: udp, dest: 192.168.10.0/24, comment: SNMP }
    - { port: 53, proto: udp, dest: 192.168.10.1, comment: "DNS check" }
  public_ports:
    - { port: 162, proto: udp, interfaces: [eth1], comment: "SNMP traps" } # redirected to 8162
```

The service in the sample's Compose file:

```yaml
services:
  node-red:
    network_mode: pasta          # traps keep their sender's address (S3)
    sysctls:
      net.ipv4.ping_group_range: "1000 1000"   # ping as node-red, nothing more (S1)
    cap_drop: [ALL]              # no capabilities: ping needs none
```

**Traceroute is out.** BRDC's traceroute node passed its target to `child_process.exec` unchecked up to 3.0.0 (a payload of `10.0.0.1; id > /tmp/x` ran `id` as node-red in the test stack, 2026-12-20); 3.1.0 (2026-12-08) already uses `execFile`, and the sample pins 3.1.1, where the same payload is refused. The node still cannot trace in the sample: BusyBox traceroute opens a raw socket, which Node-RED's user (UID 1000) is refused even with `cap_add: [NET_RAW]` (capabilities reach root only, and no-new-privileges ignores file capabilities). Nothing in the sample needs `NET_RAW`; the official ping node and BRDC's others were tested with no capabilities.

Each adapter's segments are reached through the host's routes. A multi-homed host already has `sysctl_rp_filter_loose_interfaces` (the base role's strict reverse-path filter drops replies that arrive on another adapter). Ingress stays per interface, as `public_ports.interfaces` does today.

## 5. The TimescaleDB sample, and Grafana

`codefloe.com/TeamHardened/timescaledb`: one Postgres with the extension, an exact image tag (`<version>-pg17`), the Community edition (D4).

- **Roles:** an owner for the schema; a writer per client (Node-RED, and ChirpStack's PostgreSQL integration if D2 keeps it) with `INSERT` only on its tables; `grafana_reader` with `SELECT` only (Grafana runs whatever SQL a dashboard holds).
- **Schema** from init scripts: hypertables for probes, SNMP polls and LoRaWAN readings, with retention and compression policies set in `.env`.
- **Placement:**
  - On the same host: Node-RED links on loopback.
  - On the monitoring server: Node-RED's `connects_to` names `host: mon1`. That travels over the WireGuard or Tailscale VPN the links already require (roles/projects/README.md, "Links to another host, over the VPN"). Postgres also requires `scram-sha-256` there; TLS stays optional, since the VPN encrypts.
- **Passwords across hosts:** generated secrets live on one host only, so a client on another host can't know them. A writer's or reader's password then comes from the vault on both sides (`{name: db_password, var: vault_timescaledb_nodered_password}`).
- **Backups:** the backup role copies files as they are (S6), so a dump service writes `pg_dump` output to a volume on a schedule ahead of the backup, and the README says to time them together.

**Grafana** (monitoring_server role, playbook change P2): its data sources are fixed today (Prometheus, Alertmanager). A new setting lists extra PostgreSQL sources, `monitoring_grafana_postgres_sources: [{name, project, port, database, user, password_var}]`. The role then adds a link from the Grafana project to that project and provisions the source read-only, with `timescaledb: true`, and the password read from Grafana's secrets with `$__file{}`, like the two it has.

## 6. Phases

**Phase 0: lab spikes**, done 2026-12-20 on Ubuntu, then Rocky for the SELinux side:

| # | Question | Result (2026-12-20) |
|---|---|---|
| S1 | Does `ping` in a rootless container reach the LAN through pasta? | **Yes**, on Podman's own mode (`pasta`) and on a Compose bridge network, once the container's `net.ipv4.ping_group_range` names the user's group (`"1000 1000"` for Node-RED). The default (`0 0`) refuses UID 1000, and a range wider than the container's mapped groups (`0 2147483647`) is refused by the kernel. pasta then pings from the host's ping socket as the account, which the host's default range (`0 2147483647` on Ubuntu 26.04 and Rocky 10) already allows. A per-account chain with `-p icmp --icmp-type echo-request -d <dest> -j ACCEPT` before the REJECT let exactly the listed destinations through; the others were logged and refused. |
| S2 | Does traceroute work through pasta? | **UDP mode, with `cap_add: [NET_RAW]`:** every hop, on both network modes; the replies come back as related traffic with no rule of their own. The egress entry is udp `33434:33534` to the destinations. **ICMP mode (`-I`) does not** (pasta answers it from a ping socket: one hop, the target), and neither does unprivileged `tracepath` (no hops). `NET_RAW` in a rootless container holds only in the container's own network namespace: what leaves goes through pasta's ordinary sockets as the account, so it cannot put forged packets on the LAN. |
| S3 | A segment on a second adapter, and SNMP traps through the low-port redirect | **Yes.** A segment behind another host interface (a veth pair into a namespace with `snmpd`) answered pings and SNMP gets through the host's routes; a port not allowed stayed blocked. A trap to the host's 162, redirected to 8162, arrived on both modes, **but only `network_mode: pasta` keeps the sender's address**; a bridge network shows an internal one. SNMPv2c traps carry no agent address of their own, so the receiving service uses `network_mode: pasta`, as the honeypot's Podman file already does (links still work there). |
| S4 | node-red-node-snmp | 2.2.0 (Apache-2.0, net-snmp 3.29): v1, v2c and v3 with noAuthNoPriv, authNoPriv and authPriv (MD5, SHA-1, SHA-224 to SHA-512; DES or AES-128). Get, set, table, subtree, walker. **No trap receiver** in it or in BRDC: D6. |
| S5 | ChirpStack's image | 4.20.2 (26 November), on Alpine 3.24, `USER nobody:nogroup`, so a shell entrypoint is possible. The TOML takes environment variables (`$VAR`) for any value. The Docker guide's login is `admin` / `admin`; since 4.18 an upgrade requires it changed. Supported Postgres versions are not documented: settled when the fork runs. |
| S6 | The backup role and a project's Postgres | It copies files as they are; a database must be dumped to a volume first or the projects stopped (`backup_stop_projects_enabled`). The TimescaleDB sample gets a dump service. |

Tested on lab-node1 (Ubuntu 26.04, Podman 5.7.0, passt 2026-01-20) and lab-rocky1 (Rocky 10.3, SELinux enforcing, Podman 6.1.4, passt 2026-07-28), with a throwaway account set up like a project's and the Node-RED 5.0.12 image or an Alpine one running as UID 1000. No SELinux denials. Both VMs were cleaned and stopped afterwards.

Found on the way, unrelated to this plan: Ubuntu 26.04's own AppArmor profile for pasta (package `passt`) refuses signals from Podman, so when the last container on a project's bridge network goes, Podman cannot stop that network's pasta and logs "rootless netns: kill network process: permission denied" (the monitoring projects hit it too). It comes from Ubuntu's packaging, not this playbook.

**Phase 1: playbook features** (one commit each, with tests):

- **P1:** `proto: icmp` in `egress_ports`, with `dest` and no `port`: echo requests only (`--icmp-type echo-request`, ICMPv6 type 128), the rule S1 tested. Traceroute needs nothing new: a udp range entry (`"33434:33534"`) already exists. Validated like the other entries, in the firewall role's owner rules and the projects role's checks; the README's "Writing Compose files for a rootless host" gains the two Compose lines ping and traceroute need (S1, S2).
- **P2:** Grafana's extra PostgreSQL sources (section 5). Built 2026-12-20 as `monitoring_grafana_postgres_sources` with `name`, `project`, `host`, `port`, `database`, `user`, `password_var` and `timescaledb`. The password reaches Grafana through a new projects feature, a secret's `services`, which mounts it into a service whose Compose file doesn't name it. The TimescaleDB sample's reader password moved to the vault (v1.0.1) so Grafana can share it. Tested in `molecule/monitoring_server`: Grafana on one host reads the sample on the other across the stand-in VPN, and its reader can't write.
- Nothing to refuse or allow in the projects role's checks: `sysctls`, `cap_add` and `network_mode: pasta` already pass them (S1–S3).

**Phase 2: the TimescaleDB sample.** **Phase 3: the ChirpStack fork.** **Phase 4: the Node-RED sample.** For each:

- its repository with README, LICENSE and CHANGELOG, tagged `v1.0.0`;
- a submodule here, with `samples_pinned`;
- a row in samples/README.md;
- an entry in CHANGELOG.md.

**Phase 5: a Molecule scenario** (`molecule/iot_samples`, like `monitoring_samples`):

- the three projects on Podman;
- a simulated uplink published to MQTT arrives as a row;
- a ping and an SNMP poll of a container on a test network arrive as rows;
- Grafana's source answers a query.

Then a full run on a lab VM, with a real gateway if you have one on the lab LAN.

**Built so far** (2026-12-20, each a repository under `samples/`, pushed to Codefloe, not yet a submodule): what each was tested with, on Docker on a workstation, end to end:

- **TimescaleDB:** the writer may only insert and the reader only select (and is refused an insert); the superuser and other databases are refused over TCP; retention and compression policies; a dump and a restore; a stop in 2 seconds.
- **Node-RED:** pings of a reachable and an unreachable target, SNMP polls, a v2c trap, an SNMPv3 inform and an SNMPv3 trap from a listed engine ID become rows; a wrong community, a wrong pass phrase and an unlisted engine ID are dropped; a ChirpStack-shaped uplink on MQTT becomes a row; the network-tools build loads every node but traceroute. No capabilities at all.
- **ChirpStack:** the admin's password hash matches the secret and not `admin` on the first start; ChirpStack's role is not a superuser; the broker refuses anonymous clients and each forbidden topic (Node-RED reading gateway traffic or forging an uplink, the bridge reading applications); a Semtech UDP packet reaches ChirpStack under the region's prefix, and another region set in `.env` is the one configured; Basic Station answers TLS 1.3 only; 1,114 device profiles import into the read-only container; a dump restores.

Changes from section 3: the REST proxy is dropped outright (no profile), and the default login is replaced by `set-password` on every start, which also applies the schema, so nothing listens before it (the secret is where the password lives). Basic Station is a second Compose file in the projects entry's `compose_file`, not a profile.

## 7. Decisions

| # | Question | Decision |
|---|---|---|
| D1 | Repositories: three samples (chirpstack fork, node-red, timescaledb), or one combined fork | **Three.** Each runs as its own project and account, so Node-RED's wide egress (ICMP, SNMP to whole segments) never belongs to the account that holds the LoRaWAN keys, and TimescaleDB can move to the monitoring server alone. Node-RED is also useful without LoRaWAN. |
| D2 | What writes LoRaWAN data: Node-RED alone, or also ChirpStack's PostgreSQL integration | **Node-RED alone.** One writer, one schema we define as hypertables. The integration's tables are ChirpStack's own design, need a database of their own, and add a second writer across hosts. |
| D3 | Network nodes: the Node-RED project's own (ping, SNMP) in the image, BRDC optional; or BRDC as the base | **Official nodes in the image; BRDC behind a build argument**, off by default. BRDC has one maintainer and SNMP v1/v2c only. |
| D4 | TimescaleDB edition: Community (TSL: retention, compression) or Apache 2 | **Community.** Retention policies are what keep a monitoring database from filling the disk; TSL allows self-hosting. |
| D5 | Multi-WAN probing: probe targets routed per WAN by the gateway (static routes there), plus SNMP of its interfaces; or source-bound probes from the host | **Gateway-routed targets.** It is how multi-WAN gateways monitor themselves, and a rootless container cannot choose the host's outbound interface per probe (pasta binds one per container). |
| D6 | SNMP traps: no Node-RED node from the Node-RED project receives them (S4) | **`snmptrapd`** from net-snmp, a small service of the Node-RED sample: mature, and it takes SNMPv3 (authPriv) traps and informs. It shares Node-RED's network namespace (`network_mode: "service:node-red"`), so the trap keeps its sender's address (S3) and reaches Node-RED inside the namespace, never through the host; the exact hand-over (Node-RED's local HTTP endpoint, behind `httpNodeAuth`, or a shared file) is settled while building. SNMPv3 users come from generated secrets; a v2c community only when an entry asks for one. |
