// Tests of request.mjs. Run: node --test screenshots/tests/test_request.mjs
import assert from "node:assert/strict";
import { describe, it } from "node:test";

import {
  createRequest,
  getViewportHeight,
  isStorySource,
  needsStorybook,
  parseList,
  parseRequestBlock,
  parseRoutes,
  parseStoryIds,
  parseViewports,
} from "../request.mjs";

const noInputs = {
  stories: "",
  routes: "",
  viewports: "",
  prBody: null,
  changedFiles: [],
};

describe("parseList()", () => {
  it("splits on commas and new lines, trims and drops empty items", () => {
    assert.deepEqual(parseList(" a, b\nc ,, \n"), ["a", "b", "c"]);
  });

  it("keeps the first of repeated items", () => {
    assert.deepEqual(parseList("a,b,a"), ["a", "b"]);
  });
});

describe("getViewportHeight()", () => {
  it("gives a phone, a tablet and a desktop width the height of its kind", () => {
    assert.equal(getViewportHeight(360), 800);
    assert.equal(getViewportHeight(768), 1024);
    assert.equal(getViewportHeight(1440), 900);
  });
});

describe("parseViewports()", () => {
  it("turns widths into viewports", () => {
    assert.deepEqual(parseViewports("360, 1440"), [
      { width: 360, height: 800 },
      { width: 1440, height: 900 },
    ]);
  });

  it("refuses a width that is not a whole number in range", () => {
    assert.throws(() => parseViewports("360px"), /360px/);
    assert.throws(() => parseViewports("100"), /100/);
    assert.throws(() => parseViewports("5000"), /5000/);
  });

  it("refuses no width and more than five", () => {
    assert.throws(() => parseViewports(" , "), /No viewport/);
    assert.throws(() => parseViewports("300,400,500,600,700,800"), /At most 5/);
  });
});

describe("parseStoryIds()", () => {
  it("accepts the ids Storybook builds", () => {
    assert.deepEqual(
      parseStoryIds("account-accountsetupform--default, results-axis--save-failed"),
      ["account-accountsetupform--default", "results-axis--save-failed"],
    );
  });

  it("refuses a title, an id without a story and anything with a shell character", () => {
    assert.throws(() => parseStoryIds("Account/AccountSetupForm"), /not a Storybook story id/);
    assert.throws(() => parseStoryIds("account-accountsetupform"));
    assert.throws(() => parseStoryIds("a--b; rm -rf /"));
  });
});

describe("parseRoutes()", () => {
  it("accepts paths of the app with a query", () => {
    assert.deepEqual(parseRoutes("/, /results/3f0c?view=full"), [
      "/",
      "/results/3f0c?view=full",
    ]);
  });

  it("refuses an address of another host", () => {
    assert.throws(() => parseRoutes("https://example.com/"), /not a path/);
    assert.throws(() => parseRoutes("//example.com/"), /not a path/);
    assert.throws(() => parseRoutes("results"), /not a path/);
  });

  it("refuses a path with spaces, quotes or over 200 characters", () => {
    assert.throws(() => parseRoutes("/a b"));
    assert.throws(() => parseRoutes('/a"b'));
    assert.throws(() => parseRoutes(`/${"a".repeat(200)}`));
  });
});

describe("parseRequestBlock()", () => {
  describe("given a description without a screenshots block", () => {
    it("finds nothing", () => {
      assert.equal(parseRequestBlock("## Changes\n\n```ts\nconst a = 1;\n```"), null);
    });
  });

  describe("given a screenshots block", () => {
    it("reads its lists, joins a repeated key and skips comments", () => {
      const body = [
        "Intro",
        "",
        "```screenshots",
        "# what the reviewer needs",
        "stories: a--b",
        "stories: c--d",
        "",
        "routes: /",
        "viewports: 360",
        "```",
      ].join("\r\n");

      assert.deepEqual(parseRequestBlock(body), {
        stories: "a--b,c--d",
        routes: "/",
        viewports: "360",
      });
    });

    it("reads only a block that starts the line", () => {
      assert.equal(parseRequestBlock(" ```screenshots\nroutes: /\n```"), null);
      assert.equal(parseRequestBlock("Text ```screenshots\nroutes: /\n```"), null);
    });

    it("skips an example of the block inside another fenced block", () => {
      const body = [
        "````markdown",
        "```screenshots",
        "routes: /example",
        "```",
        "````",
        "~~~",
        "```screenshots",
        "~~~",
        "```screenshots",
        "routes: /real",
        "```",
      ].join("\n");

      assert.deepEqual(parseRequestBlock(body), { routes: "/real" });
    });

    it("finds nothing in a block that is never closed", () => {
      assert.equal(parseRequestBlock("```screenshots\nroutes: /"), null);
    });

    it("refuses a line that is not one of the lists", () => {
      assert.throws(() => parseRequestBlock("```screenshots\nstory: a--b\n```"), /story: a--b/);
      assert.throws(() => parseRequestBlock("```screenshots\na--b\n```"));
    });
  });
});

