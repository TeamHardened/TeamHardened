# shellcheck shell=sh
# =============================================================================
# ci-venv.sh — the pinned Python tools in a virtualenv, for one CI job
#
# Sourced (`. ci/ci-venv.sh`) by the Actions steps that need Ansible,
# ansible-lint, yamllint or the checks' Python modules. It installs
# ci/requirements.txt into a virtualenv of the job's own and puts that first
# on PATH: for the rest of the step that sourced it, and through
# $GITHUB_PATH for the job's later steps (GitHub, Forgejo and Gitea all
# read that file).
#
# WHY A VIRTUALENV:
#   A runner's image may have Python without pip (Codefloe's Ubuntu 26.04
#   image has none), and Debian's and Ubuntu's own Python refuse
#   `pip install` outside a virtualenv ("externally managed", PEP 668). A
#   virtualenv works on every runner and keeps the pinned versions apart
#   from whatever the image ships. Debian and Ubuntu put venv in a package
#   of its own, python3-venv: it is installed when missing.
#
# The step that sources it stops at the first failing command (Actions run
# steps with `bash -e`), so this file sets no shell options of its own.
# =============================================================================

ci_venv="${RUNNER_TEMP:-/tmp}/ci-venv"
if [ ! -x "$ci_venv/bin/python3" ]; then
  if ! python3 -m venv "$ci_venv" >/dev/null 2>&1; then
    # A failed attempt leaves a virtualenv without pip behind.
    rm -rf "$ci_venv"
    ci_sudo=""
    [ "$(id -u)" -eq 0 ] || ci_sudo=sudo
    $ci_sudo apt-get update -qq
    $ci_sudo apt-get install -y -qq python3-venv
    python3 -m venv "$ci_venv"
  fi
fi
"$ci_venv/bin/pip" install --quiet -r ci/requirements.txt
PATH="$ci_venv/bin:$PATH"
export PATH
if [ -n "${GITHUB_PATH:-}" ]; then
  echo "$ci_venv/bin" >> "$GITHUB_PATH"
fi
