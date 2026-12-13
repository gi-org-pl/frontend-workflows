# Changelog

All notable changes to the workflows of this repository. Versions follow [the versioning
policy](docs/INDEX.md#versioning).

## Unreleased (after 2.3.0)

Patch: callers change nothing; adopting it is a bump of the pinned SHA, and the first run after the bump reviews in
full.

- **`frontend-pre-check.yml`: a finding about the description is cleared by fixing the description.** On
  gi-org-pl/mypolitics-app#598 the pre-check raised "CI workflow change not requested by a linked issue" on the
  workflow file; the author linked the issue in the description, and the incremental review that followed (0 changed
  lines, the description changed) reported it fixed but kept it blocking, because its file had not changed - only a
  re-run cleared it. Every finding now has a `subject`, `code` or `description` (a new required field of the
  reviewer's output): a description finding counts as fixed when the description changed, or when the file it names
  changed; a code finding still only when its file changed. The subject is decided when the finding is first raised -
  one that points at `pr.md` is always `description`; one the reviewer calls `description` stays so only when it names
  a path that always needs a person (CI, code owners, dependencies, build configuration) and is not attached to a
  line; everything else is `code` - stored in the record of findings, and never changed by a later review, so a
  reviewer fooled by text in a later push cannot turn a code finding into one a description edit drops. Every finding
  now names a path (`minLength: 1`). The reviewer is told to check every earlier description finding
  again whenever the description changed, also when the increment is empty. Details:
  [docs/pre-check/PROCESS.md](docs/pre-check/PROCESS.md#incremental-review), "What a finding is about".

## Unreleased

Minor: a new workflow, a pre-check that keeps reviews whose content did not change, incremental reviews of new
commits, pre-checks of Dependabot's pull requests, affected unit tests and shards in `frontend-ci`, and e2e jobs per
project and shard and the specs of the changed areas in `frontend-e2e`; callers change nothing.

- **`frontend-screenshots.yml`**: the screenshots a pull request shows in its description - Storybook stories from
  a static build and app routes from a build, at up to five viewport widths, in Chromium, with reduced motion, a
  fixed clock, locale and time zone, and an optional module of the caller that answers the app's API with test data.
  What to capture comes from the inputs of a run by hand, from a `screenshots` block of the description, or from the
  stories in the folders the pull request changes (no Storybook build when there are none). With a pull request the
  pictures are checked (the commit, PNG files, size caps), committed to the caller's `pr-assets` branch and written
  into the description between `<!-- screenshots:start -->` and `<!-- screenshots:end -->`. Same setup as
  frontend-ci, installing without install scripts by default; GitHub-hosted (`runs_on`, default `ubuntu-24.04`);
  only for a run by hand or a pull request from a branch of the caller's repository, never Dependabot. The
  publishing job runs no code of the caller. Callers grant `contents: write` and `pull-requests: write`; no secret.
  Usage: [docs/screenshots/SCREENSHOTS.md](docs/screenshots/SCREENSHOTS.md).
- `ci`: also runs Node tests (`tests/test_*.mjs`, `node --test`).
- **`frontend-pre-check.yml`: reviews whose content did not change are kept.** Callers change nothing (no new input,
  permission or secret); adopting it is a bump of the pinned SHA, and the first run after the bump reviews in full.
  - **A moving base branch no longer throws a review away.** The publisher used to refuse a result when the base
    commit moved during the review ("not current · the base branch moved"). It now records the merge base and the
    patch set it reviewed, and publishes when the merge base of the head is unchanged, or when the patch of every file
    is byte-identical. Only a moved base that changed the diff still fails. Review events (`pull_request_review`)
    apply the same rule to a stored result.
  - **Carry-over to a byte-identical head.** When a new head (a merge of the base branch, a rebase) leaves the patch
    set, the description and the review settings byte-identical to those of the stored result, the gate answers
    `carry`: no analysis and no model; the review job carries the stored outcome over to the new head, notes it in
    the Pre-check comment and ends the check exactly as that outcome. The patch set includes the mode of each changed
    path at the head. Any difference reviews as before; "Re-run all jobs" always reviews from scratch. The hidden
    state line of the Pre-check comment gains `merge_base`, `patches`, `config` and `reviewed`.
  - **The screenshots section does not count as a description change.** The section that `frontend-screenshots.yml`
    writes between `<!-- screenshots:start -->` and `<!-- screenshots:end -->` is left out of the description
    fingerprint, so that edit - made with the workflow token, which starts no new run - no longer supersedes a running
    pre-check and leaves the check red. Only a section of the exact shape that workflow writes is left out, and the
    reviewer reads a fixed line in its place instead of the section, so what is reviewed is what is fingerprinted.
  Details: [docs/pre-check/PROCESS.md](docs/pre-check/PROCESS.md#carry-over-to-a-byte-identical-head).
- **`frontend-pre-check.yml`: incremental reviews.** A push of new commits on top of a commit whose complete review
  the Pre-check comment stores is reviewed like a person re-reviews a pull request: only the pull request's own
  changes since that commit (what a merge of the base branch brought in is left out; a file the base branch changed as
  well goes in whole), with the whole diff, the description and the earlier review as context. The reviewer checks
  every earlier finding again; one it does not report fixed stays in the result, and an earlier blocking finding stays
  blocking. A finding given again keeps its inline comment. The comment always says which review ran - "Reviewed the
  changes since `<commit>`" or "Full review of the pull request" with the reason - and lists the earlier findings
  fixed; the workflow resolves its own inline threads of those findings, only where nobody else replied (with the
  `pull-requests: write` the review job already has). A run that ends without a result (not finished, e.g. at the
  usage limit; not pre-checked; not current) keeps the last complete review as the anchor, so the next push still
  builds on it; its own outcome still fails and is never built on or carried over. Full reviews as before after a
  rebase or force-push, with other review settings or a new version of the workflow, after a published result that
  did not read everything, on any re-run, and when the changes since are over the new optional inputs
  `incremental_max_lines` (default 1000; `0` turns incremental reviews off) or `incremental_max_share` (default 50 %
  of the changed lines of the whole diff). The Pre-check comment gains a third hidden line, the record of the findings
  of the anchor, and the state line the anchor (`findings`, `anchor`, `anchor_merge_base`, `anchor_config`,
  `anchor_fingerprint`); the reviewer's output gains `earlier_findings` and `earlier_id`.
  - **Hardening from the security review.** A change since the earlier review without a reviewable diff that the whole
    diff does not list the same way (e.g. a rewrite whose patch since the reviewed commit is over the 150 KB cap)
    makes the run review in full instead of dropping out, and skipped lines count towards the limits. An earlier
    finding counts as fixed only when its file changed since (or, for one about the description, the description
    changed; the files are those of the increment, not what only a merge of the base branch brought in); a
    description-only edit never drops a finding about code, and threads are resolved only for that set.
    A new finding with the place and title of an earlier one is that finding. The Pre-check comment is read only
    while the workflow alone wrote and edited it (its GraphQL edit history); a comment someone else edited is not
    trusted - full review, no carry-over, no anchor, no passing review event - and is retired for a new one; the
    newest marker comment is the Pre-check comment, and every other one is retired. A
    carry-over re-anchors to the carried head. Callers must not let other workflows post pull request comments as
    `github-actions[bot]` from text a pull request controls (PROCESS.md, "What a calling repository must not do").
  Details: [docs/pre-check/PROCESS.md](docs/pre-check/PROCESS.md#incremental-review).
- **`frontend-pre-check.yml`: Dependabot's pull requests are pre-checked.** The gate no longer skips a pull request
  whose author is the Bot `dependabot[bot]` when the actor is Dependabot itself (no write-access lookup: it has no
  collaborator permission) or a person with write access; every other bot is still skipped, and so are forks. The
  reviewer is told from the API that the pull request is a dependency update and judges it by a new section of its
  instructions: what moves and how far, the breaking changes the release notes name and the uses they affect, the
  configuration and companion updates the new versions need. A change of a manifest still always needs a person, so
  such a pull request passes with the required approval of its head instead of a bypass of the ruleset. Callers change
  nothing in the workflow; for Dependabot's runs the secret `CLAUDE_CODE_OAUTH_TOKEN` must also be a Dependabot secret
  of the repository, otherwise the check fails as before ("the secret is not available"). Details:
  [docs/pre-check/PROCESS.md](docs/pre-check/PROCESS.md#dependabot).
  - **The reviewer's action lets Dependabot in.** `anthropics/claude-code-action` refused the first Dependabot run
    ("Workflow initiated by non-human actor"). The gate now names `dependabot[bot]` in a new output `bot` for a run
    Dependabot itself triggered, and the analyse job passes it as `allowed_bots` only then; every other bot stays
    refused by the action as well.
- **`frontend-ci.yml`: affected unit tests on pull requests, shards for the full suite.** New optional inputs; with
  the defaults a caller runs `unit_script` as before.
  - `unit_affected_script`: a pull request runs this script with its base commit (the first parent of the merge
    commit GitHub checks out) appended, e.g. `vitest run --coverage --changed`, so only the tests of the changed
    files and of the code that imports them run, with coverage of the changed files. A pull request that changes a
    file of `unit_full_suite_paths` (Git glob patterns; by default `package.json`, the lockfiles, the Vite and
    Vitest configuration and `tsconfig*.json`) runs the full suite instead.
  - `unit_shards` (1-8), `unit_shard_script`, `unit_merge_script`, `unit_blob_directory`: wherever the full suite
    runs it is split into jobs that each run one shard (`--shard=<i>/<n>` appended) into a blob report; the `unit`
    job merges them into one coverage report.
  - New jobs: `unit plan` chooses the mode with Git alone; `unit (affected)`, `unit (full)` or `unit <i>/<n>` run
    the tests. The check `unit` stays: it passes when they all passed and does the merge, so a ruleset that requires
    `unit` needs no change.
  - The coverage comment now says which tests ran ("Affected tests only" with the base commit, or "Full suite" with
    the shards and the reason) and comes from `frontend-ci/coverage-comment.mjs` of this repository in place of
    kcjpop/coverage-comments, whose comments it removes. Still no code of the pull request in that job.
  Details: [docs/ci/CI.md](docs/ci/CI.md#unit-tests-affected-tests-and-shards).
- **`frontend-e2e.yml`: only the specs of the areas a pull request touches.** New optional input `e2e_affected_map`;
  without it a caller runs the full suite as before.
  - The `plan` job reads the files a pull request (against its base) or a run by hand on a branch (since the merge
    base with the default branch) changes and matches them against a JSON map of the caller: the first matching rule
    sends a file to spec folders or files, to the full suite or to nothing. A push, a schedule, a run on the default
    branch, a file the map does not know and a shared file run the full suite; only files no spec sees skip the test
    jobs, and `e2e` then passes.
  - The selected paths reach Playwright as arguments, with `--pass-with-no-tests` so that a shard with none of them
    passes; projects and shards apply to them as before.
  - `frontend-ci/e2e-select.mjs` makes the choice; nothing of the pull request runs in the `plan` job.
  Details: [docs/ci/CI.md](docs/ci/CI.md#e2e-tests-only-the-specs-of-the-areas-a-pull-request-touches).
- **`frontend-e2e.yml`: the suite in jobs per project and shard, one `e2e` check.** New optional inputs; with the
  defaults a caller runs `e2e_script` in one job as before.
  - `projects`: each Playwright project named there runs in jobs of its own with `--project=<name>`;
    `browser_per_project` installs only that project's browser. `shards` now splits each project, so the jobs are
    projects times shards (`e2e chromium 1/2`, ...).
  - With more than one job, each adds `--reporter=list,blob` and uploads its blob report; when a job fails, the `e2e`
    job merges them with `playwright merge-reports` into one HTML report, the artifact `playwright-report`. This
    replaces the per-shard artifacts `playwright-report-<i>` of `shards` over 1.
  - `build_output_path`: with more than one job, a `build_script` build runs once in a new `e2e build` job and is
    shared with the test jobs as an artifact, instead of a build per job.
  - Jobs: the test jobs are now `e2e (all)` (one job) or `e2e <project> <i>/<n>`, and the new job `e2e` is the check
    to require, whatever the number of jobs; it passes when every job before it passed. A ruleset that required the
    old single `e2e` job needs no change.
  Details: [docs/ci/CI.md](docs/ci/CI.md#e2e-tests-in-several-jobs).

## 2.2.0 - 2026-11-05

Minor: two new workflows; callers of `frontend-pre-check.yml` change nothing.

- **`frontend-ci.yml`**: the checks of a front-end repository as one reusable workflow - `lint`, `typecheck`,
  `unit` (with the coverage uploaded and commented on the pull request), `build` and `storybook`, each a job that
  runs when its `package.json` script input is set. The coverage comment runs in a job of its own with
  `pull-requests: write` and no code of the pull request; every other job has `contents: read` only. Callers grant
  `contents: read` and `pull-requests: write`; no secret. Their checks are named `<caller job> / lint` and so on.
- **`frontend-e2e.yml`**: the Playwright suite - browsers cached by the installed Playwright version, optional
  shards (1-8), the app served by the Playwright configuration or by `start_script`, time limits on the steps, and
  the report and test results uploaded when a run fails. Callers grant `contents: read`; no secret.
- Both take Yarn, npm or pnpm, a Node version, a working directory, extra install arguments and plain `NAME=value`
  environment lines as inputs. The setup action and `frontend-ci/ci.sh` come from the commit of the workflow file;
  `ci.sh` checks every input and runs the package manager without a shell evaluating any input. Usage per repository:
  [docs/ci/CI.md](docs/ci/CI.md). No deployment job in either.
- `ci`: a `tests/` directory without Python tests no longer fails the run.

## 2.1.0 - 2026-10-23

Minor: callers change nothing; adding `pull_request_review` to their events is optional.

- **An approval of the head lets "needs a person" pass.** Besides a ruleset that requires an approval of the current
  head, the check now passes when the head has one: an `APPROVED` review on the head commit by a person who can write
  to the repository (write, maintain or admin; only the author association owner where the permission API cannot
  be read), not the author and not a bot, not withdrawn by a later request for changes or a
  dismissal. This covers pull requests into a branch without such a ruleset, such as stacked ones.
- **Reviews re-derive the check.** On `pull_request_review` (submitted, dismissed, edited) the gate answers `review`
  and the review job derives the check of the head again from the outcome the Pre-check comment stores for that head,
  with no new review, no secret and no writes. An event of an older head, a missing stored result, a moved base or a
  changed description does not pass. The Pre-check comment's hidden state line now also names the head, the base and
  the outcome.
  Optional for callers:

  ```yaml
  on:
    pull_request_review:
      types: [submitted, dismissed, edited]
  ```

- Issue references: a blank quoted line ends a paragraph, so backticks do not pair across it.

## 2.0.0 - 2026-10-22

- **"Needs a person" passes the check.** The outcome `human` now ends `frontend-pre-check / review` with success, a
  warning annotation "Needs a person's review: …", the `pre-check: human review` label and the heading
  "⚠️ needs a person (…)". "Changes needed", a run that did not finish and a pull request that was not pre-checked
  still fail; a merge queue entry that cannot pass gets the new failing outcome `unqueued`. No new permission: a
  separate neutral check run would have needed `checks: write` in every caller. It passes only where a ruleset on the
  base branch requires at least one approval and either dismisses stale approvals on push or requires approval of the
  most recent push (read from the branch's rulesets; classic branch protection does not count); elsewhere "needs a
  person" still fails. **Callers: require an approval of the current head in a ruleset** - it is the gate for pull
  requests that need a person - and update any text that says the check fails for them.
- **A compact Pre-check comment.** A heading with the outcome, its icon and the finding count, a one-sentence summary,
  a findings table with `file:line` links built by the workflow, the five most important decisions, up to five QA
  steps, and the details folded (finding details, all decisions, scope). The reviewer's result changes with it: a
  finding title of at most 90 characters, decisions as `lead`, `detail` and `importance`, a one-sentence `summary`
  (at most 200), at most five `qa` steps.
- **Issue references.** A number with a leading zero (`#004554`), one followed by a letter (`#12ab34`), the value of
  a colour declaration (`color: #333`) and anything inside code (any code span or fenced block) is no longer read as
  an issue reference.

## 1.1.0 - 2026-10-22

Minor: context limits that do not force a person. Callers change nothing; the outcome of some pull requests moves
from `human` to `advisory`.

- Linked issues: up to 10 are read (was 5), the ones the pull request closes first. Issues beyond the cap are listed
  as not read and no longer make the outcome `human`.
- Linked documents: one that cannot be read (missing, not on the default branch yet, at a path the pre-check does not
  fetch, in a repository the token cannot see, beyond the cap of 20) or that was cut at its size limit is listed under
  "What was not checked" with how much was read, instead of making the outcome `human`.
- Such unread linked context makes the result `advisory` at best, never `clean`. Cuts that hide the change under
  review (the diff cap, changes without a diff, CI, lock files, code owners, the description, a linked issue that
  could not be read) still need a person. The rules live in `SCOPE_RULES` of `pre-check/contracts.py`.

## 1.0.0 - 2026-10-21

The first release; the tags `v1.0.0` and `v1` point at its commit,
`a25d91d65febbc5556e2c6c0306961ac1f064ec4`. This entry was added after the tag; from the next release on, the
entry is merged first and the tag goes on that commit ([versioning](docs/INDEX.md#versioning)).

Callers pin `frontend-pre-check.yml` by that full SHA with the version as a comment
(`@a25d91d65febbc5556e2c6c0306961ac1f064ec4 # v1.0.0`), with the triggers, permissions and secret listed at the
top of the workflow file.

- `frontend-pre-check.yml`: the AI pre-check of front-end pull requests, moved from
  gi-org-pl/gi-tech-standards#19 with its history. Standards are read from gi-tech-standards at the pinned
  `standards_ref`.
- Repository setup: README, licence, code owners, templates, the `ci` workflow and Dependabot for GitHub Actions.
