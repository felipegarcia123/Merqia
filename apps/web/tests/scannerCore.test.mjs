import { test } from "node:test";
import assert from "node:assert/strict";
import { observeCode, recentlyAdded, sourceRegion } from "../app/sales/_components/scannerCore.ts";

test("portrait preview maps the visible guide to the actual camera crop", () => {
  const region = sourceRegion(1920, 1080, 390, 500, { x: 35, y: 180, width: 320, height: 140 });
  assert.ok(region.x > 500 && region.x + region.width < 1420);
  assert.ok(region.y > 300 && region.y + region.height < 800);
  assert.ok(region.width > region.height * 2);
});

test("a barcode requires three matching frames despite a brief focus miss", () => {
  let read = observeCode(null, "7702050000001", 100);
  read = observeCode(read, "7702050000001", 260);
  assert.equal(read.hits, 2);
  read = observeCode(read, "7702050000001", 850);
  assert.equal(read.hits, 3);
  assert.equal(observeCode(read, "7702050000001", 2100).hits, 1);
  assert.equal(observeCode(read, "7702050000002", 900).hits, 1);
});

test("a second consecutive read is suppressed while a later deliberate scan is allowed", () => {
  const added = { code: "7702050000001", at: 1000 };
  assert.equal(recentlyAdded(added, added.code, 1200), true);
  assert.equal(recentlyAdded(added, added.code, 3600), false);
  assert.equal(recentlyAdded(added, "7702050000002", 1200), false);
});
