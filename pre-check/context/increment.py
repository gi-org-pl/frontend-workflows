"""The changes of a pull request since the commit an earlier review was for -
the increment an incremental review judges, as a person re-reviewing a pull
request reads the new commits rather than the whole diff again.

The increment is the pull request's own change between the reviewed commit
(SINCE) and the head, never what a merge of the base branch brought in. It is
built from three file lists of the compare API, without a checkout:

- HEAD_FILES: compare SINCE...HEAD - every change between the two commits
  (SINCE is an ancestor of HEAD), the pull request's new commits together
  with whatever merges of the base branch brought in,
- BASE_FILES: compare OLD_MERGE_BASE...NEW_MERGE_BASE - what the base branch
  brought in between the merge base of the reviewed commit and that of the
  head (empty when the merge base did not move),
- PR_FILES: the pull request's files now (`pulls/N/files`, merge base to head).

Per changed file of HEAD_FILES (both names of a rename count):
- the base branch did not change it between the merge bases: its patch from
  SINCE to HEAD is exactly the change of the pull request's own diff for it
  (the merge base side is the same for both), so that patch goes in;
- the base branch changed it, and the pull request changes it too: the two
  cannot be told apart from patches alone, so the file goes in whole - its
  current patch of the pull request (more than the increment, never less);
- the base branch changed it, the pull request does not, and its patch from
  SINCE to HEAD is byte-identical to the base branch's patch: the content
  came only from the base branch and is left out;
- anything else (the base branch changed it and the pull request stopped
  changing it, or a patch is missing): the increment is not known, and the
  run reviews in full (Unclear).
A file the head did not change since SINCE is not in the increment, whatever
its patch in the pull request now looks like: its own content is the one
reviewed (only its context or line numbers moved with the base).

The compare API lists at most 300 files of a comparison and gives no total;
a list of 300 or more counts as cut, and the run reviews in full.
"""

MAX_COMPARE_FILES = 300


class Unclear(Exception):
    """The increment cannot be established; the code is one of
    contracts.FULL_REASONS."""


def names(record):
    return {record.get("filename") or ""} | ({record["previous_filename"]} if record.get("previous_filename") else set())


def same_change(a, b):
    return (a.get("patch") is not None and a.get("patch") == b.get("patch") and a.get("status") == b.get("status")
            and (a.get("previous_filename") or "") == (b.get("previous_filename") or ""))


def files_of(comparison, otherwise):
    """The file records of a compare API answer whose later commit contains
    the earlier one (status "ahead" or "identical"); Unclear(OTHERWISE) when
    it does not, Unclear("large") when the list may be cut."""
    if not isinstance(comparison, dict) or comparison.get("status") not in ("ahead", "identical"):
        raise Unclear(otherwise)
    files = comparison.get("files") or []
    if not isinstance(files, list) or len(files) >= MAX_COMPARE_FILES:
        raise Unclear("large")
    return files


def compute(head_files, base_files, pr_files):
    """The file records of the increment (in the shape of `pulls/N/files`)
    and the names of the files given whole. Raises Unclear."""
    base = {}
    for record in base_files:
        for name in names(record):
            base[name] = record
    current = {record.get("filename"): record for record in pr_files}
    records, whole = [], []
    for record in head_files:
        touched = [base[n] for n in names(record) if n in base]
        if not touched:
            records.append(record)
        elif record.get("filename") in current:
            if record["filename"] not in whole:
                records.append(current[record["filename"]])
                whole.append(record["filename"])
        elif len(touched) == 1 and same_change(record, touched[0]):
            continue
        else:
            raise Unclear("base")
    return records, whole
