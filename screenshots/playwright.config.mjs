import { readFileSync } from "node:fs";
import path from "node:path";
import { defineConfig, devices } from "@playwright/test";

import { APP_ORIGIN, APP_PORT, STORYBOOK_ORIGIN, STORYBOOK_PORT } from "./plan.mjs";

// Takes the pictures of SCREENSHOTS_DIR/plan.json from builds that are already
// there: STORYBOOK_DIR for stories, APP_DIR for routes, with WORKERS pages at
// a time. It runs with the caller's @playwright/test, from a checkout of this
// folder inside the caller's workspace.

const env = (/** @type {string} */ name) => process.env[name] ?? "";
const outDir = path.resolve(env("SCREENSHOTS_DIR") || "screenshots-out");
const serve = path.join(import.meta.dirname, "serve.mjs");
const workers = Number(env("WORKERS"));

/** @type {import("./plan.mjs").ScreenshotPlan} */
const plan = JSON.parse(readFileSync(path.join(outDir, "plan.json"), "utf8"));

/**
 * @param {"story" | "route"} kind
 * @param {string} folder
 * @param {number} port
 * @param {string} url
 */
const getServer = (kind, folder, port, url) =>
  plan.shots.some((shot) => shot.kind === kind)
    ? [
        {
          command: `node "${serve}" "${path.resolve(folder)}" ${port}`,
          url,
          reuseExistingServer: false,
          timeout: 30_000,
        },
      ]
    : [];

export default defineConfig({
  testDir: import.meta.dirname,
  testMatch: "capture.spec.mjs",
  outputDir: path.join(outDir, "test-results"),
  forbidOnly: true,
  fullyParallel: true,
  workers: Number.isInteger(workers) && workers >= 1 && workers <= 8 ? workers : 3,
  retries: 1,
  reporter: "list",
  use: {
    ...devices["Desktop Chrome"],
    deviceScaleFactor: 1,
    locale: env("LOCALE") || "en-US",
    timezoneId: env("TIMEZONE") || "UTC",
    colorScheme: "light",
    reducedMotion: "reduce",
  },
  webServer: [
    ...getServer("story", env("STORYBOOK_DIR"), STORYBOOK_PORT, `${STORYBOOK_ORIGIN}/iframe.html`),
    ...getServer("route", env("APP_DIR"), APP_PORT, APP_ORIGIN),
  ],
});
