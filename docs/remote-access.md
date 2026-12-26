# Choosing a remote-access role

Six optional roles change how people reach this host. They solve different problems, so the right choice depends on **who** needs to connect and **to what**. All six are off by default; with none of them, admins connect to the public SSH port (key + TOTP, rate-limited by UFW) and everything else stays closed.

<details>
<summary>Choosing a remote-access role</summary>

Three questions lead to one of six roles. Who needs to connect? If the public, to a website or API published from a container: cloudflared, an outbound tunnel to Cloudflare with no inbound port and the host IP hidden. If only your admins, for SSH and admin tools: is hiding the SSH port from scanners enough? If yes: knockd, which keeps SSH closed until a client sends the secret knock; or, with no SSH port open at all and the host’s address hidden: tor, which publishes SSH as an onion service that only admins with a key can find. If no, because you also want private access to admin web UIs or traffic between hosts: is it OK to depend on a coordination server? If yes, Tailscale’s service or self-hosted Headscale: tailscale, which handles NAT and changing IPs with login through an identity provider. If no, everything self-managed: wireguard, a kernel WireGuard mesh that needs static IPs or DDNS; or, for phones and laptops that join with the IKEv2 client their system has built in: strongswan, an IPsec VPN with a certificate for each device.

</details>

![Choosing a remote-access role](diagrams/remote-access-choice.svg)

| Role | Solves | Leaves the public SSH port open? | Depends on | Trade-off |
|---|---|---|---|---|
| [knockd](../roles/knockd/README.md) | Scanners and bots never see SSH | No: closed until a valid knock, then opened for that one IP | Nothing beyond a knock client | The knock sequence is a shared secret sent in clear text; it hides SSH but does not encrypt anything. Plan [lockout recovery](../roles/knockd/README.md#recovering-from-lockout) first. |
| [tailscale](../roles/tailscale/README.md) | Private access to SSH and admin tools from anywhere, also behind NAT | Yes (combine with knockd to close it) | Tailscale's coordination service ([not FOSS](../NON_FOSS.md)) or self-hosted Headscale | Tailscale SSH, when enabled, is a second SSH path that skips key + TOTP; see [Tailscale SSH](../roles/tailscale/README.md#tailscale-ssh). |
| [wireguard](../roles/wireguard/README.md) | Encrypted mesh between your hosts and admin workstations | Yes | Nothing: plain WireGuard, keys managed by Ansible | Peers need reachable addresses (static IPs or DDNS); see [WireGuard vs Tailscale](../roles/wireguard/README.md#wireguard-vs-tailscale). |
| [strongswan](../roles/strongswan/README.md) | A VPN that admins' phones and laptops join with the IKEv2 client their system already has; optionally all their traffic out through the host | Yes, until you close it (`firewall_ssh_public_enabled: false`) after a run over the VPN | Nothing: strongSwan, with a certificate for each device from a CA on your controller | Runs only where the package has every listed security fix (today Debian 13), and the controller makes the devices' keys; see [Trade-offs](../roles/strongswan/README.md#trade-offs). |
| [tor](../roles/tor/README.md) | SSH reachable from anywhere with no SSH port open, the host's address hidden | No, once you close it (`firewall_ssh_public_enabled: false`) after a run over the onion | Tor on the host and on your workstation; nothing to sign up for | Slow (every keystroke crosses six relays), and fail2ban cannot ban onion clients; see [Trade-offs](../roles/tor/README.md#trade-offs). |
| [cloudflared](../roles/cloudflared/README.md) | Publishing web services without opening ports 80/443 | Yes (it is not an admin-access tool) | Cloudflare ([not FOSS](../NON_FOSS.md)), which terminates TLS and sees the traffic | Put [BunkerWeb](../roles/bunkerweb/README.md) behind it as the WAF. |

**Combining them.** The roles are independent and can run together. Common combinations:

- **knockd + tailscale** (the setup [knockd's README](../roles/knockd/README.md#recommended-tailscale-alongside-port-knocking) recommends): the public SSH port stays closed, admins and Ansible connect over the tailnet, and the knock is the fallback if the tailnet is down.
- **cloudflared + tailscale or wireguard**: the public reaches the web service through Cloudflare, admins reach SSH and dashboards over the VPN, and no inbound port is open to the internet except the VPN's own UDP port.
- **wireguard, strongswan or tailscale as an exit node + exit_vpn**: admins' devices send all their internet traffic through the host (`wireguard_exit_node`, `strongswan_exit_node`; for Tailscale, an exit node of its own that exit_vpn runs), and [exit_vpn](../roles/exit_vpn/README.md) sends it on through Mullvad ([not FOSS](../NON_FOSS.md)), so the sites they visit and the host's provider never link it to the host; the host's own traffic stays direct. The clients then have no IPv6, and no internet while Mullvad's tunnel is down. For Tailscale devices alone, Tailscale's paid Mullvad exit nodes do the same with nothing to run on the host.
