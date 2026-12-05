// What a run of frontend-screenshots is asked to capture: the inputs of a run
// started by hand, or the `screenshots` block of the pull request description,
// or - when neither names anything - the stories of the files the pull
// request changes.

/** @typedef {{ width: number, height: number }} Viewport */

/**
 * @typedef {object} ScreenshotRequest
 * @property {string[]} stories story ids, as Storybook builds them from the title and the export
 * @property {string[]} routes app paths, starting with a slash
 * @property {Viewport[]} viewports
 * @property {string[] | null} changedFiles set when the stories are to be found from the changed files
 */

export const DEFAULT_VIEWPORTS = "360,768,1440";

const MIN_WIDTH = 280;
const MAX_WIDTH = 2560;
const MAX_VIEWPORTS = 5;
const MAX_ROUTE_LENGTH = 200;

// Storybook makes an id from lower-case words joined by single hyphens, with
// a double hyphen between the title and the story.
const STORY_ID =
  /^[\p{Ll}\p{N}]+(?:-[\p{Ll}\p{N}]+)*--[\p{Ll}\p{N}]+(?:-[\p{Ll}\p{N}]+)*$/u;

// A path of the app and its query, never another host: no scheme, no `//`.
const ROUTE = /^\/(?!\/)[\w\-.~/%?=&+]*$/;

const BLOCK = /^```screenshots[ \t]*\r?\n([\s\S]*?)^```/m;
const BLOCK_KEYS = new Set(["stories", "routes", "viewports"]);

/** Splits a list written with commas, new lines or both, and drops repeats. */
export const parseList = (/** @type {string} */ text) => [
  ...new Set(
    text
      .split(/[,\n]/)
      .map((item) => item.trim())
      .filter((item) => item !== ""),
  ),
];

/**
 * A phone, a tablet and a desktop screen each get a height of their kind, so a
 * layout that depends on the height of the screen looks as it does there.
 */
export const getViewportHeight = (/** @type {number} */ width) => {
  if (width < 600) return 800;
  if (width < 1200) return 1024;

  return 900;
};

/** @returns {Viewport[]} */
export const parseViewports = (/** @type {string} */ text) => {
  const widths = parseList(text);

  if (widths.length === 0) throw new Error("No viewport width given.");

  if (widths.length > MAX_VIEWPORTS) {
    throw new Error(
      `At most ${MAX_VIEWPORTS} viewport widths, got ${widths.length}.`,
    );
  }

  return widths.map((item) => {
    const width = Number(item);

    if (!/^\d+$/.test(item) || width < MIN_WIDTH || width > MAX_WIDTH) {
      throw new Error(
        `Viewport width "${item}" is not a whole number from ${MIN_WIDTH} to ${MAX_WIDTH}.`,
      );
    }

    return { width, height: getViewportHeight(width) };
  });
};

export const isStoryId = (/** @type {string} */ id) => STORY_ID.test(id);

export const parseStoryIds = (/** @type {string} */ text) =>
  parseList(text).map((id) => {
    if (!isStoryId(id)) {
      throw new Error(
        `"${id}" is not a Storybook story id, e.g. account-accountsetupform--default.`,
      );
    }

    return id;
  });

export const isRoute = (/** @type {string} */ route) =>
  route.length <= MAX_ROUTE_LENGTH && ROUTE.test(route);

export const parseRoutes = (/** @type {string} */ text) =>
  parseList(text).map((route) => {
    if (!isRoute(route)) {
      throw new Error(
        `"${route}" is not a path of the app, e.g. /results/<id> (no host, at most ${MAX_ROUTE_LENGTH} characters).`,
      );
    }

    return route;
  });

/**
 * Reads the fenced `screenshots` block of a pull request description: one
 * `key: value` line per list, a key may repeat, `#` starts a comment line.
 *
 * @returns {{ stories?: string, routes?: string, viewports?: string } | null}
 */
export const parseRequestBlock = (/** @type {string} */ body) => {
  const match = BLOCK.exec(body);

  if (!match) return null;

  /** @type {Record<string, string>} */
  const block = {};

  for (const line of match[1].split(/\r?\n/)) {
    const text = line.trim();

    if (text === "" || text.startsWith("#")) continue;

    const separator = text.indexOf(":");
    const key = text.slice(0, separator).trim();

    if (separator < 0 || !BLOCK_KEYS.has(key)) {
      throw new Error(
        `Line "${text}" of the screenshots block is not "stories:", "routes:" or "viewports:".`,
      );
    }

    const value = text.slice(separator + 1).trim();

    block[key] = block[key] === undefined ? value : `${block[key]},${value}`;
  }

  return block;
};

/**
 * @param {{ stories: string, routes: string, viewports: string, prBody: string | null, changedFiles: string[] }} inputs
 *   prBody is null when the run is not about a pull request
 * @returns {ScreenshotRequest}
 */
export const createRequest = (inputs) => {
  const isNamedInInputs = `${inputs.stories}${inputs.routes}`.trim() !== "";
  const block =
    isNamedInInputs || inputs.prBody === null
      ? null
      : parseRequestBlock(inputs.prBody);
  const named = block ?? inputs;
  const stories = parseStoryIds(named.stories ?? "");
  const routes = parseRoutes(named.routes ?? "");
  const viewports = parseViewports(
    block?.viewports || inputs.viewports || DEFAULT_VIEWPORTS,
  );

  if (stories.length + routes.length > 0) {
    return { stories, routes, viewports, changedFiles: null };
  }

  if (inputs.prBody === null) {
    throw new Error(
      "Nothing to capture: name stories or routes, or the number of a pull request.",
    );
  }

  return { stories, routes, viewports, changedFiles: inputs.changedFiles };
};

/** A source file whose folder may hold stories: not a test. */
export const isStorySource = (/** @type {string} */ file) =>
  !/\.(test|spec)\.[cm]?[jt]sx?$/.test(file) &&
  /\.(mdx|[cm]?[jt]sx?|css)$/.test(file);

/**
 * Whether a Storybook build is needed: for the stories that were named, or to
 * find the stories of the changed source files.
 */
export const needsStorybook = (/** @type {ScreenshotRequest} */ request) =>
  request.stories.length > 0 || (request.changedFiles ?? []).some(isStorySource);
