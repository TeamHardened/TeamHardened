# Role: common

## In one sentence

Every setting the playbook has needs a safe default and an explanation, kept where the code that reads it can always find it. This role holds the defaults of the settings that several roles share, and runs nothing.

**Builds on:** nothing. Every other role depends on it (its `meta/main.yml`).

## Concepts

### Defaults and a deployment's own settings

Ansible decides which value a variable has by where it was set. A role's **defaults** rank lowest. Anything a deployment sets in its inventory (`inventories/<name>/hosts.yml`, `group_vars/`, `host_vars/`) ranks above them, so a deployment changes a default by setting the same name, and only what it changes.

A setting read by one role keeps its default in that role's own `defaults/main.yml`, beside the code that uses it. A setting read by several roles, or by the playbook's own checks before any role runs, keeps its default here, in `defaults/main/`. Examples are the host's name, the administrators, the alert email and `container_mode`. A role's defaults exist only while that role is in the play; this role is in every play, because every role depends on it. So a test, a `--tags` run or another playbook that runs one role still has every shared setting.

The design, and why the repository itself has no `group_vars/`, is in [docs/design/settings-plan.md](../../docs/design/settings-plan.md).

## How this project hardens it

### Security threats addressed

| Threat | Mitigation in the code |
|---|---|
| A setting left unset becoming empty, or a role guessing its value | every setting has one default, here or in its role, read the same way by every role |
| A playbook update silently overwriting a deployment's choices | defaults live in the roles; a deployment's choices live in its own directory, which an update never touches |

## On your runtime

Nothing here depends on the runtime: the defaults are the same on every host. `container_mode` and `container_runtime`, set here, are what the other roles branch on.

## Check it yourself

What your deployment sets for a host (the values that win over the defaults), and where a setting's default is:

```bash
ansible-inventory -i inventories/production --host server1
grep -rn "^container_mode:" roles/*/defaults/
```

The first lists only the deployment's own values: a setting it doesn't mention has its default.

## Running it

It has no tasks: nothing to run. Set any of its settings in your deployment's `group_vars/all/settings.yml` (or for one host, in `hosts.yml`).

## Where it lives in the code

- **The shared defaults:** [defaults/main/](defaults/main/), every setting with the reason for its default. Each setting's own README section is linked from beside it ("Learn:").
- **Why every role depends on it:** [meta/main.yml](meta/main.yml).

## Trade-offs

- **Defaults in two kinds of place.** A setting's default is in its role's `defaults/main.yml`, or here when several roles share it. Searching for the setting's name across the repository finds either.
