#!/usr/bin/env python3
"""The authoritative outcome of a pre-check run.

Computed from the complete, validated reviewer result, the collected scope and
the measured coverage of the diff - before anything is shortened for display,
so that no presentation limit can change whether the check passes. The
reviewer's own "result" field is ignored. The outcome is one of
contracts.OUTCOMES.

An incremental review (scope "review") is combined with the findings of the
earlier review it builds on (EARLIER_JSON, the record report.sh read back from
the Pre-check comment and checked; see combine): an earlier finding stays in
the result unless the reviewer reports it fixed, and an earlier blocking one
keeps blocking. The evaluation holds the findings of the result - the
reviewer's, or the combined ones - each with its id, and whether the review
was complete enough to be built on.

Usage:
  evaluate.py RESULT_JSON SCOPE_JSON EVALUATION_JSON [EARLIER_JSON]
      Environment: COVERAGE (full | partial | none). Writes the evaluation.
  evaluate.py check-output EVALUATION_JSON COMMENT INLINE_JSON
      Scans what render.py would publish; on a hit the evaluation becomes
      "human" with withheld=true (a scan can only fail a run, never pass it).
"""

import hashlib
import json
import os
import re
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.dirname(HERE))

import contracts  # noqa: E402

MAX_FINDINGS = 30

# Known credential shapes, redacted from everything published. The last one
# over-redacts on purpose (see PROCESS.md, "The Pre-check comment").
SECRET_PATTERNS = [
    re.compile(r"sk-ant-[A-Za-z0-9_-]{8,}"),
    re.compile(r"gh[pousr]_[A-Za-z0-9]{20,}"),
    re.compile(r"github_pat_[A-Za-z0-9_]{20,}"),
    re.compile(r"eyJ[A-Za-z0-9_-]{8,}\.eyJ[A-Za-z0-9_-]{8,}\.[A-Za-z0-9_-]{8,}"),
    re.compile(r"(AKIA|ASIA)[A-Z0-9]{16}"),
    re.compile(r"xox[abpsr]-[A-Za-z0-9-]{10,}"),
    re.compile(r"-----BEGIN [A-Z ]*PRIVATE KEY-----"),
    re.compile(r"[A-Za-z0-9+/_-]{80,}={0,2}"),
]
# What still looks like a credential after redaction withholds the result.
LEAK_PATTERNS = [
    # A secret-named key with a value that looks generated: letters and
    # digits, 12 or more characters, no dots or parentheses (so not code such
    # as `token = getToken()` or `process.env.SECRET`).
    re.compile(r"(?i)\b(password|passwd|pwd|secret|token|api[_-]?key|client[_-]?secret|access[_-]?key)\b\s*[:=]\s*['\"]?(?=[A-Za-z0-9_+/-]*\d)(?=[A-Za-z0-9_+/-]*[A-Za-z])[A-Za-z0-9_+/-]{12,}"),
    re.compile(r"(?i)\b[a-z][a-z0-9+.-]*://[^\s/:@]+:[^\s/@]+@"),
    re.compile(r"(?i)\bauthorization\s*:\s*(bearer|basic|token)\s+\S{8,}"),
    re.compile(r"\b(sk|rk|pk)_(live|test)_[A-Za-z0-9]{16,}"),
    re.compile(r"\bAIza[0-9A-Za-z_-]{30,}"),
]


def redact(text):
    for pattern in SECRET_PATTERNS:
        text = pattern.sub("[redacted]", text)
    return text


def leaks(text):
    return any(p.search(text) for p in LEAK_PATTERNS)


def model_texts(result):
    texts = [result["summary"]] + result["checked"] + result["not_checked"] + result["qa"]
    texts += [d["lead"] + "\n" + d["detail"] for items in result["decisions"].values() for d in items]
    texts += [f["title"] + "\n" + f.get("body", "") for f in result["findings"]]
    return texts


def valid_result(result, schema):
    """The schema, without its display limit on findings (more findings than
    allowed is an outcome, not a malformed result)."""
    if not isinstance(result, dict):
        return False
    lenient = json.loads(json.dumps(schema))
    lenient["properties"]["findings"].pop("maxItems", None)
    return contracts.validate(result, lenient)


