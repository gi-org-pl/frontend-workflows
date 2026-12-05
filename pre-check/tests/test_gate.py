"""Tests of gate.py: every branch of the decision table, the input checks and
the carry-over of a stored result to a byte-identical head."""

import datetime
import hashlib
import os
import sys
import unittest

import fakes
from fakes import FakeGitHub, GitHubError

sys.path.insert(0, fakes.ROOT)
import gate  # noqa: E402

NOW = datetime.datetime(2026, 10, 20, 12, 0, tzinfo=datetime.timezone.utc)
RUNS = "repos/gi-org-pl/app/actions/runs?*"


def env(**extra):
    data = {"EVENT": "pull_request", "ACTION": "synchronize", "DRAFT": "false", "HEAD_REPO": "gi-org-pl/app",
            "REPO": "gi-org-pl/app", "HEAD_REF": "feature/x", "PR_NUMBER": "7", "AUTHOR_TYPE": "User",
            "ACTOR": "someone", "HAS_TOKEN": "true", "MAX_RUNS": "8",
            "CALLER_REF": "gi-org-pl/app/.github/workflows/frontend-pre-check.yml@refs/pull/7/merge",
            "MODEL": "sonnet", "MAX_TURNS": "60", "MAX_DIFF_LINES": "3000", "TIMEOUT": "20",
            "EXCLUDE_PATHS": "*.test.ts", "DOC_REPOS": "gi-org-pl/product",
            "WORKFLOW_SHA": "a" * 40, "WORKFLOW_REPOSITORY": "gi-org-pl/frontend-workflows", "STANDARDS_REF": "b" * 40}
    data.update(extra)
    return data


def runs(count, pr=7):
    run = {"path": ".github/workflows/frontend-pre-check.yml", "conclusion": "success", "pull_requests": [{"number": pr}]}
    return [{"workflow_runs": [run] * count}]


def gh(permission="write", run_pages=None):
    routes = {"repos/gi-org-pl/app/collaborators/someone/permission": {"permission": permission}}
    routes[RUNS] = run_pages if run_pages is not None else runs(0)
    return FakeGitHub(routes)


def decide(environment, github=None):
    slept = []
    verdict, _ = gate.decide(github or gh(), environment, now=NOW, sleep=slept.append)
    return verdict, slept


class DecisionTableTest(unittest.TestCase):
    def test_run(self):
        self.assertEqual(decide(env())[0], "run")

    def test_merge_queue(self):
        self.assertEqual(decide(env(EVENT="merge_group"))[0], "queue")

    def test_skips(self):
        cases = [env(EVENT="push"), env(HEAD_REPO="someone/fork"), env(DRAFT="true"), env(HAS_TOKEN="false"),
                 env(AUTHOR_TYPE="Bot"), env(ACTOR="dependabot[bot]")]
        for case in cases:
            self.assertEqual(decide(case)[0], "skip", case)
        self.assertEqual(decide(env(), gh(permission="read"))[0], "skip")

    def test_permission_api_failure_is_a_skip(self):
        github = FakeGitHub({"repos/gi-org-pl/app/collaborators/someone/permission": GitHubError("down"), RUNS: runs(0)})
        self.assertEqual(decide(env(), github)[0], "skip")

    def test_run_limit_over_every_page_and_only_this_pr(self):
        self.assertEqual(decide(env(), gh(run_pages=runs(5) + runs(4)))[0], "block")
        self.assertEqual(decide(env(), gh(run_pages=runs(5) + runs(4, pr=8)))[0], "run")
        self.assertEqual(decide(env(MAX_RUNS="20"), gh(run_pages=runs(5) + runs(4)))[0], "run")

    def test_run_count_api_failure_does_not_block(self):
        github = FakeGitHub({"repos/gi-org-pl/app/collaborators/someone/permission": {"permission": "write"}, RUNS: GitHubError("down")})
        self.assertEqual(decide(env(), github)[0], "run")

    def test_edits_are_debounced(self):
        verdict, slept = decide(env(ACTION="edited"))
        self.assertEqual((verdict, slept), ("run", [30]))


