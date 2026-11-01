# Role: k8s_storage

![Layer: workloads](../../docs/diagrams/layer-workloads.svg)

## In one sentence

Prepares each Kubernetes node for [Longhorn 🡽](https://longhorn.io/), which keeps a copy of every volume on several nodes so a pod's data survives losing one of them; Longhorn itself is then installed from its Helm chart.

**Assumes:** `container_platform: kubernetes` and at least two nodes. **Builds on:** the [base](../base/README.md) role, whose disabled services it keeps disabled, and [WireGuard](../wireguard/README.md) or [Tailscale](../tailscale/README.md) for a private network between the nodes. Off by default (`k8s_storage_enabled`).

## Concepts

### Replicated volumes

<details>
<summary>Longhorn across the nodes</summary>

On each Kubernetes node this role installs what Longhorn needs from the host: iscsid and the NFS client, with rpcbind switched off because NFSv4 needs none. Longhorn itself is installed afterwards from its Helm chart, at a pinned version, and keeps a replica of each volume on several nodes. The replication between nodes is not encrypted, so keep the nodes on a private network (WireGuard, Tailscale or a VLAN), and encrypt volumes at rest with a LUKS StorageClass.

</details>

![Longhorn across the nodes](diagrams/longhorn.svg)

A pod's data normally lives on the disk of the node it runs on; if that node dies, so does the data. Longhorn turns each volume into **replicas** on several nodes and serves it to the pod over iSCSI (shared, ReadWriteMany volumes over NFS). The host needs the iSCSI daemon and the NFS client for that, which is all this role installs.

### Traffic to keep private

Longhorn copies volume data between nodes without encrypting it. On a shared or public network anyone on the path could read it. Keep the nodes on a private network (a WireGuard mesh, a tailnet, a VLAN) and encrypt volumes at rest.

## How this project hardens it

### Security threats addressed

| Threat | Mitigation in the code |
|---|---|
| A network service the storage stack drags in | [rpcbind switched off again](tasks/main.yml#L52 "§doc k8s_storage.rpcbind"): NFSv4 needs no portmapper |
| An unreviewed Longhorn release | the Helm command [pins `longhorn_chart_version`](../common/defaults/main/k8s_storage.yml#L5 "§doc k8s_storage.settings"), a release at least 7 days old |
| Replication traffic read on the network | a private network between the nodes, and Longhorn's LUKS-encrypted volumes ([below](#post-quantum-cryptography-status)) |
| Longhorn's ports reached from elsewhere | with egress filtering, they are allowed out to the inventory's peers only ([the egress rules](../firewall/tasks/egress.yml)) |

### Security measures in detail

<details id="prerequisites">
<summary><strong>The node prerequisites</strong></summary>

> **The iSCSI initiator (`open-iscsi`, `iscsi-initiator-utils` on RHEL) with `iscsid` running, and the NFS client.**
>
> Without `iscsid`, Longhorn creates volumes that pods cannot attach. The NFS client packages pull in `rpcbind`, which listens on port 111 on every address; the base role disables it, but these packages are installed later in the same play and start it again, so this role switches it off too.
>
> **In the code:** [what the role sets up](tasks/main.yml#L2 "§doc k8s_storage.overview"), [rpcbind](tasks/main.yml#L52 "§doc k8s_storage.rpcbind"), [iscsid](tasks/main.yml#L68 "§doc k8s_storage.iscsid").

</details>

<details id="firewall">
<summary><strong>Firewall</strong></summary>

> **Longhorn's traffic runs between pods on the cluster network; the host firewall opens nothing inbound for it.**
>
> With `firewall_egress_enabled`, the firewall role allows the Longhorn Manager ports (`longhorn_manager_port_start`–`_end`, 9500–9503) and iSCSI (`longhorn_iscsi_port`, 3260) out to the inventory's peers only.
>
> **Configurable:** `longhorn_manager_port_start`, `longhorn_manager_port_end`, `longhorn_iscsi_port`. **In the code:** [the settings](../common/defaults/main/k8s_storage.yml#L5 "§doc k8s_storage.settings").

</details>

<details id="post-quantum-cryptography-status">
<summary><strong>Encryption in transit and at rest</strong></summary>

> **Longhorn does not encrypt replication; encrypt volumes at rest with a LUKS StorageClass.**
>
> A StorageClass with `encrypted: "true"` and a key secret makes Longhorn encrypt each volume with LUKS (AES-256, safe against quantum attacks at that key size). In transit, rely on the private network between the nodes.

</details>

## On your runtime

Kubernetes only; on Compose hosts the role does nothing (`k8s_storage_enabled` stays false).

## Check it yourself

```bash
systemctl is-active iscsid rpcbind.socket
```

`active`, then `inactive`. After installing Longhorn: `kubectl -n longhorn-system get pods` all `Running`.

## Running it

1. Set [`k8s_storage_enabled: true`](../common/defaults/main/k8s_storage.yml#L5 "§doc k8s_storage.settings") and run the playbook on all nodes.
2. Install Longhorn, at the pinned version the role prints:

   ```bash
   helm repo add longhorn https://charts.longhorn.io
   helm repo update
   helm install longhorn longhorn/longhorn --version 1.13.0 \
     --namespace longhorn-system --create-namespace
   ```

3. Longhorn's web UI (`longhorn-frontend` service) has **no login**: reach it with `kubectl port-forward` only, never through an Ingress without authentication in front.

To bump the chart, read Longhorn's release notes, wait at least 7 days after a release, set `longhorn_chart_version` and `helm upgrade`.

## Where it lives in the code

- **Settings:** [on or off, ports, chart version](../common/defaults/main/k8s_storage.yml#L5 "§doc k8s_storage.settings").
- **The tasks:** [what the role sets up](tasks/main.yml#L2 "§doc k8s_storage.overview") · [rpcbind off](tasks/main.yml#L52 "§doc k8s_storage.rpcbind") · [iscsid](tasks/main.yml#L68 "§doc k8s_storage.iscsid")
- **Tests:** none: Longhorn needs iSCSI kernel modules and several nodes. The prerequisites were run by hand on Debian 13 and Rocky Linux 10 containers (rpcbind inactive, iscsid active).

## Trade-offs

- **Replication is unencrypted** on the network.
- **The UI has no authentication** of its own.
- **Turning the role off does not uninstall** the prerequisites or Longhorn.
- **Longhorn's pods are privileged** (they manage the nodes' disks): a compromised Longhorn is a compromised node.

## Going further

- [Longhorn documentation 🡽](https://longhorn.io/docs/): installation, encrypted volumes and backups.
