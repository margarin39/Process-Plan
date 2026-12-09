// モックがアプリ API の契約どおりにふるまうか(画面の開発で頼る部分)。
import assert from "node:assert/strict";
import { test } from "node:test";
import { ApiError, replanInputFrom } from "../src/api.js";
import { lateSummary } from "../src/app.js";
import { FIXTURE } from "../src/mock/fixture.js";
import { MockApi } from "../src/mock/mockApi.js";

const fixed = () => "2026-12-06T10:00:00+09:00";

test("同じデータからは毎回同じ計画が出る", async () => {
  const a = await new MockApi(FIXTURE, { now: fixed }).getPlan(1);
  const b = await new MockApi(FIXTURE, { now: fixed }).getPlan(1);
  assert.deepEqual(a, b);
  assert.equal(a.version, 0);
  assert.equal(a.violations.length, 0);
  assert.ok(a.evaluation.late_order_count > 0, "calendar_busy は遅れが出る");
  assert.ok(a.unassigned.length > 0);
});

test("部品を動かして範囲を外れると violations に出て、確定できない", async () => {
  const api = new MockApi(FIXTURE, { now: fixed });
  const plan = await api.getPlan(1);
  const from = plan.pours[0]!;
  const to = plan.pours[1]!;
  const it = from.items[0]!;
  const input = {
    kind: "move_item" as const,
    base_version: 0,
    move_item: { order_id: it.order_id, quantity: it.quantity, from_lot_no: from.lot_no, to_lot_no: to.lot_no },
    reason: "テスト",
  };
  const preview = await api.previewAdjustment(1, input);
  assert.equal(preview.version, 0, "プレビューは版を変えない");
  assert.ok(preview.violations.some((v) => v.code === "LOT_OUT_OF_RANGE"));
  assert.equal((await api.getPlan(1)).violations.length, 0, "プレビューは記録しない");

  const after = await api.createAdjustment(1, input);
  assert.equal(after.version, 1);
  assert.ok(after.violations.length > 0);
  await assert.rejects(api.confirmPlan(1, null), (e: unknown) => e instanceof ApiError && e.code === "PLAN_HAS_VIOLATIONS");

  // 古い版を元にした手直しは 409
  await assert.rejects(api.createAdjustment(1, input), (e: unknown) => e instanceof ApiError && e.status === 409);

  // 元に戻すと確定できる
  const back = await api.createAdjustment(1, { kind: "revert", base_version: 1, revert: { to_version: 0 }, reason: "元に戻す" });
  assert.equal(back.version, 2);
  assert.equal(back.violations.length, 0);
  const confirmed = await api.confirmPlan(1, null);
  assert.equal(confirmed.state, "confirmed");
  await assert.rejects(api.createAdjustment(1, { kind: "revert", revert: { to_version: 0 }, reason: null }), (e: unknown) => e instanceof ApiError && e.status === 409);
  assert.equal((await api.listAdjustments(1)).items.length, 2);
});

test("使えない日へ動かすと DAY_NOT_AVAILABLE", async () => {
  const api = new MockApi(FIXTURE, { now: fixed });
  const plan = await api.getPlan(1);
  const p = await api.previewAdjustment(1, {
    kind: "move_pour",
    move_pour: { lot_no: plan.pours[0]!.lot_no, to_date: "2027-02-11", to_pour_index: 1 },
    reason: null,
  });
  assert.ok(p.violations.some((v) => v.code === "DAY_NOT_AVAILABLE" && v.date === "2027-02-11"));
});

test("カレンダー: 祝日・ブロック・土曜の解除", async () => {
  const api = new MockApi(FIXTURE, { now: fixed });
  const { days } = await api.getCalendar("2027-02-08", "2027-02-21", 1);
  const d = (iso: string) => days.find((x) => x.date === iso)!;
  assert.equal(days.length, 14);
  assert.equal(d("2027-02-11").holiday_name, "建国記念の日");
  assert.equal(d("2027-02-11").is_available, false);
  assert.equal(d("2027-02-13").is_available, true);
  assert.equal(d("2027-02-16").is_available, false);
  assert.equal(d("2027-02-16").override?.reason, "造型");
  assert.equal(d("2027-02-08").pours.length, 1);
});