class InputTest(unittest.TestCase):
    def test_valid_inputs(self):
        gate.check_inputs(env())

    def test_invalid_inputs(self):
        for extra in [{"MODEL": "sonnet --mcp-config x"}, {"MODEL": "a\nb"}, {"MAX_TURNS": "0"}, {"MAX_TURNS": "60 --x"},
                      {"MAX_DIFF_LINES": "50"}, {"TIMEOUT": "60"}, {"MAX_RUNS": "100"}, {"EXCLUDE_PATHS": "a b"},
                      {"DOC_REPOS": "other/repo"}, {"WORKFLOW_SHA": ""}, {"STANDARDS_REF": "main"}, {"WORKFLOW_REPOSITORY": "../x"}]:
            with self.assertRaises(gate.Invalid, msg=str(extra)):
                gate.check_inputs(env(**extra))


class RunPathTest(unittest.TestCase):
    def test_a_path_with_a_ref_counts_as_the_caller(self):
        run = {"path": ".github/workflows/frontend-pre-check.yml@refs/heads/feature/x", "conclusion": "success",
               "pull_requests": [{"number": 7}]}
        self.assertEqual(gate.runs_last_hour(gh(run_pages=[{"workflow_runs": [run] * 3}]), env(), NOW), 3)


class ReviewEventTest(unittest.TestCase):
    def test_a_review_event_only_derives_the_check_again(self):
        # No secret, no API call, whoever reviewed and whatever the pull request.
        verdict, _ = gate.decide(FakeGitHub({}), env(EVENT="pull_request_review", HAS_TOKEN="false",
                                                     HEAD_REPO="someone/fork", ACTOR="dependabot[bot]"))
        self.assertEqual(verdict, "review")


class FingerprintTest(unittest.TestCase):
    def test_the_gate_records_the_pull_request_it_saw(self):
        gh = FakeGitHub({"repos/gi-org-pl/app/pulls/7": {"body": "b", "draft": False, "title": "t"}})
        self.assertEqual(gate.pr_fingerprint(gh, env()), gate.contracts.fingerprint({"body": "b", "draft": False}))

    def test_no_fingerprint_outside_a_pull_request_or_without_the_api(self):
        self.assertEqual(gate.pr_fingerprint(FakeGitHub({}), env(EVENT="merge_group")), "")
        self.assertEqual(gate.pr_fingerprint(FakeGitHub({}), env()), "")


HEAD = "a" * 40
OLD_HEAD = "c" * 40
BASE = "b" * 40
REPO = "gi-org-pl/app"
# The start of the section as screenshots/section.mjs writes it.
SECTION = ("<!-- screenshots:start -->\n## Screenshots\n\nTaken on [`abc1234`](https://github.com/gi-org-pl/app/commit/"
           + "a" * 40 + ") by [the screenshots workflow](https://github.com/gi-org-pl/app/actions/runs/123) in Chromium, "
           "with reduced motion. Every run replaces this section.\n\n**Story <code>button</code>**\n\n375x800\n"
           "<!-- screenshots:end -->")
TREE = {"tree": [{"path": "src/a.ts", "mode": "100644"}, {"path": "src/b.ts", "mode": "100644"},
                 {"path": "README.md", "mode": "100644"}], "truncated": False}


def record(name="src/a.ts", patch="@@ -1 +1 @@\n-a\n+b", status="modified", sha="1" * 40):
    data = {"filename": name, "status": status, "sha": sha}
    if patch is not None:
        data["patch"] = patch
    return data


def state_line(patches, fingerprint, config, outcome="clean", head=OLD_HEAD, reviewed=None):
    return ("<!-- gi-pre-check-state event_time=2026-12-05T10:00:00Z fingerprint={} head={} base={} outcome={} "
            "merge_base={} patches={} config={} reviewed={} -->").format(
                fingerprint, head, BASE, outcome, BASE, patches, config, reviewed or head)


def comment(line, login="github-actions[bot]"):
    return {"user": {"login": login}, "body": "<!-- gi-pre-check -->\n" + line + "\n## Pre-check: ✅ clean · no findings"}


