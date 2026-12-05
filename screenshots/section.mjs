// The section of the pull request description that shows the pictures of the
// last run. It sits between two markers, so a later run replaces it and leaves
// the rest of the description as it is.

/** @typedef {import("./plan.mjs").ScreenshotPlan} ScreenshotPlan */
/** @typedef {import("./plan.mjs").Shot} Shot */

export const SECTION_START = "<!-- screenshots:start -->";
export const SECTION_END = "<!-- screenshots:end -->";

// Up to this many pictures are shown in the open; more are folded per story or
// route, so the description does not open with a wall of pictures.
const MAX_OPEN_SHOTS = 4;

const escapeHtml = (/** @type {string} */ text) =>
  text
    .replaceAll("&", "&amp;")
    .replaceAll("<", "&lt;")
    .replaceAll(">", "&gt;")
    .replaceAll('"', "&quot;");

const getSize = (/** @type {Shot} */ shot) =>
  `${shot.viewport.width}x${shot.viewport.height}`;

const getTitle = (/** @type {Shot} */ shot) =>
  `${shot.kind === "story" ? "Story" : "Route"} <code>${escapeHtml(shot.target)}</code>`;

/** @param {Shot[]} shots */
const groupByTarget = (shots) => {
  /** @type {Map<string, Shot[]>} */
  const groups = new Map();

  for (const shot of shots) {
    const key = `${shot.kind}:${shot.target}`;

    groups.set(key, [...(groups.get(key) ?? []), shot]);
  }

  return [...groups.values()];
};

/**
 * @param {Shot[]} shots
 * @param {string} assetsUrl
 */
const createPictures = (shots, assetsUrl) =>
  shots
    .map(
      (shot) =>
        `${getSize(shot)}\n\n<img src="${escapeHtml(assetsUrl)}/${encodeURIComponent(shot.fileName)}?raw=true" alt="${escapeHtml(shot.target)} at ${getSize(shot)}">`,
    )
    .join("\n\n");

/**
 * @param {Shot[]} shots
 * @param {string} assetsUrl
 * @param {boolean} isFolded
 */
const createGroup = (shots, assetsUrl, isFolded) => {
  const pictures = createPictures(shots, assetsUrl);

  if (!isFolded) return `**${getTitle(shots[0])}**\n\n${pictures}`;

  const sizes = shots.map(getSize).join(", ");

  return `<details><summary>${getTitle(shots[0])} - ${sizes}</summary>\n\n${pictures}\n\n</details>`;
};

/**
 * @param {ScreenshotPlan} plan a plan that passed validatePlan
 * @param {{ repositoryUrl: string, assetsUrl: string, runUrl: string }} context
 *   assetsUrl: the folder of the pictures, by the commit that added them
 */
export const createSection = (plan, context) => {
  const commit = `[\`${plan.takenOn.slice(0, 7)}\`](${context.repositoryUrl}/commit/${plan.takenOn})`;
  const source =
    plan.source === "changed-files"
      ? " The stories are those of the folders this pull request changes; a fenced `screenshots` block in this description names others."
      : "";
  const lines = [
    SECTION_START,
    "## Screenshots",
    "",
    `Taken on ${commit} by [the screenshots workflow](${context.runUrl}) in Chromium, with reduced motion. Every run replaces this section.${source}`,
  ];

  if (plan.shots.length === 0) {
    lines.push(
      "",
      "Nothing to capture: no story or route is named, and no story sits in the folders this pull request changes.",
    );
  } else {
    const isFolded = plan.shots.length > MAX_OPEN_SHOTS;

    for (const group of groupByTarget(plan.shots)) {
      lines.push("", createGroup(group, context.assetsUrl, isFolded));
    }
  }

  return [...lines, SECTION_END].join("\n");
};

/**
 * Puts the section in place of the previous one, or at the end of the
 * description when there is none yet.
 *
 * @param {string} body
 * @param {string} section
 */
export const replaceSection = (body, section) => {
  const start = body.indexOf(SECTION_START);
  const end = start < 0 ? -1 : body.indexOf(SECTION_END, start);

  if (end < 0) {
    const rest = body.trimEnd();

    return rest === "" ? `${section}\n` : `${rest}\n\n${section}\n`;
  }

  return `${body.slice(0, start)}${section}${body.slice(end + SECTION_END.length)}`;
};
