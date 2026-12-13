#!/usr/bin/env bash
# Integration test of report.sh against a fake gh: the exit status of every
# mode, which is the contract of the required check, and what gets published.
# Run: bash pre-check/tests/test_report.sh
#
# Linux only (the ci workflow, or WSL): report.sh reads the Pre-check comment
# and resolves threads through Python (context/stored.py, review/resolve.py),
# which calls `gh` - and a Windows Python cannot run the fake gh, a bash
# script. Under Git Bash on Windows the test says so and stops.
set -uo pipefail

if [ "$(uname -s | cut -c1-5)" = MINGW ] || [ "$(uname -s | cut -c1-6)" = MSYS_N ]; then
  echo "SKIPPED: test_report.sh needs Linux (the ci workflow, or WSL); a Windows Python cannot run the fake gh."
  exit 0
fi

HERE=$(cd "$(dirname "$0")/.." && pwd)
T=$(mktemp -d)
trap 'rm -rf "$T"' EXIT
mkdir -p "$T/bin"
cat > "$T/bin/gh" << 'EOF'
#!/usr/bin/env bash
echo "gh $*" >> "$FAKE_LOG"
args="$*"
case "$args" in
  "api repos/gi-org-pl/x/pulls/1")
    head=$FAKE_HEAD
    if [ -n "${FAKE_HEAD_AFTER_LABEL:-}" ] && grep -q "issues/1/labels -f" "$FAKE_LOG"; then head=$FAKE_HEAD_AFTER_LABEL; fi
    jq -n --arg h "$head" --arg b "$FAKE_BASE" --arg body "${FAKE_BODY:-}" --argjson d "${FAKE_DRAFT:-false}" \
      --argjson n "${FAKE_CHANGED:-1}" '{head: {sha: $h}, base: {sha: $b, repo: {full_name: "gi-org-pl/x"}}, draft: $d, body: $body, changed_files: $n}' ;;
  # The comments, as context/stored.py reads them: the Pre-check comment is
  # FAKE_COMMENT, or a stand-in, with the state line from FAKE_STORED ("head
  # outcome fingerprint base [merge_base patches config reviewed [findings
  # [anchor]]]"; a findings fingerprint comes with the anchor fields, the
  # anchor being the head by default) and FAKE_RECORD as its third line.
  "api --paginate repos/gi-org-pl/x/issues/1/comments?per_page=100")
    state=""
    if [ -n "${FAKE_STORED:-}" ]; then
      read -r h o f b m p c r x a <<< "$FAKE_STORED"
      anchor=""
      if [ -n "$x" ] && [ "$x" != none ]; then anchor=" anchor=${a:-$h} anchor_merge_base=$m anchor_config=$c anchor_fingerprint=$f"; fi
      state="<!-- gi-pre-check-state event_time=2026-10-21T10:00:00Z fingerprint=$f head=$h base=$b outcome=$o${m:+ merge_base=$m patches=$p config=$c reviewed=$r}${x:+ findings=$x}$anchor -->"
    fi
    if [ -n "${FAKE_COMMENT:-}" ]; then
      body=$(printf '%s\n' "$FAKE_COMMENT" | awk -v s="$state" 'NR == 2 && s != "" && /^<!-- gi-pre-check-state / { print s; next } { print }')
    elif [ -n "$state" ]; then
      body=$(printf '%s\n%s\n%s## Pre-check: stored\n' "<!-- gi-pre-check -->" "$state" "${FAKE_RECORD:+$FAKE_RECORD
}")
    else
      body=""
    fi
    # FAKE_OLDER: the body of an older marker comment (id 41, node IC_0)
    # before it, as after a retirement that could not be written.
    jq -n --arg body "$body" --arg older "${FAKE_OLDER:-}"       '[if $older != "" then {id: 41, node_id: "IC_0", user: {login: "github-actions[bot]"}, body: $older} else empty end,
        if $body != "" then {id: 42, node_id: "IC_1", user: {login: "github-actions[bot]"}, body: $body} else empty end]' ;;
  # Its edit history: the workflow's own edits unless FAKE_EDITS says else.
  *"api graphql"*"userContentEdits"*)
    editor=${FAKE_EDITOR:-'{"__typename":"Bot","login":"github-actions"}'}
    if [[ "$args" == *"id=IC_0"* ]]; then editor=${FAKE_EDITOR_OLDER:-'{"__typename":"Bot","login":"github-actions"}'}; fi
    echo "{\"data\":{\"node\":{\"author\":{\"__typename\":\"Bot\",\"login\":\"github-actions\"},\"lastEditedAt\":\"2026-10-21T10:00:00Z\",\"editor\":$editor,\"userContentEdits\":{\"pageInfo\":{\"hasNextPage\":false,\"endCursor\":null},\"nodes\":[{\"deletedAt\":null,\"editor\":$editor}]}}}}" ;;
  *"issues/1/comments?per_page=100"*"| .id") echo "${FAKE_COMMENT_ID:-}" ;;
  *"compare/"*"merge_base_commit"*) echo "${FAKE_MERGE_BASE-$MB}" ;;
  *"pulls/1/files?per_page=100"*) cat "${FAKE_FILES:-$FILES}" ;;
  *"git/trees/"*"recursive=1"*) cat "${FAKE_TREE:-$TREE}" ;;
  *"issues/1/comments?per_page=100"*"event_time"*) echo "${FAKE_PUBLISHED_TIME:-}" ;;
  *"pulls/1/reviews"*) echo "${FAKE_REVIEWS:-[]}" ;;
  *"collaborators/"*"/permission"*) echo '{"permission": "write"}' ;;
  *"actions/runs?head_sha="*) echo "${FAKE_RUNNING:-0}" ;;
  *"pulls/1 --jq .base.ref"*) echo main ;;
  *"rules/branches/main"*) echo "${FAKE_GATE-gate}" ;;
  *"pulls/"*" --jq .head.sha"*) echo "$FAKE_HEAD" ;;
  *"check-runs/"*" --jq .name"*) echo "frontend-pre-check / review" ;;
  *"api graphql"*"mergeQueue"*) echo "${FAKE_QUEUE:-}" ;;
  *"api graphql"*"resolveReviewThread"*) echo "{}" ;;
  *"api graphql"*"reviewThreads"*) echo "${FAKE_THREADS:-}" ;;
  *"commits/"*"/check-runs"*) echo "$FAKE_CHECK" ;;
  *"--input -"*) cat > /dev/null ;;
esac
if [ -n "${FAKE_FAIL:-}" ] && [[ "$args" == *"$FAKE_FAIL"* ]]; then
  exit 1
fi
for a in "$@"; do
  case "$a" in body=@*) cp "${a#body=@}" "$FAKE_POSTED" ;; esac
done
exit 0
EOF
chmod +x "$T/bin/gh"
export PATH="$T/bin:$PATH" FAKE_LOG="$T/log" FAKE_POSTED="$T/posted.md"
HEAD_SHA=aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa
BASE_SHA=bbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbb
export REPO=gi-org-pl/x PR_NUMBER=1 HEAD_SHA BASE_SHA
export FAKE_HEAD=$HEAD_SHA FAKE_BASE=$BASE_SHA FAKE_CHECK=success RUN_URL=https://github.com/gi-org-pl/x/actions/runs/1
# The merge base of the reviewed diff and its patch set (contracts.py patches).
MB=eeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeee
NEW_BASE=dddddddddddddddddddddddddddddddddddddddd
OLD_HEAD=cccccccccccccccccccccccccccccccccccccccc
FILES="$T/files.json" OTHER_FILES="$T/other-files.json"
printf '%s\n' '[{"filename":"src/a.ts","status":"modified","sha":"1111111111111111111111111111111111111111","patch":"@@ -1 +1 @@\n-a\n+b"}]' > "$FILES"
printf '%s\n' '[{"filename":"src/a.ts","status":"modified","sha":"1111111111111111111111111111111111111111","patch":"@@ -1 +1 @@\n-a\n+c"}]' > "$OTHER_FILES"
TREE="$T/tree.json" EXEC_TREE="$T/exec-tree.json"
printf '%s\n' '{"tree":[{"path":"src/a.ts","mode":"100644"}],"truncated":false}' > "$TREE"
printf '%s\n' '{"tree":[{"path":"src/a.ts","mode":"100755"}],"truncated":false}' > "$EXEC_TREE"
CONFIG=9999999999999999999999999999999999999999999999999999999999999999
# A re-run of the ci workflow must not look like a re-run of the pre-check.
export MB FILES TREE CONFIG GITHUB_RUN_ATTEMPT=1

