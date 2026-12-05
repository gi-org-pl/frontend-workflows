#!/usr/bin/env bash
# The shell side of frontend-screenshots.yml: every command of the caller runs
# in Playwright's Docker image of the caller's Playwright version, which brings
# Node, the browsers and their system libraries on any runner with Docker
# (arm64 or amd64), without sudo. The container runs as the runner's user
# with the workspace at /work, so the runner can clean up what it writes.
#
#   screenshots.sh image                 prints the image of the version in the lockfile
#                                        (or in PLAYWRIGHT_VERSION) of the current folder
#   screenshots.sh exec <word>...        runs the words in the image ($PLAYWRIGHT_IMAGE)
#   screenshots.sh command <text> [env]  splits an input into words - no shell evaluates
#                                        it - and runs them; with `env`, also with the
#                                        NAME=value lines of BUILD_ENV
#
# PASS_ENV names the variables of the step that reach the container.
set -euo pipefail

die() {
  echo "screenshots.sh: $*" >&2
  exit 2
}

playwright_version() {
  local version="${PLAYWRIGHT_VERSION:-}"

  if [ -z "$version" ] && [ -f yarn.lock ]; then
    # Yarn 1: `version "1.2.3"`, Yarn 2 and later: `version: 1.2.3`, on the line
    # after the entry of @playwright/test.
    version=$(awk '/^"?@playwright\/test@/ { getline; gsub(/[":]/, ""); print $2; exit }' yarn.lock)
  fi
  if [ -z "$version" ] && [ -f package-lock.json ]; then
    version=$(awk '/"node_modules\/@playwright\/test": \{/ { getline; gsub(/[",]/, ""); print $2; exit }' package-lock.json)
  fi
  if [ -z "$version" ] && [ -f pnpm-lock.yaml ]; then
    version=$(sed -nE "s#^  '?/?@playwright/test@([0-9.]+)'?:.*#\\1#p" pnpm-lock.yaml | head -n 1)
  fi

  [[ "$version" =~ ^[0-9]+\.[0-9]+\.[0-9]+$ ]] ||
    die "no @playwright/test version in the lockfile; set playwright_version"
  echo "$version"
}

build_env_args() {
  local line name

  while IFS= read -r line || [ -n "$line" ]; do
    [ -z "${line//[[:space:]]/}" ] && continue
    [[ "$line" == *=* ]] || die "build_env line '$line' is not NAME=value"
    name="${line%%=*}"
    [[ "$name" =~ ^[A-Z_][A-Z0-9_]*$ ]] || die "build_env name '$name' must be upper case letters, digits and _"
    case "$name" in
      GITHUB_* | RUNNER_* | ACTIONS_* | CI | PATH | HOME | NODE_OPTIONS | NODE_PATH | BASH_ENV | ENV | LD_*)
        die "build_env may not set $name"
        ;;
    esac
    printf '%s\n' "-e" "$line"
  done <<< "${BUILD_ENV:-}"
}

run_in_image() {
  local args=(--rm --init --user "$(id -u):$(id -g)" -e HOME=/tmp -e CI=1
    -v "${GITHUB_WORKSPACE:?}:/work" -w /work)
  local name

  [ -n "${PLAYWRIGHT_IMAGE:-}" ] || die "PLAYWRIGHT_IMAGE is not set"
  for name in ${PASS_ENV:-}; do
    [[ "$name" =~ ^[A-Z_][A-Z0-9_]*$ ]] || die "PASS_ENV name '$name' is not a variable name"
    args+=(-e "$name")
  done
  args+=("${EXTRA_ARGS[@]}")
  exec docker run "${args[@]}" "$PLAYWRIGHT_IMAGE" "$@"
}

EXTRA_ARGS=()

case "${1:-}" in
  image)
    version=$(playwright_version) || exit 2
    echo "mcr.microsoft.com/playwright:v$version-noble"
    ;;
  exec)
    shift
    [ "$#" -gt 0 ] || die "exec needs a command"
    run_in_image "$@"
    ;;
  command)
    [ -n "${2:-}" ] || die "command needs the text of an input"
    set -f
    read -ra words <<< "$2"
    set +f
    if [ "${3:-}" = env ]; then
      # Checked first in this shell, where a refused line ends the script;
      # inside the substitution below it would not.
      build_env_args > /dev/null
      mapfile -t EXTRA_ARGS < <(build_env_args)
    fi
    run_in_image "${words[@]}"
    ;;
  *)
    die "usage: screenshots.sh image | exec <word>... | command <text> [env]"
    ;;
esac