test("湯入れの遅れの数え上げ", () => {
  const base = { order_id: 1, order_code: "A", part_code: "P", part_name: "p", quantity: 1, weight_kg: 1, due_date: "2027-02-08", confirmed: false };
  assert.deepEqual(lateSummary([{ ...base, late_days: 0 }, { ...base, late_days: 3 }, { ...base, late_days: 1 }]), { count: 2, maxDays: 3 });
});

test("計画に入らなかった部品を空いた枠へ入れると、未割付が減り新しい湯入れができる(v0.2.1)", async () => {
  const api = new MockApi(FIXTURE, { now: fixed });
  const before = await api.getPlan(1);
  const u = before.unassigned.find((x) => x.reason === "NO_AVAILABLE_DAY")!;
  const after = await api.createAdjustment(1, {
    kind: "move_item",
    base_version: 0,
    move_item: { order_id: u.order_id, quantity: u.quantity, from_lot_no: null, to_new_pour: { date: "2027-02-27", pour_index: 1 } },
    reason: "土曜に入れる",
  });
  assert.equal(after.pours.length, before.pours.length + 1);
  assert.ok(!after.unassigned.some((x) => x.order_id === u.order_id && x.reason === u.reason));
  // 数量は変わらない(不変条件 2)
  for (const o of after.orders) assert.equal(o.scheduled_quantity + o.unassigned_quantity, o.quantity);
  // 下限に届かない・土曜(休み)なので直すところに出る
  assert.ok(after.violations.some((v) => v.code === "LOT_OUT_OF_RANGE"));
  assert.ok(after.violations.some((v) => v.code === "DAY_NOT_AVAILABLE"));
  // 未割付より多くは入れられない
  await assert.rejects(
    api.previewAdjustment(1, { kind: "move_item", move_item: { order_id: u.order_id, quantity: 1, from_lot_no: null, to_lot_no: after.pours[0]!.lot_no }, reason: null }),
    (e: unknown) => e instanceof ApiError && e.status === 422,
  );
});

test("鍵をかけて再計算すると、直近と鍵付きを残し、急な注文を含めた新しい計画ができる(v0.3.0)", async () => {
  const api = new MockApi(FIXTURE, { now: fixed });
  const base = await api.getPlan(1);
  assert.equal(base.base_plan_id, null);
  assert.equal(base.replan_horizon_until, "2027-02-12", "今日(2/10)から 2 稼働日目は 2/12");
  assert.ok(!base.orders.some((o) => o.order_code === "RUSH01"), "元の計画に急な注文は入っていない");

  const locked = base.pours.find((p) => p.date === "2027-02-22")!;
  const v1 = await api.createAdjustment(1, { kind: "lock_pour", base_version: 0, lock_pour: { lot_no: locked.lot_no }, reason: "鍵をかける" });
  assert.equal(v1.version, 1);
  assert.ok(v1.pours.find((p) => p.lot_no === locked.lot_no)!.locked);
  assert.equal(v1.pours.find((p) => p.lot_no === locked.lot_no)!.fixed, false, "再計算でない計画の fixed は false");

  const re = await api.replanPlan(1, {});
  assert.equal(re.base_plan_id, 1);
  assert.equal(re.version, 0);
  assert.equal(re.period_from, "2027-02-10");
  assert.equal(re.fixed_until, "2027-02-12");
  const kept = re.pours.filter((p) => p.fixed);
  assert.deepEqual(
    kept.map((p) => [p.lot_no, p.date, p.fixed_reason]),
    [
      [base.pours.find((p) => p.date === "2027-02-10")!.lot_no, "2027-02-10", "HORIZON"],
      [base.pours.find((p) => p.date === "2027-02-12")!.lot_no, "2027-02-12", "HORIZON"],
      [locked.lot_no, "2027-02-22", "LOCKED"],
    ],
  );
  assert.ok(re.pours.every((p) => p.date >= "2027-02-10"), "基準日より前は済みとして入らない");
  assert.ok(re.orders.some((o) => o.order_code === "RUSH01"), "急な注文が対象に入る");
  for (const o of re.orders) assert.equal(o.scheduled_quantity + o.unassigned_quantity, o.quantity, "数量は変わらない");
  assert.equal((await api.getPlan(1)).version, 1, "元の計画は変わらない");
  assert.equal((await api.listPlans()).total, 2);

  // 同じ入力からは同じ結果
  const api2 = new MockApi(FIXTURE, { now: fixed });
  await api2.createAdjustment(1, { kind: "lock_pour", base_version: 0, lock_pour: { lot_no: locked.lot_no }, reason: "鍵をかける" });
  assert.deepEqual(await api2.replanPlan(1, {}), re);

  // 固定 0 日なら鍵付きだけ残る
  const re0 = await api.replanPlan(1, { horizon_working_days: 0 });
  assert.deepEqual(re0.pours.filter((p) => p.fixed).map((p) => p.lot_no), [locked.lot_no]);
  await assert.rejects(api.replanPlan(1, { horizon_working_days: 11 }), (e: unknown) => e instanceof ApiError && e.status === 422);
});