failures=0
check() { # name expected-exit command...
  local name="$1" expected="$2" status
  shift 2
  : > "$FAKE_LOG"
  rm -f "$FAKE_POSTED"
  "$@" > "$T/out" 2>&1
  status=$?
  if [ "$status" -ne "$expected" ]; then
    echo "FAIL $name: exit $status, expected $expected"
    sed 's/^/    /' "$T/out"
    failures=$((failures + 1))
  else
    echo "ok   $name"
  fi
}
posted_has() { grep -q -- "$1" "$FAKE_POSTED" 2> /dev/null; }
labelled() { grep -q -- "labels\[\]=$1" "$FAKE_LOG"; }

decisions='{"data_structures":[],"state":[],"api_contracts":[],"ux_behaviours":[],"new_dependencies":[],"architecture":[]}'
mk_result() { echo "{\"result\":\"passed\",\"summary\":\"s\",\"decisions\":$decisions,\"findings\":$1,\"earlier_findings\":${2:-[]},\"checked\":[],\"not_checked\":[],\"qa\":[]}" > "$T/result.json"; }
echo '{"body": "", "draft": false}' > "$T/pr.json"
FP=$(python3 "$HERE/contracts.py" fingerprint "$T/pr.json")
PATCHES=$(python3 "$HERE/contracts.py" patches "$FILES" 1 "$TREE")
cat > "$T/scope.json" << EOF
{"head":"$HEAD_SHA","base":"$BASE_SHA","merge_base":"$MB","patches":"$PATCHES","fingerprint":"$FP","standards":"$HEAD_SHA","reviewed":["src/a.ts"],"file_count":1,"diff_lines":3,
 "max_diff_lines":3000,"unlisted":0,"truncated":false,"not_reviewed":[],"excluded":[],"excluded_lines":0,"safe_assets":[],
 "unreviewable":[],"human_paths":[],"workflow_changes":[],"renamed":[],"issues":[],"figma":[],"docs":[],
 "repo_docs":[],"cut_sources":[],"unread_context":[],"notes":[],"hunks":{"src/a.ts":[{"LEFT":[1,3],"RIGHT":[1,4]}]},
 "review":{"mode":"full","since":"","reason":"first","record":"","description_changed":true,"lines":0,"files":[],"whole":[],"earlier":0,"changed":[]}}
EOF
report() { RESULT_FILE="$T/result.json" SCOPE_FILE="$T/scope.json" COVERAGE=full bash "$HERE/report.sh" report; }

check "a skip fails the required check" 1 env SKIP_REASON="the pull request comes from a fork." bash "$HERE/report.sh" notchecked
posted_has "## Pre-check: ⏭️ not pre-checked · the pull request comes from a fork" || { echo "FAIL skip headline"; failures=$((failures + 1)); }

entry() { echo "{\"position\":$1,\"headCommit\":{\"oid\":\"$2\"},\"pullRequest\":{\"number\":$3}}"; }
queue_of() { echo "{\"data\":{\"repository\":{\"mergeQueue\":{\"entries\":{\"nodes\":[$1]}}}}}"; }
export MERGE_BASE_REF=refs/heads/main MERGE_HEAD_SHA=abc2 MERGE_HEAD_REF=refs/heads/gh-readonly-queue/main/pr-2-abc2
export FAKE_QUEUE
FAKE_QUEUE=$(queue_of "$(entry 1 abc1 1),$(entry 2 abc2 2),$(entry 3 abc3 3)")
check "merge queue: every pull request of the group passed on its head" 0 env CHECK_RUN_ID=5 bash "$HERE/report.sh" queue
if ! grep -q "pulls/1 " "$FAKE_LOG" || ! grep -q "pulls/2 " "$FAKE_LOG"; then echo "FAIL the entry ahead was not checked"; failures=$((failures + 1)); fi
if grep -q "pulls/3 " "$FAKE_LOG"; then echo "FAIL an entry behind was checked"; failures=$((failures + 1)); fi
check "merge queue: no passing check" 1 env FAKE_CHECK=failure CHECK_RUN_ID=5 bash "$HERE/report.sh" queue
check "merge queue: the newest run is unfinished" 1 env FAKE_CHECK=unfinished CHECK_RUN_ID=5 bash "$HERE/report.sh" queue
check "merge queue: the entry is not in the queue" 1 env MERGE_HEAD_SHA=fff CHECK_RUN_ID=5 bash "$HERE/report.sh" queue
check "merge queue: the branch names another pull request" 1 env MERGE_HEAD_REF=refs/heads/gh-readonly-queue/main/pr-3-abc2 CHECK_RUN_ID=5 bash "$HERE/report.sh" queue
check "merge queue: no pull request in the ref" 1 env MERGE_HEAD_REF=refs/heads/other CHECK_RUN_ID=5 bash "$HERE/report.sh" queue
check "merge queue: the queue cannot be read" 1 env FAKE_FAIL="api graphql" CHECK_RUN_ID=5 bash "$HERE/report.sh" queue

mk_result '[]'
check "clean passes" 0 report
labelled "pre-check: clean" || { echo "FAIL clean label"; failures=$((failures + 1)); }

mk_result '[{"severity":"non-blocking","subject":"code","path":"src/a.ts","title":"t","body":"advisory body","inline":false}]'
check "advisory passes" 0 report
labelled "pre-check: advisory" || { echo "FAIL advisory label"; failures=$((failures + 1)); }
posted_has "advisory body" || { echo "FAIL advisory body in the comment"; failures=$((failures + 1)); }

mk_result '[{"severity":"blocking","subject":"code","path":"src/a.ts","title":"t","body":"blocking body","inline":true,"line":2}]'
check "a blocking finding fails" 1 report
posted_has "blocking body" || { echo "FAIL blocking body in the comment"; failures=$((failures + 1)); }

check "a moved head publishes nothing" 0 env FAKE_HEAD=cccccccccccccccccccccccccccccccccccccccc bash -c "RESULT_FILE='$T/result.json' SCOPE_FILE='$T/scope.json' COVERAGE=full bash '$HERE/report.sh' report"
if grep -q "issues/1/comments -F" "$FAKE_LOG"; then echo "FAIL moved head posted"; failures=$((failures + 1)); fi

mk_result '[]'
mk_result '[]'
check "a push right after the label: the label comes off again" 0 env FAKE_HEAD_AFTER_LABEL=cccccccccccccccccccccccccccccccccccccccc bash -c "RESULT_FILE='$T/result.json' SCOPE_FILE='$T/scope.json' COVERAGE=full bash '$HERE/report.sh' report"
[ "$(grep "labels" "$FAKE_LOG" | tail -1 | grep -c -- "-X DELETE")" = 1 ] || { echo "FAIL stale label left after a push"; failures=$((failures + 1)); }

