#!/usr/bin/env node
// The coverage comment of frontend-ci.yml: the totals of a clover.xml or
// lcov.info file and the way the unit tests ran (the affected tests, the full
// suite, the full suite in shards), posted on the pull request in place of
// the comment of the previous run.
//
// Runs in a job with pull-requests: write and no code of the pull request; it
// reads only the coverage file the unit job uploaded and the outputs of the
// unit plan, and never puts text from the pull request into the comment.
//
// Environment: GITHUB_TOKEN, GITHUB_API_URL, GITHUB_REPOSITORY, PR_NUMBER,
// HEAD_SHA, COVERAGE_FILE, MODE (affected, full, shards), REASON, BASE,
// COUNT.
import { readFileSync } from "node:fs";
import { pathToFileURL } from "node:url";

export const MARKER = "<!-- frontend-ci:coverage -->";
// The heading of the comments that kcjpop/coverage-comments posted before
// this script; they are removed with the comments of this script.
const LEGACY_HEADING = "### Coverage Report";
const BOT = "github-actions[bot]";

const attributes = (tag) => {
  const result = {};
  for (const [, name, value] of tag.matchAll(/([A-Za-z]+)="([^"]*)"/g)) {
    result[name] = Number(value);
  }
  return result;
};

// The project totals of a clover report: the first <metrics> inside <project>.
export function parseClover(xml) {
  const project = xml.indexOf("<project");
  const tag = project === -1 ? null : xml.slice(project).match(/<metrics\b[^>]*>/);
  if (!tag) throw new Error("no project metrics in the clover report");
  const m = attributes(tag[0]);
  return [
    { name: "Statements", hit: m.coveredstatements ?? 0, total: m.statements ?? 0 },
    { name: "Branches", hit: m.coveredconditionals ?? 0, total: m.conditionals ?? 0 },
    { name: "Functions", hit: m.coveredmethods ?? 0, total: m.methods ?? 0 },
  ];
}

// The totals of an lcov report: the sums of every file's LH/LF, BRH/BRF and
// FNH/FNF lines.
export function parseLcov(text) {
  const sums = { LF: 0, LH: 0, BRF: 0, BRH: 0, FNF: 0, FNH: 0 };
  for (const line of text.split(/\r?\n/)) {
    const match = line.match(/^(LF|LH|BRF|BRH|FNF|FNH):(\d+)$/);
    if (match) sums[match[1]] += Number(match[2]);
  }
  return [
    { name: "Lines", hit: sums.LH, total: sums.LF },
    { name: "Branches", hit: sums.BRH, total: sums.BRF },
    { name: "Functions", hit: sums.FNH, total: sums.FNF },
  ];
}

export function parseCoverage(file, content) {
  if (file.endsWith("clover.xml")) return parseClover(content);
  if (file.endsWith("lcov.info")) return parseLcov(content);
  throw new Error("the coverage file must be clover.xml or lcov.info");
}

const percent = (hit, total) => (total === 0 ? "-" : `${((100 * hit) / total).toFixed(2)} %`);
const short = (sha) => (/^[0-9a-f]{40,64}$/.test(sha ?? "") ? sha.slice(0, 7) : null);

// One sentence on what ran and why; built only from the plan's fixed values.
export function describeRun({ mode, reason, base, count }) {
  if (mode === "affected") {
    const since = short(base) ? ` (the changes since \`${short(base)}\`)` : "";
    return (
      "**Affected tests only**: the unit tests of the files this pull request changes and of the code that " +
      `imports them; the coverage is of the changed files only${since}.`
    );
  }
  const suite = mode === "shards" ? `**Full suite** in ${Number(count)} shards` : "**Full suite**";
  const why = {
    setup: "the pull request changes the shared test setup (`unit_full_suite_paths`)",
    "no-merge-commit": "the checkout is not the merge commit of the pull request",
    "no-affected-script": "no `unit_affected_script` is set",
    event: "not a pull request",
  }[reason];
  return why ? `${suite}: ${why}.` : `${suite}.`;
}

export function commentBody({ totals, run, headSha }) {
  const rows = totals.map((t) => `| ${t.name} | \`${t.hit} / ${t.total}\` | ${percent(t.hit, t.total)} |`);
  const empty = totals.every((t) => t.total === 0)
    ? ["", "No changed source file was loaded by a test, so there is nothing to measure."]
    : [];
  const commit = short(headSha) ? ["", `Commit ${short(headSha)}.`] : [];
  return [
    MARKER,
    LEGACY_HEADING,
    "",
    describeRun(run),
    "",
    "| | Covered / Total | Coverage |",
    "| --- | --- | --- |",
    ...rows,
    ...empty,
    ...commit,
    "",
  ].join("\n");
}

// The comments of earlier runs: this script's, and those of
// kcjpop/coverage-comments, both written by the workflow token.
export function isEarlierComment(comment) {
  if (comment?.user?.login !== BOT) return false;
  const body = comment.body ?? "";
  return body.startsWith(MARKER) || body.startsWith(LEGACY_HEADING);
}

async function api(method, path, body) {
  const response = await fetch(`${process.env.GITHUB_API_URL || "https://api.github.com"}${path}`, {
    method,
    headers: {
      accept: "application/vnd.github+json",
      authorization: `Bearer ${process.env.GITHUB_TOKEN}`,
      "x-github-api-version": "2022-11-28",
      ...(body ? { "content-type": "application/json" } : {}),
    },
    body: body ? JSON.stringify(body) : undefined,
  });
  if (!response.ok) throw new Error(`${method} ${path}: ${response.status} ${await response.text()}`);
  return response.status === 204 ? null : response.json();
}

async function main() {
  const { GITHUB_REPOSITORY: repo, PR_NUMBER: pr, COVERAGE_FILE: file } = process.env;
  if (!/^[\w.-]+\/[\w.-]+$/.test(repo ?? "")) throw new Error("GITHUB_REPOSITORY is not owner/name");
  if (!/^\d+$/.test(pr ?? "")) throw new Error("PR_NUMBER is not a number");
  const totals = parseCoverage(file, readFileSync(file, "utf8"));
  const body = commentBody({
    totals,
    run: {
      mode: process.env.MODE,
      reason: process.env.REASON,
      base: process.env.BASE,
      count: process.env.COUNT,
    },
    headSha: process.env.HEAD_SHA,
  });

  const earlier = [];
  for (let page = 1; ; page++) {
    const comments = await api("GET", `/repos/${repo}/issues/${pr}/comments?per_page=100&page=${page}`);
    earlier.push(...comments.filter(isEarlierComment));
    if (comments.length < 100) break;
  }
  for (const comment of earlier) {
    await api("DELETE", `/repos/${repo}/issues/comments/${comment.id}`);
  }
  await api("POST", `/repos/${repo}/issues/${pr}/comments`, { body });
  console.log(body);
}

if (import.meta.url === pathToFileURL(process.argv[1] ?? "").href) {
  main().catch((error) => {
    console.error(`::error title=coverage comment::${error.message}`);
    process.exit(1);
  });
}
