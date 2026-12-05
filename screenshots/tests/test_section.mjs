// Tests of section.mjs. Run: node --test screenshots/tests/test_section.mjs
import assert from "node:assert/strict";
import { describe, it } from "node:test";

import {
  createSection,
  replaceSection,
  SECTION_END,
  SECTION_START,
} from "../section.mjs";

const COMMIT = "0123456789abcdef0123456789abcdef01234567";
const context = {
  repositoryUrl: "https://github.com/gi-org-pl/mypolitics-app",
  assetsUrl: "https://github.com/gi-org-pl/mypolitics-app/blob/feedc0de/pr-7/0123456",
  runUrl: "https://github.com/gi-org-pl/mypolitics-app/actions/runs/1",
};

const shot = (fields) => ({
  kind: "story",
  target: "shared-button--primary",
  viewport: { width: 360, height: 800 },
  url: "",
  fileName: "story-shared-button--primary-360x800.png",
  ...fields,
});

const plan = (shots, source = "request") => ({ takenOn: COMMIT, source, shots });

describe("createSection()", () => {
  describe("given up to four pictures", () => {
    const section = createSection(
      plan([
        shot({}),
        shot({
          kind: "route",
          target: "/results/a?b=1&c=2",
          fileName: "route-results-a-b-1-c-2-360x800.png",
        }),
      ]),
      context,
    );

    // pre-check/contracts.py (SCREENSHOTS_HEAD) recognises the section by
    // this start; a change here has to change it there.
    it("starts the way the pre-check recognises it", () => {
      assert.match(
        section,
        /^<!-- screenshots:start -->\n## Screenshots\n\nTaken on \[`[0-9a-f]{7}`\]\(https:\/\/github\.com\/gi-org-pl\/mypolitics-app\/commit\/[0-9a-f]{40}\) by \[the screenshots workflow\]\(https:\/\/github\.com\/gi-org-pl\/mypolitics-app\/actions\/runs\/[0-9]+\) in Chromium/,
      );
    });

    it("sits between the markers and names the commit and the run", () => {
      assert.ok(section.startsWith(`${SECTION_START}\n## Screenshots`));
      assert.ok(section.endsWith(SECTION_END));
      assert.ok(
        section.includes(
          `[\`0123456\`](https://github.com/gi-org-pl/mypolitics-app/commit/${COMMIT})`,
        ),
      );
      assert.ok(section.includes(`(${context.runUrl})`));
    });

    it("shows every picture in the open, by the commit that added it", () => {
      assert.ok(!section.includes("<details>"));
      assert.ok(section.includes("**Story <code>shared-button--primary</code>**"));
      assert.ok(
        section.includes(
          `<img src="${context.assetsUrl}/story-shared-button--primary-360x800.png?raw=true" alt="shared-button--primary at 360x800">`,
        ),
      );
    });

    it("escapes a path for HTML", () => {
      assert.ok(section.includes("**Route <code>/results/a?b=1&amp;c=2</code>**"));
    });
  });

  describe("given more than four pictures", () => {
    it("folds them per story, with its viewports in the summary", () => {
      const section = createSection(
        plan(
          [360, 768, 1024, 1280, 1440].map((width) =>
            shot({ viewport: { width, height: 900 }, fileName: `story-a--b-${width}x900.png` }),
          ),
        ),
        context,
      );

      assert.equal(section.match(/<details>/g)?.length, 1);
      assert.ok(
        section.includes(
          "<summary>Story <code>shared-button--primary</code> - 360x900, 768x900, 1024x900, 1280x900, 1440x900</summary>",
        ),
      );
    });
  });

  describe("given stories found from the changed files", () => {
    it("says so and how to name others", () => {
      assert.ok(
        createSection(plan([shot({})], "changed-files"), context).includes(
          "a fenced `screenshots` block in this description names others",
        ),
      );
    });
  });

  describe("given no picture", () => {
    it("says that there was nothing to capture", () => {
      assert.ok(createSection(plan([], "changed-files"), context).includes("Nothing to capture"));
    });
  });
});

describe("replaceSection()", () => {
  const section = `${SECTION_START}\nnew\n${SECTION_END}`;

  it("replaces the previous section and keeps the rest", () => {
    const body = `## Changes\n\n${SECTION_START}\nold\n${SECTION_END}\n\nFooter`;

    assert.equal(replaceSection(body, section), `## Changes\n\n${section}\n\nFooter`);
  });

  it("adds the section at the end when there is none", () => {
    assert.equal(replaceSection("## Changes\n\n", section), `## Changes\n\n${section}\n`);
    assert.equal(replaceSection("", section), `${section}\n`);
  });

  it("adds it at the end when only the start marker is there", () => {
    assert.equal(
      replaceSection(`Text ${SECTION_START}`, section),
      `Text ${SECTION_START}\n\n${section}\n`,
    );
  });
});