test("受注・部品ごとに確定すると動かせず、再計算では確定した部品を残して湯入れを埋め直す(v0.4.0)", async () => {
  const api = new MockApi(FIXTURE, { now: fixed });
  const base = await api.getPlan(1);
  assert.equal(base.confirmed_item_count, 0);
  // 2/22 の湯入れの先頭の部品だけを確定する(部品ごと)
  const pour = base.pours.find((p) => p.date === "2027-02-22")!;
  const item = pour.items[0]!;
  const v1 = await api.createAdjustment(1, {
    kind: "confirm_items",
    base_version: 0,
    confirm_items: { order_id: item.order_id, lot_no: pour.lot_no },
    reason: "確定する",
  });
  assert.equal(v1.confirmed_item_count, 1);
  const p1 = v1.pours.find((p) => p.lot_no === pour.lot_no)!;
  assert.deepEqual(p1.items.map((it) => it.confirmed), p1.items.map((it) => it.order_id === item.order_id));
  assert.equal(v1.orders.find((o) => o.order_id === item.order_id)!.confirmed_quantity, item.quantity);
  await assert.rejects(
    api.createAdjustment(1, { kind: "confirm_items", confirm_items: { order_id: item.order_id, lot_no: pour.lot_no }, reason: null }),
    (e: unknown) => e instanceof ApiError && e.status === 422,
  );
  // 確定した部品・その湯入れは動かせない
  await assert.rejects(
    api.createAdjustment(1, { kind: "move_pour", move_pour: { lot_no: pour.lot_no, to_date: "2027-02-23", to_pour_index: 1 }, reason: null }),
    (e: unknown) => e instanceof ApiError && e.status === 422,
  );

  const re = await api.replanPlan(1, { horizon_working_days: 0 });
  const kept = re.pours.find((p) => p.lot_no === pour.lot_no)!;
  assert.equal(kept.date, "2027-02-22");
  assert.equal(kept.fixed, false);
  const confirmed = kept.items.filter((it) => it.confirmed);
  assert.deepEqual(confirmed.map((it) => [it.order_id, it.quantity]), [[item.order_id, item.quantity]]);
  assert.ok(kept.total_kg >= re.settings.min_fill_kg, "残りを埋め直す");
  for (const o of re.orders) assert.equal(o.scheduled_quantity + o.unassigned_quantity, o.quantity, "数量は変わらない");

  // 受注ごと: 確定を外す
  const v2 = await api.createAdjustment(1, {
    kind: "unconfirm_items",
    base_version: 1,
    unconfirm_items: { order_id: item.order_id },
    reason: "確定を外す",
  });
  assert.equal(v2.confirmed_item_count, 0);
});

