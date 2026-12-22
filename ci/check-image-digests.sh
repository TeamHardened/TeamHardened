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
# SIGNED IMAGES (cosign):
#   Some publishers sign every image they release with Sigstore cosign: their
#   release pipeline gets a short-lived certificate that names WHO built the
#   image (for GitHub Actions: the repository, workflow file and git ref) and
#   signs the image digest with it. A lockfile entry can carry that expected
#   identity (see the lockfile header for the format). For such an image:
#     - the approved digest's signature is verified on every `check`, so a
#       lockfile entry that the publisher never signed fails;
#     - a CHANGED digest is accepted (reported, but not failed) only if its
#       signature verifies against the same identity, i.e. the publisher's own
#       release pipeline rebuilt that tag. An attacker who can push to the
#       registry but can't run the publisher's release workflow can't produce
#       that signature, so a stolen registry password alone no longer works;
#     - `update` refuses to record a digest whose signature doesn't verify.
#   Unsigned images (most of them today) keep the plain digest comparison.
#
# MODES:
#   check  (default)  Compare every image:tag used in the CI files against the
#                     lockfile. Exit codes:
#                       0  all digests match (or a signed image's changed
#                          digest is a VERIFIED rebuild — reported, not failed)
#                       1  a tag's digest CHANGED without a valid signature
#                          (possible republished tag), or a signed image's
#                          approved digest no longer verifies
#                       2  lockfile out of sync (image missing from the
#                          lockfile, or a lockfile entry no longer used)
#                       3  a digest or signature could not be fetched
#                          (network/registry problem — NOT evidence of
#                          tampering)
#                     When several problems occur, the most serious code wins
#                     (1, then 2, then 3). 64 = usage/setup error (e.g.
#                     malformed lockfile, cosign not installed).
#   update [image:tag ...]
#                     Rewrite the lockfile with the digests the registries
#                     serve right now. With arguments, only those entries are
#                     refreshed (others keep their recorded digest). Run this
#                     only for a deliberate, reviewed change — typically when
#                     you bump a tag — and commit the lockfile in the same
#                     commit as the tag bump, explaining why in the message.
#                     Running it to "make the warning go away" defeats the
#                     whole check. Signing policies (the cosign-* fields) are
#                     kept as they are; `update` never invents or drops one.
#   list              Print the image:tag references found in the CI files.
#
# REQUIREMENTS: bash 4+, curl, sha256sum, grep, sed, awk, sort, timeout. Docker
#   is NOT required; digests are read from the registry's v2 HTTP API. If the API
#   approach fails and `docker buildx` is available, it is used as a fallback.
#   `cosign` (https://github.com/sigstore/cosign) is required only when the
#   lockfile has a signed image; install a pinned, checksum-verified release
#   as described in ci/README.md .
#
# SCOPE: CI pipeline images (GitHub, Bitbucket, GitLab, Forgejo, Gitea
#   configs), the images roles deploy with an exact tag, declared as
#   `image: "<image:tag>"` lines in roles/*/vars/main.yml, and the
#   monitoring samples the monitoring_server role runs
#   (samples/monitoring/*/docker-compose.yml). Those pin
#   `image: <image:tag>@sha256:<digest>` inline, which is what production
#   runs; `check` also fails when an inline digest differs from this
#   lockfile's, so the two are changed together. Molecule test images, the
#   other samples and docs/ compose examples are out of scope; see
#   ci/README.md for why.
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
  # Role-deployed images (see SCOPE above).
  "roles/*/vars/main.yml"
  "samples/monitoring/*/docker-compose.yml"
)