# A base that moves on with other merges: the diff of the pull request (from
# the merge base to the head) is what was reviewed as long as the merge base
# or, failing that, the patch set is the same.
check "a moved base with the same merge base publishes" 0 env FAKE_BASE=$NEW_BASE bash -c "RESULT_FILE='$T/result.json' SCOPE_FILE='$T/scope.json' COVERAGE=full bash '$HERE/report.sh' report"
labelled "pre-check: clean" || { echo "FAIL same merge base not published"; failures=$((failures + 1)); }
if grep -q "pulls/1/files" "$FAKE_LOG"; then echo "FAIL the patch set was read although the merge base matched"; failures=$((failures + 1)); fi
[ "$(grep -c "compare/" "$FAKE_LOG")" = 1 ] || { echo "FAIL an accepted base was asked about again"; failures=$((failures + 1)); }
check "a moved merge base with the same patches publishes" 0 env FAKE_BASE=$NEW_BASE FAKE_MERGE_BASE=$NEW_BASE bash -c "RESULT_FILE='$T/result.json' SCOPE_FILE='$T/scope.json' COVERAGE=full bash '$HERE/report.sh' report"
labelled "pre-check: clean" || { echo "FAIL same patches not published"; failures=$((failures + 1)); }
check "a moved base that changed the patches fails and does not publish the result" 1 env FAKE_BASE=$NEW_BASE FAKE_MERGE_BASE=$NEW_BASE FAKE_FILES="$OTHER_FILES" bash -c "RESULT_FILE='$T/result.json' SCOPE_FILE='$T/scope.json' COVERAGE=full bash '$HERE/report.sh' report"
posted_has "base branch moved and changed the diff" || { echo "FAIL base moved comment"; failures=$((failures + 1)); }
if labelled "pre-check: clean"; then echo "FAIL a changed diff was published"; failures=$((failures + 1)); fi
check "a moved base whose merge base cannot be read falls back to the patches" 0 env FAKE_BASE=$NEW_BASE FAKE_FAIL="compare/" bash -c "RESULT_FILE='$T/result.json' SCOPE_FILE='$T/scope.json' COVERAGE=full bash '$HERE/report.sh' report"
check "a moved base when GitHub did not list every file fails" 1 env FAKE_BASE=$NEW_BASE FAKE_MERGE_BASE=$NEW_BASE FAKE_CHANGED=2 bash -c "RESULT_FILE='$T/result.json' SCOPE_FILE='$T/scope.json' COVERAGE=full bash '$HERE/report.sh' report"
for count in '""' '"two"' null; do
  check "a moved base with a file count of $count fails" 1 env FAKE_BASE=$NEW_BASE FAKE_MERGE_BASE=$NEW_BASE FAKE_CHANGED="$count" bash -c "RESULT_FILE='$T/result.json' SCOPE_FILE='$T/scope.json' COVERAGE=full bash '$HERE/report.sh' report"
done
check "a moved base with a mode changed at the head fails" 1 env FAKE_BASE=$NEW_BASE FAKE_MERGE_BASE=$NEW_BASE FAKE_TREE="$EXEC_TREE" bash -c "RESULT_FILE='$T/result.json' SCOPE_FILE='$T/scope.json' COVERAGE=full bash '$HERE/report.sh' report"
check "a moved base whose head tree cannot be read fails" 1 env FAKE_BASE=$NEW_BASE FAKE_MERGE_BASE=$NEW_BASE FAKE_FAIL="git/trees" bash -c "RESULT_FILE='$T/result.json' SCOPE_FILE='$T/scope.json' COVERAGE=full bash '$HERE/report.sh' report"

# The screenshots workflow writes its section into the description with its
# own token, which starts no run: that edit does not supersede the review.
# shellcheck disable=SC2016 # Markdown backticks, not an expansion
SECTION=$(printf '\n\n<!-- screenshots:start -->\n## Screenshots\n\nTaken on [`aaaaaaa`](https://github.com/gi-org-pl/x/commit/%s) by [the screenshots workflow](https://github.com/gi-org-pl/x/actions/runs/7) in Chromium, with reduced motion.\n<!-- screenshots:end -->\n' "$HEAD_SHA")
WRAPPED=$(printf '<!-- screenshots:start -->\ntext of the author\n<!-- screenshots:end -->')
check "the screenshots section written during the review does not supersede it" 0 env EVENT_TIME=2026-10-21T10:00:00Z FINGERPRINT="$FP" FAKE_BODY="$SECTION" bash -c "RESULT_FILE='$T/result.json' SCOPE_FILE='$T/scope.json' COVERAGE=full bash '$HERE/report.sh' report"
labelled "pre-check: clean" || { echo "FAIL screenshots edit superseded the review"; failures=$((failures + 1)); }
check "an edit outside the screenshots section still supersedes it" 1 env EVENT_TIME=2026-10-21T10:00:00Z FINGERPRINT="$FP" FAKE_BODY="text$SECTION" bash -c "RESULT_FILE='$T/result.json' SCOPE_FILE='$T/scope.json' COVERAGE=full bash '$HERE/report.sh' report"
check "the author's text between the markers still supersedes it" 1 env EVENT_TIME=2026-10-21T10:00:00Z FINGERPRINT="$FP" FAKE_BODY="$WRAPPED" bash -c "RESULT_FILE='$T/result.json' SCOPE_FILE='$T/scope.json' COVERAGE=full bash '$HERE/report.sh' report"

check "a pull request turned draft meanwhile gets nothing published" 1 env FAKE_DRAFT=true bash -c "RESULT_FILE='$T/result.json' SCOPE_FILE='$T/scope.json' COVERAGE=full bash '$HERE/report.sh' report"
if grep -q "issues/1/comments -F" "$FAKE_LOG"; then echo "FAIL draft run posted"; failures=$((failures + 1)); fi
check "a draft skip still withdraws and comments" 1 env FAKE_DRAFT=true SKIP_REASON="the pull request is a draft." bash "$HERE/report.sh" notchecked
posted_has "not pre-checked" || { echo "FAIL draft skip comment"; failures=$((failures + 1)); }

# "human" passes - a person's approval is the gate - with a warning annotation and the label.
check "an incomplete reading needs a person and passes with a warning" 0 bash -c "RESULT_FILE='$T/result.json' SCOPE_FILE='$T/scope.json' COVERAGE=partial bash '$HERE/report.sh' report"
grep -q "::warning title=Pre-check::Needs a person's review: the reviewer did not read the whole diff." "$T/out" || { echo "FAIL human warning annotation"; failures=$((failures + 1)); }
labelled "pre-check: human review" || { echo "FAIL human label"; failures=$((failures + 1)); }
check "needs a person without a current-head approval rule fails" 1 env FAKE_GATE="" bash -c "RESULT_FILE='$T/result.json' SCOPE_FILE='$T/scope.json' COVERAGE=partial bash '$HERE/report.sh' report"
grep -q "no approval of commit .* and the base branch does not require one" "$T/out" || { echo "FAIL no-gate error"; failures=$((failures + 1)); }
posted_has "The check fails until a person who can write to the repository, other than the author, approves this commit" || { echo "FAIL no-gate comment"; failures=$((failures + 1)); }
check "needs a person when the rules cannot be read fails" 1 env FAKE_FAIL="rules/branches" bash -c "RESULT_FILE='$T/result.json' SCOPE_FILE='$T/scope.json' COVERAGE=partial bash '$HERE/report.sh' report"
posted_has "## Pre-check: ⚠️ needs a person (the reviewer did not read the whole diff)" || { echo "FAIL human headline"; failures=$((failures + 1)); }

mk_result '[{"severity":"non-blocking","subject":"code","path":"src/a.ts","title":"t","body":"password = hunter2hunter2x","inline":false}]'
check "a credential-like output is withheld and needs a person" 0 report
posted_has "the reviewer's output was withheld" || { echo "FAIL withheld headline"; failures=$((failures + 1)); }
if posted_has "hunter2"; then echo "FAIL leaked value published"; failures=$((failures + 1)); fi

echo '{"result":"bogus"}' > "$T/result.json"
check "an invalid result fails" 1 report

check "an unfinished run fails" 1 env REASON=failed bash "$HERE/report.sh" error
posted_has "## Pre-check: ❌ not finished · the reviewer did not complete" || { echo "FAIL error headline"; failures=$((failures + 1)); }