class CarryOverTest(unittest.TestCase):
    """A head whose patch set, description and review settings are those of
    the stored result gets "carry"; any difference is a normal review."""

    files = [record(), record("src/b.ts", patch="@@ -0,0 +1 @@\n+c", status="added")]
    body = "Adds b.\n\n## Verification\n- tests"

    def pr(self, body=None, head=HEAD, changed_files=2, draft=False):
        return {"head": {"sha": head}, "base": {"sha": BASE, "repo": {"full_name": REPO}},
                "body": self.body if body is None else body, "draft": draft, "changed_files": changed_files}

    def patches(self, files=None, tree=None, changed_files=None):
        files = self.files if files is None else files
        return gate.contracts.patches_fingerprint(files, len(files) if changed_files is None else changed_files,
                                                  gate.contracts.tree_modes(tree or TREE, files))

    def stored(self, **extra):
        values = {"patches": self.patches(),
                  "fingerprint": gate.contracts.fingerprint(self.pr()),
                  "config": gate.contracts.config_fingerprint(env())}
        values.update(extra)
        return state_line(**values)

    def gh(self, pr=None, files=None, comments=None, tree=None):
        routes = {"repos/gi-org-pl/app/git/trees/{}?recursive=1".format(HEAD): tree or TREE,"repos/gi-org-pl/app/collaborators/someone/permission": {"permission": "write"}, RUNS: runs(0),
                  "repos/gi-org-pl/app/pulls/7": pr or self.pr(),
                  "repos/gi-org-pl/app/pulls/7/files?per_page=100": self.files if files is None else files,
                  "repos/gi-org-pl/app/issues/7/comments?per_page=100":
                      [comment(self.stored())] if comments is None else comments}
        return FakeGitHub(routes)

    def decide(self, github, **extra):
        outputs = {}
        verdict, reason = gate.decide(github, env(HEAD_SHA=HEAD, **extra), now=NOW, sleep=lambda _: None,
                                      outputs=outputs)
        return verdict, outputs, reason

    def test_identical_patches_and_description_carry_the_result_over(self):
        verdict, outputs, reason = self.decide(self.gh())
        self.assertEqual(verdict, "carry")
        self.assertEqual(outputs, {"fingerprint": gate.contracts.fingerprint(self.pr()),
                                   "patches": self.patches(), "base": BASE,
                                   "outcome": "clean", "reviewed": OLD_HEAD})
        self.assertIn("ccccccc", reason)

    def test_every_finished_outcome_is_carried_over_as_it_was(self):
        for outcome in ("clean", "advisory", "changes", "human"):
            verdict, outputs, _ = self.decide(self.gh(comments=[comment(self.stored(outcome=outcome))]))
            self.assertEqual((verdict, outputs.get("outcome")), ("carry", outcome))

    def test_a_result_that_decided_nothing_is_not_carried_over(self):
        for outcome in ("invalid", "skipped"):
            self.assertEqual(self.decide(self.gh(comments=[comment(self.stored(outcome=outcome))]))[0], "run", outcome)

    def test_the_file_order_of_the_api_does_not_matter(self):
        self.assertEqual(self.decide(self.gh(files=list(reversed(self.files))))[0], "carry")

    def test_a_changed_patch_is_reviewed(self):
        changed = [record(patch="@@ -1 +1 @@\n-a\n+B"), self.files[1]]
        self.assertEqual(self.decide(self.gh(files=changed))[0], "run")

    def test_a_patch_only_moved_by_a_merge_of_the_base_is_reviewed(self):
        # The same change at other line numbers is not byte-identical.
        moved = [record(patch="@@ -5 +5 @@\n-a\n+b"), self.files[1]]
        self.assertEqual(self.decide(self.gh(files=moved))[0], "run")

    def test_an_added_or_renamed_file_is_reviewed(self):
        self.assertEqual(self.decide(self.gh(files=self.files + [record("src/c.ts")], pr=self.pr(changed_files=3)))[0], "run")
        renamed = [dict(self.files[0], status="renamed", previous_filename="src/old.ts"), self.files[1]]
        self.assertEqual(self.decide(self.gh(files=renamed))[0], "run")

    def test_a_changed_file_without_a_patch_is_reviewed(self):
        binary = [record("logo.png", patch=None, sha="1" * 40)]
        github = self.gh(files=[record("logo.png", patch=None, sha="2" * 40)], pr=self.pr(changed_files=1),
                         comments=[comment(self.stored(patches=self.patches(binary)))])
        self.assertEqual(self.decide(github)[0], "run")

    def test_a_mode_only_change_is_reviewed(self):
        # The same patches, but the head now makes src/a.ts executable (or a
        # symbolic link): no patch shows that, the head tree does.
        for mode in ("100755", "120000"):
            tree = {"tree": [{"path": "src/a.ts", "mode": mode}, {"path": "src/b.ts", "mode": "100644"}], "truncated": False}
            self.assertEqual(self.decide(self.gh(tree=tree))[0], "run", mode)

    def test_a_head_tree_too_large_to_list_is_reviewed(self):
        self.assertEqual(self.decide(self.gh(tree={"tree": [], "truncated": True}))[0], "run")

    def test_a_file_count_that_is_not_a_number_is_reviewed(self):
        for count in ("", "two", None, "2x"):
            pr = self.pr()
            pr["changed_files"] = count
            self.assertEqual(self.decide(self.gh(pr=pr))[0], "run", count)
        del pr["changed_files"]
        self.assertEqual(self.decide(self.gh(pr=pr))[0], "run")

    def test_a_changed_description_or_draft_state_is_reviewed(self):
        self.assertEqual(self.decide(self.gh(pr=self.pr(body=self.body + "\n- one more line")))[0], "run")
        stored = self.stored(fingerprint=gate.contracts.fingerprint(self.pr(draft=True)))
        self.assertEqual(self.decide(self.gh(comments=[comment(stored)]))[0], "run")

    def test_the_screenshots_section_is_not_part_of_the_description(self):
        # The screenshots workflow adds the section after a blank line, then
        # replaces it on every run.
        with_section = self.body + "\n\n" + SECTION + "\n"
        self.assertEqual(self.decide(self.gh(pr=self.pr(body=with_section)))[0], "carry")
        stored = self.stored(fingerprint=gate.contracts.fingerprint(self.pr(body=with_section)))
        replaced = with_section.replace("abc1234", "def5678")
        self.assertEqual(self.decide(self.gh(pr=self.pr(body=replaced), comments=[comment(stored)]))[0], "carry")
        edited_outside = replaced.replace("Adds b.", "Adds b and c.")
        self.assertEqual(self.decide(self.gh(pr=self.pr(body=edited_outside), comments=[comment(stored)]))[0], "run")

    def test_text_an_author_puts_between_the_markers_counts(self):
        # Only a section of the shape the screenshots workflow writes is left
        # out; markers around the author's own text change nothing.
        wrapped = "<!-- screenshots:start -->\n" + self.body + "\n<!-- screenshots:end -->"
        stored = self.stored(fingerprint=gate.contracts.fingerprint(self.pr(body=wrapped)))
        edited = wrapped.replace("Adds b.", "Adds b and c.")
        self.assertEqual(self.decide(self.gh(pr=self.pr(body=edited), comments=[comment(stored)]))[0], "run")

    def test_other_review_settings_are_reviewed(self):
        for extra in ({"WORKFLOW_SHA": "d" * 40}, {"MODEL": "opus"}, {"STANDARDS_REF": "e" * 40},
                      {"MAX_DIFF_LINES": "2000"}, {"EXCLUDE_PATHS": ""}, {"DOC_REPOS": ""}):
            self.assertEqual(self.decide(self.gh(), **extra)[0], "run", extra)

    def test_a_re_run_always_reviews(self):
        self.assertEqual(self.decide(self.gh(), RUN_ATTEMPT="2")[0], "run")

    def test_a_pull_request_that_moved_on_from_the_event_is_not_carried_over(self):
        self.assertEqual(self.decide(self.gh(pr=self.pr(head="d" * 40)))[0], "run")

    def test_a_pull_request_with_unlisted_files_is_reviewed(self):
        self.assertEqual(self.decide(self.gh(pr=self.pr(changed_files=3001)))[0], "run")

    def test_a_state_line_without_the_patch_set_is_not_carried_over(self):
        old = ("<!-- gi-pre-check-state event_time=2026-12-05T10:00:00Z fingerprint={} head={} base={} outcome=clean -->"
               .format(gate.contracts.fingerprint(self.pr()), OLD_HEAD, BASE))
        self.assertEqual(self.decide(self.gh(comments=[comment(old)]))[0], "run")

    def test_only_the_state_line_of_the_workflow_comment_counts(self):
        self.assertEqual(self.decide(self.gh(comments=[comment(self.stored(), login="someone")]))[0], "run")
        elsewhere = {"user": {"login": "github-actions[bot]"}, "body": "<!-- gi-pre-check -->\ntext\n" + self.stored()}
        self.assertEqual(self.decide(self.gh(comments=[elsewhere]))[0], "run")
        # Another comment of the workflow account: one that does not start
        # with the marker does not count, and of those that do, only the first
        # - the one report.sh updates - counts.
        other = {"user": {"login": "github-actions[bot]"}, "body": "Coverage\n" + self.stored()}
        self.assertEqual(self.decide(self.gh(comments=[other]))[0], "run")
        stale = comment(self.stored(outcome="invalid"))
        self.assertEqual(self.decide(self.gh(comments=[stale, comment(self.stored())]))[0], "run")
        self.assertEqual(self.decide(self.gh(comments=[comment(self.stored()), stale]))[0], "carry")

    def test_an_api_failure_means_a_review(self):
        for route in ("repos/gi-org-pl/app/pulls/7", "repos/gi-org-pl/app/pulls/7/files?per_page=100",
                      "repos/gi-org-pl/app/issues/7/comments?per_page=100",
                      "repos/gi-org-pl/app/git/trees/{}?recursive=1".format(HEAD)):
            github = self.gh()
            github.routes[route] = GitHubError("down")
            self.assertEqual(self.decide(github)[0], "run", route)

    def test_a_carried_result_keeps_the_commit_it_was_reviewed_on(self):
        github = self.gh(comments=[comment(self.stored(head="d" * 40, reviewed=OLD_HEAD))])
        self.assertEqual(self.decide(github)[1]["reviewed"], OLD_HEAD)

    def test_a_draft_is_skipped_before_anything_is_carried_over(self):
        self.assertEqual(self.decide(self.gh(), DRAFT="true")[0], "skip")


