// 入力画面のフォームの読み取り(forms.ts)と、画面の切り替え(shell.ts)の URL。
import assert from "node:assert/strict";
import { test } from "node:test";
import {
  normalizeDate,
  ordersFromPaste,
  parseHolidayForm,
  parseOrderForm,
  parsePartForm,
  parsePlanForm,
  parsePlantForm,
  parsePricingForm,
  parseTable,
  partsFromPaste,
  percentToRate,
  rateToPercentText,
  readNumber,
} from "../src/forms.js";
import { hashFor, routeFromHash } from "../src/shell.js";

test("数の欄: 全角・桁区切り・小数の桁数・範囲", () => {
  assert.equal(readNumber("１，１２０.５", { places: 3 }), 1120.5);
  assert.equal(readNumber("  ", { places: 3 }), null);
  assert.equal(readNumber("1.2345", { places: 3 }), "小数は 3 桁までで入力してください");
  assert.equal(readNumber("abc", { places: 3 }), "数字で入力してください");
  assert.equal(readNumber("0", { places: 3, exclusiveMin: 0 }), "0 より大きい値を入力してください");
  assert.equal(readNumber("1.5", { places: 0, integer: true }), "整数で入力してください");
  assert.equal(readNumber("11", { places: 0, max: 10 }), "10 以下で入力してください");
});

test("百分率と率: 3% → 0.03、浮動小数の誤差を出さない", () => {
  assert.equal(percentToRate(3), 0.03);
  assert.equal(percentToRate(0.07), 0.0007);
  assert.equal(percentToRate(4.1), 0.041);
  assert.equal(rateToPercentText(0.03), "3");
  assert.equal(rateToPercentText(0.041), "4.1");
  assert.equal(rateToPercentText(null), "");
});

test("日付: Excel の 2027/2/10 も YYYY-MM-DD にする。ない日は null", () => {
  assert.equal(normalizeDate("2027/2/10"), "2027-02-10");
  assert.equal(normalizeDate("2027-02-10"), "2027-02-10");
  assert.equal(normalizeDate("2027年2月10日"), "2027-02-10");
  assert.equal(normalizeDate("2027/2/30"), null);
  assert.equal(normalizeDate("2/10"), null);
});

test("部品: 書式の確認と、湯入れ1回の量を超える重さ", () => {
  const ok = parsePartForm({ code: " B0039 ", name: "ブラケット", weightKg: "1.12", note: "" }, 120);
  assert.deepEqual(ok, { ok: true, value: { code: "B0039", name: "ブラケット", weight_kg: 1.12, note: null } });
  const bad = parsePartForm({ code: "B 1", name: "", weightKg: "121", note: "" }, 120);
  assert.equal(bad.ok, false);
  if (!bad.ok) {
    assert.match(bad.errors.code ?? "", /半角/);
    assert.equal(bad.errors.name, "入力してください");
    assert.match(bad.errors.weight_kg ?? "", /120kg/);
  }
});

test("受注: 部品は一覧から選ぶ。数は 1 以上の整数", () => {
  const ok = parseOrderForm({ code: "BO1", partId: 3, quantity: "12", dueDate: "2027/3/1", note: " 急ぎ " });
  assert.deepEqual(ok, { ok: true, value: { code: "BO1", part_id: 3, quantity: 12, due_date: "2027-03-01", note: "急ぎ" } });
  const bad = parseOrderForm({ code: "BO1", partId: null, quantity: "0", dueDate: "", note: "" });
  assert.equal(bad.ok, false);
  if (!bad.ok) assert.deepEqual(Object.keys(bad.errors).sort(), ["due_date", "part_id", "quantity"]);
});

test("湯入れ条件: % を率にして送る。固定日数が空欄なら送らない", () => {
  const r = parsePlantForm({ capacityKg: "120", tolerancePct: "3", poursPerDay: "2", fixedDays: "", note: "" });
  assert.deepEqual(r, { ok: true, value: { pour_capacity_kg: 120, remainder_tolerance_rate: 0.03, default_pours_per_day: 2, note: null } });
  const r2 = parsePlantForm({ capacityKg: "120", tolerancePct: "60", poursPerDay: "0", fixedDays: "3", note: "" });
  assert.equal(r2.ok, false);
  if (!r2.ok) assert.deepEqual(Object.keys(r2.errors).sort(), ["default_pours_per_day", "remainder_tolerance_rate"]);
});

test("単価・損失率: 空欄は未設定(null)として送る", () => {
  assert.deepEqual(parsePricingForm({ unitPrice: "", lossPct: "", note: "" }), {
    ok: true,
    value: { unit_price_yen_per_kg: null, remelt_loss_rate: null, note: null },
  });
  assert.deepEqual(parsePricingForm({ unitPrice: "420.5", lossPct: "4", note: "見積り" }), {
    ok: true,
    value: { unit_price_yen_per_kg: 420.5, remelt_loss_rate: 0.04, note: "見積り" },
  });
  const bad = parsePricingForm({ unitPrice: "-1", lossPct: "101", note: "" });
  assert.equal(bad.ok, false);
});

