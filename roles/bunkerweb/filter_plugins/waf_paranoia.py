# §doc bw.paranoia — The paranoia level, read from BunkerWeb's own directive
"""The OWASP Core Rule Set's paranoia level, read from a BunkerWeb setting.

BunkerWeb has no paranoia setting: like the Core Rule Set's own setup file,
it takes a directive, as a custom configuration loaded before the rules:

    CUSTOM_CONF_MODSEC_CRS_PARANOIA: 'SecAction "id:900000,phase:1,pass,nolog,setvar:tx.blocking_paranoia_level=2"'

A superuser writes exactly that, in bunkerweb_settings for every site or a
site's waf.settings for one. The role reads the level from it as the site's
minimum, takes the entry out of the settings and writes it back per site
under one name with an ID of its own (the templates), so a project's labels
can raise it (the same name, a higher level) but never lower it (projectctl
refuses that). Any other text in a setting that mentions the paranoia level
is refused: the minimum must be certain.
"""

import re

PARANOIA = re.compile(r'SecAction "id:[0-9]+,phase:1,(?:pass,nolog|nolog,pass)(?:,t:none)?,'
                      r'setvar:tx\.blocking_paranoia_level=([1-4])"')


def waf_paranoia(settings):
    """[level or None, [the keys that set it], problem or ""] for a settings map."""
    entries = {k: " ".join(str(v).split()) for k, v in (settings or {}).items()
               if str(k).startswith("CUSTOM_CONF_MODSEC_CRS_") and "paranoia_level" in str(v)}
    if not entries:
        return [None, [], ""]
    if len(entries) > 1:
        return [None, sorted(entries), "more than one setting sets the paranoia level: %s"
                % ", ".join(sorted(entries))]
    key, value = next(iter(entries.items()))
    m = PARANOIA.fullmatch(value)
    if not m:
        return [None, [key], '%s: the paranoia level is set with exactly SecAction "id:900000,phase:1,'
                'pass,nolog,setvar:tx.blocking_paranoia_level=N" (N 1 to 4), nothing else' % key]
    return [int(m.group(1)), [key], ""]


class FilterModule:
    def filters(self):
        return {"waf_paranoia": waf_paranoia}