# An inline digest pin after a tag (samples' Compose files).
PIN_RE='@sha256:[0-9a-f]{64}'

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
# Matches four shapes (comment lines are skipped automatically because none of
# the patterns allow a leading '#'):
#   image: python:3.14.8-slim         (also `name:` under a GitLab image: map)
#   - "bunkerity/bunkerweb:1.6.20"    (matrix image lists)
#   trivy image ... bunkerity/...:tag (Bitbucket scans images by command line)
#   bunkerity/bunkerweb:1.6.20        (alone on its line: the Forgejo/Gitea
#                                      scan's IMAGES list, one per line)
# In a Compose file only the first two count: its lists hold other
# name:value pairs (security_opt's `- no-new-privileges:true`).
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
    if [[ "$f" == */docker-compose.yml ]]; then
      sed -E 's/^[[:space:]]+//' "$f" | grep -E \
        -e "^image:[[:space:]]*${Q}${REF_RE}${Q}([[:space:]]+#.*)?$" \
        -e "^image:[[:space:]]*${Q}${REF_RE}${PIN_RE}${Q}([[:space:]]+#.*)?$" \
        | sed -E 's/[[:space:]]+#.*$//; s/["'"'"']//g; s/.*[[:space:]]//; s/@sha256:[0-9a-f]+$//' \
        || true
      continue
    fi
    sed -E 's/^[[:space:]]+//' "$f" | grep -E \
      -e "^(- )?(image|name):[[:space:]]*${Q}${REF_RE}${Q}([[:space:]]+#.*)?$" \
      -e "^(- )?image:[[:space:]]*${Q}${REF_RE}${PIN_RE}${Q}([[:space:]]+#.*)?$" \
      -e "^-[[:space:]]+${Q}${REF_RE}${Q}([[:space:]]+#.*)?$" \
      -e "^(- )?trivy image .*[[:space:]]${Q}${REF_RE}${Q}$" \
      -e "^${Q}${REF_RE}${Q}$" \
      | sed -E 's/[[:space:]]+#.*$//; s/["'"'"']//g; s/.*[[:space:]]//; s/@sha256:[0-9a-f]+$//' \
      || true
  done | grep -E "^${REF_RE}$" | LC_ALL=C sort -u
}

# -----------------------------------------------------------------------------
# extract_inline_pins — print "image:tag sha256:<digest> file" for every
# `image: <image:tag>@sha256:<digest>` line in the scanned files.
# -----------------------------------------------------------------------------
extract_inline_pins() {
  local f
  shopt -s nullglob
  for g in "${CI_GLOBS[@]}"; do
    # shellcheck disable=SC2206  # intentional glob expansion
    for f in ${ROOT}/${g}; do
      sed -E 's/^[[:space:]]+//' "$f" \
        | grep -E "^(- )?image:[[:space:]]*${Q}${REF_RE}${PIN_RE}${Q}([[:space:]]+#.*)?$" \
        | sed -E 's/[[:space:]]+#.*$//; s/["'"'"']//g; s/.*[[:space:]]//; s/@(sha256:[0-9a-f]+)$/ \1/' \
        | sed "s|\$| ${f#"${ROOT}"/}|" || true
    done
  done
  shopt -u nullglob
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

# Load the lockfile into associative arrays keyed by image:tag:
#   LOCK      approved digest
#   SIG_ID    cosign certificate identity regexp ({tag} not yet substituted)
#   SIG_ISS   cosign OIDC issuer
#   SIG_SHA   optional git commit the signing workflow must have run on
# SIG_ID/SIG_ISS/SIG_SHA are empty for unsigned images.
declare -A LOCK=() SIG_ID=() SIG_ISS=() SIG_SHA=()
load_lock() {
  [[ -f "$LOCKFILE" ]] || return 0
  local ref digest field key value
  local -a extra
  while read -r ref digest extra_line; do
    [[ -z "$ref" || "$ref" == \#* ]] && continue
    [[ "$digest" =~ ^sha256:[0-9a-f]{64}$ ]] \
      || die "malformed lockfile line for ${ref}: '${digest}' is not a sha256 digest"
    LOCK["$ref"]="$digest"
    read -r -a extra <<<"${extra_line:-}"
    for field in "${extra[@]}"; do
      key="${field%%=*}"; value="${field#*=}"
      [[ "$field" == *=* && -n "$value" ]] \
        || die "malformed lockfile field for ${ref}: '${field}' (expected key=value)"
      case "$key" in
        cosign-identity-regexp) SIG_ID["$ref"]="$value" ;;
        cosign-oidc-issuer)     SIG_ISS["$ref"]="$value" ;;
        cosign-github-workflow-sha)
          [[ "$value" =~ ^[0-9a-f]{40}$ ]] \
            || die "malformed lockfile field for ${ref}: ${key} must be a 40-character commit SHA"
          SIG_SHA["$ref"]="$value" ;;
        *) die "unknown lockfile field for ${ref}: '${key}'" ;;
      esac
    done
    # A half-specified policy would silently verify less than intended.
    if [[ -n "${SIG_ID[$ref]:-}${SIG_ISS[$ref]:-}${SIG_SHA[$ref]:-}" ]] \
        && [[ -z "${SIG_ID[$ref]:-}" || -z "${SIG_ISS[$ref]:-}" ]]; then
      die "lockfile entry ${ref} needs both cosign-identity-regexp= and cosign-oidc-issuer="
    fi
  done <"$LOCKFILE"
}

