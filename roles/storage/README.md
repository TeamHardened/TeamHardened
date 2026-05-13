# Role: storage

Deploys GlusterFS replicated storage across all Docker Swarm nodes so that persistent data volumes are available on every node that might schedule a given service.

## Why GlusterFS

GlusterFS is a user-space distributed filesystem (FUSE-based) that replicates data peer-to-peer across all nodes. It was chosen over alternatives for this playbook for the following reasons:

- **No dedicated infrastructure** — every swarm node is both a storage server and client; there is no separate storage cluster to manage
- **Available in standard repos** on all four target distros (with minor repo additions noted below)
- **Works on shared OS disks** — no dedicated block device required (though one is recommended for production)
- **Survives node failures** — a replica-2 volume continues serving reads and writes when one node is down; replica-3 survives two
- **Plain POSIX mount** — Docker sees a local directory; no special volume plugin required

**Ceph** is a stronger choice at enterprise scale (better performance under heavy write load, CRUSH-map placement control, S3-compatible object gateway). It is planned as an alternative backend (`storage_backend: ceph`) but is not yet implemented. The architecture is already designed for it: `main.yml` will dispatch to `backend_{{ storage_backend }}.yml` when Ceph support is added.

## How Docker Swarm services use the volumes

Each node FUSE-mounts its GlusterFS volumes at `storage_mount_base/<name>` (e.g. `/mnt/gluster/myapp-data`). Docker Swarm stacks reference this path using a `local` bind volume:

```yaml
# In your docker-compose.yml (Swarm stack)
volumes:
  myapp-data:
    driver: local
    driver_opts:
      type: none
      device: /mnt/gluster/myapp-data
      o: bind
```

When Swarm reschedules a service to a different node, the data is already present on that node — no migration or sync step is needed.

## Enabling the role

The role is **disabled by default** (`storage_enabled: false`) so that single-node or compose deployments are unaffected. Set it in `group_vars/all.yml`:

```yaml
storage_enabled: true
```

Then define at least one volume:

```yaml
storage_volumes:
  - name: myapp-data
    mode: "0750"
    owner: root
    group: docker-projects
```

Run with:
```bash
ansible-playbook playbook.yml -i inventory/hosts.ini --tags storage --ask-vault-pass
```

## Variables

All variables are defined in `group_vars/all.yml`.

| Variable | Default | Description |
|---|---|---|
| `storage_enabled` | `false` | Master switch. Must be explicitly set to `true`. |
| `storage_mount_base` | `/mnt/gluster` | Base path where volumes are FUSE-mounted on each node. Docker bind-mounts point here. |
| `storage_brick_base` | `/data/gluster` | Base path where GlusterFS stores brick data. Ideally a dedicated block device. |
| `storage_replica_count` | `2` | File copies across nodes. 2 = survives 1 failure; 3 = survives 2. Must not exceed inventory host count. See **Split-brain** warning below. |
| `storage_gluster_port` | `24007` | glusterd management port (peer probing, volume admin). UFW-restricted to inventory hosts only. |
| `storage_brick_port_start` | `49152` | Start of port range for brick data replication traffic. |
| `storage_brick_port_end` | `49251` | End of brick port range. 100 ports supports up to 100 volumes. |
| `storage_volumes` | `[]` | List of volumes to create. See schema below. |
| `storage_tls_enabled` | `false` | *(Planned)* Enable TLS for GlusterFS management and data traffic. Not yet implemented. |

**Volume schema:**
```yaml
storage_volumes:
  - name: myapp-data           # Volume name; becomes a subdirectory of storage_mount_base
    mode: "0750"               # Permissions on the mount point directory
    owner: root                # Mount point owner
    group: docker-projects     # Mount point group
```

## Distro-specific notes

| Distribution | What packages.yml does |
|---|---|
| Debian 12 | Installs from default repos; enforces the shipped AppArmor profile |
| Ubuntu 26.04 | Enables the `universe` repository first, then installs; enforces AppArmor profile |
| Rocky / AlmaLinux 9 | Enables CRB (CodeReady Builder) repo before installing; sets `virt_use_fusefs` SELinux boolean; labels brick dirs with `glusterd_brick_t` |
| openSUSE Leap 16.0 | Adds the OBS `filesystems` repository; sets `virt_use_fusefs` SELinux boolean; labels brick dirs |

## Adding a new swarm node

Re-run the playbook against **all** swarm hosts — not just the new one:

```bash
ansible-playbook playbook.yml -i inventory/hosts.ini --tags docker,storage --ask-vault-pass
```

Existing nodes need their firewall updated with the new peer's IP and need to probe the new node into the trusted pool. Running only against the new host leaves existing nodes unaware of it.

## Replacing a failed node (manual procedure)

Node replacement cannot be safely automated — `gluster volume replace-brick` with incorrect arguments can cause data loss. Perform these steps manually:

1. Provision the replacement host with the playbook (installs glusterd, probes into the pool, mounts volumes).
2. On the manager node (`groups['all'][0]`), for each volume:
   ```bash
   # Identify the dead node's brick path
   gluster volume info VOLNAME

   # Replace it with the new node's brick
   gluster volume replace-brick VOLNAME \
     DEAD_HOST_IP:/data/gluster/VOLNAME/brick \
     NEW_HOST_IP:/data/gluster/VOLNAME/brick \
     commit force

   # Trigger self-heal to sync data to the new brick
   gluster volume heal VOLNAME
   ```
3. Monitor heal progress:
   ```bash
   gluster volume heal VOLNAME info
   ```

## Split-brain warning (`storage_replica_count: 2`)

A replica-2 volume on a two-node cluster (1 manager + 1 worker) enters **split-brain** if both nodes are writing when a network partition occurs. Split-brain means each node has a different version of a file and GlusterFS cannot determine which is correct.

**Detection:** `gluster volume heal VOLNAME info split-brain`

**Recovery:** `gluster volume heal VOLNAME split-brain source-brick HOST:/path` (manual; choose which version to keep)

**Recommendation:** Use `storage_replica_count: 3` with at least 3 swarm nodes in production to eliminate split-brain. A replica-3 volume uses an arbiter-based quorum and can always determine the correct file version.

## Encryption

**In transit:** GlusterFS supports TLS for management and data channels. Set `storage_tls_enabled: true` when this is implemented (planned). Until then, ensure all swarm nodes communicate over a private network interface, not a public one. The UFW rules restrict GlusterFS ports to inventory host IPs only.

**At rest:** GlusterFS does not encrypt brick data on disk. For at-rest encryption, configure LUKS on the block device used for `storage_brick_base` before running this playbook. The brick base directory is then created on the encrypted filesystem.

## Post-quantum cryptography status

**In transit (when `storage_tls_enabled: true` is implemented):**

GlusterFS TLS uses X.509 certificates. If those certificates use RSA or ECDSA — the default for most CA tooling today — they are broken by Shor's algorithm on a CRQC. An adversary recording inter-node replication traffic could later decrypt all replicated data (harvest-now-decrypt-later).

**Requirement for implementation:** When `storage_tls_enabled` is implemented, generate the GlusterFS certificates using **ML-DSA (NIST FIPS 204)** or a hybrid RSA+Dilithium scheme from the outset rather than retrofitting post-quantum certificates later. Use short validity periods (≤ 1 year).

**At rest:** LUKS uses AES-256 (symmetric), which is safe against Grover's algorithm at the current key size. No change needed for at-rest encryption.

See `PQC_ROADMAP.md` at the repository root for the overall migration timeline.
