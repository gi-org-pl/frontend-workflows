#!/usr/bin/env bash
# Tests of ci.sh against fake package managers: the command each input
# leads to, and the inputs it refuses before anything runs.
# Run: bash frontend-ci/tests/test_ci.sh
set -uo pipefail

CI_SH="$(cd "$(dirname "$0")/.." && pwd)/ci.sh"
T=$(mktemp -d)
trap 'rm -rf "$T"' EXIT
mkdir -p "$T/bin" "$T/repo/app"
for tool in yarn npm pnpm npx; do
  cat > "$T/bin/$tool" << 'EOF'
#!/usr/bin/env bash
if [ "$(basename "$0")" = yarn ] && [ "${1:-}" = --version ]; then echo "${FAKE_YARN_VERSION:-1.22.22}"; exit 0; fi
if [ "$(basename "$0")" = yarn ] && [ "${1:-}" = node ]; then
  [ -n "${FAKE_PLAYWRIGHT_PNP:-}" ] && { echo "$FAKE_PLAYWRIGHT_PNP"; exit 0; }
  exit 1
fi
echo "$(basename "$0") $*" >> "$FAKE_LOG"
if [ -n "${FAKE_HANG_ALWAYS:-}" ]; then sleep 30; fi
if [ -n "${FAKE_HANG_ONCE:-}" ] && [ -f "$FAKE_HANG_ONCE" ]; then rm "$FAKE_HANG_ONCE"; sleep 30; fi
# merge-reports writes the report and exits with 1 when a merged test failed.
if [ -n "${FAKE_MERGED_REPORT:-}" ]; then mkdir -p playwright-report && touch playwright-report/index.html && exit 1; fi
EOF
  chmod +x "$T/bin/$tool"
done
cat > "$T/bin/node" << 'EOF'
#!/usr/bin/env bash
if [ -n "${FAKE_PLAYWRIGHT:-}" ]; then echo "$FAKE_PLAYWRIGHT"; else exit 1; fi
EOF
chmod +x "$T/bin/node"
export PATH="$T/bin:$PATH" FAKE_LOG="$T/log"
touch "$T/repo/package.json" "$T/repo/yarn.lock" "$T/repo/app/package.json" "$T/repo/app/package-lock.json"

failures=0
# check <name> <expected exit> <expected output, the log of the fakes appended> <command...>
check() {
  local name="$1" expected_status="$2" expected="$3" status actual
  shift 3
  : > "$FAKE_LOG"
  actual=$(cd "$T/repo" && "$@" 2> "$T/err")
  status=$?
  actual="$actual$(cat "$FAKE_LOG")"
  if [ "$status" -ne "$expected_status" ]; then
    echo "FAIL $name: exit $status, expected $expected_status"
    sed 's/^/    /' "$T/err"
    failures=$((failures + 1))
  elif [ "$status" -eq 0 ] && [ "$actual" != "$expected" ]; then
    echo "FAIL $name"
    echo "    expected: $expected"
    echo "    actual:   $actual"
    failures=$((failures + 1))
  else
    echo "ok   $name"
  fi
}

# check: the lockfile of the package manager, in the working directory
check "check yarn at the root" 0 "lockfile=yarn.lock" env PACKAGE_MANAGER=yarn WORKING_DIRECTORY=. "$CI_SH" check
check "check npm in a subdirectory" 0 "lockfile=app/package-lock.json" env PACKAGE_MANAGER=npm WORKING_DIRECTORY=app "$CI_SH" check
check "check refuses a missing lockfile" 1 "" env PACKAGE_MANAGER=pnpm WORKING_DIRECTORY=. "$CI_SH" check
check "check refuses an unknown package manager" 1 "" env PACKAGE_MANAGER=bun WORKING_DIRECTORY=. "$CI_SH" check
check "check refuses a directory outside the repository" 1 "" env PACKAGE_MANAGER=yarn WORKING_DIRECTORY=../repo "$CI_SH" check
check "check refuses an absolute directory" 1 "" env PACKAGE_MANAGER=yarn WORKING_DIRECTORY=/tmp "$CI_SH" check

# install
check "install yarn 1" 0 "yarn install --frozen-lockfile --network-concurrency 1" \
  env PACKAGE_MANAGER=yarn INSTALL_ARGS="--network-concurrency 1" "$CI_SH" install
