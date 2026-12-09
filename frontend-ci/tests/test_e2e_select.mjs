// Tests of e2e-select.mjs: the globs, the map, the decision for a list of
// changed files and the base of each event, with real Git repositories.
// Run: node --test frontend-ci/tests/
import assert from "node:assert/strict";
import { execFileSync } from "node:child_process";
import { mkdirSync, mkdtempSync, rmSync, writeFileSync } from "node:fs";
import { tmpdir } from "node:os";
import { dirname, join } from "node:path";
import { after, test } from "node:test";

import { findBase, globToRegExp, parseMap, plan, select } from "../e2e-select.mjs";

const MAP = {
  rules: [
    { match: ["**/*.test.ts", "**/*.test.tsx", "**/*.md"], run: [] },
    { match: ["e2e/*/*.spec.ts"], run: "self" },
    { match: ["e2e/**"], run: "all" },
    { match: ["src/components/shared/**", "package.json"], run: "all" },
    { match: ["src/components/home/**"], run: ["e2e/home/", "e2e/seo/"] },
    { match: ["src/components/results/**"], run: ["e2e/results/", "e2e/home/"] },
    { match: ["src/pages/quizzes.$quizSlug_.share*"], run: [] },
  ],
};
const rules = parseMap(JSON.stringify(MAP));

test("globs: * stays in a folder, ** crosses folders, ** / may match none", () => {
  assert.ok(globToRegExp("e2e/*/*.spec.ts").test("e2e/home/a.spec.ts"));
  assert.ok(!globToRegExp("e2e/*/*.spec.ts").test("e2e/home/deep/a.spec.ts"));
  assert.ok(globToRegExp("**/*.test.ts").test("a.test.ts"));
  assert.ok(globToRegExp("**/*.test.ts").test("src/a/b.test.ts"));
  assert.ok(!globToRegExp("**/*.test.ts").test("src/a/b.test.tsx"));
  assert.ok(globToRegExp("src/pages/**").test("src/pages/a/b.tsx"));
  assert.ok(globToRegExp("a?.ts").test("ab.ts"));
  assert.ok(!globToRegExp("a?.ts").test("a/.ts"));
});

test("globs: dots, dollar signs and brackets are literal", () => {
  assert.ok(!globToRegExp("vite.config.ts").test("viteXconfig.ts"));
  assert.ok(globToRegExp("src/pages/quizzes.$quizSlug_.share[.png].ts").test("src/pages/quizzes.$quizSlug_.share[.png].ts"));
  assert.ok(globToRegExp("src/pages/a.$id.tsx").test("src/pages/a.$id.tsx"));
});

test("a spec file runs itself, its helper runs everything", () => {
  assert.deepEqual(select(["e2e/home/home-page.spec.ts"], rules), {
    mode: "affected",
    reason: "changes",
    targets: ["e2e/home/home-page.spec.ts"],
  });
  assert.equal(select(["e2e/home/mockHome.ts"], rules).mode, "full");
});

test("an area maps to its folders, the targets are unique and sorted", () => {
  const result = select(["src/components/results/AxisRow/AxisRow.tsx", "src/components/home/HomeHero/HomeHero.tsx"], rules);
  assert.deepEqual(result.targets, ["e2e/home/", "e2e/results/", "e2e/seo/"]);
  assert.equal(result.mode, "affected");
});

test("one shared file makes the whole suite run, and the reason names it", () => {
  const result = select(["src/components/home/HomeHero/HomeHero.tsx", "package.json"], rules);
  assert.equal(result.mode, "full");
  assert.match(result.reason, /package\.json is shared/);
});

test("a file no rule knows runs the whole suite", () => {
  const result = select(["src/utils/new-area/thing.ts"], rules);
  assert.equal(result.mode, "full");
  assert.match(result.reason, /no rule for src\/utils\/new-area\/thing\.ts/);
});

test("only files that no spec sees: nothing runs", () => {
  assert.equal(select(["README.md", "src/components/home/HomeHero/HomeHero.test.tsx"], rules).mode, "none");
  assert.equal(select(["src/pages/quizzes.$quizSlug_.share[.png].ts"], rules).mode, "none");
  assert.equal(select([], rules).mode, "none");
});

