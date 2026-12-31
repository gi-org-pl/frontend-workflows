// Tests of serve.mjs. Run: node --test screenshots/tests/test_serve.mjs
import assert from "node:assert/strict";
import { mkdirSync, mkdtempSync, rmSync, writeFileSync } from "node:fs";
import { tmpdir } from "node:os";
import path from "node:path";
import { after, describe, it } from "node:test";

import { getContentType, resolveFile } from "../serve.mjs";

const root = mkdtempSync(path.join(tmpdir(), "serve-"));
const outside = mkdtempSync(path.join(tmpdir(), "outside-"));

mkdirSync(path.join(root, "assets"));
mkdirSync(path.join(root, "docs"));
writeFileSync(path.join(root, "index.html"), "app");
writeFileSync(path.join(root, "iframe.html"), "story");
writeFileSync(path.join(root, "assets", "a b.js"), "js");
writeFileSync(path.join(root, "docs", "index.html"), "docs");
writeFileSync(path.join(outside, "secret.txt"), "secret");

after(() => {
  rmSync(root, { recursive: true });
  rmSync(outside, { recursive: true });
});

describe("resolveFile()", () => {
  it("answers a file with itself, without its query and decoded", () => {
    assert.equal(resolveFile(root, "/iframe.html?id=a--b&viewMode=story"), path.join(root, "iframe.html"));
    assert.equal(resolveFile(root, "/assets/a%20b.js"), path.join(root, "assets", "a b.js"));
  });

  it("answers a folder with its index.html", () => {
    assert.equal(resolveFile(root, "/docs/"), path.join(root, "docs", "index.html"));
    assert.equal(resolveFile(root, "/"), path.join(root, "index.html"));
  });

  it("answers a path with no file with the app's index.html", () => {
    assert.equal(resolveFile(root, "/results/3f0c"), path.join(root, "index.html"));
  });

  it("answers a path with no file with the empty shell when index.html is a prerendered page", () => {
    const prerendered = path.join(root, "prerendered");
    const shell = path.join(prerendered, "__spa-fallback.html");

    mkdirSync(path.join(prerendered, "quizzes"), { recursive: true });
    writeFileSync(path.join(prerendered, "index.html"), "home");
    writeFileSync(path.join(prerendered, "quizzes", "index.html"), "quizzes");
    writeFileSync(shell, "shell");

    assert.equal(resolveFile(prerendered, "/results/3f0c?short"), shell);
    assert.equal(resolveFile(prerendered, "/"), path.join(prerendered, "index.html"));
    assert.equal(resolveFile(prerendered, "/quizzes?q=a"), path.join(prerendered, "quizzes", "index.html"));
  });

  it("never leaves the folder", () => {
    const escape = `/../${path.basename(outside)}/secret.txt`;

    assert.equal(resolveFile(root, escape), path.join(root, "index.html"));
    assert.equal(resolveFile(root, `/%2e%2e/${path.basename(outside)}/secret.txt`), path.join(root, "index.html"));
  });

  it("refuses a path that does not decode", () => {
    assert.equal(resolveFile(root, "/%E0%A4%A"), null);
  });

  it("finds nothing in a folder without index.html", () => {
    assert.equal(resolveFile(path.join(root, "assets"), "/missing"), null);
  });
});

describe("getContentType()", () => {
  it("names the type of a known extension and falls back to bytes", () => {
    assert.equal(getContentType("a/b.JS"), "text/javascript");
    assert.equal(getContentType("a/index.html"), "text/html; charset=utf-8");
    assert.equal(getContentType("a/b.unknown"), "application/octet-stream");
  });
});