check "install yarn Berry" 0 "yarn install --immutable" env PACKAGE_MANAGER=yarn FAKE_YARN_VERSION=4.5.0 "$CI_SH" install
check "install npm" 0 "npm ci" env PACKAGE_MANAGER=npm "$CI_SH" install
check "install pnpm" 0 "pnpm install --frozen-lockfile" env PACKAGE_MANAGER=pnpm "$CI_SH" install
check "install refuses shell syntax" 1 "" env PACKAGE_MANAGER=yarn INSTALL_ARGS='--x; touch pwned' "$CI_SH" install

# run: the script with its arguments, never through a shell
check "run yarn with arguments" 0 "yarn run storybook:build --quiet" env PACKAGE_MANAGER=yarn "$CI_SH" run "storybook:build --quiet"
check "run npm separates the arguments" 0 "npm run e2e -- --project=chromium --shard=1/2" \
  env PACKAGE_MANAGER=npm "$CI_SH" run "e2e --project=chromium" "--shard=1/2"
check "run npm without arguments" 0 "npm run build" env PACKAGE_MANAGER=npm "$CI_SH" run build
check "run pnpm skips an empty extra" 0 "pnpm run e2e" env PACKAGE_MANAGER=pnpm "$CI_SH" run e2e ""
# shellcheck disable=SC2016 # the $(...) must reach ci.sh unexpanded
check "run refuses a command substitution" 1 "" env PACKAGE_MANAGER=yarn "$CI_SH" run 'lint $(id)'
check "run refuses a pipe" 1 "" env PACKAGE_MANAGER=yarn "$CI_SH" run 'lint|cat'
check "run refuses a flag as the script" 1 "" env PACKAGE_MANAGER=yarn "$CI_SH" run '--version'
check "run refuses an empty script" 1 "" env PACKAGE_MANAGER=yarn "$CI_SH" run ' '
[ ! -e "$T/repo/pwned" ] || { echo "FAIL an input was evaluated"; failures=$((failures + 1)); }

# env
check "env keeps NAME=value lines" 0 $'VITE_API_URL=https://api.example.test/v1\nFLAG=a=b c' \
  env ENV_VARS=$'VITE_API_URL=https://api.example.test/v1\n\n# a comment\nFLAG=a=b c' "$CI_SH" env
check "env refuses a lower case name" 1 "" env ENV_VARS='path=/x' "$CI_SH" env
check "env refuses GITHUB_ names" 1 "" env ENV_VARS='GITHUB_TOKEN=x' "$CI_SH" env
check "env refuses NODE_OPTIONS" 1 "" env ENV_VARS='NODE_OPTIONS=--require /x' "$CI_SH" env
check "env refuses a multi-line declaration" 1 "" env ENV_VARS=$'X<<EOF\nvalue\nEOF' "$CI_SH" env
check "env refuses a line without =" 1 "" env ENV_VARS='JUSTANAME' "$CI_SH" env

# plan
# plan: one test job per project and shard
ONE_JOB='count=1
multi=false
shared_build=false
matrix={"include":[{"name":"","project":"","shard":"","key":"all","browsers":""}]}'
check "plan one shard" 0 "$ONE_JOB" env SHARDS=1 TIMEOUT=25 "$CI_SH" plan
check "plan, the build stays in the only job" 0 "$ONE_JOB" \
  env SHARDS=1 BUILD_SCRIPT=build BUILD_OUTPUT_PATH=build "$CI_SH" plan
check "plan four shards" 0 'count=4
multi=true
shared_build=false
matrix={"include":[{"name":"1/4","project":"","shard":"1/4","key":"1","browsers":"chromium firefox"},{"name":"2/4","project":"","shard":"2/4","key":"2","browsers":"chromium firefox"},{"name":"3/4","project":"","shard":"3/4","key":"3","browsers":"chromium firefox"},{"name":"4/4","project":"","shard":"4/4","key":"4","browsers":"chromium firefox"}]}' \
  env SHARDS=4 TIMEOUT=40 BROWSERS="chromium firefox" "$CI_SH" plan
check "plan, a job per project, the build shared" 0 'count=2
multi=true
shared_build=true
matrix={"include":[{"name":"chromium","project":"chromium","shard":"","key":"chromium","browsers":"chromium"},{"name":"mobile-safari","project":"mobile-safari","shard":"","key":"mobile-safari","browsers":"chromium"}]}' \
  env SHARDS=1 PROJECTS="chromium mobile-safari" BROWSERS=chromium BUILD_SCRIPT=build BUILD_OUTPUT_PATH=dist "$CI_SH" plan