# Same head, newer event: GitHub does not keep the publishers in event order.
# An older run that publishes after the newer one must change nothing and fail.
mk_result '[]'
older="EVENT_TIME=2026-10-21T10:00:00Z FINGERPRINT=$FP RESULT_FILE='$T/result.json' SCOPE_FILE='$T/scope.json' COVERAGE=full bash '$HERE/report.sh' report"
check "the newest event publishes and records its time" 0 env EVENT_TIME=2026-10-21T10:05:00Z FINGERPRINT="$FP" bash -c "RESULT_FILE='$T/result.json' SCOPE_FILE='$T/scope.json' COVERAGE=full bash '$HERE/report.sh' report"
posted_has "gi-pre-check-state event_time=2026-10-21T10:05:00Z fingerprint=$FP head=$HEAD_SHA base=$BASE_SHA outcome=clean merge_base=$MB patches=$PATCHES config=$CONFIG reviewed=$HEAD_SHA findings=[0-9a-f]\{64\} anchor=$HEAD_SHA anchor_merge_base=$MB anchor_config=$CONFIG anchor_fingerprint=$FP -->" || { echo "FAIL state marker"; failures=$((failures + 1)); }
# A complete review leaves the record of its findings as the third line.
sed -n 3p "$FAKE_POSTED" | grep -q "^<!-- gi-pre-check-findings [A-Za-z0-9+/=]* -->$" || { echo "FAIL record line"; failures=$((failures + 1)); }
[ "$(sed -n 1p "$FAKE_POSTED")" = "<!-- gi-pre-check -->" ] || { echo "FAIL marker not first"; failures=$((failures + 1)); }
check "an older publisher after a newer one, same head, same text: superseded" 1 env FAKE_PUBLISHED_TIME=2026-10-21T10:05:00Z bash -c "$older"
if grep -q "comments -F\|comments/.* -F\|labels" "$FAKE_LOG" || [ -e "$FAKE_POSTED" ]; then echo "FAIL superseded run wrote"; failures=$((failures + 1)); fi
check "an older publisher after a description edit, same head: superseded" 1 env FAKE_BODY="new description" bash -c "$older"
if grep -q "labels" "$FAKE_LOG" || [ -e "$FAKE_POSTED" ]; then echo "FAIL edited-description run wrote"; failures=$((failures + 1)); fi
check "a skip of an older draft event after ready for review: superseded" 1 env FINGERPRINT="$(echo '{"body": "", "draft": true}' > "$T/draft.json"; python3 "$HERE/contracts.py" fingerprint "$T/draft.json")" SKIP_REASON="the pull request is a draft." bash "$HERE/report.sh" notchecked
if grep -q "labels" "$FAKE_LOG" || [ -e "$FAKE_POSTED" ]; then echo "FAIL stale skip wrote"; failures=$((failures + 1)); fi
check "an error of an older event after a newer result: superseded" 1 env EVENT_TIME=2026-10-21T10:00:00Z FAKE_PUBLISHED_TIME=2026-10-21T10:05:00Z REASON=failed bash "$HERE/report.sh" error
[ ! -e "$FAKE_POSTED" ] || { echo "FAIL stale error wrote"; failures=$((failures + 1)); }
check "a description changed while the context was gathered: superseded" 1 env EVENT_TIME=2026-10-21T10:00:00Z FINGERPRINT="$(printf 'e%.0s' $(seq 64))" bash -c "RESULT_FILE='$T/result.json' SCOPE_FILE='$T/scope.json' COVERAGE=full bash '$HERE/report.sh' report"
[ ! -e "$FAKE_POSTED" ] || { echo "FAIL gather-time edit wrote"; failures=$((failures + 1)); }
check "the same event re-run publishes again" 0 env FAKE_PUBLISHED_TIME=2026-10-21T10:00:00Z bash -c "$older"
check "a comment from an older event is overwritten" 0 env FAKE_PUBLISHED_TIME=2026-10-21T09:00:00Z bash -c "$older"
posted_has "event_time=2026-10-21T10:00:00Z" || { echo "FAIL newer run did not overwrite"; failures=$((failures + 1)); }

# A review event: no new review, no writes; the check of the head is derived
# again from the stored result and the approvals as they are now.
export RECHECK_SLEEP=0 RECHECK_WAITS=2 CALLER_REF=gi-org-pl/x/.github/workflows/frontend-pre-check.yml@refs/pull/1/merge
recheck() { env "$@" bash "$HERE/report.sh" recheck; }
check "review event: a stored human result without an approval or rule fails" 1 recheck FAKE_GATE="" FAKE_STORED="$HEAD_SHA human $FP $BASE_SHA"
check "review event: a stored human result passes where the rule requires a current-head approval" 0 recheck FAKE_STORED="$HEAD_SHA human $FP $BASE_SHA"
grep -q "::warning title=Pre-check::Needs a person's review" "$T/out" || { echo "FAIL recheck warning"; failures=$((failures + 1)); }
if grep -q -- "-X PATCH\|comments -F\|labels -f\|-X DELETE" "$FAKE_LOG"; then echo "FAIL recheck wrote to the pull request"; failures=$((failures + 1)); fi
check "review event: stored changes stay failing" 1 recheck FAKE_STORED="$HEAD_SHA changes $FP $BASE_SHA"
check "review event: stored clean stays passing" 0 recheck FAKE_STORED="$HEAD_SHA clean $FP $BASE_SHA"
check "review event: a stored skip stays failing" 1 recheck FAKE_STORED="$HEAD_SHA skipped $FP $BASE_SHA"
check "review event: no stored result for the head does not pass" 1 recheck FAKE_STORED="cccccccccccccccccccccccccccccccccccccccc human $FP $BASE_SHA"
check "review event: a comment of an older version (no stored head) does not pass" 1 recheck FAKE_STORED=""
check "review event: an older head never turns green" 1 recheck FAKE_HEAD=cccccccccccccccccccccccccccccccccccccccc FAKE_STORED="$HEAD_SHA clean $FP $BASE_SHA"
check "review event: a moved base does not pass on a result without a merge base" 1 recheck FAKE_BASE=$NEW_BASE FAKE_STORED="$HEAD_SHA clean $FP $BASE_SHA"
check "review event: a moved base with the same merge base passes" 0 recheck FAKE_BASE=$NEW_BASE FAKE_STORED="$HEAD_SHA clean $FP $BASE_SHA $MB $PATCHES $CONFIG $HEAD_SHA"
check "review event: a moved merge base with the same patches passes" 0 recheck FAKE_BASE=$NEW_BASE FAKE_MERGE_BASE=$NEW_BASE FAKE_STORED="$HEAD_SHA clean $FP $BASE_SHA $MB $PATCHES $CONFIG $HEAD_SHA"
check "review event: a moved base that changed the patches does not pass" 1 recheck FAKE_BASE=$NEW_BASE FAKE_MERGE_BASE=$NEW_BASE FAKE_FILES="$OTHER_FILES" FAKE_STORED="$HEAD_SHA clean $FP $BASE_SHA $MB $PATCHES $CONFIG $HEAD_SHA"
check "review event: the screenshots section does not count as a description change" 0 recheck FAKE_BODY="$SECTION" FAKE_STORED="$HEAD_SHA clean $FP $BASE_SHA"
check "review event: a stored result that names no base does not pass" 1 recheck FAKE_STORED="$HEAD_SHA clean $FP none"
check "review event: a changed description does not pass on the old result" 1 recheck FAKE_BODY="edited" FAKE_STORED="$HEAD_SHA clean $FP $BASE_SHA"
check "review event: a pre-check of the head still going is waited for and then decides" 1 recheck FAKE_RUNNING=1 FAKE_STORED="$HEAD_SHA clean $FP $BASE_SHA"
[ "$(grep -c "actions/runs?head_sha=" "$FAKE_LOG")" = 2 ] || { echo "FAIL recheck did not wait"; failures=$((failures + 1)); }
check "review event: the runs cannot be read" 1 recheck FAKE_FAIL="actions/runs" FAKE_STORED="$HEAD_SHA clean $FP $BASE_SHA"
check "review event: an unknown caller workflow" 1 recheck CALLER_REF="" FAKE_STORED="$HEAD_SHA clean $FP $BASE_SHA"
# The approval itself is read by review/approval.py through gh; a Windows
# Python does not run the fake gh, so these run on the Linux runner only.
if [ "$(uname -s | cut -c1-5)" != MINGW ]; then
  approved="[{\"user\": {\"login\": \"maintainer\", \"type\": \"User\"}, \"state\": \"APPROVED\", \"commit_id\": \"$HEAD_SHA\"}]"
  check "review event: an approval of the head by a writer lets a stored human result pass" 0 recheck FAKE_GATE="" FAKE_REVIEWS="$approved" FAKE_STORED="$HEAD_SHA human $FP $BASE_SHA"
  old="[{\"user\": {\"login\": \"maintainer\", \"type\": \"User\"}, \"state\": \"APPROVED\", \"commit_id\": \"$BASE_SHA\"}]"
  check "review event: an approval of an older head does not" 1 recheck FAKE_GATE="" FAKE_REVIEWS="$old" FAKE_STORED="$HEAD_SHA human $FP $BASE_SHA"
  mk_result '[]'
  check "a new result that needs a person passes with an approval of the head" 0 env FAKE_GATE="" FAKE_REVIEWS="$approved" bash -c "RESULT_FILE='$T/result.json' SCOPE_FILE='$T/scope.json' COVERAGE=partial bash '$HERE/report.sh' report"
  posted_has "The check passes: a person who can write to the repository approved this commit" || { echo "FAIL approved comment"; failures=$((failures + 1)); }
