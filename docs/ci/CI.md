# frontend-ci and frontend-e2e

Two reusable workflows run the checks every front-end repository of the foundation needs, so that each repository
keeps only a short caller and its own deployment:

- [`frontend-ci.yml`](../../.github/workflows/frontend-ci.yml) - lint, typecheck, unit tests with a coverage comment,
  the build and the Storybook build, each a job of its own.
- [`frontend-e2e.yml`](../../.github/workflows/frontend-e2e.yml) - the Playwright suite, with the browsers cached and
  the report kept when a run fails, optionally split into jobs per project and shard.

Neither deploys anything. Publishing (GitHub Pages, npm) stays in the caller's own workflows, and so does
`frontend-pre-check.yml`, which has [its own docs](../pre-check/PROCESS.md).

## How a job runs

Every job checks out the caller's repository with a read-only token, then the `frontend-ci/` directory of this
repository at the commit of the workflow file (`job.workflow_sha`), the same way the pre-check takes its scripts. The
setup action in `frontend-ci/setup/` then:

1. checks the inputs with `frontend-ci/ci.sh` - the package manager, the working directory and its lockfile;
2. sets the `env_vars` of the caller, if any;
3. enables Corepack (Yarn and pnpm come at the version `package.json` names) and sets up Node with
   `actions/setup-node`, whose cache keeps the package manager's downloads, keyed by the lockfile;
4. installs the dependencies from the lockfile: `yarn install --frozen-lockfile` (Yarn 1),
   `yarn install --immutable` (Yarn 2 and later), `npm ci` or `pnpm install --frozen-lockfile`, plus `install_args`.

Each step after that runs a `package.json` script through `ci.sh run`. A script input is the name of the script and
its arguments, such as `storybook:build --quiet`; every word is checked and passed as a plain argument, so an input
is never evaluated by a shell. An empty script input skips its job.

The cache is shared by branch: a pull request reads what its own earlier runs and the default branch saved, never
what another pull request saved. A caller that also runs `frontend-ci` on pushes to `main` gives every new pull
request a warm cache from the first run.

## frontend-ci

