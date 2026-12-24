# Plan: learning in place — concepts first in every README

**Status:** decided (2026-10-14). The material lives in the project's existing READMEs, not in a separate documentation collection; concepts are written once for every runtime, with Podman, Docker and Kubernetes details collapsed under their own headings; diagrams are hand-drawn SVG; configuration and implementation details live in commented code that the READMEs link to (E7, added after the pilot). Decisions are in §11. Phases 1 and 2 are done: the documentation checks are in CI (`ci/check-doc-links.py`), and the pilot pages are roles/ssh and roles/bunkerweb.

## 1. Why

Education is the project's third goal: every measure must say *why* it exists and *what threat* it stops, for admins without deep Linux experience. The material is mostly there, but it is reference material, not a path through it:

- **The README jumps from principles to a checklist.** "Cybersecurity fundamentals" introduces eleven concepts (the CIA triad, attack surface, threat models, …), then "Security measures" lists about 100 checkboxes linking into role READMEs. Nothing connects a concept to the services that apply it, or shows how the services fit together on one host.
- **Role READMEs open with configuration, not ideas.** About half open with "What it does" (a list of actions), the rest with threats or "What problem does this solve?", each in its own order. The idea behind the feature (what a WAF is, why two factors beat one) is either missing or buried in the measure entries further down. 5 of 26 use the expandable measure entries (57 in total), which work well; 9 of 26 have a diagram.
- **Runtimes multiply the paths.** Podman is the default since 2026-10-13, Docker and Kubernetes remain, and 13 roles behave differently by runtime or container mode (auditd, backup, base, bunkerweb, docker, firewall, k8s_storage, monitoring_server, podman, sbom_scan, security_scanning, users, wazuh_agent). Today the differences are interleaved in the text, so a reader wades through all three to find their own.
- **Docs drift.** The review of 2026-10-13 found a dozen stale statements (Docker-only wording after the default changed, a missing `docs/headscale/`, arrows pointing the wrong way). CI checks variables and templates, not documentation links or anchors.

[docs/remote-access.md](../remote-access.md) already shows the target style for a cross-feature topic: one decision diagram, a comparison table, plain trade-offs, links into the role READMEs.

## 2. Audience and goals

**Reader:** someone who can SSH into a Linux server and edit YAML, but has not hardened one. They may be the person who runs this playbook, or a project-admin who inherits a host from it.

After reading, they should be able to:

1. Explain in their own words the layers this playbook adds to a server, and which threat each layer stops.
2. Follow a login, a web request and an alert through the host, naming each control on the way.
3. Open any feature's README and answer, in this order: what problem does it solve, how is it hardened, how do I check it works, and which settings control it?
4. Decide when an escape hatch is acceptable, and what they give up.

**Not a goal:** teaching Linux administration from zero, or Ansible itself. READMEs link out (🡽) for those.

## 3. Principles

- **Learn where you work.** The learning material is the README you open anyway: the root `README.md` for the whole host, `roles/<feature>/README.md` for one feature. No parallel `docs/learn/` tree to keep in sync. `docs/` keeps the companion services and cross-feature choice guides such as remote-access.md.
- **Concepts before configuration.** Every README teaches the idea first, then how this project hardens it, then the settings. A reader who stops halfway has learned something useful; a reader who only wants a variable scrolls to the end.
- **Write once for every runtime.** The concept (isolation, a published port, a secret) is explained in runtime-neutral words. What differs is in one collapsed block per runtime, Podman first as the default (§6).
- **General before specific.** Root README → feature README → one measure → one setting. Each level links down to the next and back up.
- **Show the attack, then the defense**, as the existing measure entries already do.
- **Diagram plus text, never diagram alone.** Every diagram is followed by a short explanation, so the page works without it.
- **Check it yourself.** Every feature README has read-only commands that show the control working on a provisioned host.
- **The docs follow the code.** Each README names the variables and files it describes, and CI catches broken links and anchors (§9).

## 4. Where each level lives

From general to specific: the root `README.md` (what the playbook does to a server, then the concepts) → `roles/<feature>/README.md` (concepts → hardening → check it → configuration) → `group_vars/all/*.yml` (the setting itself, with a pointer back to its README).

| Level | Lives in | Content |
|---|---|---|
| 0. Orientation | top of `README.md` | "What happens to your server": the layer map below, the legend for all diagrams, and a **learning path** list that links the concepts and walkthroughs in reading order |
| 1. Concepts | `README.md` | The eleven fundamentals (kept, each gaining one diagram and a "where this project applies it" list), three new ones (prevention/detection/response, supply chain, encryption in transit), and a new **"Running applications: containers"** section (§6) |
| 2. Walkthroughs | the README of the feature each journey centres on | see the table below; the root learning path links them in order |
| 3. Features | `roles/<feature>/README.md` | the skeleton in §5 |
| 4. Settings | `group_vars/all/*.yml` | each section's comment block keeps what a value does and ends with one `Learn:` pointer to the README section that explains why; the README's Configuration section links back |

