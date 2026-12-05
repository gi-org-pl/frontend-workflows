import { isRoute, isStoryId, isStorySource } from "./request.mjs";

// The list of pictures a run takes: every story and route of the request at
// every viewport, each with the address it is opened at and its file name.

/** @typedef {import("./request.mjs").Viewport} Viewport */
/** @typedef {import("./request.mjs").ScreenshotRequest} ScreenshotRequest */

/**
 * @typedef {object} Shot
 * @property {"story" | "route"} kind
 * @property {string} target the story id or the path
 * @property {Viewport} viewport
 * @property {string} url
 * @property {string} fileName
 */

/**
 * @typedef {object} ScreenshotPlan
 * @property {string} takenOn the full commit the pictures are taken on
 * @property {"request" | "changed-files"} source
 * @property {Shot[]} shots
 */

/** @typedef {{ entries: Record<string, { id: string, type: string, importPath: string }> }} StoryIndex */

// Ports inside the capture's own container, away from the usual ones
// (6006 for Storybook, 4173 and 5173 for Vite).
export const STORYBOOK_PORT = 6106;
export const APP_PORT = 4180;
export const STORYBOOK_ORIGIN = `http://127.0.0.1:${STORYBOOK_PORT}`;
export const APP_ORIGIN = `http://127.0.0.1:${APP_PORT}`;

export const MAX_SHOTS = 150;

const COMMIT = /^[0-9a-f]{40}$/;
const FILE_NAME = /^(story|route)-[\p{Ll}\p{N}A-Za-z0-9-]+-\d{3,4}x\d{3,4}\.png$/u;

const getDirectory = (/** @type {string} */ file) =>
  file.slice(0, file.lastIndexOf("/") + 1);

/**
 * The stories of a change: those of a changed story file, and those that sit
 * in the folder of a changed source file, so a fix of a component brings its
 * stories along even when the stories themselves did not change.
 *
 * @param {StoryIndex} index
 * @param {string[]} changedFiles
 */
export const findChangedStories = (index, changedFiles) => {
  const files = new Set(changedFiles);
  const directories = new Set(
    changedFiles.filter(isStorySource).map(getDirectory),
  );

  return Object.values(index.entries)
    .filter((entry) => entry.type === "story")
    .filter((entry) => {
      const file = entry.importPath.replace(/^\.\//, "");

      return files.has(file) || directories.has(getDirectory(file));
    })
    .map((entry) => entry.id);
};

const toSlug = (/** @type {string} */ route) =>
  route.replace(/[^A-Za-z0-9]+/g, "-").replace(/^-|-$/g, "") || "home";

/**
 * One base name per route; two paths that make the same name are told apart
 * by a number.
 *
 * @param {string[]} routes
 */
const getRouteNames = (routes) => {
  /** @type {Map<string, string>} */
  const names = new Map();
  const used = new Set();

  for (const route of routes) {
    const slug = `route-${toSlug(route)}`;
    let name = slug;

    for (let count = 2; used.has(name); count++) name = `${slug}-${count}`;

    used.add(name);
    names.set(route, name);
  }

  return names;
};

/**
 * @param {ScreenshotRequest} request
 * @param {string} takenOn
 * @param {StoryIndex | null} index Storybook's index.json, when Storybook was built
 * @returns {ScreenshotPlan}
 */
export const createPlan = (request, takenOn, index) => {
  if (!COMMIT.test(takenOn)) throw new Error(`"${takenOn}" is not a full commit.`);

  const stories = request.changedFiles
    ? findChangedStories(index ?? { entries: {} }, request.changedFiles)
    : request.stories;

  if (index && !request.changedFiles) {
    const unknown = stories.filter((id) => !(id in index.entries));

    if (unknown.length > 0) {
      throw new Error(`Storybook has no story ${unknown.join(", ")}.`);
    }
  }

  const routeNames = getRouteNames(request.routes);
  const shots = request.viewports.flatMap((viewport) => {
    const size = `${viewport.width}x${viewport.height}`;

    return [
      ...stories.map(
        (id) =>
          /** @type {Shot} */ ({
            kind: "story",
            target: id,
            viewport,
            url: `${STORYBOOK_ORIGIN}/iframe.html?id=${encodeURIComponent(id)}&viewMode=story`,
            fileName: `story-${id}-${size}.png`,
          }),
      ),
      ...request.routes.map(
        (route) =>
          /** @type {Shot} */ ({
            kind: "route",
            target: route,
            viewport,
            url: `${APP_ORIGIN}${route}`,
            fileName: `${routeNames.get(route)}-${size}.png`,
          }),
      ),
    ];
  });

  if (shots.length > MAX_SHOTS) {
    throw new Error(
      `${shots.length} pictures asked for, at most ${MAX_SHOTS}: name fewer stories, routes or viewports.`,
    );
  }

  return {
    takenOn,
    source: request.changedFiles ? "changed-files" : "request",
    shots,
  };
};

const isWidth = (/** @type {unknown} */ value) =>
  Number.isInteger(value) && Number(value) >= 1 && Number(value) <= 9999;

/**
 * Checks a plan read back from an artifact before it is written into a pull
 * request: the job that wrote it ran the code of the pull request, so the
 * publishing job trusts no field of it that it did not check here.
 *
 * @param {unknown} value
 * @returns {ScreenshotPlan}
 */
export const validatePlan = (value) => {
  const plan = /** @type {ScreenshotPlan} */ (value);
  const isValid =
    typeof plan === "object" &&
    plan !== null &&
    COMMIT.test(String(plan.takenOn)) &&
    (plan.source === "request" || plan.source === "changed-files") &&
    Array.isArray(plan.shots) &&
    plan.shots.length <= MAX_SHOTS &&
    plan.shots.every(
      (shot) =>
        (shot.kind === "story"
          ? isStoryId(String(shot.target))
          : shot.kind === "route" && isRoute(String(shot.target))) &&
        isWidth(shot.viewport?.width) &&
        isWidth(shot.viewport?.height) &&
        FILE_NAME.test(String(shot.fileName)),
    );

  if (!isValid) throw new Error("plan.json is not a plan of this workflow.");

  return plan;
};
