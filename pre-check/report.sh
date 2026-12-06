#!/usr/bin/env bash
# Publishes the pre-check on the pull request: the one "Pre-check" comment
# (found again by its hidden marker), the inline comments, the label and the
# exit status of the required job. Bash because this part is GitHub I/O only;
# every decision comes from review/evaluate.py, the presentation from
# review/render.py, the outcome states, labels and exit codes from
# contracts.py. Nothing the reviewer wrote is echoed into workflow commands or
# logs.
#
# The exit status is the contract of the required check:
# `contracts.py passes OUTCOME` - 0 only for clean, advisory and queued.
#
# Usage: report.sh publish | start | notchecked | queue | report | error | recheck | carry
#   publish     the review job: dispatches to one of the modes below
#   start       create the labels if missing and take them off before a review
#   notchecked  outcome "skipped" (SKIP_REASON): labels off, the comment says
#               so, exit 1 (it keeps the anchor of the stored comment, see
#               keep_anchor; so do "error" and a result that is not current)
#   queue       merge_group: outcome "queued" if every pull request in the entry
#               - the one its branch names and every entry ahead of it in
#               the queue (review/merge_group.py) - passed this check on its
#               current head (MERGE_HEAD_REF, MERGE_HEAD_SHA, MERGE_BASE_REF,
#               CHECK_RUN_ID), otherwise "human"
#   report      evaluate, render and publish RESULT_FILE with SCOPE_FILE; an
#               incremental review (scope "review") is combined with the
#               findings of the earlier review, read back from the Pre-check
#               comment and checked to be the ones it was built on
#   error       outcome "invalid" (REASON is a fixed code), exit 1
#   recheck     pull_request_review: no new review and no writes; the check
#               of the current head is derived again from the outcome the
#               Pre-check comment stores for that head, with the approvals as
#               they are now (see human_gate). A pre-check run of the head
#               that is still going is waited for first (CALLER_REF names the
#               caller workflow); still going, or no stored outcome: fails.
#   carry       the gate found the patch set, the description and the review
#               settings byte-identical to those of the stored result
#               (gate.py carry_over): no new review; the stored outcome is
#               carried over to this head, checked again against the pull
#               request as it is now, and the Pre-check comment says so.
#
# Environment: REPO, PR_NUMBER, HEAD_SHA, BASE_SHA, GH_TOKEN, RUN_URL, MODEL,
# WORKFLOW_SHA, RESULT_FILE, SCOPE_FILE, COVERAGE, USAGE_JSON, TOOLS_USED,
# REASON, SKIP_REASON, MERGE_HEAD_REF, MERGE_HEAD_SHA, MERGE_BASE_REF,
# CHECK_RUN_ID, FINGERPRINT (the gate's,
# see contracts.fingerprint), EVENT_TIME (updated_at of the pull request in
# the event that started the run), CONFIG (the gate's fingerprint of the
# review settings, contracts.config_fingerprint), CARRY_PATCHES and
# CARRY_BASE (for carry: the patch set and the base the gate compared).
set -euo pipefail

: "${REPO:?}"
MODE="${1:?usage: report.sh publish|start|notchecked|queue|report|error}"
HERE=$(cd "$(dirname "$0")" && pwd)
CONTRACTS="$HERE/contracts.py"
STORED="$HERE/context/stored.py"
MARKER="<!-- gi-pre-check -->"
# The second line of the Pre-check comment records which event it answers.
STATE="gi-pre-check-state"
[[ "${EVENT_TIME:-}" =~ ^[0-9]{4}-[0-9]{2}-[0-9]{2}T[0-9]{2}:[0-9]{2}:[0-9]{2}Z$ ]] || EVENT_TIME=""
[[ "${FINGERPRINT:-}" =~ ^[0-9a-f]{64}$ ]] || FINGERPRINT=""
[[ "${CONFIG:-}" =~ ^[0-9a-f]{64}$ ]] || CONFIG=""
# The anchor the comment stores (contracts.STATE_RE): set only by this script,
# from a complete review, or kept from the stored comment.
FINDINGS="" RECORD="" ANCHOR="" ANCHOR_MERGE_BASE="" ANCHOR_CONFIG="" ANCHOR_FINGERPRINT=""

finish() { # outcome: exit with the status the contract gives it
  if python3 "$CONTRACTS" passes "$1"; then exit 0; fi
  exit 1
}

remove_labels() {
  local label encoded
  while IFS=$'\t' read -r label _ _; do
    encoded=$(jq -rn --arg label "$label" '$label | @uri')
    gh api -X DELETE "repos/$REPO/issues/$PR_NUMBER/labels/$encoded" > /dev/null 2>&1 || true
  done < <(python3 "$CONTRACTS" labels)
}

set_label() { # outcome
  local label
  label=$(python3 "$CONTRACTS" label "$1")
  [ -z "$label" ] || gh api "repos/$REPO/issues/$PR_NUMBER/labels" -f "labels[]=$label" > /dev/null || true
}

# The newest marker comment (the one context/stored.py reads).
comment_id() {
  gh api --paginate "repos/$REPO/issues/$PR_NUMBER/comments?per_page=100" \
    --jq ".[] | select(.user.login == \"github-actions[bot]\" and (.body | startswith(\"$MARKER\"))) | .id" | sed -n '$p'
}

# Takes a marker comment out of use: its marker is replaced, so no run reads
# it again; its text and history stay on the pull request.
retire_comment() { # comment id
  local retired
  retired=$(mktemp)
  printf '%s\n%s\n' "<!-- gi-pre-check-retired -->" "This Pre-check comment is no longer read by the pre-check: it was edited by someone other than the workflow, or a newer one replaced it. The current result is in a newer comment." > "$retired"
  gh api -X PATCH "repos/$REPO/issues/comments/$1" -F body=@"$retired" > /dev/null || true
}

