"""Tests of review/evaluate.py: the authoritative outcome, and the single set
of outcome states in contracts.py."""

import json
import os
import tempfile
import unittest

import fakes
import contracts
import evaluate

RESULT_SCHEMA = contracts.load(os.path.join(fakes.ROOT, "review", "schema.json"))
SCOPE_SCHEMA = contracts.load(os.path.join(fakes.ROOT, "context", "scope.schema.json"))
CATEGORIES = ["data_structures", "state", "api_contracts", "ux_behaviours", "new_dependencies", "architecture"]


def result(findings=(), **extra):
    data = {"result": "passed", "summary": "s", "decisions": {k: [] for k in CATEGORIES}, "findings": list(findings),
            "earlier_findings": [], "checked": [], "not_checked": [], "qa": []}
    data.update(extra)
    return data


def finding(severity="non-blocking", title="t", body="b", **extra):
    data = {"severity": severity, "subject": "code", "path": "src/a.ts", "title": title, "body": body, "inline": False}
    data.update(extra)
    return data


def full_review(reason="first"):
    return {"mode": "full", "since": "", "reason": reason, "record": "", "description_changed": True, "lines": 0,
            "files": [], "whole": [], "earlier": 0, "changed": []}


def scope(**extra):
    data = {"head": "a" * 40, "base": "b" * 40, "merge_base": "b" * 40, "patches": "e" * 64, "fingerprint": "f" * 64, "standards": "c" * 40, "max_diff_lines": 3000, "diff_lines": 10,
            "file_count": 1, "unlisted": 0, "truncated": False, "reviewed": ["src/a.ts"], "not_reviewed": [],
            "excluded": [], "excluded_lines": 0, "safe_assets": [], "unreviewable": [], "human_paths": [],
            "workflow_changes": [], "renamed": [], "hunks": {"src/a.ts": [{"LEFT": [1, 5], "RIGHT": [1, 9]}]},
            "issues": [], "figma": [], "docs": [], "repo_docs": [], "cut_sources": [], "unread_context": [], "notes": [],
            "review": full_review()}
    data.update(extra)
    return data


def outcome(res, sc=None, coverage="full", earlier=None):
    return evaluate.evaluate(res, sc or scope(), coverage, RESULT_SCHEMA, SCOPE_SCHEMA, earlier)


class OutcomeStatesTest(unittest.TestCase):
    def test_single_set_of_states(self):
        self.assertEqual(set(contracts.OUTCOMES),
                         {"clean", "advisory", "queued", "changes", "human", "invalid", "skipped", "unqueued"})
        passing = {name for name, (passes, _) in contracts.OUTCOMES.items() if passes}
        # "human" passes: the required approval by a person is the gate. A
        # skip, a failure and blocking findings never pass.
        self.assertEqual(passing, {"clean", "advisory", "queued", "human"})

    def test_exit_codes(self):
        for name, (passes, _) in contracts.OUTCOMES.items():
            self.assertEqual(contracts.main(["contracts.py", "passes", name]), 0 if passes else 1, name)
        self.assertEqual(contracts.main(["contracts.py", "passes", "unknown"]), 1)


class FingerprintTest(unittest.TestCase):
    def test_description_and_draft_count_title_does_not(self):
        base = contracts.fingerprint({"body": "a", "draft": False, "title": "x"})
        self.assertEqual(base, contracts.fingerprint({"body": "a", "draft": False, "title": "y"}))
        self.assertNotEqual(base, contracts.fingerprint({"body": "b", "draft": False}))
        self.assertNotEqual(base, contracts.fingerprint({"body": "a", "draft": True}))
        self.assertEqual(contracts.fingerprint({"body": None}), contracts.fingerprint({"body": ""}))
        self.assertRegex(base, "^[0-9a-f]{64}$")


