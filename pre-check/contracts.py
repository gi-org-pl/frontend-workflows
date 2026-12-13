#!/usr/bin/env python3
"""The contracts of the front-end pre-check, in one place.

- OUTCOMES: the one set of outcome states, with whether the required check
  passes and which label is set. Every component takes them from here.
- SCOPE_RULES: what the collected scope alone decides about the outcome -
  "human" when the change under review was not fully seen, "advisory" when
  only linked context (issues beyond the cap, linked documents) was not.
- validate(): a small JSON-schema validator for the subset the pre-check's
  schemas use (type, properties, required, additionalProperties, enum, items,
  minItems, maxItems, minLength, maxLength, minimum, maximum), so that the collected
  scope and the reviewer's output are checked at each boundary without
  installing a package on the runner.

Command line, for report.sh:
  contracts.py passes OUTCOME   exit 0 if the check passes, 1 otherwise
  contracts.py label OUTCOME    print the label ("" for none)
  contracts.py labels           print every label, one per line
  contracts.py validate SCHEMA FILE   exit 0 if FILE matches SCHEMA
  contracts.py fingerprint PR_JSON    print the fingerprint of a pull request
  contracts.py patches FILES_JSON CHANGED_FILES TREE_JSON
                                      print the fingerprint of its patch set
                                      ("none" when it cannot be taken)
  contracts.py state LINE             print the fields of a state line
  contracts.py carryable OUTCOME      exit 0 if a stored OUTCOME may be carried over
  contracts.py record EVALUATION_JSON print "HASH PAYLOAD", the record of the
                                      findings of a complete review (nothing
                                      for an incomplete one)
  contracts.py earlier LINE HASH OUT  exit 0 and write the findings of the
                                      record LINE to OUT when its payload has
                                      the fingerprint HASH; 1 otherwise
"""

import base64
import hashlib
import json
import os
import re
import sys
import zlib

# context/diff.py: the paths that always need a person (HUMAN_REVIEW), which
# also bound what may be a finding about the description (finding_subject).
_CONTEXT = os.path.join(os.path.dirname(os.path.abspath(__file__)), "context")
if _CONTEXT not in sys.path:
    sys.path.append(_CONTEXT)
import diff  # noqa: E402

# Outcome ->(does frontend-pre-check / review pass, label)
OUTCOMES = {
    "clean": (True, "pre-check: clean"),          # no findings, full deterministic coverage
    "advisory": (True, "pre-check: advisory"),    # only non-blocking findings, full coverage
    "queued": (True, ""),                         # merge queue entry whose PRs passed on their heads
    "changes": (False, "pre-check: changes"),     # at least one blocking finding
    # A rule says a person must judge it (incl. withheld output). It passes:
    # the pull request's required approval by a person is the gate, and the
    # label, the comment and a warning annotation say that it needs one.
    # report.sh lets it pass only where a ruleset requires an approval of the
    # current head; elsewhere the run fails as before.
    "human": (True, "pre-check: human review"),
    "unqueued": (False, ""),                      # merge queue entry with a pull request that has not passed on its head
    "invalid": (False, ""),                       # no valid result: the run failed, the output was malformed, or the input was refused
    "skipped": (False, ""),                       # not pre-checked: fork, draft, a bot other than Dependabot, no write access, no secret, run limit
}

# (the outcome a rule forces at least, the reason shown, the test on the scope)
# "human": the change itself, or context it depends on, was not fully seen -
# a person has to judge. "advisory": linked context the reviewer did not get
# in full; the check still passes, but never as "clean".
SCOPE_RULES = (
    ("human", "no file of it could be reviewed", lambda s: s["file_count"] > 0 and not s["reviewed"]),
    ("human", "the pull request is too large for a full pre-check", lambda s: s["truncated"]),
    ("human", "some changes have no reviewable diff", lambda s: bool(s["unreviewable"])),
    ("human", "it changes CI workflows", lambda s: bool(s["workflow_changes"])),
    ("human", "it changes code owners, dependencies or build configuration",
     lambda s: any(not p["path"].startswith((".github/workflows/", ".github/actions/")) for p in s["human_paths"])),
    ("human", "some context of the change was cut at its size limit or could not be read",
     lambda s: bool(s["cut_sources"])),
    ("advisory", "some linked context was not read in full", lambda s: bool(s["unread_context"])),
)


def scope_reasons(scope, level):
    """The reasons of the SCOPE_RULES of LEVEL ("human" or "advisory") that hold."""
    return [reason for rule_level, reason, holds in SCOPE_RULES if rule_level == level and holds(scope)]