# 0 when a ruleset on the base branch of the pull request requires at least
# one approval that a push invalidates (stale approvals dismissed, or the most
# recent push approved by someone else). Only then can "human" pass: an
# approval of an earlier commit must not carry an unreviewed head. Rulesets
# are readable with the workflow token; classic branch protection is not, so
# it does not count. Any API failure counts as "not required".
current_head_approval_required() {
  local base gate
  base=$(gh api "repos/$REPO/pulls/$PR_NUMBER" --jq .base.ref) || return 1
  [ -n "$base" ] || return 1
  # One path parameter: any valid branch name (release/2.x, hello-$USER) is
  # percent-encoded, so it cannot change the path.
  base=$(jq -rn --arg base "$base" '$base | @uri')
  gate=$(gh api --paginate "repos/$REPO/rules/branches/$base?per_page=100" --jq '.[] | select(.type == "pull_request")
    | .parameters | select((.required_approving_review_count // 0) >= 1
      and ((.dismiss_stale_reviews_on_push // false) or (.require_last_push_approval // false))) | "gate"') || return 1
  [ -n "$gate" ]
}

# Sets APPROVAL_GATE: "current-head" where a ruleset requires an approval of
# the current head, "approved" where a person who can write to the repository,
# not the author and not a bot, approved this head and did not withdraw it
# (review/approval.py), "none" otherwise. Only the first two let "human" pass.
human_gate() {
  if current_head_approval_required; then
    APPROVAL_GATE="current-head"
  elif python3 "$HERE/review/approval.py" "$REPO" "$PR_NUMBER" "$HEAD_SHA" > /dev/null; then
    APPROVAL_GATE="approved"
  else
    APPROVAL_GATE="none"
  fi
  export APPROVAL_GATE
}

human_passes() { # after human_gate: the annotation, and whether "human" passes
  local reasons="$1"
  echo "::warning title=Pre-check::Needs a person's review: $reasons."
  if [ -n "${GITHUB_STEP_SUMMARY:-}" ]; then
    printf '**Needs a person'"'"'s review:** %s.\n' "$reasons" >> "$GITHUB_STEP_SUMMARY" || true
  fi
  if [ "$APPROVAL_GATE" = none ]; then
    echo "::error title=Pre-check::Needs a person's review: no approval of commit ${HEAD_SHA:0:7} by a person who can write to the repository (not the author), and the base branch does not require one (a ruleset with at least one approval and \"dismiss stale approvals\" or \"require approval of the most recent push\"), so the check fails. An approval turns it green. See PROCESS.md, Approval."
    return 1
  fi
  echo "Needs a person's review; the check passes: $( [ "$APPROVAL_GATE" = approved ] && echo "a person approved this commit" || echo "the base branch requires an approval of the current head")."
}

# The stored state of the Pre-check comment, from its second line, which only
# the workflow writes: "head outcome fingerprint base merge_base patches
# config reviewed findings" ("none" for a field an older version did not
# write; see contracts.parse_state), or nothing for a comment without one.
stored_state() {
  local line
  # Only from a comment the workflow alone wrote and edited (context/stored.py).
  line=$(python3 "$STORED" "$REPO" "$PR_NUMBER" line 1) || return 1
  # Without the carriage returns a Python on Windows prints.
  python3 "$CONTRACTS" state "$line" | tr -d '\r'
}

# The third line of the Pre-check comment: the record of the findings of a
# complete review (contracts.py, RECORD_RE), or nothing.
stored_record() {
  python3 "$STORED" "$REPO" "$PR_NUMBER" line 2 | tr -d '\r'
}

# The event time recorded in the Pre-check comment ("" when there is none).
published_event_time() {
  gh api --paginate "repos/$REPO/issues/$PR_NUMBER/comments?per_page=100" \
    --jq ".[] | select(.user.login == \"github-actions[bot]\" and (.body | startswith(\"$MARKER\"))) | .body | match(\"$STATE event_time=([0-9TZ:-]{20})\").captures[0].string" | sed -n '$p'
}

# Ends the run from inside the guard. Once this run has set its label, the
# label is taken off first: whatever ended the run (a push, a newer event, a
# switch to draft) means the label no longer describes the pull request.
leave() {
  if [ "${LABEL_SET:-}" = true ]; then remove_labels; fi
  exit "$1"
}

# A newer event changed what this run reviewed: it publishes nothing and
# fails, so that it can never leave a stale result or a stale green check
# behind; the run of the newer event publishes.
superseded() {
  echo "::warning title=Pre-check::Superseded: $1 The run of the newer event publishes; this one changes nothing and does not pass."
  leave 1
}

# 0 while the pull request's diff is still the one this run reviewed (or
# carries over), given the pull request's current base commit and file
# count: the base has not moved from BASE_SHA; or it has, but the merge base
# of the head is still MERGE_BASE, so the diff from it to the head - what the
# pull request shows - is the same; or the patch set is byte-identical to
# PATCHES (contracts.patches_fingerprint, with the modes of the head tree;
# a changed-file count that is not a number never matches). A base branch
# that moves on with other merges therefore costs no review. A base accepted
# once is not asked about again.
diff_current() { # current base SHA, changed file count
  local base="$1" changed="$2" merge_base files tree
  if [ -z "${BASE_SHA:-}" ] || [ "$base" = "$BASE_SHA" ] || [ "$base" = "${ACCEPTED_BASE:-}" ]; then
    return 0
  fi
  if [ -n "${MERGE_BASE:-}" ] \
    && merge_base=$(gh api "repos/$REPO/compare/$base...$HEAD_SHA?per_page=1" --jq .merge_base_commit.sha) \
    && [ "$merge_base" = "$MERGE_BASE" ]; then
    echo "The base branch moved to ${base:0:7}; the merge base ${MERGE_BASE:0:7} is unchanged, so the diff is the one reviewed."
    ACCEPTED_BASE=$base
    return 0
  fi
  files=$(mktemp)
  tree=$(mktemp)
  if [ -n "${PATCHES:-}" ] \
    && gh api --paginate "repos/$REPO/pulls/$PR_NUMBER/files?per_page=100" > "$files" \
    && gh api "repos/$REPO/git/trees/$HEAD_SHA?recursive=1" > "$tree" \
    && [ "$(python3 "$CONTRACTS" patches "$files" "$changed" "$tree")" = "$PATCHES" ]; then
    echo "The base branch moved to ${base:0:7} and the merge base with it, but the patches are byte-identical to the ones reviewed."
    ACCEPTED_BASE=$base
    return 0
  fi
  return 1
}

# The freshness guard, called right before every write: the run publishes
# only while the pull request is still at the head (and diff) it reviewed,
# with the fingerprint it reviewed, and while the Pre-check comment does not
# answer a newer event. A moved head ends quietly (the newer run publishes);
# a moved base that changed the diff (diff_current) returns 1; a newer event
# ends the run as superseded. If the
# pull request cannot be read, nothing more is published and the run fails.
guard() {
  local pr current base draft changed recorded
  pr=$(mktemp)
  if ! gh api "repos/$REPO/pulls/$PR_NUMBER" > "$pr"; then
    echo "::error title=Pre-check::Could not read the pull request; nothing more is published."
    leave 1
  fi
  read -r current base draft changed < <(jq -r '"\(.head.sha) \(.base.sha) \(.draft) \(.changed_files // "")"' "$pr")
  if [ "$current" != "$HEAD_SHA" ]; then
    echo "The pull request moved on from ${HEAD_SHA:0:7} to ${current:0:7}; nothing more is published by this run."
    leave 0
  fi
  # A review must not publish into a pull request that went back to draft
  # meanwhile: the draft run withdrew the result, and this one does not pass.
  if [ "${PUBLISHING_RESULT:-}" = true ] && [ "$draft" = true ]; then
    echo "The pull request is a draft now; this result is not published."
    leave 1
  fi
  if [ -n "$EVENT_TIME" ]; then
    if ! recorded=$(published_event_time); then
      echo "::error title=Pre-check::Could not read the Pre-check comment; nothing more is published."
      leave 1
    fi
    if [ -n "$recorded" ] && [[ "$recorded" > "$EVENT_TIME" ]]; then
      superseded "the Pre-check comment already answers an event of $recorded, newer than this run's $EVENT_TIME."
    fi
  fi
  diff_current "$base" "$changed" || return 1
  if [ -n "$FINGERPRINT" ] && [ "$(python3 "$CONTRACTS" fingerprint "$pr")" != "$FINGERPRINT" ]; then
    superseded "the description or the draft state changed after this run's event."
  fi
}

# Keeps the anchor of the stored comment - the last complete review, with the
# record of its findings - for a run that ends without a result and replaces
# the comment: the next push then still builds on that review. Only an anchor
# whose record matches its fingerprint is kept; the run's own outcome stays
# "invalid" or "skipped", which never passes and is never built on as such.
keep_anchor() {
  local fields line kept
  FINDINGS="" RECORD="" ANCHOR="" ANCHOR_MERGE_BASE="" ANCHOR_CONFIG="" ANCHOR_FINGERPRINT=""
  fields=$(stored_state) || return 0
  read -r _ _ _ _ _ _ _ _ FINDINGS ANCHOR ANCHOR_MERGE_BASE ANCHOR_CONFIG ANCHOR_FINGERPRINT <<< "$fields" || true
  line=$(stored_record) || line=""
  kept=$(mktemp)
  if python3 "$CONTRACTS" earlier "$line" "${FINDINGS:-none}" "$kept"; then
    RECORD=${line#<!-- gi-pre-check-findings }
    RECORD=${RECORD% -->}
  else
    FINDINGS="" RECORD="" ANCHOR="" ANCHOR_MERGE_BASE="" ANCHOR_CONFIG="" ANCHOR_FINGERPRINT=""
  fi
}

# The anchor this comment stores (FINDINGS, the fingerprint of the record,
# RECORD, its payload, and the commit, merge base, settings and description
# fingerprint of that review), written with the state only when all of it is
# well-formed; otherwise the state says findings=none, and the next run
# reviews in full.
upsert_comment() {
  local file="$1" id stamped record="" anchor=" findings=none"
  if [ -n "$EVENT_TIME" ]; then
    if [[ "${FINDINGS:-}" =~ ^[0-9a-f]{64}$ ]] && [[ "${RECORD:-}" =~ ^[A-Za-z0-9+/]+={0,2}$ ]] \
      && [[ "${ANCHOR:-}" =~ ^[0-9a-f]{40}$ ]] && [[ "${ANCHOR_MERGE_BASE:-}" =~ ^[0-9a-f]{40}$ ]] \
      && [[ "${ANCHOR_CONFIG:-}" =~ ^[0-9a-f]{64}$ ]] && [[ "${ANCHOR_FINGERPRINT:-}" =~ ^([0-9a-f]{64}|none)$ ]]; then
      record="<!-- gi-pre-check-findings $RECORD -->"
      anchor=" findings=$FINDINGS anchor=$ANCHOR anchor_merge_base=$ANCHOR_MERGE_BASE anchor_config=$ANCHOR_CONFIG anchor_fingerprint=$ANCHOR_FINGERPRINT"
    fi
    stamped=$(mktemp)
    { sed -n 1p "$file"; echo "<!-- $STATE event_time=$EVENT_TIME fingerprint=${FINGERPRINT:-none} head=$HEAD_SHA base=${BASE_SHA:-none} outcome=${STORED_OUTCOME:-invalid} merge_base=${MERGE_BASE:-none} patches=${PATCHES:-none} config=${CONFIG:-none} reviewed=${REVIEWED:-$HEAD_SHA}$anchor -->"; [ -z "$record" ] || echo "$record"; sed -n '2,$p' "$file"; } > "$stamped"
    file="$stamped"
  fi
  # The comment to write to is the newest marker comment only the workflow
  # wrote and edited (context/stored.py). Every other marker comment is
  # retired - its marker replaced, its history kept: one someone else edited
  # is never trusted again, and an older one would only hold a stale state.
  # Without one, a new comment takes the place, so that later runs can trust
  # theirs. If the comments cannot be judged, the newest is updated as before.
  local listing cid trust
  id=""
  if listing=$(python3 "$STORED" "$REPO" "$PR_NUMBER" ids); then
    while read -r cid trust; do
      [[ "$cid" =~ ^[0-9]+$ ]] || continue
      if [ "$trust" = trusted ]; then
        [ -z "$id" ] || retire_comment "$id"
        id=$cid
      else
        echo "::warning title=Pre-check::A Pre-check comment was edited by someone other than the workflow; it is retired, and the result goes into a comment the workflow alone writes."
        retire_comment "$cid"
      fi
    done <<< "$listing"
  else
    id=$(comment_id) || id=""
  fi
  if [ -n "$id" ]; then
    gh api -X PATCH "repos/$REPO/issues/comments/$id" -F body=@"$file" > /dev/null
    echo "Updated the Pre-check comment."
  else
    gh api "repos/$REPO/issues/$PR_NUMBER/comments" -F body=@"$file" > /dev/null
    echo "Created the Pre-check comment."
  fi
}

note_comment() { # headline, text: a comment that is not a review result
  local body
  body=$(mktemp)
  printf '%s\n## Pre-check: %s\n\n%s\n' "$MARKER" "$1" "$2" > "$body"
  upsert_comment "$body"
}

case "$MODE" in
publish)
  # The review job: dispatch on how the gate and the analysis ended
  # (GATE, VERDICT, GATE_REASON, ANALYSE, ABORT; RESULT_DIR holds result.json
  # and scope.json from the analyse job's artifact).
  if [ "${GATE:-}" = cancelled ]; then
    echo "The gate was superseded by a newer run. Nothing is published."
    exit 1
  fi
  if [ "${GATE:-}" != success ]; then
    if [ -n "${PR_NUMBER:-}" ]; then REASON=gate exec bash "$0" error; fi
    exit 1
  fi
  case "${VERDICT:-}" in
    queue) exec bash "$0" queue ;;
    review) exec bash "$0" recheck ;;
    carry) exec bash "$0" carry ;;
    skip | block) SKIP_REASON="${GATE_REASON:-}" exec bash "$0" notchecked ;;
    run) ;;
    *) echo "Unknown verdict."; exit 1 ;;
  esac
  if [ "${ANALYSE:-}" = cancelled ]; then
    echo "The review was superseded by a newer run. Nothing is published."
    exit 1
  fi
  if [ "${ANALYSE:-}" != success ] || [ ! -s "${RESULT_DIR:-/nonexistent}/result.json" ] || [ ! -s "${RESULT_DIR:-/nonexistent}/scope.json" ]; then
    REASON="${ABORT:-failed}" exec bash "$0" error
  fi
  RESULT_FILE="$RESULT_DIR/result.json" SCOPE_FILE="$RESULT_DIR/scope.json" exec bash "$0" report
  ;;
