#!/usr/bin/env python3
"""The gate of the front-end pre-check: checks the inputs and decides.

In Python rather than Bash because it is decision logic - input shapes, the
eligibility rules, the run limit - and tests/test_gate.py exercises every
branch of it without GitHub.

Verdicts (written to GITHUB_OUTPUT as verdict= and reason=, with the
fingerprint of the description, the fingerprint of the review settings and,
for carry, the patch set and the base it was taken against; for run, since=
or full_reason=, see incremental, and bot=, the one bot the reviewer's action
may run for, when Dependabot itself triggered the run):
  run     review the pull request: only the changes since the commit of the
          stored result (since=, an incremental review) when that result can
          be built on, otherwise all of it (full_reason= says why)
  carry   the pull request's patch set, description and review settings are
          byte-identical to those of the stored result (a merge of the base
          branch or a rebase that changed nothing the pull request shows):
          the review job carries that result over to the new head, with no
          new review (see carry_over)
  queue   a merge queue entry; the review job checks its pull requests
  review  a pull_request_review event; the review job derives the check of
          the current head again from the stored result, with no new review
  skip    not pre-checked (fork, draft, no secret, a bot other than Dependabot,
          no write access, other event); the review job FAILS - a skip is
          never a green check
  block   over the hourly run limit; the review job fails as well
An invalid input exits 1, which fails the review job too.
"""

import datetime
import os
import re
import sys
import time

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, "context"))
sys.path.insert(0, HERE)

import contracts  # noqa: E402
import github  # noqa: E402
import stored  # noqa: E402


class Invalid(Exception):
    pass


def in_range(value, low, high):
    return bool(re.match(r"^[0-9]{1,6}$", value or "")) and low <= int(value) <= high


def check_inputs(env):
    repo_owner = env.get("REPO", "").split("/")[0]
    if not re.match(r"^[A-Za-z0-9._-]{1,64}$", env.get("MODEL", "")):
        raise Invalid("model")
    for key, low, high in (("MAX_TURNS", 1, 200), ("MAX_DIFF_LINES", 100, 20000), ("TIMEOUT", 1, 50), ("MAX_RUNS", 1, 60),
                           ("INCREMENTAL_MAX_LINES", 0, 20000), ("INCREMENTAL_MAX_SHARE", 1, 100)):
        if not in_range(env.get(key), low, high):
            raise Invalid(key.lower())
    for pattern in env.get("EXCLUDE_PATHS", "").splitlines():
        if pattern and not re.match(r"^[A-Za-z0-9._*/-]{1,200}$", pattern):
            raise Invalid("exclude_paths")
    for repo in env.get("DOC_REPOS", "").splitlines():
        if repo and not re.match(r"^{}/[A-Za-z0-9._-]+$".format(re.escape(repo_owner)), repo):
            raise Invalid("doc_repos")
    if not re.match(r"^[0-9a-f]{40}$", env.get("STANDARDS_REF", "")):
        raise Invalid("standards_ref must be a full commit SHA of gi-org-pl/gi-tech-standards")
    if not re.match(r"^[0-9a-f]{40}$", env.get("WORKFLOW_SHA", "")):
        raise Invalid("job.workflow_sha is empty; the scripts cannot be pinned")
    workflow_repository = env.get("WORKFLOW_REPOSITORY", "")
    if not re.match(r"^[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+$", workflow_repository) or any(
            part in (".", "..") for part in workflow_repository.split("/")):
        raise Invalid("job.workflow_repository")


def runs_last_hour(gh, env, now):
    """Runs of this caller workflow for this pull request in the last hour,
    over every page, not counting runs the caller's own `if` skipped."""
    repo, caller = env["REPO"], env.get("CALLER_REF", "")
    path = caller[len(repo) + 1:] if caller.startswith(repo + "/") else caller
    path = path.split("@")[0]
    if not re.match(r"^[A-Za-z0-9._/-]+$", path):
        return 0
    since = (now - datetime.timedelta(hours=1)).strftime("%Y-%m-%dT%H:%M:%SZ")
    branch = re.sub(r"[^A-Za-z0-9._/-]", lambda m: "%{:02X}".format(ord(m.group(0))), env.get("HEAD_REF", ""))
    pages = gh.api("repos/{}/actions/runs?event=pull_request&branch={}&created=%3E%3D{}&per_page=100".format(repo, branch, since), paginate=True)
    number = int(env["PR_NUMBER"])
    count = 0
    for page in pages:
        for run in page.get("workflow_runs", []):
            # The path may come with a ref ("...yml@main").
            if (run.get("path") or "").split("@")[0] == path and run.get("conclusion") != "skipped" and any(
                    p.get("number") == number for p in run.get("pull_requests") or []):
                count += 1
    return count


