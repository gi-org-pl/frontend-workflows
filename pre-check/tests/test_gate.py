"""Tests of gate.py: every branch of the decision table, the input checks and
the carry-over of a stored result to a byte-identical head."""

import datetime
import hashlib
import os
import sys
import unittest
import unittest.mock

import fakes
from fakes import WORKFLOW, FakeGitHub, GitHubError, edits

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
            "INCREMENTAL_MAX_LINES": "1000", "INCREMENTAL_MAX_SHARE": "50",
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


DEPENDABOT = {"AUTHOR_TYPE": "Bot", "AUTHOR_LOGIN": "dependabot[bot]", "ACTOR": "dependabot[bot]",
              "HEAD_REF": "dependabot/npm_and_yarn/x-1.2.3"}


class DependabotTest(unittest.TestCase):
    def test_a_dependabot_pull_request_is_reviewed_without_a_permission_lookup(self):
        github = FakeGitHub({RUNS: runs(0)})
        self.assertEqual(decide(env(**DEPENDABOT), github)[0], "run")
        self.assertFalse([c for c in github.calls if "/collaborators/" in c])

    def test_only_dependabot_itself_is_named_for_the_reviewers_action(self):
        for extra, expected in ((DEPENDABOT, "dependabot[bot]"), (dict(DEPENDABOT, ACTOR="someone"), None), ({}, None)):
            outputs = {}
            gate.decide(gh(), env(**extra), now=NOW, sleep=lambda _: None, outputs=outputs)
            self.assertEqual(outputs.get("bot"), expected, extra)

    def test_a_person_who_pushes_to_it_needs_write_access(self):
        person = dict(DEPENDABOT, ACTOR="someone")
        self.assertEqual(decide(env(**person))[0], "run")
        self.assertEqual(decide(env(**person), gh(permission="read"))[0], "skip")

    def test_other_bots_and_lookalikes_are_skipped(self):
        cases = [
            dict(DEPENDABOT, AUTHOR_LOGIN="renovate[bot]", ACTOR="renovate[bot]"),
            dict(DEPENDABOT, ACTOR="github-actions[bot]"),       # another bot pushed to its branch
            dict(DEPENDABOT, AUTHOR_LOGIN="someone"),             # Dependabot pushed to another bot's branch
            dict(DEPENDABOT, AUTHOR_TYPE="User"),                 # only the Bot type counts as Dependabot
            dict(DEPENDABOT, AUTHOR_LOGIN="Dependabot[bot]"),     # exact login only
            dict(DEPENDABOT, AUTHOR_TYPE="User", AUTHOR_LOGIN="someone"),  # Dependabot pushed to a person's branch
            dict(DEPENDABOT, AUTHOR_LOGIN=""),
        ]
        for case in cases:
            self.assertEqual(decide(env(**case), FakeGitHub({RUNS: runs(0)}))[0], "skip", case)

    def test_the_other_rules_still_apply(self):
        github = FakeGitHub({RUNS: runs(0)})
        for extra in ({"HEAD_REPO": "someone/fork"}, {"DRAFT": "true"}, {"HAS_TOKEN": "false"}):
            self.assertEqual(decide(env(**dict(DEPENDABOT, **extra)), github)[0], "skip", extra)
        self.assertEqual(decide(env(**DEPENDABOT), FakeGitHub({RUNS: runs(9)}))[0], "block")


class InputTest(unittest.TestCase):
    def test_valid_inputs(self):
        gate.check_inputs(env())

    def test_invalid_inputs(self):
        for extra in [{"MODEL": "sonnet --mcp-config x"}, {"MODEL": "a\nb"}, {"MAX_TURNS": "0"}, {"MAX_TURNS": "60 --x"},
                      {"MAX_DIFF_LINES": "50"}, {"TIMEOUT": "60"}, {"MAX_RUNS": "100"}, {"EXCLUDE_PATHS": "a b"},
                      {"DOC_REPOS": "other/repo"}, {"WORKFLOW_SHA": ""}, {"STANDARDS_REF": "main"}, {"WORKFLOW_REPOSITORY": "../x"},
                      {"INCREMENTAL_MAX_LINES": "-1"}, {"INCREMENTAL_MAX_LINES": "30000"}, {"INCREMENTAL_MAX_SHARE": "0"},
                      {"INCREMENTAL_MAX_SHARE": "101"}, {"INCREMENTAL_MAX_SHARE": ""}]:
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