LABEL_COLOURS = {
    "pre-check: clean": ("0e8a16", "AI pre-check reported no findings; not an approval"),
    "pre-check: advisory": ("c2e0c6", "AI pre-check passed with advisory findings; not an approval"),
    "pre-check: changes": ("d93f0b", "AI pre-check found something to fix"),
    "pre-check: human review": ("fbca04", "AI pre-check cannot judge this pull request; a person reviews it"),
}

_TYPES = {
    "object": dict, "array": list, "string": str, "boolean": bool, "null": type(None),
}


def _is_type(value, name):
    if name == "integer":
        return isinstance(value, int) and not isinstance(value, bool)
    if name == "number":
        return isinstance(value, (int, float)) and not isinstance(value, bool)
    return isinstance(value, _TYPES[name])


def errors(value, schema, path="$"):
    """Returns a list of violations of SCHEMA by VALUE (empty when valid)."""
    found = []
    expected = schema.get("type")
    if expected is not None:
        names = expected if isinstance(expected, list) else [expected]
        if not any(_is_type(value, n) for n in names):
            return ["{}: expected {}".format(path, "/".join(names))]
    if "enum" in schema and value not in schema["enum"]:
        found.append("{}: not one of {}".format(path, schema["enum"]))
    if isinstance(value, str):
        if "maxLength" in schema and len(value) > schema["maxLength"]:
            found.append("{}: longer than {}".format(path, schema["maxLength"]))
        if "minLength" in schema and len(value) < schema["minLength"]:
            found.append("{}: shorter than {}".format(path, schema["minLength"]))
    if _is_type(value, "number"):
        if "minimum" in schema and value < schema["minimum"]:
            found.append("{}: below {}".format(path, schema["minimum"]))
        if "maximum" in schema and value > schema["maximum"]:
            found.append("{}: above {}".format(path, schema["maximum"]))
    if isinstance(value, list):
        if "maxItems" in schema and len(value) > schema["maxItems"]:
            found.append("{}: more than {} items".format(path, schema["maxItems"]))
        if "minItems" in schema and len(value) < schema["minItems"]:
            found.append("{}: fewer than {} items".format(path, schema["minItems"]))
        if "items" in schema:
            for i, item in enumerate(value):
                found += errors(item, schema["items"], "{}[{}]".format(path, i))
    if isinstance(value, dict):
        props = schema.get("properties", {})
        for key in schema.get("required", []):
            if key not in value:
                found.append("{}: missing {}".format(path, key))
        for key, item in value.items():
            if key in props:
                found += errors(item, props[key], "{}.{}".format(path, key))
            elif schema.get("additionalProperties") is False:
                found.append("{}: unexpected {}".format(path, key))
            elif isinstance(schema.get("additionalProperties"), dict):
                found += errors(item, schema["additionalProperties"], "{}.{}".format(path, key))
    return found


def validate(value, schema):
    return not errors(value, schema)


def load(path):
    with open(path, encoding="utf-8") as fh:
        return json.load(fh)


# The section of the description that the screenshots workflow
# (screenshots/section.mjs) owns and replaces on every run.
SCREENSHOTS_START = "<!-- screenshots:start -->"
SCREENSHOTS_END = "<!-- screenshots:end -->"
# How that workflow starts the section: its heading, then the commit and the
# run, both links into the pull request's own repository ({repo}).
SCREENSHOTS_HEAD = (r"<!-- screenshots:start -->\r?\n## Screenshots\r?\n\r?\n"
                    r"Taken on \[`[0-9a-f]{{7}}`\]\(https://[A-Za-z0-9.-]+/{repo}/commit/[0-9a-f]{{40}}\) "
                    r"by \[the screenshots workflow\]\(https://[A-Za-z0-9.-]+/{repo}/actions/runs/[0-9]+\) in Chromium")
# What the reviewer reads in place of that section.
SCREENSHOTS_STAND_IN = ("[Here the description has the section of the screenshots workflow: pictures of this pull "
                        "request, taken and written by a workflow and replaced on every run. It is left out of what "
                        "you read; it means that the description has screenshots.]")


