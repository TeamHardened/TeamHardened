# Role: knockd

![Layer: network edge](../../docs/diagrams/layer-network-edge.svg)

## In one sentence

Port knocking keeps the SSH port closed to everyone, and opens it for one address for a short while after that address sends a secret sequence of connection attempts, so scanners and password-guessing bots never find an SSH server to attack.

**Assumes:** [the firewall](../firewall/README.md) (UFW). **Builds on:** the [ssh](../ssh/README.md) role, whose key and TOTP checks still apply after a knock. Off by default (`port_knocking_enabled`). To compare it with Tailscale, WireGuard and Cloudflare Tunnel, see [Choosing a remote-access role](../../docs/remote-access.md).

## Concepts

### A closed port cannot be attacked

<details>
<summary>A knock opens SSH for one address</summary>

SSH is closed in the firewall to everyone. Your computer, which knows the sequence, sends one connection attempt to each of three closed ports in order, here 7000, 8000 and 9000. The firewall drops them, but knockd sees every packet through libpcap. When the full sequence arrives from one address in time, knockd adds a UFW rule allowing that address, and only it, to reach port 22, commented knockd. Your computer then connects to sshd, which still requires the key and the TOTP code. A scanner that does not know the sequence gets no answer on port 22. After port_knocking_autoclose_seconds, 30 by default, knockd deletes the rule; a session already open continues. A rule left behind by a knockd that died is deleted when knockd starts again.

</details>

![A knock opens SSH for one address](diagrams/knock.svg)

Every SSH server on the internet is found within minutes and then receives password guesses and exploit attempts around the clock. Key authentication and TOTP stop the guesses, but the server still has to answer each one, and a flaw in sshd itself would be reachable by anyone. With port knocking the firewall answers nobody on the SSH port. `knockd` watches the network below the firewall: it sees packets the firewall drops. When one address sends a connection attempt to each port of the sequence, in order and in time, knockd adds a firewall rule that lets that address, and only it, reach SSH.

### Hidden, not encrypted

The sequence travels as ordinary packets. Anyone who can watch your traffic (a shared Wi-Fi, your network provider) can see it and replay it from the same address. So a knock only hides SSH; the key and TOTP still decide who logs in. For access that is both hidden and encrypted, use Tailscale or WireGuard, or both with knockd as the fallback ([remote-access.md](../../docs/remote-access.md)).

### Open briefly, then closed again

An opened port closes itself after `port_knocking_autoclose_seconds` (30): the rule is deleted, but a session already open continues, because the firewall lets established connections through. The firewall itself keeps no timer. knockd does, so if knockd dies while a rule is open, the rule would stay open for good. Every rule knockd opens is therefore marked with the comment `knockd`, and those rules are deleted whenever knockd starts or stops.

## How this project hardens it

### Security threats addressed

