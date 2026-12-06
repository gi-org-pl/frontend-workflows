"""Shared test helpers: import paths and a fake of context/github.py."""

import os
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
for sub in ("", "context", "review"):
    path = os.path.join(ROOT, sub)
    if path not in sys.path:
        sys.path.insert(0, path)

import github  # noqa: E402

GitHubError = github.GitHubError


class FakeGitHub:
    """Answers api()/raw() from ROUTES: {path or path prefix: value}. A value
    that is an Exception is raised; a missing route raises GitHubError. For
    "graphql", the edit history of the Pre-check comment (context/stored.py)
    is answered with EDITS (the workflow's own edits by default) unless a
    route names it ("graphql edits"); other queries go to the "graphql"
    route."""

    def __init__(self, routes, raw=None):
        self.routes = routes
        self.raws = raw or {}
        self.calls = []

    def _find(self, table, path):
        if path in table:
            return table[path]
        for key, value in table.items():
            if key.endswith("*") and path.startswith(key[:-1]):
                return value
        raise GitHubError("no route for " + path)

    def api(self, path, paginate=False, fields=None):
        self.calls.append(path)
        if path == "graphql" and "userContentEdits" in (fields or {}).get("query", ""):
            value = self.routes.get("graphql edits", edits())
            if isinstance(value, Exception):
                raise value
            return value
        value = self._find(self.routes, path)
        if isinstance(value, Exception):
            raise value
        return value

    def raw(self, path):
        self.calls.append("raw " + path)
        value = self._find(self.raws, path)
        if isinstance(value, Exception):
            raise value
        return value if isinstance(value, bytes) else value.encode("utf-8")


WORKFLOW = {"__typename": "Bot", "login": "github-actions"}


def edits(*editors, deleted=False, more=False):
    """The GraphQL answer for the edit history of the Pre-check comment: by
    default written and edited by the workflow only."""
    editors = editors or (WORKFLOW,)
    return {"data": {"node": {
        "author": WORKFLOW, "lastEditedAt": "2026-12-06T00:00:00Z", "editor": editors[0],
        "userContentEdits": {"pageInfo": {"hasNextPage": more, "endCursor": "c1" if more else None},
                             "nodes": [{"deletedAt": "2026-12-06T00:00:00Z" if deleted else None, "editor": e}
                                       for e in editors]}}}}