def screenshots_section(body, repo):
    """Where the section of the screenshots workflow is in BODY, as (start,
    end), or None. Only a section of the exact shape that workflow writes
    counts: one start marker and one end marker, in that order, the start
    followed by its heading and the links to the commit and the run in REPO.
    Anything else - no markers, several, nested or unterminated ones, or text
    an author put between them - is not a section, and the whole description
    counts."""
    if not body or not repo or body.count(SCREENSHOTS_START) != 1 or body.count(SCREENSHOTS_END) != 1:
        return None
    start, end = body.find(SCREENSHOTS_START), body.find(SCREENSHOTS_END)
    if end < start or not re.compile(SCREENSHOTS_HEAD.format(repo=re.escape(repo))).match(body, start):
        return None
    return start, end + len(SCREENSHOTS_END)


def pr_repo(pr):
    """The repository of a pull request (base.repo.full_name), "" when the
    record does not name it."""
    return str(((pr.get("base") or {}).get("repo") or {}).get("full_name") or "")


def description(body, repo):
    """The description as far as the pre-check's freshness rules see it: the
    screenshots section (screenshots_section) left out, and trailing white
    space with it (the workflow adds the first section after a blank line).
    That workflow writes the section with its own token, which starts no run,
    so an edit of the section must not supersede a running review either."""
    body = body or ""
    span = screenshots_section(body, repo)
    if span:
        body = body[:span[0]] + body[span[1]:]
    return body.rstrip()


def reviewed_description(body, repo):
    """The description as the reviewer reads it: the same text the
    fingerprint covers (description), with a fixed stand-in where the
    screenshots section is, so that the reviewer knows the description has
    screenshots without reading anything the fingerprint does not cover."""
    body = body or ""
    span = screenshots_section(body, repo)
    if span:
        return body[:span[0]] + SCREENSHOTS_STAND_IN + body[span[1]:]
    return body


def fingerprint(pr):
    """What a review depends on that can change without a push and still
    starts a new run: the description (outside the screenshots section, see
    description()) and the draft state. A run publishes only while the pull
    request still has the fingerprint it reviewed. The head and the diff are
    checked on their own; the title is left out, as a title-only edit does
    not start a run."""
    data = json.dumps({"body": description(pr.get("body"), pr_repo(pr)), "draft": bool(pr.get("draft"))},
                      sort_keys=True)
    return hashlib.sha256(data.encode("utf-8")).hexdigest()


def tree_modes(tree, files):
    """The git modes (100644, 100755, 120000, 160000) at the head of every
    path FILES names, from the recursive tree of the head commit; None when
    the tree is not a complete listing (truncated or unreadable)."""
    if not isinstance(tree, dict) or tree.get("truncated") or not isinstance(tree.get("tree"), list):
        return None
    paths = {f.get("filename") for f in files} | {f.get("previous_filename") for f in files if f.get("previous_filename")}
    return {item["path"]: item.get("mode") for item in tree["tree"] if isinstance(item, dict) and item.get("path") in paths}


_NOT_GIVEN = object()


def patches_fingerprint(files, changed_files=_NOT_GIVEN, modes=None):
    """The fingerprint of a pull request's patch set: its file records from
    `pulls/N/files` (the diff from the merge base to the head), sorted, each
    with its name, its previous name, its status and its patch - or, for a
    file without a patch (binary, too large), its blob SHA, so that a changed
    binary still changes the fingerprint - and its mode at the head (MODES,
    tree_modes), which no patch shows (an executable bit, a symbolic link).
    None when the patch set is not known in full: CHANGED_FILES, the pull
    request's count, is not a number or is larger than the records GitHub
    listed."""
    if changed_files is not _NOT_GIVEN:
        count = str(changed_files if changed_files is not None else "").strip()
        if not count.isdigit() or int(count) > len(files):
            return None
    entries = []
    for record in files:
        patch = record.get("patch")
        entries.append({
            "filename": record.get("filename") or "",
            "previous_filename": record.get("previous_filename") or "",
            "status": record.get("status") or "",
            "patch": patch,
            "sha": None if patch is not None else record.get("sha"),
            "mode": (modes or {}).get(record.get("filename") or ""),
        })
    entries.sort(key=lambda e: (e["filename"], e["previous_filename"], e["status"]))
    data = json.dumps(entries, sort_keys=True, ensure_ascii=False)
    return hashlib.sha256(data.encode("utf-8")).hexdigest()


# The review settings a stored result depends on besides the pull request:
# a result reviewed with other instructions, another model, other standards
# or another diff policy is never carried over.
CONFIG_KEYS = ("WORKFLOW_SHA", "MODEL", "STANDARDS_REF", "MAX_DIFF_LINES", "EXCLUDE_PATHS", "DOC_REPOS")


