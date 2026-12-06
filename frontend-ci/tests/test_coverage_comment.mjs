// Tests of coverage-comment.mjs: the totals it reads and the comment it writes.
// Run: node --test frontend-ci/tests/
import assert from "node:assert/strict";
import { test } from "node:test";

import {
  commentBody,
  describeRun,
  isEarlierComment,
  MARKER,
  parseClover,
  parseCoverage,
  parseLcov,
} from "../coverage-comment.mjs";

const CLOVER = `<?xml version="1.0" encoding="UTF-8"?>
<coverage generated="1" clover="3.2.0">
  <project timestamp="1" name="All files">
    <metrics statements="200" coveredstatements="150" conditionals="40" coveredconditionals="10" methods="30" coveredmethods="30" elements="270" coveredelements="190" complexity="0" loc="200" ncloc="200" packages="1" files="2" classes="2"/>
    <file name="a.ts" path="/w/a.ts">
      <metrics statements="1" coveredstatements="0" conditionals="0" coveredconditionals="0" methods="0" coveredmethods="0"/>
    </file>
  </project>
</coverage>`;

const LCOV = ["TN:", "SF:a.ts", "FNF:2", "FNH:1", "LF:10", "LH:5", "BRF:4", "BRH:4", "end_of_record",
  "SF:b.ts", "FNF:0", "FNH:0", "LF:10", "LH:10", "end_of_record", ""].join("\n");

test("clover: the project totals, not those of a file", () => {
  assert.deepEqual(parseClover(CLOVER), [
    { name: "Statements", hit: 150, total: 200 },
    { name: "Branches", hit: 10, total: 40 },
    { name: "Functions", hit: 30, total: 30 },
  ]);
});

test("clover without a project is refused", () => {
  assert.throws(() => parseClover("<coverage/>"), /no project metrics/);
});

test("lcov: the sums of every file", () => {
  assert.deepEqual(parseLcov(LCOV), [
    { name: "Lines", hit: 15, total: 20 },
    { name: "Branches", hit: 4, total: 4 },
    { name: "Functions", hit: 1, total: 2 },
  ]);
});

test("the format follows the file name", () => {
  assert.equal(parseCoverage("coverage/lcov.info", LCOV)[0].name, "Lines");
  assert.throws(() => parseCoverage("coverage/coverage-final.json", "{}"), /clover.xml or lcov.info/);
});

test("each mode says what ran", () => {
  const base = "0123456789abcdef0123456789abcdef01234567";
  assert.match(describeRun({ mode: "affected", reason: "changes", base }), /^\*\*Affected tests only\*\*.*`0123456`/);
  assert.equal(
    describeRun({ mode: "shards", reason: "setup", count: "4" }),
    "**Full suite** in 4 shards: the pull request changes the shared test setup (`unit_full_suite_paths`).",
  );
  assert.equal(describeRun({ mode: "full", reason: "no-affected-script" }), "**Full suite**: no `unit_affected_script` is set.");
  assert.equal(describeRun({ mode: "full", reason: "something else" }), "**Full suite**.");
});

test("the base is shown only when it is a commit id", () => {
  assert.doesNotMatch(describeRun({ mode: "affected", base: "@everyone" }), /everyone/);
});

test("the comment: marker, heading, mode, table and commit", () => {
  const body = commentBody({
    totals: parseClover(CLOVER),
    run: { mode: "full", reason: "event" },
    headSha: "abcdef0123456789abcdef0123456789abcdef01",
  });
  assert.ok(body.startsWith(`${MARKER}\n### Coverage Report\n`));
  assert.match(body, /\| Statements \| `150 \/ 200` \| 75\.00 % \|/);
  assert.match(body, /\| Functions \| `30 \/ 30` \| 100\.00 % \|/);
  assert.match(body, /Commit abcdef0\./);
  assert.doesNotMatch(body, /nothing to measure/);
});

test("an affected run without measured files says so", () => {
  const body = commentBody({
    totals: [{ name: "Statements", hit: 0, total: 0 }],
    run: { mode: "affected" },
  });
  assert.match(body, /\| Statements \| `0 \/ 0` \| - \|/);
  assert.match(body, /nothing to measure/);
});

test("earlier comments: only the workflow's own coverage comments", () => {
  const bot = { login: "github-actions[bot]" };
  assert.equal(isEarlierComment({ user: bot, body: `${MARKER}\n### Coverage Report` }), true);
  assert.equal(isEarlierComment({ user: bot, body: "### Coverage Report\n\nCoverage after merging" }), true);
  assert.equal(isEarlierComment({ user: bot, body: "Pre-check" }), false);
  assert.equal(isEarlierComment({ user: { login: "someone" }, body: MARKER }), false);
  assert.equal(isEarlierComment({ user: null, body: MARKER }), false);
});