class VerdictTest(unittest.TestCase):
    def test_clean_and_advisory(self):
        self.assertEqual(outcome(result())["outcome"], "clean")
        evaluation = outcome(result([finding()]))
        self.assertEqual((evaluation["outcome"], evaluation["advisory"]), ("advisory", 1))

    def test_blocker_after_thirty_advisory_findings(self):
        findings = [finding(title=str(i)) for i in range(30)] + [finding("blocking", title="the blocker")]
        evaluation = outcome(result(findings))
        self.assertEqual((evaluation["outcome"], evaluation["blocking"], evaluation["total"]), ("changes", 1, 31))

    def test_more_findings_than_allowed_needs_a_person(self):
        self.assertEqual(outcome(result([finding(title=str(i)) for i in range(31)]))["outcome"], "human")

    def test_a_result_withheld_upstream_needs_a_person(self):
        evaluation = outcome({"withheld": True})
        self.assertEqual((evaluation["outcome"], evaluation["withheld"]), ("human", True))
        self.assertEqual(evaluate.evaluate({"withheld": True}, {"head": "a"}, "full", RESULT_SCHEMA, SCOPE_SCHEMA)["outcome"], "invalid")

    def test_reviewer_result_field_is_ignored(self):
        self.assertEqual(outcome(result([finding("blocking")], result="passed"))["outcome"], "changes")
        self.assertEqual(outcome(result([], result="changes"))["outcome"], "clean")

    def test_coverage_rules(self):
        cases = [
            {"reviewed": [], "file_count": 3, "hunks": {}},
            {"truncated": True, "not_reviewed": ["src/b.ts"]},
            {"unreviewable": [{"path": "bin/x", "reason": "binary"}]},
            {"workflow_changes": [".github/workflows/x.yml"], "human_paths": [{"path": ".github/workflows/x.yml", "reason": "CI workflow"}]},
            {"human_paths": [{"path": "package.json", "reason": "dependency manifest"}]},
            {"cut_sources": ["issue x"]},
        ]
        for extra in cases:
            self.assertEqual(outcome(result(), scope(**extra))["outcome"], "human", extra)

    def test_unread_linked_context_passes_but_is_not_clean(self):
        sc = scope(unread_context=["linked issues beyond the first 10, not read: gi-org-pl/app#11"])
        evaluation = outcome(result(), sc)
        self.assertEqual((evaluation["outcome"], evaluation["reasons"]), ("advisory", []))
        self.assertEqual(evaluation["notes"], ["some linked context was not read in full"])
        self.assertTrue(contracts.OUTCOMES[evaluation["outcome"]][0])
        missing_doc = scope(unread_context=["the linked document gi-org-pl/product/a.md (it could not be read)"])
        self.assertEqual(outcome(result([finding()]), missing_doc)["outcome"], "advisory")
        self.assertEqual(outcome(result([finding("blocking")]), missing_doc)["outcome"], "changes")

    def test_unread_context_does_not_relax_a_cut_of_the_change(self):
        sc = scope(unread_context=["linked issues beyond the first 10, not read: x"], truncated=True, not_reviewed=["src/b.ts"])
        self.assertEqual(outcome(result(), sc)["outcome"], "human")
        self.assertEqual(outcome(result(), scope(cut_sources=["pull request description"]))["outcome"], "human")

    def test_every_scope_rule_is_human_or_advisory(self):
        self.assertTrue(all(level in ("human", "advisory") for level, _, _ in contracts.SCOPE_RULES))

    def test_excluded_only_pull_request_needs_a_person(self):
        sc = scope(reviewed=[], file_count=2, excluded=["src/a.test.ts", "src/b.test.ts"], excluded_lines=40, hunks={})
        self.assertEqual(outcome(result(), sc)["outcome"], "human")

    def test_incomplete_reading_needs_a_person(self):
        self.assertEqual(outcome(result(), coverage="partial")["outcome"], "human")
        self.assertEqual(outcome(result(), coverage="none")["outcome"], "human")
        self.assertEqual(outcome(result(), scope(reviewed=[], file_count=0, hunks={}), coverage="none")["outcome"], "clean")

    def test_blocking_wins_over_human(self):
        evaluation = outcome(result([finding("blocking")]), scope(truncated=True))
        self.assertEqual(evaluation["outcome"], "changes")
        self.assertTrue(evaluation["reasons"])

    def test_invalid_results_and_scopes(self):
        for bad in [None, "nope", {"result": "passed\n::stop-commands::x"}, result(findings=[{"severity": "x"}]),
                    result(findings=[finding(line=True)]), result(findings=[finding(line=0)]),
                    result(extra_field=1)]:
            self.assertEqual(outcome(bad)["outcome"], "invalid", bad)
        broken = scope()
        del broken["hunks"]
        self.assertEqual(outcome(result(), broken)["outcome"], "invalid")

    def test_credential_like_text_is_withheld(self):
        for leak in ["password = hunter2hunter2x", "postgres://user:pa55word@db.example/x", "Authorization: Bearer abcdefghijkl123"]:
            evaluation = outcome(result([finding(body=leak)]))
            self.assertEqual((evaluation["outcome"], evaluation["withheld"]), ("human", True), leak)
        self.assertEqual(outcome(result([finding(body="`const token = getToken()` and process.env.SECRET")]))["outcome"], "advisory")

    def test_check_output_can_only_fail(self):
        with tempfile.TemporaryDirectory() as tmp:
            ev, comment, inline = (os.path.join(tmp, n) for n in ("e.json", "c.md", "i.json"))
            with open(ev, "w", encoding="utf-8") as fh:
                json.dump({"outcome": "clean", "reasons": [], "blocking": 0, "advisory": 0, "total": 0, "withheld": False}, fh)
            with open(comment, "w", encoding="utf-8") as fh:
                fh.write("client_secret: abcdef1234567890")
            with open(inline, "w", encoding="utf-8") as fh:
                fh.write("[]")
            evaluate.main(["evaluate.py", "check-output", ev, comment, inline])
            self.assertEqual(contracts.load(ev)["outcome"], "human")


