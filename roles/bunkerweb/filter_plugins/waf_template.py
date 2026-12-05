# §doc bw.template — A site's settings from a BunkerWeb template
"""A site's settings from the BunkerWeb template a superuser names.

    waf:
      server_names: [cloud.example.org]
      upstream_port: 20003
      template: bunkerweb-templates/templates/nextcloud

BunkerWeb's community templates (github.com/bunkerity/bunkerweb-templates)
are directories with a template.json, whose "settings" are a site's
BunkerWeb settings and whose "configs" name files under configs/<type>/
(ModSecurity rules, NGINX snippets). BunkerWeb's web UI imports them into
its database; this host configures BunkerWeb from the playbook alone, so the
role reads the template on the control node instead and gives its settings
and files to the site as settings of the site's own (a file becomes
CUSTOM_CONF_<TYPE>_<name>, as BunkerWeb names a custom configuration). The
site's waf.settings win over the template, setting by setting.

A template the inventory names is the superuser's choice, taken as written:
the path is in the deployment (relative to its inventory directory, e.g. a
git submodule pinned to a reviewed commit) or absolute. Two things are the
host's, never a template's:
  - routing: SERVER_NAME, USE_REVERSE_PROXY, REVERSE_PROXY_HOST and _URL and
    AUTO_LETS_ENCRYPT, which templates carry as placeholders, are left out.
    A second upstream (REVERSE_PROXY_HOST_1 ...) is refused unless
    waf.settings gives it, since the template's address cannot be this
    host's;
  - placeholders: a value or file that still holds example.com is refused.
    BunkerWeb would serve it as it is (a .well-known answer naming
    example.com), without a warning.

A template in a project's own repository is not read here: projectctl reads
it with every commit, held to the rules of the project's labels
(roles/projects/files/projectctl.py, "WAF settings from the project's own
BunkerWeb template").
"""

import json
import os
import re

MAX_BYTES = 256 * 1024
NAME = re.compile(r"[A-Z][A-Z0-9_]{0,99}")
# BunkerWeb's custom configuration types a site (not the whole server) has.
CONFIG = re.compile(r"(server-http|server-stream|modsec-crs|modsec|crs-plugins-before|crs-plugins-after)"
                    r"/([A-Za-z0-9_.-]{1,64})\.conf")
HOST_OWNED = re.compile(r"SERVER_NAME|USE_REVERSE_PROXY|REVERSE_PROXY_HOST|REVERSE_PROXY_URL|AUTO_LETS_ENCRYPT")
SECOND_UPSTREAM = re.compile(r"REVERSE_PROXY_(HOST|URL)_[0-9]+")
PLACEHOLDER = re.compile(r"\bexample\.(com|org|net)\b")


def _read(base, rel):
    """A file's text under base, refusing a path that leaves it (a symbolic
    link included)."""
    path = os.path.join(base, rel)
    real = os.path.realpath(path)
    if os.path.commonpath([real, os.path.realpath(base)]) != os.path.realpath(base):
        raise ValueError("%s leads outside the template directory" % rel)
    if not os.path.isfile(real):
        raise ValueError("%s is missing" % rel)
    if os.path.getsize(real) > MAX_BYTES:
        raise ValueError("%s is larger than %d KB" % (rel, MAX_BYTES // 1024))
    with open(real, encoding="utf-8") as f:
        return f.read()


def waf_template(waf, inventory_dir):
    """[settings, problem] for a site's waf: section: the template's
    settings and configurations under the site's own waf.settings."""
    own = dict((waf or {}).get("settings") or {})
    path = (waf or {}).get("template")
    if not path:
        return [own, ""]
    if not isinstance(path, str):
        return [own, "waf.template is the path of a template directory, got %r" % (path,)]
    base = path if os.path.isabs(path) else os.path.join(inventory_dir or ".", path)
    where = "waf.template %s: " % path
    try:
        tpl = json.loads(_read(base, "template.json"))
    except (OSError, ValueError) as exc:
        return [own, where + str(exc)]
    if not isinstance(tpl, dict):
        return [own, where + "template.json is not a JSON object"]
    out, problems = {}, []
    tset = tpl.get("settings") or {}
    if not isinstance(tset, dict):
        problems.append("its settings are not a JSON object")
        tset = {}
    for key, value in tset.items():
        if not isinstance(key, str) or not NAME.fullmatch(key):
            problems.append("%r is not a BunkerWeb setting name" % (key,))
        elif HOST_OWNED.fullmatch(key):
            continue
        elif SECOND_UPSTREAM.fullmatch(key) and key not in own:
            problems.append("%s routes part of the site to an address of the template's own; give it "
                            "(and its REVERSE_PROXY_URL) in waf.settings, with this host's address" % key)
        elif isinstance(value, (dict, list)) or "\n" in str(value) or "\r" in str(value):
            problems.append("%s is not one line of text" % key)
        elif PLACEHOLDER.search(str(value)) and key not in own:
            problems.append("%s still holds a placeholder (%s): give it in waf.settings" % (key, value))
        else:
            out[key] = str(value)
    configs = tpl.get("configs") or []
    for rel in configs if isinstance(configs, list) else [configs]:
        m = CONFIG.fullmatch(rel) if isinstance(rel, str) else None
        if not m:
            problems.append("config %r is not <type>/<name>.conf with a type a site has" % (rel,))
            continue
        try:
            text = _read(base, "configs/" + rel)
        except (OSError, ValueError) as exc:
            problems.append(str(exc))
            continue
        key = "CUSTOM_CONF_%s_%s" % (m.group(1).upper().replace("-", "_"),
                                     re.sub(r"[^A-Za-z0-9_-]", "_", m.group(2))[:40])
        live = "\n".join(ln for ln in text.splitlines() if not ln.lstrip().startswith("#"))
        if PLACEHOLDER.search(live) and key not in own:
            problems.append("configs/%s still holds a placeholder (example.com): copy the template and "
                            "set this site's name there" % rel)
        else:
            out[key] = text.strip("\n")
    out.update(own)
    return [out, (where + "; ".join(problems)) if problems else ""]


class FilterModule:
    def filters(self):
        return {"waf_template": waf_template}
