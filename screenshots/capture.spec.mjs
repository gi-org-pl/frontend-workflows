import { readFileSync } from "node:fs";
import path from "node:path";
import { pathToFileURL } from "node:url";
import { expect, test } from "@playwright/test";

import { isStoryDone } from "./story.mjs";

// One picture per shot of the plan: the page only, at the size of its
// viewport and as long as its content, once it stands still.

/** @typedef {import("./plan.mjs").Shot} Shot */
/** @typedef {import("@playwright/test").Page} Page */

const env = (/** @type {string} */ name) => process.env[name] ?? "";
const outDir = path.resolve(env("SCREENSHOTS_DIR") || "screenshots-out");

/** @type {import("./plan.mjs").ScreenshotPlan} */
const plan = JSON.parse(readFileSync(path.join(outDir, "plan.json"), "utf8"));

// The caller's module that prepares a page before it is opened - typically
// answering the app's API with test data - as its default export:
// `async (page, shot) => {}`.
/** @type {(page: Page, shot: Shot) => Promise<void>} */
const prepare = env("MOCKS_MODULE")
  ? (await import(pathToFileURL(path.resolve(env("MOCKS_MODULE"))).href)).default
  : async () => {};

// The same moment in every run, so a date on a page never changes a picture.
const FIXED_TIME = new Date("2026-06-01T08:00:00Z");

const PLAY_TIMEOUT_MS = 15_000;

/**
 * Storybook marks the body once the story has rendered, or once it could not.
 * The story's play function runs only after that, so the picture waits for it.
 *
 * @param {Page} page
 * @param {Shot} shot
 */
const waitForStory = async (page, shot) => {
  const body = page.locator("body");

  await expect(body).toHaveClass(/sb-show-(main|errordisplay|nopreview)/);
  await expect(body, `story ${shot.target} did not render`).toHaveClass(
    /sb-show-main/,
  );
  await page.waitForFunction(isStoryDone, undefined, { timeout: PLAY_TIMEOUT_MS });
};

for (const shot of plan.shots) {
  test(shot.fileName, async ({ page }) => {
    await page.setViewportSize(shot.viewport);
    await page.clock.setFixedTime(FIXED_TIME);
    await prepare(page, shot);
    await page.goto(shot.url);

    if (shot.kind === "story") await waitForStory(page, shot);

    await page.waitForLoadState("networkidle");
    await page.evaluate(async () => {
      await document.fonts.ready;
    });
    await page.screenshot({
      path: path.join(outDir, "shots", shot.fileName),
      fullPage: true,
      animations: "disabled",
      caret: "hide",
      scale: "css",
    });
  });
}
