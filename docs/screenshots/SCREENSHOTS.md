# frontend-screenshots

[`frontend-screenshots.yml`](../../.github/workflows/frontend-screenshots.yml) takes the screenshots a pull request
shows in its description - Storybook stories and routes of the app, at a few viewport widths - on a GitHub-hosted
runner, so that nobody has to build Storybook or the app and drive a browser on their own machine. The comparison with
the design stays the author's; this workflow only puts the pictures where the reviewer reads.

## What a run does

| Job | Runs on | Does |
| --- | --- | --- |
| `capture` | `runs_on` (default `ubuntu-24.04`) | reads what to capture, installs, builds Storybook and/or the app (only what the request needs), takes the pictures and uploads them with `plan.json` as the artifact `screenshots` |
| `publish` | `ubuntu-24.04` | for a pull request, when something was captured: checks the pictures, commits them to the caller's `pr-assets` branch and writes them into the description |

**What to capture**, in this order:

1. the `stories` and `routes` inputs, when either is set (a run by hand);
2. else, for a pull request, a `screenshots` block of its description;
3. else the stories that sit in the folders the pull request changes: those of a changed story file, and those next
   to a changed source file (not a test), so a fix of a component brings its stories along. When no folder with a
   changed source file holds a story or `.mdx` file, Storybook is not built at all.

````markdown
```screenshots
# one list per line, comma-separated; a key may repeat
stories: account-accountsetupform--default, shared-button--primary
routes: /, /results/3f0c2a52-6f7b-4d53-9a55-0d5f1b9f3c11
viewports: 360, 1440
```
````

The block opens with a line of three backticks and `screenshots`, at the very start of the line and outside any
other fenced block, so an example of it inside another block (like the one above) is not read. Story ids are the
ones Storybook builds (`title--story` in lower case); a route is a path of the app with an optional query, never
another host. Widths go from 280 to 2560 px, at most five, default `360,768,1440`; the height follows the width (800
below 600 px, 1024 below 1200 px, else 900). A run takes at most 150 pictures. Anything else stops the run with a
message that names the value.

**The capture** uses the same setup as `frontend-ci` and `frontend-e2e` (`frontend-ci/setup`, [CI.md](../ci/CI.md)):
Node, the package manager with its cache, the dependencies from the lockfile - **without install scripts** by default
(`install_args: --ignore-scripts`) and with `HUSKY=0`. A project whose build needs an install script sets
`install_args` without `--ignore-scripts`. The builds run as `package.json` scripts (`storybook_script`,
`build_script`) and are served by a small static server of this repository (a path with no file gets the empty shell
of a single-page app: `__spa-fallback.html`, which React Router writes when `index.html` is a prerendered page, else
`index.html`). Chromium (the headless shell, cached by Playwright version) takes each story alone (`iframe.html`)
and each route at each viewport, `workers` pages at a time: the full page, reduced motion, light scheme, `locale` and
`timezone`, a fixed clock, animations stopped, fonts loaded, network idle. A story with a `play` function is taken
after that function has ended (at most 15 seconds), so the picture shows the state it leaves; a `play` function that
fails does not fail the run. A story that Storybook reports as missing or broken does. Yarn Plug'n'Play is not
supported: the capture resolves `@playwright/test` from `node_modules`.

**Test data only.** A route of an app that calls an API should be answered with fixtures. `mocks_module` names a
module of the caller (TypeScript or JavaScript, loaded by Playwright) whose default export prepares every page before
it is opened:

```ts
import type { Page } from "@playwright/test";

export default async (page: Page, shot: { kind: "story" | "route"; target: string }) => {
  if (shot.kind === "route") await page.route("https://api.example.com/**", (route) => route.abort());
};
```