def anchor_fields(findings, anchor, config, fingerprint):
    """The anchor part of a state line: findings=none, or the last complete
    review (contracts.STATE_RE)."""
    if findings == "none":
        return " findings=none"
    return " findings={} anchor={} anchor_merge_base={} anchor_config={} anchor_fingerprint={}".format(
        findings, anchor, BASE, config, fingerprint)


def state_line(patches, fingerprint, config, outcome="clean", head=OLD_HEAD, reviewed=None, findings=None,
               anchor=None, anchor_config=None):
    return ("<!-- gi-pre-check-state event_time=2026-12-05T10:00:00Z fingerprint={} head={} base={} outcome={} "
            "merge_base={} patches={} config={} reviewed={}{} -->").format(
                fingerprint, head, BASE, outcome, BASE, patches, config, reviewed or head,
                anchor_fields(findings, anchor or head, anchor_config or config, fingerprint) if findings else "")


def comment(line, login="github-actions[bot]"):
    return {"user": {"login": login}, "node_id": "IC_1",
            "body": "<!-- gi-pre-check -->\n" + line + "\n## Pre-check: ✅ clean · no findings"}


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
        # with the marker does not count, and of those that do, only the newest
        # - the one report.sh updates; it retires the others - counts.
        other = {"user": {"login": "github-actions[bot]"}, "body": "Coverage\n" + self.stored()}
        self.assertEqual(self.decide(self.gh(comments=[other]))[0], "run")
        stale = comment(self.stored(outcome="invalid"))
        self.assertEqual(self.decide(self.gh(comments=[stale, comment(self.stored())]))[0], "carry")
        self.assertEqual(self.decide(self.gh(comments=[comment(self.stored()), stale]))[0], "run")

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

    def test_the_findings_fingerprint_is_read_when_there_is_one(self):
        line = state_line("e" * 64, "f" * 64, "9" * 64, findings="8" * 64)
        state = gate.contracts.parse_state(line)
        self.assertEqual([state[k] for k in gate.contracts.ANCHOR_FIELDS], ["8" * 64, OLD_HEAD, BASE, "9" * 64, "f" * 64])
        for line in (state_line("e" * 64, "f" * 64, "9" * 64), state_line("e" * 64, "f" * 64, "9" * 64, findings="none")):
            self.assertEqual({gate.contracts.parse_state(line)[k] for k in gate.contracts.ANCHOR_FIELDS}, {"none"})
        self.assertIsNone(gate.contracts.parse_state(state_line("e" * 64, "f" * 64, "9" * 64, findings="x")))
        # A record without its anchor is not a state line.
        self.assertIsNone(gate.contracts.parse_state(state_line("e" * 64, "f" * 64, "9" * 64).replace(
            " -->", " findings=" + "8" * 64 + " -->")))


EARLIER = [{"id": "0123456789abcdef", "severity": "blocking", "path": "src/a.ts", "line": 2, "side": "RIGHT",
            "title": "Off-by-one in the loop"},
           {"id": "fedcba9876543210", "severity": "non-blocking", "path": "pr.md", "line": 0, "side": "RIGHT",
            "title": "Design comparison incomplete"}]


def record_line(payload):
    return gate.contracts.RECORD_PREFIX + payload + " -->"


