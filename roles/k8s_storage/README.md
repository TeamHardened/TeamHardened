# Role: k8s_storage

Installs Longhorn node prerequisites on each Kubernetes cluster node so that
[Longhorn 🡽](https://longhorn.io/) (a CNCF project) can be deployed via its Helm chart
after cluster bootstrap.

## What this role does

Longhorn is a distributed block storage system for Kubernetes. It provides replicated
PersistentVolumes using iSCSI as the volume frontend and NFS for ReadWriteMany (RWX)
volumes. This role satisfies the node-level OS prerequisites that Longhorn requires
before its Helm chart is applied:

- Installs `open-iscsi` (Debian/Ubuntu) or `iscsi-initiator-utils` (RHEL) or
  `open-iscsi` (SUSE) — Longhorn uses iSCSI to attach block volumes to pods
- Installs `nfs-common` / `nfs-utils` / `nfs-client` — required for Longhorn RWX
  volumes provisioned via the NFS provisioner
- Enables and starts `iscsid` — Longhorn Engine cannot attach volumes without it

The Longhorn Helm chart itself is applied separately after cluster bootstrap:

```bash
helm repo add longhorn https://charts.longhorn.io
helm repo update
helm install longhorn longhorn/longhorn \
  --namespace longhorn-system \
  --create-namespace
```

## Prerequisites

- `container_mode: kubernetes` — this role is designed for Kubernetes workloads only
- `k8s_storage_enabled: true` — the role skips itself entirely unless this is set
- At least 2 inventory hosts — Longhorn replicates data across nodes

## Enabling the role

The role is **disabled by default** (`k8s_storage_enabled: false`) so that single-node
or compose deployments are unaffected. Set it in `group_vars/all/advanced.yml`:

```yaml
k8s_storage_enabled: true
k8s_storage_mode: longhorn    # only valid value
```

Then define volumes as PersistentVolumeClaims in your Kubernetes manifests or Helm
values after the Longhorn chart is installed. The `k8s_storage_volumes` variable in
`advanced.yml` is reserved for future Ansible-managed PVC creation; it is not used
by this role today.

## Variables

All variables are defined in `group_vars/all/advanced.yml` .

| Variable | Default | Description |
|---|---|---|
| `k8s_storage_enabled` | `false` | Master switch. Must be explicitly set to `true`. |
| `k8s_storage_mode` | `longhorn` | Storage backend. Only `longhorn` is supported. |
| `longhorn_manager_port_start` | `9500` | Longhorn Manager API and gRPC port range start. UFW-restricted to inventory peer IPs only. |
| `longhorn_manager_port_end` | `9503` | Longhorn Manager API and gRPC port range end. |
| `longhorn_iscsi_port` | `3260` | iSCSI data replication port. UFW-restricted to inventory peer IPs only. |

## Firewall

Longhorn cluster traffic must not be reachable from the public internet. When
`egress_filtering_enabled: true`, the firewall role automatically adds egress rules
to allow outbound Longhorn ports to inventory peer IPs only. Inbound rules are managed
by the `k8s_storage/tasks/firewall.yml` sub-task, which restricts the Longhorn Manager
port range and iSCSI port to inventory host IPs.

## Post-quantum cryptography status

Longhorn's inter-node replication traffic is not encrypted in transit by default.
Longhorn does not currently expose a TLS option for its gRPC or iSCSI traffic.
Until Longhorn adds TLS support, ensure all cluster nodes communicate over a private
network interface (VPN or dedicated VLAN), not a public one.

**At rest:** LUKS on the block devices used by Longhorn bricks provides AES-256
encryption, which is safe against Grover's algorithm at the current key size.

See `PQC_ROADMAP.md` at the repository root for the overall migration timeline.
