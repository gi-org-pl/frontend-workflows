#!/usr/bin/env node
// Which e2e specs a pull request needs: the changed files of the pull request
// matched against a map of the caller (e2e_affected_map), each file leading to
// the spec folders or files that exercise it, to the whole suite, or to
// nothing. Prints mode=, reason= and targets= for $GITHUB_OUTPUT:
//   full      the whole suite (a push, a schedule, a shared file, a file the
//             map does not know, or no way to tell what changed)
//   affected  only the spec paths in targets (space-separated)
//   none      nothing a spec can see changed; the suite is skipped and passes
//
// Runs in the plan job, which has no secret: Git and the map are the only
// inputs. The map is data (JSON), never code of the pull request. Every
// target is checked here and again by ci.sh e2e before it reaches a command.
//
// The map is {"rules": [{"match": [globs], "run": "all" | "self" | [targets]}]}:
// the first rule that matches a file decides, and a file no rule matches runs
// the whole suite, so a new area is never skipped by accident. A glob is
// relative to the working directory: * stays within a folder, ** crosses
// folders, ? is one character; nothing else is special. "self" runs the
// changed file itself (for the spec files) and a list of targets is spec paths
// relative to the working directory, such as "e2e/home/"; [] changes nothing
// the specs see.
//
// Environment: EVENT_NAME, REF_NAME, DEFAULT_BRANCH, AFFECTED_MAP (a path
// relative to the working directory; empty: the whole suite).
import { execFileSync } from "node:child_process";
import { readFileSync } from "node:fs";
import { pathToFileURL } from "node:url";

// A spec path that is safe to pass on: starts with a letter, a digit or a dot,
// no spaces, quotes or shell syntax, and never leaves the working directory.
const TARGET = /^[A-Za-z0-9._][A-Za-z0-9@%+=,./_-]*$/;
const GLOB = /^[A-Za-z0-9@%+=,._*?/\][$~-]+$/;
const BRANCH = /^[A-Za-z0-9._/-]+$/;
const MAX_REASON = 160;

// The glob as a regular expression over the whole path.
export function globToRegExp(glob) {
  let source = "";
  for (let i = 0; i < glob.length; i++) {
    const c = glob[i];
    if (c === "*") {
      if (glob[i + 1] === "*") {
        i++;
        // "**/" matches any number of folders, including none.
        if (glob[i + 1] === "/") {
          i++;
          source += "(?:.*/)?";
        } else {
          source += ".*";
        }
      } else {
        source += "[^/]*";
      }
    } else if (c === "?") {
      source += "[^/]";
    } else {
      source += c.replace(/[.+^${}()|[\]\\=,%@$~-]/g, "\\$&");
    }
  }
  return new RegExp(`^${source}$`);
}

// Checks the map and compiles its globs.
export function parseMap(text) {
  let map;
  try {
    map = JSON.parse(text);
  } catch (error) {
    throw new Error(`the map is not valid JSON: ${error.message}`);
  }
  if (!map || !Array.isArray(map.rules)) throw new Error('the map needs a "rules" list');
  return map.rules.map((rule, index) => {
    const where = `rule ${index + 1}`;
    if (!rule || !Array.isArray(rule.match) || rule.match.length === 0) {
      throw new Error(`${where} needs a non-empty "match" list`);
    }
    for (const glob of rule.match) {
      if (typeof glob !== "string" || !GLOB.test(glob) || glob.startsWith("/") || `/${glob}/`.includes("/../")) {
        throw new Error(`${where}: '${glob}' is not an allowed glob`);
      }
    }
    const { run } = rule;
    if (run !== "all" && run !== "self" && !Array.isArray(run)) {
      throw new Error(`${where}: "run" is "all", "self" or a list of spec paths`);
    }
    if (Array.isArray(run)) {
      for (const target of run) {
        if (typeof target !== "string" || !TARGET.test(target) || `/${target}/`.includes("/../")) {
          throw new Error(`${where}: '${target}' is not an allowed spec path`);
        }
      }
    }
    return { matchers: rule.match.map(globToRegExp), run };
  });
}