| Job | Runs when | Does |
| --- | --- | --- |
| `lint` | `lint_script` is set (default `lint`) | runs it |
| `typecheck` | `typecheck_script` is set (default `typecheck`) | runs it |
| `unit plan` | `unit_script` is set (default `test:coverage`) | chooses which unit tests run, with Git alone ([below](#unit-tests-affected-tests-and-shards)) |
| `unit (affected)`, `unit (full)`, or `unit 1/4`, `unit 2/4`, ... | after `unit plan` | runs the affected tests, the full suite, or one shard of it; uploads `coverage_directory` as the artifact `coverage` (also when a coverage threshold failed), or a shard's blob report as `unit-blob-<i>` |
| `unit` | after them | passes when every job before it passed; with shards, merges the blob reports with `unit_merge_script` and uploads the coverage as `coverage` |
| `coverage comment` | the `unit` job passed, on a pull request from a branch of the repository, not from Dependabot | comments the totals of `coverage_comment_file` and which unit tests ran on the pull request, replacing its earlier comment |
| `build` | `build_script` is set (default `build`) | runs it and, when `build_artifact_path` is set, uploads that as the artifact `frontend-build` |
| `storybook` | `storybook_script` is set (default empty) | runs it and uploads `storybook_artifact_path` as the artifact `storybook-static` |

The checks are named after the caller's job and these jobs: with a caller job `frontend-ci`, they are
`frontend-ci / lint`, `frontend-ci / unit` and so on. A ruleset that requires checks names these.

The coverage comment runs in a job of its own, with `pull-requests: write` and no code of the pull request: it reads
only the coverage file a unit job uploaded and the outputs of `unit plan`, and runs `frontend-ci/coverage-comment.mjs`
from this repository. It removes the earlier coverage comments of the workflow token (also those that
kcjpop/coverage-comments posted before) and posts a new one. The jobs that run the pull request's code have
`contents: read` and nothing else. Pull requests from forks and from Dependabot get a read-only token from GitHub,
so the comment job is skipped for them instead of failing.

### Unit tests: affected tests and shards

The full suite of a large repository can take longer than a job may run. Two inputs shorten it, each on its own:

- **Affected tests on pull requests** (`unit_affected_script`). A pull request runs only the tests of the files it
  changes and of the code that imports them. GitHub checks out a pull request as the merge commit into its base
  branch; `unit plan` takes the first parent, the base branch, as the base commit, and `unit_affected_script` gets it
  as its last argument. With Vitest the script ends in `--changed`: `vitest run --coverage --changed <base>` runs the
  test files whose module graph contains a changed file, measures the coverage of the changed files only
  (`coverage.changed` follows `--changed`), and passes when no test is related. A change Vitest cannot follow
  through the module graph - the configuration, the setup files, the lockfile, compiled message catalogues, a Vite
  plugin - is listed in `unit_full_suite_paths`: a pull request that changes a matching file runs the full suite. The
  patterns are [Git glob pathspecs](https://git-scm.com/docs/gitglossary#Documentation/gitglossary.txt-glob)
  relative to `working_directory`: `*` stays within a directory, `**/` matches any number of them. Without
  `unit_affected_script`, pull requests run the full suite as before.
- **Shards for the full suite** (`unit_shards`). Wherever the full suite runs - pushes, schedules, runs by hand, and
  pull requests that change the shared setup - it is split into `unit_shards` jobs. Each runs `unit_shard_script`
  with `--shard=<i>/<n>` appended and uploads the blob report it writes to `unit_blob_directory`; the `unit` job
  then downloads them all and runs `unit_merge_script`, which writes the coverage of the whole suite to
  `coverage_directory`. With Vitest: `vitest run --coverage --coverage.reporter=text-summary --reporter=default
  --reporter=blob` for a shard (a shard writes no full coverage report of its own) and `vitest run --merge-reports
  --coverage` for the merge.

The coverage comment starts with the mode that ran: "Affected tests only" with the base commit, or "Full suite"
(with the number of shards) and why. `unit plan` writes the same into the run summary, and its log lists the setup
files that made a pull request run the full suite.

Coverage thresholds of the Vitest configuration apply to what a run measures. On the affected path that is the
changed files, so a global threshold holds the changed files of each pull request to it. In a shard a threshold
would see only part of the suite: a repository with thresholds turns them off in `unit_shard_script` and lets the
merge check them.

### Inputs of frontend-ci

| Input | Default | Meaning |
| --- | --- | --- |
| `node_version` | `24.x` | Node version for `actions/setup-node` |
| `package_manager` | `yarn` | `yarn`, `npm` or `pnpm`; Yarn and pnpm come from Corepack (pnpm needs the `packageManager` field) |
| `working_directory` | `.` | the directory of `package.json` and the lockfile, relative to the repository |
| `install_args` | empty | extra arguments of the install command, such as `--network-concurrency 1` |
| `env_vars` | empty | newline-separated `NAME=value` lines set in every job; plain text, never a secret (see below) |
| `lint_script` | `lint` | the lint script; empty skips `lint` |
| `typecheck_script` | `typecheck` | the typecheck script; empty skips `typecheck` |
| `unit_script` | `test:coverage` | the script of the full unit suite, writing coverage; empty skips the unit jobs |
| `unit_affected_script` | empty | pull requests only: the script of the affected tests, writing coverage, with the base commit appended; empty: pull requests run the full suite |
| `unit_full_suite_paths` | `**/package.json`, the lockfiles, `**/vitest.config.*`, `**/vite.config.*`, `**/vitest.workspace.*`, `**/tsconfig*.json` | newline- or space-separated Git glob patterns, relative to `working_directory`; a pull request that changes a matching file runs the full suite |
| `unit_shards` | `1` | jobs the full suite is split into (1-8); over 1 needs the two scripts below |
| `unit_shard_script` | empty | the script of one shard, writing a blob report to `unit_blob_directory`; `--shard=<i>/<n>` is appended |
| `unit_merge_script` | empty | the script that merges the blob reports and writes the coverage to `coverage_directory` |
| `unit_blob_directory` | `.vitest-reports` | where the shards write their blob reports and the merge reads them |
| `coverage_directory` | `coverage` | where the unit scripts write coverage, relative to `working_directory` |
| `coverage_comment_file` | `clover.xml` | `clover.xml` or `lcov.info` in `coverage_directory`; empty: no comment |
| `build_script` | `build` | the build script; empty skips `build` |
| `build_artifact_path` | empty | build output to upload, relative to `working_directory`; empty: no upload |
| `storybook_script` | empty | the Storybook build script; empty skips `storybook` |
| `storybook_artifact_path` | `storybook-static` | Storybook output to upload, relative to `working_directory`; empty: no upload |
| `artifact_retention_days` | `7` | days the artifacts are kept |
| `timeout_minutes` | `15` | time limit of each job |

### Permissions and secrets of frontend-ci

The caller grants `contents: read` and, for the coverage comment, `pull-requests: write`. GitHub checks the
permissions of every job of a reusable workflow when the run starts, so `pull-requests: write` is needed even when
`coverage_comment_file` is empty. No secret is needed.

`env_vars` is for plain configuration the build or the tests read, such as an API address. A value there is visible
in the caller's workflow file and in the logs. Names under `GITHUB_`, `RUNNER_`, `ACTIONS_` and `LD_`, and `PATH`,
`HOME`, `CI`, `NODE_OPTIONS`, `NODE_PATH`, `BASH_ENV`, `ENV` and `PACKAGE_MANAGER` are refused. A secret never goes
there: a check that needs one gets a named secret input in a new version of these workflows.

## frontend-e2e

| Job | Does |
| --- | --- |
| `plan` | checks the inputs and lists the test jobs ([below](#e2e-tests-in-several-jobs)) |
| `e2e build` | only with more than one test job and `build_output_path`: runs `build_script` once and uploads `build_output_path` as the artifact `e2e-build` |
| `e2e (all)`, or `e2e 1/3`, `e2e chromium`, `e2e chromium 1/2`, ... | sets up the repository like `frontend-ci`, runs `build_script` if set (or takes the shared build), installs the Playwright browsers, starts the app with `start_script` if set and runs `e2e_script`. A single job uploads `playwright-report/` and `test-results/` as the artifact `playwright-report` when it fails; one of several uploads its blob report as `e2e-blob-<project>-<shard>` |
| `e2e` | passes when every job before it passed (or, with no spec selected, when the test jobs were skipped on purpose); when one of several test jobs failed, merges their blob reports into one HTML report, the artifact `playwright-report` |

The check to require is `e2e`, named after the caller's job: with a caller job `Test E2E`, it is `Test E2E / e2e`,
whatever the number of test jobs.

The browsers are cached by the installed Playwright version (of `@playwright/test`, else `playwright` or
`playwright-core`), `browsers` and `only_shell`. On a cache hit only their system dependencies are installed
(`playwright install-deps`); on a miss, the browsers with them (`playwright install --with-deps`). Playwright runs
where the project's packages resolve: `yarn node` and `yarn run playwright` with Yarn 2 and later (Plug'n'Play has
no `node_modules`), `pnpm exec` with pnpm, `npx --no` otherwise. An install that does not finish within 3 minutes
(the apt mirror of the runner is sometimes slow) is stopped and tried again, three attempts at most; apt resumes
the partial downloads.

The app under test is served either by the Playwright configuration (`webServer`, the usual way) or by
`start_script`, which runs in the background until the address in `start_url` answers (two minutes at most).

The time limits are on the steps - set up 10 minutes, build 15, browsers 10, start 5, tests `timeout_minutes` - so a
step that runs out of time fails the job, which is then reported as a failure. The job's own limit, 90 minutes, sits
above their sum and never ends a run: a job stopped by its own limit is marked cancelled. `timeout_minutes` applies
to each test job, so with several jobs it can be set lower than for the whole suite.

### e2e tests in several jobs

A suite that runs longer than its time limit is split into jobs that run side by side, instead of raising the limit:

- **Per project** (`projects`). Each Playwright project named there runs in jobs of its own with
  `--project=<name>`, such as `chromium firefox webkit`. A name with spaces cannot be selected this way. With
  `browser_per_project`, a job installs only the browser of its project (the projects must be named `chromium`,
  `firefox` or `webkit`), which shortens the install of the system dependencies.
- **Shards** (`shards`). The suite, or each project of `projects`, is split into `shards` jobs with `--shard=i/n`.
  Playwright splits by test, evenly when the configuration has `fullyParallel: true`; without it, by file.

The jobs are the product of the two: `projects: chromium firefox webkit` and `shards: 2` give six jobs,
`e2e chromium 1/2` to `e2e webkit 2/2`. With more than one job, each runs with `--reporter=list,blob` appended, so
the log shows each test and the job writes a blob report, which carries the traces and screenshots of its tests.
This replaces the reporters of the Playwright configuration in those jobs; Playwright takes the last `--reporter`,
so one in `e2e_script` has no effect there. When a test job fails, the `e2e` job merges the blob reports of all of
them with `playwright merge-reports --reporter=html` into one report, uploaded as `playwright-report` like the
report of a single job. With the defaults there is one job, `e2e (all)`, which runs `e2e_script` as it is.

Each test job sets up its own runner, so a split adds about two minutes of setup per job: the dependencies, the
browsers, and the build when the Playwright configuration builds the app in its `webServer` command. When the
workflow builds the app (`build_script`), `build_output_path` names the output, such as `build` or `dist`: the
`e2e build` job then builds it once and every test job downloads it into the same place instead of building again.
Files keep their content but not their permissions.

### e2e tests: only the specs of the areas a pull request touches

A full e2e run takes minutes in every browser, so a pull request that changes one screen should not run the specs of
all the others. With `e2e_affected_map` the `plan` job reads the files the run changes and chooses which specs run:

| Run | Specs |
| --- | --- |
| a pull request | the changes of its merge commit against the first parent, the base branch: what merging it would change |
| a run by hand on a branch | the changes since the merge base with the default branch |
| a run by hand on the default branch, a push, a schedule | the full suite |
| any run when a changed file is shared, or no rule of the map knows it | the full suite; the reason names the file in the run summary |
| any run when every changed file is one no spec sees (documentation, unit tests) | none: the test jobs are skipped and `e2e` passes |

The map is a JSON file of the caller, read from the checkout of the run and never run as code:

```json
{
  "rules": [
    { "match": ["**/*.test.ts", "**/*.md"], "run": [] },
    { "match": ["e2e/*/*.spec.ts"], "run": "self" },
    { "match": ["e2e/**", "package.json"], "run": "all" },
    { "match": ["src/components/home/**"], "run": ["e2e/home/", "e2e/seo/"] }
  ]
}
```

- The first rule that matches a file decides. A file that no rule matches runs the full suite, so a new area is never
  skipped by accident: adding it to the map is an optimisation, and forgetting it costs time, not coverage.
- `match` lists globs relative to `working_directory`: `*` stays within a folder, `**` crosses folders (`**/` may
  match none), `?` is one character; every other character is literal, so `$`, `[` and `.` need no escaping.
- `run` is `"all"` (the full suite), `"self"` (the changed file itself, for the spec files), or a list of spec paths
  relative to `working_directory`, given to Playwright as arguments (`e2e/home/`, `e2e/account/sign-in.spec.ts`).
  `[]` marks files no spec sees. Paths start with a letter, a digit or a dot, hold no spaces or shell syntax and never
  leave the working directory.
- A rename counts as a change of both paths.
- The map of the pull request is the one that applies, so a pull request that changes the map should have a rule that
  sends the map to the full suite.
- A broken map fails the `plan` job with the reason, rather than quietly running everything.

The sharding is unchanged: the projects and shards of the run apply to the selected specs. A shard that gets none of
them passes (`--pass-with-no-tests`, Playwright 1.49 or later). The caller is checked out in the `plan` job with
`contents: read` and no secret; no setup runs there and nothing of the pull request is executed, only `git diff` and
the parsing of the JSON file.

### Inputs of frontend-e2e

`node_version`, `package_manager`, `working_directory`, `install_args` and `env_vars` mean the same as in
`frontend-ci`.

| Input | Default | Meaning |
| --- | --- | --- |
| `build_script` | empty | script run before the tests, such as `build`; empty when the Playwright configuration builds |
| `build_output_path` | empty | the output of `build_script`, relative to `working_directory`, such as `build`; with more than one test job the app is built once and shared with them; empty: every job builds |
| `start_script` | empty | script that serves the app in the background, such as `preview`; empty when `webServer` serves it |
| `start_url` | empty | address that answers once `start_script` serves the app, such as `http://localhost:4173` |
| `e2e_script` | `e2e` | the Playwright script with its arguments, such as `e2e --project=chromium` |
| `e2e_affected_map` | empty | JSON map of changed files to spec folders, relative to `working_directory` ([above](#e2e-tests-only-the-specs-of-the-areas-a-pull-request-touches)); empty: always the full suite |
| `browsers` | empty | browsers to install, such as `chromium firefox webkit`; empty: Playwright's default set |
| `only_shell` | `true` | install the headless shell of Chromium instead of the full browser |
| `projects` | empty | newline- or space-separated Playwright projects, each run in jobs of its own with `--project=<name>` (at most 8); empty: every job runs all projects |
| `browser_per_project` | `false` | with `projects` named `chromium`, `firefox` or `webkit`: each job installs only the browser of its project; `browsers` stays empty |
| `shards` | `1` | jobs the suite, or each project of `projects`, is split into (1-8); each gets `--shard=i/n` |
| `timeout_minutes` | `25` | time limit of the test step of each test job (1-40) |
| `report_retention_days` | `7` | days the report of a failed run is kept; the blob reports and a shared build are kept for 1 day |

### Permissions and secrets of frontend-e2e

The caller grants `contents: read`. No secret is needed.

## Usage per repository

Pin the full commit SHA of a release with its version as a comment
([versioning](../INDEX.md#versioning)). The examples show the inputs each repository needs; the triggers and the
concurrency are the caller's.

### console-app

```yaml
name: frontend-ci

on:
  pull_request:
    branches: [develop, main]
    types: [opened, synchronize, reopened]
  push:
    branches: [main]

permissions: {}

concurrency:
  group: frontend-ci-${{ github.ref }}
  cancel-in-progress: ${{ github.event_name == 'pull_request' }}

jobs:
  frontend-ci:
    permissions:
      contents: read
      pull-requests: write
    uses: gi-org-pl/frontend-workflows/.github/workflows/frontend-ci.yml@<full commit SHA> # vX.Y.Z
    with:
      install_args: --network-concurrency 1
      build_artifact_path: build

  e2e:
    # E2E disabled
    if: false
    permissions:
      contents: read
    uses: gi-org-pl/frontend-workflows/.github/workflows/frontend-e2e.yml@<full commit SHA> # vX.Y.Z
    with:
      install_args: --network-concurrency 1
      build_script: build
      browsers: chromium firefox webkit
      only_shell: false
```

### sejmownik-app

No `typecheck` script yet, and no `webServer` in the Playwright configuration, so the e2e job serves the build itself.

```yaml
jobs:
  frontend-ci:
    permissions:
      contents: read
      pull-requests: write
    uses: gi-org-pl/frontend-workflows/.github/workflows/frontend-ci.yml@<full commit SHA> # vX.Y.Z
    with:
      install_args: --network-concurrency 1
      typecheck_script: ""
      build_artifact_path: build

  e2e:
    # Skipped until there is an E2E test.
    if: false
    permissions:
      contents: read
    uses: gi-org-pl/frontend-workflows/.github/workflows/frontend-e2e.yml@<full commit SHA> # vX.Y.Z
    with:
      install_args: --network-concurrency 1
      build_script: build
      start_script: preview
      start_url: http://localhost:4173
```

### mypolitics-app

Pull requests run the affected unit tests; the full suite runs on `main` in four shards. The e2e suite runs once a
day on `main`, by hand and on pull requests with the `e2e` label; its caller keeps its own jobs that decide whether to
run and that report a failure, and calls `frontend-e2e` for the suite. The Playwright configuration builds and serves
the app. The suite runs in six jobs, each browser in two shards.

```yaml
jobs:
  frontend-ci:
    permissions:
      contents: read
      pull-requests: write
    uses: gi-org-pl/frontend-workflows/.github/workflows/frontend-ci.yml@<full commit SHA> # vX.Y.Z
    with:
      install_args: --network-concurrency 1
      unit_affected_script: test:affected
      unit_full_suite_paths: |
        **/package.json
        yarn.lock
        vitest.config.ts
        setupTests.ts
        src/locales/**
      unit_shards: 4
      unit_shard_script: test:shard
      unit_merge_script: test:merge
```

```yaml
  e2e:
    name: Test E2E
    needs: changes
    if: needs.changes.outputs.run == 'true'
    permissions:
      contents: read
    uses: gi-org-pl/frontend-workflows/.github/workflows/frontend-e2e.yml@<full commit SHA> # vX.Y.Z
    with:
      install_args: --network-concurrency 1
      projects: chromium firefox webkit
      browser_per_project: true
      shards: 2
      timeout_minutes: 15
```

### athena

A component library: the build goes to `dist`, Biome runs in its read-only CI mode, and Storybook is built.

```yaml
jobs:
  frontend-ci:
    permissions:
      contents: read
      pull-requests: write
    uses: gi-org-pl/frontend-workflows/.github/workflows/frontend-ci.yml@<full commit SHA> # vX.Y.Z
    with:
      lint_script: lint:ci
      build_artifact_path: dist
      storybook_script: storybook:build --quiet
```

## Tests

`frontend-ci/tests/test_ci.sh` runs `ci.sh` against fake package managers: the command each input leads to, and the
inputs it refuses (shell syntax, paths outside the repository, reserved environment names, out-of-range shards and
time limits), the test jobs `plan` lists for projects and shards, the merge of the blob reports, and the unit plan of
pull requests built as Git repositories with a merge commit.
`frontend-ci/tests/test_coverage_comment.mjs` checks the totals the coverage comment reads and the text it writes.
`frontend-ci/tests/test_e2e_select.mjs` checks the globs, the map and its refusals, the choice of specs for a list of
changed files, and the base of a pull request and of a run by hand, in real Git repositories.
The `ci` workflow runs them with actionlint and shellcheck. The workflows themselves are verified by the callers' pull
requests that adopt a new version.