check "plan, projects in shards with a browser each" 0 'count=4
multi=true
shared_build=false
matrix={"include":[{"name":"firefox 1/2","project":"firefox","shard":"1/2","key":"firefox-1","browsers":"firefox"},{"name":"firefox 2/2","project":"firefox","shard":"2/2","key":"firefox-2","browsers":"firefox"},{"name":"webkit 1/2","project":"webkit","shard":"1/2","key":"webkit-1","browsers":"webkit"},{"name":"webkit 2/2","project":"webkit","shard":"2/2","key":"webkit-2","browsers":"webkit"}]}' \
  env SHARDS=2 PROJECTS=$'firefox\nwebkit\n' BROWSER_PER_PROJECT=true "$CI_SH" plan
check "plan refuses a project with spaces or quotes" 1 "" env PROJECTS='chromium "x' "$CI_SH" plan
check "plan refuses a project twice" 1 "" env PROJECTS="chromium chromium" "$CI_SH" plan
check "plan refuses nine projects" 1 "" env PROJECTS="a b c d e f g h i" "$CI_SH" plan
check "plan refuses a browser per project without projects" 1 "" env BROWSER_PER_PROJECT=true "$CI_SH" plan
check "plan refuses a browser per project with browsers" 1 "" \
  env PROJECTS=chromium BROWSERS=chromium BROWSER_PER_PROJECT=true "$CI_SH" plan
check "plan refuses a browser per project for another name" 1 "" \
  env PROJECTS="chromium mobile" BROWSER_PER_PROJECT=true "$CI_SH" plan
check "plan refuses browsers with shell syntax" 1 "" env BROWSERS='chromium;id' "$CI_SH" plan
check "plan refuses a build output without a build" 1 "" env SHARDS=2 BUILD_OUTPUT_PATH=build "$CI_SH" plan
check "plan refuses a build output outside the directory" 1 "" \
  env SHARDS=2 BUILD_SCRIPT=build BUILD_OUTPUT_PATH=../build "$CI_SH" plan
check "plan refuses the working directory as the build output" 1 "" \
  env SHARDS=2 BUILD_SCRIPT=build BUILD_OUTPUT_PATH=. "$CI_SH" plan
check "plan refuses nine shards" 1 "" env SHARDS=9 "$CI_SH" plan
check "plan refuses zero shards" 1 "" env SHARDS=0 "$CI_SH" plan
check "plan refuses a timeout over 40" 1 "" env SHARDS=1 TIMEOUT=41 "$CI_SH" plan
check "plan refuses a timeout of 0" 1 "" env SHARDS=1 TIMEOUT=0 "$CI_SH" plan

# e2e: the script of one test job
check "e2e, the only job runs the script as it is" 0 "yarn run e2e" env PACKAGE_MANAGER=yarn E2E_SCRIPT=e2e "$CI_SH" e2e
check "e2e, a project in shards" 0 "npm run e2e -- --project=webkit --shard=2/3 --reporter=list,blob" \
  env PACKAGE_MANAGER=npm E2E_SCRIPT=e2e PROJECT=webkit SHARD=2/3 MULTI=true "$CI_SH" e2e
check "e2e refuses a shard over the count" 1 "" env PACKAGE_MANAGER=yarn E2E_SCRIPT=e2e SHARD=4/3 "$CI_SH" e2e
check "e2e refuses a project with shell syntax" 1 "" env PACKAGE_MANAGER=yarn E2E_SCRIPT=e2e PROJECT='x;id' "$CI_SH" e2e

check "e2e, selected specs: no empty shard fails, the paths follow" 0 \
  "yarn run e2e --project=chromium --shard=1/2 --reporter=list,blob --pass-with-no-tests e2e/home/ e2e/account/sign-in-page.spec.ts" \
  env PACKAGE_MANAGER=yarn E2E_SCRIPT=e2e PROJECT=chromium SHARD=1/2 MULTI=true MODE=affected \
  TARGETS="e2e/home/ e2e/account/sign-in-page.spec.ts" "$CI_SH" e2e
check "e2e, the mode full ignores the targets" 0 "yarn run e2e" \
  env PACKAGE_MANAGER=yarn E2E_SCRIPT=e2e MODE=full TARGETS="e2e/home/" "$CI_SH" e2e