SINCE = "c" * 40
EARLIER_BLOCKING = {"id": "0123456789abcdef", "severity": "blocking", "path": "src/a.ts", "line": 2, "side": "RIGHT",
                    "title": "Off-by-one in the loop", "subject": "code"}
EARLIER_MINOR = {"id": "fedcba9876543210", "severity": "non-blocking", "path": "pr.md", "line": 0, "side": "RIGHT",
                 "title": "Design comparison incomplete", "subject": "description"}


def incremental_scope(**extra):
    review = {"mode": "incremental", "since": SINCE, "reason": "", "record": "8" * 64, "description_changed": True,
              "lines": 4, "files": ["src/a.ts"], "whole": [], "earlier": 2, "changed": ["src/a.ts"]}
    return scope(review=review, **extra)


def status(identifier, state):
    return {"id": identifier, "status": state}


class IncrementalOutcomeTest(unittest.TestCase):
    """An incremental review combined with the findings of the review it
    builds on: what is not reported fixed stays, an earlier blocking finding
    keeps blocking, and the new findings count as in a full review."""

    def evaluate(self, res, earlier=(EARLIER_BLOCKING, EARLIER_MINOR), coverage="full", sc=None):
        return outcome(res, sc or incremental_scope(), coverage, [dict(e) for e in earlier])

    def ids(self, evaluation):
        return sorted(f["id"] for f in evaluation["findings"])

    def test_earlier_findings_not_reported_fixed_are_carried_forward(self):
        # The reviewer says nothing about them: they still count.
        evaluation = self.evaluate(result())
        self.assertEqual((evaluation["outcome"], evaluation["blocking"], evaluation["advisory"]), ("changes", 1, 1))
        carried = [f for f in evaluation["findings"] if f.get("carried")]
        self.assertEqual(sorted(f["id"] for f in carried), sorted([EARLIER_BLOCKING["id"], EARLIER_MINOR["id"]]))
        self.assertIn("`ccccccc`", carried[0]["body"])
        self.assertEqual([f.get("line") for f in carried], [2, None])
        self.assertEqual(evaluation["fixed"], [])
        # Reported open: the same.
        open_ = self.evaluate(result(earlier_findings=[status(EARLIER_BLOCKING["id"], "open")]))
        self.assertEqual(open_["outcome"], "changes")

    def test_fixed_earlier_findings_are_dropped_and_listed(self):
        res = result(earlier_findings=[status(EARLIER_BLOCKING["id"], "fixed"), status(EARLIER_MINOR["id"], "fixed")])
        evaluation = self.evaluate(res)
        self.assertEqual((evaluation["outcome"], evaluation["findings"]), ("clean", []))
        self.assertEqual([e["id"] for e in evaluation["fixed"]], [EARLIER_BLOCKING["id"], EARLIER_MINOR["id"]])
        evaluation = self.evaluate(result(earlier_findings=[status(EARLIER_BLOCKING["id"], "fixed")]))
        self.assertEqual((evaluation["outcome"], self.ids(evaluation)), ("advisory", [EARLIER_MINOR["id"]]))

    def test_a_finding_given_again_keeps_its_id_and_an_earlier_blocker_keeps_blocking(self):
        again = finding("non-blocking", title="Off-by-one, moved", line=7, earlier_id=EARLIER_BLOCKING["id"])
        evaluation = self.evaluate(result([again], earlier_findings=[status(EARLIER_MINOR["id"], "fixed")]))
        self.assertEqual(evaluation["outcome"], "changes")
        [kept] = evaluation["findings"]
        self.assertEqual((kept["id"], kept["severity"], kept["line"], kept["title"]),
                         (EARLIER_BLOCKING["id"], "blocking", 7, "Off-by-one, moved"))
        self.assertNotIn("earlier_id", kept)
        self.assertFalse(kept.get("carried"))
        # Given again and also called fixed: it is still open.
        evaluation = self.evaluate(result([again], earlier_findings=[status(EARLIER_BLOCKING["id"], "fixed")]),
                                   earlier=[EARLIER_BLOCKING])
        self.assertEqual((evaluation["outcome"], evaluation["fixed"]), ("changes", []))

    def test_an_earlier_minor_finding_may_become_blocking(self):
        again = finding("blocking", earlier_id=EARLIER_MINOR["id"])
        self.assertEqual(self.evaluate(result([again]), earlier=[EARLIER_MINOR])["outcome"], "changes")

    def test_new_findings_count_as_in_a_full_review(self):
        res = result([finding("blocking", title="New bug")], earlier_findings=[status(EARLIER_BLOCKING["id"], "fixed"),
                                                                               status(EARLIER_MINOR["id"], "fixed")])
        evaluation = self.evaluate(res)
        self.assertEqual((evaluation["outcome"], evaluation["blocking"]), ("changes", 1))
        self.assertEqual(evaluation["findings"][0]["id"], evaluate.fingerprint(finding("blocking", title="New bug")))

    def test_ids_that_are_not_earlier_findings_count_for_nothing(self):
        # An unknown id neither fixes nor replaces anything.
        res = result([finding(earlier_id="9999999999999999")],
                     earlier_findings=[status("9999999999999999", "fixed"), status("not-an-id", "fixed")])
        evaluation = self.evaluate(res, earlier=[EARLIER_BLOCKING])
        self.assertEqual(evaluation["outcome"], "changes")
        self.assertEqual(len(evaluation["findings"]), 2)
        self.assertNotEqual(evaluation["findings"][0]["id"], "9999999999999999")

    def test_without_the_earlier_findings_nothing_is_decided(self):
        self.assertEqual(outcome(result(), incremental_scope())["outcome"], "invalid")
        self.assertEqual(self.evaluate(result(), earlier=[{"id": "x"}])["outcome"], "invalid")

    def test_the_scope_rules_still_apply_to_the_whole_pull_request(self):
        res = result(earlier_findings=[status(EARLIER_BLOCKING["id"], "fixed"), status(EARLIER_MINOR["id"], "fixed")])
        sc = incremental_scope(workflow_changes=[".github/workflows/ci.yml"])
        self.assertEqual(self.evaluate(res, sc=sc)["outcome"], "human")
        self.assertEqual(self.evaluate(res, coverage="partial")["outcome"], "human")

    def test_fixed_counts_only_when_what_it_is_about_changed(self):
        # Regression of the security review: "fixed" rested on the reviewer's
        # word alone (and now resolves the thread).
        both_fixed = result(earlier_findings=[status(EARLIER_BLOCKING["id"], "fixed"), status(EARLIER_MINOR["id"], "fixed")])
        cases = [
            # (files changed since, description changed) -> ids still open
            ((["src/a.ts"], True), []),
            (([], True), [EARLIER_BLOCKING["id"]]),            # a description-only edit never drops a code finding
            ((["src/a.ts"], False), [EARLIER_MINOR["id"]]),    # the description did not change
            ((["src/other.ts"], False), sorted([EARLIER_BLOCKING["id"], EARLIER_MINOR["id"]])),
        ]
        for (changed, description_changed), still_open in cases:
            sc = incremental_scope()
            sc["review"].update(changed=changed, description_changed=description_changed)
            evaluation = self.evaluate(both_fixed, sc=sc)
            self.assertEqual(self.ids(evaluation), still_open, (changed, description_changed))
            self.assertEqual(sorted(e["id"] for e in evaluation["fixed"]),
                             sorted({EARLIER_BLOCKING["id"], EARLIER_MINOR["id"]} - set(still_open)))
            for f in evaluation["findings"]:
                self.assertIn("nothing it is about changed", f["body"])
        sc = incremental_scope()
        sc["review"].update(changed=[], description_changed=True)
        self.assertEqual(self.evaluate(both_fixed, sc=sc)["outcome"], "changes")

    def test_a_new_finding_at_the_place_and_title_of_an_earlier_one_is_that_finding(self):
        same = finding("non-blocking", title="Off-by-one in the loop", line=2)
        earlier = dict(EARLIER_BLOCKING, id=evaluate.fingerprint(same))
        evaluation = self.evaluate(result([same]), earlier=[earlier])
        self.assertEqual([(f["id"], f["severity"], bool(f.get("carried"))) for f in evaluation["findings"]],
                         [(earlier["id"], "blocking", False)])
        self.assertEqual(evaluation["outcome"], "changes")

    def test_a_full_review_ignores_earlier_ids(self):
        evaluation = outcome(result([finding(earlier_id=EARLIER_BLOCKING["id"])]))
        self.assertNotIn("earlier_id", evaluation["findings"][0])
        self.assertEqual(evaluation["findings"][0]["id"], evaluate.fingerprint(finding()))