test("再計算の空欄は送らない(null はアプリ層と同じく 422)", async () => {
  assert.deepEqual(replanInputFrom({ asOf: "", horizon: "", periodTo: "", note: " " }), { note: null });
  assert.deepEqual(replanInputFrom({ asOf: "2027-02-15", horizon: "0", periodTo: "2027-02-26", note: "急ぎ" }), {
    as_of: "2027-02-15",
    horizon_working_days: 0,
    period_to: "2027-02-26",
    note: "急ぎ",
  });
  const api = new MockApi(FIXTURE, { now: fixed });
  const bad = { horizon_working_days: null } as unknown as Parameters<MockApi["replanPlan"]>[1];
  await assert.rejects(api.replanPlan(1, bad), (e: unknown) => e instanceof ApiError && e.status === 422);
});

test("記録の出力(モック): CSV の形のデータが返り、期間が逆なら 422", async () => {
  const api = new MockApi(FIXTURE, { now: fixed });
  const blob = await api.exportRecords("2026-12-01", "2026-12-07");
  assert.ok(blob.size > 0);
  await assert.rejects(api.exportRecords("2026-12-07", "2026-12-01"), (e: unknown) => e instanceof ApiError && e.status === 422);
});

test("部品と受注を登録して、その受注から計画を作れる(v0.4.0 の入力画面)", async () => {
  const api = new MockApi(FIXTURE, { now: fixed });
  const part = await api.createPart({ code: "NEW-1", name: "新しい部品", weight_kg: 2.5 });
  await assert.rejects(api.createPart({ code: "NEW-1", name: "重複", weight_kg: 1 }), (e: unknown) => e instanceof ApiError && e.status === 409);
  await assert.rejects(api.createPart({ code: "HEAVY", name: "重い", weight_kg: 121 }), (e: unknown) => e instanceof ApiError && e.status === 422);
  const order = await api.createOrder({ code: "NEWO-1", part_id: part.id, quantity: 47, due_date: "2027-02-20" });
  assert.equal(order.part_code, "NEW-1");
  assert.equal(order.status, "open");

  const plan = await api.createPlan({ period_from: "2027-02-15", period_to: "2027-02-26", order_ids: [order.id] });
  assert.equal(plan.version, 0);
  assert.equal(plan.state, "draft");
  assert.equal(plan.base_plan_id, null);
  const placed = plan.pours.flatMap((p) => p.items).filter((it) => it.order_id === order.id).reduce((a, it) => a + it.quantity, 0);
  const left = plan.unassigned.filter((u) => u.order_id === order.id).reduce((a, u) => a + u.quantity, 0);
  assert.equal(placed + left, 47, "受注の数は変わらない");
  assert.equal((await api.listPlans()).items[0]?.id, plan.id, "一覧の先頭に新しい計画");

  // 受注で使っている部品は削除せず無効にする
  await api.deletePart(part.id);
  assert.equal((await api.listParts({ q: "NEW-1" })).total, 0);
  assert.equal((await api.listParts({ q: "NEW-1", includeInactive: true })).items[0]?.is_active, false);
  await assert.rejects(api.createOrder({ code: "NEWO-2", part_id: part.id, quantity: 1, due_date: "2027-02-20" }), (e: unknown) => e instanceof ApiError && e.status === 422);

  // 出荷済みにした受注は、すべての受注で作るときに入らない
  await api.updateOrder(order.id, { status: "closed" });
  const all = await api.createPlan({ period_from: "2027-02-15", period_to: "2027-02-26", order_ids: null });
  assert.ok(!all.orders.some((o) => o.order_id === order.id));
});

