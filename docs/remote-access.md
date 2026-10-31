# Choosing a remote-access role

Four optional roles change how people reach this host. They solve different problems, so the right choice depends on **who** needs to connect and **to what**. All four are off by default; with none of them, admins connect to the public SSH port (key + TOTP, rate-limited by UFW) and everything else stays closed.

<details>
<summary>Choosing a remote-access role</summary>

Three questions lead to one of four roles. Who needs to connect? If the public, to a website or API published from a container: cloudflared, an outbound tunnel to Cloudflare with no inbound port and the host IP hidden. If only your admins, for SSH and admin tools: is hiding the SSH port from scanners enough? If yes: knockd, which keeps SSH closed until a client sends the secret knock. If no, because you also want private access to admin web UIs or traffic between hosts: is it OK to depend on a coordination server? If yes, Tailscale’s service or self-hosted Headscale: tailscale, which handles NAT and changing IPs with login through an identity provider. If no, everything self-managed: wireguard, a kernel WireGuard mesh that needs static IPs or DDNS.

</details>

![Choosing a remote-access role](diagrams/remote-access-choice.svg)

| Role | Solves | Leaves the public SSH port open? | Depends on | Trade-off |
|---|---|---|---|---|
| [knockd](../roles/knockd/README.md) | Scanners and bots never see SSH | No: closed until a valid knock, then opened for that one IP | Nothing beyond a knock client | The knock sequence is a shared secret sent in clear text; it hides SSH but does not encrypt anything. Plan [lockout recovery](../roles/knockd/README.md#recovering-from-lockout) first. |
| [tailscale](../roles/tailscale/README.md) | Private access to SSH and admin tools from anywhere, also behind NAT | Yes (combine with knockd to close it) | Tailscale's coordination service ([not FOSS](../NON_FOSS.md)) or self-hosted Headscale | Tailscale SSH, when enabled, is a second SSH path that skips key + TOTP; see [Tailscale SSH](../roles/tailscale/README.md#tailscale-ssh). |
| [wireguard](../roles/wireguard/README.md) | Encrypted mesh between your hosts and admin workstations | Yes | Nothing: plain WireGuard, keys managed by Ansible | Peers need reachable addresses (static IPs or DDNS); see [WireGuard vs Tailscale](../roles/wireguard/README.md#wireguard-vs-tailscale). |
| [cloudflared](../roles/cloudflared/README.md) | Publishing web services without opening ports 80/443 | Yes (it is not an admin-access tool) | Cloudflare ([not FOSS](../NON_FOSS.md)), which terminates TLS and sees the traffic | Put [BunkerWeb](../roles/bunkerweb/README.md) behind it as the WAF. |

**Combining them.** The roles are independent and can run together. Common combinations:

- **knockd + tailscale** (the setup [knockd's README](../roles/knockd/README.md#recommended-tailscale-alongside-port-knocking) recommends): the public SSH port stays closed, admins and Ansible connect over the tailnet, and the knock is the fallback if the tailnet is down.
- **cloudflared + tailscale or wireguard**: the public reaches the web service through Cloudflare, admins reach SSH and dashboards over the VPN, and no inbound port is open to the internet except the VPN's own UDP port.
