"""Tests of review/render.py: presentation only - every finding with its body,
plain-text escaping, allowlisted links, and that display limits do not touch
the outcome."""

import copy
import os
import re
import sys
import unittest
from unittest import mock

import fakes  # noqa: F401  (import paths)
import render
import typical
from test_evaluate import (EARLIER_BLOCKING, EARLIER_MINOR, finding, full_review, incremental_scope, outcome, result, scope,
                           status)

SNAPSHOT = os.path.join(os.path.dirname(os.path.abspath(__file__)), "snapshots", "typical-comment.txt")


def typical_comment(res=None, sc=None, coverage="full"):
    res, sc = res or copy.deepcopy(typical.RESULT), sc or copy.deepcopy(typical.SCOPE)
    with mock.patch.dict(os.environ, typical.ENV):
        return render.render(res, sc, outcome(res, sc, coverage), coverage)


def rendered(res, sc=None):
    sc = sc or scope()
    return render.render(res, sc, outcome(res, sc), "full")


class PublicationTest(unittest.TestCase):
    def test_every_body_is_in_the_main_comment(self):
        findings = [finding("blocking", title="no line", body="evidence one"),
                    finding("blocking", title="outside hunk", body="evidence two", inline=True, line=99),
                    finding(title="inline ok", body="evidence three", inline=True, line=3)]
        comment, inline = rendered(result(findings))
        for text in ["evidence one", "evidence two", "evidence three"]:
            self.assertIn(text, comment)
        self.assertEqual(len(inline), 1)

    def test_more_than_fifteen_inline_findings_keep_their_bodies(self):
        findings = [finding(title="t{}".format(i), body="body{}".format(i), inline=True, line=2) for i in range(20)]
        comment, inline = rendered(result(findings))
        self.assertEqual(len(inline), 15)
        for i in range(20):
            self.assertIn("body{}".format(i), comment)

    def test_display_cap_shows_blockers_and_keeps_the_outcome(self):
        findings = [finding(title="a{}".format(i)) for i in range(30)] + [finding("blocking", title="the blocker")]
        comment, _ = rendered(result(findings))
        self.assertIn("the blocker", comment)
        self.assertIn("## Pre-check: ❌ changes needed · 1 blocking, 30 minor findings", comment)
        self.assertIn("31 findings were returned", comment)

    def test_identical_titles_at_two_lines_stay_distinct(self):
        findings = [finding(title="same", inline=True, line=2), finding(title="same", inline=True, line=4)]
        _, inline = rendered(result(findings))
        self.assertEqual(len({i["fingerprint"] for i in inline}), 2)

    def test_advisory_is_not_called_no_findings(self):
        comment, _ = rendered(result([finding()]))
        self.assertIn("## Pre-check: ✅ passed · 1 minor finding\n", comment)
        self.assertNotIn("no findings", comment)


class AllowedLinkTest(unittest.TestCase):
    def test_legit_links_pass(self):
        for url in ["https://github.com/gi-org-pl/repo/blob/main/x.md#L10",
                    "https://github.com/gi-org-pl/mypolitics-app/actions/runs/123",
                    "https://www.figma.com/design/KEY/name?node-id=1-2",
                    "https://figma.com/design/KEY/name?node-id=1-2",
                    "https://gi.org.pl/path"]:
            self.assertTrue(render.allowed_link(url), url)

    def test_traversal_and_tricks_are_rejected(self):
        for url in ["https://github.com/gi-org-pl/../other-org/repo",
                    "https://github.com/gi-org-pl/%2e%2e/other-org/repo",
                    "https://github.com/gi-org-pl/.%2e/other-org/repo",
                    "https://github.com/gi-org-pl/%2e./other-org/repo",
                    "https://github.com/gi-org-pl/..%2fother-org/repo",
                    "https://github.com/gi-org-pl/%252e%252e/other-org/repo",
                    "https://github.com/gi-org-pl/%2E%2E/other-org/repo",
                    "https://github.com/gi-org-pl/x%5c..%5cevil",
                    "https://github.com/gi-org-pl//evil",
                    "https://github.com/evil-org/repo",
                    "https://github.com.evil.example/gi-org-pl/",
                    "http://github.com/gi-org-pl/repo",
                    "https://figma.com.evil.example/x"]:
            self.assertFalse(render.allowed_link(url), url)


