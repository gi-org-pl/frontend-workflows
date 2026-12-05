#!/usr/bin/env bash
# Tests of screenshots.sh against a fake docker: the image each lockfile leads
# to, the docker command each input leads to, and the inputs it refuses.
# Run: bash screenshots/tests/test_screenshots.sh
set -uo pipefail

SCRIPT="$(cd "$(dirname "$0")/.." && pwd)/screenshots.sh"
T=$(mktemp -d)
trap 'rm -rf "$T"' EXIT
mkdir -p "$T/bin" "$T/yarn1" "$T/berry" "$T/npm" "$T/pnpm" "$T/none"
cat > "$T/bin/docker" << 'EOF'
#!/usr/bin/env bash
echo "docker $*"
EOF
chmod +x "$T/bin/docker"
export PATH="$T/bin:$PATH" GITHUB_WORKSPACE=/ws PLAYWRIGHT_IMAGE=image
unset PLAYWRIGHT_VERSION PASS_ENV BUILD_ENV

printf '%s\n' '"@playwright/test@^1.64.1":' '  version "1.64.1"' '  resolved "x"' > "$T/yarn1/yarn.lock"
printf '%s\n' '"@playwright/test@npm:^1.60.0":' '  version: 1.60.2' > "$T/berry/yarn.lock"
printf '%s\n' '    "node_modules/@playwright/test": {' '      "version": "1.58.0",' > "$T/npm/package-lock.json"
printf '%s\n' 'packages:' '' "  '@playwright/test@1.57.3':" '    resolution: {}' > "$T/pnpm/pnpm-lock.yaml"

failures=0
# check <name> <expected exit> <expected output> <folder> <command...>
check() {
  local name="$1" expected_status="$2" expected="$3" folder="$4" status actual
  shift 4
  actual=$(cd "$T/$folder" && "$@" 2>&1)
  status=$?
  if [ "$status" -ne "$expected_status" ] || [[ "$actual" != *"$expected"* ]]; then
    echo "FAIL $name: exit $status, output:"
    echo "$actual"
    failures=$((failures + 1))
  else
    echo "ok   $name"
  fi
}

user="$(id -u):$(id -g)"
base="docker run --rm --init --user $user -e HOME=/tmp -e CI=1 -v /ws:/work -w /work"

check "image from Yarn 1" 0 "mcr.microsoft.com/playwright:v1.64.1-noble" yarn1 "$SCRIPT" image
check "image from Yarn 2+" 0 "mcr.microsoft.com/playwright:v1.60.2-noble" berry "$SCRIPT" image
check "image from npm" 0 "mcr.microsoft.com/playwright:v1.58.0-noble" npm "$SCRIPT" image
check "image from pnpm" 0 "mcr.microsoft.com/playwright:v1.57.3-noble" pnpm "$SCRIPT" image
check "image from the input" 0 "playwright:v1.2.3-noble" none env PLAYWRIGHT_VERSION=1.2.3 "$SCRIPT" image
check "no version" 2 "no @playwright/test version" none "$SCRIPT" image
check "a version that is not one" 2 "no @playwright/test version" none env 'PLAYWRIGHT_VERSION=1.2;x' "$SCRIPT" image

check "exec with passed variables" 0 "$base -e A -e B_2 image node cli.mjs plan" none \
  env PASS_ENV="A B_2" "$SCRIPT" exec node cli.mjs plan
check "a passed name that is no variable" 2 "is not a variable name" none env 'PASS_ENV=A;B' "$SCRIPT" exec node
check "exec without a command" 2 "exec needs a command" none "$SCRIPT" exec

check "a command split into words, no shell" 0 "$base image yarn install --frozen-lockfile \$(id) *" none \
  "$SCRIPT" command 'yarn install --frozen-lockfile $(id) *'
check "a build with its environment" 0 "$base -e VITE_A=https://a.test/x?b=1 -e B=two words image yarn build" none \
  env BUILD_ENV=$'VITE_A=https://a.test/x?b=1\n\nB=two words\n' "$SCRIPT" command "yarn build" env
check "a build environment line without =" 2 "is not NAME=value" none \
  env BUILD_ENV="VITE_A" "$SCRIPT" command "yarn build" env
check "a lower-case name" 2 "must be upper case" none env BUILD_ENV="vite=1" "$SCRIPT" command "yarn build" env
check "a protected name" 2 "may not set NODE_OPTIONS" none \
  env BUILD_ENV="NODE_OPTIONS=--require x" "$SCRIPT" command "yarn build" env
check "an empty command" 2 "needs the text of an input" none "$SCRIPT" command ""
check "an unknown subcommand" 2 "usage:" none "$SCRIPT" run

if [ "$failures" -gt 0 ]; then
  echo "$failures failed"
  exit 1
fi
echo "all passed"