fi
check "publish: a review event dispatches to recheck" 0 env GATE=success VERDICT=review ANALYSE=skipped FAKE_STORED="$HEAD_SHA clean $FP $BASE_SHA" bash "$HERE/report.sh" publish

# Carry-over: the gate found the patch set, the description and the review
# settings of this head byte-identical to those of the stored result of an
# older head (gate.py carry_over). No new review: the stored outcome holds for
# this head, the comment says so, and the check ends as that outcome does.
# shellcheck disable=SC2016 # Markdown backticks, not an expansion
STORED_COMMENT=$(printf '<!-- gi-pre-check -->\n<!-- gi-pre-check-state event_time=2026-10-21T09:00:00Z fingerprint=%s head=%s base=%s outcome=clean merge_base=%s patches=%s config=%s reviewed=%s -->\n## Pre-check: ✅ clean · no findings\n\nStored summary.\n\n<sub>AI pre-check of `ccccccc`</sub>' "$FP" "$OLD_HEAD" "$BASE_SHA" "$MB" "$PATCHES" "$CONFIG" "$OLD_HEAD")
carry() { # outcome, then env assignments
  local stored_outcome="$1"
  shift
  env EVENT_TIME=2026-10-21T10:00:00Z FINGERPRINT="$FP" CARRY_PATCHES="$PATCHES" CARRY_BASE="$BASE_SHA" FAKE_COMMENT_ID=42 \
    FAKE_COMMENT="$STORED_COMMENT" FAKE_STORED="$OLD_HEAD $stored_outcome $FP $BASE_SHA $MB $PATCHES $CONFIG $OLD_HEAD" "$@" bash "$HERE/report.sh" carry
}
check "carry: a stored clean result passes on the new head" 0 carry clean
posted_has "gi-pre-check-state event_time=2026-10-21T10:00:00Z fingerprint=$FP head=$HEAD_SHA base=$BASE_SHA outcome=clean merge_base=$MB patches=$PATCHES config=$CONFIG reviewed=$OLD_HEAD findings=none -->" || { echo "FAIL carried state line"; failures=$((failures + 1)); }
posted_has "Carried over to \`aaaaaaa\` without a new review" || { echo "FAIL carried note"; failures=$((failures + 1)); }
posted_has "Stored summary." || { echo "FAIL carried comment lost its content"; failures=$((failures + 1)); }
[ "$(grep -c "gi-pre-check-state" "$FAKE_POSTED")" = 1 ] || { echo "FAIL carried comment has two state lines"; failures=$((failures + 1)); }
grep -q "issues/comments/42 -F" "$FAKE_LOG" || { echo "FAIL carried comment not updated in place"; failures=$((failures + 1)); }
labelled "pre-check: clean" || { echo "FAIL carried label"; failures=$((failures + 1)); }
check "carry: stored changes stay failing" 1 carry changes
labelled "pre-check: changes" || { echo "FAIL carried changes label"; failures=$((failures + 1)); }
check "carry: stored advisory passes" 0 carry advisory
check "carry: stored human passes where the rule requires a current-head approval" 0 carry human
check "carry: stored human fails without an approval of the new head or a rule" 1 carry human FAKE_GATE=""
check "carry: a stored result that decided nothing is not carried over" 1 carry invalid
[ ! -e "$FAKE_POSTED" ] || { echo "FAIL invalid carried"; failures=$((failures + 1)); }
check "carry: a stored result that changed after the gate is not carried over" 1 carry clean CARRY_PATCHES=ffffffffffffffffffffffffffffffffffffffffffffffffffffffffffffffff
[ ! -e "$FAKE_POSTED" ] || { echo "FAIL changed stored result carried"; failures=$((failures + 1)); }
check "carry: other review settings since the gate are not carried over" 1 carry clean CONFIG=8888888888888888888888888888888888888888888888888888888888888888
check "carry: a description edited after the gate is superseded" 1 carry clean FAKE_BODY="edited"
[ ! -e "$FAKE_POSTED" ] || { echo "FAIL superseded carry wrote"; failures=$((failures + 1)); }
check "carry: a base that moved after the gate and changed the patches is not carried over" 1 carry clean FAKE_BASE=$NEW_BASE FAKE_MERGE_BASE=$NEW_BASE FAKE_FILES="$OTHER_FILES"
[ ! -e "$FAKE_POSTED" ] || { echo "FAIL changed diff carried"; failures=$((failures + 1)); }
check "carry: a base that moved after the gate with the same patches is carried over" 0 carry clean FAKE_BASE=$NEW_BASE FAKE_MERGE_BASE=$NEW_BASE
check "carry: a pull request that moved on publishes nothing" 0 carry clean FAKE_HEAD=$OLD_HEAD
[ ! -e "$FAKE_POSTED" ] || { echo "FAIL moved head carried"; failures=$((failures + 1)); }
check "carry: an incomplete reading of the gate is not carried over" 1 carry clean CARRY_BASE=""
check "carry: \"Re-run failed jobs\" of a carried-over result does not pass again" 1 carry clean GITHUB_RUN_ATTEMPT=2
grep -q 'Use "Re-run all jobs"' "$T/out" || { echo "FAIL re-run hint"; failures=$((failures + 1)); }
[ ! -e "$FAKE_POSTED" ] || { echo "FAIL a re-run carried over"; failures=$((failures + 1)); }
check "carry: a mode changed at the head after the gate is not carried over" 1 carry clean FAKE_BASE=$NEW_BASE FAKE_MERGE_BASE=$NEW_BASE FAKE_TREE="$EXEC_TREE"
check "carry: a Pre-check comment that cannot be read is not carried over" 1 carry clean FAKE_FAIL="api --paginate repos/gi-org-pl/x/issues/1/comments?per_page=100"
check "carry: a Pre-check comment someone else edited is not carried over" 1 carry clean FAKE_EDITOR='{"__typename":"User","login":"writer"}'
[ ! -e "$FAKE_POSTED" ] || { echo "FAIL carried an edited comment"; failures=$((failures + 1)); }
check "publish: a carry-over dispatches" 0 env GATE=success VERDICT=carry ANALYSE=skipped EVENT_TIME=2026-10-21T10:00:00Z FINGERPRINT="$FP" CARRY_PATCHES="$PATCHES" CARRY_BASE="$BASE_SHA" FAKE_COMMENT_ID=42 FAKE_COMMENT="$STORED_COMMENT" FAKE_STORED="$OLD_HEAD clean $FP $BASE_SHA $MB $PATCHES $CONFIG $OLD_HEAD" bash "$HERE/report.sh" publish