class ContractsTest(unittest.TestCase):
    def test_description_leaves_out_the_screenshots_section(self):
        def description(body):
            return gate.contracts.description(body, REPO)
        self.assertEqual(description("Text"), "Text")
        self.assertEqual(description("Text\n\n" + SECTION + "\n"), "Text")
        self.assertEqual(description(SECTION + "\n"), "")
        self.assertEqual(description("Before\n\n" + SECTION + "\n\nAfter"), "Before\n\n\n\nAfter")
        self.assertEqual(description("Text\r\n\r\n" + SECTION.replace("\n", "\r\n")), "Text")
        self.assertEqual(description(None), "")

    def test_only_the_section_of_the_screenshots_workflow_is_left_out(self):
        def kept(body, repo=REPO):
            return gate.contracts.description(body, repo) == body.rstrip()
        start, end = gate.contracts.SCREENSHOTS_START, gate.contracts.SCREENSHOTS_END
        self.assertTrue(kept("Text " + start + " more"))                               # unterminated
        self.assertTrue(kept("Text " + end + "\n" + SECTION.replace(end, "")))          # end before start
        self.assertTrue(kept(SECTION + "\n" + SECTION))                                 # two sections
        self.assertTrue(kept(SECTION.replace("## Screenshots", start + "\n## Screenshots")))   # nested start
        self.assertTrue(kept(start + "\nThe whole description, written by the author.\n" + end))
        self.assertTrue(kept(start + "\n## Screenshots\n\nTaken on whatever I like.\n" + end))
        self.assertTrue(kept(SECTION, repo="gi-org-pl/other"))                         # links of another repository
        self.assertTrue(kept(SECTION, repo=""))
        self.assertTrue(kept("Intro\n" + SECTION.replace("Taken on [`abc1234`]", "Taken on [`zzz`]")))

    def test_the_reviewer_reads_what_the_fingerprint_covers(self):
        body = "Intro\n\n" + SECTION + "\n\nOutro"
        reviewed = gate.contracts.reviewed_description(body, REPO)
        self.assertEqual(reviewed, "Intro\n\n" + gate.contracts.SCREENSHOTS_STAND_IN + "\n\nOutro")
        wrapped = "<!-- screenshots:start -->\nAll of it\n<!-- screenshots:end -->"
        self.assertEqual(gate.contracts.reviewed_description(wrapped, REPO), wrapped)

    def test_the_screenshots_section_does_not_change_the_fingerprint(self):
        def fingerprint(body):
            return gate.contracts.fingerprint({"body": body, "base": {"repo": {"full_name": REPO}}})
        self.assertEqual(fingerprint("Text"), fingerprint("Text\n\n" + SECTION + "\n"))
        self.assertNotEqual(fingerprint("Text"), fingerprint("Text 2\n\n" + SECTION + "\n"))
        # Without the repository no section is recognised.
        self.assertNotEqual(gate.contracts.fingerprint({"body": "Text"}),
                            gate.contracts.fingerprint({"body": "Text\n\n" + SECTION + "\n"}))
        # Unchanged for a description without a section: stored results stay valid.
        self.assertEqual(fingerprint("Text"),
                         hashlib.sha256(b'{"body": "Text", "draft": false}').hexdigest())

    def test_patch_set_fingerprint(self):
        patches = gate.contracts.patches_fingerprint
        files = [record(), record("src/b.ts")]
        self.assertEqual(patches(files), patches(list(reversed(files))))
        self.assertEqual(patches(files, 2), patches(files))
        self.assertIsNone(patches(files, 3))
        self.assertNotEqual(patches(files), patches([record(), record("src/b.ts", status="added")]))
        # The blob of a file with a patch does not count (a merge of the base
        # changes it); the blob of a file without one does.
        self.assertEqual(patches([record(sha="1" * 40)]), patches([record(sha="2" * 40)]))
        self.assertNotEqual(patches([record(patch=None, sha="1" * 40)]), patches([record(patch=None, sha="2" * 40)]))
        # The mode at the head counts; a count that is not a number means unknown.
        self.assertNotEqual(patches(files, 2, {"src/a.ts": "100644"}), patches(files, 2, {"src/a.ts": "100755"}))
        for count in ("", " ", "2x", "-1", "two"):
            self.assertIsNone(patches(files, count), count)
        self.assertEqual(patches(files, "2\r"), patches(files, 2))
        self.assertIsNone(gate.contracts.tree_modes({"tree": [], "truncated": True}, files))
        self.assertIsNone(gate.contracts.tree_modes(None, files))

    def test_state_lines_of_both_versions_are_read(self):
        line = state_line("e" * 64, "f" * 64, "9" * 64, outcome="human", head=HEAD, reviewed=OLD_HEAD)
        state = gate.contracts.parse_state(line)
        self.assertEqual((state["head"], state["outcome"], state["patches"], state["reviewed"]),
                         (HEAD, "human", "e" * 64, OLD_HEAD))
        old = ("<!-- gi-pre-check-state event_time=2026-12-05T10:00:00Z fingerprint=none head={} base=none "
               "outcome=clean -->").format(HEAD)
        state = gate.contracts.parse_state(old)
        self.assertEqual((state["patches"], state["config"], state["reviewed"]), ("none", "none", HEAD))
        self.assertIsNone(gate.contracts.parse_state("text " + line))
        self.assertIsNone(gate.contracts.parse_state(line.replace("outcome=human", "outcome=Human")))


if __name__ == "__main__":
    unittest.main()
