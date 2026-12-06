import assert from "node:assert/strict";
import { test } from "node:test";
import { addMonths, eachDay, isoWeekday, monthGridRange, shortDateLabel, startOfWeek } from "../src/dates.js";

test("ISO 曜日と週の初め(月曜)", () => {
  assert.equal(isoWeekday("2027-02-08"), 1);
  assert.equal(isoWeekday("2027-02-14"), 7);
  assert.equal(startOfWeek("2027-02-14"), "2027-02-08");
});

test("月表示の範囲は月曜始まりで週単位", () => {
  assert.deepEqual(monthGridRange("2027-02-15"), { from: "2027-02-01", to: "2027-02-28" });
  assert.deepEqual(monthGridRange("2027-03-10"), { from: "2027-03-01", to: "2027-04-04" });
  assert.equal(eachDay("2027-03-01", "2027-04-04").length % 7, 0);
});

test("月の移動と表示", () => {
  assert.equal(addMonths("2027-01-31", 1), "2027-02-01");
  assert.equal(addMonths("2027-01-15", -1), "2026-12-01");
  assert.equal(shortDateLabel("2027-02-11"), "2/11(木)");
});