test("計画の作成: 期間は 93 日まで。すべての受注なら order_ids = null", () => {
  const all = parsePlanForm({ periodFrom: "2027-02-01", periodTo: "2027-02-28", allOpen: true, selectedIds: [5], note: "" });
  assert.deepEqual(all, { ok: true, value: { period_from: "2027-02-01", period_to: "2027-02-28", order_ids: null, note: null } });
  const some = parsePlanForm({ periodFrom: "2027-02-01", periodTo: "2027-02-28", allOpen: false, selectedIds: [9, 2], note: "" });
  assert.ok(some.ok && some.value.order_ids?.join(",") === "2,9");
  const none = parsePlanForm({ periodFrom: "2027-02-01", periodTo: "2027-02-28", allOpen: false, selectedIds: [], note: "" });
  assert.ok(!none.ok && none.errors.order_ids);
  const long = parsePlanForm({ periodFrom: "2027-01-01", periodTo: "2027-04-04", allOpen: true, selectedIds: [], note: "" });
  assert.ok(!long.ok && /93/.test(long.errors.period_to ?? ""));
  assert.ok(parsePlanForm({ periodFrom: "2027-01-01", periodTo: "2027-04-03", allOpen: true, selectedIds: [], note: "" }).ok, "93 日ちょうどは作れる");
  const rev = parsePlanForm({ periodFrom: "2027-02-10", periodTo: "2027-02-01", allOpen: true, selectedIds: [], note: "" });
  assert.ok(!rev.ok && rev.errors.period_to);
});

test("貼り付け: タブ区切り(Excel)とカンマ区切り、見出しの行を飛ばす", () => {
  assert.deepEqual(parseTable("a\tb\r\n\r\nc\t d \n"), [["a", "b"], ["c", "d"]]);
  assert.deepEqual(parseTable('a,"b"\n'), [["a", "b"]]);
  const parts = partsFromPaste("部品コード\t名前\t重さ\nB1\tブラケット\t1.12\nB2\t\t2\nB3\tハウジング\t500", 120);
  assert.deepEqual(parts.rows.map((r) => [r.line, r.value.code]), [[2, "B1"]]);
  assert.deepEqual(parts.errors.map((e) => e.line), [3, 4]);
  assert.match(parts.errors[0]?.message ?? "", /名前: 入力してください/);
});

test("貼り付け: 受注の部品コードは登録済みの部品から引く", () => {
  const byCode = new Map([["B1", 11]]);
  const r = ordersFromPaste("BO1\tB1\t10\t2027/2/10\nBO2\tB9\t5\t2027/2/11\nBO3\tB1\t3", byCode);
  assert.deepEqual(r.rows, [{ line: 1, value: { code: "BO1", part_id: 11, quantity: 10, due_date: "2027-02-10", note: null } }]);
  assert.deepEqual(r.errors.map((e) => e.line), [2, 3]);
  assert.match(r.errors[0]?.message ?? "", /B9 は登録されていない/);
});

test("画面の URL", () => {
  assert.equal(routeFromHash(""), "calendar");
  assert.equal(routeFromHash("#/orders"), "orders");
  assert.equal(routeFromHash("#/plans/new"), "new-plan");
  assert.equal(routeFromHash("#/nothing"), "calendar");
  assert.equal(hashFor("settings"), "#/settings");
  assert.equal(routeFromHash("#/holidays"), "holidays");
  assert.equal(hashFor("holidays"), "#/holidays");
});

test("祝日のフォーム: 1 日、続いた休み、年をまたぐ休み、誤り", () => {
  assert.deepEqual(parseHolidayForm({ from: "2027-05-01", name: " 創立記念日 " }), { ok: true, value: { dates: ["2027-05-01"], name: "創立記念日" } });
  const summer = parseHolidayForm({ from: "2027/8/13", to: "2027-08-16", name: "夏季休業" });
  assert.ok(summer.ok);
  assert.deepEqual(summer.value.dates, ["2027-08-13", "2027-08-14", "2027-08-15", "2027-08-16"]);
  const newYear = parseHolidayForm({ from: "2027-12-29", to: "2028-01-03", name: "年末年始" });
  assert.ok(newYear.ok);
  assert.equal(newYear.value.dates.length, 6);
  assert.equal(newYear.value.dates.at(-1), "2028-01-03");

  const bad = parseHolidayForm({ from: "", name: "" });
  assert.ok(!bad.ok);
  assert.ok(bad.errors.date && bad.errors.name);
  const back = parseHolidayForm({ from: "2027-08-16", to: "2027-08-13", name: "x" });
  assert.ok(!back.ok && back.errors.to);
  const long = parseHolidayForm({ from: "2027-01-01", to: "2027-02-01", name: "x" });
  assert.ok(!long.ok && long.errors.to, "32 日は多すぎる");
  assert.ok(parseHolidayForm({ from: "2027-01-01", to: "2027-01-31", name: "x" }).ok, "31 日までは入る");
  const old = parseHolidayForm({ from: "2025-12-31", name: "x" });
  assert.ok(!old.ok && old.errors.date);
  const notDate = parseHolidayForm({ from: "2027-02-30", name: "x" });
  assert.ok(!notDate.ok && notDate.errors.date);
  assert.ok(!parseHolidayForm({ from: "2027-01-01", name: "あ".repeat(101) }).ok);
});
