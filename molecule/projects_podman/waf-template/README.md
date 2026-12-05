# A BunkerWeb template for the tests

A superuser's template (`waf.template`), in the format of BunkerWeb's
community templates, that the `projects_podman` scenario gives two sites,
webtest and plain: its settings, a ModSecurity rule with a fixed ID that both
sites then hold, and an NGINX snippet. `verify.yml` checks all three.
