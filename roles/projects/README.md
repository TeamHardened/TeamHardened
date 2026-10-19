# Role: projects

![Layer: workloads](../../docs/diagrams/layer-workloads.svg)

## In one sentence

Every project runs its containers as its own unprivileged account, so a project that is broken into cannot reach the other projects, their data or the host's root account.

**Assumes:** [least privilege](../../README.md#principle-of-least-privilege) and [attack surfaces](../../README.md#attack-surfaces). **Builds on:** the [users](../users/README.md) role (project-admins), the [firewall](../firewall/README.md) role (where each project's outgoing traffic is limited) and the [base](../base/README.md) role (alerts). It replaces the [docker](../docker/README.md) role for Compose projects and is the default: `container_runtime` is `podman` on every `container_mode: compose` host except the monitoring server.

## Concepts

### Why rootless Podman

![One daemon as root, or one account per project](diagrams/accounts.svg)

A container is a process with a private view of the system. The question is what it can do if it breaks out. With Docker, every container is started by one daemon running as root, and anything that can talk to that daemon's socket can start a container with full access to the host: one compromised project, or one person with access to the socket, is root. **Rootless** Podman has no such daemon. Each project here runs as an ordinary account (`ct-<project>`), so a container that breaks out lands in that account, which owns its own project and nothing else.

### User namespaces

Inside a rootless container there still is a "root" and other users. A **user namespace** maps them onto the account: container root is the account itself, and every other container user maps into a range of 65,536 IDs reserved for that account alone (its **subordinate IDs**). No two accounts share a range, so files one project writes are foreign to every other project, and none of them is the host's root.

### Where images come from

![How an image reaches a project](diagrams/image-handoff.svg)

A project's account never downloads anything. A separate account, `ct-pull`, pulls images and hands them over; a project with a Dockerfile gets its own builder account. The hand-over is checked: an image's **ID** is a hash that covers its configuration and every layer, so root compares the ID of what was loaded with the ID that was pulled or built, and a swapped or altered image is refused.

### Each project calls out only where it should

Because each project's traffic leaves the server as that project's account, the firewall can tell projects apart: each one may reach only its own list of outgoing ports, plus DNS. A compromised project cannot reach a database or a server it has no business with, even when another project on the same server may.

## How this project hardens it

### Security threats addressed

| Threat | Mitigation in the code |
|---|---|
| A container escape reaching root or other projects | [one account per project](tasks/accounts.yml#L2 "§doc projects.accounts"), [its own ID range](tasks/accounts.yml#L130 "§doc projects.subids"), [a private home](tasks/accounts.yml#L64 "§doc projects.homes"); [root runs no container](files/projectctl.py#L5 "§doc projects.helper") |
| A container engine socket handed to a container | [refused in Compose files](tasks/inspect.yml#L138 "§doc projects.no-socket") |
| A project reaching other projects' services on the host | [no host networking](tasks/inspect.yml#L121 "§doc projects.no-host-net"); [the WAF's upstreams guarded](../firewall/tasks/owner_rules.yml#L2 "§doc firewall.owner-rules") |
| A swapped or tampered image | [the image ID check](files/projectctl.py#L295 "§doc projects.hand-over"); [the override](files/projectctl.py#L249 "§doc projects.override") runs only verified IDs |
| A look-alike image on another registry | [short names resolve on Docker Hub only](tasks/install.yml#L101 "§doc projects.short-names") |
| A compromised project calling out | [per-account egress rules](../firewall/tasks/owner_rules.yml#L2 "§doc firewall.owner-rules"), from [the firewall data](tasks/firewall.yml#L2 "§doc projects.firewall") |
| A setuid program inside a container gaining privileges | [no-new-privileges on every service](files/projectctl.py#L249 "§doc projects.override") |
| A bad image update taking a project down | [health checks, rollback and holds](files/projectctl.py#L649 "§doc projects.update") |
| A project-admin's log reader opening a root shell | [a log helper with fixed options and no pager](files/project-logs.py#L5 "§doc projects.logs") |

### Security measures in detail

<details id="separate-accounts">
<summary><strong>One account per project</strong></summary>

> **Each project runs as `ct-<project>`, with its own subordinate ID range and a home only it can read.**
>
> The account owns the project's image store, named volumes and `podman secret`s in `/var/lib/project-accounts/ct-<project>` (mode 0700). Ranges come from a counter that only grows, starting at `projects_subid_base`: two accounts never share IDs, and a deleted account's range is never reused, because files owned by its IDs can outlive it. None of these accounts can log in. Lingering starts each account's systemd user manager, which owns its containers, at boot. Root runs `projectctl`, which only switches between accounts and never runs a container itself.
>
> **Configurable:** `projects_accounts_home`, `projects_subid_base`. **In the code:** [the accounts](tasks/accounts.yml#L2 "§doc projects.accounts"), [ID ranges](tasks/accounts.yml#L130 "§doc projects.subids"), [private homes](tasks/accounts.yml#L64 "§doc projects.homes"), [projectctl](files/projectctl.py#L5 "§doc projects.helper").

</details>

<details id="verified-images">
<summary><strong>Verified images</strong></summary>

> **A project runs only an image whose ID root checked after the hand-over.**
>
> `ct-pull` pulls every image (a digest-pinned reference, `name:tag@sha256:…`, is checked by the pull itself); a project's builder builds its `build:` services from its own checkout only. Each image is saved as an archive and loaded into the project account, and root checks that the loaded ID equals the pulled or built one. The override root writes for each project points every service at its verified ID, forbids pulls and adds `no-new-privileges`; your Compose file is never changed. (Digests do not survive the hand-over, since saving an image re-encodes its manifest; image IDs do, which is why the override names IDs.)
>
> **Configurable:** `containers_no_new_privileges_enabled`. **In the code:** [the supply steps](files/projectctl.py#L282 "§doc projects.image-supply"), [the ID check](files/projectctl.py#L295 "§doc projects.hand-over"), [the override](files/projectctl.py#L249 "§doc projects.override"), [short names](tasks/install.yml#L101 "§doc projects.short-names").

</details>

<details id="firewall">
<summary><strong>Firewall: egress, low ports and the WAF's upstreams</strong></summary>

> **Each account reaches only its own ports, ports below 1024 are redirected, and only the WAF reaches a protected project.**
>
> The rules sit in a block in UFW's `before.rules`, ahead of UFW's own output chain, so a host-wide egress allowance can never open anything for a project; blocked attempts are logged as `[UFW PODMAN EGRESS BLOCK]` and reported by the [logging](../logging/README.md) role. This applies whatever `egress_filtering_enabled` says; `egress_ports: [{port: any}]` lifts it for one project. An unprivileged account cannot bind a port below 1024, so each such `public_ports` entry is redirected to the port plus `projects_low_port_offset` (443 → 8443), and the target accepts only redirected traffic. A project behind the WAF publishes its upstream on `127.0.0.1`, which only `ct-bunkerweb`, the project's own account and root may reach. Published ports are not opened by themselves: list them in `public_ports` or `peer_ports`. The block is loaded into a throwaway network namespace before UFW sees it, since a block UFW cannot load would leave the server without a firewall at the next boot.
>
> **Configurable:** `projects[].egress_ports`, `public_ports`, `peer_ports`, `projects_low_port_offset`. **In the code:** [the firewall data](tasks/firewall.yml#L2 "§doc projects.firewall"), [the rules](../firewall/tasks/owner_rules.yml#L2 "§doc firewall.owner-rules"), [no low ports in Compose files](tasks/inspect.yml#L103 "§doc projects.no-low-ports").

</details>

<details id="updates-and-rollback">
<summary><strong>Updates, rollback and cleanup</strong></summary>

> **A failed update rolls the service back and holds the bad image; cleanup never removes a rollback target.**
>
> Every `projects_update_interval_minutes`, the project's repository is fast-forwarded, new images are pulled and built, and changed services restart one at a time in dependency order. A service that fails its health check within `rollback_wait_seconds` goes back to its previous image, which is then **held**: not retried until a different image is published. The alert reaches the security list and the project's project-admins. Root-owned state files record the running image set and `projects_rollback_generations` previous sets; cleanup removes only images outside those, never with `podman image prune`, and volumes are never touched.
>
> **Configurable:** `projects_update_interval_minutes`, `projects[].update_enabled`, `projects_rollback_generations`. **In the code:** [the update and rollback](files/projectctl.py#L649 "§doc projects.update"), [what cleanup keeps](files/projectctl.py#L615 "§doc projects.cleanup"), [the timer](tasks/services.yml#L27 "§doc projects.update-timer").

</details>

## On your runtime

This role **is** the Podman runtime. On a host with `container_runtime: docker` the [docker](../docker/README.md) role runs the same `projects` instead, with one root daemon and shared egress rules.

## Check it yourself

These commands only read.

1. **Each project has its own account and ID range:**

   ```bash
   getent passwd | grep '^ct-' | cut -d: -f1,3,6
   grep '^ct-' /etc/subuid
   ```

   One `ct-<project>` per project (and `ct-pull`, `ct-build-<project>` for building projects), each with its own home under `/var/lib/project-accounts` and its own, non-overlapping range.

2. **Container root is the account, not the host's root:**

   ```bash
   sudo -u ct-<project> podman ps --format '{{.Names}}'
   ps -o user= -C conmon | sort | uniq -c
   ```

   The project's containers, and every `conmon` (each container's monitor) owned by a `ct-…` account, none by `root`.

3. **Each project's outgoing traffic is limited:**

   ```bash
   sudo iptables -S ufw-podman-output | grep -- '-j ufw-podman-uid-'
   sudo iptables -S ufw-podman-uid-$(id -u ct-<project>)
   ```

   One jump per account (`-m owner --uid-owner <uid> -j ufw-podman-uid-<uid>`), and in the project's chain its allowed ports and DNS, then everything else logged (`[UFW PODMAN EGRESS BLOCK]`) and refused.

4. **The project runs, and its logs are readable:**

   ```bash
   systemctl status project-<project> --no-pager | head -n 3
   sudo project-logs <project> -n 5
   ```

   `active (exited)` or `active (running)`, and the last lines its containers wrote.

## Running it

### Writing Compose files for a Podman host

Most Compose files run unchanged. The role checks the rest and stops with an explanation:

| Not allowed | Why | Instead |
|---|---|---|
| A published port below 1024 (`"443:443"`) | An unprivileged account cannot bind it | Publish `"8443:443"` and list 443 in `public_ports` |
| `network_mode: host` | Rootless host networking shares the host's loopback, where other projects' services listen | Publish the ports it needs |
| Mounting `docker.sock` / `podman.sock` | It would let a container start containers with any setting | Remove the mount |
| `build:` with `dockerfile_inline`, or a context outside the project | The builder reads only the project's checkout | Commit a Dockerfile in the repository |

Also:

- **The checkout is read-only to the project**; keep writable data in named volumes, which live in the account's private home.
- **Keep secrets out of the repository.** Files in the checkout stay world-readable inside the project directory (rootless containers read bind-mounted files through those bits). Prefer `podman secret` (`sudo -u ct-<project> podman secret create …`) or named volumes.
- **Mounting the whole project directory** (`./:/app`) into a container running as a non-root user fails: that user cannot enter the directory. Mount a subdirectory.
- **Container logs go to the journal**, which the accounts cannot read, so `podman logs` shows nothing: use `sudo project-logs <project> [-c <container>]`.
- **`build_network: false`** runs a project's `RUN` steps with no network.
- **Behind a Compose network, a container sees Podman's gateway address**, not the client's. Only `pasta` networking keeps the real address; the [WAF](../bunkerweb/README.md#on-your-runtime) uses it.

### Project-admins

A project-admin assigned to a project (`projects[].project_admins`) may run:

```text
sudo -u ct-<project> podman …                     # Podman, as that project's account only
sudo systemctl start|stop|restart project-<project>.service
sudo project-logs <project> [-n LINES] [-f] [-c CONTAINER] [-s SINCE]
```

They reach that project's containers, images, volumes and secrets, and nothing else; they cannot run other programs as the account or gain root ([users](../users/README.md) role). Compose changes still go through git, reviewed by a superuser.

### Private registries

Put a registry credentials file (the format `podman login --authfile` writes) at `/etc/projects/registry-auth/<project>.json`, owner `root:ct-pull`, mode 0640. That project's images are then pulled with it and handed over through the project's own directory, never the shared one.

### Removing a project

Removing an entry from `projects` and running the playbook stops the project and deletes its accounts **with their homes**: image store, named volumes and secrets. Export what you want to keep first: `sudo -u ct-<project> podman volume export <volume> > backup.tar`.

### Moving a Docker host to Podman

A project's entry is the same on both runtimes, and so are its directory (`projects_dir/<name>`), its service (`project-<name>`) and its groups; what moves is the data in its volumes. The playbook stops on a host whose `project-<name>` services still run Docker Compose, until you either set `container_runtime: docker` (keep Docker) or move the projects:

1. Stop each project and remove its service: `systemctl disable --now project-<name>` and `rm /etc/systemd/system/project-<name>.service`.
2. Copy each volume: `docker run --rm -v <volume>:/v -v $PWD:/b busybox tar cf /b/<volume>.tar -C /v .`
3. Run the playbook, then restore each volume as the project account: `sudo -u ct-<project> podman volume import <volume> <volume>.tar`.
4. Remove Docker; the role warns while `docker.service` is still running.

## Where it lives in the code

- **Settings you change:** [`projects`, the same on every runtime](../../group_vars/all/features.yml#L41 "§doc projects.projects-setting") and `container_runtime` (`features.yml`); [the Podman settings](../../group_vars/all/advanced.yml#L135 "§doc projects.settings") (`advanced.yml`).
- **The tasks:** [settings checked](tasks/validate.yml#L2 "§doc projects.validate") · [Compose files checked](tasks/inspect.yml#L2 "§doc projects.inspect") · [the accounts](tasks/accounts.yml#L2 "§doc projects.accounts") · [ID ranges](tasks/accounts.yml#L130 "§doc projects.subids") · [private homes](tasks/accounts.yml#L64 "§doc projects.homes") · [short names](tasks/install.yml#L101 "§doc projects.short-names") · [firewall data](tasks/firewall.yml#L2 "§doc projects.firewall") · [the update timer](tasks/services.yml#L27 "§doc projects.update-timer") · [removing a project](tasks/remove.yml#L2 "§doc projects.remove")
- **podman-project** (`files/projectctl.py`): [overview](files/projectctl.py#L5 "§doc projects.helper") · [the override](files/projectctl.py#L249 "§doc projects.override") · [image supply](files/projectctl.py#L282 "§doc projects.image-supply") · [the ID check](files/projectctl.py#L295 "§doc projects.hand-over") · [what cleanup keeps](files/projectctl.py#L615 "§doc projects.cleanup") · [updates and rollback](files/projectctl.py#L649 "§doc projects.update"); [the log helper](files/project-logs.py#L5 "§doc projects.logs"); [host-wide Podman settings](templates/containers-hardening.conf.j2#L3 "§doc projects.containers-conf")
- **Elsewhere:** [the firewall rules](../firewall/tasks/owner_rules.yml#L2 "§doc firewall.owner-rules") (firewall role), [project-admins' sudo](../users/templates/sudoers_admins.j2#L90 "§doc users.sudo-podman") (users role), [Podman's audit rules](../auditd/templates/audit.rules.j2#L505 "§doc auditd.rules-podman") (auditd role).

| Distribution | Podman | docker-compose |
|---|---|---|
| Debian 13 | 5.4 | distribution package |
| Ubuntu 26.04 | 5.7 | distribution package `docker-compose-v2`, without recommended packages (they would add the Docker engine) |
| Rocky Linux 10 | 5.8 | upstream release, pinned and SHA-256-checked |
| openSUSE Leap 16 | 5.4 | upstream release, pinned and SHA-256-checked; the role restores the CPU and memory controls SUSE withholds from user managers |

## Trade-offs

- **Clients' addresses are hidden behind Compose networks**: a container sees Podman's gateway unless it uses `pasta` networking.
- **`no-new-privileges` breaks images that need setuid tools** (ping, sudo, mount); `containers_no_new_privileges_enabled: false` turns it off for every project.
- **Updates use `projectctl`, not Podman's own auto-update**, whose rollback on Podman 5.4 (Debian 13, Leap 16) leaves a failed service down.
- **The monitoring server still needs Docker**; the role refuses to run there with `monitoring_enabled`.
- **A deleted project loses its volumes** with its account; export them first.

## Going further

- [Podman rootless tutorial 🡽](https://github.com/containers/podman/blob/main/docs/tutorials/rootless_tutorial.md): how rootless Podman works.
- [user_namespaces(7) 🡽](https://man7.org/linux/man-pages/man7/user_namespaces.7.html): the kernel feature behind it.
- [docs/design/podman-plan.md](../../docs/design/podman-plan.md): the design, its decisions and the tests it was built from.