def config_fingerprint(env):
    data = json.dumps({key: env.get(key, "") for key in CONFIG_KEYS}, sort_keys=True)
    return hashlib.sha256(data.encode("utf-8")).hexdigest()


# The Pre-check comment: the workflow's own comment (github-actions[bot]) that
# starts with MARKER. Its second line is the state line, its third the record
# of the findings of a complete review (both written by report.sh only).
MARKER = "<!-- gi-pre-check -->"
BOT = "github-actions[bot]"

# The one bot whose pull requests are pre-checked (gate.py): its runs get the
# Dependabot secrets of the repository, and the reviewer judges its pull
# requests as dependency updates (docs/pre-check/REVIEWER.md).
DEPENDABOT = "dependabot[bot]"

# The hidden second line of the Pre-check comment (report.sh writes it). The
# fields after the outcome came with the carry-over, the rest with the
# incremental review; a line without them, from an older version, is still
# read, and its result is never carried over or built on.
#
# The fields from `findings` on name the ANCHOR: the last complete review, the
# one an incremental review builds on - its commit, the merge base of its
# diff, its review settings, the fingerprint of the description it judged,
# and the fingerprint of the record of its findings (the third line). A
# complete review is its own anchor. A run that ends without a result (it did
# not finish, was not pre-checked, or the base moved under it) keeps the
# anchor of the comment it replaces, so that the next push still builds on
# that review; its own outcome stays "invalid" or "skipped", which never
# passes, is never carried over and is never built on as such. Every other
# result has no anchor (`none`), and the next run reviews in full.
STATE_RE = re.compile(
    r"^<!-- gi-pre-check-state event_time=(?P<event_time>[0-9TZ:-]{20}) fingerprint=(?P<fingerprint>[0-9a-f]{64}|none)"
    r" head=(?P<head>[0-9a-f]{40}) base=(?P<base>[0-9a-f]{40}|none) outcome=(?P<outcome>[a-z]+)"
    r"(?: merge_base=(?P<merge_base>[0-9a-f]{40}|none) patches=(?P<patches>[0-9a-f]{64}|none)"
    r" config=(?P<config>[0-9a-f]{64}|none) reviewed=(?P<reviewed>[0-9a-f]{40})"
    r"(?: findings=(?P<findings>[0-9a-f]{64}) anchor=(?P<anchor>[0-9a-f]{40})"
    r" anchor_merge_base=(?P<anchor_merge_base>[0-9a-f]{40}) anchor_config=(?P<anchor_config>[0-9a-f]{64})"
    r" anchor_fingerprint=(?P<anchor_fingerprint>[0-9a-f]{64}|none)| findings=none)?)? -->$")
STATE_FIELDS = ("head", "outcome", "fingerprint", "base", "merge_base", "patches", "config", "reviewed", "findings",
                "anchor", "anchor_merge_base", "anchor_config", "anchor_fingerprint")
ANCHOR_FIELDS = ("findings", "anchor", "anchor_merge_base", "anchor_config", "anchor_fingerprint")

# The outcomes of a finished review, which a byte-identical pull request may
# carry over to its new head. Not "invalid" or "skipped": they decide nothing.
CARRYABLE = ("clean", "advisory", "changes", "human")


def parse_state(line):
    """The fields of a state line as a dict ("none" for a field the line does
    not have), or None when LINE is not one."""
    match = STATE_RE.match((line or "").strip())
    if not match:
        return None
    state = {key: value or "none" for key, value in match.groupdict().items()}
    if state["reviewed"] == "none":
        state["reviewed"] = state["head"]
    return state


def comment_line(body, index):
    """Line INDEX of a comment body (context/stored.py reads the comment)."""
    lines = (body or "").split("\n")
    return lines[index] if len(lines) > index else ""