start)
  : "${PR_NUMBER:?}" "${HEAD_SHA:?}"
  guard || true
  while IFS=$'\t' read -r label colour description; do
    gh api "repos/$REPO/labels" -f name="$label" -f color="$colour" -f description="$description" > /dev/null 2>&1 || true
  done < <(python3 "$CONTRACTS" labels)
  remove_labels
  exit 0
  ;;
notchecked)
  : "${PR_NUMBER:?}" "${HEAD_SHA:?}"
  guard || true
  remove_labels
  guard || true
  # The headline gives the reason in a few words: up to its first ";" or ",".
  short="${SKIP_REASON:-the run was skipped}"
  short="${short%%[;,]*}"
  keep_anchor
  STORED_OUTCOME=skipped
  note_comment "⏭️ not pre-checked · ${short%.}" "Commit \`${HEAD_SHA:0:7}\` was not pre-checked: ${SKIP_REASON:-the run was skipped.} A person reviews this pull request; the \`frontend-pre-check / review\` check fails until a pre-check runs, so merging needs a person with the right to bypass it." \
    || echo "::warning::Could not update the Pre-check comment."
  echo "::error title=Pre-check::Not pre-checked. See the Pre-check comment on the pull request."
  finish skipped
  ;;
queue)
  : "${MERGE_HEAD_REF:?}" "${MERGE_HEAD_SHA:?}" "${MERGE_BASE_REF:?}" "${CHECK_RUN_ID:?}"
  # The name of this very check, e.g. "frontend-pre-check / review".
  name=$(gh api "repos/$REPO/check-runs/$CHECK_RUN_ID" --jq .name)
  # The branch names only the last pull request of the group; the queue gives
  # the entries ahead of it, which the group carries too.
  queue=$(mktemp)
  # shellcheck disable=SC2016 # GraphQL variables, not shell ones
  if ! gh api graphql -f owner="${REPO%%/*}" -f name="${REPO#*/}" -f branch="${MERGE_BASE_REF#refs/heads/}" -f query='
      query($owner: String!, $name: String!, $branch: String!) {
        repository(owner: $owner, name: $name) { mergeQueue(branch: $branch) { entries(first: 100) {
          nodes { position headCommit { oid } pullRequest { number } } } } } }' > "$queue"; then
    echo "::error title=Pre-check::Could not read the merge queue."
    finish unqueued
  fi
  if ! members=$(python3 "$HERE/review/merge_group.py" "$queue" "$MERGE_HEAD_SHA" "$MERGE_HEAD_REF"); then
    echo "::error title=Pre-check::Could not establish which pull requests this merge queue entry contains."
    finish unqueued
  fi
  mapfile -t prs <<< "$members"
  encoded=$(jq -rn --arg name "$name" '$name | @uri')
  for pr in "${prs[@]}"; do
    head=$(gh api "repos/$REPO/pulls/$pr" --jq .head.sha)
    # The newest run of this check by creation (ids grow), finished or not:
    # an older success never stands in for a newer run still going.
    passed=$(gh api "repos/$REPO/commits/$head/check-runs?check_name=$encoded&per_page=100" \
      --jq '[.check_runs[] | select(.app.slug == "github-actions")] | sort_by(.id) | last
        | if . == null then "missing" elif .status != "completed" then "unfinished" else .conclusion end')
    if [ "$passed" != success ]; then
      echo "::error title=Pre-check::Pull request #$pr has no passing pre-check on its head ${head:0:7}."
      finish unqueued
    fi
    echo "Pull request #$pr passed the pre-check on its head ${head:0:7}."
  done
  echo "Every pull request in this merge queue entry passed the pre-check on its head. The merged result itself was not reviewed."
  finish queued
  ;;
error)
  : "${PR_NUMBER:?}" "${HEAD_SHA:?}"
  [ "${REASON:-}" != outdated ] || exit 0
  guard || true
  remove_labels
  case "${REASON:-}" in
    unsafe_names) short="unsafe file name"; text="a file name in this pull request contains a control character or a backtick, so nothing was reviewed." ;;
    exclusion_policy) short="exclusion outside the policy"; text="the caller's exclude_paths names a pattern outside the exclusion policy." ;;
    invalid) short="no valid result"; text="the reviewer returned no valid result." ;;
    gate) short="the gate failed"; text="the gate job did not succeed, so nothing was reviewed." ;;
    *) short="the reviewer did not complete"; text="the reviewer did not complete (a common cause is the usage limit of the subscription; re-run the job later)." ;;
  esac
  guard || true
  keep_anchor
  STORED_OUTCOME=invalid
  note_comment "❌ not finished · $short" "Commit \`${HEAD_SHA:0:7}\`: $text See the [workflow run]($RUN_URL). Nothing was decided: a person reviews the pull request."
  echo "::error title=Pre-check::The pre-check did not finish."
  finish invalid
  ;;