class RecordTest(unittest.TestCase):
    """The record of the findings of a complete review, the third line of
    the Pre-check comment, read back only with the fingerprint the state line
    gives it."""

    def test_a_record_reads_back_with_its_fingerprint(self):
        payload = gate.contracts.encode_record(EARLIER)
        fingerprint = gate.contracts.record_fingerprint(payload)
        self.assertEqual(gate.contracts.decode_record(record_line(payload), fingerprint), EARLIER)
        self.assertEqual(gate.contracts.decode_record(record_line(gate.contracts.encode_record([])),
                                                      gate.contracts.record_fingerprint(gate.contracts.encode_record([]))), [])

    def test_nothing_in_a_record_can_end_the_comment(self):
        items = [dict(EARLIER[0], title="--> <b>x</b> -->", path="a-->b.ts")]
        payload = gate.contracts.encode_record(items)
        self.assertRegex(payload, r"^[A-Za-z0-9+/]+=*$")
        self.assertEqual(gate.contracts.decode_record(record_line(payload), gate.contracts.record_fingerprint(payload)), items)

    def test_a_record_that_does_not_match_is_not_read(self):
        payload = gate.contracts.encode_record(EARLIER)
        fingerprint = gate.contracts.record_fingerprint(payload)
        other = gate.contracts.encode_record(EARLIER[:1])
        self.assertIsNone(gate.contracts.decode_record(record_line(other), fingerprint))
        self.assertIsNone(gate.contracts.decode_record(record_line(payload), "none"))
        self.assertIsNone(gate.contracts.decode_record("text " + record_line(payload), fingerprint))
        self.assertIsNone(gate.contracts.decode_record("", fingerprint))

    def test_a_record_that_is_not_one_is_not_read(self):
        def stored(data):
            payload = __import__("base64").b64encode(__import__("zlib").compress(data)).decode()
            return gate.contracts.decode_record(record_line(payload), gate.contracts.record_fingerprint(payload))
        self.assertIsNone(stored(b"not json"))
        self.assertIsNone(stored(b'[{"id": "short"}]'))
        self.assertIsNone(stored(b'[{"id": "0123456789abcdeZ", "severity": "blocking", "path": "a", "line": 1, '
                                 b'"side": "RIGHT", "title": "t"}]'))
        self.assertIsNone(stored(b"[" + b" " * 300000 + b"]"))   # inflates beyond the limit
        self.assertIsNone(gate.contracts.encode_record([dict(EARLIER[0], id="x")]))

    def test_a_deeply_nested_record_is_not_read(self):
        import base64
        import zlib
        for data in (b"[" * 60000 + b"]" * 60000, b"[" * 900 + b"{}" + b"]" * 900):
            payload = base64.b64encode(zlib.compress(data, 9)).decode()
            self.assertLessEqual(len(payload), gate.contracts.MAX_RECORD)
            self.assertIsNone(gate.contracts.decode_record(record_line(payload), gate.contracts.record_fingerprint(payload)))

    def test_a_record_too_long_to_store_is_not_written(self):
        import random
        rng = random.Random(1)
        items = [dict(EARLIER[0], id="{:016x}".format(i), path="".join(rng.choice("abcdefghijklmnop/") for _ in range(390)),
                      title="".join(rng.choice("abcdefghijklmnopqrstuvwxyz ") for _ in range(90))) for i in range(30)]
        self.assertIsNone(gate.contracts.encode_record(items))

    def test_only_a_complete_review_leaves_a_record(self):
        import json
        import tempfile
        findings = [dict(EARLIER[0], body="b", inline=False)]
        with tempfile.TemporaryDirectory() as tmp:
            path = os.path.join(tmp, "evaluation.json")
            for complete, expected in ((True, True), (False, False)):
                with open(path, "w", encoding="utf-8") as fh:
                    json.dump({"complete": complete, "findings": findings}, fh)
                with unittest.mock.patch("sys.stdout", new_callable=__import__("io").StringIO) as out:
                    gate.contracts.main(["contracts.py", "record", path])
                printed = out.getvalue().split()
                self.assertEqual(bool(printed), expected)
                if printed:
                    self.assertEqual(printed[0], gate.contracts.record_fingerprint(printed[1]))
                    self.assertEqual(gate.contracts.main(["contracts.py", "earlier", record_line(printed[1]), printed[0],
                                                          os.path.join(tmp, "earlier.json")]), 0)
                    self.assertEqual(gate.contracts.main(["contracts.py", "earlier", record_line(printed[1]), "0" * 64,
                                                          os.path.join(tmp, "earlier.json")]), 1)