def decide(gh, env, now=None, sleep=time.sleep, outputs=None):
    """Returns (verdict, reason). For carry, OUTPUTS (a dict) receives what
    carry_over found."""
    event = env.get("EVENT", "")
    if event == "merge_group":
        return "queue", "a merge queue entry; its pull requests must have passed the pre-check on their heads."
    if event == "pull_request_review":
        # No new review and no secret: the review job derives the check of the
        # current head again from the stored result and the approvals.
        return "review", "a review was submitted, dismissed or edited; the check is derived again from the stored result."
    if event != "pull_request":
        return "skip", "the event is {}, which the pre-check does not review.".format(re.sub(r"[^a-z_]", "", event))
    if env.get("HEAD_REPO") != env.get("REPO"):
        return "skip", "the pull request comes from a fork, where secrets are not available."
    if env.get("DRAFT") == "true":
        return "skip", "the pull request is a draft; it is reviewed when it is marked ready for review."
    if env.get("HAS_TOKEN") != "true":
        return "skip", "the secret CLAUDE_CODE_OAUTH_TOKEN is not available to this repository."
    actor = env.get("ACTOR", "")
    author_is_bot = env.get("AUTHOR_TYPE") == "Bot"
    from_dependabot = author_is_bot and env.get("AUTHOR_LOGIN") == contracts.DEPENDABOT
    if (author_is_bot and not from_dependabot) or (actor.endswith("[bot]") and not (from_dependabot and actor == contracts.DEPENDABOT)):
        return "skip", "the pull request or the push comes from a bot other than Dependabot."
    # Cost control, not a trust boundary: the actor only triggered the event;
    # the content may come from anyone. Dependabot itself has no collaborator
    # permission (the API answers "none"): its runs pass on the identity GitHub
    # gives the event, and the caller's dependabot.yml limits how many pull
    # requests it opens. A person who pushes to its pull request is checked
    # like anyone else.
    if actor != contracts.DEPENDABOT:
        try:
            permission = gh.api("repos/{}/collaborators/{}/permission".format(env["REPO"], actor)).get("permission")
        except github.GitHubError:
            permission = "unknown"
        if permission not in ("admin", "write"):
            return "skip", "the person who triggered the run has no write access."
    elif outputs is not None:
        # The reviewer's action refuses a run a bot triggered unless that bot is
        # in its allowed_bots: only Dependabot, and only for a run it triggered.
        outputs["bot"] = contracts.DEPENDABOT
    if env.get("ACTION") == "edited":
        sleep(30)  # debounce: a newer edit within this time cancels this gate
    carried = carry_over(gh, env)
    if carried:
        if outputs is not None:
            outputs.update(carried)
        return "carry", ("the changes and the description are byte-identical to those of commit {}, reviewed with the "
                         "outcome {}; that result is carried over without a new review. Use \"Re-run all jobs\" to "
                         "review it again.").format(carried["reviewed"][:7], carried["outcome"])
    try:
        runs = runs_last_hour(gh, env, now or datetime.datetime.now(datetime.timezone.utc))
    except github.GitHubError:
        runs = 0  # the limit is cost control; an API failure does not block a review
    limit = int(env["MAX_RUNS"])
    if runs > limit:
        return "block", "this pull request had {} pre-check runs in the last hour, more than {}; re-run the job later.".format(runs, limit)
    plan = incremental(gh, env)
    if outputs is not None:
        outputs.update(plan)
    if plan.get("since"):
        return "run", "reviewing the changes since commit {}, which the stored result is for.".format(plan["since"][:7])
    return "run", "reviewing the whole pull request: {}.".format(contracts.FULL_REASONS[plan["full"]])


MARKER = contracts.MARKER


def stored_state(gh, repo, number):
    """(state, edited): the state line of the Pre-check comment
    (contracts.parse_state) - its second line, which only the workflow
    writes - read only while the workflow alone wrote and edited the comment
    (context/stored.py); None when there is none or it was edited (EDITED
    says which). Raises on an API failure."""
    body, edited = stored.read(gh, repo, number)
    return (contracts.parse_state(contracts.comment_line(body, 1)) if body else None), edited


def incremental(gh, env):
    """Whether this run may review only the changes since the stored result -
    as a person re-reviews a pull request after new commits - and since which
    commit: {"since": the head the stored result is for}, or {"full": a code
    of contracts.FULL_REASONS}. Only a result the workflow stored in its own
    comment counts, and only when all of these hold; the collector reads that
    result again, works out the changes since its commit and still reviews in
    full when they are too large or cannot be told apart from what the base
    branch brought in (context/increment.py):
    - a first attempt: "Re-run all jobs" (and "Re-run failed jobs") review
      everything,
    - incremental reviews are on (INCREMENTAL_MAX_LINES above 0),
    - the state line names an anchor (contracts.STATE_RE): a complete review
      - one that left a record of its findings: the reviewer read its whole
      diff, nothing was cut and nothing withheld - either the stored result
      itself, or the last one before runs that ended without a result,
    - the anchor was reviewed with the same settings (the workflow commit
      among them),
    - its commit is an ancestor of this head, or this head itself (the
      compare API says "ahead" or "identical"): not after a rebase or a
      force-push. The increment then spans everything since that commit.
    Any API failure means a full review."""
    if env.get("RUN_ATTEMPT", "1") != "1":
        return {"full": "rerun"}
    if not in_range(env.get("INCREMENTAL_MAX_LINES"), 1, 20000):
        return {"full": "off"}
    repo, number, head = env["REPO"], env.get("PR_NUMBER", ""), env.get("HEAD_SHA", "")
    if not re.match(r"^[0-9a-f]{40}$", head):
        return {"full": "unknown"}
    try:
        state, edited = stored_state(gh, repo, number)
    except (github.GitHubError, KeyError, TypeError, AttributeError):
        return {"full": "unknown"}
    if edited:
        return {"full": "edited"}
    if not state:
        return {"full": "first"}
    if state["config"] == "none":
        return {"full": "older"}
    config = contracts.config_fingerprint(env)
    if state["findings"] == "none":
        # No anchor: no complete review to build on (a run without a result
        # keeps the anchor before it, so here there was none).
        if state["config"] != config:
            return {"full": "settings"}
        return {"full": "incomplete" if state["outcome"] in contracts.CARRYABLE else "first"}
    if state["anchor_config"] != config:
        return {"full": "settings"}
    try:
        status = gh.api("repos/{}/compare/{}...{}?per_page=1".format(repo, state["anchor"], head)).get("status")
    except (github.GitHubError, KeyError, TypeError, AttributeError):
        return {"full": "unknown"}
    if status not in ("ahead", "identical"):
        return {"full": "rebased"}
    return {"since": state["anchor"]}


