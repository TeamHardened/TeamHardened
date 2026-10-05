#!/usr/bin/env bash
# =============================================================================
# check-image-digests.sh — warn when a pinned container image tag is republished
#
# WHY THIS EXISTS:
#   Every CI image in this repository is pinned to an exact version tag
#   (python:3.14.8-slim, aquasec/trivy:0.75.0, ...). An exact tag is far safer
#   than `latest`, but a tag is still only a NAME: whoever controls the image
#   repository can push different content under the same name at any time. In
#   March 2026 attackers who stole Aqua Security's publishing credentials did
#   exactly that to Trivy (CVE-2026-33634): users who "pinned" a tag silently
#   pulled credential-stealing code.
#
#   The content itself is identified by its sha256 digest, which can't be
#   faked: different bytes give a different digest. This script records the
#   digest each tag pointed to when a maintainer approved it (in
#   ci/image-digests.lock) and fails loudly when the registry now serves a
#   different digest under the same tag. The tags stay human-readable in the
#   CI files; the lockfile is the tamper alarm.
#
# MODES:
#   check  (default)  Compare every image:tag used in the CI files against the
#                     lockfile. Exit codes:
#                       0  all digests match
#                       1  a tag's digest CHANGED (possible republished tag)
#                       2  lockfile out of sync (image missing from the
#                          lockfile, or a lockfile entry no longer used)
#                       3  a digest could not be resolved (network/registry
#                          problem — NOT evidence of tampering)
#                     When several problems occur, the most serious code wins
#                     (1, then 2, then 3).
#   update [image:tag ...]
#                     Rewrite the lockfile with the digests the registries
#                     serve right now. With arguments, only those entries are
#                     refreshed (others keep their recorded digest). Run this
#                     only for a deliberate, reviewed change — typically when
#                     you bump a tag — and commit the lockfile in the same
#                     commit as the tag bump, explaining why in the message.
#                     Running it to "make the warning go away" defeats the
#                     whole check.
#   list              Print the image:tag references found in the CI files.
#
# REQUIREMENTS: bash 4+, curl, sha256sum, grep, sed, sort. Docker is NOT
#   required; digests are read from the registry's v2 HTTP API. If the API
#   approach fails and `docker buildx` is available, it is used as a fallback.
#
# SCOPE: CI pipeline images only (GitHub, Bitbucket, GitLab, Forgejo, Gitea
#   configs). Molecule test images and docs/ compose examples are out of
#   scope; see ci/README.md for why.
# =============================================================================
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
LOCKFILE="${ROOT}/ci/image-digests.lock"

# CI configuration files scanned for image references (paths relative to ROOT).
CI_GLOBS=(
  ".github/workflows/*.yml"
  ".github/workflows/*.yaml"
  "bitbucket-pipelines.yml"
  ".gitlab-ci.yml"
  ".forgejo/workflows/*.yml"
  ".gitea/workflows/*.yml"
)

# An image reference: optional registry host, path components, and a tag.
# Digest-pinned references (image@sha256:...) are already immutable and are
# deliberately not matched.
REF_RE='[a-z0-9]+([._-][a-z0-9]+)*(/[a-z0-9]+([._-][a-z0-9]+)*)*:[A-Za-z0-9_][A-Za-z0-9._-]{0,127}'
Q="[\"']?"

# Manifest media types we accept. Listing the multi-arch index/list types first
# makes the registry return the digest of the multi-arch index (the thing a
# tag points to), not one platform's manifest.
ACCEPT_HEADERS=(
  -H "Accept: application/vnd.oci.image.index.v1+json"
  -H "Accept: application/vnd.docker.distribution.manifest.list.v2+json"
  -H "Accept: application/vnd.oci.image.manifest.v1+json"
  -H "Accept: application/vnd.docker.distribution.manifest.v2+json"
)
CURL_OPTS=(--silent --show-error --location --retry 3 --retry-delay 2 --connect-timeout 10 --max-time 30)

TMPDIR_WORK="$(mktemp -d)"
trap 'rm -rf "${TMPDIR_WORK}"' EXIT

die() { echo "ERROR: $*" >&2; exit 64; }