recheck)
  : "${PR_NUMBER:?}" "${HEAD_SHA:?}"
  pr=$(mktemp)
  if ! gh api "repos/$REPO/pulls/$PR_NUMBER" > "$pr"; then
    echo "::error title=Pre-check::Could not read the pull request."
    exit 1
  fi
  current=$(jq -r .head.sha "$pr")
  # A review event of an older head never makes any head green.
  if [ "$current" != "$HEAD_SHA" ]; then
    echo "::error title=Pre-check::This review event is for commit ${HEAD_SHA:0:7}, but the pull request is at ${current:0:7}; this run does not pass."
    exit 1
  fi
  # A pre-check of this head that is still going (a push, an edit or a
  # re-run) decides: wait for it before trusting any stored result, so that
  # this run never ends on an outcome that run is about to replace. If that
  # cannot be told, or it is still going at the end of the wait, do not pass.
  # The runs API may give the path with a ref ("…yml@main"); both sides drop it.
  path="${CALLER_REF#"$REPO"/}"
  path="${path%%@*}"
  if ! [[ "$path" =~ ^[A-Za-z0-9._/-]+$ ]]; then
    echo "::error title=Pre-check::The caller workflow is unknown, so a running pre-check cannot be ruled out."
    exit 1
  fi
  running=1
  for _ in $(seq 1 "${RECHECK_WAITS:-36}"); do
    if ! running=$(gh api "repos/$REPO/actions/runs?head_sha=$HEAD_SHA&event=pull_request&per_page=100" \
      --jq "[.workflow_runs[] | select((.path // \"\" | split(\"@\")[0]) == \"$path\" and .status != \"completed\")] | length"); then
      echo "::error title=Pre-check::Could not read the workflow runs of commit ${HEAD_SHA:0:7}; this run does not pass."
      exit 1
    fi
    [ "$running" != 0 ] || break
    sleep "${RECHECK_SLEEP:-20}"
  done
  if [ "$running" != 0 ]; then
    echo "::error title=Pre-check::A pre-check of commit ${HEAD_SHA:0:7} is still going; it sets the check."
    exit 1
  fi
  read -r stored_head stored_outcome stored_fingerprint stored_base stored_merge_base stored_patches _ < <(stored_state || true) || true
  if [ "${stored_head:-}" != "$HEAD_SHA" ]; then
    echo "::error title=Pre-check::No pre-check result is stored for commit ${HEAD_SHA:0:7}, so a review cannot change the check. It is set by the pre-check of the next push or description edit, or by a re-run of the last one."
    exit 1
  fi
  # The stored outcome holds only for the diff it was reviewed on: the same
  # base, the same merge base or the same patches (diff_current).
  if [ "${stored_merge_base:-none}" != none ]; then MERGE_BASE=$stored_merge_base; fi
  if [ "${stored_patches:-none}" != none ]; then PATCHES=$stored_patches; fi
  if [ "${stored_base:-none}" = none ] \
    || ! BASE_SHA=$stored_base diff_current "$(jq -r .base.sha "$pr")" "$(jq -r '.changed_files // ""' "$pr")"; then
    echo "::error title=Pre-check::The base branch moved since the stored result and the diff changed with it (or the result names no base); the pre-check of the head against the new base sets the check."
    exit 1
  fi
  if [ "${stored_fingerprint:-}" != none ] && [ "$(python3 "$CONTRACTS" fingerprint "$pr")" != "$stored_fingerprint" ]; then
    echo "::error title=Pre-check::The description or the draft state changed after the stored result; the pre-check of that change sets the check."
    exit 1
  fi
  echo "Stored outcome for ${HEAD_SHA:0:7}: $stored_outcome."
  if [ "$stored_outcome" = human ]; then
    human_gate
    human_passes "the stored result of commit ${HEAD_SHA:0:7} needs a person" || exit 1
    exit 0
  fi
  finish "$stored_outcome"
  ;;