# The signing policy of one entry, as it is written in the lockfile.
sig_fields() {
  local ref="$1" out=""
  [[ -n "${SIG_ID[$ref]:-}" ]] || return 0
  out=" cosign-identity-regexp=${SIG_ID[$ref]} cosign-oidc-issuer=${SIG_ISS[$ref]}"
  [[ -n "${SIG_SHA[$ref]:-}" ]] && out+=" cosign-github-workflow-sha=${SIG_SHA[$ref]}"
  printf '%s' "$out"
}

COSIGN_CHECKED=0
require_cosign() {
  (( COSIGN_CHECKED )) && return 0
  command -v cosign >/dev/null 2>&1 || die "cosign is required to verify the signed images in \
${LOCKFILE#"${ROOT}"/} but is not installed. Install a pinned, checksum-verified \
release as described in ci/README.md (section 9)."
  command -v timeout >/dev/null 2>&1 || die "timeout (coreutils) is required"
  COSIGN_CHECKED=1
}

# -----------------------------------------------------------------------------
# verify_signature — check that image@digest carries a valid cosign signature
# from the identity recorded for image:tag in the lockfile.
#
# What cosign checks: the signature covers exactly this digest; the signing
# certificate was issued by Sigstore's public CA (Fulcio) to the expected
# identity (workflow + git ref) via the expected OIDC issuer (GitHub Actions);
# and the signing event is recorded in the public transparency log (Rekor),
# so a signature can't be made quietly. The optional commit SHA additionally
# requires that the workflow ran on that exact commit: a release tag that was
# force-pushed to different source code (how the March 2026 Trivy attackers
# published their releases) fails here even though the workflow is genuine.
#
# Returns 0 = verified, 1 = verification FAILED (treat as tampering),
# 2 = could not check (network/registry/timeout; NOT evidence of tampering).
# cosign's output is saved in VERIFY_LOG for the caller to show.
# -----------------------------------------------------------------------------
VERIFY_LOG=""
verify_signature() {
  local ref="$1" digest="$2" tag re rc
  require_cosign
  tag="${ref##*:}"
  # {tag} in the lockfile stands for this entry's tag, with the regexp
  # metacharacter '.' escaped (tags may only contain [A-Za-z0-9._-]).
  re="${SIG_ID[$ref]//\{tag\}/${tag//./\\.}}"
  local args=(verify
    --certificate-identity-regexp "$re"
    --certificate-oidc-issuer "${SIG_ISS[$ref]}")
  [[ -n "${SIG_SHA[$ref]:-}" ]] && args+=(--certificate-github-workflow-sha "${SIG_SHA[$ref]}")
  VERIFY_LOG="${TMPDIR_WORK}/cosign.log"
  # Verify the digest, never the tag: the tag could move between our digest
  # lookup and cosign's, so we'd verify something other than what we compare.
  rc=0
  # DOCKER_CONFIG points at an empty, throwaway directory: the CI images are
  # public, so cosign needs no registry credentials. This keeps the check
  # independent of the local Docker client setup (e.g. a broken credential
  # helper such as Docker Desktop's under WSL) and ensures the operator's
  # registry credentials are never offered during verification.
  mkdir -p "${TMPDIR_WORK}/cosign-docker-config"
  DOCKER_CONFIG="${TMPDIR_WORK}/cosign-docker-config" \
    timeout 180 cosign "${args[@]}" "${ref%:*}@${digest}" >"$VERIFY_LOG" 2>&1 || rc=$?
  (( rc == 0 )) && return 0
  # Fail closed: only clearly transport-level or local-environment errors count
  # as "could not check"; anything else (no signature, wrong identity, bad
  # certificate, wrong commit) is a verification failure.
  if (( rc == 124 )) || grep -qiE 'dial tcp|i/o timeout|connection (refused|reset)|no such host|TLS handshake timeout|context deadline exceeded|TOOMANYREQUESTS|429 Too Many Requests|unexpected status code 5[0-9][0-9]|Service Unavailable|Bad Gateway|error getting credentials' "$VERIFY_LOG"; then
    return 2
  fi
  return 1
}

