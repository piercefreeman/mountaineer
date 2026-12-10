import { test } from "node:test";
import assert from "node:assert/strict";
import { mkdirSync, mkdtempSync, writeFileSync } from "node:fs";
import { tmpdir } from "node:os";
import path from "node:path";

import { entryFrames } from "./entrypoints.mjs";

// A views folder shaped like an app with error.tsx files at two levels.
const root = mkdtempSync(path.join(tmpdir(), "mountaineer-views-"));
const file = (relative) => {
  const full = path.join(root, relative);
  mkdirSync(path.dirname(full), { recursive: true });
  writeFileSync(full, "export default () => null;");
  return full;
};
const rootLayout = file("app/layout.tsx");
const rootError = file("app/error.tsx");
const settingsLayout = file("app/settings/layout.tsx");
const settingsError = file("app/settings/error.tsx");
const accountPage = file("app/settings/account/page.tsx");
const homePage = file("app/home/page.tsx");

const describe = (frames) =>
  frames.map((frame) =>
    `${frame.error ? "error " : ""}${path.relative(root, frame.path)}`,
  );

test("each error.tsx sits just inside its folder's layout", () => {
  assert.deepEqual(
    describe(entryFrames([rootLayout, settingsLayout, accountPage], root)),
    [
      "app/layout.tsx",
      "error app/error.tsx",
      "app/settings/layout.tsx",
      "error app/settings/error.tsx",
      "app/settings/account/page.tsx",
    ],
  );
});

test("only the error.tsx files above a page cover it", () => {
  assert.deepEqual(describe(entryFrames([rootLayout, homePage], root)), [
    "app/layout.tsx",
    "error app/error.tsx",
    "app/home/page.tsx",
  ]);
});

test("a layout's own folder error.tsx doesn't wrap that layout", () => {
  assert.deepEqual(describe(entryFrames([rootLayout, settingsLayout], root)), [
    "app/layout.tsx",
    "error app/error.tsx",
    "app/settings/layout.tsx",
  ]);
});