The layer map, shown once at the top of the root README and repeated small at the top of each feature README with that feature's layer highlighted:

<details>
<summary>What this playbook adds to a server: six layers</summary>

Traffic from the internet meets four nested layers on its way in: the network edge (firewall, port knocking, VPN, tunnel, web application firewall), access (named admin accounts, SSH key plus TOTP code, recorded sudo), the host (kernel hardening, automatic updates, fewer running services) and workloads (containers, each project in its own account), with your applications and data at the centre. Beside them, detection (audit log, intrusion detection, integrity and malware scans, runtime monitoring) watches the inner layers and hands what it finds to response and recovery (alerts by email and webhook, logs kept off the host, monitoring, backups).

</details>

![What this playbook adds to a server: six layers](../diagrams/layer-map.svg)

**Walkthroughs**, each a sequence diagram that stops at every control (what it checks, what it logs, what happens if it fails):

| Journey | Lives in | Path |
|---|---|---|
| An admin logs in | `roles/ssh/README.md` | knock or VPN → UFW rate limit → key, then TOTP → `AllowGroups` → `sudo` (recorded) → auditd → remote syslog |
| A visitor loads a website | `roles/bunkerweb/README.md` | DNS → (tunnel) → port 443 → WAF (TLS, ModSecurity, rate limit, bans) → upstream only the WAF may reach → the project's container |
| An attacker gets into a container | `README.md`, containers section | what isolates them, what limits their network, what notices them, who is told — per runtime (§6) |
| Something goes wrong at night | `roles/mail_relay/README.md` | event → syslog/auditd/Prometheus → relay and webhooks → the admin by `alert_level` |
| A security update ships | `roles/base/README.md` | distro packages, vendor packages, container images, and the CVE scanner that reports what is left |
| The server is lost | `roles/backup/README.md` | what the backup holds and what it does not, restore, rebuild with the playbook |

## 5. The feature README skeleton

Every role README gets the same order, so a reader learns the layout once. The README teaches the ideas and gives the overview; configuration and implementation details live as comments in the code, which the README links to section by section (E7, §5.1).

| # | Section | Content |
|---|---|---|
| 1 | **In one sentence** | what it does, its layer (the small layer strip), and "Assumes:" links to the concepts it builds on |
| 2 | **Concepts** | the problem in plain words, the idea that solves it, diagrams and the walkthrough |
| 3 | **How this project hardens it** | the threats → measures table, whose mitigations link to the code, then the expandable measure entries (each with one "Configurable" sentence and a link to the code) |
| 4 | **On your runtime** | required in the runtime-dependent roles, optional elsewhere: one collapsed block each for Podman, Docker and Kubernetes (§6), concepts only, linking to the code for specifics |
| 5 | **Check it yourself** | read-only commands and what their output should show |
| 6 | **Running it** | operational how-tos the role already has (TOTP enrollment, upgrades, migration notes), under their existing headings so existing links keep working |
| 7 | **Where it lives in the code** | a list of links: the settings in `group_vars/all/`, then each template, task file and per-distribution file section that implements a measure |
| 8 | **Trade-offs** | what each escape hatch gives up, and how to turn it back on safely |
| 9 | **Going further** | vendor documentation (🡽), the design plan if there is one |

Sections 1–4 teach; 5–9 are for doing. Everything stays evergreen: retired settings, migration steps and other history go to [CHANGELOG.md](../../CHANGELOG.md), and a retired setting is announced by the role itself (it refuses or warns, and says what replaced it), not by the README. Variable tables, per-distribution tables and step-by-step lists of what a role changes are not repeated in the README: the comments in `group_vars/all/`, the templates, the tasks and `vars/<Family>.yml` already explain them, and section 7 links to each. Before a table leaves a README, its content is checked against those comments, and added to them where it is missing. Renamed anchors are fixed by the link check.

### 5.1 Linking into the code

A link into the code names its target twice: a line number for the reader, and a section marker for CI, in the link's title:

```markdown
[Restricted cipher suite](templates/sshd_config.j2#L326 "§doc ssh.crypto")
```

The code carries the marker in a comment on that line, followed by a short title: `# §doc ssh.crypto — Ciphers, MACs and post-quantum key exchange` in YAML, and a Jinja comment at column 0 (`{# §doc ssh.crypto — … #}`) in templates, so it leaves no trace in the rendered file. `§doc` appears nowhere else in the repository, so ordinary prose cannot be mistaken for a marker. Ids are `<role>.<topic>`.

