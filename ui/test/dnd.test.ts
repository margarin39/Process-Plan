import assert from "node:assert/strict";
import { test } from "node:test";
import { adjustmentFor, affectedLots, describeAdjustment, undoStackFrom } from "../src/dnd.js";

const pour = { type: "pour", lot_no: "L0001", date: "2027-02-08", pour_index: 1 } as const;
const item = { type: "item", lot_no: "L0001", order_id: 7, quantity: 9 } as const;

test("湯入れを空いた枠へ → move_pour", () => {
  const a = adjustmentFor(pour, { type: "slot", date: "2027-02-11", pour_index: 1 }, 3);
  assert.deepEqual(a, {
    kind: "move_pour",
    base_version: 3,
    move_pour: { lot_no: "L0001", to_date: "2027-02-11", to_pour_index: 1 },
    reason: null,
  });
});

test("湯入れを別の湯入れへ → swap_pours", () => {
  const a = adjustmentFor(pour, { type: "pour", lot_no: "L0002", date: "2027-02-09", pour_index: 1 }, 0);
  assert.equal(a?.kind, "swap_pours");
  assert.deepEqual(a?.swap_pours, { lot_no_a: "L0001", lot_no_b: "L0002" });
});

test("自分自身や同じ枠へは何もしない", () => {
  assert.equal(adjustmentFor(pour, { type: "pour", lot_no: "L0001", date: "2027-02-08", pour_index: 1 }, 0), null);
  assert.equal(adjustmentFor(pour, { type: "slot", date: "2027-02-08", pour_index: 1 }, 0), null);
  assert.equal(adjustmentFor(item, { type: "pour", lot_no: "L0001", date: "2027-02-08", pour_index: 1 }, 0), null);
});

test("部品を別の湯入れへ → move_item(to_lot_no)", () => {
  const a = adjustmentFor(item, { type: "pour", lot_no: "L0002", date: "2027-02-09", pour_index: 1 }, 1);
  assert.deepEqual(a?.move_item, { order_id: 7, quantity: 9, from_lot_no: "L0001", to_lot_no: "L0002", to_new_pour: null });
  assert.deepEqual(affectedLots(a!), ["L0001", "L0002"]);
});

test("部品を空いた枠へ → move_item(to_new_pour)、数は 1〜持っている数に収める", () => {
  const target = { type: "slot", date: "2027-02-27", pour_index: 1 } as const;
  const a = adjustmentFor(item, target, 1, 4);
  assert.deepEqual(a?.move_item, { order_id: 7, quantity: 4, from_lot_no: "L0001", to_lot_no: null, to_new_pour: { date: "2027-02-27", pour_index: 1 } });
  assert.equal(adjustmentFor(item, target, 1, 99)?.move_item?.quantity, 9);
  assert.equal(adjustmentFor(item, target, 1, 0)?.move_item?.quantity, 1);
});

test("説明文", () => {
  const a = adjustmentFor(item, { type: "pour", lot_no: "L0002", date: "2027-02-09", pour_index: 1 }, 1)!;
  assert.equal(describeAdjustment(a, () => "BO0007"), "BO0007 の部品 9 個を L0001 から 湯入れ L0002 へ動かす");
});

test("計画に入らなかった部品を湯入れ・空いた枠へ → move_item(from_lot_no = null)", () => {
  const u = { type: "unassigned", order_id: 52, quantity: 6 } as const;
  const a = adjustmentFor(u, { type: "pour", lot_no: "L0013", date: "2027-02-26", pour_index: 1 }, 2);
  assert.deepEqual(a?.move_item, { order_id: 52, quantity: 6, from_lot_no: null, to_lot_no: "L0013", to_new_pour: null });
  assert.deepEqual(affectedLots(a!), ["L0013"]);
  assert.equal(describeAdjustment(a!, () => "BO0052"), "BO0052 の部品 6 個を 計画に入らなかった分から 湯入れ L0013 へ動かす");
  const b = adjustmentFor(u, { type: "slot", date: "2027-02-27", pour_index: 1 }, 2, 2);
  assert.deepEqual(b?.move_item?.to_new_pour, { date: "2027-02-27", pour_index: 1 });
  assert.equal(b?.move_item?.quantity, 2);
});

test("鍵の説明と影響する湯入れ", () => {
  const a = { kind: "lock_pour", lock_pour: { lot_no: "L0003" }, reason: null } as const;
  assert.equal(describeAdjustment(a), "湯入れ L0003 に鍵をかける");
  assert.deepEqual(affectedLots(a), ["L0003"]);
  assert.equal(describeAdjustment({ kind: "unlock_pour", unlock_pour: { lot_no: "L0003" }, reason: null }), "湯入れ L0003 の鍵を外す");
});

test("手直しの履歴から「元に戻す」の戻り先を作り直す(開き直しても戻せる)", () => {
  const mv = (version: number) => ({ version, kind: "move_pour", detail: {} });
  const rv = (version: number, to: number) => ({ version, kind: "revert", detail: { to_version: to } });
  assert.deepEqual(undoStackFrom([]), []);
  assert.deepEqual(undoStackFrom([mv(1), mv(2)]), [0, 1]);
  // 1 を記録 → 2 を記録 → 元に戻す(版 1 へ、版 3 になる)→ 鍵(版 4)
  assert.deepEqual(undoStackFrom([mv(1), mv(2), rv(3, 1), { version: 4, kind: "lock_pour", detail: { lot_no: "L0001" } }]), [0, 3]);
  // 並びが逆でも版の順に読む
  assert.deepEqual(undoStackFrom([rv(3, 1), mv(2), mv(1)]), [0]);
});