def human_reasons(scope, findings, coverage):
    reasons = contracts.scope_reasons(scope, "human")
    if scope["reviewed"] and coverage != "full":
        reasons.append("the reviewer did not read the whole diff")
    if len(findings) > MAX_FINDINGS:
        reasons.append("the reviewer returned more findings than allowed")
    return reasons


def fingerprint(f):
    """The id of a finding: its place and its title. The inline comment of a
    finding carries it, so that the same finding is not posted twice."""
    identity = "\n".join([f["path"], str(f.get("line") or ""), f.get("side", "RIGHT"), " ".join(f["title"].lower().split())])
    return hashlib.sha256(identity.encode("utf-8")).hexdigest()[:16]


CARRIED_BODY = ("Carried forward from an earlier review: the review of the changes since `{}` did not report it as "
                "fixed, so it still counts. Its details are in that earlier review (the history of this comment) and in "
                "its inline comment, if it had one.")
UNCHANGED_BODY = ("Carried forward from an earlier review: the review of the changes since `{}` reported it as fixed, "
                  "but nothing it is about changed since then, so it still counts. Its details are in that earlier "
                  "review (the history of this comment) and in its inline comment, if it had one.")


def may_be_fixed(entry, changed, description_changed):
    """Whether an earlier finding (a record ENTRY) can have been fixed since,
    by its subject as stored when it was first raised
    (contracts.record_subject):
    - "code": the file it is about changed since the reviewed commit
      (CHANGED, every name the commits since touched),
    - "description": the description changed, or the file it names changed
      (a finding such as "CI change not requested by a linked issue" is fixed
      by linking the issue or by undoing the change).
    Otherwise the reviewer's "fixed" does not count - a description edit
    alone, or a change elsewhere, never drops a finding about code."""
    named = entry["path"] not in ("",) + contracts.DESCRIPTION_PATHS and entry["path"] in changed
    if contracts.record_subject(entry) == "description":
        return description_changed or named
    return named


def combine(findings, earlier, statuses, since, changed=(), description_changed=False):
    """The findings of an incremental review together with the EARLIER ones
    (the record of the review it builds on): (findings, fixed).

    - A finding the reviewer gives with the `earlier_id` of an earlier one is
      that finding, still open: it keeps the earlier id - so its inline
      comment is not posted again - and its subject, and an earlier blocking
      finding stays blocking whatever severity it is given now.
    - A new finding at the same place with the same title as an earlier one
      (the same fingerprint) is that finding too: no second id.
    - Any other finding is new; its subject is decided as in a full review
      (contracts.finding_subject).
    - An earlier finding the reviewer reports as fixed (`earlier_findings`,
      status "fixed") and does not give again is fixed - left out and listed
      as fixed - only when what it is about changed since (may_be_fixed, by
      the subject it was first raised with); otherwise it is carried forward,
      whatever the reviewer says.
    - Any other earlier finding - one the reviewer reports open, or does not
      mention at all - is carried forward as it was, with a fixed text.
    An id that is not one of the earlier findings counts for nothing."""
    known = {e["id"]: e for e in earlier}
    claimed = {s["id"] for s in statuses if s["status"] == "fixed" and s["id"] in known}
    combined, given = [], set()
    for f in findings:
        f = dict(f)
        ref = f.pop("earlier_id", None)
        if ref not in known and fingerprint(f) in known:
            ref = fingerprint(f)
        if ref in known:
            given.add(ref)
            f["id"] = ref
            # Set when it was first raised; a later review cannot change it.
            f["subject"] = contracts.record_subject(known[ref])
            if known[ref]["severity"] == "blocking":
                f["severity"] = "blocking"
        else:
            f["id"] = fingerprint(f)
            f["subject"] = contracts.finding_subject(f)
        combined.append(f)
    fixed = []
    for e in earlier:
        if e["id"] in given:
            continue
        honoured = may_be_fixed(e, set(changed), description_changed)
        if e["id"] in claimed and honoured:
            fixed.append(e)
            continue
        body = (UNCHANGED_BODY if e["id"] in claimed else CARRIED_BODY).format(since[:7])
        carried = {"id": e["id"], "severity": e["severity"], "path": e["path"], "side": e["side"], "title": e["title"],
                   "subject": contracts.record_subject(e), "body": body, "inline": False, "carried": True}
        if e["line"]:
            carried["line"] = e["line"]
        combined.append(carried)
    return combined, fixed