# Incremental review: the result of the changes since OLD_HEAD is combined
# with the findings of the stored result of OLD_HEAD, read back from the record
# in the Pre-check comment - only while that is still the result the review
# was built on.
echo '{"complete": true, "findings": [{"id": "0123456789abcdef", "severity": "blocking", "path": "src/a.ts", "line": 2, "side": "RIGHT", "title": "old bug", "body": "b", "inline": false}]}' > "$T/earlier-evaluation.json"
read -r RECORD_HASH RECORD_PAYLOAD < <(python3 "$HERE/contracts.py" record "$T/earlier-evaluation.json" | tr -d '\r')
RECORD_LINE="<!-- gi-pre-check-findings $RECORD_PAYLOAD -->"
jq --arg since "$OLD_HEAD" --arg record "$RECORD_HASH" '.review = {mode: "incremental", since: $since, reason: "", record: $record, description_changed: false, lines: 3, files: ["src/a.ts"], whole: [], earlier: 1, changed: ["src/a.ts"]}' "$T/scope.json" > "$T/inc-scope.json"
incremental() { # env assignments
  env FAKE_STORED="$OLD_HEAD changes $FP $BASE_SHA $MB $PATCHES $CONFIG $OLD_HEAD $RECORD_HASH" FAKE_RECORD="$RECORD_LINE" EVENT_TIME=2026-10-21T10:00:00Z "$@" \
    bash -c "RESULT_FILE='$T/result.json' SCOPE_FILE='$T/inc-scope.json' COVERAGE=full bash '$HERE/report.sh' report"
}
mk_result '[]'
check "incremental: an earlier blocking finding not reported fixed keeps the check red" 1 incremental
# shellcheck disable=SC2016 # Markdown backticks, not an expansion
posted_has 'Reviewed the changes since `ccccccc`' || { echo "FAIL incremental mode line"; failures=$((failures + 1)); }
posted_has "Carried forward from an earlier review" || { echo "FAIL earlier finding not carried forward"; failures=$((failures + 1)); }
labelled "pre-check: changes" || { echo "FAIL incremental changes label"; failures=$((failures + 1)); }
posted_has "reviewed=$HEAD_SHA findings=[0-9a-f]\{64\} anchor=$HEAD_SHA " || { echo "FAIL incremental result left no record"; failures=$((failures + 1)); }
sed -n 3p "$FAKE_POSTED" | grep -q "^<!-- gi-pre-check-findings " || { echo "FAIL incremental record line"; failures=$((failures + 1)); }
mk_result '[]' '[{"id":"0123456789abcdef","status":"fixed"}]'
check "incremental: an earlier finding reported fixed is gone, and the result passes" 0 incremental
labelled "pre-check: clean" || { echo "FAIL fixed earlier finding still counted"; failures=$((failures + 1)); }
# shellcheck disable=SC2016 # Markdown backticks, not an expansion
posted_has 'Fixed since `ccccccc` (1)' || { echo "FAIL fixed list"; failures=$((failures + 1)); }
mk_result '[{"severity":"non-blocking","subject":"code","path":"src/a.ts","title":"old bug, moved","body":"b","inline":false,"earlier_id":"0123456789abcdef"}]'
check "incremental: an earlier blocking finding given again as minor still blocks" 1 incremental
mk_result '[]' '[{"id":"0123456789abcdef","status":"fixed"}]'
check "incremental: a stored result of another head publishes nothing" 1 incremental FAKE_STORED="$HEAD_SHA clean $FP $BASE_SHA $MB $PATCHES $CONFIG $HEAD_SHA $RECORD_HASH"
[ ! -e "$FAKE_POSTED" ] || { echo "FAIL published over another stored result"; failures=$((failures + 1)); }
if grep -q "labels -f" "$FAKE_LOG"; then echo "FAIL labelled over another stored result"; failures=$((failures + 1)); fi
check "incremental: another record publishes nothing" 1 incremental FAKE_RECORD="<!-- gi-pre-check-findings QUJD -->"
[ ! -e "$FAKE_POSTED" ] || { echo "FAIL published with another record"; failures=$((failures + 1)); }
check "incremental: a stored result without a record publishes nothing" 1 incremental FAKE_STORED="$OLD_HEAD changes $FP $BASE_SHA $MB $PATCHES $CONFIG $OLD_HEAD none"
check "incremental: an unreadable Pre-check comment publishes nothing" 1 incremental FAKE_FAIL="issues/1/comments?per_page=100"
[ ! -e "$FAKE_POSTED" ] || { echo "FAIL published without the stored result"; failures=$((failures + 1)); }

