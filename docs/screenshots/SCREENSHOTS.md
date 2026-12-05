# frontend-screenshots

[`frontend-screenshots.yml`](../../.github/workflows/frontend-screenshots.yml) takes the screenshots a pull request
shows in its description - Storybook stories and routes of the app, at a few viewport widths - on a CI runner, so
that nobody has to build Storybook or the app and drive a browser on their own machine. The comparison with the
design stays the author's; this workflow only puts the pictures where the reviewer reads.

## What a run does

| Job | Runs on | Does |
| --- | --- | --- |
| `capture` | `runs_on` (default `gi-mini-arm64`) | reads what to capture, installs, builds Storybook and/or the app (only what the request needs), takes the pictures and uploads them with `plan.json` as the artifact `screenshots` |
| `publish` | `ubuntu-24.04` | for a pull request: commits the pictures to the caller's `pr-assets` branch and writes them into the description |

**What to capture**, in this order:

1. the `stories` and `routes` inputs, when either is set (a run by hand);
2. else, for a pull request, a fenced `screenshots` block of its description;
3. else the stories that sit in the folders the pull request changes: those of a changed story file, and those next
   to a changed source file (not a test), so a fix of a component brings its stories along.

````markdown
```screenshots
# one list per line, comma-separated; a key may repeat
stories: account-accountsetupform--default, shared-button--primary
routes: /, /results/3f0c2a52-6f7b-4d53-9a55-0d5f1b9f3c11
viewports: 360, 1440
```
````

Story ids are the ones Storybook builds (`title--story` in lower case); a route is a path of the app with an optional
query, never another host. Widths go from 280 to 2560 px, at most five, default `360,768,1440`; the height follows
the width (800 below 600 px, 1024 below 1200 px, else 900). A run takes at most 150 pictures. Anything else stops the
run with a message that names the value.

**The capture.** Every command runs in Playwright's Docker image of the caller's version
(`mcr.microsoft.com/playwright:v<version>-noble`, the version from `yarn.lock`, `package-lock.json` or
`pnpm-lock.yaml`, or `playwright_version`), which brings Node, the browsers and their system libraries for arm64 and
amd64 alike, without `sudo`. The container runs as the runner's user with the workspace at `/work`. The builds are
served by a small static server of this repository (a path with no file gets `index.html`, for a single-page app),
and Playwright in Chromium takes each story alone (`iframe.html`) and each route at each viewport: the full page,
reduced motion, light scheme, `locale` and `timezone`, a fixed clock, animations stopped, fonts loaded, network idle.
A story that Storybook reports as missing or broken fails the run.

**Test data only.** A route of an app that calls an API should be answered with fixtures. `mocks_module` names a
module of the caller (TypeScript or JavaScript, loaded by Playwright) whose default export prepares every page before
it is opened:

```ts
import type { Page } from "@playwright/test";

export default async (page: Page, shot: { kind: "story" | "route"; target: string }) => {
  if (shot.kind === "route") await page.route("https://api.example.com/**", (route) => route.abort());
};
```

**The publication.** The pictures go to `pr-assets` under `pr-<number>/<7-character commit>/`, one commit per run
(a rerun on the same commit replaces its folder); the branch is created with the first pictures when it is missing.
The description gets a section between `<!-- screenshots:start -->` and `<!-- screenshots:end -->` - put the markers
where the section belongs, or it is added at the end - with every picture referenced by the commit that added it
(`https://github.com/<owner>/<repo>/blob/<commit>/<path>?raw=true`), the commit it was taken on and the run. Up to
four pictures are shown in the open, more are folded per story or route. The description is read right before it is
written, so an edit made during the run is kept; an edit made with the workflow token starts no workflow.

## Security

A self-hosted runner must never run code from a fork, and in a public repository a fork's pull request runs the
workflows of its own copy of `.github/workflows`. Three layers stand between a fork and the runner:

1. **The gate of the `capture` job:** a `workflow_dispatch` run (write access needed to start it), or a
   `pull_request` whose head is a branch of the caller's repository, not opened by Dependabot, carrying `label`.
   A fork's pull request never gets there, also not when a maintainer labels it. There is no `pull_request_target`.
2. **The caller's repository setting** *Settings -> Actions -> General -> Approval for running fork pull request
   workflows from contributors -> Require approval for all external contributors.* The gate is in files a fork can
   change in its copy; this setting holds every fork run until a maintainer approves it, after looking at its
   `.github/` changes.
