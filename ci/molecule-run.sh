#!/usr/bin/env bash
# =============================================================================
# ci/molecule-run.sh <scenario> — one Molecule scenario, as every CI system
# runs it (ci/README.md, "Where Molecule runs").
#
# Same steps on a forge's hosted runner and on your own runner:
#   1. With MOLECULE_SCENARIOS set ("all", "changed" or names), skip the
#      scenario when that selection leaves it out (ci/molecule-ci.py). The
#      Actions workflows choose before they start a job and leave it unset;
#      GitLab and Bitbucket start one job per scenario and skip here.
#   2. Check Docker, and that no container of this scenario exists yet:
#      on a runner that is also someone's workstation, those containers are
#      their own Molecule run, which this one would take over and destroy.
#   3. Install the pinned tools (ci/requirements.txt, requirements.yml) into
#      a virtualenv of this job's own, never into the runner's Python.
#   4. `molecule test -s <scenario>` from the repository root (Molecule 25+
#      finds scenarios relative to the current directory), with Molecule's
#      state in a directory of this job's own, so it cannot mix with
#      another run's state for the same scenario on the same machine.
#   5. Delete the virtualenv and the state, however the test ended.
#
# The test containers' anonymous volumes go with them (keep_volumes: false
# in every molecule/*/molecule.yml), so a runner's disk does not fill up
# with a few GB per run. The images stay: a runner of your own pulls each
# one once, not once per job.
# =============================================================================
set -euo pipefail

scenario="${1:?usage: ci/molecule-run.sh <scenario>}"
cd "$(dirname "$0")/.."

if [ -n "${MOLECULE_SCENARIOS:-}" ]; then
  if ! python3 ci/molecule-ci.py select "$MOLECULE_SCENARIOS" \
      --base "${MOLECULE_BASE:-}" --contains "$scenario"; then
    echo "Skipped: '$scenario' is not among the scenarios selected (MOLECULE_SCENARIOS=$MOLECULE_SCENARIOS)."
    exit 0
  fi
fi

# ansible-core needs Python 3.12 or later (ci/README.md, Prerequisites).
python3 - <<'PY'
import sys
if sys.version_info < (3, 12):
    sys.exit(f"Python {sys.version.split()[0]} is too old: the tools need 3.12 or later.")
PY

python3 ci/molecule-ci.py preflight "$scenario"

work="$(mktemp -d "${RUNNER_TEMP:-${TMPDIR:-/tmp}}/molecule-ci.XXXXXX")"
cleanup() { rm -rf -- "${work:?}"; }
trap cleanup EXIT

python3 -m venv "$work/venv"
# shellcheck disable=SC1091
. "$work/venv/bin/activate"
pip install --quiet -r ci/requirements.txt
ansible-galaxy collection install -r requirements.yml

export MOLECULE_EPHEMERAL_DIRECTORY="$work/state"
export ANSIBLE_FORCE_COLOR=1
# test runs dependency, create, converge, idempotence, verify and destroy;
# destroy runs even when an earlier step fails.
molecule test -s "$scenario"