# A finding about the description (gi-org-pl/mypolitics-app#598): the earlier
# review raised "CI workflow change not requested by a linked issue" on the
# workflow file; the author linked an issue in the description, and the run
# on the same head reviewed an empty increment with the changed description.
echo '{"complete": true, "findings": [{"id": "00112233445566ff", "severity": "blocking", "subject": "description", "path": ".github/workflows/frontend-pre-check.yml", "side": "RIGHT", "title": "CI workflow change not requested by a linked issue", "body": "b", "inline": false}]}' > "$T/ci-evaluation.json"
read -r CI_HASH CI_PAYLOAD < <(python3 "$HERE/contracts.py" record "$T/ci-evaluation.json" | tr -d '
')
jq --arg since "$HEAD_SHA" --arg record "$CI_HASH" '.review = {mode: "incremental", since: $since, reason: "", record: $record, description_changed: true, lines: 0, files: [], whole: [], earlier: 1, changed: []}' "$T/scope.json" > "$T/ci-scope.json"
described() { # env assignments
  env FAKE_STORED="$HEAD_SHA changes $(printf '5%.0s' $(seq 64)) $BASE_SHA $MB $PATCHES $CONFIG $HEAD_SHA $CI_HASH" FAKE_RECORD="<!-- gi-pre-check-findings $CI_PAYLOAD -->"     EVENT_TIME=2026-10-21T10:00:00Z "$@" bash -c "RESULT_FILE='$T/result.json' SCOPE_FILE='$T/ci-scope.json' COVERAGE=full bash '$HERE/report.sh' report"
}
mk_result '[]' '[{"id":"00112233445566ff","status":"fixed"}]'
check "description: a finding about it is fixed by an edit of the description alone (#598)" 0 described
labelled "pre-check: clean" || { echo "FAIL description finding still counted"; failures=$((failures + 1)); }
# shellcheck disable=SC2016 # Markdown backticks, not an expansion
posted_has 'Fixed since `aaaaaaa` (1)' || { echo "FAIL description finding not listed as fixed"; failures=$((failures + 1)); }
posted_has "0 changed line(s) in 0 file(s)" || { echo "FAIL empty increment not reviewed"; failures=$((failures + 1)); }
mk_result '[]'
check "description: not reported fixed, it still blocks" 1 described
labelled "pre-check: changes" || { echo "FAIL open description finding dropped"; failures=$((failures + 1)); }
# The abuse case: the reviewer of the later run is made to call the earlier
# code finding a description finding and to report it fixed, and only the
# description changed. The subject it was first raised with decides.
jq '.review.changed = [] | .review.description_changed = true | .review.lines = 0 | .review.files = []' "$T/inc-scope.json" > "$T/inc-desc-scope.json"
described_only() { # env assignments
  env FAKE_STORED="$OLD_HEAD changes $FP $BASE_SHA $MB $PATCHES $CONFIG $OLD_HEAD $RECORD_HASH" FAKE_RECORD="$RECORD_LINE" EVENT_TIME=2026-10-21T10:00:00Z "$@"     bash -c "RESULT_FILE='$T/result.json' SCOPE_FILE='$T/inc-desc-scope.json' COVERAGE=full bash '$HERE/report.sh' report"
}
mk_result '[{"severity":"non-blocking","subject":"description","path":"pr.md","title":"old bug","body":"b","inline":false,"earlier_id":"0123456789abcdef"}]' '[{"id":"0123456789abcdef","status":"fixed"}]'
check "description: a code finding relabelled as one is not dropped by a description edit" 1 described_only
labelled "pre-check: changes" || { echo "FAIL relabelled code finding dropped"; failures=$((failures + 1)); }
if posted_has "Fixed since"; then echo "FAIL relabelled code finding listed as fixed"; failures=$((failures + 1)); fi
mk_result '[]' '[{"id":"0123456789abcdef","status":"fixed"}]'
check "description: a code finding reported fixed after a description edit alone still blocks" 1 described_only

# shellcheck disable=SC2016 # Markdown backticks, not an expansion
STORED_WITH_RECORD=$(printf '%s\n' "$STORED_COMMENT" | sed "2a\\
$RECORD_LINE")
check "carry: the record of the findings goes with the carried-over result" 0 env EVENT_TIME=2026-10-21T10:00:00Z FINGERPRINT="$FP" CARRY_PATCHES="$PATCHES" CARRY_BASE="$BASE_SHA" FAKE_COMMENT_ID=42 \
  FAKE_COMMENT="$STORED_WITH_RECORD" FAKE_STORED="$OLD_HEAD clean $FP $BASE_SHA $MB $PATCHES $CONFIG $OLD_HEAD $RECORD_HASH" bash "$HERE/report.sh" carry
# Re-anchored to the carried head.
posted_has "reviewed=$OLD_HEAD findings=$RECORD_HASH anchor=$HEAD_SHA anchor_merge_base=$MB anchor_config=$CONFIG anchor_fingerprint=$FP -->" || { echo "FAIL carried findings fingerprint"; failures=$((failures + 1)); }
[ "$(sed -n 3p "$FAKE_POSTED")" = "$RECORD_LINE" ] || { echo "FAIL carried record line"; failures=$((failures + 1)); }
[ "$(grep -c "gi-pre-check-findings" "$FAKE_POSTED")" = 1 ] || { echo "FAIL carried comment has two records"; failures=$((failures + 1)); }
check "carry: a record that does not match is dropped" 0 env EVENT_TIME=2026-10-21T10:00:00Z FINGERPRINT="$FP" CARRY_PATCHES="$PATCHES" CARRY_BASE="$BASE_SHA" FAKE_COMMENT_ID=42 \
  FAKE_COMMENT="$STORED_WITH_RECORD" FAKE_STORED="$OLD_HEAD clean $FP $BASE_SHA $MB $PATCHES $CONFIG $OLD_HEAD $(printf '7%.0s' $(seq 64))" bash "$HERE/report.sh" carry
posted_has "reviewed=$OLD_HEAD findings=none -->" || { echo "FAIL mismatching record carried"; failures=$((failures + 1)); }

# A run that ends without a result keeps the anchor - the last complete
# review and the record of its findings - so that the next push still builds
# on it; its own outcome stays one that fails and is never built on as such.
COMPLETE="$OLD_HEAD changes $FP $BASE_SHA $MB $PATCHES $CONFIG $OLD_HEAD $RECORD_HASH"
kept_anchor() { # what the run must have written
  posted_has "outcome=$1 .* findings=$RECORD_HASH anchor=$OLD_HEAD anchor_merge_base=$MB anchor_config=$CONFIG anchor_fingerprint=$FP -->" \
    && [ "$(sed -n 3p "$FAKE_POSTED")" = "$RECORD_LINE" ]
}
check "no result: an unfinished run keeps the anchor and fails" 1 env EVENT_TIME=2026-10-21T10:00:00Z FAKE_STORED="$COMPLETE" FAKE_RECORD="$RECORD_LINE" REASON=failed bash "$HERE/report.sh" error
kept_anchor invalid || { echo "FAIL unfinished run lost the anchor"; failures=$((failures + 1)); }
posted_has "## Pre-check: ❌ not finished" || { echo "FAIL unfinished headline"; failures=$((failures + 1)); }
if labelled "pre-check:"; then echo "FAIL unfinished run labelled"; failures=$((failures + 1)); fi
check "no result: a skipped run keeps the anchor and fails" 1 env EVENT_TIME=2026-10-21T10:00:00Z FAKE_STORED="$COMPLETE" FAKE_RECORD="$RECORD_LINE" SKIP_REASON="the pull request is a draft." bash "$HERE/report.sh" notchecked
kept_anchor skipped || { echo "FAIL skipped run lost the anchor"; failures=$((failures + 1)); }
check "no result: the next run without a result keeps it again" 1 env EVENT_TIME=2026-10-21T10:00:00Z FAKE_STORED="$HEAD_SHA invalid $FP $BASE_SHA $MB $PATCHES $CONFIG $HEAD_SHA $RECORD_HASH $OLD_HEAD" FAKE_RECORD="$RECORD_LINE" REASON=failed bash "$HERE/report.sh" error
kept_anchor invalid || { echo "FAIL second run without a result lost the anchor"; failures=$((failures + 1)); }
check "no result: a record that does not match is not kept" 1 env EVENT_TIME=2026-10-21T10:00:00Z FAKE_STORED="$COMPLETE" FAKE_RECORD="<!-- gi-pre-check-findings QUJD -->" REASON=failed bash "$HERE/report.sh" error
posted_has "findings=none -->" || { echo "FAIL mismatching record kept"; failures=$((failures + 1)); }
if posted_has "gi-pre-check-findings"; then echo "FAIL mismatching record line kept"; failures=$((failures + 1)); fi
check "no result: without a complete review before there is nothing to keep" 1 env EVENT_TIME=2026-10-21T10:00:00Z FAKE_STORED="$OLD_HEAD clean $FP $BASE_SHA $MB $PATCHES $CONFIG $OLD_HEAD none" REASON=failed bash "$HERE/report.sh" error
posted_has "findings=none -->" || { echo "FAIL anchor without a record"; failures=$((failures + 1)); }
check "no result: a moved base that changed the diff keeps the earlier anchor, not this run's result" 1 env EVENT_TIME=2026-10-21T10:00:00Z FAKE_STORED="$COMPLETE" FAKE_RECORD="$RECORD_LINE" FAKE_BASE=$NEW_BASE FAKE_MERGE_BASE=$NEW_BASE FAKE_FILES="$OTHER_FILES" bash -c "RESULT_FILE='$T/result.json' SCOPE_FILE='$T/scope.json' COVERAGE=full bash '$HERE/report.sh' report"
kept_anchor invalid || { echo "FAIL not-current run did not keep the earlier anchor"; failures=$((failures + 1)); }
check "no result: a review event does not pass on a kept anchor" 1 recheck FAKE_STORED="$HEAD_SHA invalid $FP $BASE_SHA $MB $PATCHES $CONFIG $HEAD_SHA $RECORD_HASH $OLD_HEAD"
check "no result: a carry-over of it is refused" 1 env EVENT_TIME=2026-10-21T10:00:00Z FINGERPRINT="$FP" CARRY_PATCHES="$PATCHES" CARRY_BASE="$BASE_SHA" FAKE_COMMENT_ID=42 \
  FAKE_COMMENT="$STORED_WITH_RECORD" FAKE_STORED="$OLD_HEAD invalid $FP $BASE_SHA $MB $PATCHES $CONFIG $OLD_HEAD $RECORD_HASH" bash "$HERE/report.sh" carry
[ ! -e "$FAKE_POSTED" ] || { echo "FAIL carried a run without a result"; failures=$((failures + 1)); }
mk_result '[]' '[{"id":"0123456789abcdef","status":"fixed"}]'
check "no result: the next incremental review builds on the kept anchor" 0 incremental FAKE_STORED="$HEAD_SHA invalid $FP $BASE_SHA $MB $PATCHES $CONFIG $HEAD_SHA $RECORD_HASH $OLD_HEAD"
posted_has "outcome=clean .* anchor=$HEAD_SHA " || { echo "FAIL review after a kept anchor"; failures=$((failures + 1)); }

# A Pre-check comment someone else edited is not trusted (context/stored.py):
# a writer could forge a passing outcome, an anchor or an empty record there.
WRITER='{"__typename":"User","login":"writer"}'
check "edited: a forged stored outcome never passes a review event" 1 recheck FAKE_EDITOR="$WRITER" FAKE_STORED="$HEAD_SHA clean $FP $BASE_SHA"
check "edited: the same comment from the workflow alone passes" 0 recheck FAKE_STORED="$HEAD_SHA clean $FP $BASE_SHA"
check "edited: an unknown editor counts as edited" 1 recheck FAKE_EDITOR=null FAKE_STORED="$HEAD_SHA clean $FP $BASE_SHA"
mk_result '[]' '[{"id":"0123456789abcdef","status":"fixed"}]'
check "edited: an incremental review on an edited comment publishes nothing" 1 incremental FAKE_EDITOR="$WRITER"
[ ! -e "$FAKE_POSTED" ] || { echo "FAIL published on an edited comment"; failures=$((failures + 1)); }
check "edited: a run without a result keeps no anchor from it, and retires it" 1 env EVENT_TIME=2026-10-21T10:00:00Z FAKE_COMMENT_ID=42 FAKE_EDITOR="$WRITER" FAKE_STORED="$COMPLETE" FAKE_RECORD="$RECORD_LINE" REASON=failed bash "$HERE/report.sh" error
posted_has "findings=none -->" || { echo "FAIL anchor kept from an edited comment"; failures=$((failures + 1)); }
grep -q -- "-X PATCH repos/gi-org-pl/x/issues/comments/42" "$FAKE_LOG" || { echo "FAIL edited comment not retired"; failures=$((failures + 1)); }
grep -q "api repos/gi-org-pl/x/issues/1/comments -F" "$FAKE_LOG" || { echo "FAIL no new comment after retiring"; failures=$((failures + 1)); }
mk_result '[]'
check "edited: a new result goes into a new comment" 0 env FAKE_COMMENT_ID=42 FAKE_EDITOR="$WRITER" FAKE_STORED="$COMPLETE" bash -c "RESULT_FILE='$T/result.json' SCOPE_FILE='$T/scope.json' COVERAGE=full bash '$HERE/report.sh' report"
grep -q "api repos/gi-org-pl/x/issues/1/comments -F" "$FAKE_LOG" || { echo "FAIL result written into an edited comment"; failures=$((failures + 1)); }
check "edited: the workflow's own comment is updated in place" 0 env FAKE_COMMENT_ID=42 FAKE_STORED="$COMPLETE" bash -c "RESULT_FILE='$T/result.json' SCOPE_FILE='$T/scope.json' COVERAGE=full bash '$HERE/report.sh' report"
if grep -q "api repos/gi-org-pl/x/issues/1/comments -F" "$FAKE_LOG"; then echo "FAIL a trusted comment was replaced"; failures=$((failures + 1)); fi
# Two marker comments (a retirement that could not be written): the newest is
# the Pre-check comment; every other one is retired.
STALE=$(printf '%s\n%s\n%s' "<!-- gi-pre-check -->" "<!-- gi-pre-check-state event_time=2026-10-20T10:00:00Z fingerprint=$FP head=$HEAD_SHA base=$BASE_SHA outcome=changes -->" "## Pre-check: stale")
check "two comments: the newest one's stored result counts, not the older one" 0 recheck FAKE_OLDER="$STALE" FAKE_STORED="$HEAD_SHA clean $FP $BASE_SHA"
check "two comments: an edited newest one is not replaced by an older one" 1 recheck FAKE_OLDER="$STALE" FAKE_EDITOR="$WRITER" FAKE_STORED="$HEAD_SHA clean $FP $BASE_SHA"
check "two comments: the result updates the newest and retires the older" 0 env FAKE_OLDER="$STALE" FAKE_STORED="$COMPLETE" bash -c "RESULT_FILE='$T/result.json' SCOPE_FILE='$T/scope.json' COVERAGE=full bash '$HERE/report.sh' report"
grep -q -- "-X PATCH repos/gi-org-pl/x/issues/comments/41" "$FAKE_LOG" || { echo "FAIL older comment not retired"; failures=$((failures + 1)); }
grep -q -- "-X PATCH repos/gi-org-pl/x/issues/comments/42" "$FAKE_LOG" || { echo "FAIL newest comment not updated"; failures=$((failures + 1)); }
if grep -q "api repos/gi-org-pl/x/issues/1/comments -F" "$FAKE_LOG"; then echo "FAIL a third comment was created"; failures=$((failures + 1)); fi
check "two comments: an edited older one is retired too" 0 env FAKE_OLDER="$STALE" FAKE_EDITOR_OLDER="$WRITER" FAKE_STORED="$COMPLETE" bash -c "RESULT_FILE='$T/result.json' SCOPE_FILE='$T/scope.json' COVERAGE=full bash '$HERE/report.sh' report"
grep -q -- "-X PATCH repos/gi-org-pl/x/issues/comments/41" "$FAKE_LOG" || { echo "FAIL edited older comment not retired"; failures=$((failures + 1)); }
grep -q -- "-X PATCH repos/gi-org-pl/x/issues/comments/42" "$FAKE_LOG" || { echo "FAIL trusted newest comment not updated"; failures=$((failures + 1)); }
check "two comments: both edited, both retired and a new one written" 0 env FAKE_OLDER="$STALE" FAKE_EDITOR_OLDER="$WRITER" FAKE_EDITOR="$WRITER" FAKE_STORED="$COMPLETE" bash -c "RESULT_FILE='$T/result.json' SCOPE_FILE='$T/scope.json' COVERAGE=full bash '$HERE/report.sh' report"
[ "$(grep -c -- "-X PATCH repos/gi-org-pl/x/issues/comments/4[12] " "$FAKE_LOG")" = 2 ] || { echo "FAIL edited comments not both retired"; failures=$((failures + 1)); }
grep -q "api repos/gi-org-pl/x/issues/1/comments -F" "$FAKE_LOG" || { echo "FAIL no new comment after retiring both"; failures=$((failures + 1)); }

# The inline threads of fixed findings: only the workflow's own threads of a
# finding in the fixed set that nobody else replied to (review/resolve.py, run
# by a Linux Python only: a Windows Python does not run the fake gh).
if [ "$(uname -s | cut -c1-5)" != MINGW ]; then
  bot='{"author":{"__typename":"Bot","login":"github-actions"},"body":"x <!-- gi-pre-check-finding 0123456789abcdef -->"}'
  person='{"author":{"__typename":"User","login":"someone"},"body":"I do not think so."}'
  FAKE_THREADS=$(printf '{"data":{"repository":{"pullRequest":{"reviewThreads":{"pageInfo":{"hasNextPage":false,"endCursor":null},"nodes":[%s,%s]}}}}}' \
    "{\"id\":\"T_bot\",\"isResolved\":false,\"comments\":{\"pageInfo\":{\"hasNextPage\":false},\"nodes\":[$bot]}}" \
    "{\"id\":\"T_replied\",\"isResolved\":false,\"comments\":{\"pageInfo\":{\"hasNextPage\":false},\"nodes\":[$bot,$person]}}")
  export FAKE_THREADS
  mk_result '[]' '[{"id":"0123456789abcdef","status":"fixed"}]'
  check "fixed: the workflow's own thread of the fixed finding is resolved" 0 incremental
  grep -q "resolveReviewThread.*thread=T_bot\|thread=T_bot.*resolveReviewThread" "$FAKE_LOG" || { echo "FAIL thread of the fixed finding not resolved"; failures=$((failures + 1)); }
  if grep -q "thread=T_replied" "$FAKE_LOG"; then echo "FAIL a thread with a reply was resolved"; failures=$((failures + 1)); fi
  mk_result '[]'
  check "fixed: nothing is resolved while the finding is open" 1 incremental
  if grep -q "resolveReviewThread" "$FAKE_LOG"; then echo "FAIL resolved an open finding's thread"; failures=$((failures + 1)); fi
  mk_result '[]' '[{"id":"0123456789abcdef","status":"fixed"}]'
  check "fixed: a failure to resolve does not change the check" 0 incremental FAKE_FAIL="resolveReviewThread"
  unset FAKE_THREADS
fi

# The review job's dispatch (report.sh publish) for every way the gate and the
# analysis can end.
mk_result '[]'
RJ=$(cat "$T/result.json")
SJ=$(cat "$T/scope.json")
check "publish: a superseded gate does not pass" 1 env GATE=cancelled bash "$HERE/report.sh" publish
check "publish: a failed gate fails" 1 env GATE=failure bash "$HERE/report.sh" publish
check "publish: a skip fails" 1 env GATE=success VERDICT=skip GATE_REASON="the pull request is a draft." bash "$HERE/report.sh" publish
check "publish: a blocked run fails" 1 env GATE=success VERDICT=block GATE_REASON="limit." bash "$HERE/report.sh" publish
check "publish: an unknown verdict fails" 1 env GATE=success VERDICT=other bash "$HERE/report.sh" publish
check "publish: a merge queue entry dispatches" 0 env GATE=success VERDICT=queue CHECK_RUN_ID=5 bash "$HERE/report.sh" publish
check "publish: a superseded analysis does not pass" 1 env GATE=success VERDICT=run ANALYSE=cancelled bash "$HERE/report.sh" publish
check "publish: a failed analysis fails" 1 env GATE=success VERDICT=run ANALYSE=failure ABORT=failed bash "$HERE/report.sh" publish
mkdir -p "$T/artifact" "$T/empty"
printf '%s' "$RJ" > "$T/artifact/result.json"
printf '%s' "$SJ" > "$T/artifact/scope.json"
printf '%s' "$SJ" > "$T/empty/scope.json"
check "publish: a clean analysis passes" 0 env GATE=success VERDICT=run ANALYSE=success RESULT_DIR="$T/artifact" COVERAGE=full bash "$HERE/report.sh" publish
check "publish: a missing result fails" 1 env GATE=success VERDICT=run ANALYSE=success RESULT_DIR="$T/empty" bash "$HERE/report.sh" publish
printf '%s' '{"withheld": true}' > "$T/artifact/result.json"
check "publish: a result withheld in the analyse job needs a person" 0 env GATE=success VERDICT=run ANALYSE=success RESULT_DIR="$T/artifact" COVERAGE=full bash "$HERE/report.sh" publish
posted_has "withheld" || { echo "FAIL withheld comment"; failures=$((failures + 1)); }
check "an API failure while publishing fails" 1 env FAKE_FAIL="api repos/gi-org-pl/x/pulls/1" bash -c "RESULT_FILE='$T/result.json' SCOPE_FILE='$T/scope.json' COVERAGE=full bash '$HERE/report.sh' report"

if (( failures )); then
  echo "$failures failure(s)"
  exit 1
fi
echo "all report.sh checks passed"