test("計画の作成: 期間が長すぎる・湯入れできる日がないと 422", async () => {
  const api = new MockApi(FIXTURE, { now: fixed });
  await assert.rejects(api.createPlan({ period_from: "2027-01-01", period_to: "2027-04-30" }), (e: unknown) => e instanceof ApiError && e.status === 422);
  await assert.rejects(api.createPlan({ period_from: "2027-02-14", period_to: "2027-02-14" }), (e: unknown) => e instanceof ApiError && e.status === 422, "日曜だけ");
});

test("湯入れ条件と単価を変えると、これから作る計画から使う(作った計画の写しは変わらない)", async () => {
  const api = new MockApi(FIXTURE, { now: fixed });
  const before = await api.getPlan(1);
  const s = await api.updatePlantSettings({ pour_capacity_kg: 100, remainder_tolerance_rate: 0.05, default_pours_per_day: 2, note: "テスト" });
  assert.equal(s.min_fill_kg, 95);
  assert.equal(s.fixed_working_days, 2, "省略したら今の値のまま");
  await api.updatePricing({ unit_price_yen_per_kg: null, remelt_loss_rate: 0.05 });
  const pricing = await api.getPricing();
  assert.equal(pricing.current.unit_price_yen_per_kg, null);
  assert.equal(pricing.history.length, 2);
  assert.deepEqual((await api.getPlan(1)).settings, before.settings, "作った計画の写しは変わらない");
  const plan = await api.createPlan({ period_from: "2027-02-15", period_to: "2027-02-26" });
  assert.equal(plan.settings.pour_capacity_kg, 100);
  assert.equal(plan.evaluation.loss_amount_yen, null, "単価が未設定なら金額は null");
  assert.ok(plan.pours.every((p) => p.total_kg <= 100));
  await assert.rejects(api.updatePlantSettings({ pour_capacity_kg: 1, remainder_tolerance_rate: 0.03, default_pours_per_day: 1 }), (e: unknown) => e instanceof ApiError && e.status === 422, "重い部品がある");
});

test("祝日を足す・名前を変える・消すと、カレンダーの既定の稼働に出る", async () => {
  const api = new MockApi(FIXTURE, { now: fixed });
  const y2027 = await api.listHolidays(2027);
  assert.ok(y2027.items.length >= 16);
  assert.ok(y2027.items.every((x) => x.is_builtin));
  assert.deepEqual((await api.listHolidays(2028)).items, [], "2028 年は同梱していない");

  // 平日(2027-02-15 月)を会社の休みにする
  const before = (await api.getCalendar("2027-02-15", "2027-02-15")).days[0]!;
  assert.equal(before.default_working, true);
  const added = await api.upsertHoliday("2027-02-15", "創立記念日");
  assert.deepEqual(added, { date: "2027-02-15", name: "創立記念日", is_builtin: false });
  const after = (await api.getCalendar("2027-02-15", "2027-02-15")).days[0]!;
  assert.equal(after.holiday_name, "創立記念日");
  assert.equal(after.default_working, false);
  assert.equal(after.pour_count, 0);

  // 同梱の祝日の名前を変えても同梱のまま
  const renamed = await api.upsertHoliday("2027-02-11", "建国記念日(工場休み)");
  assert.equal(renamed.is_builtin, true);

  // 同梱の祝日を消すと稼働日になる
  await api.deleteHoliday("2027-02-23");
  const d23 = (await api.getCalendar("2027-02-23", "2027-02-23")).days[0]!;
  assert.equal(d23.holiday_name, null);
  assert.equal(d23.default_working, true);
  await assert.rejects(api.deleteHoliday("2027-02-23"), (e: unknown) => e instanceof ApiError && e.status === 404);
  await assert.rejects(api.upsertHoliday("2027-03-01", " "), (e: unknown) => e instanceof ApiError && e.code === "VALIDATION_ERROR");
  await assert.rejects(api.listHolidays(2025), (e: unknown) => e instanceof ApiError && e.status === 422);
});
