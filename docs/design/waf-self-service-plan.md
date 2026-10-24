# Plan: project-admins manage their own sites' WAF settings

**Status:** draft (2026-10-24), for decision: W1–W9 in section 6.

## 1. Why

A WAF that blocks a real user's request is a false positive, and the people who notice first are the project's own admins: their users report it, and they know which page and which form. Today they can neither see why a request was blocked nor change anything about it. Every change waits for a superuser and a playbook run, so the pressure is to turn protection off for the whole site rather than exclude the one rule that misfired.

This plan lets a project-admin tune their own sites from their own repository, the way their Compose file already reaches the host: checked, applied by the updater, rolled back if it breaks, with every change visible to the superusers. It also gives them a way to see what the WAF blocked, and a WAF section in `project-help`.

## 2. How a site's WAF settings work today

| Step | Where | What happens |
|---|---|---|
| A site is declared | `projects[].waf` in `group_vars` ([features.yml](../../group_vars/all/features.yml)) | `server_names`, `upstream_port` and an optional `settings` map of BunkerWeb setting names to values |
| It is checked | [the site checks](../../roles/bunkerweb/tasks/sites.yml#L37 "§doc bw.site-checks") | host names well-formed and unique, upstream ports unique and unprivileged, setting names `A-Z0-9_`, values on one line |
| It becomes BunkerWeb settings | the WAF's [Compose file](../../roles/bunkerweb/templates/waf-compose.yml.j2#L97 "§doc bw.compose-sites") (Compose hosts), the Helm values (Kubernetes) | multisite: `<first host name>_SERVER_NAME`, `_REVERSE_PROXY_HOST`, and each `settings` entry as `<first host name>_<NAME>`, in the scheduler's environment |
| Every site shares the global settings | [the global settings](../../roles/bunkerweb/vars/main.yml#L88 "§doc bw.global-settings"), from the `bunkerweb_*` variables in advanced.yml | ModSecurity with the OWASP Core Rule Set at paranoia level 1, bad-behaviour bans, the JavaScript antibot challenge, `2r/s` rate limit, `GET POST HEAD`, 10 MB bodies, country blocks, CrowdSec |
| It is applied | the playbook (projects role, "Apply changed WAF settings") | `compose up` recreates the scheduler with its new environment; the scheduler regenerates the NGINX configuration and pushes it to BunkerWeb |

Who can change what:

- **Superusers**, through the inventory and a playbook run, anything. The admin UI (discouraged, off by default) can change anything for every site, unreviewed.
- **Project-admins: nothing.** They cannot read the WAF's log either: `sudo project-logs` shows their own project's containers only, and the WAF is the internal project `bunkerweb`.
- **Rule exclusions have no mechanism.** The bunkerweb README says to fix a false positive by excluding the one rule that misfires, but `settings` takes single-line `NAME=value` pairs, and nothing turns them into the ModSecurity directive an exclusion needs.

## 3. What a project-admin needs to tune

Most false positives, and most per-site needs, fall into a few groups. BunkerWeb setting names are from its [settings reference 🡽](https://docs.bunkerweb.io/latest/features/); all are per-site (multisite) settings.

| Need | BunkerWeb mechanism | Proposed for project-admins |
|---|---|---|
| One CRS rule misfires on one page or one field | a custom configuration of type `modsec`, loaded after the CRS: `SecRule REQUEST_FILENAME "@beginsWith /path" "…,ctl:ruleRemoveById=942100"`, or `ctl:ruleRemoveTargetById=942100;ARGS:comment` | **yes**, as structured exclusions (rule ID, optional path prefix, optional field) that projectctl turns into the directive; never free text |
| An application the CRS knows (WordPress, Nextcloud, Drupal…) | a `modsec-crs` configuration setting `tx.crs_exclusions_<app>=1` | **yes**, from the CRS's own list of application profiles |
| Stricter inspection | paranoia level 2–4, a `modsec-crs` configuration | **yes**, 1–4 |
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

Each of these turns "admin of one project" into "admin of every site behind the WAF". The allowlist keeps a project-admin's reach to their own sites' protection: the worst they can do is weaken it, and only for their own users. Every value is checked against a grammar of its own (numbers within bounds, fixed choices, ISO codes, paths, header values with no quotes, backslashes, `$`, braces or line breaks), and the settings are written with the site's own prefix by projectctl, never by the project.

## 5. Design

### 5.1 `waf.yml` in the project's repository

A superuser turns it on per project (W2): `waf: {self_service: true}` in the `projects` entry. The project's repository then carries `waf.yml` beside its Compose file:

```yaml
# waf.yml — this project's WAF settings, applied by the updater like the
# Compose file. Every site of the project (waf.server_names) gets them.
exclusions:
  - rule: 942100                  # SQL injection (libinjection) on the search form
    path: /search                 # optional: only under this path
    field: ARGS:q                 # optional: only for this field
  - rule: 920420                  # content type not allowed, whole site
crs_exclusions: [wordpress]       # the CRS's own application profile
paranoia_level: 1                 # 1–4
settings:
  USE_ANTIBOT: "no"               # an API: clients cannot run JavaScript
  BAD_BEHAVIOR_STATUS_CODES: "400 401 403 405 444"   # 404 left out: an API answers it
  MAX_CLIENT_SIZE: 50m
```

### 5.2 Checked by projectctl

When a commit changes `waf.yml`, projectctl checks it like the Compose file (refused and held if it fails):

- every key is in the allowlist (section 3), every value matches its grammar;
- a setting the superuser set in the inventory (`waf.settings`) cannot be overridden: those keys are locked;
- exclusions name numeric CRS rule IDs, paths start with `/` and hold no spaces or quotes, fields are `ARGS:`, `ARGS_NAMES:`, `REQUEST_HEADERS:` or `REQUEST_COOKIES:` with a plain name.

The allowlist and its grammars live in the projects role, version-controlled with the playbook; changing them is a reviewed commit, not a setting.

### 5.3 Applied by the updater, rolled back if the WAF breaks

projectctl writes the checked settings, prefixed with the site's first host name, into a root-owned environment file for the scheduler, one per project (`/etc/projects/bunkerweb/sites/<project>.env`), with the exclusions turned into `<site>_CUSTOM_CONF_MODSEC_project-<name>` directives it generates itself. Then it applies the WAF (`compose up`, which recreates the scheduler only, as a playbook run does today), waits for the WAF to be healthy and the project's site to answer, and on failure restores the previous file and holds the commit, as for a failing Compose change. The other sites keep their settings throughout.

### 5.4 Seeing what the WAF blocked

`sudo waf-log <project>` (a helper like `project-logs`: fixed options, no pager) shows the WAF's lines for the project's host names only: time, client address, method, path, and for a ModSecurity block the rule ID and its message. That is what an exclusion needs. With `MODSECURITY_SEC_RULE_ENGINE: DetectionOnly` (W4) the same lines show what would have been blocked, without blocking it.

### 5.5 Every change is visible

Each applied `waf.yml` change raises an alert to the security list and the project's admins, with the settings before and after: `notice` for most, `warning` for one that weakens protection (DetectionOnly, antibot off, a lower paranoia level, raised limits). `project-help` shows each site's current WAF settings and their source (inventory or `waf.yml`).

### 5.6 Kubernetes

On Kubernetes nodes the sites are rendered into the Helm values by a playbook run, and no updater fetches the project's repository. Phase 1 covers Compose hosts (W7).

### 5.7 `project-help`

A WAF section for projects behind the WAF: what it does (ModSecurity and the CRS, bad-behaviour bans, the antibot challenge, rate limits), how it is hardened here (its own unprivileged account, sites from the inventory only, upstreams on loopback that only the WAF may reach, the database with no network), the commands (`sudo waf-log`, `waf.yml` and `sudo projectctl update`, or "ask a superuser" when self-service is off), and BunkerWeb's documentation.

## 6. Decisions

- **W1. Where project-admins write their settings.** (a) `waf.yml` in their repository, applied by the updater. (b) Still the inventory, through a superuser, with `waf-log` to find what to ask for. (c) BunkerWeb's API, with a token per service. Recommended: (a); it reuses the commit path (checks, rollback, holds, alerts). (c) adds a service, and its tokens scope which site, not what is written (section 4).
- **W2. Opt-in.** (a) Per project, by a superuser (`waf.self_service: true`). (b) On for every project with project-admins. Recommended: (a); a superuser decides whose admins may weaken a public site.
- **W3. What they may set.** (a) The allowlist in section 3. (b) Any setting except a denylist. Recommended: (a); BunkerWeb adds settings with each release, and a denylist would let every new one through unreviewed.
- **W4. DetectionOnly (log, do not block).** (a) Allowed, with a `warning` alert when it is turned on and on every playbook run while it stays on. (b) Superusers only. Recommended: (a); it is the safe way to find every false positive of a new application before blocking, and turning the CRS off entirely stays superuser-only.
- **W5. Inventory settings and `waf.yml`.** (a) The inventory's keys are locked; `waf.yml` sets the rest. (b) `waf.yml` overrides the inventory. Recommended: (a); a superuser can fix a floor (`USE_ANTIBOT: javascript`) that no commit removes.
- **W6. Exclusion forms.** (a) Rule ID for the whole site, under a path, or for one field, all generated by projectctl. (b) Also raw `SecRule` lines. Recommended: (a); a raw directive can do anything ModSecurity can, for every site (section 4).
- **W7. Kubernetes.** (a) Compose hosts first, Kubernetes later. (b) Both at once. Recommended: (a); Kubernetes has no per-project updater yet.
- **W8. Who reads the WAF's log.** (a) Project-admins, for their own sites' host names only (`waf-log`). (b) Superusers only. Recommended: (a); without the rule ID nobody can write an exclusion.
- **W9. Paranoia level per site.** (a) 1–4. (b) Raising only above the global level. Recommended: (a); the global level is 1, the lowest, so in practice only raising is possible.

## 7. Risks and what is out of scope

- **A project-admin can weaken their own sites' protection**, by design: the alerts (5.5) make it visible. They cannot reach other sites, other upstreams, names or certificates.
- **BunkerWeb's own checks** reject a value its setting does not accept; phase 0 checks whether a rejected value affects only that site or stops the scheduler, which decides how much projectctl must check itself.
- **A scheduler restart** applies every change; phase 0 checks that BunkerWeb keeps serving every site during it.
- **Out of scope:** the admin UI (superusers only, discouraged as before), certificates and host names, custom error pages, BunkerWeb plugins.

## 8. Phases

0. **Spike** on the test hosts: a per-site `CUSTOM_CONF_MODSEC` from the scheduler's environment removes one rule for one site only; an environment-file change recreates the scheduler and BunkerWeb serves every site throughout; the log lines carry the host name, rule ID and message `waf-log` needs; what an invalid value does.
1. **Seeing and asking:** `sudo waf-log <project>`, and the WAF section in `project-help` (asking a superuser to change the inventory). Useful on its own, whatever W1 decides.
2. **`waf.yml`:** the allowlist and grammars, the checks, the per-project environment file, apply and rollback, holds; tested in the podman and projects_docker scenarios (an exclusion that unblocks one path and not another, a refused setting, a rollback).
3. **Visibility:** the change alerts, `project-help` showing each site's settings and their source, the READMEs and the CHANGELOG.
4. **Kubernetes**, if W7 (b) or later.