# The record of the findings of a complete review: the third line of the
# Pre-check comment, `<!-- gi-pre-check-findings PAYLOAD -->`, PAYLOAD being
# the findings (RECORD_SCHEMA) as compact JSON, compressed and base64-encoded,
# so that nothing in it can end the HTML comment or render. The state line
# holds its fingerprint (`findings=`). An incremental review re-checks these
# findings; the record is what makes an earlier finding that the review does
# not report fixed stay in the result.
RECORD_PREFIX = "<!-- gi-pre-check-findings "
RECORD_RE = re.compile(r"^<!-- gi-pre-check-findings (?P<payload>[A-Za-z0-9+/]+={0,2}) -->$")
# Short enough that the comment stays within GitHub's 65536 characters with
# the display cap of render.py (MAX_COMMENT); a longer record is not written,
# and the next review is a full one.
MAX_RECORD = 10000
MAX_RECORD_JSON = 200000
RECORD_SCHEMA = {
    "type": "array", "maxItems": 30,
    "items": {
        "type": "object", "additionalProperties": False, "required": ["id", "severity", "path", "line", "side", "title"],
        "properties": {
            "id": {"type": "string", "maxLength": 16},
            "severity": {"type": "string", "enum": ["blocking", "non-blocking"]},
            "path": {"type": "string", "maxLength": 400},
            "line": {"type": "integer", "minimum": 0},
            "side": {"type": "string", "enum": ["RIGHT", "LEFT"]},
            "title": {"type": "string", "maxLength": 90},
            # Optional only so that a record written before the subject
            # existed still reads (record_subject); every record written now
            # has it.
            "subject": {"type": "string", "enum": ["code", "description"]},
        },
    },
}
FINDING_ID = re.compile(r"^[0-9a-f]{16}$")

# What a finding is about (REVIEWER.md, "Findings"): "code" - a file of the
# pull request, fixed by changing that file - or "description" - the pull
# request's description or metadata (a linked issue, the rationale, the
# design comparison, the verification, a claim the diff does not back), fixed
# by editing the description. The subject decides what an incremental review
# may count as fixed (review/evaluate.py may_be_fixed); it is set once, when
# the finding is first raised (finding_subject), stored in the record, and
# never changed by a later review.
SUBJECTS = ("code", "description")
# Where a finding about the description points: the file the reviewer reads
# it from. Such a finding is about the description whatever subject it gives.
DESCRIPTION_PATHS = ("pr.md", ".pre-check-context/pr.md")


def finding_subject(finding):
    """The subject of a finding as it is first raised. "description" only
    when the finding points at the description (DESCRIPTION_PATHS), or when
    the reviewer gives that subject for a finding about a path that always
    needs a person (context/diff.py HUMAN_REVIEW: CI workflows and actions,
    code owners, dependency manifests and lock files, build and package
    manager configuration - the changes a linked issue has to ask for) that
    is not attached to a line. A finding about any other file - a missing
    test, a bug in application code - is about that code, and so is one the
    reviewer attaches to a line of the diff. Anything else - no subject, an
    unknown one - is "code", which only a change of its file can fix."""
    path = finding.get("path") or ""
    if path in DESCRIPTION_PATHS:
        return "description"
    if (finding.get("subject") == "description" and diff.protected(path) and not finding.get("line")
            and not finding.get("inline")):
        return "description"
    return "code"


def record_subject(entry):
    """The subject of a record entry: the one stored when the finding was
    first raised; for an entry of an older record without one, what that
    version decided from the path alone (no path or the description's)."""
    if entry.get("subject") in SUBJECTS:
        return entry["subject"]
    return "description" if entry.get("path") in ("",) + DESCRIPTION_PATHS else "code"


def record_items(findings):
    """The record entries of FINDINGS (each with its "id" and, from
    review/evaluate.py, its "subject"); line 0 for none."""
    return [{"id": f["id"], "severity": f["severity"], "path": f["path"], "line": int(f.get("line") or 0),
             "side": f.get("side") or "RIGHT", "title": f["title"],
             "subject": f["subject"] if f.get("subject") in SUBJECTS else finding_subject(f)} for f in findings]


def encode_record(items):
    """The payload of a record of ITEMS, or None when it is not a valid record
    or too long to store."""
    if not validate(items, RECORD_SCHEMA) or not all(FINDING_ID.match(i["id"]) for i in items):
        return None
    data = json.dumps(items, separators=(",", ":"), ensure_ascii=False, sort_keys=True).encode("utf-8")
    payload = base64.b64encode(zlib.compress(data, 9)).decode("ascii")
    return payload if len(payload) <= MAX_RECORD else None


def record_fingerprint(payload):
    return hashlib.sha256(payload.encode("ascii")).hexdigest()