class EscapeTest(unittest.TestCase):
    def assert_no_link(self, text):
        out = render.multi_line(text, 3000)
        self.assertNotRegex(out, r"(?<!\\)\[[^\]]*(?<!\\)\]\(", out)
        self.assertNotRegex(out, r"(?m)^\s*(?<!\\)\[[^\]]+(?<!\\)\]:", out)
        self.assertNotRegex(out, r"(?i)https?://", out)
        self.assertNotRegex(out, r"(?i)\bwww\.", out)
        self.assertNotIn("<", out)

    def test_no_model_link_survives(self):
        for text in ["[x](https://evil.example)", "[Review][evidence]\n\n[evidence]: //attacker.example/collect",
                     "[shortcut]\n\n[shortcut]: https://evil.example", "<https://evil.example>",
                     "https://evil.example/raw", "www.evil.example", "see //attacker.example/x",
                     "[x](https://github.com/gi-org-pl/../evil)", "%68ttps://evil.example"]:
            self.assert_no_link(text)

    def test_mentions_html_images(self):
        out = render.one_line("@team <b>x</b> ![i](https://evil.example/p.png) a@b.example", 400)
        for bad in ["@team", "<b>", "![", "a@b"]:
            self.assertNotIn(bad, out)

    def test_no_markdown_structure_from_the_model(self):
        out = render.multi_line("# heading\n- item\n> quote\n| a | b |\n**Result:** passed", 3000)
        for line in out.split("\n"):
            self.assertFalse(line.startswith(("#", "- ", ">", "|", "**")), line)

    def test_suggestion_fence_becomes_plain_code(self):
        out = render.multi_line("x\n```suggestion\ncode\n```", 3000)
        self.assertNotIn("suggestion", out)
        self.assertIn("```\ncode\n```", out)

    def test_code_stays_literal(self):
        self.assertIn("`a < b`", render.one_line("see `a < b` here", 400))

    def test_tokens_are_redacted(self):
        self.assertNotIn("sk-ant-oat01", render.one_line("sk-ant-oat01-" + "A" * 40, 400))


class UnreadContextTest(unittest.TestCase):
    def test_unread_context_is_listed_and_the_result_says_why_it_is_not_clean(self):
        sc = scope(unread_context=["the linked document gi-org-pl/product/a.md (it could not be read)"])
        comment, _ = render.render(result(), sc, outcome(result(), sc), "full")
        self.assertIn("## Pre-check: ✅ passed · no findings", comment)
        self.assertIn("Not clean: some linked context was not read in full", comment)
        self.assertIn("Linked context not read in full (does not need a person by itself)", comment)
        self.assertIn(r"gi\-org\-pl/product/a\.md", comment)


def visible(comment):
    """What a reader sees before opening anything: the comment without its
    folded blocks and hidden markers."""
    folded = re.sub(r"(?s)<details>.*?</details>", "", comment)
    return re.sub(r"<!--.*?-->", "", folded)