**The publication.** `publish` accepts only the `plan.json` of the commit the capture reported, checked field by
field, and only real PNG files it names, at most 4 MB each and 60 MB in all. They go to `pr-assets` under
`pr-<number>/<7-character commit>/`, one commit per run (a rerun on the same commit replaces its folder); the branch
is created with the first pictures when it is missing. The description gets a section between
`<!-- screenshots:start -->` and `<!-- screenshots:end -->` - put the markers where the section belongs, or it is
added at the end - with every picture referenced by the commit that added it
(`https://github.com/<owner>/<repo>/blob/<commit>/<path>?raw=true`), the commit it was taken on and the run. Up to
four pictures are shown in the open, more are folded per story or route. The description is read right before it is
written, so an edit made during the run is kept; an edit made with the workflow token starts no workflow. The
[pre-check](../pre-check/PROCESS.md#when-it-does-not-review) leaves this section out of its description fingerprint,
so writing it neither supersedes a pre-check that is running nor makes its result stale, and the pre-check's reviewer
reads a fixed line in its place. Only a section of the exact shape this workflow writes counts as the section; text a
person puts between the markers, or a second pair of markers, makes the whole description count again. A run that
captured nothing publishes nothing.

## Security

**The `if` of the `capture` job is not a defence against forks.** It runs `capture` only for a `workflow_dispatch`
(write access needed to start one) or for a `pull_request` whose head is a branch of the caller's repository, not
opened by Dependabot, carrying `label` - a fork's run would get a read-only token and could not publish anyway. But a
fork's pull request runs the workflows of its own copy of `.github/workflows`, where it can change or drop this
call. On GitHub-hosted runners that is the usual exposure of any public repository's CI: a fresh virtual machine and a
read-only token. **Do not point `runs_on` at a self-hosted runner in a public repository** unless the caller's
repository requires approval of every fork run (*Settings -> Actions -> General -> Approval for running fork pull
request workflows from contributors -> Require approval for all external contributors*); that setting is then the
only defence, and the runner group has to allow public repositories.

Inside the workflow:

- `permissions: {}` at the top; `capture` has `contents: read` and `pull-requests: read`, no secret,
  `persist-credentials: false`. The token reaches only the first step, which reads the pull request before anything
  of it is installed or run.
- `publish` (`contents: write`, `pull-requests: write`) runs no code of the caller: it checks out only this
  repository's `screenshots/` and checks what `capture` produced (above) before copying anything.
- Inputs reach the scripts through environment variables only. Scripts and install arguments are checked word by
  word and run without a shell (`frontend-ci/ci.sh`), and so are the `build_env` lines.

## Inputs

| Input | Default | Meaning |
| --- | --- | --- |
| `runs_on` | `ubuntu-24.04` | runner label of `capture` (see Security before changing it) |
| `label` | `screenshots` | the pull request label that starts a capture |
| `stories`, `routes` | empty | comma-separated lists of a run by hand |
| `viewports` | empty | comma-separated widths; empty: the block's, else `360,768,1440` |
| `pr` | empty | the pull request of the run's branch to publish to (a run by hand); empty: artifact only |
| `node_version` | `24.x` | Node version for `actions/setup-node` |
| `package_manager` | `yarn` | `yarn`, `npm` or `pnpm`, as in `frontend-ci` |
| `install_args` | `--ignore-scripts` | extra arguments of the install command; drop `--ignore-scripts` to run install scripts |
| `build_env` | empty | newline-separated `NAME=value` lines for the builds and the capture; plain text, never a secret |
| `storybook_script` | `storybook:build` | builds the static Storybook |
| `storybook_dir` | `storybook-static` | the Storybook build, with its `index.json` |
| `build_script` | `build` | builds the app |
| `app_dir` | `build/client` | the app build, with its `index.html` (`dist` for a plain Vite app) |
| `mocks_module` | empty | the caller's module that prepares each page (see above) |
| `locale`, `timezone` | `en-US`, `UTC` | of the browser |
| `workers` | `3` | pages captured at a time (1-8) |
| `retention_days` | `14` | days the artifact is kept |

The caller grants `contents: write` and `pull-requests: write`; GitHub checks the permissions of every job of a
reusable workflow when the run starts. No secret is needed. `package.json` and the lockfile sit at the root of the
repository.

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
      install_args: --network-concurrency 1 --ignore-scripts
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
