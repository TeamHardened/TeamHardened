# Example: monitoring and backups on a home NAS

Your servers run in the cloud, and a NAS at home has space and spare memory. This example puts two jobs on it: part of the **monitoring** (Prometheus, Alertmanager, Grafana) and the **backup storage** your servers' restic backups go to. It walks through both ways to do it, the network between the NAS and the servers, the heartbeat that tells you when alerting stops, and what to do when something is lost.

It was tested on a QNAP NAS (Container Station, Docker 27, Compose v5) and on a stand-in Debian machine with Docker CE, both on Tailscale.

## Two ways to use the NAS

| | **A hardened VM on the NAS** (recommended) | **The NAS's own containers** |
|---|---|---|
| What runs | a virtual machine with a [supported distribution](../distributions.md), provisioned by this playbook like any server | the samples, unchanged, in the NAS's container app (Synology Container Manager, QNAP Container Station) |
| Needs | a NAS that runs VMs (Synology VMM and QNAP Virtualization Station do on most x86 models), and about 2 GB of memory for it | Docker with Compose 2.24 or later |
| Protection | the whole design: an account and ID range per service, firewall rules naming who may connect, audit, updates with rollback | the samples' container hardening (read-only, no capabilities, not root, pinned images); the NAS itself runs a root Docker daemon on firmware this project doesn't harden |
| Updates | automatic, with a health check and rollback | you copy a new bundle and start it |

Choose the VM when the NAS can run one. The containers are for models without VM support, or without the memory to spare.

Either way, the NAS now holds things worth stealing: the password your servers' exporters check, a map of every host, and your backups. Keep its admin interface off the internet, apply its firmware updates promptly, and give its admin account a strong password and two-factor login.

## The network: a tailnet

The NAS and your servers talk over a VPN, never over the internet: the monitoring and backup traffic carries passwords. This example uses Tailscale, which the NAS vendors package as an app. WireGuard works as well, with the NAS as a peer of the [wireguard role](../../roles/wireguard/README.md).

