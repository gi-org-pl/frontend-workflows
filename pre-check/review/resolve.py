#!/usr/bin/env python3
"""Resolves the inline threads of the findings an incremental review found
fixed, as a person resolves their own comments once they are addressed.

Conservative on purpose - a thread is resolved only when all of these hold:
- the finding is in the evaluation's "fixed" set (review/evaluate.py combine:
  an earlier finding the reviewer reported fixed and did not give again),
- the thread is not resolved yet, and GitHub listed all of its comments,
- its first comment was posted by the workflow (the GitHub Actions bot) for
  that finding: it carries the marker `gi-pre-check-finding <id>` of it,
- every comment in the thread is the bot's: a thread anyone else replied to
  stays open, so that the person who replied decides - a reply may dispute
  the fix or ask something the bot cannot answer.
Nothing else is touched: no thread of a person, of another bot, or of a
finding that is still open.

It uses the review job's token, which already has `pull-requests: write` (the
permission the inline comments are posted with); GitHub's
`resolveReviewThread` mutation needs nothing more. Resolving is a convenience:
a failure is reported and never changes the check.

Usage: resolve.py REPO PR_NUMBER EVALUATION_JSON
"""

import json
import os
import re
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(os.path.dirname(HERE), "context"))

import github  # noqa: E402

FINDING = re.compile(r"<!-- gi-pre-check-finding ([0-9a-f]{16}) -->")
THREAD_ID = re.compile(r"^[A-Za-z0-9_=+/-]{1,200}$")
MAX_PAGES = 10
QUERY = """query($owner: String!, $name: String!, $number: Int!, $cursor: String) {
  repository(owner: $owner, name: $name) { pullRequest(number: $number) {
    reviewThreads(first: 100, after: $cursor) { pageInfo { hasNextPage endCursor }
      nodes { id isResolved comments(first: 50) { pageInfo { hasNextPage }
        nodes { author { __typename login } body } } } } } } }"""
MUTATION = """mutation($thread: ID!) { resolveReviewThread(input: {threadId: $thread}) { thread { isResolved } } }"""


def by_the_workflow(comment):
    """A comment of the GitHub Actions bot (in GraphQL: a Bot whose login is
    "github-actions"; the REST API calls it github-actions[bot])."""
    author = (comment or {}).get("author") or {}
    return author.get("__typename") == "Bot" and author.get("login") == "github-actions"


def to_resolve(threads, fixed):
    """The ids of THREADS to resolve for the finding ids FIXED (see above)."""
    chosen = []
    for thread in threads:
        if not isinstance(thread, dict) or thread.get("isResolved") is not False:
            continue
        comments = thread.get("comments") or {}
        nodes = comments.get("nodes") or []
        if (comments.get("pageInfo") or {}).get("hasNextPage") is not False or not nodes:
            continue
        if not all(by_the_workflow(c) for c in nodes):
            continue
        marker = FINDING.search(nodes[0].get("body") or "")
        if marker and marker.group(1) in fixed and THREAD_ID.match(thread.get("id") or ""):
            chosen.append(thread["id"])
    return chosen


def threads_of(gh, repo, number):
    owner, name = repo.split("/")
    threads, cursor = [], None
    for _ in range(MAX_PAGES):
        fields = {"owner": owner, "name": name, "number": int(number), "query": QUERY}
        if cursor:
            fields["cursor"] = cursor
        page = gh.api("graphql", fields=fields)["data"]["repository"]["pullRequest"]["reviewThreads"]
        threads += page["nodes"]
        if not page["pageInfo"]["hasNextPage"]:
            break
        cursor = page["pageInfo"]["endCursor"]
    return threads


def resolve(gh, repo, number, fixed):
    """(resolved, failed) counts."""
    if not fixed:
        return 0, 0
    resolved = failed = 0
    for thread in to_resolve(threads_of(gh, repo, number), fixed):
        try:
            gh.api("graphql", fields={"thread": thread, "query": MUTATION})
            resolved += 1
        except github.GitHubError:
            failed += 1
    return resolved, failed


def main(argv):
    if (len(argv) != 4 or not re.match(r"^[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+$", argv[1]) or not argv[2].isdigit()
            or any(part in (".", "..") for part in argv[1].split("/"))):
        print(__doc__, file=sys.stderr)
        return 2
    with open(argv[3], encoding="utf-8") as fh:
        evaluation = json.load(fh)
    if evaluation.get("withheld"):
        return 0
    fixed = {e.get("id") for e in evaluation.get("fixed") or [] if re.match(r"^[0-9a-f]{16}$", str(e.get("id")))}
    try:
        resolved, failed = resolve(github, argv[1], argv[2], fixed)
    except (github.GitHubError, KeyError, TypeError, ValueError):
        print("::warning title=Pre-check::Could not read the review threads; the threads of fixed findings stay open.")
        return 0
    print("Threads of fixed findings: {} resolved, {} could not be resolved.".format(resolved, failed))
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