class CompactCommentTest(unittest.TestCase):
    def test_typical_result_matches_the_snapshot(self):
        comment, _ = typical_comment()
        with open(SNAPSHOT, encoding="utf-8") as fh:
            self.assertEqual(comment, fh.read())

    def test_typical_result_is_short_before_the_folds(self):
        comment, _ = typical_comment()
        self.assertLess(len(visible(comment)), 3000)
        self.assertIn("## Pre-check: ✅ passed · 3 minor findings", comment)
        self.assertEqual(comment.count("<details>"), 4)  # findings, decisions, scope, excluded files

    def test_where_links_are_built_from_the_scope(self):
        comment, _ = typical_comment()
        self.assertIn("[authClient\\.ts\\:4](https://github.com/gi-org-pl/mypolitics-app/blob/{}/"
                      "src/services/auth/client/authClient.ts#L4)".format(typical.HEAD), comment)
        res = copy.deepcopy(typical.RESULT)
        res["findings"][0]["path"] = "https://evil.example/x.ts"
        comment, _ = typical_comment(res)
        # A path that is not a changed file is shown as code (never a link).
        self.assertIn("| `x.ts:4` |", comment)
        self.assertNotIn("](https://evil", comment)

    def test_a_removed_line_of_a_renamed_file_links_to_its_old_name(self):
        res, sc = copy.deepcopy(typical.RESULT), copy.deepcopy(typical.SCOPE)
        sc["renamed"] = [{"from": "src/services/auth/client/oldClient.ts", "to": "src/services/auth/client/authClient.ts",
                          "status": "renamed"}]
        res["findings"][0]["side"] = "LEFT"
        comment, _ = typical_comment(res, sc)
        self.assertIn("/blob/{}/src/services/auth/client/oldClient.ts#L4)".format(typical.BASE), comment)

    def test_a_pipe_in_a_title_stays_in_its_cell(self):
        for title in ["Union `a | b` and a | c", "Handle A | B", "Path `a\\|b` or c\\|d", "Even `a\\\\|b` run"]:
            res = copy.deepcopy(typical.RESULT)
            res["findings"][0]["title"] = title
            comment, _ = typical_comment(res)
            row = next(line for line in comment.split("\n") if line.startswith("| 🟡 | " + title[:4]))
            # A cell boundary is a pipe after an even number of backslashes.
            boundaries = re.findall(r"(?<!\\)(?:\\\\)*\|", row)
            self.assertEqual(len(boundaries), 4, (title, row))

    def test_needs_a_person_headline_and_status(self):
        sc = copy.deepcopy(typical.SCOPE)
        sc["workflow_changes"] = [".github/workflows/ci.yml"]
        sc["human_paths"] = [{"path": ".github/workflows/ci.yml", "reason": "CI workflow"}]
        comment, _ = typical_comment(sc=sc)
        self.assertIn("## Pre-check: ⚠️ needs a person (it changes CI workflows) · 3 minor findings", comment)
        self.assertIn("The check fails until a person who can write to the repository, other than the author, "
                      "approves this commit", comment)
        with mock.patch.dict(os.environ, {"APPROVAL_GATE": "approved"}):
            comment, _ = typical_comment(sc=sc)
        self.assertIn("The check passes: a person who can write to the repository approved this commit", comment)
        with mock.patch.dict(os.environ, {"APPROVAL_GATE": "current-head"}):
            comment, _ = typical_comment(sc=sc)
        self.assertIn("The check passes: a person's review and approval of this commit is the gate", comment)

    def test_changes_headline(self):
        res = copy.deepcopy(typical.RESULT)
        res["findings"][0]["severity"] = "blocking"
        comment, _ = typical_comment(res)
        self.assertIn("## Pre-check: ❌ changes needed · 1 blocking, 2 minor findings", comment)
        self.assertIn("| 🔴 | The stand", comment)

    def test_more_than_five_decisions_are_folded(self):
        res = copy.deepcopy(typical.RESULT)
        res["decisions"]["new_dependencies"] = [typical.decision("dep{}".format(i), "added.", "low") for i in range(3)]
        comment, _ = typical_comment(res)
        top = comment.split("**Decisions to look at**")[1].split("**For QA**")[0]
        self.assertEqual(top.count("\n- **"), 5)
        self.assertTrue(top.strip().startswith("- **Session state**"))  # high first, in category order
        self.assertIn("<summary>All technical decisions (10)</summary>", comment)
        self.assertIn("dep2", comment.split("All technical decisions")[1])

    def test_qa_steps_are_capped_for_display(self):
        res = copy.deepcopy(typical.RESULT)
        res["qa"] = ["step {}".format(i) for i in range(8)]
        comment, _ = typical_comment(res)
        self.assertIn("5. step 4", comment)
        self.assertNotIn("6. step 5", comment)


class CarriedTest(unittest.TestCase):
    """A result carried over to a byte-identical head: the stored comment with
    a line under the heading, nothing of it reviewed or rendered again."""

    STATE = ("<!-- gi-pre-check-state event_time=2026-12-05T10:00:00Z fingerprint=none head={0} base=none "
             "outcome=clean -->").format("c" * 40)

    def stored(self):
        comment, _ = typical_comment()
        lines = comment.split("\n")
        return "\n".join([lines[0], self.STATE] + lines[1:])

    def test_the_stored_comment_is_kept_with_a_line_that_says_so(self):
        stored = self.stored()
        carried = render.carried(stored, "a" * 40, "c" * 40)
        lines = carried.split("\n")
        self.assertEqual(lines[0], render.MARKER)
        self.assertTrue(lines[1].startswith("## Pre-check: ✅ passed"))
        self.assertTrue(lines[3].startswith(render.CARRIED + "Carried over to `aaaaaaa` without a new review"))
        self.assertIn("`ccccccc`, which was reviewed", lines[3])
        self.assertNotIn("gi-pre-check-state", carried)
        # Everything else - findings, links, the footer - as it was.
        self.assertEqual(carried.replace(lines[3] + "\n\n", ""), stored.replace(self.STATE + "\n", ""))

    def test_a_second_carry_over_replaces_the_line(self):
        once = render.carried(self.stored(), "a" * 40, "c" * 40)
        twice = render.carried(once, "d" * 40, "c" * 40)
        self.assertEqual(twice.count(render.CARRIED), 1)
        self.assertIn("Carried over to `ddddddd`", twice)
        self.assertEqual(twice, render.carried(self.stored(), "d" * 40, "c" * 40))

    def test_the_same_head_is_kept_rather_than_carried_over(self):
        kept = render.carried(self.stored(), "c" * 40, "c" * 40)
        self.assertIn(render.CARRIED + "Kept without a new review", kept)
        self.assertNotIn("Carried over", kept)

    def test_the_needs_a_person_status_is_that_of_the_new_head(self):
        res = copy.deepcopy(typical.RESULT)
        sc = copy.deepcopy(typical.SCOPE)
        sc["workflow_changes"] = [".github/workflows/ci.yml"]
        with mock.patch.dict(os.environ, dict(typical.ENV, APPROVAL_GATE="approved")):
            comment, _ = render.render(res, sc, outcome(res, sc), "full")
        self.assertIn(render.HUMAN_STATUS["approved"], comment)
        with mock.patch.dict(os.environ, {"APPROVAL_GATE": "none"}):
            carried = render.carried(comment, "a" * 40, "c" * 40)
        self.assertNotIn(render.HUMAN_STATUS["approved"], carried)
        self.assertIn(render.HUMAN_STATUS["none"], carried)

    def test_the_record_of_findings_is_written_again_by_report_sh(self):
        lines = self.stored().split("\n")
        stored = "\n".join(lines[:2] + [render.contracts.RECORD_PREFIX + "QUJD -->"] + lines[2:])
        carried = render.carried(stored, "a" * 40, "c" * 40)
        self.assertNotIn("gi-pre-check-findings", carried)
        self.assertEqual(carried, render.carried(self.stored(), "a" * 40, "c" * 40))