check "e2e refuses the mode affected without targets" 1 "" env PACKAGE_MANAGER=yarn E2E_SCRIPT=e2e MODE=affected "$CI_SH" e2e
check "e2e refuses a target that is an option" 1 "" \
  env PACKAGE_MANAGER=yarn E2E_SCRIPT=e2e MODE=affected TARGETS="e2e/home/ --grep=x" "$CI_SH" e2e
check "e2e refuses a target outside the working directory" 1 "" \
  env PACKAGE_MANAGER=yarn E2E_SCRIPT=e2e MODE=affected TARGETS="e2e/../x" "$CI_SH" e2e
# shellcheck disable=SC2016 # the $(...) must reach ci.sh unexpanded
check "e2e refuses a target with shell syntax" 1 "" \
  env PACKAGE_MANAGER=yarn E2E_SCRIPT=e2e MODE=affected TARGETS='e2e/$(id)' "$CI_SH" e2e
check "e2e refuses an unknown mode" 1 "" env PACKAGE_MANAGER=yarn E2E_SCRIPT=e2e MODE=some "$CI_SH" e2e

# e2e-select: the inputs it checks before the selector runs (the choice itself
# is tested in test_e2e_select.mjs)
check "e2e-select refuses a map outside the working directory" 1 "" \
  env AFFECTED_MAP=../map.json DEFAULT_BRANCH=main "$CI_SH" e2e-select
check "e2e-select refuses an absolute map" 1 "" env AFFECTED_MAP=/etc/map.json DEFAULT_BRANCH=main "$CI_SH" e2e-select
check "e2e-select refuses a default branch with shell syntax" 1 "" \
  env AFFECTED_MAP=e2e/map.json DEFAULT_BRANCH='main;id' "$CI_SH" e2e-select

# merge-reports: nothing to merge passes; the exit code of a merge with
# failed tests does not count, a merge that writes no report does
mkdir -p "$T/blobs"
check "merge-reports without blob reports" 0 "No blob report to merge in $T/blobs." \
  env PACKAGE_MANAGER=yarn "$CI_SH" merge-reports "$T/blobs"
touch "$T/blobs/report-1.zip"
check "merge-reports fails without a report" 1 "" env PACKAGE_MANAGER=yarn "$CI_SH" merge-reports "$T/blobs"
check "merge-reports keeps the report of failed tests" 0 "npx --no -- playwright merge-reports --reporter=html $T/blobs" \
  env PACKAGE_MANAGER=yarn FAKE_MERGED_REPORT=1 "$CI_SH" merge-reports "$T/blobs"

# unit-plan: a pull request checked out as GitHub does, a merge commit whose
# first parent is the base branch.
git_quiet() { git -c user.name=t -c user.email=t@example.test -c init.defaultBranch=main "$@" > /dev/null 2>&1; }
make_pull_request() {
  local repo="$1" changed="$2"
  mkdir -p "$repo/app/src" "$repo/app/src/locales/en"
  git_quiet -C "$repo" init
  echo '{}' > "$repo/app/package.json"
  echo 'export const a = 1' > "$repo/app/src/a.ts"
  echo 'msgid ""' > "$repo/app/src/locales/en/messages.po"
  git_quiet -C "$repo" add -A
  git_quiet -C "$repo" commit -m base
  git_quiet -C "$repo" checkout -b feature
  echo changed >> "$repo/app/$changed"
  git_quiet -C "$repo" commit -am feature
  git_quiet -C "$repo" checkout main
  echo 'export const b = 2' > "$repo/app/src/b.ts"
  git_quiet -C "$repo" add -A
  git_quiet -C "$repo" commit -m main
  git_quiet -C "$repo" merge --no-ff -m merge feature
}
make_pull_request "$T/pr-component" src/a.ts
make_pull_request "$T/pr-setup" src/locales/en/messages.po
BASE_COMPONENT=$(git -C "$T/pr-component" rev-parse 'HEAD^1')
BASE_SETUP=$(git -C "$T/pr-setup" rev-parse 'HEAD^1')
PATHS=$'**/package.json\nsrc/locales/**  vitest.config.*'

check "unit-plan, a pull request changing a component" 0 \
  $'mode=affected\nreason=changes\nbase='"$BASE_COMPONENT"$'\ncount=1\nshards=[1]' \
  env -C "$T/pr-component/app" EVENT_NAME=pull_request AFFECTED_SCRIPT=test:affected SHARDS=4 SHARD_SCRIPT=test:shard MERGE_SCRIPT=test:merge \
  FULL_SUITE_PATHS="$PATHS" "$CI_SH" unit-plan