test("a file that is ignored does not hide one that is not", () => {
  const result = select(["README.md", "src/components/home/HomeHero/HomeHero.tsx"], rules);
  assert.deepEqual(result.targets, ["e2e/home/", "e2e/seo/"]);
});

test("a file name with line breaks never reaches the reason raw", () => {
  const result = select(["src/x\nmode=none.ts"], rules);
  assert.equal(result.mode, "full");
  assert.ok(!result.reason.includes("\n"));
});

test("the first rule that matches decides", () => {
  const ordered = parseMap(
    JSON.stringify({ rules: [{ match: ["src/a/**"], run: ["e2e/a/"] }, { match: ["src/**"], run: "all" }] }),
  );
  assert.equal(select(["src/a/x.ts"], ordered).mode, "affected");
  assert.equal(select(["src/b/x.ts"], ordered).mode, "full");
});

test("a bad map is refused", () => {
  const bad = (map, pattern) => assert.throws(() => parseMap(typeof map === "string" ? map : JSON.stringify(map)), pattern);
  bad("{", /not valid JSON/);
  bad({}, /"rules" list/);
  bad({ rules: [{ match: [], run: [] }] }, /non-empty "match"/);
  bad({ rules: [{ match: ["a"], run: "some" }] }, /"all", "self" or a list/);
  bad({ rules: [{ match: ["/etc/**"], run: [] }] }, /not an allowed glob/);
  bad({ rules: [{ match: ["../a"], run: [] }] }, /not an allowed glob/);
  bad({ rules: [{ match: ["a;b"], run: [] }] }, /not an allowed glob/);
  bad({ rules: [{ match: ["a"], run: ["--grep"] }] }, /not an allowed spec path/);
  bad({ rules: [{ match: ["a"], run: ["e2e/../x"] }] }, /not an allowed spec path/);
  bad({ rules: [{ match: ["a"], run: ["a b"] }] }, /not an allowed spec path/);
});

test("the base of each event", () => {
  const ok = (args) => (args[0] === "merge-base" ? "abc\n" : args[0] === "rev-parse" && args[1] === "HEAD^1" ? "def\n" : "");
  assert.deepEqual(findBase({ eventName: "pull_request" }, ok), { base: "def" });
  assert.match(
    findBase({ eventName: "pull_request" }, () => {
      throw new Error("no second parent");
    }).reason,
    /not a merge commit/,
  );
  assert.deepEqual(findBase({ eventName: "workflow_dispatch", refName: "feat/x", defaultBranch: "main" }, ok), { base: "abc" });
  assert.match(findBase({ eventName: "workflow_dispatch", refName: "main", defaultBranch: "main" }, ok).reason, /default branch/);
  assert.match(findBase({ eventName: "workflow_dispatch", refName: "x", defaultBranch: "ma in" }, ok).reason, /unknown/);
  assert.match(findBase({ eventName: "push" }, ok).reason, /event is push/);
  assert.match(findBase({ eventName: "schedule" }, ok).reason, /event is schedule/);
});

// Real repositories: a base branch, a merge commit like the one GitHub checks
// out for a pull request, and a branch run by hand.
const root = mkdtempSync(join(tmpdir(), "e2e-select-"));
after(() => rmSync(root, { recursive: true, force: true }));
const git = (cwd, ...args) =>
  execFileSync("git", ["-c", "user.name=t", "-c", "user.email=t@example.com", "-c", "commit.gpgsign=false", ...args], {
    cwd,
    encoding: "utf8",
  });
const write = (cwd, file, text) => {
  mkdirSync(dirname(join(cwd, file)), { recursive: true });
  writeFileSync(join(cwd, file), text);
};
const commit = (cwd, message, files) => {
  for (const [file, text] of Object.entries(files)) write(cwd, file, text);
  git(cwd, "add", "-A");
  git(cwd, "commit", "-m", message);
};

function repository(name) {
  const cwd = join(root, name);
  mkdirSync(cwd);
  git(cwd, "init", "-b", "main");
  commit(cwd, "base", {
    "e2e/affected.json": JSON.stringify(MAP),
    "src/components/home/HomeHero.tsx": "1",
    "src/components/results/AxisRow.tsx": "1",
    "README.md": "1",
  });
  git(cwd, "branch", "origin/main"); // stands for the remote branch
  return cwd;
}

