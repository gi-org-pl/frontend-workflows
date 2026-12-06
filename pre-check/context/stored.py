#!/usr/bin/env python3
"""The Pre-check comment, read only while the workflow alone wrote it.

The state line, the record of findings and the stored outcome that the gate,
the collector and the review job build on come from the Pre-check comment:
the newest comment of the workflow's account (github-actions[bot]) that starts
with the marker. Its author alone is not enough: anyone with write access to
the repository can edit a comment, and could forge an outcome, an anchor or an
empty record. So the comment counts only when every edit in its history is
the workflow's own: GitHub's GraphQL API lists the edits of a comment
(`userContentEdits`, the created version included), each with its editor; the
workflow's own in-place updates show the editor as the Bot "github-actions"
(checked on the comments of gi-org-pl/mypolitics-app). A comment with any
other editor, an edit whose editor is unknown, a deleted entry of its history,
or more history than MAX_PAGES pages counts as edited: the pre-check then
trusts nothing in it - no carry-over, no incremental review, no stored outcome
for a review event - and report.sh retires it and writes a new comment.

Command line, for report.sh:
  stored.py REPO PR_NUMBER line N   print line N (0 the marker, 1 the state,
                                    2 the record) of the comment; nothing when
                                    there is none or it was edited
  stored.py REPO PR_NUMBER body     print the whole comment, likewise
  stored.py REPO PR_NUMBER check    exit 0 when there is no comment or it is
                                    the workflow's alone, 3 when it was edited
  stored.py REPO PR_NUMBER ids      print "ID trusted|edited" for every marker
                                    comment, oldest first
Any API failure exits 1.
"""

import os
import re
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
sys.path.insert(0, os.path.dirname(HERE))

import contracts  # noqa: E402
import github  # noqa: E402

MAX_PAGES = 10
QUERY = """query($id: ID!, $cursor: String) { node(id: $id) { ... on IssueComment {
  author { __typename login } lastEditedAt editor { __typename login }
  userContentEdits(first: 100, after: $cursor) { pageInfo { hasNextPage endCursor }
    nodes { deletedAt editor { __typename login } } } } } }"""


def by_the_workflow(actor):
    """The GitHub Actions bot, as the GraphQL API names it."""
    return isinstance(actor, dict) and actor.get("__typename") == "Bot" and actor.get("login") == "github-actions"


def untouched(gh, node_id):
    """Whether only the workflow wrote and edited the comment NODE_ID."""
    if not re.match(r"^[A-Za-z0-9_=-]{1,200}$", node_id or ""):
        return False
    cursor = None
    for _ in range(MAX_PAGES):
        fields = {"id": node_id, "query": QUERY}
        if cursor:
            fields["cursor"] = cursor
        node = (gh.api("graphql", fields=fields).get("data") or {}).get("node")
        if not isinstance(node, dict) or not by_the_workflow(node.get("author")):
            return False
        if node.get("lastEditedAt") and not by_the_workflow(node.get("editor")):
            return False
        edits = node.get("userContentEdits") or {}
        for edit in edits.get("nodes") or []:
            if not isinstance(edit, dict) or edit.get("deletedAt") or not by_the_workflow(edit.get("editor")):
                return False
        page = edits.get("pageInfo") or {}
        if page.get("hasNextPage") is False:
            return True
        cursor = page.get("endCursor")
        if not cursor:
            return False
    return False


def marker_comments(gh, repo, number):
    """Every comment of the workflow's account that starts with the marker,
    oldest first (the order of the API). Normally there is one; after a
    retirement that could not be written there can be more."""
    comments = gh.api("repos/{}/issues/{}/comments?per_page=100".format(repo, number), paginate=True)
    return [c for c in comments or [] if isinstance(c, dict) and (c.get("user") or {}).get("login") == contracts.BOT
            and (c.get("body") or "").startswith(contracts.MARKER)]


def read(gh, repo, number):
    """(body, edited): the body of the Pre-check comment - the NEWEST marker
    comment, the one report.sh writes to - or None when there is none, or
    when it was edited (EDITED then says so). An older marker comment never
    stands in for an edited newer one: its state would be stale. Raises
    github.GitHubError (or KeyError, TypeError) when the API cannot be read."""
    found = marker_comments(gh, repo, number)
    if not found:
        return None, False
    newest = found[-1]
    if not untouched(gh, newest.get("node_id") or ""):
        return None, True
    return newest["body"].replace("\r\n", "\n"), False


def verdicts(gh, repo, number):
    """[(REST id, trusted)] of every marker comment, oldest first; report.sh
    writes to the newest trusted one and retires every other."""
    return [(c.get("id"), untouched(gh, c.get("node_id") or "")) for c in marker_comments(gh, repo, number)]


def main(argv):
    if (len(argv) < 4 or not re.match(r"^[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+$", argv[1]) or not argv[2].isdigit()
            or any(part in (".", "..") for part in argv[1].split("/"))):
        print(__doc__, file=sys.stderr)
        return 2
    try:
        if argv[3] == "ids":
            for identifier, trusted in verdicts(github, argv[1], argv[2]):
                if str(identifier).isdigit():
                    print(identifier, "trusted" if trusted else "edited")
            return 0
        body, edited = read(github, argv[1], argv[2])
    except (github.GitHubError, KeyError, TypeError, AttributeError, ValueError):
        return 1
    if argv[3] == "check":
        return 3 if edited else 0
    if body is None:
        return 0
    if argv[3] == "body":
        sys.stdout.write(body if body.endswith("\n") else body + "\n")
        return 0
    if argv[3] == "line" and len(argv) == 5 and argv[4].isdigit():
        print(contracts.comment_line(body, int(argv[4])))
        return 0
    return 2


if __name__ == "__main__":
    sys.exit(main(sys.argv))