check "unit-plan, a pull request changing the shared setup" 0 \
  $'mode=shards\nreason=setup\nbase='"$BASE_SETUP"$'\ncount=4\nshards=[1,2,3,4]' \
  env -C "$T/pr-setup/app" EVENT_NAME=pull_request AFFECTED_SCRIPT=test:affected SHARDS=4 SHARD_SCRIPT=test:shard MERGE_SCRIPT=test:merge \
  FULL_SUITE_PATHS="$PATHS" "$CI_SH" unit-plan
check "unit-plan, the setup change without shards" 0 \
  $'mode=full\nreason=setup\nbase='"$BASE_SETUP"$'\ncount=1\nshards=[1]' \
  env -C "$T/pr-setup/app" EVENT_NAME=pull_request AFFECTED_SCRIPT=test:affected FULL_SUITE_PATHS="$PATHS" \
  "$CI_SH" unit-plan
check "unit-plan, a pattern outside the change" 0 \
  $'mode=affected\nreason=changes\nbase='"$BASE_SETUP"$'\ncount=1\nshards=[1]' \
  env -C "$T/pr-setup/app" EVENT_NAME=pull_request AFFECTED_SCRIPT=test:affected FULL_SUITE_PATHS='src/locales/*.po' \
  "$CI_SH" unit-plan
check "unit-plan, a push runs the full suite in shards" 0 \
  $'mode=shards\nreason=event\nbase=\ncount=3\nshards=[1,2,3]' \
  env -C "$T/pr-component/app" EVENT_NAME=push AFFECTED_SCRIPT=test:affected SHARDS=3 SHARD_SCRIPT=test:shard MERGE_SCRIPT=test:merge \
  "$CI_SH" unit-plan
check "unit-plan, the defaults run the full suite" 0 \
  $'mode=full\nreason=no-affected-script\nbase=\ncount=1\nshards=[1]' \
  env -C "$T/pr-component/app" EVENT_NAME=pull_request "$CI_SH" unit-plan
git_quiet -C "$T/pr-component" checkout --detach 'HEAD^2'
check "unit-plan, a checkout that is not a merge commit" 0 \
  $'mode=full\nreason=no-merge-commit\nbase=\ncount=1\nshards=[1]' \
  env -C "$T/pr-component/app" EVENT_NAME=pull_request AFFECTED_SCRIPT=test:affected "$CI_SH" unit-plan
check "unit-plan refuses shards without a shard script" 1 "" \
  env -C "$T/pr-setup/app" EVENT_NAME=push SHARDS=2 MERGE_SCRIPT=test:merge "$CI_SH" unit-plan
check "unit-plan refuses shards without a merge script" 1 "" \
  env -C "$T/pr-setup/app" EVENT_NAME=push SHARDS=2 SHARD_SCRIPT=test:shard "$CI_SH" unit-plan
check "unit-plan refuses nine shards" 1 "" env -C "$T/pr-setup/app" EVENT_NAME=push SHARDS=9 "$CI_SH" unit-plan
check "unit-plan refuses a magic pathspec" 1 "" \
  env -C "$T/pr-setup/app" EVENT_NAME=pull_request AFFECTED_SCRIPT=test:affected FULL_SUITE_PATHS=':(top)x' \
  "$CI_SH" unit-plan
check "unit-plan refuses an absolute path" 1 "" \
  env -C "$T/pr-setup/app" EVENT_NAME=pull_request AFFECTED_SCRIPT=test:affected FULL_SUITE_PATHS='/etc/*' \
  "$CI_SH" unit-plan
check "unit-plan refuses a path outside the working directory" 1 "" \
  env -C "$T/pr-setup/app" EVENT_NAME=pull_request AFFECTED_SCRIPT=test:affected FULL_SUITE_PATHS='../*.json' \
  "$CI_SH" unit-plan

# unit: the script of the mode
SHA=0123456789abcdef0123456789abcdef01234567
check "unit, affected appends the base commit" 0 "yarn run test:affected $SHA" \
  env PACKAGE_MANAGER=yarn MODE=affected BASE=$SHA AFFECTED_SCRIPT=test:affected "$CI_SH" unit
check "unit, full runs the unit script" 0 "npm run test:coverage" \
  env PACKAGE_MANAGER=npm MODE=full UNIT_SCRIPT=test:coverage "$CI_SH" unit