class ReviewModeTest(unittest.TestCase):
    """The comment always says which review ran."""

    def comment(self, res, sc, earlier=None):
        with mock.patch.dict(os.environ, typical.ENV):
            return render.render(res, sc, outcome(res, sc, "full", earlier), "full")

    def test_a_full_review_says_so_and_why(self):
        self.assertIn("\n\nFull review of the pull request.\n\n", typical_comment()[0])
        sc = scope(review=full_review("rebased"))
        comment = self.comment(result(), sc)[0]
        self.assertIn("Full review of the pull request: the reviewed commit is no longer in the history of the head "
                      "(a rebase or a force-push).", comment)

    def test_an_incremental_review_says_since_which_commit(self):
        earlier = [dict(EARLIER_BLOCKING), dict(EARLIER_MINOR)]
        res = result(earlier_findings=[status(EARLIER_MINOR["id"], "fixed")])
        comment, inline = self.comment(res, incremental_scope(), earlier)
        self.assertIn("Reviewed the changes since `ccccccc`: 4 changed line(s) in 1 file(s), with the whole diff as "
                      "context; 2 earlier finding(s) checked again, 1 of them fixed.", comment)
        self.assertIn("- Checked: the changes since `ccccccc`", comment)
        # The earlier blocking finding was not reported fixed: it is still in
        # the table, without a link to a line that may have moved, and not
        # posted inline again.
        self.assertIn("| 🔴 | Off\\-by\\-one in the loop | `a.ts` |", comment)
        self.assertIn("Carried forward from an earlier review", comment)
        self.assertEqual(inline, [])
        self.assertIn("<details><summary>Fixed since `ccccccc` (1)</summary>", comment)
        self.assertIn("- 🟡 Design comparison incomplete - `pr.md`", comment)

    def test_a_finding_given_again_keeps_its_thread(self):
        again = finding("blocking", title="Off-by-one, still there", line=3, inline=True, earlier_id=EARLIER_BLOCKING["id"])
        res = result([again], earlier_findings=[status(EARLIER_MINOR["id"], "fixed")])
        comment, inline = self.comment(res, incremental_scope(), [dict(EARLIER_BLOCKING), dict(EARLIER_MINOR)])
        # Its inline comment carries the earlier id, which report.sh finds
        # among the inline comments already posted and does not post again.
        self.assertEqual([i["fingerprint"] for i in inline], [EARLIER_BLOCKING["id"]])
        self.assertIn("<!-- gi-pre-check-finding {} -->".format(EARLIER_BLOCKING["id"]), inline[0]["body"])
        self.assertIn("a.ts:3", comment)


if __name__ == "__main__":
    if "--update" in sys.argv:
        os.makedirs(os.path.dirname(SNAPSHOT), exist_ok=True)
        with open(SNAPSHOT, "w", encoding="utf-8", newline="\n") as fh:
            fh.write(typical_comment()[0])
        print("Updated " + SNAPSHOT)
    else:
        unittest.main()