1. **Install Tailscale on the NAS** from its app store, and sign it in to your tailnet. Note its `100.x` address (`tailscale ip -4`, or the app's page).
2. **Enroll the servers** with the [tailscale role](../../roles/tailscale/README.md): in the deployment's `settings.yml` (or per host in `hosts.yml`):

   ```yaml
   tailscale_enabled: true
   tailscale_tags: ["tag:servers"]
   ```

   and the auth key in the vault (`vault_tailscale_authkey`, reusable if it enrolls several servers).
3. **Write the tailnet's access rules.** The servers trust their whole `tailscale0` interface, so the tailnet's rules decide who reaches what. Allow only the ports each side needs. For the NAS's containers running Alertmanager and the backup storage:

   ```json
   "tagOwners": { "tag:servers": ["autogroup:admin"], "tag:nas": ["autogroup:admin"] },
   "acls": [
     { "action": "accept", "src": ["tag:servers"], "dst": ["tag:nas:9093,8000"] },
     { "action": "accept", "src": ["tag:servers"], "dst": ["tag:servers:9100"] },
     { "action": "accept", "src": ["tag:nas"],     "dst": ["tag:servers:9095"] }
   ]
   ```

   9093 is Alertmanager (Prometheus sends to it, Grafana reads it), 8000 the backup storage, 9100 the servers' exporters (Prometheus scrapes them), and 9095 the alert bridge on the server that delivers the NAS's alerts. With Prometheus on the NAS, it scrapes the exporters instead: `tag:nas` → `tag:servers:9100`. With Grafana there, your laptop needs to reach it on 3000. See [Tailscale's ACL syntax 🡽](https://tailscale.com/kb/1018/acls) for tags and rules.

## Form 1: a hardened VM on the NAS

The VM is a server like your cloud ones, so everything is settings.

1. **Create the VM** in the NAS's VM app: 2 GB of memory, and a disk for the system (about 25 GB) plus the backups you expect to keep. Install a supported distribution from its ISO, and run the playbook's first run against it as for any new server ([Quick start](../../README.md#quick-start)).
2. **Give it its jobs**, in `hosts.yml`:

   ```yaml
   nas-vm:
     ansible_host: 100.101.102.103        # its tailnet address once enrolled
     tailscale_enabled: true
     tailscale_tags: ["tag:nas"]
     monitoring_enabled: true
     projects:
       - name: rest-server-backup
         repo: https://codefloe.com/TeamHardened/rest-server-backup.git
         secrets: [prune_password]
         peer_ports:
           - { port: 8000, proto: tcp, comment: "restic REST from backup clients" }
   ```

   and put it in `[monitoring_server]`. It runs all three monitoring services by default (`monitoring_services`); a cloud host can take some of them instead ([services on several hosts](../../roles/monitoring_server/README.md#placement)).
3. **Point the backups at it** ([rest-server-backup](../../samples/rest-server-backup/README.md) has the logins and the pruner's key):

   ```yaml
   backup_enabled: true
   backup_restic_repo: "rest:http://100.101.102.103:8000/{{ inventory_hostname }}/"
   backup_repository_append_only: true
   ```

The backups live on the VM's disk, so the NAS protects them through the VM: its snapshots of the VM, and its backup app for the copy away from home ([below](#snapshots-and-a-copy-away-from-home)). A copy of the whole VM holds the VM's secrets too (the pruner's key, the monitoring password), so encrypt that copy with the backup app's own encryption.

Everything else in this example (the heartbeat, recovery) is the same as for the containers below.

## Form 2: the NAS's own containers

The playbook can't log in to the NAS, so it writes a **bundle** on your computer, and you copy it there. Each run writes it again when something changed; the bundle before is kept beside it.

### The monitoring

1. **Say where each service runs.** Here Alertmanager runs on the NAS, and Prometheus and Grafana on a cloud server, `mon1`. In `settings.yml`:

   ```yaml
   monitoring_enabled: true
   monitoring_outside_sites:
     - name: home-nas
       vpn_address: 100.101.102.103       # the NAS on the tailnet
       services: [alertmanager]
       alert_bridge_host: mon1            # delivers the NAS's alerts
   ```

   and on `mon1` in `hosts.yml`: `monitoring_services: [prometheus, grafana]`. Any of the three can run on the NAS; across the hosts and sites there must be at least one Prometheus, exactly one Alertmanager and at most one Grafana.
2. **Run the playbook.** It writes the bundle to `.monitoring-sites/home-nas/` in the deployment directory, private (0700) and kept out of git.
3. **Copy it to the NAS**, into a folder only the NAS's admin can open, for example `/share/<share>/monitoring/home-nas` on a QNAP (File Station, `scp`, or a USB stick).
4. **Start it**, in an SSH session on the NAS, in that folder:

   ```bash
   chmod 700 .
   sh check.sh && docker compose up -d --wait
   docker compose ps
   ```

   `check.sh` checks every configuration file in the image that will run it, and that each service can read its password files. Lock the folder (`chmod 700 .`), never the files inside it: Docker hands each password file to its container with the file's own owner and mode, and the services don't run as root, so a file only its owner may read (`chmod 600`) leaves them signed out. The bundle's `README.txt` has these steps too.

`docker compose ps` should show the service `healthy`, on the NAS's tailnet address. On `mon1`, Prometheus' targets page then lists `home-nas:alertmanager` as up.

### The backup storage

Run [rest-server-backup](../../samples/rest-server-backup/README.md) with plain Compose, as its README describes for a machine the playbook doesn't provision: a login per host, the pruner's key in a file, and `docker compose up -d`. Change its `ports:` line to publish on the NAS's tailnet address only (`"100.101.102.103:8000:8000"`), never on the LAN: there is no firewall rule on the NAS to narrow it. Then point the servers at it with the same three settings as in Form 1.

## The heartbeat

Nothing tells you when the alerting itself stops: a NAS that's offline, a stopped Alertmanager or a stuck mail queue all look like a quiet night. So the server with the alert bridge (`mon1` here) pings an outside check service every 5 minutes, but only while alerts are flowing ([The heartbeat](../../roles/monitoring_server/README.md#the-heartbeat)).

1. Create a check at a service such as [Healthchecks.io 🡽](https://healthchecks.io/): period 5 minutes, grace time 10. Have it email you, or notify an app on your phone.
2. Put its ping URL in the vault as `vault_monitoring_heartbeat_url` (the first run asks for it).

The ping goes out from the server: neither the NAS nor the servers need to be reachable from the internet. In the test, stopping the NAS's Alertmanager stopped the pings within 10 minutes, and the check service emailed after 15. Starting it again brought them back within 2 minutes.

## Snapshots, and a copy away from home

The backup storage is append-only: a server can add backups, never delete one, so an intruder on a server can't destroy its history. Two risks remain, and the NAS covers both with its own tools.

- **The pruner's key.** The storage removes old backups itself, with a key that opens every repository. Whoever takes over the NAS has it. Turn on the NAS's **read-only snapshots** of the share that holds the repositories (Synology Snapshot Replication, QNAP Snapshots), kept for a few weeks: a snapshot can't be changed from inside the share.
- **Losing the house.** Fire, theft or a flood takes the NAS and its snapshots. Copy the repositories away from home: the NAS's **cloud sync** of that share to a bucket (Synology Cloud Sync, QNAP HBS 3), or `restic copy` to a second repository. The repositories are encrypted on the servers before they're sent, so the copy holds only ciphertext.

The monitoring's own data is in the NAS's Docker volumes `monitoring_*` (Form 2) or in the VM (Form 1, covered by its backups). Losing it costs the metrics history and any silences, nothing more. To keep it, back it up with the NAS's tools, or with a throwaway container while the service is stopped:

```bash
docker compose stop
docker run --rm --user 0 --network none --entrypoint tar \
  -v monitoring_alertmanager-data:/data -v "$PWD/../backup":/backup \
  prom/alertmanager:<the bundle's tag> czf /backup/alertmanager-data.tgz -C /data .
docker compose start
```

Restoring is the same with `xzf` into the emptied volume, the service stopped.

## Updates

| | Form 1 (the VM) | Form 2 (the containers) |
|---|---|---|
| A new image | the playbook's update changes the pinned digest; the server's updater pulls it, checks the service's health and rolls back on failure | the next run writes a new bundle and keeps the previous one as `home-nas.previous` on your computer; copy the new one to the NAS beside the running one, then `sh check.sh && docker compose up -d --wait` in it |
| Rolling back | automatic | `docker compose up -d --wait` in the previous folder |
| A configuration change | checked, then applied, on the run | a new bundle, checked when it's written and again by `check.sh` |

The Compose project is always named `monitoring`, so a new bundle takes over the running services and keeps their data volumes; so does a rollback.

## When something is lost

| What | Form 1 | Form 2 |
|---|---|---|
| **The NAS** | a new VM on any NAS or server, the playbook's first run, then its backups restored | the bundle copied to any machine with Docker and the same tailnet address (or a new `vpn_address` and a run); the volumes from the NAS's backup |
| **A cloud server** | rebuild it (`launch.yml`), run the playbook, restore its projects' data from its backups | the same |
| **A cloud server, and the NAS with it** | from the copy away from home, below | the same |

**Restoring a cloud server with the NAS gone.** The server's backups are in the copy away from home, and its restic password is in your vault (`vault_backup_restic_password`), not on the NAS.

1. Rebuild the server and run the playbook, without the backup settings pointing at the lost NAS.
2. On the server, open the copy directly, with the password from your vault:

   ```bash
   sudo -i
   export RESTIC_REPOSITORY="s3:s3.example.com/nas-copy/<host>"   # where the NAS synced it
   export AWS_ACCESS_KEY_ID=... AWS_SECRET_ACCESS_KEY=...          # the bucket's read key
   read -rs RESTIC_PASSWORD; export RESTIC_PASSWORD                # from the vault
   restic snapshots
   restic restore latest --tag nightly --target /tmp/restore
   ```

3. Stop each project, copy its volumes back from `/tmp/restore`, start it ([Restoring](../../roles/backup/README.md#restoring)).
4. Set up new backup storage (a new NAS, or another target) and point the servers at it again.

Try this once while nothing is lost: it is the only proof the copy works.

## Trade-offs

- **One box, two jobs.** A NAS that's taken over or dead hits the monitoring and the backups at once. In Form 1 the two run as separate accounts; two VMs separate them further, memory permitting.
- **A site's services answer anyone on the tailnet with the password.** A provisioned server names the one host that may connect; the NAS's containers can't. The tailnet's access rules are the narrowing.
- **The NAS's firmware is outside this project.** Its root Docker daemon, apps and admin interface are the vendor's; Form 1 limits that to the hypervisor.