check "unit, a shard" 0 "pnpm run test:shard --silent --shard=2/4" \
  env PACKAGE_MANAGER=pnpm MODE=shards SHARD=2 COUNT=4 SHARD_SCRIPT="test:shard --silent" "$CI_SH" unit
check "unit refuses a base that is not a commit id" 1 "" \
  env PACKAGE_MANAGER=yarn MODE=affected BASE='HEAD;id' AFFECTED_SCRIPT=test:affected "$CI_SH" unit
check "unit refuses a shard over the count" 1 "" \
  env PACKAGE_MANAGER=yarn MODE=shards SHARD=5 COUNT=4 SHARD_SCRIPT=test:shard "$CI_SH" unit
check "unit refuses an unknown mode" 1 "" env PACKAGE_MANAGER=yarn MODE=all UNIT_SCRIPT=test "$CI_SH" unit

# Playwright
check "playwright version" 0 "version=1.64.1" env PACKAGE_MANAGER=yarn FAKE_PLAYWRIGHT=1.64.1 "$CI_SH" playwright
check "playwright not installed" 1 "" env PACKAGE_MANAGER=npm "$CI_SH" playwright
# Plug'n'Play: the version is read in Yarn's Node environment, not by plain node.
check "playwright version, Yarn Berry" 0 "version=1.64.1" \
  env PACKAGE_MANAGER=yarn FAKE_YARN_VERSION=4.5.0 FAKE_PLAYWRIGHT_PNP=1.64.1 "$CI_SH" playwright
check "playwright not resolvable by plain node under Berry" 1 "" \
  env PACKAGE_MANAGER=yarn FAKE_YARN_VERSION=4.5.0 FAKE_PLAYWRIGHT=1.64.1 "$CI_SH" playwright
check "browsers on a cache miss" 0 "npx --no -- playwright install --with-deps --only-shell" \
  env PACKAGE_MANAGER=yarn ONLY_SHELL=true CACHE_HIT= "$CI_SH" browsers
check "browsers on a cache hit" 0 "npx --no -- playwright install-deps chromium firefox" \
  env PACKAGE_MANAGER=npm BROWSERS="chromium firefox" ONLY_SHELL=true CACHE_HIT=true "$CI_SH" browsers
check "browsers, full Chromium" 0 "npx --no -- playwright install --with-deps chromium webkit" \
  env PACKAGE_MANAGER=yarn BROWSERS="chromium webkit" ONLY_SHELL=false "$CI_SH" browsers
check "browsers, Yarn Berry" 0 "yarn run playwright install --with-deps --only-shell chromium" \
  env PACKAGE_MANAGER=yarn FAKE_YARN_VERSION=4.5.0 BROWSERS=chromium ONLY_SHELL=true "$CI_SH" browsers
check "browsers, pnpm" 0 "pnpm exec playwright install-deps" \
  env PACKAGE_MANAGER=pnpm CACHE_HIT=true "$CI_SH" browsers
touch "$T/hang"
check "browsers retry an attempt that runs out of time" 0 "npx --no -- playwright install-deps webkit
npx --no -- playwright install-deps webkit"   env PACKAGE_MANAGER=npm BROWSERS=webkit CACHE_HIT=true FAKE_HANG_ONCE="$T/hang" BROWSERS_ATTEMPT_SECONDS=1 "$CI_SH" browsers
check "browsers fail when every attempt runs out of time" 124 ""   env PACKAGE_MANAGER=npm BROWSERS=webkit CACHE_HIT=true FAKE_HANG_ALWAYS=1 BROWSERS_ATTEMPT_SECONDS=1 "$CI_SH" browsers
check "browsers refuse shell syntax" 1 "" env PACKAGE_MANAGER=yarn BROWSERS='chromium;id' "$CI_SH" browsers

# serve: refuses a bad address before starting anything
check "serve refuses a non-http address" 1 "" env PACKAGE_MANAGER=yarn "$CI_SH" serve preview 'file:///etc/passwd'
check "serve refuses an address with spaces" 1 "" env PACKAGE_MANAGER=yarn "$CI_SH" serve preview 'http://x y'
check "serve stops when the server ends" 1 "" env PACKAGE_MANAGER=yarn WAIT_SECONDS=10 RUNNER_TEMP="$T" \
  "$CI_SH" serve preview 'http://127.0.0.1:9/'

check "unknown command" 1 "" "$CI_SH" deploy

if [ "$failures" -gt 0 ]; then
  echo "$failures failed"
  exit 1
fi
echo "All ci.sh tests passed."