def complete(scope, findings, coverage, withheld):
    """Whether a later review may build on this one: the reviewer read its
    whole diff, nothing of the change or its context was cut, every finding
    was kept and nothing was withheld. Only then is a record of its findings
    stored (contracts.encode_record)."""
    return (not withheld and not scope["truncated"] and not scope["cut_sources"] and len(findings) <= MAX_FINDINGS
            and (coverage == "full" or not scope["reviewed"]))


def evaluate(result, scope, coverage, result_schema, scope_schema, earlier=None):
    empty = {"blocking": 0, "advisory": 0, "total": 0, "complete": False, "findings": [], "fixed": []}
    if not contracts.validate(scope, scope_schema):
        return dict(empty, outcome="invalid", reasons=["the collected scope does not match its schema"], notes=[],
                    withheld=False)
    if result == {"withheld": True}:  # package.py found credential-like text in the analyse job
        return dict(empty, outcome="human", reasons=["the reviewer's output contains text that looks like a credential"],
                    notes=[], withheld=True)
    if not valid_result(result, result_schema):
        return dict(empty, outcome="invalid", reasons=["the reviewer returned no valid result"], notes=[], withheld=False)
    review = scope["review"]
    if review["mode"] == "incremental":
        if earlier is None or not contracts.validate(earlier, contracts.RECORD_SCHEMA):
            return dict(empty, outcome="invalid", reasons=["the earlier review this one builds on could not be read"],
                        notes=[], withheld=False)
        findings, fixed = combine(result["findings"], earlier, result["earlier_findings"], review["since"],
                                  review["changed"], review["description_changed"])
    else:
        findings, fixed = [dict(f, id=fingerprint(f), subject=contracts.finding_subject(f)) for f in result["findings"]], []
        for f in findings:
            f.pop("earlier_id", None)
    blocking = sum(1 for f in findings if f["severity"] == "blocking")
    advisory = len(findings) - blocking
    reasons = human_reasons(scope, findings, coverage)
    notes = contracts.scope_reasons(scope, "advisory")
    withheld = any(leaks(redact(t)) for t in model_texts(result))
    if withheld:
        reasons.append("the reviewer's output contains text that looks like a credential")
    if blocking:
        outcome = "changes"
    elif reasons:
        outcome = "human"
    elif advisory or notes:
        outcome = "advisory"
    else:
        outcome = "clean"
    if withheld:
        outcome = "human"
    return {"outcome": outcome, "reasons": reasons, "notes": notes, "blocking": blocking, "advisory": advisory,
            "total": len(findings), "withheld": withheld, "complete": complete(scope, findings, coverage, withheld),
            "findings": findings, "fixed": fixed}


def load_or_none(path):
    try:
        return contracts.load(path)
    except (OSError, ValueError):
        return None


def main(argv):
    if len(argv) == 5 and argv[1] == "check-output":
        evaluation = contracts.load(argv[2])
        with open(argv[3], encoding="utf-8") as fh:
            published = fh.read()
        published += "\n".join(item["body"] for item in contracts.load(argv[4]))
        if leaks(published):
            evaluation.update({"outcome": "human", "withheld": True, "complete": False})
            evaluation["reasons"].append("the rendered output contains text that looks like a credential")
            with open(argv[2], "w", encoding="utf-8") as fh:
                json.dump(evaluation, fh)
        return 0
    if len(argv) not in (4, 5):
        print(__doc__, file=sys.stderr)
        return 2
    result, scope = load_or_none(argv[1]), load_or_none(argv[2])
    earlier = load_or_none(argv[4]) if len(argv) == 5 else None
    coverage = os.environ.get("COVERAGE", "none")
    evaluation = evaluate(result, scope, coverage,
                          contracts.load(os.path.join(HERE, "schema.json")),
                          contracts.load(os.path.join(os.path.dirname(HERE), "context", "scope.schema.json")),
                          earlier)
    assert evaluation["outcome"] in contracts.OUTCOMES
    with open(argv[3], "w", encoding="utf-8") as fh:
        json.dump(evaluation, fh)
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