`ci/check-doc-links.py` fails when a marker is missing, appears twice, sits in another file than the link names, sits indented in a template, or when the link's line number is not the marker's line; `--fix` rewrites line numbers after code above a marker moves. CI reports and fails; it does not commit fixes itself, so no CI job needs write access to the repository.

## 6. One concept, three runtimes

Plain Markdown has no tab widget, and GitHub, GitLab, Gitea and Forgejo do not render one. The closest equivalent that renders everywhere is one `<details>` block per runtime, always in the same order, the default first, each opening with a one-line summary so a closed block still tells the reader what is inside (E1):

```markdown
**Publishing a port.** A service inside a container listens on its own private
address. To be reachable from outside, the host forwards one of its ports to
it — and the firewall has to know about that forward, or the port is either
silently open or silently closed.

<details>
<summary><strong>Podman</strong> (default) — an ordinary socket; open it with public_ports</summary>

…
</details>

<details>
<summary><strong>Docker</strong> — rewritten before UFW sees it; opened by ROUTE rules</summary>

…
</details>

<details>
<summary><strong>Kubernetes</strong> — hostPort bypasses UFW; pin the pods to edge nodes</summary>

…
</details>
```

The general text stays visible, so the blocks do not hide a section's whole content. The same pattern serves distribution differences where a feature has them (E5).

**The containers section** of the root README teaches the concepts every container feature relies on, once. Each row is a runtime-neutral paragraph followed by the three blocks; the projects and docker READMEs then cover only how their runtime is installed and hardened, and the Kubernetes notes live with the roles that act on clusters.