# Print the interesting lines of cosign's output, indented.
show_verify_log() {
  [[ -n "$VERIFY_LOG" && -f "$VERIFY_LOG" ]] || return 0
  # Drop the JSON payload and blank lines, and de-duplicate (cosign repeats
  # its error once per signature it tried).
  grep -vE '^\[\{"critical"|^[[:space:]]*$' "$VERIFY_LOG" \
    | sed -E 's/^(Error: |error during command execution: )+//' \
    | awk '!seen[$0]++' | sed 's/^/      cosign: /' | head -n 12
}

sig_policy_text() {
  local ref="$1" tag="${1##*:}"
  echo "identity ~ ${SIG_ID[$ref]//\{tag\}/${tag//./\\.}} (issuer ${SIG_ISS[$ref]}${SIG_SHA[$ref]:+, commit ${SIG_SHA[$ref]}})"
}

write_lock() {
  local -n entries="$1"
  local tmp="${LOCKFILE}.tmp" ref
  {
    cat <<'EOF'
# =============================================================================
# image-digests.lock — approved sha256 digest for every CI image tag
#
# Digests are WRITTEN by `ci/check-image-digests.sh update`; never edit a
# digest by hand. The cosign-* fields (signing policy) are the only part
# maintainers edit by hand, and `update` keeps them as they are.
#
# Each line is "<image:tag> <digest> [signing policy]":
#   <digest>  the multi-arch index (manifest list) digest the tag pointed to
#             when a maintainer last reviewed it. ci/check-image-digests.sh
#             compares the digest each tag resolves to TODAY against it and
#             fails loudly if a tag was republished with different content
#             (the technique used against Trivy images in March 2026,
#             CVE-2026-33634).
#   signing policy (optional, only for images the publisher signs with
#             cosign), space-separated key=value fields, no spaces inside:
#     cosign-identity-regexp=<RE2 regexp>  who must have signed: the signing
#             certificate's identity (for GitHub Actions, the workflow URL and
#             git ref). Anchor it with ^...$ ; {tag} is replaced by this
#             line's tag with '.' escaped, so the policy survives tag bumps.
#     cosign-oidc-issuer=<url>  who vouched for that identity
#             (https://token.actions.githubusercontent.com for GitHub Actions).
#     cosign-github-workflow-sha=<40 hex>  optional: the exact source commit
#             the release workflow must have built from. Change it (by hand,
#             from the publisher's release tag) whenever you bump the tag.
#   With a policy, the approved digest must verify on every check, and a
#   changed digest is accepted only if its signature verifies too (reported
#   as a VERIFIED rebuild, not a failure).
#
# A change to this file is a security decision: review it like code, and say
# in the commit message why the new digest is trustworthy (tag bump, or a
# verified routine rebuild). See ci/README.md for the procedure.
# =============================================================================
EOF
    for ref in "${!entries[@]}"; do
      printf '%s %s%s\n' "$ref" "${entries[$ref]}" "$(sig_fields "$ref")"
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
EOF
  if [[ -n "${SIG_ID[$ref]:-}" ]]; then
    cat <<EOF

  ⚠️  This publisher SIGNS its images, and the new content's signature did
  NOT verify against the approved signer:
    $(sig_policy_text "$ref")
  A genuine rebuild by the publisher's release pipeline would carry a valid
  signature (cosign's reason is above), so treat this as tampering until
  proven otherwise. \`update\` will refuse to record this digest.
  The only innocent explanation is that the publisher changed HOW it signs
  (renamed release workflow, re-tagged a release to a new commit). Confirm
  that in its release notes or security advisories, then correct the
  cosign-* fields of this lockfile line by hand in a reviewed commit.
EOF
  else
    cat <<EOF

  It may also be harmless: Docker Official Images (python, ubuntu, ...) are
  routinely rebuilt under the same tag to pick up base-OS security fixes,
  and they are not signed, so a human has to tell the two apart.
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
EOF
  fi
  cat <<EOF
  If it is NOT explained: stop using the tag, pin the last good digest
  instead (${ref%:*}@${old}),
  rotate any secrets the affected jobs could read, and tell the vendor.
EOF
}

cmd_list() { extract_images; }

cmd_check() {
  load_lock
  local images=() ref digest rc_changed=0 rc_sync=0 rc_unresolved=0 vrc n_rebuilt=0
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
    if [[ -z "${SIG_ID[$ref]:-}" ]]; then
      # Unsigned image: the digest comparison is the only check available.
      if [[ "$digest" == "${LOCK[$ref]}" ]]; then
        echo "OK          ${ref} ${digest}"
      else
        echo "CHANGED     ${ref}"
        warn_changed "$ref" "${LOCK[$ref]}" "$digest"
        rc_changed=1
      fi
      continue
    fi

    # Signed image. First re-verify the APPROVED digest: an entry the
    # publisher never signed (or a policy that no longer matches) must fail,
    # otherwise the policy could be wrong and nobody would notice until the
    # day it is needed.
    vrc=0; verify_signature "$ref" "${LOCK[$ref]}" || vrc=$?
    if (( vrc == 2 )); then
      echo "UNRESOLVED  ${ref} — could not fetch the signature of the approved digest"
      show_verify_log
      rc_unresolved=1
      continue
    elif (( vrc == 1 )); then
      echo "BAD-SIG     ${ref} ${LOCK[$ref]}"
      show_verify_log
      cat <<EOF

⚠️  The APPROVED digest of ${ref} has no valid signature from
    $(sig_policy_text "$ref")
  Either the signing policy in ci/image-digests.lock is wrong (check the
  publisher's verification docs and fix it), or the digest was approved
  without being verified. Do not trust this image until that is resolved.
EOF
      rc_changed=1
      continue
    fi

    if [[ "$digest" == "${LOCK[$ref]}" ]]; then
      echo "OK          ${ref} ${digest} (signature verified)"
      show_verify_log
      continue
    fi

    # Same tag, new content: accept it only if the publisher's release
    # pipeline signed it.
    vrc=0; verify_signature "$ref" "$digest" || vrc=$?
    if (( vrc == 0 )); then
      echo "REBUILT     ${ref} ${LOCK[$ref]} -> ${digest} (CHANGED but signature VERIFIED)"
      show_verify_log
      cat <<EOF
    The publisher's own release pipeline re-signed this tag:
      $(sig_policy_text "$ref")
    Not a failure. Record it when convenient, in its own commit:
      ci/check-image-digests.sh update ${ref}
EOF
      # Surface it in the GitHub Actions run summary, so a verified rebuild
      # is still seen by a human even though the job passes.
      [[ -n "${GITHUB_ACTIONS:-}" ]] && \
        echo "::warning title=Verified image rebuild::${ref} now points to ${digest} (signed by the publisher). Record it with: ci/check-image-digests.sh update ${ref}"
      n_rebuilt=$(( n_rebuilt + 1 ))
    elif (( vrc == 2 )); then
      echo "UNRESOLVED  ${ref} — digest changed, and its signature could not be fetched"
      show_verify_log
      rc_unresolved=1
    else
      echo "CHANGED     ${ref}"
      show_verify_log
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
  local pin_ref pin_digest pin_file
  while read -r pin_ref pin_digest pin_file; do
    [[ -n "$pin_ref" && -n "${LOCK[$pin_ref]:-}" ]] || continue
    if [[ "$pin_digest" != "${LOCK[$pin_ref]}" ]]; then
      echo "PIN-DIFFERS ${pin_ref} — ${pin_file} pins ${pin_digest}, the lockfile ${LOCK[$pin_ref]}"
      rc_sync=1
    fi
  done < <(extract_inline_pins)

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
  if (( n_rebuilt )); then
    echo "All CI image tags are approved; ${n_rebuilt} signed image(s) were rebuilt by their publisher (signature verified, see REBUILT above)."
  else
    echo "All CI image tags still point to their approved digests."
  fi
}

cmd_update() {
  load_lock
  local images=() ref old digest failed=0 badsig=0 vrc
  mapfile -t images < <(extract_images)
  declare -A selected=() new=()
  for ref in "$@"; do selected["$ref"]=1; done

  for ref in "${images[@]}"; do
    # With explicit arguments, keep the recorded digest for every other image.
    if (( $# > 0 )) && [[ -z "${selected[$ref]:-}" && -n "${LOCK[$ref]:-}" ]]; then
      new["$ref"]="${LOCK[$ref]}"
      continue
    fi
    # A tag bump of a signed image must not silently drop its signing policy.
    # The policy lives on the old tag's line; make the maintainer move it on
    # purpose (and refresh the commit SHA, which differs per release).
    if [[ -z "${LOCK[$ref]:-}" ]]; then
      for old in "${!SIG_ID[@]}"; do
        if [[ "${old%:*}" == "${ref%:*}" ]]; then
          die "${ref%:*} has a signing policy on its ${old} line. For a tag bump, edit that
       lockfile line by hand: change ${old} to ${ref} and, if it has
       cosign-github-workflow-sha=, set it to the commit of the new release tag
       (e.g. git ls-remote <publisher repo> refs/tags/<tag>). Then re-run update."
        fi
      done
    fi
    if ! digest="$(resolve_digest "$ref")"; then
      echo "UNRESOLVED  ${ref} — could not read its digest; lockfile NOT written" >&2
      failed=1
      continue
    fi
    # Never record an unsigned or wrongly signed digest for a signed image.
    if [[ -n "${SIG_ID[$ref]:-}" ]]; then
      vrc=0; verify_signature "$ref" "$digest" || vrc=$?
      if (( vrc == 2 )); then
        echo "UNRESOLVED  ${ref} — could not fetch its signature; lockfile NOT written" >&2
        show_verify_log >&2
        failed=1
        continue
      elif (( vrc == 1 )); then
        echo "BAD-SIG     ${ref} ${digest} — signature does NOT verify against $(sig_policy_text "$ref")" >&2
        show_verify_log >&2
        badsig=1
        continue
      fi
      echo "VERIFIED    ${ref} ${digest} signed by $(sig_policy_text "$ref")"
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
  (( badsig == 0 )) || die "a signed image's new digest failed signature verification; lockfile NOT written.
       Investigate it as described under \"Image digest watch\" in ci/README.md ."
  (( failed == 0 )) || die "some digests or signatures could not be fetched; refusing to write a partial lockfile"
  for ref in "$@"; do
    [[ -n "${new[$ref]:-}" ]] || die "${ref} is not used by any CI file (see: $0 list)"
  done
  for ref in "${!LOCK[@]}"; do
    [[ -n "${new[$ref]:-}" ]] || echo "REMOVED     ${ref} (no longer used in CI)"
  done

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
