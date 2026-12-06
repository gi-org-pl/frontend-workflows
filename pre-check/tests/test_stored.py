"""Tests of context/stored.py: the Pre-check comment counts only while the
workflow alone wrote and edited it."""

import io
import unittest
from unittest import mock

import fakes
from fakes import WORKFLOW, FakeGitHub, GitHubError, edits

import stored

REPO = "gi-org-pl/app"
COMMENTS = "repos/gi-org-pl/app/issues/7/comments?per_page=100"
PERSON = {"__typename": "User", "login": "writer"}
BODY = "<!-- gi-pre-check -->\n<!-- gi-pre-check-state x -->\n## Pre-check: ✅ clean"


def comment(body=BODY, login="github-actions[bot]", node_id="IC_1"):
    return {"user": {"login": login}, "node_id": node_id, "body": body}


def gh(comments=None, history=None):
    routes = {COMMENTS: [comment()] if comments is None else comments}
    if history is not None:
        routes["graphql edits"] = history
    return FakeGitHub(routes)


class TrustTest(unittest.TestCase):
    def test_a_comment_only_the_workflow_wrote_and_edited_is_read(self):
        self.assertEqual(stored.read(gh(), REPO, 7), (BODY, False))
        self.assertEqual(stored.read(gh(history=edits(WORKFLOW, WORKFLOW)), REPO, 7), (BODY, False))

    def test_an_edit_by_anyone_else_makes_it_untrusted(self):
        cases = [
            edits(PERSON),                                   # a writer edited it
            edits(WORKFLOW, PERSON),                         # an older edit by a writer
            edits(None),                                     # an unknown (deleted) editor
            edits({"__typename": "Bot", "login": "dependabot"}),
            edits(WORKFLOW, deleted=True),                   # an entry of its history was deleted
            edits(WORKFLOW, more=True),                      # more history than the pages read
        ]
        for history in cases:
            self.assertEqual(stored.read(gh(history=history), REPO, 7), (None, True), history)
        last_by_writer = edits(WORKFLOW)
        last_by_writer["data"]["node"]["editor"] = PERSON
        self.assertEqual(stored.read(gh(history=last_by_writer), REPO, 7), (None, True))
        other_author = edits(WORKFLOW)
        other_author["data"]["node"]["author"] = PERSON
        self.assertEqual(stored.read(gh(history=other_author), REPO, 7), (None, True))
        self.assertEqual(stored.read(gh(history={"data": {"node": None}}), REPO, 7), (None, True))
        self.assertEqual(stored.read(gh(comments=[comment(node_id="bad id!")]), REPO, 7), (None, True))

    def test_only_the_first_workflow_comment_with_the_marker_counts(self):
        self.assertEqual(stored.read(gh(comments=[comment(login="writer"), comment(body="other")]), REPO, 7), (None, False))
        self.assertEqual(stored.read(gh(comments=[]), REPO, 7), (None, False))

    def test_the_newest_marker_comment_is_the_pre_check_comment(self):
        older, newer = comment(body=BODY + " (older)", node_id="IC_0"), comment()
        self.assertEqual(stored.read(gh(comments=[older, newer]), REPO, 7), (BODY, False))

        class PerNode(FakeGitHub):
            """The older comment is the workflow's alone, the newer was edited."""
            def api(self, path, paginate=False, fields=None):
                if path == "graphql":
                    return edits(WORKFLOW) if fields["id"] == "IC_0" else edits(PERSON)
                return super().api(path, paginate, fields)
        # An edited newest comment is not replaced by an older one (stale).
        self.assertEqual(stored.read(PerNode({COMMENTS: [older, newer]}), REPO, 7), (None, True))
        self.assertEqual(stored.verdicts(PerNode({COMMENTS: [dict(older, id=41), dict(newer, id=42)]}), REPO, 7),
                         [(41, True), (42, False)])

    def test_every_page_of_the_history_is_read(self):
        pages = [edits(WORKFLOW, more=True), edits(WORKFLOW)]

        class Paged(FakeGitHub):
            def api(self, path, paginate=False, fields=None):
                if path == "graphql":
                    self.calls.append(fields.get("cursor"))
                    return pages[len([c for c in self.calls if c is None or c == "c1"]) - 1]
                return super().api(path, paginate, fields)
        self.assertEqual(stored.read(Paged({COMMENTS: [comment()]}), REPO, 7), (BODY, False))

    def test_an_api_failure_raises(self):
        with self.assertRaises(GitHubError):
            stored.read(gh(history=GitHubError("down")), REPO, 7)


class CommandTest(unittest.TestCase):
    def run_main(self, args, github):
        with mock.patch.object(stored, "github", github), mock.patch("sys.stdout", new_callable=io.StringIO) as out:
            status = stored.main(["stored.py", REPO, "7"] + args)
        return status, out.getvalue()

    def fake(self, history=None):
        github = gh(history=history)
        github.GitHubError = GitHubError
        return github

    def test_lines_body_and_check(self):
        self.assertEqual(self.run_main(["line", "1"], self.fake()), (0, "<!-- gi-pre-check-state x -->\n"))
        self.assertEqual(self.run_main(["body"], self.fake()), (0, BODY + "\n"))
        self.assertEqual(self.run_main(["check"], self.fake())[0], 0)

    def test_an_edited_comment_prints_nothing(self):
        self.assertEqual(self.run_main(["line", "1"], self.fake(edits(PERSON))), (0, ""))
        self.assertEqual(self.run_main(["body"], self.fake(edits(PERSON))), (0, ""))
        self.assertEqual(self.run_main(["check"], self.fake(edits(PERSON)))[0], 3)

    def test_ids_lists_every_marker_comment(self):
        github = gh(comments=[dict(comment(node_id="IC_0"), id=41), dict(comment(), id=42), dict(comment(), id="x")])
        github.GitHubError = GitHubError
        self.assertEqual(self.run_main(["ids"], github), (0, "41 trusted\n42 trusted\n"))
        github = gh(comments=[dict(comment(), id=42)], history=edits(PERSON))
        github.GitHubError = GitHubError
        self.assertEqual(self.run_main(["ids"], github), (0, "42 edited\n"))

    def test_an_api_failure_exits_1(self):
        self.assertEqual(self.run_main(["line", "1"], self.fake(GitHubError("down")))[0], 1)
        self.assertEqual(self.run_main(["check"], self.fake(GitHubError("down")))[0], 1)

    def test_bad_arguments(self):
        self.assertEqual(stored.main(["stored.py", "../x", "7", "check"]), 2)
        self.assertEqual(stored.main(["stored.py", REPO, "x", "check"]), 2)


assert fakes  # import paths


if __name__ == "__main__":
    unittest.main()