// What a text from a pull request may carry into an output line.
const plain = (text) => {
  const clean = String(text).replace(/[^A-Za-z0-9@%+=,._/ $~[\]-]/g, "?");
  return clean.length > MAX_REASON ? `${clean.slice(0, MAX_REASON)}...` : clean;
};

// The decision for the changed files (paths relative to the working
// directory) under the compiled rules.
export function select(changed, rules) {
  if (changed.length === 0) return { mode: "none", reason: "no changed files", targets: [] };
  const targets = new Set();
  for (const file of changed) {
    const rule = rules.find((candidate) => candidate.matchers.some((matcher) => matcher.test(file)));
    if (!rule) return { mode: "full", reason: `no rule for ${plain(file)}`, targets: [] };
    if (rule.run === "all") return { mode: "full", reason: `${plain(file)} is shared`, targets: [] };
    if (rule.run === "self") {
      if (!TARGET.test(file) || `/${file}/`.includes("/../")) {
        return { mode: "full", reason: `${plain(file)} cannot be run alone`, targets: [] };
      }
      targets.add(file);
    } else {
      for (const target of rule.run) targets.add(target);
    }
  }
  if (targets.size === 0) return { mode: "none", reason: "no spec sees the changes", targets: [] };
  return { mode: "affected", reason: "changes", targets: [...targets].sort() };
}

const git = (args) => execFileSync("git", args, { encoding: "utf8", stdio: ["ignore", "pipe", "pipe"] });

// The commit the changes are measured from, or why there is none. A pull
// request is checked out as its merge commit, whose first parent is the base
// branch. A run by hand on a branch compares with the merge base of the
// default branch, which the checkout of that run fetched in full.
export function findBase({ eventName, refName, defaultBranch }, run = git) {
  if (eventName === "pull_request") {
    try {
      run(["rev-parse", "--verify", "--quiet", "HEAD^2^{commit}"]);
      return { base: run(["rev-parse", "HEAD^1"]).trim() };
    } catch {
      return { reason: "the checkout is not a merge commit" };
    }
  }
  if (eventName === "workflow_dispatch") {
    if (!BRANCH.test(defaultBranch ?? "")) return { reason: "the default branch is unknown" };
    if (refName === defaultBranch) return { reason: "run on the default branch" };
    try {
      return { base: run(["merge-base", `origin/${defaultBranch}`, "HEAD"]).trim() };
    } catch {
      return { reason: `no merge base with origin/${defaultBranch}` };
    }
  }
  return { reason: `the event is ${plain(eventName ?? "unknown")}` };
}

export function changedFiles(base, run = git) {
  // --no-renames lists the old path of a rename too; -z keeps odd names whole.
  const out = run(["diff", "--name-only", "--no-renames", "--relative", "-z", base, "HEAD"]);
  return out.split("\0").filter(Boolean);
}

export function plan(env, readMap = (path) => readFileSync(path, "utf8"), run = git) {
  if (!env.AFFECTED_MAP) return { mode: "full", reason: "no map", targets: [] };
  const found = findBase(
    { eventName: env.EVENT_NAME, refName: env.REF_NAME, defaultBranch: env.DEFAULT_BRANCH },
    run,
  );
  if (!found.base) return { mode: "full", reason: found.reason, targets: [] };
  return select(changedFiles(found.base, run), parseMap(readMap(env.AFFECTED_MAP)));
}

const isMain = process.argv[1] && import.meta.url === pathToFileURL(process.argv[1]).href;
if (isMain) {
  try {
    const result = plan(process.env);
    console.log(`mode=${result.mode}`);
    console.log(`reason=${result.reason}`);
    console.log(`targets=${result.targets.join(" ")}`);
  } catch (error) {
    console.error(`::error title=frontend-ci::e2e_affected_map: ${plain(error.message)}`);
    process.exit(1);
  }
}
