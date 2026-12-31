import { existsSync, readFileSync, statSync } from "node:fs";
import { createServer } from "node:http";
import path from "node:path";
import { fileURLToPath } from "node:url";

// Serves a built folder (a static Storybook or a single-page app) on
// 127.0.0.1, with no dependency of the caller:
//   node serve.mjs <folder> <port>
// A path with no file behind it gets the empty shell of a single-page app, so
// its router answers it: __spa-fallback.html, which React Router writes when
// index.html is a prerendered page, else index.html.

const FALLBACKS = ["__spa-fallback.html", "index.html"];

const TYPES = {
  ".css": "text/css",
  ".html": "text/html; charset=utf-8",
  ".ico": "image/x-icon",
  ".jpg": "image/jpeg",
  ".js": "text/javascript",
  ".json": "application/json",
  ".mjs": "text/javascript",
  ".png": "image/png",
  ".svg": "image/svg+xml",
  ".txt": "text/plain; charset=utf-8",
  ".webp": "image/webp",
  ".woff": "font/woff",
  ".woff2": "font/woff2",
};

/**
 * The file a request path is answered with, never outside the folder.
 *
 * @param {string} root an absolute folder
 * @param {string} requestPath the path of the request, with or without a query
 */
export const resolveFile = (root, requestPath) => {
  let pathname;

  try {
    pathname = decodeURIComponent(requestPath.split("?")[0]);
  } catch {
    return null;
  }

  const file = path.resolve(root, `.${path.posix.normalize(`/${pathname}`)}`);

  if (file !== root && !file.startsWith(`${root}${path.sep}`)) return null;

  if (existsSync(file) && statSync(file).isFile()) return file;

  const index = path.join(file, "index.html");

  if (existsSync(index)) return index;

  return FALLBACKS.map((name) => path.join(root, name)).find((fallback) => existsSync(fallback)) ?? null;
};

export const getContentType = (/** @type {string} */ file) =>
  TYPES[/** @type {keyof typeof TYPES} */ (path.extname(file).toLowerCase())] ??
  "application/octet-stream";

if (process.argv[1] === fileURLToPath(import.meta.url)) {
  const root = path.resolve(process.argv[2] ?? ".");
  const port = Number(process.argv[3]);

  if (!existsSync(root) || !Number.isInteger(port)) {
    throw new Error("Usage: node serve.mjs <existing folder> <port>");
  }

  createServer((request, response) => {
    const file = resolveFile(root, request.url ?? "/");

    if (!file) {
      response.writeHead(404).end();

      return;
    }

    response.writeHead(200, { "content-type": getContentType(file) });
    response.end(readFileSync(file));
  }).listen(port, "127.0.0.1");
}
