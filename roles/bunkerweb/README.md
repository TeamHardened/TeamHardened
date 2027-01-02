# Role: bunkerweb

![Layer: network edge](../../docs/diagrams/layer-network-edge.svg)

## In one sentence

A web application firewall (WAF) stands between the internet and your web applications, reads every request, and turns away the ones that look like attacks, so a flaw in an application is much harder to reach. This role deploys [BunkerWeb 🡽](https://www.bunkerweb.io/), an NGINX-based WAF, in front of your `projects`.

**Assumes:** [attack surfaces](../../README.md#attack-surfaces) and [defence in depth](../../README.md#defence-in-depth). **Builds on:** the [firewall](../firewall/README.md) (which hands ports 80/443 to the WAF) and the [projects](../projects/README.md) role (which runs the WAF and the projects behind it on Compose hosts). The design and its decisions are in [docs/design/bunkerweb-plan.md](../../docs/design/bunkerweb-plan.md) .

## Concepts

### What a WAF does that a firewall cannot

The host firewall sees addresses and ports. To it, an order placed in an online shop and an SQL injection attack are the same thing: a connection to port 443. A web application firewall works one level up. It ends the visitor's HTTPS connection itself, reads the whole request (address, headers, body) as the application would, checks it, and only then passes it on. Its checks come in four kinds:

- **Signatures:** patterns of known attacks. The [OWASP Core Rule Set 🡽](https://coreruleset.org/) recognizes SQL injection, cross-site scripting, path traversal and the rest of the OWASP Top 10.
- **Behaviour:** too many requests from one address (rate limits), or too many errors, which is what scanners produce (bad-behaviour bans).
- **Reputation:** addresses that other servers have already seen attacking (the optional CrowdSec feed).
- **Bots:** a small JavaScript challenge that a browser solves without the visitor noticing, and most scripts cannot.

A WAF does not fix a vulnerable application; it makes the vulnerability much harder to reach, and buys time to patch it.

### One address, many sites

The WAF is a **reverse proxy**: visitors connect to it, and it opens its own connection to the application, the **upstream**. One WAF serves many applications at one address by looking at the host name each request asks for (each name is a **site**) and refuses names it does not know. For the WAF to be worth anything, it must be the only way in: here each upstream listens only on the server's loopback address (`127.0.0.1`), where the internet cannot reach it, and the firewall lets only the WAF connect to it.

### Walkthrough: a visitor loads a website

<details>
<summary>A visitor loads a website, step by step</summary>

A request from a visitor, who may be an attacker, passes six controls before it reaches the project. 1, the firewall redirects port 443 to the WAF on 8443 and drops every port nothing serves. 2, BunkerWeb terminates HTTPS with the site's certificate, which stops eavesdropping and tampering. 3, it serves only known host names, which stops scans by IP address. 4, the OWASP Core Rule Set stops injection, cross-site scripting and path traversal. 5, rate limits and bans stop floods, bots and brute force. 6, the firewall lets only the WAF connect to the project's port on loopback, which stops requests that skip the WAF. 7, the project, running in its own account, gets only clean requests.

</details>

![A visitor loads a website, step by step](diagrams/request.svg)

What each step adds to the picture:

1. **Firewall** ([firewall](../firewall/README.md)): port 80 is redirected the same way, to 8080.
2. **TLS:** BunkerWeb obtains the certificate from Let's Encrypt and renews it.
3. **Site:** a request for any other host name is refused.
4. **Rules:** ModSecurity runs the rules; a match gets `403 Forbidden`, and a method you did not allow gets `405`.
5. **Limits:** also a bot challenge and, optionally, [CrowdSec](../crowdsec/README.md).
6. **Guard:** the project listens on `127.0.0.1:<upstream_port>`, which the firewall opens to the WAF alone.

The project's account is described in [projects](../projects/README.md). With a [Cloudflare tunnel](#behind-a-cloudflare-tunnel-cloudflared_enabled-true), requests arrive from `cloudflared` on the server itself and still pass steps 2–6.

## How this project hardens it

### Security threats addressed

| Threat | Mitigation in the code |
|---|---|
| OWASP Top 10 (SQLi, XSS, RCE, path traversal, …) | ModSecurity + the OWASP Core Rule Set inspect every request ([global WAF settings](vars/main.yml#L92 "§doc bw.global-settings")) |
| Application-layer floods, scanners, bots | rate limits, bad-behaviour bans and the JavaScript challenge (same settings) |
| Known malicious IPs | the CrowdSec community feed (optional) |
| Scanners probing by IP address | only [known host names](templates/waf-compose.yml.j2#L106 "§doc bw.compose-sites") are served |
| A project reached around the WAF | upstreams on `127.0.0.1` only, and the firewall lets only the WAF connect ([the WAF project](../projects/tasks/waf.yml#L17 "§doc bw.project")) |
| A project claiming another's host name | host names come from the inventory, and [each belongs to one site](tasks/sites.yml#L59 "§doc bw.site-checks") |
| A compromised WAF taking over the host | no container-engine socket, every capability dropped, `no-new-privileges` ([the WAF container](templates/waf-compose.yml.j2#L44 "§doc bw.compose-waf")); an unprivileged account that reaches only its upstreams on loopback |
| A stolen database password reaching the database | [MariaDB has no network at all](templates/waf-compose.yml.j2#L247 "§doc bw.compose-mariadb") |
| One container's leak exposing every secret | [one secrets file per container](tasks/settings.yml#L89 "§doc bw.secrets") |
| A compromised WAF reading the cluster's Secrets (Kubernetes) | no Ingress controller, [the chart's ClusterRole deleted](templates/k8s-kustomization.yaml.j2#L39 "§doc bw.k8s-clusterrole"), [no API token in any pod](templates/k8s-kustomization.yaml.j2#L57 "§doc bw.k8s-tokens") |
| A compromised WAF pod moving through the cluster (Kubernetes) | [NetworkPolicies](templates/k8s-network-policies.yaml.j2#L23 "§doc bw.k8s-netpol"): each component reaches only what it needs |
| A tampered image or chart | [images pinned by digest](vars/main.yml#L24 "§doc bw.images"), [the chart by SHA-256](vars/main.yml#L73 "§doc bw.chart") |
| Admin UI exposed | discouraged and [warned about on every run](tasks/validate.yml#L85 "§doc bw.ui-discouraged"); off by default; on, it listens on `127.0.0.1` and needs a password; a VPN (Tailscale or WireGuard) only as a separate choice |

### Sites

The WAF's sites are the `projects` entries with a `waf:` section, not container labels. There is no switch: a host runs the WAF exactly when it runs a project with a `waf:` section ([why](../common/defaults/main/waf.yml#L6 "§doc bw.feature")), such as the [WordPress sample](../../samples/wordpress/README.md) the example profiles start with. A host with no site runs no WAF, opens no web port and spends no memory on it. Each protected project publishes its service on loopback only:

```yaml
projects:
  - name: shop
    repo: "https://github.com/your-org/shop.git"
    waf:
      server_names: [shop.example.com, www.shop.example.com]
      upstream_port: 20001          # the compose file publishes "127.0.0.1:20001:<container port>"
      settings:                     # optional: BunkerWeb settings for this site only
        USE_ANTIBOT: "no"
```

A service that answers HTTPS only (a dashboard with a certificate of its own) takes `upstream_tls: true` on Compose hosts: the WAF then connects to it with TLS, over the host's loopback, without checking its certificate.

**The project's own labels** tune its site too, on Compose hosts: BunkerWeb's documented `bunkerweb.<SETTING>` labels on the service that publishes the upstream, from an allowlist that cannot reach other sites, applied by the updater with every commit ([projects role](../projects/README.md#waf-labels)). The inventory's `settings` win over a label of the same name, and the paranoia level they set (a `CUSTOM_CONF_MODSEC_CRS_PARANOIA` directive, else the one in `bunkerweb_settings`, 1) is the site's minimum, which labels may raise but not lower.

**A BunkerWeb template** can give a site its settings and rule files in one piece. BunkerWeb's [community templates 🡽](https://github.com/bunkerity/bunkerweb-templates) are directories with a `template.json` (the site's settings, and the files it needs) and those files under `configs/<type>/`; BunkerWeb's web UI imports them. This host configures BunkerWeb from the playbook alone, so it reads a template in one of two places:

- **The inventory names one** (`waf.template: <directory>`, relative to the deployment's inventory directory, or absolute). It is the superuser's choice, taken as written: [the role reads it](filter_plugins/waf_template.py#L1 "§doc bw.template") on the control node, and its settings and files become the site's own (a file becomes `CUSTOM_CONF_<TYPE>_<name>`, as BunkerWeb names a custom configuration), under the site's `settings`, which win setting by setting. Keep it in the deployment's repository, a reviewed copy or a git submodule at a pinned commit, never fetched at run time. The routing every template carries as a placeholder is left out, and a template that still holds `example.com`, or routes part of the site to an address of its own, is refused until `settings` gives the real value. A template's rules keep the IDs it gives them, so two sites can use the same one.
- **The project's repository holds one** (`template.json` at its root, Compose hosts): the updater reads it with every commit, held to the labels' rules, and the labels win over it ([projects role](../projects/README.md#waf-settings-from-the-projects-template)).

```yaml
    waf:
      server_names: [cloud.example.org]
      upstream_port: 20003
      template: bunkerweb-templates/templates/nextcloud   # a submodule of the deployment
      settings:
        MAX_CLIENT_SIZE: "10g"                           # wins over the template's
```

The same section works on Compose hosts and Kubernetes nodes. The role [checks every site](tasks/sites.yml#L59 "§doc bw.site-checks") before deploying: a host name belongs to one site only, upstream ports are unique, above 1023 and not the WAF's own, settings are real BunkerWeb setting names, and on Compose hosts the upstream is published on loopback only. Every site gets the [global WAF settings](vars/main.yml#L92 "§doc bw.global-settings") plus its own `settings`.

**The settings for every site** are one map, [`bunkerweb_settings`](../common/defaults/main/waf.yml#L24 "§doc bw.settings"), in BunkerWeb's own names and values, so any setting of [BunkerWeb's reference 🡽](https://docs.bunkerweb.io/latest/features/) can be added as its documentation writes it (`USE_ANTIBOT: "captcha"`, `ALLOWED_METHODS: "GET|POST|HEAD"`); its defaults are commented with why. A site's `settings` use the same names, without the site prefix BunkerWeb's multisite mode needs: the role adds it. The Core Rule Set's paranoia level is the rule set's own directive, as BunkerWeb documents it, `CUSTOM_CONF_MODSEC_CRS_PARANOIA: 'SecAction "id:900000,phase:1,pass,nolog,setvar:tx.blocking_paranoia_level=2"'`: [the role reads the level](filter_plugins/waf_paranoia.py#L1 "§doc bw.paranoia") from it as the minimum for every site, or for one site in its `settings`, and writes it back per site with an ID of its own, so that a project can raise its site's level but never lower it. Two kinds of setting are not in either: those the playbook sets itself, which tie each site to its project and the WAF's containers to each other (`SERVER_NAME`, `REVERSE_PROXY_*`, `MULTISITE`, `API_*`, `DATABASE_URI`, …), and secrets, which come from the vault. The role [refuses them](tasks/validate.yml#L100 "§doc bw.settings-checks") in `bunkerweb_settings`, saying where each comes from.

**A false positive** (a real request blocked) is fixed by excluding the one rule that misfires, for one path or one field, never by turning ModSecurity or the Core Rule Set off for the site. `sudo waf-log <project> --blocked` (the projects role, also for the project's project-admins) shows each matched rule with its ID, the path and the field it matched (`ARGS:id`), and each block. A custom ModSecurity configuration then removes the rule: the project's own `bunkerweb.CUSTOM_CONF_MODSEC_<name>` label, or a superuser's entry in the site's `settings` (BunkerWeb applies a `CUSTOM_CONF_MODSEC_<NAME>` after loading the Core Rule Set, for that site only):

```yaml
      settings:
        # rule 942100 (SQL injection) under /search only:
        CUSTOM_CONF_MODSEC_SEARCH: >-
          SecRule REQUEST_FILENAME "@beginsWith /search"
          "id:1000001,phase:1,pass,nolog,ctl:ruleRemoveById=942100"
        # ... or only for one field, everywhere on the site:
        CUSTOM_CONF_MODSEC_COMMENT: >-
          SecRule REQUEST_FILENAME "@rx ^/" "id:1000002,phase:1,pass,nolog,ctl:ruleRemoveTargetById=941100;ARGS:comment"
```

In `settings`, each rule needs an `id` of its own (1000000 to 9799999 are free: BunkerWeb's own rules use 9800000 to 9899999, the community templates' blocks among them, and labels get theirs from projectctl), and the whole value fits on one line. Longer rules belong in a template's files. The Core Rule Set's exclusion profiles for applications (WordPress, Nextcloud, Drupal and others) are plugins in its version 4, which BunkerWeb downloads (`MODSECURITY_CRS_PLUGINS`, a superuser's setting); they are listed in [its documentation 🡽](https://coreruleset.org/docs/).

**Why no autodiscovery:** BunkerWeb can also find sites by watching container labels, but that needs the Docker API (root-equivalent) or a socket proxy, cannot see a rootless host's per-project APIs at all, and would let any project's repository claim any host name. Here only the inventory can, and only superusers edit it.

### Sites for VPN users only

Some pages are for your own people, not the internet: a dashboard, a form for staff, an internal wiki. People without an SSH account cannot use an SSH tunnel to reach them, but they can join your VPN (Tailscale, WireGuard or strongSwan). `networks` on a site lets it answer only the VPNs it names, on Compose hosts:

```yaml
    waf:
      server_names: [dashboard.example.org]
      upstream_port: 20010
      networks: [tailscale]           # or wireguard, strongswan; public (the default) is everyone
      paths: [/dashboard/]            # optional: only this part of the application
      websockets: true                # optional: the dashboard's live updates
```

Such a site has three things around it:

- **Who may connect:** [only the VPNs' own addresses](templates/waf-compose.yml.j2#L172 "§doc bw.compose-vpn-only"). Everyone else gets `403 Forbidden` before the request reaches the project. These addresses can't be forged from outside: each VPN checks every peer's key, and the kernel drops a packet with a VPN source address that arrives on another interface (strict reverse-path filtering, [base role](../base/README.md)). [Which addresses each VPN has](defaults/main.yml#L38 "§doc bw.vpn-networks"): Tailscale's are the ranges every tailnet uses, so any device in your tailnet may connect. Who is in the tailnet, and what its access policy lets them reach, is the real limit.
- **Where the WAF listens:** when every site on the host is for VPN users only, ports 80 and 443 are [opened on the VPNs' interfaces alone](tasks/sites.yml#L232 "§doc bw.waf-interfaces"), so the host shows no web port to the internet at all. `bunkerweb_interfaces` [sets the interfaces](../common/defaults/main/waf.yml#L150 "§doc bw.interfaces") for every site. On a host with a second network (an office LAN, a home network, a network of devices) that must not see the websites, list the public interface alone, and the VPNs that sites name are added to it ([docs/multiple-networks.md](../../docs/multiple-networks.md)).
- **Only part of an application:** `paths` hands the WAF only those paths of the project (each a prefix: `/dashboard/` covers everything below it), and every other path answers 404. This suits a page that shares its port with an admin editor, such as Node-RED's dashboard and its flow editor. `websockets: true` lets a page's WebSocket connections through, which live dashboards use.

The [site checks](tasks/sites.yml#L144 "§doc bw.vpn-site-checks") refuse a VPN this host does not run, and a VPN-only site whose certificate would need the internet.

#### A certificate without a public web port

Let's Encrypt usually checks that you control a name by fetching a file from the site over the internet (the HTTP challenge). A site for VPN users only refuses that request, so it proves the name with a DNS record instead (the DNS challenge, `certificate: dns`, the default for such a site). BunkerWeb writes a TXT record through the API of the company that hosts the name's DNS zone, Let's Encrypt reads it, and BunkerWeb removes it. The name does not even need a public address: point it at the host's VPN address (in the tailnet's DNS, or a public record holding the VPN address, which reveals nothing that can be reached).

It needs [the provider's name](../common/defaults/main/waf.yml#L171 "§doc bw.dns-challenge") (`bunkerweb_dns_provider`, one of those BunkerWeb supports: bunny, cloudns, cloudflare, desec, digitalocean, domainoffensive, domeneshop, dnsimple, dnsmadeeasy, duckdns, dynu, gandi, gehirn, godaddy, google, hetzner, hosttech, infomaniak, ionos, linode, luadns, njalla, nsone, ovh, pdns, porkbun, route53, sakuracloud, scaleway and transip) and an API token in `secrets.yml`. Each credential is named as [the provider's certbot plugin 🡽](https://eff-certbot.readthedocs.io/en/stable/using.html#dns-plugins) names it:

```yaml
vault_bunkerweb_dns_credentials:
  dns_cloudflare_api_token: "…"     # Cloudflare: Zone → DNS → Edit, for this zone only
```

Create the token with the least it needs: editing DNS records of that one zone. Whoever holds it can obtain a certificate for any name in the zone, and with a broader token can change where your names point. Only the WAF's scheduler container receives it ([one secrets file per container](tasks/settings.yml#L89 "§doc bw.secrets")).

**During an internet outage** the site keeps working for the people who reach it over the VPN, with the certificate it has. A Let's Encrypt certificate lasts 90 days and is renewed 30 days before it expires, so an outage of up to about 30 days passes without warnings in browsers. Let's Encrypt is shortening its certificates (to 45 days by 2028), which shortens that margin with them. A site that must keep working through a longer outage needs a certificate from your own certificate authority, which every visitor's device must then trust (BunkerWeb's `USE_CUSTOM_SSL` in `settings`, with `AUTO_LETS_ENCRYPT: "no"`).

### Another port for HTTPS

A site with one public address can forward port 443 to one server only. When 443 belongs to another server, a site on this host can still be published at another port, such as `https://vpn.example.org:8443`: the router forwards outside port 8443 to this host. Devices on site reach the host itself, at its local address (the same name, in the site's own DNS), and dial it at that port too. So the WAF must answer there as well as on 443: [`bunkerweb_extra_https_ports`](../common/defaults/main/waf.yml#L160 "§doc bw.extra-https-ports") lists such ports, opened on the same interfaces as 443. Each is redirected to the WAF's own port, as 443 is; the WAF's own port (8443) is accepted as it is. The site itself needs nothing more: the WAF picks the site by its name, whatever the port.

The [Headscale sample 🡽](https://codefloe.com/TeamHardened/headscale) is such a site: devices on site must keep reaching it while the internet is down.

### A sign-in for pages that have none

A page with no login of its own (a dashboard, a status page, a small tool) can get one from the WAF: `sign_in: true` on its site sends everyone who is not signed in to your single sign-on first, and lets through only those who are. The sign-on proxy is [oauth2-proxy 🡽](https://oauth2-proxy.github.io/oauth2-proxy/) in a project on the same host, such as the Keycloak sample's `signon.yml` ([samples/README.md](../../samples/README.md)), which `bunkerweb_sign_in` [names](../common/defaults/main/waf.yml#L185 "§doc bw.sign-in"):

```yaml
bunkerweb_sign_in: {project: sso, port: 4180}

projects:
  - name: dashboard
    waf:
      server_names: [dash.example.org]
      upstream_port: 20010
      networks: [tailscale]
      sign_in: {groups: [staff]}       # or true: anyone the proxy lets in
```

For [each request](templates/waf-compose.yml.j2#L137 "§doc bw.compose-sign-in"), the WAF first asks the proxy who is asking (`/oauth2/auth`). Someone not signed in is sent to sign in, and back. Someone signed in, and in one of the site's `groups`, passes, and the WAF hands the project their identity in four headers: `X-Forwarded-User`, `X-Forwarded-Email`, `X-Forwarded-Preferred-Username` and `X-Forwarded-Groups`. The WAF sets these headers on every request, replacing any the visitor sent, and the same values under the names other applications read (`X-Auth-Request-User` and its kin, `Remote-User`), and the project is reached only through the WAF (its upstream listens on loopback, and the firewall lets only the WAF's account connect), so the project can trust them. It must not trust any other header for identity.

The [checks](tasks/sites.yml#L248 "§doc bw.sign-in-checks") require the proxy's project on this host and its port published on loopback; only the WAF's account may connect to it. The proxy's own pages, under `/oauth2/`, are part of every such site.

### Data the WAF sends out

BunkerWeb can send two kinds of data to its makers (`api.bunkerweb.io`), each with its own setting in [`bunkerweb_settings`](../common/defaults/main/waf.yml#L103 "§doc bw.data-out"). What each sends is read from BunkerWeb's own code, version 1.6.20 as pinned here; its documentation says less.

- **The anonymous report** (`SEND_ANONYMOUS_REPORT`, **on**) is usage statistics, once a day, which guide BunkerWeb's development. It covers BunkerWeb's version and integration, the database type and version, the OS, how many sites and instances there are, which settings differ from the defaults (names and counts, never values), the plugins' names and versions, and the admin UI's users without their names ([the code 🡽](https://github.com/bunkerity/bunkerweb/blob/v1.6.20/src/common/core/misc/jobs/anonymous-report.py#L37)). Nothing about the sites' visitors or content is included. This project encourages it: it costs the host nothing and helps the open-source WAF it relies on.
- **BunkerNet** (`USE_BUNKERNET`, **off** here; BunkerWeb's own default is on) is a community threat network. Each host reports the attackers it blocks, and every member downloads the combined list of attacking addresses once a day and blocks them too. Each time the WAF blocks a request from a public address, its report carries ([the code 🡽](https://github.com/bunkerity/bunkerweb/blob/v1.6.20/src/common/core/bunkernet/bunkernet.lua#L334)):
  - the visitor's address and the reason, with the rule's details, **including the text it matched** in the URL, a form field or the request body;
  - the method and the **full URL, query string included**;
  - six harmless request headers (`User-Agent`, `Accept`, its `-Encoding` and `-Language` variants, `Content-Type`, `Content-Length`), because `BUNKERNET_FILTER_HEADERS: "yes"` is set here; BunkerWeb's own default sends every other header too. `Cookie` and `Authorization` are never sent;
  - the site's host name and the time.

  For an attacker that costs nothing. But a real visitor blocked by mistake (a false positive) is reported the same way, and on some sites that one request carries what must stay private:
  - a **secret link**, such as a password reset, a shared download or an invitation, with its token in the URL;
  - **personal data in a URL**, such as a patient's search on a clinic's site or a customer's order number;
  - **what the visitor typed** into the form field that tripped the rule, such as a comment or a message.

**Why BunkerNet starts off:** a new site's false positives are not tuned out yet, so real visitors are blocked most often then. Once [`waf-log --blocked`](#sites) shows the remaining blocks are attacks, consider turning it on. You can turn it on for every site with `USE_BUNKERNET: "yes"` in `bunkerweb_settings`. You can also turn it on only for sites with no logins or personal data (a brochure site, a public blog) with the same line in that site's `waf.settings`. Every host that takes part helps protect the others.

### The database

BunkerWeb keeps its settings and the admin UI's accounts in a database. The default, `mariadb`, is a MariaDB container next to the WAF [with no network at all](templates/waf-compose.yml.j2#L247 "§doc bw.compose-mariadb"): it talks to the scheduler and the UI through a Unix socket that only they mount, so nothing can connect to it and it cannot connect anywhere. `sqlite` keeps a file instead (no admin UI); `external` uses an existing server over verified TLS. With `mariadb` the WAF needs no vault value: unless `vault_bunkerweb_db_password` sets one, [the password is generated on the host](tasks/db_password.yml#L2 "§doc bw.db-password") once and kept root-only, and Let's Encrypt's contact address is the first active superuser's email unless `vault_bunkerweb_le_email` sets another. The three choices and their settings are explained [in the deployment's settings.yml](../common/defaults/main/waf.yml#L193 "§doc bw.database-settings"); the role [checks them](tasks/validate.yml#L7 "§doc bw.validate") before deploying anything.


### The admin UI

**Discouraged.** The UI is a web application with full control of the WAF: attack surface the WAF itself does not need, and a second place where its settings change, unreviewed. It is there for learning BunkerWeb; once you know which settings you want, put them in the inventory (`projects[].waf`, `bunkerweb_settings`), where they are reviewed and versioned, and turn the UI off. Every run warns while it is on.

Two separate settings ([both](defaults/main.yml#L10 "§doc bw.ui-settings")): `bunkerweb_ui_enabled` turns it on, listening on `127.0.0.1` only, for a browser on that machine or through an SSH tunnel; `bunkerweb_ui_remote_access`, off by default, also opens it to your VPN, Tailscale or WireGuard (it needs one of them). The UI then listens on all addresses, and the firewall lets it through on `tailscale0` and `wg0` alone, the interfaces those roles trust; every other interface stays closed by UFW's default deny. Mind who that is: every device of your tailnet, or every peer of the WireGuard mesh, which includes your other servers, not only admin workstations. It needs a database server, asks for the vault credentials (turn on 2FA in the UI), and runs one worker process (`bunkerweb_ui_workers`), ~130 MB; the UI's own default, one per CPU, took ~820 MB on a 20-CPU host. Reach it through an SSH tunnel:

```bash
ssh -L 7000:localhost:7000 admin@your-server.example.com   # then open http://localhost:7000
```

## On your runtime

On every runtime:

- the WAF is the only way in to a protected site: public 80/443 reach BunkerWeb and nothing else;
- client addresses reach it unchanged, so bans and rate limits hit the real visitor;
- its processes run as an unprivileged user (UID 101) with every capability dropped;
- no WAF container holds a container-engine socket;
- its outbound traffic is limited to DNS and tcp/443 (Let's Encrypt, rule and blocklist updates, CrowdSec), plus the database server with `external`.

How each runtime achieves that differs:

<details>
<summary><strong>Compose hosts</strong> (Podman or Docker, rootless) — its own account and network namespace</summary>

The projects role [runs the WAF as an internal project](../projects/tasks/waf.yml#L17 "§doc bw.project"), `bunkerweb`, under the rootless account `ct-bunkerweb`; UID 101 inside the container maps to an unprivileged ID on the host. The WAF has its own network namespace and reaches each upstream on the host's loopback, [so the connection belongs to its account](templates/waf-compose.yml.j2#L44 "§doc bw.compose-waf"): on Podman through one `pasta` forward per upstream, on Docker through the account's own daemon, which maps the host's loopback to its gateway address, 10.0.2.2 (no other account's daemon does). The firewall's upstream guard then admits `ct-bunkerweb`, the project's own account and root, and nothing else, and the WAF's account may reach no other loopback port but DNS: a compromised WAF cannot talk to CrowdSec's API or a project's loopback-only database. Updates run through the projects role's update timer, with rollback. A changed setting (a new site, another certificate) is applied once the projects are up; a run that stops before that leaves it recorded on the host, and the next run applies it ([retried](../projects/tasks/waf.yml#L62 "§doc projects.waf-pending")).

</details>

<details id="kubernetes">
<summary><strong>Kubernetes</strong> — from the Helm chart, without its Ingress controller</summary>

The role installs BunkerWeb from its official [Helm chart 🡽](https://github.com/bunkerity/bunkerweb-helm) into an existing cluster, from [the first host of the `[kube_control_plane]` group](tasks/k8s_install.yml#L137 "§doc bw.k8s-kubeconfig"). The playbook does not create the cluster.

**No Ingress controller.** The chart's controller reads Secrets in every namespace and cannot run with less, so a compromised controller could read every Secret in the cluster. Sites therefore come from the `projects` entries with a [`kubernetes:` section](../common/defaults/main/projects.yml#L8 "§doc projects.projects-setting"), the same `waf:` a Compose host serves, each naming the Service it protects ([the sites](tasks/k8s_install.yml#L9 "§doc bw.k8s-sites")).

**How it runs:** a StatefulSet of BunkerWeb pods, at most one per node, each on its node's ports 80/443 ([hostPort](templates/k8s-kustomization.yaml.j2#L11 "§doc bw.k8s-hostports")); point the sites' DNS at those nodes. The scheduler configures each pod by its stable name and keeps the settings in the database (MariaDB or external; SQLite is refused, because the chart gives the scheduler no persistent volume). Redis shares bans and counters between the pods. The admin UI is a ClusterIP Service only, reached with `kubectl port-forward` and an SSH tunnel.

**What the role changes in the chart**, through a Helm post-renderer: [deletes the ClusterRole](templates/k8s-kustomization.yaml.j2#L39 "§doc bw.k8s-clusterrole") the chart creates even with the controller off, [mounts no API token in any pod](templates/k8s-kustomization.yaml.j2#L57 "§doc bw.k8s-tokens"), and [runs Redis and MariaDB unprivileged](templates/k8s-kustomization.yaml.j2#L71 "§doc bw.k8s-unprivileged") like the other components. [NetworkPolicies](templates/k8s-network-policies.yaml.j2#L23 "§doc bw.k8s-netpol") deny everything in the namespace except each component's own connections; they need a network plugin that enforces them (k3s's built-in one does; plain flannel does not).

**Protect the sites' backends too.** The role does not touch the applications' namespaces. A site's Service is still reachable by any pod that may reach it, which would bypass the WAF. A NetworkPolicy in each application's namespace closes that:

```yaml
apiVersion: networking.k8s.io/v1
kind: NetworkPolicy
metadata: {name: only-the-waf, namespace: shop}
spec:
  podSelector: {matchLabels: {app: shop}
  policyTypes: [Ingress]
  ingress:
    - from:
        - namespaceSelector: {matchLabels: {kubernetes.io/metadata.name: bunkerweb}
          podSelector: {matchLabels: {bunkerweb.io/component: bunkerweb}
```

Re-runs change nothing: [Helm runs only when something changed](tasks/k8s_install.yml#L373 "§doc bw.k8s-upgrade"), and the [cluster secrets are generated once](tasks/k8s_install.yml#L256 "§doc bw.k8s-secrets"). The namespace carries [Pod Security labels](templates/k8s-namespace.yaml.j2#L15 "§doc bw.k8s-podsecurity") that allow the hostPorts and report anything else.

</details>

## Check it yourself

These commands only read or send harmless test requests; they are safe on a production server. Replace `shop.example.com` with one of your sites.

1. **The site is served through the WAF:**

   ```bash
   curl -sI https://shop.example.com/ | head -1
   ```

   Expect your application's normal status line (often `HTTP/2 200` or a redirect).

2. **An attack is refused.** A harmless cross-site-scripting probe:

   ```bash
   curl -s -o /dev/null -w '%{http_code}\n' 'https://shop.example.com/?q=<script>alert(1)</script>'
   ```

   Expect `403`: the OWASP Core Rule Set matched it.

3. **Only the methods you allowed:**

   ```bash
   curl -s -o /dev/null -w '%{http_code}\n' -X QUERY https://shop.example.com/
   ```

   Expect `405` (with the default `ALLOWED_METHODS: "GET|POST|HEAD"` in `bunkerweb_settings`).

4. **Unknown host names get nothing.** From any other machine, using the server's IP address instead of a site name:

   ```bash
   curl -sk -o /dev/null -w '%{http_code}\n' https://203.0.113.10/
   ```

   Expect anything but your site: a `403`, or `000` when the connection is closed.

5. **Nobody skips the WAF.** On the server, as an account that is neither the WAF nor the project (`20001` is the site's `upstream_port`):

   ```bash
   sudo -u nobody curl -s -m 5 http://127.0.0.1:20001/ || echo refused
   ```

   Expect `refused`: the firewall lets only the WAF (and the project's own account) connect.

6. **What the WAF saw:**

   ```bash
   sudo project-logs bunkerweb -c bunkerweb-bunkerweb-1 -n 50
   ```

   <details>
   <summary><strong>Kubernetes</strong></summary>

   ```bash
   sudo kubectl -n bunkerweb logs bunkerweb-0 --tail 50
   ```

   </details>

   Each request is one line with the visitor's real address and the response code, so the `403`s from step 2 show up here too.

## Running it

### When the WAF blocks someone it should not

Sooner or later a real person gets a "403 Forbidden" page: an admin whose page builder loads a hundred files at once, a form whose text looks like code, an office whose visitors all share one address. The page shows a **Request ID** and the visitor's address. Four steps find out why and fix it for that case only.

1. **Ask the WAF about that request.** On the server, with the Request ID from the page:

   ```bash
   sudo waf-log <project> --request <Request ID>
   ```

   It shows the request and **why** the WAF refused it, with what to change ([the code](../projects/files/waf-log.py#L195 "§doc projects.waf-request")). Project-admins can run it for their own project. Without the ID, `sudo waf-log <project> --blocked -s -1h` lists everything refused in the last hour.

2. **If the address is banned, lift the ban.** A ban answers every request with 403, even plain images, so it hides the reason that started it:

   ```bash
   sudo waf-unban <project> <address>      # that project's site (its project-admins too)
   sudo waf-unban --all <address>          # every site (superusers)
   ```

   `waf-log --request` names the moment the ban began; `sudo waf-log <project> --blocked -s "<that time>"` then shows the requests that led to it. Lift the ban only after reading them, or it comes straight back ([the code](../projects/files/waf-unban.py#L5 "§doc projects.waf-unban")).

3. **Fix the cause, for that site only.** Each reason has its own setting, in the site's `waf.settings` (a superuser, in `settings.yml`) or the project's `bunkerweb.<SETTING>` labels (its developers, in the compose file):

   | `waf-log` says | Meaning | What to change |
   |---|---|---|
   | BANNED (bad behavior) | many error answers (403, 404, 429, …) from the address within a minute | stop the errors that caused it (step 2's list): usually one of the reasons below, or broken links (404) |
   | RATE LIMIT | more requests a second than `LIMIT_REQ_RATE` | raise it for the site, or for one path: `LIMIT_REQ_URL_1` / `LIMIT_REQ_RATE_1` |
   | REQUESTS AT ONCE | more parallel requests than `LIMIT_CONN_MAX_HTTP2` | raise it for the site |
   | MODSECURITY rules | the Core Rule Set took the request for an attack | if it was not one, exclude those rules for that path, or that field only: `waf-log` prints the exclusion to paste (below) |
   | the antibot CHALLENGE | a page a browser passes by itself | for an API or webhook that is not a browser: `USE_ANTIBOT: "no"` for that site |

   A ModSecurity exclusion removes the rules for one path (or one field), never ModSecurity for the site:

   ```yaml
   projects:
     - name: blog
       waf:
         server_names: [blog.example.com]
         upstream_port: 20001
         settings:
           CUSTOM_CONF_MODSEC_EXCEPTION1: >-
             SecRule REQUEST_FILENAME "@beginsWith /wp-admin/admin-ajax.php"
             "id:1000001,phase:1,pass,nolog,ctl:ruleRemoveTargetById=941100;ARGS:elementor_data"
   ```

   Every exclusion needs an `id` of its own, from 1000000 to 9799999. More on writing them: [Sites](#sites).

4. **Apply and check.** Run the playbook with `--tags bunkerweb` (or, for labels, let the project's update apply its new commit), then repeat what was blocked. `sudo waf-log <project> -f` follows the WAF's lines live while you do.

For a new site, the WAF can first only log what it would block: `MODSECURITY_SEC_RULE_ENGINE: "DetectionOnly"` in the site's `waf.settings` ([the setting](../common/defaults/main/waf.yml#L24 "§doc bw.settings")). Use the site normally for a few days, write the exclusions `waf-log --blocked` shows for real use, then remove the setting; every run warns while it is on.

### Behind a Cloudflare Tunnel (`cloudflared_enabled: true`)

Point each hostname's tunnel route at `http://localhost:80` in the Cloudflare dashboard ([cloudflared role](../cloudflared/README.md#routing-is-configured-in-the-cloudflare-dashboard)). The firewall's local redirect delivers it to the WAF. BunkerWeb trusts the `CF-Connecting-IP` header (the real visitor) only from loopback and the host's own addresses. A route pointed straight at a project's port can't reach it: the upstream guard refuses cloudflared's account.

### When the WAF does not start, or every site answers 503

The WAF's two databases are each set up once, on the WAF's first start, and neither repairs a setup that was cut short (a stop, a power cut, the host running out of memory). Both show the same way: the project never starts, or every site keeps answering "503 Service Unavailable" (normal only for a minute or two after a start, while the scheduler has not yet given the WAF its configuration). Two logs tell them apart:

```bash
sudo journalctl CONTAINER_NAME=bunkerweb-bw-scheduler-1 -n 30
sudo journalctl -u project-bunkerweb -n 30
```

- **The scheduler logs `Failed to retrieve database version`, over and over:** it was killed while it created its tables, which now lack the row that says which version they are. The compose file gives the scheduler two minutes to stop for that reason ([the scheduler](templates/waf-compose.yml.j2#L84 "§doc bw.compose-scheduler")).
- **The project fails with `container bunkerweb-bw-db-1 is unhealthy`** (or `exited (1)` after `Unable to start server` in `sudo journalctl CONTAINER_NAME=bunkerweb-bw-db-1`): MariaDB was stopped before it created its accounts. It starts on the files it had written, without the WAF's database or the account its health check uses.

The database holds nothing the playbook cannot write again (the settings come from the compose file; certificates live in `bunkerweb_bw-storage`), so start it afresh:

```bash
sudo systemctl stop project-bunkerweb
sudo -u ct-bunkerweb podman volume rm bunkerweb_bw-db     # the managed MariaDB (default)
sudo systemctl start project-bunkerweb
```

With `bunkerweb_database: sqlite`, remove `lib/db.sqlite3` from the `bunkerweb_bw-storage` volume instead; with `external`, empty its database. On rootless Docker, `docker` replaces `podman`.

### Upgrading BunkerWeb

Versions are pinned, image by image, with their digests: [vars/main.yml](vars/main.yml) and `ci/image-digests.lock`. To upgrade:

1. Change the tags in `vars/main.yml`.
2. Run `ci/check-image-digests.sh update <image:tag>` for each image.
3. Review the result, and commit both files together.
4. Run the playbook.

On Compose hosts the update timer then also restarts the WAF with rollback.

### Backup

The WAF's data volumes hold certificates and (with SQLite) its settings: `bunkerweb_bw-storage` (and `bunkerweb_bw-db` with the managed MariaDB) under `/var/lib/project-accounts/ct-bunkerweb` on Compose hosts.

## Where it lives in the code

Every setting and implementation detail is explained where it is set.

- **Settings you change:** [turning the WAF on, and Kubernetes sites](../common/defaults/main/waf.yml#L6 "§doc bw.feature"); [WAF tuning](../common/defaults/main/waf.yml#L24 "§doc bw.settings"), [the WAF's interfaces](../common/defaults/main/waf.yml#L150 "§doc bw.interfaces"), [the DNS challenge](../common/defaults/main/waf.yml#L171 "§doc bw.dns-challenge"), [the VPNs' addresses](defaults/main.yml#L38 "§doc bw.vpn-networks"), [the sign-on proxy](../common/defaults/main/waf.yml#L185 "§doc bw.sign-in"), [data sent out](../common/defaults/main/waf.yml#L103 "§doc bw.data-out"), [the database](../common/defaults/main/waf.yml#L193 "§doc bw.database-settings"), [the admin UI](defaults/main.yml#L10 "§doc bw.ui-settings") and [Kubernetes options](defaults/main.yml#L64 "§doc bw.k8s-settings"); [the secrets](../../vault/secrets.yml.example#L253 "§doc bw.vault") (`secrets.yml`); sites in each project's `waf:` section (above).
- **What becomes a BunkerWeb setting:** [the global settings, from `bunkerweb_settings`](vars/main.yml#L92 "§doc bw.global-settings"), [checked](tasks/validate.yml#L100 "§doc bw.settings-checks") for what the playbook sets itself.
- **The Compose project** (Compose hosts), `templates/waf-compose.yml.j2`: [the WAF](templates/waf-compose.yml.j2#L44 "§doc bw.compose-waf") · [the scheduler](templates/waf-compose.yml.j2#L84 "§doc bw.compose-scheduler") · [sites](templates/waf-compose.yml.j2#L106 "§doc bw.compose-sites") · [the sign-in](templates/waf-compose.yml.j2#L137 "§doc bw.compose-sign-in") · [global settings](templates/waf-compose.yml.j2#L200 "§doc bw.compose-settings") · [Cloudflare real addresses](templates/waf-compose.yml.j2#L208 "§doc bw.compose-cloudflare") · [MariaDB](templates/waf-compose.yml.j2#L247 "§doc bw.compose-mariadb") · [the UI](templates/waf-compose.yml.j2#L274 "§doc bw.compose-ui")
- **The tasks:** [site checks](tasks/sites.yml#L59 "§doc bw.site-checks") · [VPN-only site checks](tasks/sites.yml#L144 "§doc bw.vpn-site-checks") · [the WAF's interfaces](tasks/sites.yml#L232 "§doc bw.waf-interfaces") · [sign-in checks](tasks/sites.yml#L248 "§doc bw.sign-in-checks") · [database, UI and secret checks](tasks/validate.yml#L7 "§doc bw.validate") · [secrets per container](tasks/settings.yml#L89 "§doc bw.secrets") · [Compose hosts: the WAF project](../projects/tasks/waf.yml#L17 "§doc bw.project")
- **Kubernetes:** [chart values](templates/k8s-values.yaml.j2#L27 "§doc bw.k8s-values") · [hostPorts](templates/k8s-kustomization.yaml.j2#L11 "§doc bw.k8s-hostports") · [ClusterRole](templates/k8s-kustomization.yaml.j2#L39 "§doc bw.k8s-clusterrole") · [API tokens](templates/k8s-kustomization.yaml.j2#L57 "§doc bw.k8s-tokens") · [unprivileged Redis and MariaDB](templates/k8s-kustomization.yaml.j2#L71 "§doc bw.k8s-unprivileged") · [NetworkPolicies](templates/k8s-network-policies.yaml.j2#L23 "§doc bw.k8s-netpol") · [Pod Security](templates/k8s-namespace.yaml.j2#L15 "§doc bw.k8s-podsecurity") · [which cluster](tasks/k8s_install.yml#L137 "§doc bw.k8s-kubeconfig") · [secrets](tasks/k8s_install.yml#L256 "§doc bw.k8s-secrets") · [install and upgrade](tasks/k8s_install.yml#L373 "§doc bw.k8s-upgrade")
- **Versions:** [images, pinned by digest](vars/main.yml#L24 "§doc bw.images") · [the Helm chart, pinned by SHA-256](vars/main.yml#L73 "§doc bw.chart")


## Trade-offs

- **A website without a `waf:` section** is served without the protections above, its application's flaws one request away. Give every website one.
- **The WAF needs memory**: ~300 MB with SQLite, about 1.1 GB with the managed MariaDB and the admin UI, and on rootless Docker one more daemon (~140 MB) ([REQUIREMENTS.md](../../REQUIREMENTS.md#options-that-significantly-increase-requirements)).
- **Kubernetes hostPorts bypass UFW.** A node running a BunkerWeb pod has 80/443 open whatever UFW says; choose those nodes with `bunkerweb_k8s_node_selector`.
- **The bot challenge breaks non-browser clients.** APIs, webhooks and monitoring probes cannot run JavaScript: turn `USE_ANTIBOT` off for those sites in `waf.settings`.
- **Country blocking is coarse.** CDN edges and corporate VPNs can appear to come from a blocked country.
- **A site for VPN users only trusts the whole VPN.** Any device in the tailnet (or any WireGuard or strongSwan peer) may load it; who joins the VPN, and its access policy, decide who that is. Give the site a login of its own as well.
- **The DNS challenge's token can issue certificates** for any name in its zone. Limit it to that zone's records, and keep it in the vault.
- **A false positive is a rule exclusion, not an off switch.** Turning off the Core Rule Set removes protection from every site; exclude the one rule that misfires instead.

## Going further

- [BunkerWeb documentation 🡽](https://docs.bunkerweb.io/): every setting the `settings` maps accept.
- [OWASP Core Rule Set 🡽](https://coreruleset.org/): what the signatures look for, and how to write an exclusion.
- [OWASP Top 10 🡽](https://owasp.org/www-project-top-ten/): the classes of attack the rules target.
- [docs/design/bunkerweb-plan.md](../../docs/design/bunkerweb-plan.md): the design decisions, and what the tests found.
