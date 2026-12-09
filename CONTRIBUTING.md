# Contributing

Thank you for helping. This project hardens servers that several teams share, and it is written to teach as it goes, so a contribution is as much about the explanation as the code.

## Where to start

- **Look after your distribution.** You don't need to follow all five. Adopt the one you run, review changes to its files, and answer its issues: [Adopting a distribution](docs/distributions.md#adopting-a-distribution). The most useful work is bringing a Tier 2 distribution's tests into CI.
- **Found a security weakness?** Report it privately, never in a public issue: [SECURITY.md](SECURITY.md).
- **Anything else:** open an issue first for a large change, so its design can be agreed before you write it.

## What a change needs

1. **It explains itself.** Every security measure says, in a comment beside it, why it exists and what attack it stops, for readers new to Linux. A role's README teaches the concepts and links to those comments ([the documentation plan](docs/design/education-plan.md)). Links that leave the repository end with 🡽.
2. **It works on every distribution.** Put what differs per family in `roles/<role>/vars/Debian.yml`, `RedHat.yml` or `Suse.yml` whenever a variable can carry it; branch in a task only for a step that exists on one family alone ([Which files belong to a distribution](docs/distributions.md#which-files-belong-to-a-distribution)).
3. **It is idempotent.** A second run changes nothing. Prefer Ansible modules to `shell`, and give a `shell` task a `changed_when`.
4. **It passes the checks**, and the Molecule tests of the roles it touches: [ci/README.md](ci/README.md#quick-reference) lists them, and how to run each on your machine.
5. **It is in the [CHANGELOG](CHANGELOG.md)** if it changes what a provisioned host does or what its settings mean, with ⚠️ and the steps when an existing host needs action.