class IncrementalTest(unittest.TestCase):
    """A push on top of a commit whose complete review is stored gets an
    incremental review of the changes since that commit; anything else - a
    re-run, other settings, an incomplete or older result, a rebase, an API
    failure - a full one, with the reason."""

    def stored(self, **extra):
        values = {"patches": "e" * 64, "fingerprint": "f" * 64, "config": gate.contracts.config_fingerprint(env()),
                  "findings": "8" * 64}
        values.update(extra)
        return state_line(**values)

    def gh(self, comments=None, status="ahead"):
        routes = {"repos/gi-org-pl/app/collaborators/someone/permission": {"permission": "write"}, RUNS: runs(0),
                  "repos/gi-org-pl/app/issues/7/comments?per_page=100":
                      [comment(self.stored())] if comments is None else comments,
                  "repos/gi-org-pl/app/compare/{}...{}?per_page=1".format(OLD_HEAD, HEAD):
                      status if isinstance(status, Exception) else {"status": status}}
        # carry_over cannot read the pull request: never a carry-over here.
        return FakeGitHub(routes)

    def decide(self, github, **extra):
        outputs = {}
        verdict, reason = gate.decide(github, env(HEAD_SHA=HEAD, **extra), now=NOW, sleep=lambda _: None, outputs=outputs)
        return verdict, outputs, reason

    def test_a_push_on_top_of_a_complete_review_reviews_the_changes_since(self):
        verdict, outputs, reason = self.decide(self.gh())
        self.assertEqual((verdict, outputs), ("run", {"since": OLD_HEAD}))
        self.assertIn("the changes since commit ccccccc", reason)

    def test_the_same_head_builds_on_its_own_review(self):
        # A description edit: nothing changed since the commit, the
        # description is judged again.
        self.assertEqual(self.decide(self.gh(status="identical"))[1], {"since": OLD_HEAD})

    def test_a_rebase_or_a_force_push_reviews_everything(self):
        for status in ("diverged", "behind"):
            verdict, outputs, reason = self.decide(self.gh(status=status))
            self.assertEqual((verdict, outputs), ("run", {"full": "rebased"}), status)
            self.assertIn("rebase", reason)

    def test_fallbacks(self):
        cases = [
            ({"RUN_ATTEMPT": "2"}, None, "rerun"),
            ({"INCREMENTAL_MAX_LINES": "0"}, None, "off"),
            ({"MODEL": "opus"}, None, "settings"),
            ({"WORKFLOW_SHA": "d" * 40}, None, "settings"),
            ({}, [comment(self.stored(findings="none"))], "incomplete"),
            # A state line of the carry-over version: no record of findings.
            ({}, [comment(state_line("e" * 64, "f" * 64, gate.contracts.config_fingerprint(env())))], "incomplete"),
            ({}, [comment("<!-- gi-pre-check-state event_time=2026-12-05T10:00:00Z fingerprint={} head={} base={} "
                          "outcome=clean -->".format("f" * 64, OLD_HEAD, BASE))], "older"),
            ({}, [comment(self.stored(outcome="invalid", findings="none"))], "first"),
            ({}, [comment(self.stored(outcome="skipped", findings="none"))], "first"),
            # A run without a result after a complete review with other settings.
            ({}, [comment(self.stored(outcome="invalid", head=HEAD, anchor=OLD_HEAD, anchor_config="7" * 64))], "settings"),
            ({}, [], "first"),
            ({}, [comment(self.stored(), login="someone")], "first"),
        ]
        for extra, comments, code in cases:
            verdict, outputs, reason = self.decide(self.gh(comments=comments), **extra)
            self.assertEqual((verdict, outputs), ("run", {"full": code}), (extra, code))
            self.assertIn(gate.contracts.FULL_REASONS[code], reason)

    def test_every_finished_outcome_can_be_built_on(self):
        for outcome in ("clean", "advisory", "changes", "human"):
            self.assertEqual(self.decide(self.gh(comments=[comment(self.stored(outcome=outcome))]))[1],
                             {"since": OLD_HEAD}, outcome)

    def test_runs_without_a_result_keep_the_last_complete_review(self):
        # A run that did not finish or was not pre-checked (here on HEAD
        # itself, then on an intermediate commit) keeps the anchor before it:
        # the next push builds on the review of OLD_HEAD, and the increment
        # spans everything since.
        for head in (HEAD, "d" * 40):
            for outcome in ("invalid", "skipped"):
                stored = self.stored(outcome=outcome, head=head, anchor=OLD_HEAD)
                self.assertEqual(self.decide(self.gh(comments=[comment(stored)]))[1], {"since": OLD_HEAD}, (head, outcome))
        # Its outcome is never carried over.
        carry = CarryOverTest()
        stored = state_line(carry.patches(), gate.contracts.fingerprint(carry.pr()), gate.contracts.config_fingerprint(env()),
                            outcome="invalid", findings="8" * 64, anchor=OLD_HEAD)
        github = carry.gh(comments=[comment(stored)])
        github.routes["repos/gi-org-pl/app/compare/{}...{}?per_page=1".format(OLD_HEAD, HEAD)] = {"status": "ahead"}
        self.assertEqual(self.decide(github)[:2], ("run", {"since": OLD_HEAD}))

    def test_an_api_failure_reviews_everything(self):
        self.assertEqual(self.decide(self.gh(status=GitHubError("down")))[1], {"full": "unknown"})
        github = self.gh()
        github.routes["repos/gi-org-pl/app/issues/7/comments?per_page=100"] = GitHubError("down")
        self.assertEqual(self.decide(github)[1], {"full": "unknown"})

    def test_a_comment_someone_else_edited_is_not_built_on(self):
        # A writer could forge an anchor or an empty record there.
        writer = {"__typename": "User", "login": "writer"}
        for history in (edits(writer), edits(WORKFLOW, writer), edits(None), edits(WORKFLOW, deleted=True)):
            github = self.gh()
            github.routes["graphql edits"] = history
            verdict, outputs, reason = self.decide(github)
            self.assertEqual((verdict, outputs), ("run", {"full": "edited"}), history)
            self.assertIn("edited by someone other than the workflow", reason)
        github = self.gh()
        github.routes["graphql edits"] = GitHubError("down")
        self.assertEqual(self.decide(github)[1], {"full": "unknown"})

    def test_an_edited_comment_is_never_carried_over(self):
        carry = CarryOverTest()
        github = carry.gh()
        github.routes["graphql edits"] = edits({"__typename": "User", "login": "writer"})
        self.assertEqual(self.decide(github)[:2], ("run", {"full": "edited"}))

    def test_a_carry_over_comes_first(self):
        # A byte-identical head is carried over without any review.
        carry = CarryOverTest()
        github = carry.gh(comments=[comment(carry.stored().replace(" -->", anchor_fields(
            "8" * 64, OLD_HEAD, gate.contracts.config_fingerprint(env()), "f" * 64) + " -->"))])
        github.routes["repos/gi-org-pl/app/compare/{}...{}?per_page=1".format(OLD_HEAD, HEAD)] = {"status": "ahead"}
        self.assertEqual(self.decide(github)[0], "carry")

    def test_the_gate_writes_its_answer_for_the_analyse_job(self):
        import tempfile
        with tempfile.TemporaryDirectory() as tmp:
            output = os.path.join(tmp, "output")
            fake = self.gh()
            fake.GitHubError = GitHubError
            with unittest.mock.patch.object(gate, "github", fake), \
                    unittest.mock.patch.dict(os.environ, dict(env(HEAD_SHA=HEAD, GITHUB_OUTPUT=output)), clear=True), \
                    unittest.mock.patch("sys.stdout"):
                gate.main()
            with open(output, encoding="utf-8") as fh:
                text = fh.read()
        self.assertIn("verdict=run\n", text)
        self.assertIn("since={}\nfull_reason=\nbot=\n".format(OLD_HEAD), text)

    def test_only_a_run_dependabot_triggered_names_it_for_the_analyse_job(self):
        import tempfile
        for extra, expected in ((DEPENDABOT, "bot=dependabot[bot]\n"), (dict(DEPENDABOT, ACTOR="someone"), "bot=\n"),
                                (dict(DEPENDABOT, DRAFT="true"), "bot=\n")):
            with tempfile.TemporaryDirectory() as tmp:
                output = os.path.join(tmp, "output")
                fake = self.gh()
                fake.GitHubError = GitHubError
                with unittest.mock.patch.object(gate, "github", fake), \
                        unittest.mock.patch.dict(os.environ, dict(env(HEAD_SHA=HEAD, GITHUB_OUTPUT=output, **extra)),
                                                 clear=True), \
                        unittest.mock.patch("sys.stdout"):
                    gate.main()
                with open(output, encoding="utf-8") as fh:
                    self.assertTrue(fh.read().endswith(expected), extra)


if __name__ == "__main__":
    unittest.main()
