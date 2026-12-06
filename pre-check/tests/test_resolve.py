"""Tests of review/resolve.py: which inline threads of fixed findings are
resolved - only the workflow's own threads of a finding in the fixed set that
nobody else replied to - and that a failure changes nothing else."""

import json
import os
import tempfile
import unittest
from unittest import mock

import fakes  # noqa: F401  (import paths)
from fakes import GitHubError

import resolve

FIXED = "0123456789abcdef"
OPEN = "fedcba9876543210"
BOT = {"__typename": "Bot", "login": "github-actions"}


def note(finding, author=BOT):
    return {"author": author, "body": "🔴 **[blocking]** t\n\nbody\n\n<!-- gi-pre-check-finding {} -->".format(finding)}


def thread(identifier, *comments, resolved=False, more=False):
    return {"id": identifier, "isResolved": resolved,
            "comments": {"pageInfo": {"hasNextPage": more}, "nodes": list(comments)}}


class DecisionTest(unittest.TestCase):
    def test_the_workflows_thread_of_a_fixed_finding_is_resolved(self):
        self.assertEqual(resolve.to_resolve([thread("T1", note(FIXED))], {FIXED}), ["T1"])
        # The bot's own follow-up does not stop it.
        self.assertEqual(resolve.to_resolve([thread("T1", note(FIXED), {"author": BOT, "body": "x"})], {FIXED}), ["T1"])

    def test_everything_else_stays_open(self):
        person = {"__typename": "User", "login": "someone"}
        other_bot = {"__typename": "Bot", "login": "dependabot"}
        cases = [
            thread("T", note(OPEN)),                                         # the finding is still open
            thread("T", note(FIXED), {"author": person, "body": "Not fixed, see line 3."}),   # a person replied
            thread("T", note(FIXED), {"author": other_bot, "body": "x"}),    # another bot replied
            thread("T", note(FIXED, author=person)),                         # a person's comment with the marker
            thread("T", note(FIXED, author={"__typename": "User", "login": "github-actions"})),
            thread("T", note(FIXED), resolved=True),                         # already resolved
            thread("T", note(FIXED), more=True),                             # comments not all listed
            thread("T", {"author": BOT, "body": "no marker"}),
            thread("T"),                                                     # no comments
            thread("T; DROP", note(FIXED)),                                  # an id of an unexpected shape
            {"id": "T", "comments": {"pageInfo": {"hasNextPage": False}, "nodes": [note(FIXED)]}},  # state unknown
        ]
        for case in cases:
            self.assertEqual(resolve.to_resolve([case], {FIXED}), [], case)
        self.assertEqual(resolve.to_resolve([thread("T", note(FIXED))], set()), [])


class FakeGraphQL:
    """Answers the threads query page by page and records the mutations."""

    def __init__(self, pages, fail=False):
        self.pages, self.fail, self.resolved, self.cursors = pages, fail, [], []

    def api(self, path, paginate=False, fields=None):
        assert path == "graphql"
        if "resolveReviewThread" in fields["query"]:
            if self.fail:
                raise GitHubError("forbidden")
            self.resolved.append(fields["thread"])
            return {}
        self.cursors.append(fields.get("cursor"))
        index = len(self.cursors) - 1
        return {"data": {"repository": {"pullRequest": {"reviewThreads": {
            "pageInfo": {"hasNextPage": index + 1 < len(self.pages), "endCursor": "c{}".format(index + 1)},
            "nodes": self.pages[index]}}}}}


class ResolveTest(unittest.TestCase):
    def test_every_page_is_read_and_only_the_chosen_threads_are_resolved(self):
        gh = FakeGraphQL([[thread("T1", note(FIXED)), thread("T2", note(OPEN))], [thread("T3", note(FIXED))]])
        self.assertEqual(resolve.resolve(gh, "gi-org-pl/app", "7", {FIXED}), (2, 0))
        self.assertEqual((gh.resolved, gh.cursors), (["T1", "T3"], [None, "c1"]))

    def test_nothing_is_read_without_fixed_findings(self):
        gh = FakeGraphQL([[thread("T1", note(FIXED))]])
        self.assertEqual(resolve.resolve(gh, "gi-org-pl/app", "7", set()), (0, 0))
        self.assertEqual(gh.cursors, [])

    def test_a_failed_mutation_is_counted(self):
        self.assertEqual(resolve.resolve(FakeGraphQL([[thread("T1", note(FIXED))]], fail=True), "gi-org-pl/app", "7", {FIXED}),
                         (0, 1))

    def test_the_command_takes_the_fixed_set_of_the_evaluation_and_never_fails(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = os.path.join(tmp, "evaluation.json")
            for evaluation, expected in (({"fixed": [{"id": FIXED}, {"id": "bad"}]}, {FIXED}),
                                         ({"fixed": [{"id": FIXED}], "withheld": True}, None)):
                with open(path, "w", encoding="utf-8") as fh:
                    json.dump(evaluation, fh)
                with mock.patch.object(resolve, "resolve", return_value=(1, 0)) as called, mock.patch("sys.stdout"):
                    self.assertEqual(resolve.main(["resolve.py", "gi-org-pl/app", "7", path]), 0)
                if expected is None:
                    called.assert_not_called()
                else:
                    self.assertEqual(called.call_args[0][3], expected)
            with open(path, "w", encoding="utf-8") as fh:
                json.dump({"fixed": [{"id": FIXED}]}, fh)
            with mock.patch.object(resolve, "resolve", side_effect=GitHubError("down")), mock.patch("sys.stdout"):
                self.assertEqual(resolve.main(["resolve.py", "gi-org-pl/app", "7", path]), 0)
        self.assertEqual(resolve.main(["resolve.py", "../x", "7", "p"]), 2)


if __name__ == "__main__":
    unittest.main()
