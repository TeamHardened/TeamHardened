# Security policy

## Reporting a vulnerability

If you find a weakness in what this playbook does to a server (a setting that leaves a host more exposed than its README says, a script that can be abused, a secret written where it should not be), please report it privately: open a private security advisory on the repository's host (on GitHub, *Security → Report a vulnerability*). Please don't open a public issue. Describe the setting or file, what an attacker gains, and how to reproduce it on a test host.

A vulnerability in software the playbook installs (OpenSSH, nginx, OpenSSL, Docker, ...) belongs to that project. Report it there. Tell us too if the playbook's defaults make it worse, or could work around it.

## Supported versions

Only the newest commit on the main branch is supported: fixes are not backported. Every supported distribution gets every fix; its tier only says how it is tested ([Supported distributions](docs/distributions.md#support-tiers)). A deployment stays current by pulling it and running the playbook. [CHANGELOG.md](CHANGELOG.md) marks each change an existing host needs to act on with ⚠️.

## Keeping a deployment patched

How fixes reach your servers, how fast to respond, and what to do while a fix is pending: [docs/security-updates.md](docs/security-updates.md).
