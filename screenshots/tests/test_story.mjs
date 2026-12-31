// Tests of story.mjs. Run: node --test screenshots/tests/test_story.mjs
import assert from "node:assert/strict";
import { afterEach, test } from "node:test";

import { isStoryDone } from "../story.mjs";

/** @param {unknown} preview */
const setPreview = (preview) => Object.assign(globalThis, { __STORYBOOK_PREVIEW__: preview });

afterEach(() => setPreview(undefined));

for (const phase of ["preparing", "loading", "rendering", "playing", "played", "completing"]) {
  test(`a story is not done while ${phase}`, () => {
    setPreview({ currentRender: { phase } });

    assert.equal(isStoryDone(), false);
  });
}

for (const phase of ["completed", "afterEach", "finished", "errored", "aborted"]) {
  test(`a story is done once ${phase}`, () => {
    setPreview({ currentRender: { phase } });

    assert.equal(isStoryDone(), true);
  });
}

test("a Storybook that does not tell its phase is not waited for", () => {
  assert.equal(isStoryDone(), true);

  setPreview({ currentRender: {} });

  assert.equal(isStoryDone(), true);
});
