import { mkdirSync, readFileSync, writeFileSync } from "node:fs";
import path from "node:path";

import { createPlan, validatePlan } from "./plan.mjs";
import { createRequest, needsStorybook } from "./request.mjs";
import { createSection, replaceSection } from "./section.mjs";

// The steps of frontend-screenshots.yml that are neither a build nor the
// capture itself:
//
//   node cli.mjs request   what to capture, from the inputs or the pull request
//   node cli.mjs plan      the list of pictures, once Storybook is built
//   node cli.mjs section   the section of the description, into BODY_FILE
//   node cli.mjs files     the file names of the pictures of plan.json
//
// `request` and `plan` print `name=value` lines for $GITHUB_OUTPUT. The
// files are kept in SCREENSHOTS_DIR; Storybook's build is in STORYBOOK_DIR.

const env = (/** @type {string} */ name) => process.env[name] ?? "";
const outDir = path.resolve(env("SCREENSHOTS_DIR") || "screenshots-out");

const readJson = (/** @type {string} */ file) =>
  JSON.parse(readFileSync(file, "utf8"));

const readGitHub = async (/** @type {string} */ address) => {
  const response = await fetch(`${env("GITHUB_API_URL")}${address}`, {
    headers: {
      accept: "application/vnd.github+json",
      authorization: `Bearer ${env("GH_TOKEN")}`,
    },
  });

  if (!response.ok) {
    throw new Error(`GitHub answered ${response.status} to ${address}.`);
  }

  return response.json();
};

const readPullRequest = async (/** @type {string} */ number) => {
  const repository = env("GITHUB_REPOSITORY");
  const pullRequest = await readGitHub(`/repos/${repository}/pulls/${number}`);
  const branch = env("REF_NAME");

  // A run started by hand captures the branch it was started on, so it may
  // only publish to the pull request of that branch.
  if (
    env("EVENT_NAME") === "workflow_dispatch" &&
    (pullRequest.head.ref !== branch ||
      pullRequest.head.repo?.full_name !== repository)
  ) {
    throw new Error(
      `Pull request ${number} is not the one of branch ${branch}: start the run on its branch.`,
    );
  }

  /** @type {string[]} */
  const changedFiles = [];

  // GitHub lists at most 3000 files of a pull request, 100 per page.
  for (let page = 1; page <= 30; page++) {
    /** @type {{ filename: string }[]} */
    const files = await readGitHub(
      `/repos/${repository}/pulls/${number}/files?per_page=100&page=${page}`,
    );

    changedFiles.push(...files.map((file) => file.filename));

    if (files.length < 100) break;
  }

  return { body: String(pullRequest.body ?? ""), changedFiles };
};

const request = async () => {
  const number = env("PR");

  if (number !== "" && !/^[1-9]\d*$/.test(number)) {
    throw new Error(`"${number}" is not the number of a pull request.`);
  }

  const pullRequest = number === "" ? null : await readPullRequest(number);
  const screenshotRequest = createRequest({
    stories: env("STORIES"),
    routes: env("ROUTES"),
    viewports: env("VIEWPORTS"),
    prBody: pullRequest?.body ?? null,
    changedFiles: pullRequest?.changedFiles ?? [],
  });

  mkdirSync(outDir, { recursive: true });
  writeFileSync(
    path.join(outDir, "request.json"),
    JSON.stringify(screenshotRequest, null, 2),
  );
  console.log(`storybook=${needsStorybook(screenshotRequest)}`);
  console.log(`app=${screenshotRequest.routes.length > 0}`);
};

const plan = () => {
  const screenshotRequest = readJson(path.join(outDir, "request.json"));
  const index = needsStorybook(screenshotRequest)
    ? readJson(path.resolve(env("STORYBOOK_DIR"), "index.json"))
    : null;
  const screenshotPlan = createPlan(screenshotRequest, env("TAKEN_ON"), index);

  writeFileSync(
    path.join(outDir, "plan.json"),
    JSON.stringify(screenshotPlan, null, 2),
  );
  console.log(`shots=${screenshotPlan.shots.length}`);
};

const section = () => {
  const screenshotPlan = validatePlan(readJson(path.join(outDir, "plan.json")));
  const bodyFile = env("BODY_FILE");
  const text = createSection(screenshotPlan, {
    repositoryUrl: `${env("GITHUB_SERVER_URL")}/${env("GITHUB_REPOSITORY")}`,
    assetsUrl: env("ASSETS_URL"),
    runUrl: env("RUN_URL"),
  });

  writeFileSync(bodyFile, replaceSection(readFileSync(bodyFile, "utf8"), text));
};

// The file names of a checked plan, one per line: the publishing job copies
// these and nothing else the artifact may hold.
const files = () => {
  const screenshotPlan = validatePlan(readJson(path.join(outDir, "plan.json")));

  for (const shot of screenshotPlan.shots) console.log(shot.fileName);
};

/** @type {Record<string, () => unknown>} */
const commands = { request, plan, section, files };
const command = commands[process.argv[2] ?? ""];

if (!command) throw new Error("Usage: node cli.mjs request|plan|section|files");

await command();
