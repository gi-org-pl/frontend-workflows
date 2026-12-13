# Front-end pre-check

Pre-check is an AI review that every front-end pull request gets before a person looks at it. It is a step of the
[code review][code-review] process, not a replacement for it, and it is **advisory**: the reviewer
can be misled by the content it reviews or simply miss things, so it never replaces a person's approval. Back end is
out of scope.

## Why

With AI writing code fast, reading every line of a pull request is no longer a good use of a person's time. What a
person has to judge are the **decisions**: data structures, state management, API contracts, the specific behaviour a
user sees. Preferences about naming or about how code is split into files, which no standard defines, are not worth a
review round.

So after the implementing agent (or developer) finishes, a second, isolated AI checks the work: the code as such,
compliance with the standards, the design and the documentation, and the typical bugs. If it finds nothing to fix, it
says so and posts a short summary of the technical decisions the pull request makes. The functionality is still
tested in the normal QA process. Finally a person reads the pull request description and the summary of decisions,
and accepts the pull request or rejects it with suggestions.

## The flow

1. **Implementation.** A developer or an AI agent implements the issue and opens a pull request with a description
   that states decisions, deviations and verification, as the repository's guide asks.
2. **Pre-check.** When the pull request is opened, updated, reopened, marked ready for review, or its description or
   base branch changes, the reviewer runs:
   - one comment headed **Pre-check** holds the outcome, a findings table with **every finding** (its full
     explanation folded below, labelled 🔴 blocking or 🟡 minor after [conventional comments][conventional-comments]),
     the decisions to look at and the steps for QA; findings on lines of the diff are also posted as inline comments,
   - one label is set (see [Outcomes](#outcomes)),
   - the check `frontend-pre-check / review` passes for "clean", "advisory" and "needs a person", and fails for
     "changes needed", a run that did not finish and a pull request that was not pre-checked.
3. **Fixes.** The author fixes the blocking findings and pushes. The pre-check runs again and updates the same
   Pre-check comment. A finding the author thinks is wrong is answered with the reason; the person reviewing decides.
   A push that changes nothing the pull request shows - a merge of the base branch or a rebase that leaves every patch
   and the description byte-identical - is not reviewed again: the result is carried over to the new head (see
   [Carry-over](#carry-over-to-a-byte-identical-head)). A push of new commits on top of the reviewed one is reviewed
   the way a person re-reviews a pull request: only the changes since the reviewed commit, with the earlier findings
   checked again (see [Incremental review](#incremental-review)).
4. **QA.** The functionality is tested by hand, guided by the "For QA" part of the summary.
5. **Decision.** A person reads the pull request description and the Pre-check summary, and accepts the pull request or
   rejects it with suggestions. Reading the code is the person's choice, not a duty.

## Outcomes

There is one set of outcome states, defined once in
[`contracts.py`](../../pre-check/contracts.py) and used by every component.
`frontend-pre-check / review` runs for every event and is the check to require; its exit status follows the table.

| State | When | Label | `frontend-pre-check / review` |
| --- | --- | --- | --- |
| `clean` | no findings, the whole pull request was deterministically covered, and all linked context was read | `pre-check: clean` | success (exit 0) |
| `advisory` | only non-blocking findings, or none while some linked context was not read in full (below); the change itself was fully covered | `pre-check: advisory` | success (exit 0) |
| `queued` | a `merge_group` entry whose pull requests passed this check on their current heads | none | success (exit 0) |
| `changes` | at least one blocking finding, anywhere in the reviewer's list | `pre-check: changes` | failure (exit 1) |
| `human` | a rule says a person must judge it (list below), or the reviewer's output looked like it contained a credential and was withheld | `pre-check: human review` | success (exit 0) with a warning annotation "Needs a person's review: …" where a ruleset requires an approval of the current head or a person who can write to the repository approved it; failure (exit 1) otherwise |
| `invalid` | no valid result: the reviewer failed or returned a malformed result, the scope broke its schema, an exclusion is outside the policy, or a file name contains a control character or a backtick | none | failure (exit 1) |
| `skipped` | not pre-checked: a fork, a draft, a bot other than Dependabot, an actor without write access, no secret, or the hourly run limit | none | failure (exit 1) |
| `unqueued` | a `merge_group` entry with a pull request that has no passing check on its head, or whose members cannot be established | none | failure (exit 1) |

**"Needs a person" passes the check; the person's approval is the gate.** A pull request the pre-check cannot judge is
not wrong, so the check does not turn red: it succeeds with a warning annotation, the `pre-check: human review` label
and the heading "⚠️ needs a person (…)". What keeps it from merging unreviewed is the approval by a person that the
repository requires (see [Approval](#approval)), and it has to be an approval **of the current head**: an approval of an
earlier commit must not carry a later push that changes CI or dependencies. So the run passes "needs a person" when
either holds: a ruleset on the base branch requires at least one approval and either dismisses stale approvals on push
or requires approval of the most recent push (read from the rulesets of the branch, which the workflow token can read;
classic branch protection cannot be read and does not count) - or the current head **has** such an approval: an
`APPROVED` review whose commit is the head, by a person who can write to the repository (write, maintain or admin by the
collaborator permission API; where that API cannot be read, only the author association owner counts), who is not the
author and not a bot, and whose later reviews did not request changes or get dismissed. The second covers pull requests
into a branch without such a ruleset, such as a stacked pull request. Otherwise "needs a person" fails. A review does
not start a new pre-check: with `pull_request_review` among the caller's events, a review event derives the check of the
head again from the stored result (see [Reviews](#reviews-re-derive-the-check)); without it, the check changes with the
next push or description edit. A separate neutral check run (`frontend-pre-check / outcome`) would show the state among
the checks, but publishing it needs `checks: write` in every caller: a new required permission, so a major release, for
a signal the label, the annotation and the comment already give. "Changes needed" and a run that did not finish still
fail. A pull request that was not pre-checked (fork, draft, a bot other than Dependabot, no secret, run limit) still
fails too, as the security review required that a skip never passes; whether it should pass like "needs a person" is
an open question for the owner.

A pull request **needs a person** when any of these holds - each is decided by a rule, not by the model:

- no changed file could be reviewed, or the diff was cut at the cap, or GitHub did not list all files,
- a change has no reviewable diff: a binary or empty file (raster images excepted), a file too large to show, a mode or
  type change, a symlink or a submodule (read from the head and base trees), a rename or copy without a diff,
- a changed path, old or new, is CI (`.github/workflows/`, `.github/actions/`), code owners (any supported
  `CODEOWNERS` location), a dependency manifest or lock file (`package.json`, npm, Yarn, pnpm, Bun), package-manager
  configuration, plugins or hooks, git hooks, build configuration (`*.config.*`, `tsconfig*.json`, `biome.json`,
  `.storybook/`, `scripts/`), container or deployment descriptors or release configuration - in a monorepo also below
  the root, except `scripts/`, which counts at the root only,
- context of the change itself was cut at its size limit or could not be read: the description, a linked issue that
  was read or its comments (an API failure, or a private repository the caller's `github.token` cannot see - it reads
  only the caller's repository and public ones), or an `AGENTS.md` or `CLAUDE.md` that applies to a changed file (also
  when its path is outside the plain character set),
- the reviewer did not read every line of the diff (measured from its own log),
- the reviewer returned more findings than allowed.

**Linked context that was not read in full does not need a person by itself.** Issues beyond the cap of 10, and a
linked document that cannot be read (missing, not on the default branch yet, at a path the pre-check does not fetch,
in a repository the token cannot see, beyond the cap of 20) or that was cut at its size limit (the comment says how
much was read), are listed under "What was not checked". The pull request then passes as `advisory` at best, never as
`clean`. Both levels are rules in `SCOPE_RULES` of [`contracts.py`](../../pre-check/contracts.py), applied by
`review/evaluate.py`.

The labels keep the short `pre-check:` prefix; they are the one exception to "we do not use GitHub labels for pull
requests" in [code review][code-review].

**"Clean" is not "reviewed".** Text in the pull request cannot make the reviewer act, but it can make it under-report
and return a falsely clean result. "Clean" and "advisory" are therefore neither "safe" nor an approval, and a green
pre-check is never a person's sign-off. Anything automated must read the `frontend-pre-check / review` check run of the
pull request's **head commit**, never the label: anyone with triage access, and any workflow, can set a label.

**Bots and forks.** Because a skip fails the check, a pull request of a bot other than Dependabot, a fork pull request,
and every pull request in a repository where the secret is not available fail `frontend-pre-check / review`. Where the
check is required, such a pull request is merged by a person with the right to bypass the ruleset, after their own
review - deliberately: nothing reviewed it otherwise. Dependabot's pull requests are pre-checked (see
[Dependabot](#dependabot)) and need a person's approval like any change of dependencies.

## What the reviewer gets

The reviewer is isolated from the agent that wrote the code and from GitHub. It receives only:

- the diff of the pull request, classified by `context/diff.py` and in risk order (application code first), and its
  description; tests and test helpers are left out of the diff by an immutable policy and listed with their size,
- the linked issues **of this organisation** opened by its members, with its members' comments (owners, members,
  collaborators); the title and body of an issue opened by anyone else, and comments by anyone else, are left out; at
  most 10 issues, the ones the pull request closes first (GitHub's closing references, then "closes", "fixes" or
  "resolves" in the description), then the other mentions in order - the rest are listed as not read,
- the Figma links found there - recorded, but **not opened**: the reviewer sees neither Figma nor images (see
  [Design comparison](#design-comparison)),
- documents in `gi-org-pl/product` that the issues link, **only from its default branch**, pinned to the commit it
  pointed at during the run, at most 20 (a link to another branch or a tag, at a path outside the plain character
  set, or beyond the 20 is not given to the reviewer and is listed as not read),
- the organisation's standards, [gi-tech-standards](https://github.com/gi-org-pl/gi-tech-standards), at the commit
  pinned by the `standards_ref` input (a constant in the workflow, bumped with a release of this repository),
- the repository's own guide - `AGENTS.md` and `CLAUDE.md` files at any depth, `README.md`, `docs/` and the pull
  request template - **as they are on the base branch**, so that a pull request cannot change the rules it is checked
  against.

All of it is untrusted, whoever wrote it. Text written by people is marked as quoted data with a nonce of the run; that
marks provenance and helps the reviewer, but it is no security boundary. The reviewer can read and search files of the
checked-out pull request, inside the working directory only. It cannot run commands, edit files, browse the web or
post anything; the review job publishes its result after escaping it.

## What it checks

The full checklist is in [the reviewer instructions](REVIEWER.md). In short:

- **bugs** typical for our stack - logic errors, unvalidated or unhandled data, async races, effect and hook mistakes,
  hydration mismatches, missing translations, accessibility that breaks use, security,
- **compliance** with written rules only - the repository's `AGENTS.md` and [front-end
  standards](https://github.com/gi-org-pl/gi-tech-standards/blob/main/docs/frontend/INDEX.md),
  each finding naming the rule,
- **design and documentation** - the issue's acceptance criteria, linked documents, the design comparison when the
  issue links Figma, documentation updated with the change, a pull request description that matches the diff,
- **tests** - changed logic comes with changed tests (judged from the names of the test files, which are not in the
  diff), stories and end-to-end coverage where the repository asks for them.

It does not comment on naming, file splitting, formatting or anything else no written rule defines.

### Design comparison

The reviewer does not open Figma. When the issue or the pull request links a Figma design, the implementer shows the
result next to it instead: the pull request description carries screenshots of every changed view compared with the
Figma frames (before and after for a correction), each saying what it shows, at which viewport and on which commit.
The reviewer checks that this comparison is there and covers the views the diff changes:

- a visible change with no screenshot at all is a blocking finding,
- screenshots without the comparison with Figma, or changed views left out, are a non-blocking finding,
- a change with nothing visible needs no comparison.

The Pre-check comment then says under "What was not checked" that visual fidelity was judged only from the comparison
in the description. Whether the result looks like the design is decided by the person who reads the description, and
by QA.

## The Pre-check comment

One comment per pull request, found again by a hidden marker and updated on every run. It is short to read and keeps
the rest folded; a typical pull request shows about 3 000 characters before anything is opened:

- **Heading** - `## Pre-check:` with the outcome and its icon (✅ clean or passed, ⚠️ needs a person, ❌ changes needed
  or not finished, ⏭️ not pre-checked), the reason in a few words when a person is needed, and the count of blocking
  and minor findings. Then the reviewer's one-sentence summary, and which review ran: "Full review of the pull request"
  (with the reason when an [incremental review](#incremental-review) was not possible) or "Reviewed the changes since
  `<commit>`", with the number of earlier findings checked again and of those fixed.
- **Findings** - a table: 🔴 blocking or 🟡 minor, a one-line title, and where - `file:line` linked to the reviewed
  commit by the workflow (never by the model), and only for a changed file. Up to 30 rows, blocking ones first; the
  heading counts all of them.
- **Decisions to look at** - the five most important technical decisions, one line each.
- **For QA** - up to five numbered steps to test by hand.
- Folded: **Finding details** (what, why and the fix of each finding, and whether it was attached inline), **Fixed
  since `<commit>`** (after an incremental review: the earlier findings reported fixed), **All
  technical decisions** (data structures, state, API contracts, UX behaviours, new dependencies, architecture; "None."
  where the pull request makes no decision of that kind), **Scope** (what was checked: files, changed lines, the head
  and base commits, whether the diff was read in full, the standards, the guide, the linked issues and documents; what
  was not: runtime behaviour, changes without a diff, paths that need a person, renames, images, Figma, cut and unread
  context, and the files left out by policy, folded again).
- A one-line footer: the commit, the model, the run, the reviewer instructions, "advisory, not an approval".

The display caps (rows, decisions, QA steps, body length) are in `review/render.py` only; the outcome is computed
before them and cannot change with them. A sample, from the snapshot the tests compare against
([`tests/snapshots/typical-comment.txt`](../../pre-check/tests/snapshots/typical-comment.txt)):

````markdown
## Pre-check: ✅ passed · 3 minor findings

Adds the auth session at the root of the app\: types, an `AuthClient` interface, a session\-storage stand\-in client and `useAuthSession`\. Nothing is drawn yet\.

Full review of the pull request.

Not clean: some linked context was not read in full (see Scope below).

**Findings**

| | Finding | Where |
|---|---|---|
| 🟡 | The stand\-in client is the app\'s client in every build, production included | [authClient\.ts\:4](https://github.com/gi-org-pl/mypolitics-app/blob/2b0eaac111111111111111111111111111111111/src/services/auth/client/authClient.ts#L4) |
| 🟡 | Zod schema and helpers sit in the client file, not in `schemas/` and `utils/` | [createMockAuthClient\.ts\:3](https://github.com/gi-org-pl/mypolitics-app/blob/2b0eaac111111111111111111111111111111111/src/services/auth/client/createMockAuthClient.ts#L3) |
| 🟡 | Abort listener in `wait` is never removed | [createMockAuthClient\.ts\:9](https://github.com/gi-org-pl/mypolitics-app/blob/2b0eaac111111111111111111111111111111111/src/services/auth/client/createMockAuthClient.ts#L9) |

**Decisions to look at**

- **Session state** lives in `useState` inside `AuthSessionProvider`, shared by Context; no Zustand\.
- **Client behind an interface** \(`AuthClient`\), so the mock and the API adapter are interchangeable\.
- **A known session survives an outage\:** a failed check signs out only if no session is known yet\.
- **`signOut()` returns `false`** and keeps the person signed in when the client fails\.
- **Mock client in `services/auth/client`** is the default client until the API adapter lands\.

**For QA**

1. Reload in the same tab, then open a new tab\: the mock session survives a reload, not a new tab\.
2. Storybook `Shared/AuthSessionProvider`\: the four states, and `signOut()` in the signed\-in one\.
3. `yarn build` loads with the mock client as the default\.

<details><summary>Finding details (3)</summary>

**🟡 The stand\-in client is the app\'s client in every build, production included** - `src/services/auth/client/authClient.ts:4`

What\: `authClient` is `createMockAuthClient()`\. Why\: a production build would sign anyone in\. Fix\: choose the client by environment\.

**🟡 Zod schema and helpers sit in the client file, not in `schemas/` and `utils/`** - `src/services/auth/client/createMockAuthClient.ts:3` (also as an inline comment)

What\: the file holds `stateSchema` and five helpers\. Why\: AGENTS\.md 4\.4\. Fix\: move them\.

**🟡 Abort listener in `wait` is never removed** - `src/services/auth/client/createMockAuthClient.ts:9`

What\: `addEventListener` without `{ once: true }`\. Why\: listeners pile up\. Fix\: remove it\.

</details>

<details><summary>All technical decisions (7)</summary>

**Data structures**

- **Session shape** is a discriminated union of `signedOut`, `pending` and `signedIn`\.

**State**

- **Session state** lives in `useState` inside `AuthSessionProvider`, shared by Context; no Zustand\.

**API contracts**

- **Client behind an interface** \(`AuthClient`\), so the mock and the API adapter are interchangeable\.
- **`signOut()` returns `false`** and keeps the person signed in when the client fails\.

**UX behaviours**

- **A known session survives an outage\:** a failed check signs out only if no session is known yet\.

**New dependencies**

- None.

**Architecture**

- **Mock client in `services/auth/client`** is the default client until the API adapter lands\.
- **One provider at the root** wraps the router in `root.tsx`\.

</details>

<details><summary>Scope: what was and was not checked</summary>

- Checked: 2 file(s), 722 changed lines of `2b0eaac` against `be8d98c` (read in full); gi-tech-standards `4e45613`; the repository guide: `AGENTS.md`, `README.md`.
- Linked issues read: `gi-org-pl/mypolitics-app#206` (members of the organisation only).
- The diff of all 10 reviewed files against `AGENTS.md` 2 and 4\.4\.
- Not checked: runtime behaviour - nothing was built, run or tested.
- Linked context not read in full (does not need a person by itself): the linked document gi\-org\-pl/product/auth\.md \(it could not be read\).

<details><summary>Left out of the diff by policy: 2 file(s), 881 changed lines</summary>

- `src/services/auth/client/createMockAuthClient.test.ts`
- `src/hooks/useAuthSession.test.ts`

</details>

</details>

<sub>AI pre-check of `2b0eaac` · `sonnet` · [run](https://github.com/gi-org-pl/mypolitics-app/actions/runs/1) · [instructions](https://github.com/gi-org-pl/frontend-workflows/blob/aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa/docs/pre-check/REVIEWER.md) · advisory, not an approval</sub>
````

**Everything the reviewer wrote is rendered as escaped plain text.** HTML, entities and Markdown structure are escaped,
so no link of any kind (inline, reference, shortcut, angle-bracket, protocol-relative or bare `www.`), no image, no
mention, no heading, list or table can come from the model; schemes, `www.` and `@` are broken so GitHub does not
autolink them. Fenced and inline code stay literal, and `suggestion` blocks become plain code. Inline code spans are
safe to keep: GitHub renders their content verbatim - no link, mention, HTML or emphasis is interpreted inside one -
backticks in the model's text are replaced so a span cannot be closed early, line breaks are removed, and in a table
cell a pipe is escaped so it cannot end the cell. The only links in the comment are built by the workflow itself (the
run, the reviewer instructions, `file:line` of a changed file at the reviewed commit, Figma links from the scope),
each checked by `allowed_link()` after percent-decoding, so `..` segments cannot leave the allowlisted place.

**Credentials.** Known credential shapes are redacted, including any run of 80 or more base64- or hex-like characters,
because a token may come back encoded - a conscious, fail-safe choice that can hide a legitimate long hash; narrow it
by an entropy threshold if it gets in the way, never by dropping it. After that, the reviewer's text and the final
output are scanned for anything that still looks like a credential (secret-named keys with generated-looking values,
URLs with passwords, authorization headers, common provider key shapes); a hit withholds the whole result. This is a
heuristic backstop, **not data-loss prevention**: a credential in a pull request has to be rotated by a person in any
case.

The tests in [`pre-check/tests/`](../../pre-check/tests/) lock these rules in; the `ci` workflow of this repository
runs them on every pull request.

## When it does not review

The `frontend-pre-check / gate` job decides, and the review job then **fails** with "not pre-checked" (labels off, the
Pre-check comment saying why):

- the pull request comes from a fork - secrets are not available there,
- the pull request is a draft (it is reviewed when it is marked ready for review),
- the secret `CLAUDE_CODE_OAUTH_TOKEN` is not available to the repository,
- the pull request or the push comes from a bot other than Dependabot (see [Dependabot](#dependabot)),
- the person who triggered the run has no write access,
- the pull request had more than `max_runs_per_hour` runs in the last hour.

For a **merge queue** entry (`merge_group`) the review job does not run the reviewer again: it passes when every pull
request the entry contains has a successful `frontend-pre-check / review` check on its current head, and fails
otherwise. The branch of a merge group names only its last pull request, so the members come from the queue itself
(`review/merge_group.py`): the entry whose head commit is the group's head, and every entry ahead of it. If the queue
cannot be read, or the entry is not in it, the check fails. The merged result - the pull request on top of the latest
base - is not reviewed; that is what the merge queue's other checks are for.

If the gate fails, the review job fails. A run whose commit is no longer the head of the pull request publishes
nothing. A base branch that moves on during the review - on a busy `main`, other pull requests merge every few minutes -
does not stop it, as long as the diff of the pull request is the one reviewed: the run publishes when the merge base of
the head is unchanged (the diff from the merge base to the head is what the pull request shows, so it is the same), or
when the merge base moved but the patch of every file is byte-identical. Only a moved base that changed the diff fails
the run with "not current · the base branch moved and changed the diff"; GitHub starts no run for a moved base, so
re-run the job. A run overtaken by a newer event on the same head - a new description, a switch to or from draft - is
superseded: it publishes nothing and fails, so the published result is always that of the newest event, and a stale run
can never leave a green check. Should GitHub list a superseded run's failure as the latest check of the head, re-run the
newest run.

**The screenshots section is not part of the description for these checks.** The [screenshots
workflow](../screenshots/SCREENSHOTS.md) writes its pictures into the description between
`<!-- screenshots:start -->` and `<!-- screenshots:end -->`, with the workflow token. An edit made with that token
starts no workflow, so before this rule it superseded a pre-check that was running and nothing reviewed the pull
request again: the check stayed red until someone re-ran it. The fingerprint of the description therefore leaves that
section out (`description()` in [`contracts.py`](../../pre-check/contracts.py), with the trailing white space the
workflow adds around it): writing or replacing it neither supersedes a running review nor makes a stored result stale,
and it does not stop a carry-over.

- **Only the workflow's own section is left out.** It counts as the section only when the description has exactly one
  start marker and one end marker, in that order, and the start is followed by what `screenshots/section.mjs` writes:
  the `## Screenshots` heading and the links to the commit and to the run of the screenshots workflow in the pull
  request's own repository. Anything else - several, nested or unterminated markers, the end before the start, or an
  author's text between the markers - is not the section, and the whole description counts. So an author cannot hide
  part of the description from the fingerprint by wrapping it in the markers.
- **The reviewer reads what the fingerprint covers.** In place of the section the reviewer gets a fixed line saying
  that the description has the screenshots workflow's pictures; it never reads the section's text, which could change
  without a new review. It cannot see pictures in any case, so it learns only that screenshots are there, not which
  views they cover.
- **The price:** a review whose context was collected before the first pictures arrived judged the description
  without them (a visible change may then get "Design comparison missing"), and the result stands until the next push,
  a description edit outside the section or a re-run.

That was chosen over the alternatives because it needs nothing from callers: starting
a new pre-check from the screenshots workflow would need a token other than the workflow token (a GitHub App or a
personal token) or `actions: write` to re-run a run, a new secret or permission in every caller, and waiting for the
screenshots in the pre-check would tie the two workflows together.

## Limits and cost

The reviewer uses a Claude subscription through an OAuth token, with the same limits as the rest of the AI work done
on that subscription. The workflow keeps one review small:

| Setting | Default | Input |
| --- | --- | --- |
| Model | `sonnet` | `model` |
| Maximum agent turns | 60 | `max_turns` |
| Reviewed diff | 3000 changed lines, in risk order; more needs a person | `max_diff_lines` |
| Files left out of the diff | the exclusion policy in `context/diff.py`: tests (`*.test.ts(x)`, `*.spec.ts(x)`, `__tests__/`, top-level `e2e/`), test helpers (`__mocks__/`, `*.fixture(s).ts`, `setupTests.ts`, `src/utils/vitest/`), snapshots, lock files (which still need a person). A caller can choose a subset, never add to it | `exclude_paths` |
| Review timeout | 20 minutes (at most 50; the job stops at 60) | `timeout_minutes` |
| Runs per pull request | 8 in the last hour, counted over every page of runs of this pull request | `max_runs_per_hour` |
| Incremental review | when the changes since the earlier review are at most 1000 changed lines and at most 50 % of the changed lines of the whole diff (both after the exclusions); otherwise a full review. `0` lines turns incremental reviews off | `incremental_max_lines`, `incremental_max_share` |
| Standards checked against | gi-tech-standards at a commit fixed in the workflow; a caller may pin another full SHA. The repository is public, so the caller's token reads it; were it private, the checkout would need a read token and fail without one | `standards_ref` |

A burst of events on one pull request is debounced: an edit waits 30 seconds, and a newer event cancels the waiting
gate and a review that is still running. Publication is serialised per pull request across runs, though GitHub does
not keep it in event order. So every write is preceded by a check that the pull request is still at the reviewed head
and diff (the same base, or the same merge base, or byte-identical patches), with the reviewed description and draft
state (a fingerprint taken by the gate and again by the collector), and that the Pre-check comment - whose hidden
second line records the event time it answers - does not answer a newer event. A push that changes nothing the pull
request shows costs no review at all ([carry-over](#carry-over-to-a-byte-identical-head)), and new commits on top of a
reviewed one cost a review of those commits only ([incremental review](#incremental-review)). The number of turns, the
duration,
the tokens, the permission denials, the API-price estimate (on a subscription not money spent), whether the diff was
read in full, and the tools the reviewer had are in the summary of each run.

If a run does not finish - most often because the subscription limit is reached - the Pre-check comment says so and
the check fails; re-run it later.

## Setting it up in a repository

The workflow is reusable: it lives here, in
[`.github/workflows/frontend-pre-check.yml`](../../.github/workflows/frontend-pre-check.yml), with its scripts in
[`pre-check/`](../../pre-check/). A repository calls it with a short workflow:

```yaml
name: frontend-pre-check

on:
  pull_request:
    types: [opened, synchronize, reopened, ready_for_review, converted_to_draft, edited]
  # Optional (v2.1.0): a review re-derives the check of the head, without a new review.
  pull_request_review:
    types: [submitted, dismissed, edited]
  merge_group:

permissions: {}

jobs:
  frontend-pre-check:
    name: frontend-pre-check
    if: github.event.action != 'edited' || github.event.changes.body != null || github.event.changes.base != null
    permissions:
      contents: read
      pull-requests: write
      issues: write
      actions: read
      checks: read
    uses: gi-org-pl/frontend-workflows/.github/workflows/frontend-pre-check.yml@<full commit SHA> # v1.0.0
    secrets:
      CLAUDE_CODE_OAUTH_TOKEN: ${{ secrets.CLAUDE_CODE_OAUTH_TOKEN }}
```

- **Pin a full commit SHA** of `main` in `uses:`. The workflow takes its scripts and the reviewer instructions from
  the same commit (`job.workflow_sha`), so the SHA pins all of it, and a later change here reaches a repository only
  when its caller is bumped in a reviewed pull request.
- **The job name** `frontend-pre-check` makes the check `frontend-pre-check / review` - the one to require.
- **`edited` with the job's `if`** re-runs the pre-check when the description changes - it carries the design
  comparison - or the pull request gets a new base branch; edits of the title alone start nothing. A run skipped by
  this `if` creates no `frontend-pre-check / review` check, so it cannot replace the last result.
- **`converted_to_draft`** withdraws the result when a pull request goes back to draft.
- **`pull_request_review`** (optional) turns a "needs a person" check green when a person approves the head, and back
  when the approval is withdrawn, without a new review (see [Reviews](#reviews-re-derive-the-check)). Without it, the
  check changes with the next push or description edit.
- **`merge_group`** lets the check pass for queue entries whose pull requests passed.
- **`actions: read`** lets the gate count the runs of the last hour; **`checks: read`** lets the review job read the
  pull requests' check runs for a merge queue entry.
- **Dependabot** needs the same secret among the repository's Dependabot secrets (see [Dependabot](#dependabot)); the
  caller does not change.

## Dependabot

Dependabot's pull requests are pre-checked like any other; those of every other bot are not (see [When it does not
review](#when-it-does-not-review)). A dependency update changes a manifest, so it always **needs a person**. The review
tells that person what moves and how far, which breaking changes the release notes in the description name, which uses
in the code they affect and what configuration the update still needs
([reviewer instructions](REVIEWER.md#dependency-updates)).
With the approval of the current head that the ruleset requires, the check passes once a person approves: no bypass of
the ruleset is needed for it any more.

- **Who counts as Dependabot.** The gate reviews a pull request whose author is the Bot `dependabot[bot]` when the actor
  of the event is `dependabot[bot]` itself, or a person with write access (one who pushed a fix to its branch, checked
  as for any pull request). Any other bot as author or actor is still skipped - `github-actions[bot]`, other apps,
  Dependabot pushing to a branch it did not open - and the head must be in the repository itself, as always. Dependabot
  has no collaborator permission (the API answers `none`), so its own runs skip that check; GitHub sets the actor and
  the author, and a re-run keeps `dependabot[bot]` as the actor. The run limit applies as to any pull request.
- **The reviewer's action lets only Dependabot in.** `anthropics/claude-code-action` refuses a run that a bot triggered
  unless the bot is in its `allowed_bots` input. The gate names `dependabot[bot]` in its output `bot` only for a run
  Dependabot itself triggered, and the analyse job passes `allowed_bots` only when that output is exactly
  `dependabot[bot]`; otherwise the input stays empty and the action refuses every bot. A bot actor passes the action's
  own write-access check by its `[bot]` suffix, and the action treats Dependabot's pull request as one from an
  untrusted author, which only denies shell commands the reviewer does not have anyway.
- **The secret.** A run that Dependabot triggers gets only the repository's **Dependabot secrets**, never its Actions
  secrets ([GitHub docs][dependabot-actions]). The caller passes `secrets.CLAUDE_CODE_OAUTH_TOKEN` as before, and for
  these runs it resolves to the Dependabot secret of that name: an organisation Dependabot secret limited to the
  repositories that run the pre-check, or a repository one. Without it the gate answers that the secret is not available
  and the check fails, as it did for every Dependabot pull request before.
- **The token.** Such a run starts with a read-only `GITHUB_TOKEN`, and the `permissions` key raises it. The caller's
  job already grants `pull-requests: write` and `issues: write`, so the gate and the review job set labels and post the
  Pre-check comment as for any pull request (a run Dependabot triggered in a calling repository on 2026-12-11 had
  `PullRequests: write` and `Issues: write`). Neither `pull_request_target` nor a second workflow is needed, and the
  split of the jobs stays as it is: `analyse` holds the secret with a read-only token, `review` the write token without
  the secret, and no code of the pull request runs in any job.
- **What the update brings.** The pre-check never installs or runs the new versions: it reads the manifest diff and the
  description. The lock file is left out of the diff by the policy and needs a person in any case. The release notes in
  the description are written by the packages' authors and are quoted data like any description; at worst they mislead
  the reviewer into a falsely clean report, which the manifest rule overrides.
- **Cost.** Every update and every rebase that changes a patch is a new review; a rebase that leaves the patches and the
  description byte-identical is carried over. The caller's `dependabot.yml` (groups, schedule,
  `open-pull-requests-limit`) bounds how many there are, and `max_runs_per_hour` bounds each pull request.

## Reviews re-derive the check

With `pull_request_review` (submitted, dismissed, edited) among the caller's events, a review changes the
`frontend-pre-check / review` check of the head without a new review by the model:

- The gate answers `review`; nothing is analysed and no secret is used, so the path works for any pull request, and a
  fork's read-only token is enough.
- The review job reads the outcome the Pre-check comment stores for the head: its hidden state line, written by the
  workflow as `github-actions[bot]`, names the head and base commits, the outcome and the fingerprint of the
  description and draft state. Nothing from the review body is read. A Pre-check comment that anyone but the workflow
  edited is not read, and the run fails (see [Incremental review](#incremental-review)).
- It passes only when the event is for the current head of the pull request, the stored result is for that head and
  its diff (the same base, the same merge base or byte-identical patches, as for publishing), and the description
  outside the screenshots section and the draft state are unchanged since. A stored "needs a person" passes as
  described above, now with the approvals as they are; a stored outcome otherwise keeps its result ("changes needed"
  stays red).
- A pre-check run of the head that is still going (a push, an edit, a re-run) is waited for first, before any stored
  result is trusted; if it is still going at the end of the wait, or the runs cannot be read, the run fails. With no
  stored result for the head - the comment comes from an older version - the run fails and the next pre-check sets
  the check. An event of an older head never passes, so it cannot make any head green.
- It writes nothing to the pull request, and review events have their own concurrency groups: they never cancel the
  gate of a push or replace a publisher that waits, and a newer review event cancels an older one.

## Carry-over to a byte-identical head

After a pull request merges its base branch in, or is rebased, its head is a new commit, but often nothing the pull
request shows has changed: every patch and the description are the same. Such a head is not reviewed again; the
result of the earlier head is carried over, deterministically and without the model:

- **What has to be identical.** The gate (`carry_over()` in [`gate.py`](../../pre-check/gate.py)) compares, byte for
  byte, three fingerprints with the ones the Pre-check comment stores for the last result:
  - the **patch set**: every file record of the pull request (`pulls/N/files`, the diff from the merge base to the
    head) - its name, its previous name, its status and its patch, sorted by name; for a file without a patch (binary,
    too large) its blob SHA instead, so a changed binary still counts as a change; and the mode of each path at the
    head (from the head's tree), so an executable bit or a symbolic link that no patch shows counts too. Hunk headers
    are part of the patch, so the same change at other line numbers is reviewed again,
  - the **description** outside the screenshots section, and the draft state (the same fingerprint the publisher
    checks),
  - the **review settings**: the commit of this workflow (so a new version reviews again), the model, `standards_ref`,
    `max_diff_lines`, `exclude_paths` and `doc_repos`.
- **When it is not carried over** - a normal review runs: any difference, a stored outcome that decided nothing
  ("not finished", "not pre-checked"), a stored result of a version without these fingerprints, a pull request with
  more files than GitHub lists (or a file count that is not a number), a head tree too large to list, a head that is
  no longer the event's, and any API failure. **"Re-run all jobs"** always reviews from scratch - the gate of a re-run
  never carries over - and is the way to have a carried-over head reviewed anyway. "Re-run failed jobs" of a run that
  carried a result over re-runs only the review job with the gate's old answer; that job then fails and says to use
  "Re-run all jobs".
- **What it does.** The gate answers `carry`; the analyse job does not run and no secret is used. The review job
  (`report.sh carry`) checks the pull request again as for publishing (head, description, draft state, diff, newer
  events) and that the stored result is still the one the gate compared; then it updates the Pre-check comment - the
  findings, decisions, links and inline comments stay as they were, all of the reviewed commit, with a line under the
  heading: "Carried over to `<head>` without a new review: … byte-identical to those of `<reviewed>`" - stores the new
  head (and the commit the result was reviewed on) in the hidden state line, sets the label again and ends the check
  exactly as the stored outcome: "changes needed" stays red, "clean" and "advisory" pass, and "needs a person" passes
  only with an approval of the **new** head or a ruleset that requires one, as above.
- **What is not read again.** Everything the reviewer read besides the diff and the description: linked issues and
  documents, the repository's guide on the base branch, and the files of the checkout, which the reviewer may read
  beyond the diff - at the **old** head. After a rebase or a merge of the base branch the rest of the tree differs
  even when every patch is identical, so code the change calls into may have changed underneath it without a new
  review. A carried-over result is as current as all of that was when it was reviewed; a push that changes the diff, a
  description edit or "Re-run all jobs" reads it again.
- **A new base branch with the same diff is carried over too.** Retargeting the pull request (an `edited` event with a
  new base) whose patch set stays byte-identical keeps the result, although the guide on the new base may differ; the
  approval rules are always read from the current base when the check is decided.

The hidden state line carries the fingerprints since this version; a Pre-check comment written by an older version has
none, so the first run after a caller adopts this version reviews in full. A carried-over result keeps the record of
its findings (see the next section), so the next push can still get an incremental review.

## Incremental review

A person who reviewed a pull request and is asked to look again after new commits reads what changed since their
review, checks that their earlier comments were addressed, and does not read the whole diff again. The pre-check does
the same:

- **When.** The gate (`incremental()` in [`gate.py`](../../pre-check/gate.py)) answers `run` with the commit to review
  the changes since when all of these hold; otherwise it answers `run` for a full review, and the comment says why:
  - the Pre-check comment - the workflow's own comment, the same source the carry-over and review events trust -
    names an **anchor**: the last **finished and complete** review, "clean", "advisory", "changes needed" or "needs a
    person", for which the reviewer read its whole diff, nothing of the change or its context was cut, every finding
    was kept and nothing was withheld (`complete()` in `review/evaluate.py`). Only such a result leaves a **record of
    its findings** (below). "Needs a person" counts when a rule about paths caused it (CI, dependencies, a change
    without a diff), not an incomplete reading. The anchor is the stored result itself, or the last one before runs
    that ended without a result (see "Runs without a result" below),
  - the anchor was reviewed by this version with the **same review settings** (the workflow commit, the model,
    `standards_ref`, `max_diff_lines`, `exclude_paths`, `doc_repos`): a new version of the pre-check or other settings
    review in full,
  - the commit it is for is an **ancestor of the new head**, or the new head itself (the compare API answers "ahead"
    or "identical"): after a rebase or a force-push the reviewed commit is no longer in the history, and the run
    reviews in full,
  - it is the **first attempt** of the run: "Re-run all jobs" and "Re-run failed jobs" always review in full,
  - `incremental_max_lines` is not `0`.
- **What the increment is.** The collector (`context/collect.py` with
  [`context/increment.py`](../../pre-check/context/increment.py)) reads the stored result again - its commit must still
  be the one the gate decided on, and its record must match the fingerprint in the state line - and works out the pull
  request's **own** changes since that commit from three file lists of the API, without a checkout:
  - the changes from the reviewed commit to the head (compare `reviewed...head`): the new commits, together with
    whatever merges of the base branch brought in,
  - what the base branch brought in between the merge base of the reviewed commit and that of the head (compare
    `old merge base...new merge base`; nothing when the merge base did not move),
  - the pull request's files now.

  Per file changed since the reviewed commit: when the base branch did not change it between the two merge bases, its
  patch from the reviewed commit to the head is exactly the change of the pull request's own diff for it, and that
  patch is the increment. When the base branch changed it too and the pull request changes it, the two cannot be told
  apart from patches, so the file goes in **whole** - its current patch of the pull request, more than the increment
  but never less. When the base branch changed it, the pull request does not, and its patch since the reviewed commit
  is byte-identical to the base branch's, the content came from the base branch only and is left out. Anything else
  (for example a file the pull request stopped changing while the base branch changed it) cannot be established, and
  the run reviews in full. A file the new commits did not touch is not in the increment, whatever its patch in the pull
  request looks like now: only its context or its line numbers moved with the base. The compare API lists at most 300
  files of a comparison; a list that long counts as cut, and the run reviews in full.

  Not chosen: comparing the stored patch set with the new one file by file would review again every file whose patch
  only moved with a merge of the base branch, and would need every patch stored; the diff from the reviewed commit to
  the head alone would include everything a merge of the base branch brought in.
- **The limits.** The increment goes through the same classification as the whole diff (exclusions, files without a
  diff, the cap). A change since the reviewed commit without a reviewable diff - no patch, a mode or type change, a
  patch over the 150 KB cap, a symlink or submodule, an image - that the whole diff does not list the same way makes
  the run review in full ("unreviewable"), where the usual rule for it applies; otherwise such a change would drop out
  of the review (a rewrite whose patch since the reviewed commit is over the cap while its patch in the whole diff is
  not). Over `incremental_max_lines` changed lines, or over `incremental_max_share` per cent of the changed lines of
  the whole diff, the run reviews in full: a large rework is reviewed as a whole. Every changed line of the increment
  counts, the files without a reviewable diff included; only the files left out by policy do not.
- **What the reviewer gets.** `diff.patch` - the file it must read in full, as measured - holds only the increment.
  `pr-diff.patch` holds the whole diff of the pull request as context, and `previous.md` the earlier review: its
  findings with their ids, and its comment as published, both as quoted data. The reviewer judges the new changes with
  the whole checklist, checks every earlier finding again and reports each as `fixed` or `open`, and gives an open one
  again with its id (`earlier_id`), the current line numbers and what is still missing. It judges the description
  again when it changed since the earlier review (its fingerprint differs), otherwise only where the new changes make
  it untrue. Linked issues, documents and the guide are read again as in every run. See "Incremental review" in
  [the reviewer instructions](REVIEWER.md).
- **The outcome** (`combine()` in `review/evaluate.py`) is decided as in a full review, on the combined findings:
  - an earlier finding stays in the result unless the reviewer reports it fixed and does not give it again; one it
    does not mention at all is carried forward with a fixed text and without a link to a line (its line numbers are
    those of an older commit),
  - "fixed" counts only when what the finding is about changed since the reviewed commit, by the subject the finding
    was first raised with (see "What a finding is about" below): for a finding about **code**, its file is among the
    names of the increment - the pull request's own changes since then, both names of a rename, removed files, and the
    files given whole; not what only a merge of the base branch brought in (`review.changed` in the scope); for a
    finding about the **description**, the description changed, or the file it names is among those names. Otherwise
    the finding stays, whatever the reviewer says - a description-only edit never drops a finding about code,
  - an earlier blocking finding stays blocking, whatever severity it is given now,
  - the new findings count as in a full review; an id that is not one of the earlier findings counts for nothing, and
    a new finding at the place and with the title of an earlier one (the same fingerprint) is that earlier finding,
  - the rules of the scope apply to the whole pull request as before: CI or dependency changes, a cut diff, a diff the
    reviewer did not read in full - all still need a person.

  A finding given again keeps its id, so its inline comment is found among those already posted and is not posted
  again: its thread stays. The earlier findings reported fixed are listed under "Fixed since `<commit>`".
- **What a finding is about.** Every finding has a `subject`: `code` - fixed by changing a file of the pull request -
  or `description` - fixed by editing the description or what it links: an issue that is missing (a CI change no
  linked issue asks for), a missing rationale or verification, a design comparison missing from the description, a
  description that claims what the diff does not do. Without it, a finding about the description that names a file -
  "CI workflow change not requested by a linked issue" on the workflow file, as on gi-org-pl/mypolitics-app#598 -
  could not be cleared by the incremental review that followed the fix: the author linked an issue, the next run
  reviewed 0 changed lines with the changed description, the reviewer reported the finding fixed, and it was carried
  forward because its file had not changed; only a re-run cleared it. The reviewer gives the subject
  ([REVIEWER.md](REVIEWER.md), "Findings"); `review/evaluate.py` and `contracts.py` decide what is kept:
  - **When it is first raised**, in a full or an incremental review, a finding that points at `pr.md` is about the
    description. One the reviewer calls `description` that names a file is kept as such only when that file is one of
    the paths that always need a person (`HUMAN_REVIEW` in `context/diff.py`: CI workflows and actions, code owners,
    dependency manifests and lock files, build and package-manager configuration - the changes a linked issue has to
    ask for) and the finding is not attached to a line (no `line`, not `inline`). Anything else is `code`: a finding
    about any other file - "missing tests" for a file in `src/` - or one the reviewer can attach to a line of the diff
    is about that code. Every finding names a path (`minLength: 1` in the schema): a code finding without one could
    never be fixed by a change of its file.
  - **What clears a description finding.** One on `pr.md` is cleared by an edit of the description text itself (or of
    the draft state): the description fingerprint, which decides whether it changed, leaves out the section the
    screenshots workflow writes, so pictures that workflow adds do not count until the description itself changes or
    a new commit is reviewed. One on a file of `HUMAN_REVIEW` is cleared by that as well, or by a change of the file.
  - **It never changes afterwards.** The subject is stored in the record of findings and travels with the finding:
    when a later review gives the finding again (by `earlier_id` or by the same place and title), or carries it
    forward, the stored subject is kept, whatever subject the later reviewer gives. A record of an older version without
    the field reads as that version decided, from the path alone.
  - **The trust argument.** The text the reviewer reads is attacker-influenced, and prompt injection is assumed to work
    sometimes (see "Threat model"); the pre-check is not the gate a malicious author has to pass - a person's approval
    is. What the incremental review must not do is make it easier to get rid of a finding than a full review does,
    or let a finding that a reviewer once raised be talked away later. A run that an author's text fools can omit any
    finding of its own, in a full review as well; that is not new. What the author controls after seeing a finding is
    the next run: the subject fixed at the first raise takes away the lever of that run - a reviewer fooled there
    cannot turn the code finding into a description finding, so editing only the description still leaves it standing,
    and only a change of its file (or a full review, as before) can clear it. To relabel a code finding, the author
    would have had to fool the run that first raised it - which could just as well have left it out. A description
    finding, on the other hand, may be cleared by a description edit, and also by a change of the file it names; both
    are what fix it. The path and line rules bound even the first raise: a description finding can only name the
    description or a change a linked issue has to ask for, never application code, and a reviewer that attaches a
    finding to a line cannot file it as a description finding by mistake.
  - **An empty increment.** An edit of the description alone starts a run on the same head: the gate builds on the
    stored review (the compare says "identical"), the increment has no files, and the reviewer gets `diff.patch` empty,
    the whole diff as context and `INDEX.md` saying that the description changed and that every earlier finding about
    the description is to be checked again. The tests cover this path from the collector to the published comment.
- **The record of findings.** A complete review stores, as the third hidden line of the Pre-check comment, the id,
  severity, subject, file, line, side and title of each finding of its result - compressed and base64-encoded, so that nothing
  in it can end the HTML comment - and its fingerprint in the state line (`findings=`). The display cap of the comment
  leaves room for it within GitHub's limit; a record over 10 000 characters is not stored, and the next run reviews in
  full. A carried-over result keeps its record and is re-anchored to the carried head (its merge base and
  description): its patches, description and settings are those the record was reviewed with, so the next increment
  starts there.
- **Only a comment the workflow alone wrote and edited counts** (`context/stored.py`). Anyone with write access can
  edit a comment, also the workflow's, and could forge an outcome, an anchor or an empty record. So the gate, the
  collector and the review job (for a carry-over, an incremental review, a run without a result and a review event)
  read the Pre-check comment only when every entry of its edit history (GraphQL `userContentEdits`, the created version
  included) has the workflow as its editor - the Bot `github-actions`, which is how the workflow's own in-place updates
  appear (checked on mypolitics-app) - and no entry was deleted. Otherwise nothing in it is trusted: a full review, no
  carry-over, no anchor kept, and a review event does not pass; the review job retires that comment (its marker
  replaced, its history kept) and writes a new one, so later runs can trust theirs again. The Pre-check comment is the
  **newest** marker comment of the workflow's account; an older one never stands in for an edited newer one (its state
  would be stale). Should more than one exist - a retirement that could not be written - the review job writes to the
  newest one only the workflow wrote and edited, and retires every other marker comment, edited or not.
- **Before publishing**, the review job reads the stored state and the record again and publishes only while they are
  still the ones the review was built on (the same anchor commit, the same record); otherwise the run publishes
  nothing and fails as superseded. Every check of a publication applies as well: the head, the diff, the description
  and the draft state, newer events. "Needs a person" still needs an approval of the **new** head, or a ruleset that
  requires one.
- **The price.** An incremental review trusts the earlier one for what did not change: a problem the earlier review
  missed in code the new commits did not touch is not looked for again, and a finding the reviewer reports as fixed is
  gone on its word (as a full review could miss it as well). A full review happens whenever the conditions above do
  not hold, and "Re-run all jobs" asks for one at any time.
- **Runs without a result keep the anchor.** A run that ends without a result replaces the Pre-check comment with "not
  finished" (the reviewer did not complete, for example at the usage limit; its output was invalid; the gate failed),
  "not pre-checked" (a draft, the run limit, no secret) or "not current" (the base moved and changed the diff). Such a
  run keeps the anchor of the comment it replaces - the commit, merge base, settings and description fingerprint of the
  last complete review, and the record of its findings, kept only when the record matches its fingerprint - so the
  next push is still an incremental review against that review, the increment spanning everything since its commit,
  with every check above (ancestry, settings). The run's own outcome stays "invalid" or "skipped": it fails the check,
  a review event never passes on it, it is never carried over, and the state line keeps the anchor in separate fields
  (`anchor`, `anchor_merge_base`, `anchor_config`, `anchor_fingerprint`, `findings`), so it is never taken for a
  complete review of its own head. A superseded run writes nothing and so changes nothing. Any other published result
  that is not complete (the reviewer did not read everything, a cut, a withheld output) has no anchor: the next push
  reviews in full. When the comment the reviewer builds on is that of such a run, `previous.md` says that the text of
  the earlier review is no longer there; its findings come from the record.
- **Threads of fixed findings are resolved.** After an incremental review is published, the review job resolves the
  inline threads of the earlier findings in "Fixed since `<commit>`" (`review/resolve.py`), conservatively: only an
  unresolved thread whose first comment the workflow posted for that very finding (its `gi-pre-check-finding <id>`
  marker), all of whose comments GitHub listed, and in which **every comment is the workflow's own**. A thread anyone
  else replied to stays open - the reply may dispute the fix or ask something the workflow cannot answer, so the person
  who replied, or the reviewer, resolves it. No thread of a person, of another bot or of a finding still open is
  touched. It uses the review job's token with `pull-requests: write`, which the job already has for the inline
  comments (GitHub's `resolveReviewThread` mutation needs nothing more): no new permission for callers. Resolving is a
  convenience; a failure is a warning and never changes the check. The set it works from is the "fixed" set above, so
  a thread is never resolved for a finding whose file did not change. It never runs for a pull request from a fork:
  those are not pre-checked, so they get no incremental review.

## Approval

The pre-check never approves. Its label and its check inform; a person accepts:

- the bot account that opens pull requests cannot approve its own pull requests,
- an approval submitted with the workflow token would come from `github-actions[bot]`, could be forged by any workflow
  in the repository, and never counts as a code owner's review. The pre-check does not submit one.

The options, from the simplest:

1. **Required status check** `frontend-pre-check / review` plus the existing human approval (recommended): nothing
   merges with unresolved blocking findings or without a pre-check at all, and a person still accepts the pull request.
   A pull request that needs a person passes the check, so the **required approval of the current head is its gate**:
   a ruleset on the base branch that requires at least one approval and either dismisses stale approvals on push or
   requires approval of the most recent push. Without that rule the check fails for such a pull request, as it did
   before. Fork pull requests and those of bots other than Dependabot, which are not pre-checked, need someone with
   the right to bypass the ruleset.
2. **Label only**: the check is not required; the label and the summary inform the person, who decides.

Until the organisation has made the settings below and the first weeks of runs have been looked at, use option 2: the
pre-check is not yet a security-enforcing gate.

## Security

### Threat model

Three kinds of actors matter:

1. **Anyone with write access to the repository.** Under `pull_request`, the caller workflow is read from the pull
   request's merge ref. A writer can change the caller's inputs, add a job named `review`, or add a step that prints
   `CLAUDE_CODE_OAUTH_TOKEN`. Nothing inside the reusable workflow can prevent that; it is handled by the settings
   below. A run Dependabot triggers reads the caller from its own branch; a writer who pushes there makes the next run
   theirs, with the Actions secrets and the write-access check of any pull request.
2. **Anyone who writes text or code the reviewer reads.** The diff, the description, linked issues and documents and
   file names are attacker-influenced. They can make the reviewer report wrongly - prompt injection is assumed to work
   sometimes - but they cannot make it act: it has a read-only token, read tools confined to the workspace, no shell,
   no web and nothing to post with, and the verdict does not rest on its word alone.
3. **Whoever can push to `main` of frontend-workflows or gi-tech-standards.** A caller that pins a commit SHA of this
   repository runs only what was pinned, and that commit pins the standards it reads (`standards_ref`); a caller that
   uses a branch runs whatever lands there.

### What the workflow does

- **No job holds both the secret and a write token.** `analyse` has the secret and a read-only token; `review` has a
  write token and neither the secret nor code of the pull request; `gate` has neither the secret nor a checkout of the
  pull request. `GH_TOKEN` is set only on the steps that call `gh`; the action uses the read-only token.
- **The reviewer's tools are limited at the source.** `--tools "Read,Glob,Grep"` makes these the only built-in tools
  that exist in the session; `--restricted` confines the file tools to the working directory, ignores settings files
  and refuses `bypassPermissions`; `--strict-mcp-config` with no `--mcp-config` leaves no MCP server, so no MCP tool
  exists; `disableAllHooks`, user settings only, the default permission mode. On top: `Read` is allowed for `./**`
  only, and the runner's `/proc`, temp, tool and home configuration paths and `.git/` are denied. The tools the session
  really had are read from its log and shown in the run summary.
- **Nothing from the pull request runs.** The scripts and instructions come from this repository at
  `job.workflow_sha`, the standards from gi-tech-standards at `standards_ref`, both full commit SHAs. After the checkout
  every symbolic link is deleted, and so are `CLAUDE.md`, `CLAUDE.local.md`,
  `AGENTS.md`, `.claude/`, `.mcp.json` and `.claude.json` at any depth.
- **Context comes from the API only, never from the checkout**, with paths and refs validated (no `.` or `..`
  segments, a plain character set, `realpath` under the target directory), issues limited to this organisation and its
  members, documents limited to the default branch, sizes capped and every cut recorded. A file name with a control
  character or a backtick stops the run.
- **The verdict is deterministic where it can be.** `context/diff.py` decides coverage from GitHub's file records (both
  paths of a rename, the status, the patch); the reviewer's reading of the diff is measured from its own log (every line
  of `diff.patch` must have come back from a Read call under its number and whole - a line the tool truncated, or a
  page cut inside a line, does not count); the outcome counts every finding and ignores the reviewer's own `result`.
- **Escaped plain-text output and a final credential scan.** See [The Pre-check comment](#the-pre-check-comment).
  Nothing the reviewer wrote reaches a workflow command or the log; the execution log is not uploaded, and only
  numbers, a fixed word, tool names and the redacted result (as a one-day artifact for the review job) leave the job.
- **Fresh and ordered publication.** One publisher per pull request at a time; before every write a check of the head,
  the diff (the base, else the merge base, else the patch set), the fingerprint of the description and draft state,
  and the event time the Pre-check comment answers. A superseded run publishes nothing and fails.
- **A carry-over trusts only the workflow's own state.** The fingerprints come from the second line of the comment
  written as `github-actions[bot]` - the same source review events already trust - and must match the pull request as
  the gate and again the publisher read it. Nothing a pull request author writes in the diff or the description can
  produce a match. A comment edited by anyone but the workflow is not read at all (see [Incremental
  review](#incremental-review)), so a writer cannot forge a stored outcome, an anchor or a record by editing it. The
  workflow's account is shared by every workflow of the repository, though: see the caller requirement below.
- **An incremental review builds only on the workflow's own record.** The commit it builds on, the review settings and
  the earlier findings come from the second and third lines of the same comment, the record bound to the state line by
  its fingerprint; the gate, the collector and the publisher each read them again, and the publisher publishes only
  while they are unchanged. The ancestry of the head comes from the compare API. Earlier titles reach the reviewer as
  quoted data, and the comment only through the escaping every model text gets. The gate and the review job still
  hold no secret; the collector reads the comment in the analyse job with its read-only token.
- **Every action is pinned by a full commit SHA** (`actions/checkout`, `anthropics/claude-code-action`; the latter pins
  its own dependencies and the Claude Code version, 2.1.304; `--tools` and `--restricted` exist since at least
  2.1.285, and the run summary shows the tool set the session really had).
- **Inputs are validated** in the gate (the model name, numbers within ranges, document repositories of the same
  organisation) and the exclusions against the policy in `context/diff.py`.

What is **not** done, and why:

- The reviewer's true coverage beyond reading the diff - whether it understood every change - cannot be measured. The
  check therefore claims an advisory analysis, and hard guarantees stay with branch rules, human review and the
  deterministic rules above.
- Prompt-injection fixtures against the model are not part of CI: they need the subscription and are not
  deterministic. Run them by hand when the reviewer instructions or the model change.
- A Markdown AST parser is not used: escaping every model text to plain text is simpler and leaves nothing to parse.

Evidence from `anthropics/claude-code-action` at the pinned commit (v1.0.254): in automation mode (a `prompt` on a
`pull_request` event) it adds an MCP server only for tools named in `--allowedTools` (`github_comment`,
`github_inline_comment`, `github_ci`) or for commit signing, none of which apply here; it passes no
`--permission-mode` in this mode; it hands the remaining `claude_args` to the CLI; with `github_token` given it uses
that token and asks for no OIDC token, and it removes the OIDC request variables from the CLI's environment. It writes
`enableAllProjectMcpServers: true` into the user settings, which `--strict-mcp-config` overrides.

### What a calling repository must not do

The Pre-check comment is recognised by its author, `github-actions[bot]`, and its first line, `<!-- gi-pre-check -->`.
Every workflow of the repository posts as that same account. So **no other workflow of a calling repository may post
or edit pull request comments as `github-actions[bot]` with text a pull request controls** (its title, description,
branch name, files or comments): such a workflow could post a comment that starts with the marker before the
pre-check's first one, with a forged state line, and the pre-check would take it as its own. Workflows that post fixed
texts or texts of their own making are fine. Check this when a workflow that comments on pull requests is added to a
caller's repository; the screenshots workflow of this repository edits only the description, between its own markers.

### What an organisation owner sets

These are not code. Without them a writer can bypass the pre-check, or read the secret:

1. **Require a person's approval.** Repository → Settings → Rules → Rulesets → the ruleset of `main` → "Require a pull
   request before merging" with at least one approval, "Dismiss stale pull request approvals when new commits are
   pushed" and "Require approval of the most recent reviewable push". The pre-check never replaces this.
2. **Protect CI configuration.** Add `.github/CODEOWNERS` with `/.github/ @gi-org-pl/admins` to each repository, and
   turn on "Require review from Code Owners" in the same ruleset, so a change to the caller needs an admin.
3. **Protect frontend-workflows.** Repository → Settings → Rules → Rulesets: on `main`, "Require a pull request before
   merging" with a code owner's review and "Require approval of the most recent reviewable push", "Block force
   pushes" and "Restrict deletions"; a tag ruleset for `v*` that only the code owners may create, update or delete.
   Keep `main` of gi-tech-standards protected as it is. Pin callers to a commit SHA and bump them in reviewed pull
   requests.
4. **Limit the secret.** Organisation → Settings → Secrets and variables → Actions → `CLAUDE_CODE_OAUTH_TOKEN` →
   Repository access: "Selected repositories", only the repositories that run the pre-check. Rotate the token
   (`claude setup-token`) when someone with write access leaves. For [Dependabot's](#dependabot) pull requests the same
   secret is also a Dependabot secret (Secrets and variables → Dependabot), limited the same way and rotated with it.
5. **Stronger: keep the secret in an environment.** Repository → Settings → Environments → New environment
   `pre-check` → Environment secrets: `CLAUDE_CODE_OAUTH_TOKEN`, then delete the organisation secret. With "Required
   reviewers" on the environment, no job - including one a writer adds in a pull request - gets the token without an
   approval; the price is approving every run. Deployment-branch rules alone do not help here, because pull request
   runs are not on a protected branch. The `analyse` job needs one line (`environment: pre-check`) for this; ask for it
   when you decide.
6. **Forks.** Organisation → Settings → Actions → General → "Approval for running fork pull request workflows from
   contributors": "Require approval for all external contributors". Fork runs never get secrets on public
   repositories; this also stops them from using runner time unasked.
7. **Allowed actions.** Organisation → Settings → Actions → General → Policies: allow `anthropics/claude-code-action`,
   `actions/checkout` and reusable workflows from `gi-org-pl/frontend-workflows`.
8. **Require the right check, read the right signal.** If the check is required: Repository → Settings → Rules →
   Rulesets → "Require status checks to pass" → `frontend-pre-check / review` from GitHub Actions, and decide who may
   bypass it (fork pull requests and those of bots other than Dependabot depend on that), and require an approval of
   the current head in a ruleset (at least one approval, and "Dismiss stale pull request approvals when new commits are
   pushed" or "Require approval of the most recent reviewable push") - it is the gate for "needs a person", Dependabot's
   updates included. Automation that depends on the pre-check
   reads that check run for the head commit, never the label, and nobody treats a green pre-check as a sign-off.
9. **Re-audit on every bump of the action.** The secret stays safe because of the reviewer's sandbox in `analyse`: the
   tool set, the `Read` scope and denylist (`/proc`, `~/.ssh`, `~/.claude*`, `/tmp`, runner temp and tools, `.git/`), no
   shell, no web, no MCP servers, with the redaction and the credential scan only as a backstop. When the pinned SHA of
   `anthropics/claude-code-action` (or the Claude Code version it installs) is bumped, check again in its source and in
   the first run's summary which tools, MCP servers, settings sources and permission mode it uses, and whether the
   denylist still covers where it keeps prompts, logs and credentials.

**Required workflows.** An organisation ruleset that requires a workflow would run the pre-check without a caller file
in the repository, so a pull request could not edit it. GitHub offers that rule ("Require workflows to pass before
merging") to GitHub Enterprise Cloud organisations; gi-org-pl is on the Team plan, so the repositories keep their
callers and the settings above. Should the plan change, the caller's content moves into a workflow in this repository
that the ruleset points at, pinned by SHA.

## How it is built

The workflow file only orchestrates jobs, permissions and dependencies; the logic sits in small, tested components
that hand each other validated data:

```text
.github/workflows/
  frontend-pre-check.yml        the reusable workflow: three jobs, nothing else
  ci.yml                        actionlint, shellcheck, markdownlint and the tests, on every pull request
pre-check/
  contracts.py                  the outcome states, labels and exit codes, the scope rules; a JSON-schema validator
  gate.py                       input checks and the decision run (incremental or full) / carry / queue / review /
                                skip / block
  report.sh                     publishing: GitHub I/O only, every decision comes from the components below
  context/
    collect.py                  collects the context from the API, writes scope.json
    increment.py                the pull request's own changes since the reviewed commit
    github.py                   the only way to GitHub (gh api); replaced by fixtures in tests
    stored.py                   the Pre-check comment, only while the workflow alone wrote and edited it
    diff.py                     classifies the changed files and builds diff.patch
    documents.py                issues, linked documents, the repository guide, quoted data
    clean-checkout.sh           removes links and agent configuration from the checkout
    scope.schema.json           the contract between context/ and review/
  review/
    schema.json                 the reviewer's output, passed to the CLI as --json-schema
    evidence.py                 the measured reading of the diff, the tool set and usage, from the reviewer's log
    merge_group.py              the pull requests a merge queue entry contains
    package.py                  redacts the result and hands it, with the scope, to the review job as an artifact
    evaluate.py                 the authoritative outcome, from the complete validated result and scope
    render.py                   presentation only: the comment and the inline comments
    resolve.py                  resolves the workflow's own threads of findings found fixed
  tests/                        test_context, test_evaluate, test_render, test_gate, test_evidence, test_report.sh
docs/pre-check/
  PROCESS.md                    this document
  REVIEWER.md                   the reviewer's instructions, used word for word as its prompt
```

The data passed between them, and where it is checked:

| From | To | What | Checked by |
| --- | --- | --- | --- |
| `gate.py` | review job | `verdict` (`run`, `carry`, `queue`, `review`, `skip`, `block`), a fixed-text `reason`, and the fingerprints of the description and the review settings; for `carry` also the patch set and the base it compared | `report.sh publish` refuses any other verdict; every fingerprint is checked as hexadecimal |
| `gate.py` | the Review step of `analyse` | for `run` that Dependabot triggered: `bot` = `dependabot[bot]`, else empty | the workflow passes `allowed_bots` only when `bot` is exactly `dependabot[bot]` |
| `gate.py` | `context/collect.py` | for `run`: `since` (the commit of the stored result to review the changes since) or `full_reason` (a code of `contracts.FULL_REASONS`) | the collector takes `since` only as a full SHA and reads the stored result again |
| `context/collect.py` | `review/` | `scope.json` (with the merge base and the patch set the diff came from, and `review`: full or incremental, since which commit, why a full review, the fingerprint of the earlier record), passed to the review job as a one-day artifact | `scope.schema.json`, when written and again in `evaluate.py` |
| the Pre-check comment | `report.sh`, `evaluate.py` | the record of the earlier findings, for an incremental review | its fingerprint against the state line and the scope (`contracts.decode_record`), its shape against `RECORD_SCHEMA` |
| the reviewer | `review/` | the structured result, redacted (or withheld) by `review/package.py` and passed as the same artifact | the CLI against `review/schema.json`, again in `evaluate.py` |
| `review/evidence.py` | `evaluate.py` | `coverage` (`full`, `partial`, `none`), tool names, usage numbers | fixed words and numbers only |
| `review/evaluate.py` | `render.py`, `report.sh` | the evaluation: one of the outcome states, the reasons, counts | `contracts.OUTCOMES` |

## Files

| File | What it is |
| --- | --- |
| [`docs/pre-check/REVIEWER.md`](REVIEWER.md) | The reviewer's instructions and checklist, used word for word as its prompt |
| [`.github/workflows/frontend-pre-check.yml`](../../.github/workflows/frontend-pre-check.yml) | The reusable workflow (`workflow_call`) |
| [`pre-check/`](../../pre-check/) | The components listed in [How it is built](#how-it-is-built) |

[code-review]: https://github.com/gi-org-pl/gi-tech-standards/blob/main/docs/process/CODE_REVIEW.md
[conventional-comments]: https://github.com/gi-org-pl/gi-tech-standards/blob/main/docs/process/CODE_REVIEW.md#conventional-comments
[dependabot-actions]: https://docs.github.com/en/code-security/dependabot/troubleshooting-dependabot/troubleshooting-dependabot-on-github-actions