carry)
  : "${PR_NUMBER:?}" "${HEAD_SHA:?}"
  # "Re-run failed jobs" re-runs this job with the gate's old verdict; only
  # "Re-run all jobs" asks the gate again, and a re-run gate always reviews.
  if [ "${GITHUB_RUN_ATTEMPT:-1}" != 1 ]; then
    echo "::error title=Pre-check::This is a re-run of a carried-over result, which cannot review anything. Use \"Re-run all jobs\" to review the pull request from scratch."
    exit 1
  fi
  BASE_SHA="" PATCHES="" MERGE_BASE=""
  if [[ "${CARRY_BASE:-}" =~ ^[0-9a-f]{40}$ ]]; then BASE_SHA=$CARRY_BASE; fi
  if [[ "${CARRY_PATCHES:-}" =~ ^[0-9a-f]{64}$ ]]; then PATCHES=$CARRY_PATCHES; fi
  if [ -z "$BASE_SHA" ] || [ -z "$PATCHES" ] || [ -z "$CONFIG" ] || [ -z "$FINGERPRINT" ]; then
    echo "::error title=Pre-check::The gate's reading of the pull request is incomplete, so nothing is carried over. Use \"Re-run all jobs\" to review it."
    exit 1
  fi
  PUBLISHING_RESULT=true
  # The pull request as it is now: the head, the description and the draft
  # state the gate read, no newer event answered, and the same diff.
  if ! guard; then
    echo "::error title=Pre-check::The base branch moved since the gate and changed the diff, so nothing is carried over. Use \"Re-run all jobs\" to review it."
    exit 1
  fi
  # The stored result as it is now: still the one the gate compared with.
  read -r stored_head stored_outcome stored_fingerprint _ _ stored_patches stored_config REVIEWED stored_findings stored_anchor \
    _ stored_anchor_config _ < <(stored_state || true) || true
  if [ "${stored_patches:-}" != "$PATCHES" ] || [ "${stored_fingerprint:-}" != "$FINGERPRINT" ] \
    || [ "${stored_config:-}" != "$CONFIG" ] || ! [[ "${REVIEWED:-}" =~ ^[0-9a-f]{40}$ ]] \
    || ! python3 "$CONTRACTS" carryable "${stored_outcome:-none}"; then
    echo "::error title=Pre-check::The stored result changed after the gate read it, so nothing is carried over. Use \"Re-run all jobs\" to review it."
    exit 1
  fi
  outcome=$stored_outcome
  STORED_OUTCOME=$outcome
  # The merge base of this head, for the guards of later runs and of review
  # events; without it they compare the patch set.
  MERGE_BASE=$(gh api "repos/$REPO/compare/$BASE_SHA...$HEAD_SHA?per_page=1" --jq .merge_base_commit.sha) || MERGE_BASE=""
  [[ "$MERGE_BASE" =~ ^[0-9a-f]{40}$ ]] || MERGE_BASE=""
  out=$(mktemp -d)
  if ! python3 "$STORED" "$REPO" "$PR_NUMBER" body > "$out/stored.md" || [ ! -s "$out/stored.md" ]; then
    echo "::error title=Pre-check::Could not read the Pre-check comment, so nothing is carried over. Use \"Re-run all jobs\" to review it."
    exit 1
  fi
  # The anchor - the complete review and the record of its findings - goes
  # with the result unchanged, so that a later incremental review can build
  # on it; one whose record does not match its fingerprint is dropped (the
  # next run reviews in full).
  record_line=$(sed -n 3p "$out/stored.md" | tr -d '\r')
  if python3 "$CONTRACTS" earlier "$record_line" "${stored_findings:-none}" "$out/earlier.json"; then
    # Re-anchored to this head: its patches, description and settings are
    # those the anchor was reviewed with, so the next increment starts here,
    # from this head's merge base. Kept only when the stored result is its own
    # anchor (a complete review, or one carried over before).
    if [ "${stored_anchor:-}" = "${stored_head:-}" ]; then
      FINDINGS=$stored_findings ANCHOR=$HEAD_SHA ANCHOR_MERGE_BASE=$MERGE_BASE
      ANCHOR_CONFIG=${stored_anchor_config:-} ANCHOR_FINGERPRINT=$FINGERPRINT
    fi
    RECORD=${record_line#<!-- gi-pre-check-findings }
    RECORD=${RECORD% -->}
  fi
  # Known before the comment is rendered, which says whether "needs a person"
  # passes here now.
  if [ "$outcome" = human ]; then human_gate; fi
  python3 "$HERE/review/render.py" carried "$out/stored.md" "$REVIEWED" "$out"
  guard || { echo "::error title=Pre-check::The base branch moved during publication; re-run the job."; exit 1; }
  upsert_comment "$out/comment.md"
  remove_labels
  guard || { echo "::error title=Pre-check::The base branch moved during publication; re-run the job."; exit 1; }
  set_label "$outcome"
  LABEL_SET=true
  guard || { remove_labels; exit 1; }
  echo "Pre-check outcome: $outcome, carried over from ${REVIEWED:0:7}: the changes and the description are byte-identical, so nothing was reviewed again."
  if [ -n "${GITHUB_STEP_SUMMARY:-}" ]; then
    printf "Pre-check: **%s**, carried over from \`%s\` without a new review (byte-identical changes and description).\n" "$outcome" "${REVIEWED:0:7}" >> "$GITHUB_STEP_SUMMARY" || true
  fi
  if [ "$outcome" = human ]; then
    human_passes "the carried-over result of commit ${REVIEWED:0:7} needs a person" || exit 1
  fi
  python3 "$CONTRACTS" passes "$outcome" || echo "::error title=Pre-check::The pre-check did not pass ($outcome, carried over from ${REVIEWED:0:7}). See the Pre-check comment on the pull request."
  finish "$outcome"
  ;;
report) ;;
*)
  echo "Unknown mode" >&2
  exit 2
  ;;