describe("createRequest()", () => {
  describe("given stories or routes in the inputs", () => {
    it("takes them with the default viewports and ignores the description", () => {
      assert.deepEqual(
        createRequest({
          ...noInputs,
          stories: "a--b",
          prBody: "```screenshots\nroutes: /\n```",
        }),
        {
          stories: ["a--b"],
          routes: [],
          viewports: [
            { width: 360, height: 800 },
            { width: 768, height: 1024 },
            { width: 1440, height: 900 },
          ],
          changedFiles: null,
        },
      );
    });
  });

  describe("given a pull request whose description has a block", () => {
    it("takes the block, and its viewports before those of the inputs", () => {
      const request = createRequest({
        ...noInputs,
        viewports: "1440",
        prBody: "```screenshots\nroutes: /quizzes\nviewports: 360\n```",
      });

      assert.deepEqual(request.routes, ["/quizzes"]);
      assert.deepEqual(request.viewports, [{ width: 360, height: 800 }]);
      assert.equal(request.changedFiles, null);
    });
  });

  describe("given a pull request that names nothing", () => {
    it("keeps its changed files to find the stories in", () => {
      const request = createRequest({
        ...noInputs,
        viewports: "768",
        prBody: "No block here",
        changedFiles: ["src/components/home/Hero/Hero.tsx"],
      });

      assert.deepEqual(request.stories, []);
      assert.deepEqual(request.viewports, [{ width: 768, height: 1024 }]);
      assert.deepEqual(request.changedFiles, ["src/components/home/Hero/Hero.tsx"]);
    });
  });

  describe("given neither a list nor a pull request", () => {
    it("says that there is nothing to capture", () => {
      assert.throws(() => createRequest(noInputs), /Nothing to capture/);
    });
  });
});

describe("isStorySource()", () => {
  it("takes source files, not tests or other files", () => {
    assert.equal(isStorySource("src/a/A.tsx"), true);
    assert.equal(isStorySource("src/a/A.stories.ts"), true);
    assert.equal(isStorySource("src/a/A.css"), true);
    assert.equal(isStorySource("src/a/A.test.tsx"), false);
    assert.equal(isStorySource("e2e/a.spec.ts"), false);
    assert.equal(isStorySource("README.md"), false);
  });
});

describe("needsStorybook()", () => {
  const request = { stories: [], routes: ["/"], viewports: [] };
  const folders = {
    "src/a/A/": ["A.tsx", "A.stories.tsx", "A.test.tsx"],
    "src/b/B/": ["B.tsx", "B.test.tsx"],
    "docs/": ["intro.mdx"],
    "": ["README.md", "intro.mdx"],
  };
  const listDirectory = (directory) => folders[directory] ?? [];

  it("says yes for named stories", () => {
    assert.equal(
      needsStorybook({ ...request, stories: ["a--b"], changedFiles: null }, listDirectory),
      true,
    );
  });

  it("says yes for a changed source file next to a story or docs file", () => {
    assert.equal(needsStorybook({ ...request, changedFiles: ["src/a/A/A.tsx"] }, listDirectory), true);
    assert.equal(needsStorybook({ ...request, changedFiles: ["docs/intro.mdx"] }, listDirectory), true);
  });

  it("says no for a change with no story near it, for tests and for other files", () => {
    assert.equal(needsStorybook({ ...request, changedFiles: ["src/b/B/B.tsx"] }, listDirectory), false);
    assert.equal(
      needsStorybook({ ...request, changedFiles: ["src/a/A/A.test.tsx", "README.md"] }, listDirectory),
      false,
    );
    assert.equal(needsStorybook({ ...request, changedFiles: ["src/gone/Gone.tsx"] }, listDirectory), false);
  });

  it("says no for routes alone", () => {
    assert.equal(needsStorybook({ ...request, changedFiles: null }, listDirectory), false);
  });
});