def decode_record(line, expected):
    """The findings of the record LINE, or None: when it is not a record line,
    its payload does not have the fingerprint EXPECTED (the state line's
    `findings`), or it does not decode to a valid record."""
    match = RECORD_RE.match((line or "").strip())
    if not match or len(match.group("payload")) > MAX_RECORD or not re.match(r"^[0-9a-f]{64}$", expected or ""):
        return None
    payload = match.group("payload")
    if record_fingerprint(payload) != expected:
        return None
    try:
        inflater = zlib.decompressobj()
        data = inflater.decompress(base64.b64decode(payload, validate=True), MAX_RECORD_JSON)
        if inflater.unconsumed_tail:
            return None
        items = json.loads(data.decode("utf-8"))
        if not validate(items, RECORD_SCHEMA) or not all(FINDING_ID.match(i["id"]) for i in items):
            return None
    except (ValueError, zlib.error, UnicodeDecodeError, RecursionError):
        # RecursionError: deeply nested JSON, in the parser or the validator.
        return None
    return items


# Why a run reviewed the whole pull request rather than the changes since the
# earlier review: a fixed code (gate.py, context/collect.py) and the text the
# Pre-check comment shows.
FULL_REASONS = {
    "first": "there is no earlier complete review to build on",
    "incomplete": "the earlier review did not cover the whole pull request",
    "older": "the earlier review was published by an older version of the pre-check",
    "settings": "the review settings or the version of the pre-check changed since the earlier review",
    "rerun": "the run was re-run, and a re-run reviews everything",
    "off": "incremental reviews are turned off",
    "rebased": "the reviewed commit is no longer in the history of the head (a rebase or a force-push)",
    "large": "the changes since the earlier review are over the limit for an incremental review",
    "base": "the changes the base branch brought in could not be told apart from those of the pull request",
    "changed": "the earlier review changed after this run started",
    "unknown": "the earlier review or the changes since it could not be read",
    "unreviewable": "some changes since the earlier review have no reviewable diff",
    "edited": "the Pre-check comment was edited by someone other than the workflow, so nothing stored in it is trusted",
}


def load_pages(path):
    """A JSON file, or the pages `gh api --paginate` printed one after another
    (each a list), joined into one list."""
    with open(path, encoding="utf-8") as fh:
        text = fh.read().strip()
    decoder, items, index = json.JSONDecoder(), [], 0
    while index < len(text):
        value, index = decoder.raw_decode(text, index)
        items += value if isinstance(value, list) else [value]
        while index < len(text) and text[index].isspace():
            index += 1
    return items


def main(argv):
    command = argv[1] if len(argv) > 1 else ""
    if command == "fingerprint":
        print(fingerprint(load(argv[2])))
        return 0
    if command == "patches":
        # The count and the tree are required: without them the patch set is
        # not known in full ("none", which matches no stored fingerprint).
        try:
            files = load_pages(argv[2])
            modes = tree_modes(load(argv[4]), files)
            patch_set = patches_fingerprint(files, argv[3], modes) if modes is not None else None
        except (IndexError, OSError, ValueError):
            patch_set = None
        print(patch_set or "none")
        return 0
    if command == "carryable":
        return 0 if len(argv) > 2 and argv[2] in CARRYABLE else 1
    if command == "record":
        # Only a complete review leaves a record (evaluate.py "complete").
        evaluation = load(argv[2])
        if evaluation.get("complete") is True and isinstance(evaluation.get("findings"), list):
            try:
                payload = encode_record(record_items(evaluation["findings"]))
            except (KeyError, TypeError, ValueError, AttributeError):
                payload = None
            if payload:
                print(record_fingerprint(payload), payload)
        return 0
    if command == "earlier":
        items = decode_record(argv[2] if len(argv) > 2 else "", argv[3] if len(argv) > 3 else "")
        if items is None or len(argv) < 5:
            return 1
        with open(argv[4], "w", encoding="utf-8") as fh:
            json.dump(items, fh)
        return 0
    if command == "state":
        state = parse_state(argv[2] if len(argv) > 2 else "")
        if state:
            print(" ".join(state[key] for key in STATE_FIELDS))
        return 0
    if command == "passes":
        return 0 if OUTCOMES.get(argv[2], (False, ""))[0] else 1
    if command == "label":
        print(OUTCOMES.get(argv[2], (False, ""))[1])
        return 0
    if command == "labels":
        for label in LABEL_COLOURS:
            colour, description = LABEL_COLOURS[label]
            print("{}\t{}\t{}".format(label, colour, description))
        return 0
    if command == "validate":
        try:
            problems = errors(load(argv[3]), load(argv[2]))
        except (OSError, ValueError) as error:
            problems = [str(error)]
        for problem in problems[:20]:
            print(problem, file=sys.stderr)
        return 0 if not problems else 1
    print(__doc__, file=sys.stderr)
    return 2


if __name__ == "__main__":
    sys.exit(main(sys.argv))