| Concept | Podman (default) | Rootless Docker | Kubernetes |
|---|---|---|---|
| What isolates a container | one unprivileged account and UID range per project | the same accounts and ranges, each with its own rootless daemon | the pod's security context and the node's runtime |
| Who can control containers | a project-admin, as that project's account only | the same, through the account's own daemon | Kubernetes RBAC |
| Publishing a port | an ordinary socket, opened with `public_ports`; low ports redirected | the same (pasta keeps the client's address) | hostPort and Services, which bypass UFW |
| Limiting outbound traffic | per-account firewall rules, always on | the same | NetworkPolicies |
| Images and updates | a separate pull account, verified image IDs, rollback | the same | charts and manifests (the playbook manages only its own) |
| Secrets | `podman secret` in the account's home | named volumes, files and environment variables | Kubernetes Secrets |
| Logs | the system journal, read through `project-logs` | the same | `kubectl logs` |

Each cell is checked against the code when the section is written; this table records the intended scope, not final wording.

## 7. Visual language

Diagrams are hand-drawn SVG files (E2): the layer map, the walkthroughs and the feature pictures need nesting, annotations under each step and consistent emphasis, which generated diagrams cannot place. The conventions below keep the extra effort reviewable and keep the pictures from drifting. [docs/diagrams/README.md](../diagrams/README.md) is the style guide with the palette, classes and a template.

- **Next to the README that shows it.** `roles/<feature>/diagrams/<name>.svg`; diagrams of the root README in `docs/diagrams/`. Shown with Markdown image syntax and alt text, and always preceded by the diagram in words (its `<desc>`, collapsed under its title), so the page works without the picture; the text after it says only what the picture cannot.
- **Self-contained.** No scripts and no external fonts, styles or images (git hosts strip or block them, and they would leak the reader's address); text uses the system font stack.
- **One palette, light and dark.** Every diagram uses the same classes for the same roles: untrusted (internet, visitor, attacker), control (checks or blocks), protected (a service or data), detection (watches), alert path (tells someone), neutral. Each file carries its colors in an embedded style with a `prefers-color-scheme: dark` variant and draws its own background panel, so it reads on either page theme.
- **Accessible.** `role="img"`, a `<title>` (what it shows) and a `<desc>` (the diagram in words).
- **Readable at the page's width.** Any width (renderers scale the diagram to the page; 800 units is the default), text at least 12 units, about 10 boxes; a picture that only reads at full size is split in two.
- **Reviewable source.** Hand-written XML, one element per line, one commented group per component, coordinates on a 4-unit grid, the same words as the README. A diff then shows which box or label changed, and `grep` finds a setting's name in the diagrams too.
- **Diagram types by purpose:** nested layers for structure, numbered left-to-right steps for walkthroughs, branching boxes for choices.

The 11 Mermaid diagrams in the READMEs and docs/remote-access.md were redrawn in this style (done 2026-10-17). Design plans are records and keep theirs.

## 8. Pace and practice

- The **In one sentence** section is short enough to read before deciding whether to read on; **Assumes:** links to what it builds on.
- **Check your understanding** (E4): 2–3 questions at the end of each concept and walkthrough, answers collapsed.
- **Check it yourself** is read-only and safe on a production host.
- **A practice lab** (E4) is optional and later: a throwaway VM or container where the reader breaks things on purpose (a failed login, a blocked egress connection, a file changed under AIDE) and watches each control and alert fire. The Molecule scenarios and the Packer setup are starting points.

## 9. Keeping it accurate

- **CI: links, anchors and diagrams** (done, `ci/check-doc-links.py`). Fails on any broken in-repo link, image or `#anchor` in Markdown, and on any diagram without `role="img"`, a title and a description, with a script or an external load, or shown by no README. The `Learn:` pointers in `group_vars/` are YAML comments; the skeleton check (below) covers them.
- **CI: skeleton** (done, `ci/check-readme-skeleton.py`). Each role README has the skeleton's level-2 sections and no others, in order: 1–3 and 5–8 always, section 4 whenever its role reads `container_platform`, and 9 optionally. Roles that read neither may keep section 4 to say what does or does not differ (cloudflared, Falco and the IDS do differ in what they see). Every `§doc` settings section in `group_vars/all/` has exactly one `Learn:` pointer whose anchor resolves.
- **READMEs name their sources.** A concept or walkthrough step names the variable and role it depends on, so a reviewer of a code change can grep for the text it affects.
- **Review rule:** a change to a default, a runtime or a port updates the README sections that mention it in the same commit, as `CLAUDE.md` asks for today.

## 10. Phases

1. **Orientation and checks:** the link/anchor/diagram CI check (done: it found and fixed three broken links), the diagram style guide with palette and template, and the root README's orientation (layer map, legend, learning path list).
2. **Pilot the skeleton** on two READMEs before rolling it out: `roles/ssh` (no runtime differences, with the login walkthrough) and `roles/bunkerweb` (all three runtimes, with the web request walkthrough). Review them; adjust the skeleton.
3. **Containers section** in the root README with the runtime blocks; trim the podman and docker READMEs to their runtime specifics.
4. **Remaining READMEs** to the skeleton, by how early a new admin meets them (users, firewall, base → auditd, logging, mail_relay, ids → the rest), adding the missing diagrams, the remaining walkthroughs and the `Learn:` pointers in `group_vars/`; then turn on the skeleton CI check.
5. **Concept diagrams and practice:** a diagram for each fundamentals topic, the three new topics, then self-checks and the lab as E4 decides.

Each phase is reviewable on its own; phases 1–2 already show the result on real pages.

## 11. Decisions (2026-10-14)

- **E1 — Runtime "tabs": one collapsed `<details>` block per runtime.** Renders on every git host with no build step. Rejected: a generated site with real tabs (a build and hosting to maintain, and the plain view on the git host would lose the tabs).
- **E2 — Diagrams: hand-drawn SVG** (§7). Good visuals are worth the extra effort for teaching. Rejected: Mermaid, whose automatic layout cannot nest layers, annotate each step or keep emphasis consistent.
- **E3 — All 26 role READMEs move to the skeleton** (§5): one layout to learn, CI-checkable.
- **E4 — Practice: read-only "Check it yourself" sections only**, to start. Self-check questions and a lab can be added later.
- **E5 — Distribution differences use the same collapsed blocks**, one per distribution family, where a feature differs.
- **E7 — Configuration and implementation details live in the code** (2026-10-14, after the pilot): the README keeps the ideas, the pictures and the overview, and links section by section into the commented code (§5, §5.1), to avoid repeating the code, to tighten the READMEs, and so readers learn the code itself. Links carry both a line number and a `§doc` marker that CI checks and `--fix` corrects. This narrows E5: distribution differences stay in collapsed blocks only where they are a concept a reader needs; implementation differences live in `vars/<Family>.yml` and template comments.
- **E6 — Kubernetes notes live in the roles that act on clusters** (bunkerweb, k8s_storage, docker's Kubernetes mode, sbom_scan), as each role's Kubernetes block.
- **E8 — Guides for running a server** (2026-12-24, after a review from the view of a junior admin who knows only the most common tools): four pages in `docs/` for what no feature README covers, since they teach tasks rather than features. [running-a-server.md](../running-a-server.md) (setting up, the routine, sharing the work, each with a diagram), [coming-from.md](../coming-from.md) (familiar habits beside what replaces them, and real incidents that show what the friction buys), [tools.md](../tools.md) (phone apps, hardware keys, registrars, feed readers; dated, and rechecked at least once a year) and [glossary.md](../glossary.md). Each links into the role READMEs rather than repeating them, and the root README's "Where to go next" points to all four.
