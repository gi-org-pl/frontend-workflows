// Tests of plan.mjs. Run: node --test screenshots/tests/test_plan.mjs
import assert from "node:assert/strict";
import { describe, it } from "node:test";

import {
  APP_ORIGIN,
  createPlan,
  findChangedStories,
  STORYBOOK_ORIGIN,
  validatePlan,
} from "../plan.mjs";

const COMMIT = "0123456789abcdef0123456789abcdef01234567";
const phone = { width: 360, height: 800 };
const desktop = { width: 1440, height: 900 };

const index = {
  entries: {
    "home-hero--default": {
      id: "home-hero--default",
      type: "story",
      importPath: "./src/components/home/Hero/Hero.stories.tsx",
    },
    "home-hero--docs": {
      id: "home-hero--docs",
      type: "docs",
      importPath: "./src/components/home/Hero/Hero.stories.tsx",
    },
    "home-hero-title--default": {
      id: "home-hero-title--default",
      type: "story",
      importPath: "./src/components/home/Hero/HeroTitle/HeroTitle.stories.tsx",
    },
    "shared-button--primary": {
      id: "shared-button--primary",
      type: "story",
      importPath: "./src/components/shared/Button/Button.stories.tsx",
    },
  },
};

const request = (fields) => ({
  stories: [],
  routes: [],
  viewports: [phone],
  changedFiles: null,
  ...fields,
});

describe("findChangedStories()", () => {
  it("finds the stories of a changed story file", () => {
    assert.deepEqual(
      findChangedStories(index, ["src/components/shared/Button/Button.stories.tsx"]),
      ["shared-button--primary"],
    );
  });

  it("finds the stories in the folder of a changed source file, not in its subfolders", () => {
    assert.deepEqual(findChangedStories(index, ["src/components/home/Hero/Hero.tsx"]), [
      "home-hero--default",
    ]);
  });

  it("ignores changed tests and other files", () => {
    assert.deepEqual(
      findChangedStories(index, ["src/components/home/Hero/Hero.test.tsx", "README.md"]),
      [],
    );
  });
});

describe("createPlan()", () => {
  describe("given named stories and routes", () => {
    const plan = createPlan(
      request({
        stories: ["shared-button--primary"],
        routes: ["/", "/results/3f0c?a=1"],
        viewports: [phone, desktop],
      }),
      COMMIT,
      index,
    );

    it("takes every one at every viewport", () => {
      assert.deepEqual(
        plan.shots.map((shot) => shot.fileName),
        [
          "story-shared-button--primary-360x800.png",
          "route-home-360x800.png",
          "route-results-3f0c-a-1-360x800.png",
          "story-shared-button--primary-1440x900.png",
          "route-home-1440x900.png",
          "route-results-3f0c-a-1-1440x900.png",
        ],
      );
    });

    it("opens a story alone and a route in the built app", () => {
      assert.equal(plan.shots[0].kind, "story");
      assert.equal(
        plan.shots[0].url,
        `${STORYBOOK_ORIGIN}/iframe.html?id=shared-button--primary&viewMode=story`,
      );
      assert.equal(plan.shots[2].kind, "route");
      assert.equal(plan.shots[2].url, `${APP_ORIGIN}/results/3f0c?a=1`);
    });

    it("records the commit and that the list was named", () => {
      assert.equal(plan.takenOn, COMMIT);
      assert.equal(plan.source, "request");
    });

    it("passes its own check", () => {
      assert.deepEqual(validatePlan(JSON.parse(JSON.stringify(plan))), plan);
    });
  });

  describe("given two paths that make the same file name", () => {
    it("tells them apart by a number", () => {
      const plan = createPlan(request({ routes: ["/a-b", "/a/b"] }), COMMIT, null);

      assert.deepEqual(
        plan.shots.map((shot) => shot.fileName),
        ["route-a-b-360x800.png", "route-a-b-2-360x800.png"],
      );
    });
  });

  describe("given a story Storybook does not have", () => {
    it("names it", () => {
      assert.throws(
        () => createPlan(request({ stories: ["home-hero--missing"] }), COMMIT, index),
        /Storybook has no story home-hero--missing\./,
      );
    });
  });

  describe("given a commit that is not a full one", () => {
    it("refuses it", () => {
      assert.throws(() => createPlan(request({ routes: ["/"] }), "abc1234", null), /full commit/);
    });
  });

  describe("given the changed files of a pull request", () => {
    it("takes their stories", () => {
      const plan = createPlan(
        request({ changedFiles: ["src/components/home/Hero/Hero.tsx"] }),
        COMMIT,
        index,
      );

      assert.equal(plan.source, "changed-files");
      assert.deepEqual(
        plan.shots.map((shot) => shot.target),
        ["home-hero--default"],
      );
    });

    it("takes nothing without a Storybook build", () => {
      assert.deepEqual(
        createPlan(request({ changedFiles: ["README.md"] }), COMMIT, null).shots,
        [],
      );
    });
  });

  describe("given more than 150 pictures", () => {
    it("asks for fewer", () => {
      const routes = Array.from({ length: 51 }, (_, item) => `/r${item}`);

      assert.throws(
        () =>
          createPlan(
            request({ routes, viewports: [phone, desktop, { width: 768, height: 1024 }] }),
            COMMIT,
            null,
          ),
        /153 pictures asked for, at most 150/,
      );
    });
  });
});

describe("validatePlan()", () => {
  const plan = createPlan(request({ routes: ["/"] }), COMMIT, null);
  const withShot = (fields) => ({ ...plan, shots: [{ ...plan.shots[0], ...fields }] });

  it("refuses a plan whose fields could carry Markdown or HTML", () => {
    assert.throws(() => validatePlan({ ...plan, takenOn: "x](https://evil)" }), /not a plan/);
    assert.throws(() => validatePlan(withShot({ viewport: { width: "<b>", height: 800 } })), /not a plan/);
    assert.throws(() => validatePlan(withShot({ fileName: "../../x.png" })), /not a plan/);
    assert.throws(() => validatePlan(withShot({ target: "https://evil" })), /not a plan/);
    assert.throws(() => validatePlan(withShot({ kind: "other" })), /not a plan/);
    assert.throws(() => validatePlan({ ...plan, source: "other" }), /not a plan/);
    assert.throws(() => validatePlan(null), /not a plan/);
  });
});