# -----------------------------------------------------------------------------
# extract_images — print every unique image:tag referenced by the CI files.
#
# Matches three shapes (comment lines are skipped automatically because none of
# the patterns allow a leading '#'):
#   image: python:3.14.8-slim         (also `name:` under a GitLab image: map)
#   - "bunkerity/bunkerweb:1.6.15"    (matrix image lists)
#   trivy image ... bunkerity/...:tag (Bitbucket scans images by command line)
# -----------------------------------------------------------------------------
extract_images() {
  local files=() g f
  shopt -s nullglob
  for g in "${CI_GLOBS[@]}"; do
    # shellcheck disable=SC2206  # intentional glob expansion
    files+=( ${ROOT}/${g} )
  done
  shopt -u nullglob
  [[ ${#files[@]} -gt 0 ]] || die "no CI files found under ${ROOT}"

  for f in "${files[@]}"; do
    sed -E 's/^[[:space:]]+//' "$f" | grep -E \
      -e "^(- )?(image|name):[[:space:]]*${Q}${REF_RE}${Q}([[:space:]]+#.*)?$" \
      -e "^-[[:space:]]+${Q}${REF_RE}${Q}([[:space:]]+#.*)?$" \
      -e "^(- )?trivy image .*[[:space:]]${Q}${REF_RE}${Q}$" \
      | sed -E 's/[[:space:]]+#.*$//; s/["'"'"']//g; s/.*[[:space:]]//' \
      || true
  done | grep -E "^${REF_RE}$" | LC_ALL=C sort -u
}

# -----------------------------------------------------------------------------
# split_ref — turn "image:tag" into registry host, repository path and tag.
# Docker Hub images without a registry host live on registry-1.docker.io, and
# official images with no namespace (python, ubuntu) live under "library/".
# -----------------------------------------------------------------------------
split_ref() {
  local ref="$1" name first
  REF_TAG="${ref##*:}"
  name="${ref%:*}"
  first="${name%%/*}"
  if [[ "$name" == */* && ( "$first" == *.* || "$first" == localhost ) ]]; then
    REF_HOST="$first"
    REF_REPO="${name#*/}"
  else
    REF_HOST="registry-1.docker.io"
    REF_REPO="$name"
    [[ "$REF_REPO" == */* ]] || REF_REPO="library/${REF_REPO}"
  fi
  [[ "$REF_HOST" == "docker.io" ]] && REF_HOST="registry-1.docker.io"
  return 0
}

# Read one header (case-insensitive) from a saved header dump; last one wins
# (after redirects the final response's headers come last).
header_value() {
  grep -i "^$2:" "$1" | tail -n1 | sed -E 's/^[^:]+:[[:space:]]*//; s/\r$//' || true
}

# -----------------------------------------------------------------------------
# registry_token — anonymous pull token for a repository.
# Docker Hub's token service is well known; for any other registry we follow
# the standard WWW-Authenticate: Bearer realm=...,service=...,scope=...
# challenge returned by an unauthenticated request.
# -----------------------------------------------------------------------------
registry_token() {
  local host="$1" repo="$2" url hdrs code challenge realm service scope body
  if [[ "$host" == "registry-1.docker.io" ]]; then
    url="https://auth.docker.io/token?service=registry.docker.io&scope=repository:${repo}:pull"
  else
    hdrs="${TMPDIR_WORK}/challenge"
    code="$(curl "${CURL_OPTS[@]}" --head -o /dev/null -D "$hdrs" -w '%{http_code}' \
      "${ACCEPT_HEADERS[@]}" "https://${host}/v2/${repo}/manifests/latest" 2>/dev/null)" || return 1
    [[ "$code" == "401" ]] || { echo ""; return 0; }   # registry needs no token
    challenge="$(header_value "$hdrs" "www-authenticate")"
    realm="$(sed -nE 's/.*realm="([^"]+)".*/\1/p' <<<"$challenge")"
    service="$(sed -nE 's/.*service="([^"]+)".*/\1/p' <<<"$challenge")"
    scope="repository:${repo}:pull"
    [[ -n "$realm" ]] || return 1
    url="${realm}?scope=${scope}"
    [[ -n "$service" ]] && url="${url}&service=${service}"
  fi
  body="$(curl "${CURL_OPTS[@]}" --fail "$url")" || return 1
  # Token responses use "token" (Docker Hub, GHCR) or "access_token" (OAuth2).
  sed -nE 's/.*"(access_token|token)"[[:space:]]*:[[:space:]]*"([^"]+)".*/\2/p' <<<"$body" | head -n1
}

# -----------------------------------------------------------------------------
# resolve_digest — print the sha256 digest the registry serves for image:tag
# right now, or return non-zero if it can't be determined.
# -----------------------------------------------------------------------------
resolve_digest() {
  local ref="$1" token auth=() url hdrs code digest body
  split_ref "$ref"
  url="https://${REF_HOST}/v2/${REF_REPO}/manifests/${REF_TAG}"
  hdrs="${TMPDIR_WORK}/headers"

  if token="$(registry_token "$REF_HOST" "$REF_REPO")"; then
    [[ -n "$token" ]] && auth=(-H "Authorization: Bearer ${token}")
    # HEAD request: returns the Docker-Content-Digest header without
    # downloading the manifest (and doesn't count against Docker Hub's pull
    # rate limit).
    code="$(curl "${CURL_OPTS[@]}" --head -o /dev/null -D "$hdrs" -w '%{http_code}' \
      "${auth[@]}" "${ACCEPT_HEADERS[@]}" "$url")" || code="000"
    if [[ "$code" == "200" ]]; then
      digest="$(header_value "$hdrs" "docker-content-digest")"
      if [[ "$digest" =~ ^sha256:[0-9a-f]{64}$ ]]; then
        echo "$digest"; return 0
      fi
      # Some registries omit the header on HEAD: fetch the manifest and hash
      # the exact bytes, which is how the digest is defined.
      body="${TMPDIR_WORK}/manifest"
      if curl "${CURL_OPTS[@]}" --fail -o "$body" "${auth[@]}" "${ACCEPT_HEADERS[@]}" "$url" 2>/dev/null; then
        echo "sha256:$(sha256sum "$body" | cut -d' ' -f1)"; return 0
      fi
    elif [[ "$code" == "404" ]]; then
      echo "  (registry says ${ref} does not exist: HTTP 404)" >&2
    fi
  fi

  # Fallback: docker buildx, if present (handles credential helpers and
  # registries with unusual auth that the plain HTTP path above can't).
  # Bounded by `timeout` so an unresponsive Docker daemon can't hang CI.
  if command -v docker >/dev/null 2>&1 && command -v timeout >/dev/null 2>&1 \
      && timeout 10 docker buildx version >/dev/null 2>&1; then
    echo "  (registry API lookup failed for ${ref}; trying docker buildx imagetools)" >&2
    digest="$(timeout 60 docker buildx imagetools inspect --format '{{json .Manifest.Digest}}' "$ref" 2>/dev/null | tr -d '"')" || true
    if [[ "$digest" =~ ^sha256:[0-9a-f]{64}$ ]]; then
      echo "$digest"; return 0
    fi
  fi
  return 1
}

# Load the lockfile into the associative array LOCK (image:tag -> digest).
declare -A LOCK=()
load_lock() {
  [[ -f "$LOCKFILE" ]] || return 0
  local ref digest
  while read -r ref digest _; do
    [[ -z "$ref" || "$ref" == \#* ]] && continue
    [[ "$digest" =~ ^sha256:[0-9a-f]{64}$ ]] \
      || die "malformed lockfile line for ${ref}: '${digest}' is not a sha256 digest"
    LOCK["$ref"]="$digest"
  done <"$LOCKFILE"
}

write_lock() {
  local -n entries="$1"
  local tmp="${LOCKFILE}.tmp" ref
  {
    cat <<'EOF'
# =============================================================================
# image-digests.lock — approved sha256 digest for every CI image tag
#
# GENERATED by `ci/check-image-digests.sh update`; do not edit by hand.
#
# Each line is "<image:tag> <digest>": the multi-arch index (manifest list)
# digest the tag pointed to when a maintainer last reviewed it. The CI files
# keep readable tags; ci/check-image-digests.sh compares the digest each tag
# resolves to TODAY against this file and fails loudly if a tag was
# republished with different content (the technique used against Trivy
# images in March 2026, CVE-2026-33634).
#
# A change to this file is a security decision: review it like code, and say
# in the commit message why the new digest is trustworthy (tag bump, or a
# verified routine rebuild). See ci/README.md for the procedure.
# =============================================================================
EOF
    for ref in "${!entries[@]}"; do
      printf '%s %s\n' "$ref" "${entries[$ref]}"
    done | LC_ALL=C sort
  } >"$tmp"
  mv "$tmp" "$LOCKFILE"
}

warn_changed() {
  local ref="$1" old="$2" new="$3"
  cat <<EOF

⚠️  ⚠️  ⚠️   IMAGE TAG REPUBLISHED: ${ref}   ⚠️  ⚠️  ⚠️
    approved digest (ci/image-digests.lock): ${old}
    digest the registry serves now:          ${new}

  The tag name is unchanged but its CONTENT is different. CI jobs that pull
  this tag are now running an image no maintainer has reviewed. This is
  exactly how the March 2026 Trivy compromise worked (CVE-2026-33634):
  attackers re-pushed existing tags with credential-stealing images.

  It may also be harmless: Docker Official Images (python, ubuntu, ...) are
  routinely rebuilt under the same tag to pick up base-OS security fixes.
  Don't guess, investigate before accepting:
    1. Inspect the new image: docker buildx imagetools inspect ${ref}
       (creation date, platforms, provenance/SBOM attestations if published).
    2. Check the vendor's release notes, GitHub releases and security
       advisories for an announced rebuild or an incident. For official
       images, look for a matching commit in
       https://github.com/docker-library/official-images (library/<name>).
    3. Only if the change is explained and legitimate, accept it with
       ci/check-image-digests.sh update ${ref}
       and commit ci/image-digests.lock with a message explaining why.
  If it is NOT explained: stop using the tag, pin the last good digest
  instead (${ref%:*}@${old}),
  rotate any secrets the affected jobs could read, and tell the vendor.
EOF
}

cmd_list() { extract_images; }

cmd_check() {
  load_lock
  local images=() ref digest rc_changed=0 rc_sync=0 rc_unresolved=0
  mapfile -t images < <(extract_images)
  declare -A used=()

  echo "Checking ${#images[@]} CI image tag(s) against ci/image-digests.lock"
  for ref in "${images[@]}"; do
    used["$ref"]=1
    if [[ -z "${LOCK[$ref]:-}" ]]; then
      echo "MISSING     ${ref} — used in CI but has no lockfile entry"
      rc_sync=1
      continue
    fi
    if ! digest="$(resolve_digest "$ref")"; then
      echo "UNRESOLVED  ${ref} — could not read its digest from the registry"
      rc_unresolved=1
      continue
    fi
    if [[ "$digest" == "${LOCK[$ref]}" ]]; then
      echo "OK          ${ref} ${digest}"
    else
      echo "CHANGED     ${ref}"
      warn_changed "$ref" "${LOCK[$ref]}" "$digest"
      rc_changed=1
    fi
  done
  for ref in "${!LOCK[@]}"; do
    if [[ -z "${used[$ref]:-}" ]]; then
      echo "STALE       ${ref} — in the lockfile but no CI file uses it"
      rc_sync=1
    fi
  done

  if (( rc_sync )); then
    cat <<'EOF'

⚠️  ci/image-digests.lock is out of sync with the CI files.
  An image tag was added/bumped without recording its digest, or an image is
  no longer used. If the tag change is intentional, record it in the same
  commit:  ci/check-image-digests.sh update
  then review `git diff ci/image-digests.lock` — every changed line should be
  a tag you meant to change.
EOF
  fi
  if (( rc_unresolved )); then
    cat <<'EOF'

⚠️  Some digests could not be resolved (network error, registry outage, rate
  limit, or a tag that no longer exists). This is NOT evidence of tampering,
  but it means those images were not verified. Re-run later; if a tag was
  deleted upstream, pick a new exact tag and run `update`.
EOF
  fi

  if (( rc_changed )); then return 1; fi
  if (( rc_sync )); then return 2; fi
  if (( rc_unresolved )); then return 3; fi
  echo "All CI image tags still point to their approved digests."
}

cmd_update() {
  load_lock
  local images=() ref digest failed=0
  mapfile -t images < <(extract_images)
  declare -A selected=() new=()
  for ref in "$@"; do selected["$ref"]=1; done

  for ref in "${images[@]}"; do
    # With explicit arguments, keep the recorded digest for every other image.
    if (( $# > 0 )) && [[ -z "${selected[$ref]:-}" && -n "${LOCK[$ref]:-}" ]]; then
      new["$ref"]="${LOCK[$ref]}"
      continue
    fi
    if ! digest="$(resolve_digest "$ref")"; then
      echo "UNRESOLVED  ${ref} — could not read its digest; lockfile NOT written" >&2
      failed=1
      continue
    fi
    new["$ref"]="$digest"
    if [[ -z "${LOCK[$ref]:-}" ]]; then
      echo "ADDED       ${ref} ${digest}"
    elif [[ "${LOCK[$ref]}" != "$digest" ]]; then
      echo "⚠️ ACCEPTED  ${ref} ${LOCK[$ref]} -> ${digest} (same tag, NEW content — be sure you investigated this)"
    else
      echo "UNCHANGED   ${ref} ${digest}"
    fi
  done
  for ref in "$@"; do
    [[ -n "${new[$ref]:-}" ]] || die "${ref} is not used by any CI file (see: $0 list)"
  done
  for ref in "${!LOCK[@]}"; do
    [[ -n "${new[$ref]:-}" ]] || echo "REMOVED     ${ref} (no longer used in CI)"
  done
  (( failed == 0 )) || die "some digests could not be resolved; refusing to write a partial lockfile"

  write_lock new
  echo "Wrote ${LOCKFILE#"${ROOT}"/} (${#new[@]} entries). Review with: git diff ci/image-digests.lock"
}

main() {
  local mode="${1:-check}"
  [[ $# -gt 0 ]] && shift
  command -v curl >/dev/null 2>&1 || die "curl is required"
  case "$mode" in
    check)  [[ $# -eq 0 ]] || die "check takes no arguments"; cmd_check ;;
    update) cmd_update "$@" ;;
    list)   cmd_list ;;
    -h|--help|help) sed -n '2,/^# =====/p' "${BASH_SOURCE[0]}" | sed -n '/^# MODES/,/^# REQUIREMENTS/p' ;;
    *) die "unknown mode '${mode}' (use: check | update [image:tag ...] | list)" ;;
  esac
}

main "$@"