esac

: "${PR_NUMBER:?}" "${HEAD_SHA:?}" "${RESULT_FILE:?}" "${SCOPE_FILE:?}"
BASE_SHA=${BASE_SHA:-$(jq -r '.base // ""' "$SCOPE_FILE" 2> /dev/null || echo "")}
# What the guard compares when the base moves (diff_current), and what a later
# head is compared with before this result is carried over to it.
MERGE_BASE=$(jq -r '.merge_base // ""' "$SCOPE_FILE" 2> /dev/null || echo "")
[[ "$MERGE_BASE" =~ ^[0-9a-f]{40}$ ]] || MERGE_BASE=""
PATCHES=$(jq -r '.patches // ""' "$SCOPE_FILE" 2> /dev/null || echo "")
[[ "$PATCHES" =~ ^[0-9a-f]{64}$ ]] || PATCHES=""
PUBLISHING_RESULT=true
out=$(mktemp -d)
# An incremental review builds on the stored result of commit SINCE: its
# findings come from the record in the Pre-check comment - the workflow's own
# comment, read again now - and only while that is still the result the
# collector built on (the same head, the same record). Otherwise the result
# this run would publish could drop findings; it publishes nothing.
earlier=()
if [ "$(jq -r '.review.mode // "full"' "$SCOPE_FILE")" = incremental ]; then
  since=$(jq -r '.review.since // ""' "$SCOPE_FILE")
  built_on=$(jq -r '.review.record // ""' "$SCOPE_FILE")
  read -r _ _ _ _ _ _ _ _ stored_findings stored_anchor _ < <(stored_state || true) || true
  if ! [[ "$since" =~ ^[0-9a-f]{40}$ ]] || [ "${stored_anchor:-}" != "$since" ] || [ "${stored_findings:-}" != "$built_on" ] \
    || ! python3 "$CONTRACTS" earlier "$(stored_record || true)" "$built_on" "$out/earlier.json"; then
    superseded "the stored result this incremental review builds on changed after the review started."
  fi
  earlier=("$out/earlier.json")
