// Tests of pictures.mjs. Run: node --test screenshots/tests/test_pictures.mjs
import assert from "node:assert/strict";
import { mkdtempSync, rmSync, symlinkSync, writeFileSync } from "node:fs";
import { tmpdir } from "node:os";
import path from "node:path";
import { after, describe, it } from "node:test";

import { checkPictures, MAX_FILE_BYTES } from "../pictures.mjs";
import { createPlan } from "../plan.mjs";

const COMMIT = "0123456789abcdef0123456789abcdef01234567";
const PNG = Buffer.from([0x89, 0x50, 0x4e, 0x47, 0x0d, 0x0a, 0x1a, 0x0a, 0, 0, 0, 13]);
const folder = mkdtempSync(path.join(tmpdir(), "pictures-"));

after(() => rmSync(folder, { recursive: true }));

const plan = (routes) =>
  createPlan(
    { stories: [], routes, viewports: [{ width: 360, height: 800 }], changedFiles: null },
    COMMIT,
    null,
  );

describe("checkPictures()", () => {
  writeFileSync(path.join(folder, "route-home-360x800.png"), PNG);
  writeFileSync(path.join(folder, "route-fake-360x800.png"), "<svg/>");
  writeFileSync(path.join(folder, "route-big-360x800.png"), Buffer.concat([PNG, Buffer.alloc(MAX_FILE_BYTES)]));

  it("returns the file names of real PNG files of the plan", () => {
    assert.deepEqual(checkPictures(plan(["/"]), folder, COMMIT), ["route-home-360x800.png"]);
  });

  it("refuses a plan of another commit", () => {
    assert.throws(() => checkPictures(plan(["/"]), folder, "f".repeat(40)), /capture was of/);
  });

  it("refuses a missing file, a file that is not a PNG and one over 4 MB", () => {
    assert.throws(() => checkPictures(plan(["/missing"]), folder, COMMIT), /missing/);
    assert.throws(() => checkPictures(plan(["/fake"]), folder, COMMIT), /not a PNG/);
    assert.throws(() => checkPictures(plan(["/big"]), folder, COMMIT), /at most 4194304/);
  });

  it("refuses a symbolic link", (context) => {
    try {
      symlinkSync(path.join(folder, "route-home-360x800.png"), path.join(folder, "route-link-360x800.png"));
    } catch {
      context.skip("no symbolic links on this system");
      return;
    }
    assert.throws(() => checkPictures(plan(["/link"]), folder, COMMIT), /not a plain file/);
  });

  it("refuses more than 60 MB in all", () => {
    const routes = Array.from({ length: 16 }, (_, item) => `/r${item}`);

    for (const route of routes) {
      writeFileSync(
        path.join(folder, `route-${route.slice(1)}-360x800.png`),
        Buffer.concat([PNG, Buffer.alloc(MAX_FILE_BYTES - PNG.length)]),
      );
    }
    assert.throws(() => checkPictures(plan(routes), folder, COMMIT), /at most 62914560/);
  });

  it("refuses a plan that does not pass its check", () => {
    assert.throws(() => checkPictures({ takenOn: COMMIT }, folder, COMMIT), /not a plan/);
  });
});
