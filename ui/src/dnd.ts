// ドラッグの元と先から、アプリ API に送る手直し(AdjustmentInput)を決める。
// 種類の対応は契約(AdjustmentInput の説明)のとおり:
//   湯入れ → 空いた枠 = move_pour、湯入れ → 別の湯入れ = swap_pours、
//   部品 → 別の湯入れ = move_item(to_lot_no)、部品 → 空いた枠 = move_item(to_new_pour)。
//   計画に入らなかった部品 → 湯入れ・空いた枠 = move_item(from_lot_no = null。v0.2.1)。

import type { AdjustmentInput } from "./api.js";

export type DragSource =
  | { type: "pour"; lot_no: string; date: string; pour_index: number }
  | { type: "item"; lot_no: string; order_id: number; quantity: number }
  | { type: "unassigned"; order_id: number; quantity: number };

export type DropTarget =
  | { type: "pour"; lot_no: string; date: string; pour_index: number }
  | { type: "slot"; date: string; pour_index: number };

/** 何も変わらない組み合わせなら null */
export function adjustmentFor(
  source: DragSource,
  target: DropTarget,
  baseVersion: number,
  quantity?: number,
): AdjustmentInput | null {
  if (source.type === "pour") {
    if (target.type === "pour") {
      if (target.lot_no === source.lot_no) return null;
      return { kind: "swap_pours", base_version: baseVersion, swap_pours: { lot_no_a: source.lot_no, lot_no_b: target.lot_no }, reason: null };
    }
    if (target.date === source.date && target.pour_index === source.pour_index) return null;
    return {
      kind: "move_pour",
      base_version: baseVersion,
      move_pour: { lot_no: source.lot_no, to_date: target.date, to_pour_index: target.pour_index },
      reason: null,
    };
  }
  const q = Math.min(Math.max(1, Math.floor(quantity ?? source.quantity)), source.quantity);
  const from = source.type === "item" ? source.lot_no : null;
  if (target.type === "pour") {
    if (target.lot_no === from) return null;
    return {
      kind: "move_item",
      base_version: baseVersion,
      move_item: { order_id: source.order_id, quantity: q, from_lot_no: from, to_lot_no: target.lot_no, to_new_pour: null },
      reason: null,
    };
  }
  return {
    kind: "move_item",
    base_version: baseVersion,
    move_item: {
      order_id: source.order_id,
      quantity: q,
      from_lot_no: from,
      to_lot_no: null,
      to_new_pour: { date: target.date, pour_index: target.pour_index },
    },
    reason: null,
  };
}

/** 同じ手直しかどうか(ドラッグ中に同じ先へのプレビューを繰り返さないため) */
export function sameAdjustment(a: AdjustmentInput | null, b: AdjustmentInput | null): boolean {
  return JSON.stringify(a) === JSON.stringify(b);
}

/** 手直しの説明(確認ダイアログと履歴に出す) */
export function describeAdjustment(input: AdjustmentInput, orderCode?: (id: number) => string): string {
  switch (input.kind) {
    case "move_pour": {
      const m = input.move_pour;
      return m ? `湯入れ ${m.lot_no} を ${m.to_date} の ${m.to_pour_index} 回目へ動かす` : "湯入れを動かす";
    }
    case "swap_pours": {
      const m = input.swap_pours;
      return m ? `湯入れ ${m.lot_no_a} と ${m.lot_no_b} の日を入れ替える` : "湯入れを入れ替える";
    }
    case "move_item": {
      const m = input.move_item;
      if (!m) return "部品を動かす";
      const code = orderCode ? orderCode(m.order_id) : `受注 ${m.order_id}`;
      const to = m.to_lot_no ? `湯入れ ${m.to_lot_no}` : `${m.to_new_pour?.date} の ${m.to_new_pour?.pour_index} 回目(新しい湯入れ)`;
      const src = m.from_lot_no ? `${m.from_lot_no} から` : "計画に入らなかった分から";
      return `${code} の部品 ${m.quantity} 個を ${src} ${to} へ動かす`;
    }
    case "revert":
      return `版 ${input.revert?.to_version ?? "?"} の状態に戻す`;
    case "lock_pour":
      return `湯入れ ${input.lock_pour?.lot_no ?? "?"} に鍵をかける`;
    case "unlock_pour":
      return `湯入れ ${input.unlock_pour?.lot_no ?? "?"} の鍵を外す`;
    case "confirm_items":
    case "unconfirm_items": {
      const m = input.kind === "confirm_items" ? input.confirm_items : input.unconfirm_items;
      const verb = input.kind === "confirm_items" ? "確定する" : "確定を外す";
      if (!m) return `部品を${verb}`;
      const code = orderCode ? orderCode(m.order_id) : `受注 ${m.order_id}`;
      return m.lot_no ? `湯入れ ${m.lot_no} の ${code} の部品を${verb}` : `受注 ${code} の部品をすべて${verb}`;
    }
  }
}

/** 手直しで影響を受ける湯入れ(プレビューで前後を見せる) */
export function affectedLots(input: AdjustmentInput): string[] {
  switch (input.kind) {
    case "move_pour":
      return input.move_pour ? [input.move_pour.lot_no] : [];
    case "swap_pours":
      return input.swap_pours ? [input.swap_pours.lot_no_a, input.swap_pours.lot_no_b] : [];
    case "move_item": {
      const m = input.move_item;
      if (!m) return [];
      return [m.from_lot_no, m.to_lot_no].filter((x): x is string => !!x);
    }
    case "lock_pour":
      return input.lock_pour ? [input.lock_pour.lot_no] : [];
    case "unlock_pour":
      return input.unlock_pour ? [input.unlock_pour.lot_no] : [];
    case "confirm_items":
    case "unconfirm_items": {
      const m = input.kind === "confirm_items" ? input.confirm_items : input.unconfirm_items;
      return m?.lot_no ? [m.lot_no] : [];
    }
    case "revert":
      return [];
  }
}

/**
 * 手直しの履歴から「元に戻す」の戻り先(版)の積み重ねを作り直す。画面を開き直したり計画を切り替えたりしても、
 * 続けて元に戻せるようにする。手直しのたびにその前の版を積み、revert ではその版以降を降ろす(画面での操作と同じ)。
 */
export function undoStackFrom(items: readonly { version: number; kind: string; detail: Record<string, unknown> }[]): number[] {
  const stack: number[] = [];
  for (const a of [...items].sort((x, y) => x.version - y.version)) {
    if (a.kind === "revert") {
      const to = Number(a.detail["to_version"]);
      while (stack.length > 0 && (stack[stack.length - 1] as number) >= to) stack.pop();
    } else {
      stack.push(a.version - 1);
    }
  }
  return stack;
}
