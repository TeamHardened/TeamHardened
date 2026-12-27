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
#   2. Check Docker (first: on a runner without it, that is the reason to
#      give), and that no container of this scenario exists yet: on a
#      runner that is also someone's workstation, those containers are
#      their own Molecule run, which this one would take over and destroy.
#   3. Install the pinned tools (ci/requirements.txt, requirements.yml) into
#      a virtualenv of this job's own, never into the runner's Python.
#   4. `molecule test -s <scenario>` from the repository root (Molecule 25+
#      finds scenarios relative to the current directory), with Molecule's
#      state in a directory of this job's own, so it cannot mix with
#      another run's state for the same scenario on the same machine.
#   5. When the test failed, print why from the containers, which the test
#      leaves running for this (ci/molecule-ci.py diagnose): Ansible's
#      output says a service failed, its journal says why.
#   6. Destroy the scenario's containers and delete the virtualenv and the
#      state, however the test ended (a watcher does it when the runner
#      kills the job outright). Docker sometimes fails to remove a container
#      at first, so this is tried three times; if it still fails, so does
#      the job, and its last lines say whether the tests had passed.
#
# The test containers' anonymous volumes go with them (keep_volumes: false
# in every molecule/*/molecule.yml), so a runner's disk does not fill up
# with a few GB per run. The images stay: a runner of your own pulls each
# one once, not once per job.
# =============================================================================
set -euo pipefail

scenario="${1:?usage: ci/molecule-run.sh <scenario>}"
cd "$(dirname "$0")/.."

# The samples are git submodules (samples/<name>): fetch them where the
# checkout did not (Bitbucket never does). Nothing to do where they are.
git submodule update --init --quiet
# Their whole history: the scenarios that deploy a sample rebuild its
# repository from the pinned commit and tag (molecule/first_site/
# sample-repos.yml), and git refuses to push from a shallow copy, which is
# what most CI checkouts make (GitHub's fetches one commit of each).
# shellcheck disable=SC2016  # expanded by git submodule foreach, not here
git submodule foreach --quiet \
  'if [ "$(git rev-parse --is-shallow-repository)" = true ]; then git fetch --quiet --unshallow --tags; fi'

if [ -n "${MOLECULE_SCENARIOS:-}" ]; then
  if ! python3 ci/molecule-ci.py select "$MOLECULE_SCENARIOS" \
      --base "${MOLECULE_BASE:-}" --contains "$scenario"; then
    echo "Skipped: '$scenario' is not among the scenarios selected (MOLECULE_SCENARIOS=$MOLECULE_SCENARIOS)."
    exit 0
  fi
fi

# Docker first: on a hosted runner without it, that is the reason to give.
python3 ci/molecule-ci.py preflight "$scenario"

# ansible-core needs Python 3.12 or later (ci/README.md, Prerequisites).
python3 - <<'PY'
import sys
if sys.version_info < (3, 12):
    sys.exit(f"Python {sys.version.split()[0]} is too old: the tools need 3.12 or later.")
PY

# This job's claim on the scenario here ("<process> <work directory>"),
# for ci/molecule-ci.py: a later job's preflight refuses to start while
# this process lives, and removes what it left once it is gone.
owner_dir="${XDG_CACHE_HOME:-$HOME/.cache}/molecule-ci"
mkdir -p "$owner_dir"
owner="$owner_dir/$scenario.owner"

# Not under RUNNER_TEMP: a runner deletes that with the job, and the
# watcher below needs it after the job is gone.
work="$(mktemp -d "${TMPDIR:-/tmp}/molecule-ci.XXXXXX")"
molecule_pid=""
containers=""
# shellcheck disable=SC2317,SC2329  # called by the traps below (newer shellcheck: SC2329)
cleanup() {
  local rc=$?
  trap - EXIT TERM INT HUP
  if [ -n "$molecule_pid" ]; then
    # Interrupted (a cancelled job, when the runner sends a signal first):
    # stop Molecule, then remove what it started, while its state still
    # says what that is.
    kill -TERM "$molecule_pid" 2>/dev/null || true
    wait "$molecule_pid" 2>/dev/null || true
    echo "Interrupted: destroying the scenario's containers."
  fi
  if [ -n "$containers" ]; then
    # The test leaves them (--destroy never, below): removed here, after a
    # failure's diagnosis, a pass or an interruption alike. Tried again
    # after a pause, because a container that Docker could not remove at
    # once often goes the next time; each try's error stays in the log. A
    # destroy that keeps failing fails the job, since the next job's
    # preflight would refuse the containers left behind.
    local try destroyed=""
    for try in 1 2 3; do
      if molecule destroy -s "$scenario"; then
        destroyed=1
        break
      fi
      echo "Removing the '$scenario' containers failed (try $try of 3)."
      if [ "$try" -lt 3 ]; then sleep 15; fi
    done
    if [ -z "$destroyed" ]; then
      if [ "$rc" -eq 0 ]; then
        echo "The '$scenario' tests passed; only removing their containers failed."
        rc=1
      else
        echo "The '$scenario' run had already failed or been stopped (exit code $rc), before this."
      fi
    fi
  fi
  rm -f -- "$owner"
  rm -rf -- "${work:?}"
  exit "$rc"
}
trap cleanup EXIT
trap 'exit 143' TERM
trap 'exit 130' INT
trap 'exit 129' HUP
echo "$$ $work" > "$owner"

# A runner that kills a cancelled job outright (forgejo-runner sends
# SIGKILL) leaves the traps above no chance, and the ansible-playbook
# Molecule started runs on in a session of its own. This watcher, in a
# session of its own too, waits for this script to end; if the work
# directory is still there, it ends that job's processes and removes the
# scenario's containers and networks (ci/molecule-ci.py, watch).
python3 ci/molecule-ci.py watch "$$" "$work" "$scenario" \
  </dev/null >>"$owner_dir/$scenario.watch.log" 2>&1 &

python3 -m venv "$work/venv"
# shellcheck disable=SC1091
. "$work/venv/bin/activate"
pip install --quiet -r ci/requirements.txt
ansible-galaxy collection install -r requirements.yml

export MOLECULE_EPHEMERAL_DIRECTORY="$work/state"
export ANSIBLE_FORCE_COLOR=1
# test runs dependency, create, converge, idempotence, verify; with
# --destroy never it leaves the containers running, even after a failure,
# so that diagnose can read their journals; the cleanup above destroys
# them. In the background, so that a signal reaches the traps above at once
# rather than after the whole test.
containers=1
molecule test -s "$scenario" --destroy never &
molecule_pid=$!
rc=0
wait "$molecule_pid" || rc=$?
molecule_pid=""
if [ "$rc" -ne 0 ]; then
  python3 ci/molecule-ci.py diagnose "$scenario" || true
fi
exit "$rc"
