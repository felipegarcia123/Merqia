import assert from "node:assert/strict";
import { test } from "node:test";
import { parseMoneyInput } from "../lib/format.ts";

test("interpreta pesos colombianos y conserva los decimales de la API", () => {
  assert.equal(parseMoneyInput("1.500"), 1500);
  assert.equal(parseMoneyInput("$ 1.500,50"), 1500.5);
  assert.equal(parseMoneyInput("1500.00"), 1500);
  assert.equal(parseMoneyInput("1.234.567"), 1234567);
});

test("rechaza importes ambiguos o con más de dos decimales", () => {
  for (const value of ["1.234,567", "1234.567", "1,500", "1e3", "-1", "1.2.3", ""]) {
    assert.equal(parseMoneyInput(value), null, value);
  }
});