3. **The runner group** admits the repository explicitly, and a public one only with "allow public repositories"
   (in gi-org-pl, `runner_groups` of gi-org-pl/github-iac).

And inside the workflow:

- `permissions: {}` at the top; `capture` has `contents: read` and `pull-requests: read`, no secret,
  `persist-credentials: false`, and the token reaches only the container of the step that reads the pull request,
  never the install or the builds.
- `publish` (`contents: write`, `pull-requests: write`) runs on a GitHub-hosted runner, checks out only this
  repository's `screenshots/` and no code of the caller. It checks `plan.json` - written by a job that ran the pull
  request's code - field by field, and copies only the files it names.
- Inputs reach the scripts through environment variables only. Commands are split into words and run without a shell;
  `build_env` names are checked like `env_vars` of frontend-ci.
- The workspace is cleaned by the checkout (`clean: true`) and again at the end (`git clean -ffdx`).

## Inputs

| Input | Default | Meaning |
| --- | --- | --- |
| `runs_on` | `gi-mini-arm64` | runner label of `capture`; the runner needs Docker (`ubuntu-24.04` works too) |
| `label` | `screenshots` | the pull request label that starts a capture |
| `stories`, `routes` | empty | comma-separated lists of a run by hand |
| `viewports` | empty | comma-separated widths; empty: the block's, else `360,768,1440` |
| `pr` | empty | the pull request of the run's branch to publish to (a run by hand); empty: artifact only |
| `install_command` | `yarn install --frozen-lockfile` | installs from the lockfile |
| `storybook_command` | `yarn storybook:build` | builds the static Storybook |
| `storybook_dir` | `storybook-static` | the Storybook build, with its `index.json` |
| `app_build_command` | `yarn build` | builds the app |
| `app_dir` | `build/client` | the app build, with its `index.html` (`dist` for a plain Vite app) |
| `build_env` | empty | newline-separated `NAME=value` lines for the app build; plain text, never a secret |
| `mocks_module` | empty | the caller's module that prepares each page (see above) |
| `locale`, `timezone` | `en-US`, `UTC` | of the browser |
| `playwright_version` | empty | the image version; empty: the one in the lockfile |
| `retention_days` | `14` | days the artifact is kept |

The caller grants `contents: write` and `pull-requests: write`; GitHub checks the permissions of every job of a
reusable workflow when the run starts. No secret is needed. Yarn Plug'n'Play is not supported: the capture resolves
`@playwright/test` from `node_modules`.

## Usage

The triggers and the concurrency are the caller's. Give events the workflow does nothing for (another label, a push
without the label) a concurrency group of their own, or they cancel a capture in progress. In
gi-org-pl/mypolitics-app:

```yaml
name: screenshots

on:
  pull_request:
    types: [labeled, synchronize]
  workflow_dispatch:
    inputs:
      stories:
        type: string
        default: ""
      routes:
        type: string
        default: ""
      viewports:
        type: string
        default: "360,768,1440"
      pr:
        type: string
        default: ""

permissions: {}

concurrency:
  group: >-
    screenshots-${{ github.event.pull_request.head.ref || github.ref_name }}-${{
      (github.event_name == 'workflow_dispatch' ||
        (contains(github.event.pull_request.labels.*.name, 'screenshots') &&
          (github.event.action != 'labeled' || github.event.label.name == 'screenshots')))
      && 'run' || github.run_id }}
  cancel-in-progress: true

jobs:
  screenshots:
    permissions:
      contents: write
      pull-requests: write
    uses: gi-org-pl/frontend-workflows/.github/workflows/frontend-screenshots.yml@<full commit SHA> # vX.Y.Z
    with:
      stories: ${{ inputs.stories }}
      routes: ${{ inputs.routes }}
      viewports: ${{ inputs.viewports }}
      pr: ${{ inputs.pr }}
      install_command: yarn install --frozen-lockfile --network-concurrency 1
      build_env: |
        VITE_RESULTS_EMAIL_URL=https://link.mypolitics.test/v1/result-link
        VITE_ANSWER_COUNTS_URL=https://counts.mypolitics.test/v1/answer-counts
      mocks_module: e2e/screenshots/mockScreenshotApi.ts
      locale: pl-PL
      timezone: Europe/Warsaw
```

A run by hand works once the caller's file is on its default branch:

```sh
gh workflow run screenshots.yml --ref <branch> -f stories=<id,...> -f routes=</path,...> -f pr=<number>
```