fi
python3 "$HERE/review/evaluate.py" "$RESULT_FILE" "$SCOPE_FILE" "$out/evaluation.json" "${earlier[@]}"
outcome=$(jq -r .outcome "$out/evaluation.json")
if [ "$outcome" = invalid ]; then
  REASON=invalid exec bash "$0" error
fi
# From here the guard compares the pull request with what was analysed.
analysed=$(jq -r '.fingerprint' "$SCOPE_FILE")
if [ -n "$FINGERPRINT" ] && [ "$analysed" != "$FINGERPRINT" ]; then
  superseded "the description or the draft state changed while this run gathered its context."
fi
FINGERPRINT=$analysed
# Known before anything is rendered, so the comment says whether a "needs a
# person" result passes here (see current_head_approval_required).
human_gate
# A result withheld in the analyse job (package.py) has no text to render.
if [ "$(jq -r .withheld "$out/evaluation.json")" != true ]; then
  python3 "$HERE/review/render.py" "$RESULT_FILE" "$SCOPE_FILE" "$out/evaluation.json" "$out"
  python3 "$HERE/review/evaluate.py" check-output "$out/evaluation.json" "$out/comment.md" "$out/inline.json"
fi
outcome=$(jq -r .outcome "$out/evaluation.json")
# The Pre-check comment stores the outcome of this head for review events,
# and, for a complete review, the record of its findings for the next
# incremental review.
STORED_OUTCOME="$outcome"
read -r FINDINGS RECORD < <(python3 "$CONTRACTS" record "$out/evaluation.json" | tr -d '\r') || true
# A complete review is its own anchor.
if [ -n "${FINDINGS:-}" ]; then
  ANCHOR=$HEAD_SHA ANCHOR_MERGE_BASE=$MERGE_BASE ANCHOR_CONFIG=$CONFIG ANCHOR_FINGERPRINT=${FINGERPRINT:-none}