CI_FINDING = {"id": "00112233445566ff", "severity": "blocking", "path": ".github/workflows/frontend-pre-check.yml",
              "line": 0, "side": "RIGHT", "title": "CI workflow change not requested by a linked issue",
              "subject": "description"}


class SubjectTest(unittest.TestCase):
    """What a finding is about - its code, or the pull request's description -
    decides what an incremental review may count as fixed. It is set when the
    finding is first raised and never changed by a later review."""

    def evaluate(self, res, earlier, changed=(), description_changed=True):
        sc = incremental_scope()
        sc["review"].update(changed=list(changed), description_changed=description_changed, lines=0, files=[])
        return outcome(res, sc, "full", [dict(e) for e in earlier])

    def test_the_subject_as_first_raised(self):
        workflow = ".github/workflows/ci.yml"
        cases = [
            # (finding, subject kept)
            (finding("blocking", subject="description", path=workflow), "description"),
            # Paths a linked issue has to ask for (context/diff.py HUMAN_REVIEW).
            (finding(subject="description", path="package.json"), "description"),
            (finding(subject="description", path="apps/web/vite.config.ts"), "description"),
            (finding(subject="code", path="pr.md"), "description"),           # it points at the description
            (finding(subject="code", path=".pre-check-context/pr.md"), "description"),
            (finding(subject="code", path=workflow), "code"),
            # Any other file: about that code, whatever the reviewer says -
            # "missing tests" for a source file is fixed by adding them.
            (finding("blocking", subject="description", path="src/a.ts", title="Missing tests"), "code"),
            (finding(subject="description", path="src/routes/home.tsx"), "code"),
            (finding(subject="description", path="README.md"), "code"),
            # Attached to a line of the diff: about that code, whatever it says.
            (finding(subject="description", path=workflow, line=3), "code"),
            (finding(subject="description", path=workflow, line=3, inline=True), "code"),
            (finding(subject="description", path=workflow, inline=True), "code"),
        ]
        for f, subject in cases:
            [evaluated] = outcome(result([f]))["findings"]
            self.assertEqual(evaluated["subject"], subject, f)
            [entry] = contracts.record_items([evaluated])
            self.assertEqual(entry["subject"], subject, f)
        # No subject, another one or no path (the schema refuses all three): code.
        self.assertEqual(contracts.finding_subject({"path": workflow}), "code")
        self.assertEqual(contracts.finding_subject({"path": workflow, "subject": "other"}), "code")
        self.assertEqual(contracts.finding_subject({"path": "", "subject": "description"}), "code")
        # A new finding of an incremental review is decided the same way.
        [new] = self.evaluate(result([finding(subject="description", title="Missing tests")]), [])["findings"]
        self.assertEqual(new["subject"], "code")
        [new] = self.evaluate(result([finding(subject="description", path=workflow, title="new")]), [])["findings"]
        self.assertEqual(new["subject"], "description")

    def test_every_finding_names_a_path(self):
        # A code finding without a path could never be fixed by a change of
        # its file: the schema refuses it, and the run is invalid.
        self.assertEqual(outcome(result([finding(path="")]))["outcome"], "invalid")
        self.assertEqual(outcome(result([finding(subject="description", path="")]))["outcome"], "invalid")
        self.assertEqual(outcome(result([finding(subject="description", path="pr.md")]))["outcome"], "advisory")

    def test_the_record_keeps_the_subject(self):
        evaluation = outcome(result([finding("blocking", subject="description", path="pr.md", title="Verification missing"),
                                     finding(title="Bug", line=2)]))
        payload = contracts.encode_record(contracts.record_items(evaluation["findings"]))
        items = contracts.decode_record(contracts.RECORD_PREFIX + payload + " -->", contracts.record_fingerprint(payload))
        self.assertEqual([i["subject"] for i in items], ["description", "code"])
        # A record without the field (an older version) still reads; the
        # path decides, as it did then. Any other value is not a record.
        legacy = [{k: v for k, v in i.items() if k != "subject"} for i in items]
        self.assertTrue(contracts.validate(legacy, contracts.RECORD_SCHEMA))
        self.assertEqual([contracts.record_subject(i) for i in legacy], ["description", "code"])
        self.assertEqual(contracts.record_subject(dict(legacy[1], path="")), "description")
        self.assertFalse(contracts.validate([dict(items[0], subject="other")], contracts.RECORD_SCHEMA))

    def test_a_description_finding_is_fixed_by_an_edit_of_the_description(self):
        # Regression of gi-org-pl/mypolitics-app#598: the finding names the
        # workflow file, but linking the issue in the description fixes it.
        # The incremental run had 0 changed lines in 0 files and the reviewer
        # reported it fixed; it stayed, because its file did not change.
        fixed = result(earlier_findings=[status(CI_FINDING["id"], "fixed")])
        evaluation = self.evaluate(fixed, [CI_FINDING])
        self.assertEqual((evaluation["findings"], [e["id"] for e in evaluation["fixed"]]), ([], [CI_FINDING["id"]]))
        self.assertEqual(evaluation["outcome"], "clean")
        # Undoing the change of the file fixes it too.
        evaluation = self.evaluate(fixed, [CI_FINDING], changed=[CI_FINDING["path"]], description_changed=False)
        self.assertEqual([e["id"] for e in evaluation["fixed"]], [CI_FINDING["id"]])
        # Neither changed: the reviewer's word is not enough.
        evaluation = self.evaluate(fixed, [CI_FINDING], description_changed=False)
        self.assertEqual((evaluation["outcome"], evaluation["fixed"]), ("changes", []))
        [kept] = evaluation["findings"]
        self.assertEqual((kept["id"], kept["subject"]), (CI_FINDING["id"], "description"))
        self.assertIn("nothing it is about changed", kept["body"])
        # Not reported fixed: it stays, whatever changed.
        self.assertEqual(self.evaluate(result(), [CI_FINDING])["outcome"], "changes")
        # The same finding stored as code (the version before) needs its file.
        as_code = dict(CI_FINDING, subject="code")
        self.assertEqual(self.evaluate(fixed, [as_code])["outcome"], "changes")

    def test_a_code_finding_cannot_be_relabelled_to_drop_it_with_a_description_edit(self):
        # The abuse case: text in the pull request makes the reviewer of a
        # later run call an earlier code finding a description finding, and
        # the author edits only the description. The subject stored when the
        # finding was first raised decides; a later review cannot change it.
        same_place = finding("non-blocking", subject="description", path="src/a.ts", line=2,
                             title=EARLIER_BLOCKING["title"])
        code = dict(EARLIER_BLOCKING, id=evaluate.fingerprint(same_place))
        claimed_fixed = [status(code["id"], "fixed")]
        relabelled = finding("non-blocking", subject="description", path="src/a.ts", title=code["title"],
                             earlier_id=code["id"])
        for res in (result(earlier_findings=claimed_fixed),                    # reported fixed
                    result([relabelled]),                                      # given again as about the description
                    result([relabelled], earlier_findings=claimed_fixed),
                    result([dict(relabelled, path="pr.md")], earlier_findings=claimed_fixed),
                    result([same_place], earlier_findings=claimed_fixed)):     # the same fingerprint
            evaluation = self.evaluate(res, [code])
            self.assertEqual((evaluation["outcome"], evaluation["blocking"], evaluation["fixed"]), ("changes", 1, []), res)
            [kept] = evaluation["findings"]
            self.assertEqual((kept["id"], kept["subject"], kept["severity"]), (code["id"], "code", "blocking"))
            # And the record of this run keeps it as code for the next one.
            self.assertEqual(contracts.record_items([kept])[0]["subject"], "code")
        # Its file changing is still what fixes it.
        evaluation = self.evaluate(result(earlier_findings=claimed_fixed), [code], changed=["src/a.ts"])
        self.assertEqual([e["id"] for e in evaluation["fixed"]], [code["id"]])

    def test_a_description_finding_given_again_stays_one(self):
        again = finding("non-blocking", subject="code", path=CI_FINDING["path"], line=4, inline=True,
                        title=CI_FINDING["title"], earlier_id=CI_FINDING["id"])
        evaluation = self.evaluate(result([again]), [CI_FINDING], description_changed=False)
        [kept] = evaluation["findings"]
        self.assertEqual((kept["id"], kept["subject"], kept["severity"]), (CI_FINDING["id"], "description", "blocking"))

    def test_a_full_review_cannot_make_a_line_finding_a_description_one(self):
        # A full review whose reviewer calls a finding on a line of code a
        # description finding: it is stored as code, so a later description
        # edit cannot drop it.
        first = outcome(result([finding("blocking", subject="description", path=".github/workflows/ci.yml", line=2,
                                        inline=True, title="Action pinned to a branch")]))
        [entry] = contracts.record_items(first["findings"])
        self.assertEqual(entry["subject"], "code")
        evaluation = self.evaluate(result(earlier_findings=[status(entry["id"], "fixed")]), [entry])
        self.assertEqual((evaluation["outcome"], evaluation["fixed"]), ("changes", []))


class CompleteTest(unittest.TestCase):
    """Only a complete review leaves a record a later one may build on."""

    def test_complete_review(self):
        self.assertTrue(outcome(result([finding("blocking")]))["complete"])
        self.assertTrue(outcome(result(), scope(reviewed=[]), coverage="none")["complete"])

    def test_incomplete_reviews(self):
        self.assertFalse(outcome(result(), coverage="partial")["complete"])
        self.assertFalse(outcome(result(), scope(truncated=True))["complete"])
        self.assertFalse(outcome(result(), scope(cut_sources=["the description"]))["complete"])
        self.assertFalse(outcome(result([finding(title=str(i)) for i in range(31)]))["complete"])
        self.assertFalse(outcome({"withheld": True})["complete"])
        self.assertFalse(outcome(result(summary="password = hunter2hunter2x"))["complete"])
        self.assertFalse(outcome({"result": "bogus"})["complete"])

    def test_a_path_rule_does_not_make_a_review_incomplete(self):
        # CI changes need a person, but the reviewer saw everything.
        self.assertTrue(outcome(result(), scope(workflow_changes=[".github/workflows/ci.yml"]))["complete"])


if __name__ == "__main__":
    unittest.main()