def carry_over(gh, env):
    """Whether the result stored for an earlier head holds for this one
    unchanged: the stored outcome is one of a finished review
    (contracts.CARRYABLE), and the pull request's patch set (every file
    record of `pulls/N/files`: name, status, patch, and the mode of each path
    at the head), its description outside the screenshots section, its draft
    state and the review settings are byte-identical to those the stored
    result was reviewed with. Returns what
    the review job needs to carry it over, or None: on any difference, on a
    re-run (a re-run of all jobs always reviews), when the pull request has
    moved on from the event's head, when GitHub did not list every file or the
    head tree is too large to list, and when anything cannot be read - each of
    which means a normal review."""
    if env.get("RUN_ATTEMPT", "1") != "1":
        return None
    repo, number = env["REPO"], env.get("PR_NUMBER", "")
    try:
        pr = gh.api("repos/{}/pulls/{}".format(repo, number))
        if not env.get("HEAD_SHA") or pr["head"]["sha"] != env["HEAD_SHA"]:
            return None
        state, _ = stored_state(gh, repo, number)
        if not state or state["outcome"] not in contracts.CARRYABLE:
            return None
        files = gh.api("repos/{}/pulls/{}/files?per_page=100".format(repo, number), paginate=True)
        modes = contracts.tree_modes(gh.api("repos/{}/git/trees/{}?recursive=1".format(repo, env["HEAD_SHA"])), files)
    except (github.GitHubError, KeyError, TypeError, AttributeError):
        return None
    patches = contracts.patches_fingerprint(files, pr.get("changed_files", ""), modes) if modes is not None else None
    fingerprint = contracts.fingerprint(pr)
    if (patches is None or state["patches"] != patches or state["fingerprint"] != fingerprint
            or state["config"] != contracts.config_fingerprint(env)):
        return None
    return {"fingerprint": fingerprint, "patches": patches, "base": pr["base"]["sha"],
            "outcome": state["outcome"], "reviewed": state["reviewed"]}


def pr_fingerprint(gh, env):
    """The fingerprint (contracts.fingerprint) of the pull request as this
    run's gate saw it, read after the debounce; "" outside a pull request or
    when the API cannot be read (the publisher then checks the head, the base
    and the event time only)."""
    if env.get("EVENT") != "pull_request" or not env.get("PR_NUMBER"):
        return ""
    try:
        return contracts.fingerprint(gh.api("repos/{}/pulls/{}".format(env["REPO"], env["PR_NUMBER"])))
    except github.GitHubError:
        return ""


def main():
    env = dict(os.environ)
    try:
        check_inputs(env)
    except Invalid as name:
        print("::error title=Pre-check::Invalid setting: {}".format(name))
        return 1
    outputs = {}
    verdict, reason = decide(github, env, outputs=outputs)
    print("::notice title=Pre-check::" + reason)
    # A carried result is checked later against the very reading it was
    # decided on.
    fingerprint = outputs.get("fingerprint") or pr_fingerprint(github, env)
    with open(env["GITHUB_OUTPUT"], "a", encoding="utf-8") as fh:
        fh.write("verdict={}\nreason={}\nfingerprint={}\nconfig={}\npatches={}\nbase={}\nsince={}\nfull_reason={}\nbot={}\n".format(
            verdict, reason, fingerprint, contracts.config_fingerprint(env), outputs.get("patches", ""),
            outputs.get("base", ""), outputs.get("since", ""), outputs.get("full", ""),
            outputs.get("bot", "") if verdict == "run" else ""))
    if env.get("GITHUB_STEP_SUMMARY"):
        with open(env["GITHUB_STEP_SUMMARY"], "a", encoding="utf-8") as fh:
            fh.write("Pre-check: {}\n".format(reason))
    return 0


if __name__ == "__main__":
    sys.exit(main())