const inRepo = (cwd, env) => {
  const before = process.cwd();
  process.chdir(cwd);
  try {
    return plan({ AFFECTED_MAP: "e2e/affected.json", ...env });
  } finally {
    process.chdir(before);
  }
};

test("a pull request: only what the merge commit changes against its base", () => {
  const cwd = repository("pr");
  git(cwd, "checkout", "-b", "feature");
  commit(cwd, "change", { "src/components/home/HomeHero.tsx": "2" });
  git(cwd, "checkout", "main");
  // The base moves on with a change the pull request knows nothing about.
  commit(cwd, "later", { "src/components/results/AxisRow.tsx": "2" });
  git(cwd, "checkout", "-b", "merge-ref");
  git(cwd, "merge", "--no-ff", "-m", "merge", "feature");
  assert.deepEqual(inRepo(cwd, { EVENT_NAME: "pull_request" }), {
    mode: "affected",
    reason: "changes",
    targets: ["e2e/home/", "e2e/seo/"],
  });
});

test("a pull request that changes only docs runs nothing", () => {
  const cwd = repository("docs");
  git(cwd, "checkout", "-b", "feature");
  commit(cwd, "docs", { "README.md": "2" });
  git(cwd, "checkout", "main");
  commit(cwd, "later", { "src/components/results/AxisRow.tsx": "2" });
  git(cwd, "checkout", "-b", "merge-ref");
  git(cwd, "merge", "--no-ff", "-m", "merge", "feature");
  assert.equal(inRepo(cwd, { EVENT_NAME: "pull_request" }).mode, "none");
});

test("a rename counts as the change of both paths", () => {
  const cwd = repository("rename");
  git(cwd, "checkout", "-b", "feature");
  git(cwd, "mv", "src/components/results/AxisRow.tsx", "src/components/home/AxisRow.tsx");
  git(cwd, "commit", "-m", "move");
  git(cwd, "checkout", "main");
  commit(cwd, "later", { "README.md": "2" });
  git(cwd, "checkout", "-b", "merge-ref");
  git(cwd, "merge", "--no-ff", "-m", "merge", "feature");
  assert.deepEqual(inRepo(cwd, { EVENT_NAME: "pull_request" }).targets, ["e2e/home/", "e2e/results/", "e2e/seo/"]);
});

test("a run by hand on a branch compares with the default branch", () => {
  const cwd = repository("dispatch");
  git(cwd, "checkout", "-b", "feature");
  commit(cwd, "change", { "src/components/results/AxisRow.tsx": "2" });
  const env = { EVENT_NAME: "workflow_dispatch", REF_NAME: "feature", DEFAULT_BRANCH: "main" };
  // origin/main is the branch of the same name in this repository.
  git(cwd, "update-ref", "refs/remotes/origin/main", "main");
  assert.deepEqual(inRepo(cwd, env).targets, ["e2e/home/", "e2e/results/"]);
  assert.match(inRepo(cwd, { ...env, REF_NAME: "main" }).reason, /default branch/);
});

test("a push, a schedule and a missing map run the whole suite", () => {
  const cwd = repository("others");
  assert.equal(inRepo(cwd, { EVENT_NAME: "push" }).mode, "full");
  assert.equal(inRepo(cwd, { EVENT_NAME: "schedule" }).mode, "full");
  assert.equal(inRepo(cwd, { EVENT_NAME: "pull_request", AFFECTED_MAP: "" }).reason, "no map");
});

test("an unreadable map is an error, not a silent full run", () => {
  const cwd = repository("broken");
  git(cwd, "checkout", "-b", "feature");
  commit(cwd, "change", { "README.md": "2" });
  git(cwd, "checkout", "main");
  commit(cwd, "later", { "src/components/results/AxisRow.tsx": "2" });
  git(cwd, "checkout", "-b", "merge-ref");
  git(cwd, "merge", "--no-ff", "-m", "merge", "feature");
  assert.throws(() => inRepo(cwd, { EVENT_NAME: "pull_request", AFFECTED_MAP: "e2e/missing.json" }), /ENOENT/);
});
