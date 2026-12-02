# Plan: project-admins manage their own sites' WAF settings

**Status:** built (2026-10-24), phases 0–3: W1–W12 in section 6, as recommended except W1, W2, W9, W10 and W12, which section 6 records as decided. Kubernetes (phase 4) is still to do. Findings are in section 9. Where it lives: [the projects README](../../roles/projects/README.md#waf-labels).

## 1. Why

A WAF that blocks a real user's request is a false positive, and the people who notice first are the project's own admins: their users report it, and they know which page and which form. Today they can neither see why a request was blocked nor change anything about it. Every change waits for a superuser and a playbook run, so the pressure is to turn protection off for the whole site rather than exclude the one rule that misfired.

This plan lets a project-admin tune their own sites in their own Compose file, with the labels BunkerWeb's own documentation uses (`bunkerweb.USE_ANTIBOT: "no"`), so its examples work as they are. The labels reach the host the way the Compose file already does: checked, applied by the updater, rolled back if it breaks, with every change visible to the superusers. It also gives them a way to see what the WAF blocked, and a WAF section in `project-help`.

## 2. How a site's WAF settings work today

| Step | Where | What happens |
|---|---|---|
| A site is declared | `projects[].waf` in `group_vars` ([projects.yml](../../roles/common/defaults/main/projects.yml)) | `server_names`, `upstream_port` and an optional `settings` map of BunkerWeb setting names to values |
| It is checked | [the site checks](../../roles/bunkerweb/tasks/sites.yml#L32 "§doc bw.site-checks") | host names well-formed and unique, upstream ports unique and unprivileged, setting names `A-Z0-9_`, values on one line |
| It becomes BunkerWeb settings | the WAF's [Compose file](../../roles/bunkerweb/templates/waf-compose.yml.j2#L106 "§doc bw.compose-sites") (Compose hosts), the Helm values (Kubernetes) | multisite: `<first host name>_SERVER_NAME`, `_REVERSE_PROXY_HOST`, and each `settings` entry as `<first host name>_<NAME>`, in the scheduler's environment |
| Every site shares the global settings | [the global settings](../../roles/bunkerweb/vars/main.yml#L92 "§doc bw.global-settings"), from `bunkerweb_settings` in advanced.yml (BunkerWeb's own names and values) | ModSecurity with the OWASP Core Rule Set at paranoia level 1, bad-behaviour bans, the JavaScript antibot challenge, a `20r/s` rate limit (strict per site where passwords are guessed), `GET POST HEAD`, 10 MB bodies, country blocks, CrowdSec |
| It is applied | the playbook (projects role, "Apply changed WAF settings") | `compose up` recreates the scheduler with its new environment; the scheduler regenerates the NGINX configuration and pushes it to BunkerWeb |

Who can change what:

- **Superusers**, through the inventory and a playbook run, anything. The admin UI (discouraged, off by default) can change anything for every site, unreviewed.
- **Project-admins: nothing.** They cannot read the WAF's log either: `sudo project-logs` shows their own project's containers only, and the WAF is the internal project `bunkerweb`.
- **Rule exclusions were undocumented.** The bunkerweb README said to fix a false positive by excluding the one rule that misfires, without saying how. Phase 0 found that `settings` already can: a single-line `CUSTOM_CONF_MODSEC_<NAME>` holding the `SecRule` is applied to that site only (section 9); the README now shows it.

## 3. What a project-admin needs to tune

Most false positives, and most per-site needs, fall into a few groups. BunkerWeb setting names are from its [settings reference 🡽](https://docs.bunkerweb.io/latest/features/); all are per-site (multisite) settings.

| Need | BunkerWeb mechanism | Proposed for project-admins |
|---|---|---|
| One CRS rule misfires on one page or one field | a custom configuration of type `modsec`, loaded after the CRS: `SecRule REQUEST_FILENAME "@beginsWith /path" "…,ctl:ruleRemoveById=942100"`, or `ctl:ruleRemoveTargetById=942100;ARGS:comment` | **yes**, in that documented form, accepted only within a strict grammar (5.2) |
| An application the CRS knows (WordPress, Nextcloud, Drupal…) | CRS 3: a `modsec-crs` configuration setting `tx.crs_exclusions_<app>=1`; CRS 4 (BunkerWeb's default): a plugin, which BunkerWeb downloads (`MODSECURITY_CRS_PLUGINS`) | **no**, superusers only: a plugin is code fetched at run time (section 9) |
| Stricter inspection | paranoia level 2–4, a `modsec-crs` configuration: `SecAction "…,setvar:tx.blocking_paranoia_level=2"` | **yes**, raising it only: never below the level the superuser set (W9) |
| Watch before blocking | `MODSECURITY_SEC_RULE_ENGINE=DetectionOnly` | W4 |
| ModSecurity or the CRS off | `USE_MODSECURITY`, `USE_MODSECURITY_CRS` | **no**, superusers only |
| An API, a webhook, a health probe the antibot challenge blocks | `USE_ANTIBOT` (`no`, `javascript`, `captcha`, …), `ANTIBOT_IGNORE_URI` | **yes** |
| Clients banned for errors the application returns on purpose (an API's 404s) | `BAD_BEHAVIOR_STATUS_CODES`, `_THRESHOLD`, `_COUNT_TIME`, `_BAN_TIME` | **yes**, within bounds |
| Rate limits that fit the application | `LIMIT_REQ_URL_<n>`, `LIMIT_REQ_RATE_<n>`, `LIMIT_CONN_MAX_HTTP1`/`_HTTP2` | **yes**, within bounds |
| Uploads, methods, websockets, slow backends | `MAX_CLIENT_SIZE`, `ALLOWED_METHODS`, `REVERSE_PROXY_WS`, `REVERSE_PROXY_READ_TIMEOUT` and friends | **yes**, within bounds (`ALLOWED_METHODS` from a fixed set of verbs) |
| Browser policy | `CONTENT_SECURITY_POLICY`, `PERMISSIONS_POLICY`, `REFERRER_POLICY`, CORS (`USE_CORS`, `CORS_ALLOW_ORIGIN`, …) | **yes**, with a strict character set (section 4) |
| Countries | `WHITELIST_COUNTRY`, `BLACKLIST_COUNTRY` | **yes**, ISO codes only |
| Skip every check for some clients or paths | `USE_WHITELIST`, `WHITELIST_IP`, `WHITELIST_URI`, `WHITELIST_USER_AGENT` | **no**: a whitelist entry bypasses the whole WAF, not one rule |
| Where requests go, which names the site has, its certificates | `SERVER_NAME`, `REVERSE_PROXY_HOST`, `REVERSE_PROXY_URL*`, `AUTO_LETS_ENCRYPT`, custom certificates | **never** (section 4) |
| Anything else: custom NGINX or Lua, plugins downloaded at run time | other `CUSTOM_CONF_*` types, `MODSECURITY_CRS_PLUGINS` | **never** |

## 4. Why an allowlist, not free-form settings

One WAF serves every site on the host. Its account reaches every protected project's upstream, and its container holds every site's TLS keys. BunkerWeb renders setting values and custom configurations verbatim into NGINX and Lua; its own API documentation classes writing a service's settings or configs as **admin-equivalent**, and its API scopes a token to a service, not to what it may write ([BunkerWeb API 🡽](https://docs.bunkerweb.io/latest/api/)). So a project-admin who could write any setting could:

- **send their site's traffic anywhere the WAF reaches:** `REVERSE_PROXY_HOST` pointed at another project's upstream on 127.0.0.1, which the firewall lets the WAF reach, but not the project itself;
- **claim another site's host name** (`SERVER_NAME`), or get a certificate for it;
- **run code in the WAF** with a custom NGINX or Lua configuration: read other sites' keys, log their visitors' requests, or turn their protection off.

Each of these turns "admin of one project" into "admin of every site behind the WAF". The allowlist keeps a project-admin's reach to their own sites' protection: the worst they can do is weaken it, and only for their own users. Every value is checked against a grammar of its own (numbers within bounds, fixed choices, ISO codes, paths, header values with no quotes, backslashes, `$`, braces or line breaks; ModSecurity text only in the forms of 5.2), and the settings are written with the site's own prefix by projectctl, never by the project.

## 5. Design

### 5.1 Labels in the project's Compose file

Every project behind the WAF (W2) can carry BunkerWeb's documented labels on the service its site points to, the one that publishes `waf.upstream_port` on 127.0.0.1. The settings a superuser gives the site in the inventory (`waf.settings`, a paranoia directive among them) override the labels (W1):

```yaml
# docker-compose.yml: the same file runs elsewhere, BunkerWeb's own
# services included; here they are ignored (W10) and this host's WAF
# serves the site.
services:
  app:
    image: ghcr.io/example/app:1.4
    labels:
      bunkerweb.USE_ANTIBOT: "no"                                # an API: clients cannot run JavaScript
      bunkerweb.BAD_BEHAVIOR_STATUS_CODES: "400 401 403 405 444" # 404 left out: an API answers it
      bunkerweb.MAX_CLIENT_SIZE: "50m"
      # rule 942100 (SQL injection) misfires on the search form, under /search only:
      bunkerweb.CUSTOM_CONF_MODSEC_search: >-
        SecRule REQUEST_FILENAME "@beginsWith /search"
        "id:1000001,phase:1,pass,nolog,ctl:ruleRemoveById=942100"
      # the CRS's WordPress profile:
      bunkerweb.CUSTOM_CONF_MODSEC_CRS_wordpress: >-
        SecAction "id:1000002,phase:1,pass,nolog,setvar:tx.crs_exclusions_wordpress=1"
  bunkerweb:
    image: bunkerity/bunkerweb:1.6.15
    # ...
```

```yaml
# docker-compose.host.yml: this host's additions (W11), here the site's
# upstream on loopback, where only the WAF may reach it.
services:
  app:
    ports:
      - "127.0.0.1:20001:8080"
```

```yaml
# the projects entry
  - name: app
    repo: "https://git.example.com/team/app.git"
    compose_file: [docker-compose.yml, docker-compose.host.yml]
    waf:
      server_names: [app.example.com]
      upstream_port: 20001
```

These are the labels of BunkerWeb's "autoconf" integration, which watches a container engine for them. Nothing watches here: projectctl reads them from the project's normalised Compose model, the one it already checks for every commit (`compose config`, which merges the project's Compose files, W11), so no container needs an engine socket and no label is believed before it is checked.

### 5.2 Checked by projectctl

When a commit changes them, projectctl checks the labels with the rest of the Compose file. A label it does not take is ignored, with a notice, and never refuses the commit (W12):

- **Only the site's service:** labels on any other service are ignored, with a warning, so a sidecar cannot change the site.
- **No WAF of the project's own** (W10): services running BunkerWeb's images (`bunkerity/bunkerweb`, `-scheduler`, `-autoconf`, `-ui`, `-api`, `-all-in-one`), as the examples in BunkerWeb's documentation include, are ignored without a warning: their images are not pulled, they never start (projectctl's override gives them a Compose profile nothing activates), their labels are not read, and the checks skip them (the autoconf service's engine socket mount among them). A dependency of another service on one of them is dropped. The same file still runs elsewhere with its own WAF.
- **No routing:** `bunkerweb.SERVER_NAME`, `USE_REVERSE_PROXY`, `REVERSE_PROXY_HOST`, `REVERSE_PROXY_URL` and the rest of section 3's "no" and "never" rows are ignored, with one notice naming them all: on this host only the superuser sets them, in the inventory's `waf:` section.
- **Everything else** must be in the allowlist (section 3), with a value that matches its grammar. A setting the superuser gave the site in the inventory (`waf.settings`) wins over the label of the same name (W1).
- **ModSecurity text** (W6) is accepted only as `CUSTOM_CONF_MODSEC_<name>` (after the CRS) or `CUSTOM_CONF_MODSEC_CRS_<name>` (before it), one directive per label, in these forms:
  - `SecRuleRemoveById <ids>` and `SecRuleUpdateTargetById <id> "!<FIELD>:<name>"`;
  - one `SecRule` on `REQUEST_FILENAME` or `REQUEST_URI` with `@beginsWith`, `@streq` or `@endsWith` and a plain path, whose actions are only `id` (1000000 and up), `phase:1` or `2`, `pass`, `nolog` and `ctl:ruleRemoveById`, `ctl:ruleRemoveTargetById` or `ctl:ruleRemoveByTag`;
  - one `SecAction` setting `tx.blocking_paranoia_level=1`–`4`, never below the site's minimum (W9).

  Anything else (other operators or actions, `exec`, `chain`, a second directive, other `CUSTOM_CONF_*` types) is ignored, with a note. Fields are `ARGS`, `ARGS_NAMES`, `REQUEST_HEADERS` or `REQUEST_COOKIES`, with a plain name.

The allowlist and its grammars live in the projects role, version-controlled with the playbook; changing them is a reviewed commit, not a setting. The labels also end up on the running containers, harmlessly: nothing on the host reads them there.

### 5.3 Applied by the updater, rolled back if the WAF breaks

projectctl writes the checked settings, prefixed with the site's first host name, into a root-owned environment file for the scheduler, one per project (`/etc/projects/bunkerweb/sites/<project>.env`), the ModSecurity labels as `<site>_CUSTOM_CONF_MODSEC_<name>` (and `_MODSEC_CRS_`). Then it applies the WAF (`compose up`, which recreates the scheduler only, as a playbook run does today), waits for the WAF to be healthy and the project's site to answer, and on failure restores the previous file and rolls back and holds the commit, as for any failing commit. The other sites keep their settings throughout.

### 5.4 Seeing what the WAF blocked

`sudo waf-log <project>` (a helper like `project-logs`: fixed options, no pager) shows the WAF's lines for the project's host names only: time, client address, method, path, and for a ModSecurity block the rule ID and its message. That is what an exclusion needs. With `MODSECURITY_SEC_RULE_ENGINE: DetectionOnly` (W4) the same lines show what would have been blocked, without blocking it.

### 5.5 Every change is visible

Each applied change to a site's labels raises an alert to the security list and the project's admins, with the settings before and after: `notice` for most, `warning` for one that weakens protection (DetectionOnly, antibot off, a lower paranoia level, raised limits). `project-help` shows each site's current WAF settings and their source (inventory or label).

### 5.6 Kubernetes

On Kubernetes nodes the sites are rendered into the Helm values by a playbook run, and no updater fetches the project's repository. BunkerWeb's Kubernetes integration reads the same settings as Ingress annotations (`bunkerweb.io/<SETTING>`), the analogue to follow there later. Phase 2 covers Compose hosts (W7).

### 5.7 `project-help`

A WAF section for projects behind the WAF: what it does (ModSecurity and the CRS, bad-behaviour bans, the antibot challenge, rate limits), how it is hardened here (its own unprivileged account, sites from the inventory only, upstreams on loopback that only the WAF may reach, the database with no network), the commands (`sudo waf-log`, the labels and `sudo projectctl update`), each site's settings with their source (inventory or label), and BunkerWeb's documentation.

## 6. Decisions

Decided 2026-10-24:

- **W1. Where project-admins write their settings: BunkerWeb's documented `bunkerweb.<SETTING>` labels in their Compose files,** read by projectctl. A setting a superuser gives the site in the inventory overrides the label of the same name (this settles W5). Rejected: a `waf.yml` of this playbook's own, the inventory only, BunkerWeb's API (a new service whose tokens scope which site, not what is written, section 4).
- **W2. On for every project** behind the WAF; no opt-in.
- **W3. What they may set: the allowlist** of section 3, not a denylist (BunkerWeb adds settings with each release, and a denylist would let every new one through unreviewed).
- **W4. DetectionOnly (log, do not block): allowed,** with a `warning` alert when it is turned on and on every playbook run while it stays on. Turning ModSecurity or the CRS off stays superuser-only.
- **W5. Inventory and labels:** settled by W1, the inventory wins.
- **W6. Exclusions: BunkerWeb's documented `CUSTOM_CONF_MODSEC` labels, within the grammar of 5.2,** which allows nothing but removing rules, targets or tags, an application profile and the paranoia level. Any other ModSecurity text could do anything ModSecurity can, for every site (section 4).
- **W7. Compose hosts first,** Kubernetes later (no per-project updater there yet; BunkerWeb's Ingress annotations are the analogue).
- **W8. Project-admins read the WAF's log for their own sites' host names** (`waf-log`), since nobody can write an exclusion without the rule ID.
- **W9. The paranoia level can only be raised.** A label may set a site's level above the minimum: the level of the paranoia directive in the site's `waf.settings` if a superuser set one, else the one in `bunkerweb_settings` (advanced.yml, 1). (First built as two variables of the playbook's own, `bunkerweb_paranoia_level` and `waf.paranoia_level`; replaced the next day by BunkerWeb's and the Core Rule Set's own directive, `CUSTOM_CONF_MODSEC_CRS_PARANOIA`, which the role reads the level from.) A superuser can thus set a floor no commit lowers.
- **W10. BunkerWeb's own services in a project's Compose files are ignored, without a warning** (5.2), so the same repository and Compose file can be deployed elsewhere, without this playbook, with its own WAF.
- **W12. A label this host does not take is ignored, never refusing the commit** (decided later the same day): it may be meant for another WAF where the same Compose file runs. One notice names every superuser-only label (routing and host names, certificates, whitelists, ModSecurity itself); every other ignored label (a value out of bounds, ModSecurity text outside the grammar, a paranoia level below the minimum) gets a note of its own. The notices reach the update log, the alerts and `project-help`.
- **W11. Several Compose files per project** (`compose_file: [docker-compose.yml, docker-compose.host.yml]`), merged by Compose as usual, labels included: the familiar way to add this host's upstream port (and the WAF labels) to a file shared with development or other hosts.

## 7. Risks and what is out of scope

- **A project-admin can weaken their own sites' protection**, by design: the alerts (5.5) make it visible. They cannot reach other sites, other upstreams, names or certificates.
- **BunkerWeb's own checks** reject a value its setting does not accept; phase 0 checks whether a rejected value affects only that site or stops the scheduler, which decides how much projectctl must check itself.
- **A scheduler restart** applies every change; phase 0 checks that BunkerWeb keeps serving every site during it.
- **Out of scope:** the admin UI (superusers only, discouraged as before), certificates and host names, custom error pages, BunkerWeb plugins.

## 8. Phases

0. **Spike** on the test hosts: a per-site `CUSTOM_CONF_MODSEC` from the scheduler's environment removes one rule for one site only; an environment-file change recreates the scheduler and BunkerWeb serves every site throughout; the log lines carry the host name, rule ID and message `waf-log` needs; what an invalid value does.
1. **Seeing and asking:** `sudo waf-log <project>`, and the WAF section in `project-help` (asking a superuser to change the inventory). Useful on its own, whatever W1 decides.
2. **Labels:** several Compose files per project (W11); BunkerWeb's own services ignored (W10); the paranoia minimum (W9); the allowlist and grammars, the label checks, the per-project environment file, inventory precedence, apply and rollback, holds; tested in the podman and projects_docker scenarios (an exclusion label that unblocks one path and not another, a refused label, an ignored BunkerWeb service, a paranoia level below the minimum refused, an inventory setting winning over a label, a rollback).
3. **Visibility:** the change alerts, `project-help` showing each site's settings and their source, the READMEs and the CHANGELOG.
4. **Kubernetes**, if W7 (b) or later.

## 9. Findings (2026-10-24)

From the podman test hosts (BunkerWeb 1.6.15, CRS 4.29):

- **A per-site exclusion from the scheduler's environment works.** `<site>_CUSTOM_CONF_MODSEC_SEARCH: 'SecRule REQUEST_FILENAME "@beginsWith /search" "id:1000001,phase:1,pass,nolog,ctl:ruleRemoveById=942100"'` let an SQL-injection probe through under `/search` and nowhere else, and other rules (XSS) still blocked there. It fits the existing `settings` checks (an upper-case name, a one-line value), so superusers can write exclusions today; `molecule/podman` tests it.
- **Applying it** recreated the scheduler (and the containers in its network namespace) through `projectctl start bunkerweb`; the site answered again within seconds. Whether the other sites keep serving throughout (section 7) is still to be measured with a load during the change.
- **The log carries what an exclusion needs.** Each matched rule is an nginx error line with `[id]`, `[msg]`, `[data]` (the field, `ARGS:id`), `[uri]`, `[unique_id]` and nginx's `client:` and `server: <site>`; the block is a separate line for rule 949110 (the anomaly score), with the same `unique_id`; the access line starts with the site's host name. ModSecurity's audit log goes to the same output, with the raw request and response headers (cookies included), so `waf-log` shows only the lines tagged with the site and never those sections.
- **A per-project Compose override for the scheduler works** (`-f /etc/projects/bunkerweb/sites/<project>.json` after the WAF's own files): its `environment` entries merge with the rendered ones, and values arrive exactly as written, single quotes and semicolons included (`CONTENT_SECURITY_POLICY: "default-src 'self'; img-src 'self' data:"`), which an env file's quoting rules would not promise.
- **The paranoia level per site works** as a `CUSTOM_CONF_MODSEC_CRS_<NAME>` holding `SecAction "id:…,phase:1,pass,nolog,setvar:tx.blocking_paranoia_level=2"`: rule 920320 (a missing User-Agent header, paranoia level 2) matched on that site afterwards and not before.
- **An invalid value is dropped silently** (`MAX_CLIENT_SIZE: lots`): the site keeps serving with BunkerWeb's default for that setting, and other sites are unaffected. So projectctl's grammars must refuse such a value themselves, or a project-admin would never learn why their label did nothing.
- **The CRS's application profiles are plugins in CRS 4.** BunkerWeb 1.6 runs CRS 4 by default, which has no `tx.crs_exclusions_*` variables any more: WordPress, Nextcloud and the others are plugins BunkerWeb downloads (`MODSECURITY_CRS_PLUGINS`). That is code fetched at run time, so it stays a superuser's setting, and labels offer no application profiles.
- **The setting names and value formats** of the allowlist were checked against BunkerWeb 1.6.15's own plugin definitions (`/usr/share/bunkerweb/core/*/plugin.json` in its images): every name exists and is a per-site setting, and every grammar is at least as strict as BunkerWeb's own.