| Threat | Mitigation in the code |
|---|---|
| Scanners and bots attacking SSH | [SSH closed except after the open sequence](templates/knockd.conf.j2#L35 "§doc knockd.sequence") |
| A knock replayed long after it was seen | [auto-close](templates/knockd.conf.j2#L46 "§doc knockd.autoclose"), or the [close sequence](templates/knockd.conf.j2#L70 "§doc knockd.close-sequence") |
| A rule left open by a knockd that died | [rules cleared when knockd starts and stops](tasks/main.yml#L108 "§doc knockd.cleanup") |
| A local user reading the sequence | [the configuration is root-only](tasks/main.yml#L74 "§doc knockd.config-mode") |
| Locking yourself out while enabling it | [knockd running before SSH is closed](tasks/main.yml#L101 "§doc knockd.order") |

### Security measures in detail

<details id="port-knocking-ssh-pre-authorization">
<summary><strong>SSH opened by a knock, for one address</strong></summary>

> **The firewall has no public SSH rule; after the open sequence, knockd allows the knocking address only.**
>
> With port knocking on, the firewall role adds no SSH rule, and this role deletes any public one left from before (including the `allow SSH` that EPEL's `ufw` package adds on RHEL). knockd reads packets with libpcap on the public interface, so the knock ports stay closed too. A full sequence within `port_knocking_sequence_timeout_seconds` (15 seconds) from one address runs `ufw allow from <address> to any port <ssh_port> proto tcp comment 'knockd'`.
>
> **Configurable:** `port_knocking_sequence`, `port_knocking_sequence_timeout_seconds`, `port_knocking_interface`. **In the code:** [the open sequence](templates/knockd.conf.j2#L35 "§doc knockd.sequence"), [the settings](defaults/main.yml#L15 "§doc knockd.settings").

</details>

<details id="auto-close">
<summary><strong>Auto-close, or the close sequence</strong></summary>

> **The opened rule is deleted after `port_knocking_autoclose_seconds`; with 0, only the reverse sequence closes it.**
>
> A short window limits how long a replayed or forgotten knock is useful. With auto-close off, knock the sequence in reverse to close.
>
> **Configurable:** `port_knocking_autoclose_seconds`. **In the code:** [auto-close](templates/knockd.conf.j2#L46 "§doc knockd.autoclose"), [the close sequence](templates/knockd.conf.j2#L70 "§doc knockd.close-sequence").

</details>

<details id="rules-cleared">
<summary><strong>Rules cleared when knockd starts and stops</strong></summary>

> **`knockd-clear-rules` deletes every UFW rule commented `knockd` before knockd starts and after it stops.**
>
> knockd keeps its auto-close timers in memory. It closes its rules when it stops cleanly, but after a crash, a kill or a power cut nothing would. A systemd drop-in runs the cleanup on both sides of knockd; a failed cleanup never stops knockd from starting, since a knockd that cannot start leaves no way in. Rules without the comment (yours, fail2ban's) are never touched.
>
> **In the code:** [the cleanup](tasks/main.yml#L108 "§doc knockd.cleanup").

</details>

<details id="sequence-kept-secret">
<summary><strong>The sequence kept secret on the server</strong></summary>

> **`/etc/knockd.conf` holds the sequence and is readable by root only (0600).**
>
> Any local user who could read it could knock themselves in. Keep the sequence out of public repositories too: it is in the deployment's `settings.yml`, so encrypt it with Vault if your configuration is shared.
>
> **In the code:** [the configuration](tasks/main.yml#L74 "§doc knockd.config-mode").

</details>

<details id="lockout-safety">
<summary><strong>No lockout while turning it on</strong></summary>

> **knockd must be running before the public SSH rule goes.**
>
> The role starts knockd and checks it is active, and only then deletes the public SSH rules. If knockd fails to start, the run stops with SSH still open. The connection Ansible already has stays up either way.
>
> **In the code:** [the order](tasks/main.yml#L101 "§doc knockd.order"), [what the role sets up](tasks/main.yml#L2 "§doc knockd.overview").

</details>

## On your runtime

Port knocking works the same with Podman, Docker or Kubernetes: it controls only the SSH port of the server itself.

## Check it yourself

Run these on the server, except the knock, which you send from your computer.

1. **knockd is running and clears its rules:**

   ```bash
   systemctl is-active knockd
   systemctl cat knockd | grep clear-rules
   ```

   `active`, and the drop-in `clear-rules.conf` with `ExecStartPre=-/usr/local/sbin/knockd-clear-rules` and `ExecStopPost=-/usr/local/sbin/knockd-clear-rules`.

2. **SSH is closed to everyone:**

   ```bash
   sudo ufw show added | grep -E 'port <your ssh_port>|SSH'
   ```

   No line, until someone knocks.

3. **A knock opens it for your address** (from your computer, with `knock` installed):

   ```bash
   knock <server> 7000 8000 9000     # your sequence
   ```

   Then on the server, within the auto-close window:

   ```bash
   sudo ufw show added | grep knockd
   sudo tail -3 /var/log/knockd.log
   ```

   `ufw allow from <your address> to any port <ssh_port> proto tcp comment 'knockd'`, and `<your address>: openSSH: OPEN SESAME` in the log. Run the first command again after the window: the line is gone.

## Running it

### Choosing a sequence

Pick three or more ports between 1024 and 65535 that no service on the server uses, not common ones (8080, 8443, 3306) and not in a row. Generate one:

```bash
python3 -c "import random; print(random.sample(range(1024, 65535), 3))"
```

Set it in [`port_knocking_sequence`](../common/defaults/main/access.yml#L154 "§doc knockd.enable-setting") before enabling: the default is a public example.

### Knocking

Install a client: `knockd` on Debian and Ubuntu, `knock` on RHEL (EPEL), `brew install knock` on macOS, or [knock for Windows 🡽](https://www.zeroflux.org/projects/knock). Then knock and connect within the auto-close window:

```bash
knock <server> 7000 8000 9000
ssh <you>@<server>
```

To close early (or when auto-close is 0), knock the sequence in reverse.

### Recommended: Tailscale alongside port knocking

Enable `tailscale_enabled` too and point the inventory at the server's Tailscale address (`ansible_host=100.x.y.z`). Tailscale traffic arrives on `tailscale0`, which knockd does not watch and whose firewall rules stay open, so you and Ansible connect over the tailnet without knocking, and the knock is the fallback when the tailnet is down.

### Without Tailscale: knock before running the playbook

`scripts/ansible-knock.sh` (or `scripts/ansible-knock.ps1` on Windows) knocks with the sequence and host name from `group_vars`, logs in to each host once with your TOTP code (`scripts/ansible-connect.py`, see [Running the playbook after enrollment](../ssh/README.md#running-the-playbook-after-enrollment)), then runs `ansible-playbook` with your arguments:

```bash
scripts/ansible-knock.sh playbook.yml --ask-vault-pass
```

Once Ansible's connection is open, it outlives the auto-close window. Raise `port_knocking_autoclose_seconds` if your first connection is slow.

### Recovering from lockout

Test a new sequence from a second terminal before closing your current session. If you cannot get in:

1. From a session that is still open, allow your address by hand: `sudo ufw allow from <your address> to any port <ssh_port> proto tcp comment 'knockd'` (the cleanup removes it when knockd restarts).
2. Otherwise use the provider's out-of-band console, and do the same.
3. Then set `port_knocking_enabled: false` and run the playbook: the firewall role restores the public, rate-limited SSH rule.

### Turning it off

Set `port_knocking_enabled: false` and run the playbook. The firewall role adds the public SSH rule back before this role stops knockd, so SSH is never closed in between. See [the disable path](tasks/main.yml#L235 "§doc knockd.disable").

## Where it lives in the code

- **Settings you change:** [on or off, and the sequence](../common/defaults/main/access.yml#L154 "§doc knockd.enable-setting"); [timing and interface](defaults/main.yml#L15 "§doc knockd.settings").
- **The tasks**, `tasks/main.yml`: [what the role sets up](tasks/main.yml#L2 "§doc knockd.overview") · [the configuration, root-only](tasks/main.yml#L74 "§doc knockd.config-mode") · [the rule cleanup](tasks/main.yml#L108 "§doc knockd.cleanup") · [knockd before SSH closes](tasks/main.yml#L101 "§doc knockd.order") · [turning it off](tasks/main.yml#L235 "§doc knockd.disable")
- **knockd's configuration**, `templates/knockd.conf.j2`: [the open sequence](templates/knockd.conf.j2#L35 "§doc knockd.sequence") · [auto-close](templates/knockd.conf.j2#L46 "§doc knockd.autoclose") · [the close sequence](templates/knockd.conf.j2#L70 "§doc knockd.close-sequence")
- **Tests:** the `knockd` Molecule scenario ([molecule/README.md](../../molecule/README.md#moleculeknockd--ssh-opened-by-a-knock-and-closed-again-knockd-role)) knocks from a second container and connects to SSH.

## Trade-offs

- **Obscurity on top of authentication, not instead of it:** someone who watches your traffic can replay the knock from your address.
- **A knock opens SSH for everyone behind your address:** on a shared network (an office, a café, carrier-grade NAT) others share your public address for the window.
- **Every connection needs a knock**, including Ansible's; Tailscale removes that for day-to-day use.
- **Lockout risk** if you lose the sequence or knockd stops: plan the recovery above first.
- **Only one interface is watched** (`port_knocking_interface`, by default the one with the default route); a knock arriving on another interface is not seen.

## Going further

- [knock 🡽](https://github.com/jvinet/knock/): knockd's documentation and the client.
- [docs/remote-access.md](../../docs/remote-access.md): port knocking compared with VPNs and tunnels.
