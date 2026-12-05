import { closeSync, lstatSync, openSync, readSync } from "node:fs";
import path from "node:path";

import { validatePlan } from "./plan.mjs";

// The last check before pictures reach the caller's pr-assets branch: the job
// that took them ran the pull request's code, so the publishing job accepts
// only the plan of the commit it was told about and only real PNG files of a
// sane size.

export const MAX_FILE_BYTES = 4 * 1024 * 1024;
export const MAX_TOTAL_BYTES = 60 * 1024 * 1024;

const PNG_SIGNATURE = Buffer.from([0x89, 0x50, 0x4e, 0x47, 0x0d, 0x0a, 0x1a, 0x0a]);

const startsWithPngSignature = (/** @type {string} */ file) => {
  const head = Buffer.alloc(PNG_SIGNATURE.length);
  const descriptor = openSync(file, "r");

  try {
    readSync(descriptor, head, 0, head.length, 0);
  } finally {
    closeSync(descriptor);
  }

  return head.equals(PNG_SIGNATURE);
};

/**
 * Checks plan.json and the pictures it names, and returns their file names.
 *
 * @param {unknown} value the parsed plan.json
 * @param {string} folder where the pictures are
 * @param {string} takenOn the commit the capture job reported
 */
export const checkPictures = (value, folder, takenOn) => {
  const plan = validatePlan(value);

  if (plan.takenOn !== takenOn) {
    throw new Error(`plan.json is of ${plan.takenOn}, the capture was of ${takenOn}.`);
  }

  let total = 0;

  for (const shot of plan.shots) {
    const file = path.join(folder, shot.fileName);
    // lstat: a symbolic link is not a file here.
    const stats = lstatSync(file, { throwIfNoEntry: false });

    if (!stats?.isFile()) throw new Error(`${shot.fileName} is missing or not a plain file.`);

    if (stats.size > MAX_FILE_BYTES) {
      throw new Error(`${shot.fileName} has ${stats.size} bytes, at most ${MAX_FILE_BYTES}.`);
    }

    if (!startsWithPngSignature(file)) throw new Error(`${shot.fileName} is not a PNG file.`);

    total += stats.size;
  }

  if (total > MAX_TOTAL_BYTES) {
    throw new Error(`The pictures have ${total} bytes, at most ${MAX_TOTAL_BYTES}.`);
  }

  return plan.shots.map((shot) => shot.fileName);
};