fi
if [ "$(jq -r .withheld "$out/evaluation.json")" = true ]; then
  python3 "$HERE/review/render.py" withheld "$out/evaluation.json" "$out"
fi

if ! guard; then
  remove_labels
  keep_anchor
  STORED_OUTCOME=invalid
  note_comment "❌ not current · the base branch moved and changed the diff" "The base branch moved while commit \`${HEAD_SHA:0:7}\` was being reviewed, and the diff of the pull request changed with it (another merge base and other patches), so the result is not published. Re-run the job." || true
  echo "::error title=Pre-check::The base branch moved during the review and changed the diff; re-run the job."
  exit 1
fi
remove_labels

# Inline comments are a convenience; every finding is in the Pre-check
# comment. A finding already commented on at the same place, on a line that
# still exists, is not posted again.
existing=$(gh api --paginate "repos/$REPO/pulls/$PR_NUMBER/comments?per_page=100" \
  --jq '.[] | select(.user.login == "github-actions[bot]" and .line != null) | .body' \
  | grep -oE 'gi-pre-check-finding [0-9a-f]{16}' | awk '{print $2}' | sort -u) || existing=""
posted=0 failed=0
attached=()
while IFS= read -r item; do
  [ -n "$item" ] || continue
  fingerprint=$(jq -r '.fingerprint' <<< "$item")
  [[ "$fingerprint" =~ ^[0-9a-f]{16}$ ]] || continue
  if grep -qx "$fingerprint" <<< "$existing"; then
    attached+=("$fingerprint")
    continue
  fi
  guard || break
  if jq -c --arg commit "$HEAD_SHA" '{commit_id: $commit, path, line, side, body}' <<< "$item" \
    | gh api "repos/$REPO/pulls/$PR_NUMBER/comments" --input - > /dev/null 2>&1; then
    posted=$(( posted + 1 ))
    attached+=("$fingerprint")
  else
    failed=$(( failed + 1 ))
  fi
done < <(jq -c '.[]' "$out/inline.json")
echo "Inline comments: $posted posted, $failed could not be attached (every finding is in the Pre-check comment)."
for fingerprint in "${attached[@]}"; do
  sed -i "s/<!-- inline $fingerprint -->/ (also as an inline comment)/" "$out/comment.md"
done
sed -i -E 's/<!-- inline [0-9a-f]{16} -->/ (could not be attached to the diff)/' "$out/comment.md"

guard || { echo "::error title=Pre-check::The base branch moved during publication; re-run the job."; exit 1; }
upsert_comment "$out/comment.md"
guard || { echo "::error title=Pre-check::The base branch moved during publication; re-run the job."; exit 1; }
set_label "$outcome"
LABEL_SET=true
# A push or a newer event between the last guard and the label: the label
# comes off again (leave() does it when the guard ends the run).
guard || { remove_labels; exit 1; }

# The inline threads of earlier findings this incremental review found fixed:
# only the workflow's own threads nobody else replied to (review/resolve.py).
# A convenience; it never changes the check.
if [ "$(jq -r '(.fixed // []) | length' "$out/evaluation.json")" != 0 ]; then
  python3 "$HERE/review/resolve.py" "$REPO" "$PR_NUMBER" "$out/evaluation.json" \
    || echo "::warning title=Pre-check::Could not resolve the threads of fixed findings."
fi

# Usage, as far as the run reports it; only numbers, a fixed word and tool names.
if [ -n "${USAGE_JSON:-}" ] && [ -n "${GITHUB_STEP_SUMMARY:-}" ]; then
  jq -r --arg coverage "${COVERAGE:-none}" --arg tools "${TOOLS_USED:-}" --arg outcome "$outcome" '
    def n: if type == "number" then . else "-" end;
    "### Pre-check usage\n",
    "| Outcome | Turns | Duration (s) | Input tokens | Cache read | Cache write | Output tokens | Permission denials | API-price estimate (USD) | Diff read | Tools available |",
    "| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |",
    "| \($outcome) | \(.num_turns | n) | \(if (.duration_ms | type) == "number" then (.duration_ms / 1000 | floor) else "-" end) | \(.usage.input_tokens | n) | \(.usage.cache_read_input_tokens | n) | \(.usage.cache_creation_input_tokens | n) | \(.usage.output_tokens | n) | \(.permission_denials_count | n) | \(if (.total_cost_usd | type) == "number" then (.total_cost_usd * 100 | round / 100) else "-" end) | \($coverage) | \($tools) |"
  ' <<< "$USAGE_JSON" >> "$GITHUB_STEP_SUMMARY" 2> /dev/null || true
fi

echo "Pre-check outcome: $outcome."
if [ "$outcome" = human ]; then
  # Passes only where a person's approval of this very head is the gate. The
  # annotation, the label and the comment say that the pull request needs one;
  # the reasons are fixed texts.
  reasons=$(jq -r '.reasons | join("; ")' "$out/evaluation.json")
  human_passes "$reasons" || exit 1
fi
python3 "$CONTRACTS" passes "$outcome" || echo "::error title=Pre-check::The pre-check did not pass ($outcome). See the Pre-check comment on the pull request."
finish "$outcome"
