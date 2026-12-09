// アプリ API のモック(UI 開発用。?mock=1 のときだけ読み込む)。
// アプリ層とエンジンができるまで、画面を契約どおりの形で動かすためのもの。
// ここの集計(合計 kg、遅れ日数、violations、再計算の詰め方)は契約の説明を真似た簡易版で、本物の計算ではない。
// 本番の画面はこのファイルを読み込まない(main.ts が動的 import する)。
import {
  ApiError,
  type Adjustment,
  type AdjustmentInput,
  type Api,
  type CalendarDay,
  type CalendarOverrideInput,
  type Evaluation,
  type Health,
  type Holiday,
  type Order,
  type OrderInput,
  type OrderPatch,
  type OrderQuery,
  type Page,
  type Part,
  type PartInput,
  type PartPatch,
  type Plan,
  type PlanCreateInput,
  type PlantSettings,
  type PlantSettingsInput,
  type Pricing,
  type PricingInput,
  type PlanOrder,
  type PlanSummary,
  type Pour,
  type ReplanInput,
  type UnassignedItem,
  type Violation,
} from "../api.js";
import { addDays, isoWeekday } from "../dates.js";
import { BUILTIN_HOLIDAYS } from "./holidays.js";
import type { MockFixture, MockOrder } from "./types.js";

interface LotState {
  lot_no: string;
  date: string;
  pour_index: number;
  locked: boolean;
  /** この計画を作るときに固定として残した */
  fixed: boolean;
  fixed_reason: "LOCKED" | "HORIZON" | null;
  /** confirmed: 受注・部品ごとに確定した部品(v0.4.0) */
  items: { order_id: number; quantity: number; confirmed?: boolean }[];
}

interface VersionState {
  lots: LotState[];
  unassigned: { order_id: number; quantity: number; reason: "CANNOT_FILL" | "NO_AVAILABLE_DAY" }[];
}

/** 計画を作ったときの湯入れ条件・単価(写し) */
interface PlanSettings {
  pour_capacity_kg: number;
  min_fill_kg: number;
  unit_price_yen_per_kg: number | null;
  remelt_loss_rate: number | null;
}

interface OrderRec extends MockOrder {
  status: "open" | "closed";
  note: string | null;
  created_at: string;
  updated_at: string;
  /** 削除した(過去の計画の表示のために残す) */
  deleted: boolean;
}

interface PartRec {
  id: number;
  code: string;
  name: string;
  weight_g: number;
  is_active: boolean;
  note: string | null;
  created_at: string;
  updated_at: string;
}

interface PlanState {
  id: number;
  settings: PlanSettings;
  created_at: string;
  period_from: string;
  period_to: string;
  base_plan_id: number | null;
  fixed_until: string | null;
  /** この計画の対象の受注と数量(再計算では済んだ分を差し引いた数) */
  quantities: Map<number, number>;
  versions: VersionState[];
  adjustments: Adjustment[];
  confirmedAt: string | null;
}

interface DayState {
  date: string;
  holiday_name: string | null;
  override: CalendarOverrideInput | null;
}

const WEIGHTS = { unfilled: 1_000_000, lateness: 1000, remainder: 1 };
const CODE_RE = /^[A-Za-z0-9._-]+$/;
const FIXTURE_TIME = "2026-12-06T09:00:00+09:00";

function clone<T>(v: T): T {
  return JSON.parse(JSON.stringify(v)) as T;
}

function round3(v: number): number {
  return Math.round(v * 1000) / 1000;
}

function err(status: number, code: ApiError["code"], message: string): ApiError {
  return new ApiError(status, { error: { code, message } });
}

function invalid(field: string, message: string): ApiError {
  return new ApiError(422, { error: { code: "VALIDATION_ERROR", message: "入力に誤りがあります", fields: [{ field, message }] } });
}

export interface MockOptions {
  /** 応答までの待ち時間(ms)。画面で読み込み中の表示を確かめるため */
  latencyMs?: number;
  /** 時刻(記録用)。テストで固定する */
  now?: () => string;
}

export class MockApi implements Api {
  readonly isMock = true;
  private readonly orders = new Map<number, OrderRec>();
  private readonly parts = new Map<number, PartRec>();
  private plant: Omit<PlantSettings, "min_fill_kg">;
  private readonly pricing: Pricing[] = [];
  private readonly days = new Map<string, DayState>();
  /** 祝日(アプリ層の holidays 表)。カレンダーの holiday_name はここから引く */
  private readonly holidays = new Map<string, Holiday>();
  private readonly plans: PlanState[] = [];
  private adjustmentSeq = 0;
  private readonly latencyMs: number;
  private readonly now: () => string;

  constructor(private readonly fx: MockFixture, opts: MockOptions = {}) {
    this.latencyMs = opts.latencyMs ?? 0;
    this.now = opts.now ?? (() => new Date().toISOString());
    this.plant = {
      pour_capacity_kg: fx.settings.pour_capacity_kg,
      remainder_tolerance_rate: round3(1 - fx.settings.min_fill_kg / fx.settings.pour_capacity_kg),
      default_pours_per_day: fx.settings.default_pours_per_day,
      fixed_working_days: 2,
      updated_at: FIXTURE_TIME,
    };
    this.pricing.push({
      unit_price_yen_per_kg: fx.settings.unit_price_yen_per_kg,
      remelt_loss_rate: fx.settings.remelt_loss_rate,
      note: "ダミーデータ",
      created_at: FIXTURE_TIME,
    });
    for (const o of fx.orders) {
      this.orders.set(o.id, { ...o, status: "open", note: null, created_at: FIXTURE_TIME, updated_at: FIXTURE_TIME, deleted: false });
      if (!this.parts.has(o.part_id)) {
        this.parts.set(o.part_id, {
          id: o.part_id,
          code: o.part_code,
          name: o.part_name,
          weight_g: o.weight_g,
          is_active: true,
          note: null,
          created_at: FIXTURE_TIME,
          updated_at: FIXTURE_TIME,
        });
      }
    }
    for (const [date, name] of BUILTIN_HOLIDAYS) this.holidays.set(date, { date, name, is_builtin: true });
    for (const d of fx.days) {
      this.days.set(d.date, { ...d, override: d.override ? { ...d.override } : null });
      if (d.holiday_name !== null && !this.holidays.has(d.date)) this.holidays.set(d.date, { date: d.date, name: d.holiday_name, is_builtin: true });
    }
    this.plans.push({
      id: 1,
      settings: this.settingsSnapshot(),
      created_at: FIXTURE_TIME,
      period_from: fx.period_from,
      period_to: fx.period_to,
      base_plan_id: null,
      fixed_until: null,
      quantities: new Map(fx.orders.filter((o) => !o.added_after_plan).map((o) => [o.id, o.quantity])),
      versions: [
        {
          lots: fx.lots.map((l) => ({
            lot_no: l.lot_no,
            date: l.date,
            pour_index: l.pour_index,
            locked: false,
            fixed: false,
            fixed_reason: null,
            items: l.items.map((it) => ({ order_id: it[0] ?? 0, quantity: it[1] ?? 0 })),
          })),
          unassigned: fx.unassigned.map((u) => ({
            order_id: u.order_id,
            quantity: u.quantity,
            reason: u.reason === "CANNOT_FILL" ? "CANNOT_FILL" : "NO_AVAILABLE_DAY",
          })),
        },
      ],
      adjustments: [],
      confirmedAt: null,
    });
  }

  private async wait(): Promise<void> {
    if (this.latencyMs > 0) await new Promise((r) => setTimeout(r, this.latencyMs));
  }

  private plan(id: number): PlanState {
    const p = this.plans.find((x) => x.id === id);
    if (!p) throw err(404, "NOT_FOUND", "計画が見つかりません");
    return p;
  }

  // ---- カレンダー ----

  private dayAvailability(d: DayState): { default_working: boolean; is_available: boolean; pour_count: number } {
    const weekday = isoWeekday(d.date);
    const default_working = weekday <= 5 && !this.holidays.has(d.date);
    const is_available = d.override ? d.override.is_working : default_working;
    const pour_count = is_available ? d.override?.pour_count ?? this.plant.default_pours_per_day : 0;
    return { default_working, is_available, pour_count };
  }

  private dayState(date: string): DayState {
    return this.days.get(date) ?? { date, holiday_name: null, override: null };
  }

  private toCalendarDay(date: string, plan: Plan | null): CalendarDay {
    const d = this.dayState(date);
    const a = this.dayAvailability(d);
    const bad = new Set((plan?.violations ?? []).map((v) => v.lot_no).filter((x): x is string => !!x));
    return {
      date,
      weekday: isoWeekday(date),
      holiday_name: this.holidays.get(date)?.name ?? null,
      default_working: a.default_working,
      override: d.override,
      is_available: a.is_available,
      pour_count: a.pour_count,
      pours: (plan?.pours ?? [])
        .filter((p) => p.date === date)
        .map((p) => ({
          plan_id: plan?.id ?? 0,
          plan_state: plan?.state ?? "draft",
          pour_index: p.pour_index,
          lot_no: p.lot_no,
          total_kg: p.total_kg,
          has_late: p.items.some((it) => it.late_days > 0),
          has_violation: bad.has(p.lot_no),
          locked: p.locked,
          fixed: p.fixed,
        })),
    };
  }

  private isAvailable(date: string): boolean {
    return this.dayAvailability(this.dayState(date)).is_available;
  }

  /** from から数えて n 番目の稼働日(from が稼働日なら 1 番目)。to を越えたら null */
  private nthWorkingDay(from: string, n: number, to: string): string | null {
    if (n <= 0) return null;
    let count = 0;
    for (let d = from; d <= to; d = addDays(d, 1)) {
      if (this.isAvailable(d) && ++count === n) return d;
    }
    return null;
  }

  /** 納期の翌日から date までの稼働日数(モック用の近似) */
  private lateDays(due: string, date: string): number {
    if (date <= due) return 0;
    let n = 0;
    for (const d of this.days.keys()) if (d > due && d <= date && this.isAvailable(d)) n++;
    return n;
  }

  // ---- 計画の組み立て ----

  private order(id: number): OrderRec {
    const o = this.orders.get(id);
    if (!o) throw err(422, "VALIDATION_ERROR", `受注 ${id} がありません`);
    return o;
  }

  private build(ps: PlanState, vs: VersionState, version: number): Plan {
    const s = ps.settings;
    const cap = s.pour_capacity_kg;
    const money = (rem: number) => ({
      remelt_amount_yen: s.unit_price_yen_per_kg === null ? null : Math.round(rem * s.unit_price_yen_per_kg),
      loss_amount_yen:
        s.unit_price_yen_per_kg === null || s.remelt_loss_rate === null
          ? null
          : Math.round(rem * s.unit_price_yen_per_kg * s.remelt_loss_rate),
    });

    const lots = [...vs.lots].sort((a, b) => (a.date === b.date ? a.pour_index - b.pour_index : a.date < b.date ? -1 : 1));
    const pours: Pour[] = lots.map((l) => {
      const items = l.items.map((it) => {
        const o = this.order(it.order_id);
        return {
          order_id: o.id,
          order_code: o.code,
          part_code: o.part_code,
          part_name: o.part_name,
          quantity: it.quantity,
          weight_kg: round3((o.weight_g * it.quantity) / 1000),
          due_date: o.due_date,
          late_days: this.lateDays(o.due_date, l.date),
          confirmed: !!it.confirmed,
        };
      });
      const total = round3(items.reduce((a, it) => a + it.weight_kg, 0));
      const rem = round3(Math.max(0, cap - total));
      return {
        date: l.date,
        pour_index: l.pour_index,
        lot_no: l.lot_no,
        total_kg: total,
        remainder_kg: rem,
        remainder_rate: rem / cap,
        items,
        money: money(rem),
        locked: l.locked,
        fixed: l.fixed,
        fixed_reason: l.fixed ? l.fixed_reason : null,
      };
    });

    const unassigned: UnassignedItem[] = vs.unassigned.map((u) => {
      const o = this.order(u.order_id);
      return {
        order_id: o.id,
        order_code: o.code,
        part_code: o.part_code,
        part_name: o.part_name,
        quantity: u.quantity,
        weight_kg: round3((o.weight_g * u.quantity) / 1000),
        reason: u.reason,
      };
    });

    const orders: PlanOrder[] = [...ps.quantities.entries()].map(([id, quantity]) => {
      const o = this.order(id);
      const scheduled = pours.flatMap((p) => p.items.filter((it) => it.order_id === o.id).map((it) => ({ p, it })));
      const scheduled_quantity = scheduled.reduce((a, x) => a + x.it.quantity, 0);
      const unassigned_quantity = quantity - scheduled_quantity;
      const last = scheduled.reduce<string | null>((a, x) => (a === null || x.p.date > a ? x.p.date : a), null);
      const completion_date = unassigned_quantity === 0 ? last : null;
      return {
        order_id: o.id,
        order_code: o.code,
        due_date: o.due_date,
        quantity,
        scheduled_quantity,
        unassigned_quantity,
        completion_date,
        late_days: completion_date === null ? null : this.lateDays(o.due_date, completion_date),
        confirmed_quantity: scheduled.filter((x) => x.it.confirmed).reduce((a, x) => a + x.it.quantity, 0),
      };
    });

    const violations: Violation[] = [];
    const slots = new Map<string, string>();
    for (const p of pours) {
      if (p.total_kg < s.min_fill_kg || p.total_kg > cap) {
        const what = p.total_kg < s.min_fill_kg ? `下限 ${s.min_fill_kg}kg に届きません` : `上限 ${cap}kg を超えます`;
        violations.push({
          code: "LOT_OUT_OF_RANGE",
          message: `${p.lot_no} は ${p.total_kg.toFixed(3)}kg で、${what}`,
          date: p.date,
          pour_index: p.pour_index,
          lot_no: p.lot_no,
          order_id: null,
          total_kg: p.total_kg,
        });
      }
      const day = this.dayAvailability(this.dayState(p.date));
      if (!day.is_available) {
        violations.push({
          code: "DAY_NOT_AVAILABLE",
          message: `${p.date} は湯入れに使えない日です(${p.lot_no})`,
          date: p.date,
          pour_index: p.pour_index,
          lot_no: p.lot_no,
        });
      } else if (p.pour_index > day.pour_count) {
        violations.push({
          code: "POUR_SLOT_FULL",
          message: `${p.date} の湯入れは ${day.pour_count} 回までです(${p.lot_no} は ${p.pour_index} 回目)`,
          date: p.date,
          pour_index: p.pour_index,
          lot_no: p.lot_no,
        });
      }
      const key = `${p.date}#${p.pour_index}`;
      const other = slots.get(key);
      if (other) {
        violations.push({
          code: "DUPLICATE_SLOT",
          message: `${p.date} の ${p.pour_index} 回目に ${other} と ${p.lot_no} が重なっています`,
          date: p.date,
          pour_index: p.pour_index,
          lot_no: p.lot_no,
        });
      } else slots.set(key, p.lot_no);
    }

    const evaluation = this.evaluate(pours, unassigned, orders, cap);
    const baseline = version === 0 ? evaluation : this.build(ps, ps.versions[0] as VersionState, 0).evaluation;
    const diffYen = (a: number | null, b: number | null) => (a === null || b === null ? null : a - b);
    const today = this.fx.today;
    return {
      id: ps.id,
      created_at: ps.created_at,
      period_from: ps.period_from,
      period_to: ps.period_to,
      state: ps.confirmedAt ? "confirmed" : "draft",
      confirmed_item_count: pours.reduce((a, p) => a + p.items.filter((it) => it.confirmed).length, 0),
      version,
      engine_version: "mock",
      settings: {
        pour_capacity_kg: cap,
        min_fill_kg: s.min_fill_kg,
        unit_price_yen_per_kg: s.unit_price_yen_per_kg,
        remelt_loss_rate: s.remelt_loss_rate,
      },
      pours,
      unassigned,
      orders,
      evaluation,
      baseline_evaluation: baseline,
      difference: {
        objective_total: baseline.objective.total - evaluation.objective.total,
        remainder_kg: round3(baseline.total_remainder_kg - evaluation.total_remainder_kg),
        remelt_amount_yen: diffYen(baseline.remelt_amount_yen, evaluation.remelt_amount_yen),
        loss_amount_yen: diffYen(baseline.loss_amount_yen, evaluation.loss_amount_yen),
      },
      violations,
      confirmed_at: ps.confirmedAt,
      base_plan_id: ps.base_plan_id,
      fixed_until: ps.fixed_until,
      replan_horizon_until: this.nthWorkingDay(today, this.plant.fixed_working_days, ps.period_to),
    };
  }

  private evaluate(pours: Pour[], unassigned: UnassignedItem[], orders: PlanOrder[], cap: number): Evaluation {
    const total_metal_kg = round3(pours.reduce((a, p) => a + p.total_kg, 0));
    const total_remainder_kg = round3(pours.reduce((a, p) => a + p.remainder_kg, 0));
    const unassigned_kg = round3(unassigned.reduce((a, u) => a + u.weight_kg, 0));
    const late = orders.filter((o) => (o.late_days ?? 0) > 0);
    const total_late_days = late.reduce((a, o) => a + (o.late_days ?? 0), 0);
    const sumYen = (k: "remelt_amount_yen" | "loss_amount_yen") =>
      pours.some((p) => p.money[k] === null) ? null : pours.reduce((a, p) => a + (p.money[k] ?? 0), 0);
    const objective = {
      unfilled: Math.round(unassigned_kg * 1000) * WEIGHTS.unfilled,
      lateness: total_late_days * WEIGHTS.lateness,
      remainder: Math.round(total_remainder_kg * 1000) * WEIGHTS.remainder,
      total: 0,
    };
    objective.total = objective.unfilled + objective.lateness + objective.remainder;
    return {
      pour_count: pours.length,
      total_metal_kg,
      total_remainder_kg,
      remainder_rate: pours.length === 0 ? null : total_remainder_kg / (cap * pours.length),
      unassigned_kg,
      late_order_count: late.length,
      total_late_days,
      max_late_days: late.reduce((a, o) => Math.max(a, o.late_days ?? 0), 0),
      objective,
      remelt_amount_yen: pours.length === 0 ? null : sumYen("remelt_amount_yen"),
      loss_amount_yen: pours.length === 0 ? null : sumYen("loss_amount_yen"),
    };
  }

  private current(ps: PlanState): { vs: VersionState; version: number } {
    const version = ps.versions.length - 1;
    return { vs: ps.versions[version] as VersionState, version };
  }

  private latest(ps: PlanState): Plan {
    const { vs, version } = this.current(ps);
    return this.build(ps, vs, version);
  }

  /** 新しいロット番号(すべての計画・版と extra の中で一番大きい番号の次) */
  private nextLotNo(extra: LotState[] = []): string {
    let max = 0;
    const see = (l: LotState) => (max = Math.max(max, Number(l.lot_no.replace(/\D/g, "")) || 0));
    for (const p of this.plans) for (const v of p.versions) v.lots.forEach(see);
    extra.forEach(see);
    return `L${String(max + 1).padStart(4, "0")}`;
  }

  /** 手直しを当てた新しい状態を返す(記録はしない) */
  private apply(ps: PlanState, input: AdjustmentInput): VersionState {
    if (ps.confirmedAt) throw err(409, "CONFLICT", "確定済みの計画は手直しできません");
    const { vs, version } = this.current(ps);
    if (input.base_version !== undefined && input.base_version !== version) {
      throw err(409, "CONFLICT", "計画がほかの操作で更新されています。表示を読み直してください");
    }
    const next = clone(vs);
    const lot = (no: string) => {
      const l = next.lots.find((x) => x.lot_no === no);
      if (!l) throw err(422, "VALIDATION_ERROR", `湯入れ ${no} がありません`);
      return l;
    };
    const noConfirmed = (l: LotState) => {
      if (l.items.some((it) => it.confirmed)) {
        throw err(422, "VALIDATION_ERROR", `確定した部品のある湯入れ ${l.lot_no} は動かせません。先に確定を外してください`);
      }
    };
    switch (input.kind) {
      case "confirm_items":
      case "unconfirm_items": {
        const on = input.kind === "confirm_items";
        const m = on ? input.confirm_items : input.unconfirm_items;
        if (!m) throw err(422, "VALIDATION_ERROR", `${input.kind} がありません`);
        const targets = next.lots
          .filter((l) => !m.lot_no || l.lot_no === m.lot_no)
          .flatMap((l) => l.items.filter((it) => it.order_id === m.order_id));
        if (targets.length === 0) throw err(422, "VALIDATION_ERROR", "その受注の部品は計画に入っていません");
        if (on && targets.every((it) => it.confirmed)) throw err(422, "VALIDATION_ERROR", "すでに確定しています");
        if (!on && !targets.some((it) => it.confirmed)) throw err(422, "VALIDATION_ERROR", "確定していません");
        for (const it of targets) it.confirmed = on;
        return next;
      }
      case "move_pour": {
        const m = input.move_pour;
        if (!m) throw err(422, "VALIDATION_ERROR", "move_pour がありません");
        const l = lot(m.lot_no);
        noConfirmed(l);
        l.date = m.to_date;
        l.pour_index = m.to_pour_index;
        return next;
      }
      case "swap_pours": {
        const m = input.swap_pours;
        if (!m) throw err(422, "VALIDATION_ERROR", "swap_pours がありません");
        const a = lot(m.lot_no_a);
        const b = lot(m.lot_no_b);
        noConfirmed(a);
        noConfirmed(b);
        [a.date, b.date] = [b.date, a.date];
        [a.pour_index, b.pour_index] = [b.pour_index, a.pour_index];
        return next;
      }
      case "lock_pour":
      case "unlock_pour": {
        const m = input.kind === "lock_pour" ? input.lock_pour : input.unlock_pour;
        if (!m) throw err(422, "VALIDATION_ERROR", `${input.kind} がありません`);
        lot(m.lot_no).locked = input.kind === "lock_pour";
        return next;
      }
      case "move_item": {
        const m = input.move_item;
        if (!m) throw err(422, "VALIDATION_ERROR", "move_item がありません");
        if (!!m.to_lot_no === !!m.to_new_pour) {
          throw err(422, "VALIDATION_ERROR", "移し先は湯入れか空いた枠のどちらか一方を指定してください");
        }
        if (m.from_lot_no) {
          const from = lot(m.from_lot_no);
          const item = from.items.find((it) => it.order_id === m.order_id);
          if (item?.confirmed) {
            throw err(422, "VALIDATION_ERROR", `湯入れ ${from.lot_no} のこの部品は確定しています。先に確定を外してください`);
          }
          if (!item || item.quantity < m.quantity) {
            throw err(422, "VALIDATION_ERROR", `${m.from_lot_no} にその数量の部品はありません`);
          }
          item.quantity -= m.quantity;
          from.items = from.items.filter((it) => it.quantity > 0);
        } else {
          // 計画に入らなかった部品から入れる(v0.2.1)
          const rows = next.unassigned.filter((u) => u.order_id === m.order_id);
          if (rows.reduce((a, u) => a + u.quantity, 0) < m.quantity) {
            throw err(422, "VALIDATION_ERROR", "計画に入らなかった部品が、その数だけありません");
          }
          let left = m.quantity;
          for (const u of rows) {
            const take = Math.min(left, u.quantity);
            u.quantity -= take;
            left -= take;
          }
          next.unassigned = next.unassigned.filter((u) => u.quantity > 0);
        }
        let to: LotState;
        if (m.to_lot_no) {
          if (m.to_lot_no === m.from_lot_no) throw err(422, "VALIDATION_ERROR", "同じ湯入れには移せません");
          to = lot(m.to_lot_no);
          if (to.items.some((it) => it.order_id === m.order_id && it.confirmed)) {
            throw err(422, "VALIDATION_ERROR", `湯入れ ${to.lot_no} のこの部品は確定しています。先に確定を外してください`);
          }
        } else {
          const np = m.to_new_pour as { date: string; pour_index: number };
          to = { lot_no: this.nextLotNo(next.lots), date: np.date, pour_index: np.pour_index, locked: false, fixed: false, fixed_reason: null, items: [] };
          next.lots.push(to);
        }
        const existing = to.items.find((it) => it.order_id === m.order_id);
        if (existing) existing.quantity += m.quantity;
        else to.items.push({ order_id: m.order_id, quantity: m.quantity });
        next.lots = next.lots.filter((l) => l.items.length > 0);
        return next;
      }
      case "revert": {
        const m = input.revert;
        const target = m ? ps.versions[m.to_version] : undefined;
        if (!target) throw err(422, "VALIDATION_ERROR", "戻す版がありません");
        return clone(target);
      }
    }
  }

  // ---- 再計算(モック: 納期順に詰めて、空いている枠へ順に置くだけ) ----

  private replan(base: PlanState, input: ReplanInput): PlanState {
    // アプリ層と同じく、null は受け付けない(省略だけが「既定」の意味。契約 ReplanInput)
    for (const key of ["as_of", "horizon_working_days", "period_to"] as const) {
      if (key in input && (input as Record<string, unknown>)[key] === null) throw err(422, "VALIDATION_ERROR", `${key} は空にできません`);
    }
    const asOf = input.as_of ?? this.fx.today;
    const periodTo = input.period_to ?? base.period_to;
    const horizon = input.horizon_working_days ?? this.plant.fixed_working_days;
    if (horizon < 0 || horizon > 10) throw err(422, "VALIDATION_ERROR", "固定する稼働日数は 0〜10 で指定してください");
    if (periodTo < asOf) throw err(422, "VALIDATION_ERROR", "期間の終わりが基準日より前です");
    const fixedUntil = this.nthWorkingDay(asOf, horizon, periodTo);
    const { vs } = this.current(base);

    // 済んだ分を差し引いた数量。対象は元の計画の受注と、その後に入った受注
    const quantities = new Map<number, number>();
    for (const o of this.orders.values()) {
      if (o.deleted || (o.status !== "open" && !base.quantities.has(o.id))) continue;
      quantities.set(o.id, base.quantities.get(o.id) ?? o.quantity);
    }
    const fixedLots: LotState[] = [];
    for (const l of vs.lots) {
      if (l.date < asOf) {
        for (const it of l.items) quantities.set(it.order_id, (quantities.get(it.order_id) ?? 0) - it.quantity);
      } else if (l.locked || (fixedUntil !== null && l.date <= fixedUntil)) {
        fixedLots.push({ ...clone(l), fixed: true, fixed_reason: l.locked ? "LOCKED" : "HORIZON" });
      } else if (l.items.some((it) => it.confirmed)) {
        // 受注・部品ごとに確定した部品だけ残し、残りは後で埋め直す(v0.4.0 の refill)
        if (l.date > periodTo) throw err(422, "VALIDATION_ERROR", `確定した部品のある湯入れ(${l.lot_no})が期間の外にあります`);
        fixedLots.push({ ...clone(l), locked: false, fixed: false, fixed_reason: null, items: clone(l.items.filter((it) => it.confirmed)) });
      }
    }
    for (const [id, q] of [...quantities]) if (q <= 0) quantities.delete(id);
    const settings = this.settingsSnapshot();
    const { lots, unassigned } = this.pack(quantities, fixedLots, asOf, periodTo, settings);
    return {
      id: Math.max(...this.plans.map((p) => p.id)) + 1,
      settings,
      created_at: this.now(),
      period_from: asOf,
      period_to: periodTo,
      base_plan_id: base.id,
      fixed_until: fixedUntil,
      quantities,
      versions: [{ lots, unassigned }],
      adjustments: [],
      confirmedAt: null,
    };
  }

  private settingsSnapshot(): PlanSettings {
    const p = this.pricing[0] as Pricing;
    return {
      pour_capacity_kg: this.plant.pour_capacity_kg,
      min_fill_kg: this.minFillKg(),
      unit_price_yen_per_kg: p.unit_price_yen_per_kg,
      remelt_loss_rate: p.remelt_loss_rate,
    };
  }

  private minFillKg(): number {
    return round3(this.plant.pour_capacity_kg * (1 - this.plant.remainder_tolerance_rate));
  }

  /** 数量を納期順に詰めて、固定の湯入れが無い枠へ順に置く(モックの簡易版。エンジンの結果ではない) */
  private pack(
    quantities: Map<number, number>,
    fixedLots: LotState[],
    from: string,
    to: string,
    settings: PlanSettings,
  ): { lots: LotState[]; unassigned: VersionState["unassigned"] } {
    const cap = Math.round(settings.pour_capacity_kg * 1000);
    const minFill = Math.round(settings.min_fill_kg * 1000);
    const lots = [...fixedLots];
    const left = new Map(quantities);
    for (const l of lots) for (const it of l.items) left.set(it.order_id, (left.get(it.order_id) ?? 0) - it.quantity);

    const todo = [...left.entries()]
      .filter(([, q]) => q > 0)
      .map(([id, q]) => ({ o: this.order(id), q }))
      .sort((a, b) => (a.o.due_date === b.o.due_date ? a.o.code.localeCompare(b.o.code) : a.o.due_date < b.o.due_date ? -1 : 1));
    const packed: { order_id: number; quantity: number }[][] = [];
    let cur: { order_id: number; quantity: number }[] = [];
    let curG = 0;
    for (const t of todo) {
      let q = t.q;
      while (q > 0) {
        const fit = Math.min(q, Math.floor((cap - curG) / t.o.weight_g));
        if (fit > 0) {
          cur.push({ order_id: t.o.id, quantity: fit });
          curG += fit * t.o.weight_g;
          q -= fit;
        }
        if (fit === 0 || curG >= minFill) {
          if (cur.length > 0) packed.push(cur);
          cur = [];
          curG = 0;
        }
      }
    }
    const unassigned: VersionState["unassigned"] = cur.map((it) => ({ ...it, reason: "CANNOT_FILL" as const }));
    // 確定した部品だけ残した湯入れを、詰めたロットの部品で埋める(モック: 先頭から入るだけ入れる)
    for (const l of lots.filter((x) => !x.fixed && x.items.some((it) => it.confirmed))) {
      let g = l.items.reduce((a, it) => a + this.order(it.order_id).weight_g * it.quantity, 0);
      for (const items of packed) {
        for (const it of items) {
          if (l.items.some((x) => x.order_id === it.order_id)) continue;
          const w = this.order(it.order_id).weight_g;
          const take = Math.min(it.quantity, Math.floor((cap - g) / w));
          if (take <= 0) continue;
          l.items.push({ order_id: it.order_id, quantity: take });
          it.quantity -= take;
          g += take * w;
        }
      }
      for (let i = packed.length - 1; i >= 0; i--) {
        const items = (packed[i] as { order_id: number; quantity: number }[]).filter((it) => it.quantity > 0);
        if (items.length === 0) packed.splice(i, 1);
        else packed[i] = items;
      }
    }

    const used = new Set(lots.map((l) => `${l.date}#${l.pour_index}`));
    const free: { date: string; pour_index: number }[] = [];
    for (let d = from; d <= to; d = addDays(d, 1)) {
      const a = this.dayAvailability(this.dayState(d));
      for (let i = 1; i <= a.pour_count; i++) if (!used.has(`${d}#${i}`)) free.push({ date: d, pour_index: i });
    }
    for (const items of packed) {
      const slot = free.shift();
      if (!slot) {
        unassigned.push(...items.map((it) => ({ ...it, reason: "NO_AVAILABLE_DAY" as const })));
        continue;
      }
      lots.push({ lot_no: this.nextLotNo(lots), ...slot, locked: false, fixed: false, fixed_reason: null, items });
    }
    return { lots, unassigned };
  }

  private partView(p: PartRec): Part {
    return { id: p.id, code: p.code, name: p.name, weight_kg: round3(p.weight_g / 1000), is_active: p.is_active, note: p.note, created_at: p.created_at, updated_at: p.updated_at };
  }

  private orderView(o: OrderRec): Order {
    return {
      id: o.id,
      code: o.code,
      part_id: o.part_id,
      part_code: o.part_code,
      part_name: o.part_name,
      quantity: o.quantity,
      due_date: o.due_date,
      status: o.status,
      note: o.note,
      created_at: o.created_at,
      updated_at: o.updated_at,
    };
  }

  private partRec(id: number): PartRec {
    const p = this.parts.get(id);
    if (!p) throw err(404, "NOT_FOUND", "部品が見つかりません");
    return p;
  }

  private orderRec(id: number): OrderRec {
    const o = this.orders.get(id);
    if (!o || o.deleted) throw err(404, "NOT_FOUND", "受注が見つかりません");
    return o;
  }

  private checkPartFields(input: Partial<PartInput>, selfId: number | null): void {
    if (input.code !== undefined) {
      if (!CODE_RE.test(input.code) || input.code.length > 64) throw invalid("code", "半角の英数字と . _ - で 64 文字までで入力してください");
      if ([...this.parts.values()].some((p) => p.code === input.code && p.id !== selfId)) throw err(409, "CONFLICT", `部品コード ${input.code} はすでにあります`);
    }
    if (input.name !== undefined && (input.name.trim() === "" || input.name.length > 200)) throw invalid("name", "1〜200 文字で入力してください");
    if (input.weight_kg !== undefined) {
      if (!(input.weight_kg > 0)) throw invalid("weight_kg", "0 より大きい値を入力してください");
      if (input.weight_kg > this.plant.pour_capacity_kg) throw invalid("weight_kg", `湯入れ1回の量(${this.plant.pour_capacity_kg}kg)以下で入力してください`);
    }
  }

  private activePart(id: number): PartRec {
    const p = this.parts.get(id);
    if (!p) throw invalid("part_id", "その部品はありません");
    if (!p.is_active) throw invalid("part_id", "その部品は無効になっています");
    return p;
  }

  // ---- Api ----

  async getHealth(): Promise<Health> {
    await this.wait();
    return { status: "ok", app_version: "mock", engine_version: "mock", schema_version: "0004", api_version: "0.3.0" };
  }

  // F1 部品
  async listParts(opts: { q?: string; includeInactive?: boolean; limit?: number; offset?: number } = {}): Promise<Page<Part>> {
    await this.wait();
    const limit = opts.limit ?? 50;
    const offset = opts.offset ?? 0;
    const q = (opts.q ?? "").toLowerCase();
    const items = [...this.parts.values()]
      .filter((p) => (opts.includeInactive || p.is_active) && (!q || p.code.toLowerCase().includes(q) || p.name.toLowerCase().includes(q)))
      .sort((a, b) => (a.code < b.code ? -1 : a.code > b.code ? 1 : 0))
      .map((p) => this.partView(p));
    return { items: items.slice(offset, offset + limit), total: items.length, limit, offset };
  }

  async createPart(input: PartInput): Promise<Part> {
    await this.wait();
    this.checkPartFields(input, null);
    const id = Math.max(0, ...this.parts.keys()) + 1;
    const now = this.now();
    const rec: PartRec = { id, code: input.code, name: input.name, weight_g: Math.round(input.weight_kg * 1000), is_active: true, note: input.note ?? null, created_at: now, updated_at: now };
    this.parts.set(id, rec);
    return this.partView(rec);
  }

  async updatePart(partId: number, patch: PartPatch): Promise<Part> {
    await this.wait();
    const p = this.partRec(partId);
    if (Object.keys(patch).length === 0) throw invalid("body", "変える項目を 1 つ以上指定してください");
    this.checkPartFields(patch, partId);
    if (patch.code !== undefined) p.code = patch.code;
    if (patch.name !== undefined) p.name = patch.name;
    if (patch.weight_kg !== undefined) p.weight_g = Math.round(patch.weight_kg * 1000);
    if (patch.is_active !== undefined) p.is_active = patch.is_active;
    if (patch.note !== undefined) p.note = patch.note;
    p.updated_at = this.now();
    for (const o of this.orders.values()) {
      if (o.part_id !== partId) continue;
      o.part_code = p.code;
      o.part_name = p.name;
      o.weight_g = p.weight_g;
    }
    return this.partView(p);
  }

  async deletePart(partId: number): Promise<void> {
    await this.wait();
    const p = this.partRec(partId);
    if ([...this.orders.values()].some((o) => o.part_id === partId)) p.is_active = false;
    else this.parts.delete(partId);
  }

  // F1 受注
  async listOrders(opts: OrderQuery & { limit?: number; offset?: number } = {}): Promise<Page<Order>> {
    await this.wait();
    const limit = opts.limit ?? 50;
    const offset = opts.offset ?? 0;
    const items = [...this.orders.values()]
      .filter((o) => !o.deleted)
      .filter((o) => !opts.status || o.status === opts.status)
      .filter((o) => !opts.due_from || o.due_date >= opts.due_from)
      .filter((o) => !opts.due_to || o.due_date <= opts.due_to)
      .sort((a, b) => (a.due_date === b.due_date ? (a.code < b.code ? -1 : 1) : a.due_date < b.due_date ? -1 : 1))
      .map((o) => this.orderView(o));
    return { items: items.slice(offset, offset + limit), total: items.length, limit, offset };
  }

  async createOrder(input: OrderInput): Promise<Order> {
    await this.wait();
    if (!CODE_RE.test(input.code) || input.code.length > 64) throw invalid("code", "半角の英数字と . _ - で 64 文字までで入力してください");
    if (!Number.isInteger(input.quantity) || input.quantity < 1) throw invalid("quantity", "1 以上の整数で入力してください");
    const p = this.activePart(input.part_id);
    if ([...this.orders.values()].some((o) => !o.deleted && o.code === input.code)) throw err(409, "CONFLICT", `受注コード ${input.code} はすでにあります`);
    const id = Math.max(0, ...this.orders.keys()) + 1;
    const now = this.now();
    const rec: OrderRec = {
      id,
      code: input.code,
      part_id: p.id,
      part_code: p.code,
      part_name: p.name,
      weight_g: p.weight_g,
      quantity: input.quantity,
      due_date: input.due_date,
      status: "open",
      note: input.note ?? null,
      created_at: now,
      updated_at: now,
      deleted: false,
    };
    this.orders.set(id, rec);
    return this.orderView(rec);
  }

  async updateOrder(orderId: number, patch: OrderPatch): Promise<Order> {
    await this.wait();
    const o = this.orderRec(orderId);
    if (Object.keys(patch).length === 0) throw invalid("body", "変える項目を 1 つ以上指定してください");
    if (patch.part_id !== undefined) {
      const p = this.activePart(patch.part_id);
      o.part_id = p.id;
      o.part_code = p.code;
      o.part_name = p.name;
      o.weight_g = p.weight_g;
    }
    if (patch.quantity !== undefined) {
      if (!Number.isInteger(patch.quantity) || patch.quantity < 1) throw invalid("quantity", "1 以上の整数で入力してください");
      o.quantity = patch.quantity;
    }
    if (patch.due_date !== undefined) o.due_date = patch.due_date;
    if (patch.status !== undefined) o.status = patch.status;
    if (patch.note !== undefined) o.note = patch.note;
    o.updated_at = this.now();
    return this.orderView(o);
  }

  async deleteOrder(orderId: number): Promise<void> {
    await this.wait();
    this.orderRec(orderId).deleted = true;
  }

  // 湯入れ条件・F9 単価
  async getPlantSettings(): Promise<PlantSettings> {
    await this.wait();
    return { ...this.plant, min_fill_kg: this.minFillKg() };
  }

  async updatePlantSettings(input: PlantSettingsInput): Promise<PlantSettings> {
    await this.wait();
    if (!(input.pour_capacity_kg > 0)) throw invalid("pour_capacity_kg", "0 より大きい値を入力してください");
    if (input.remainder_tolerance_rate < 0 || input.remainder_tolerance_rate > 0.5) throw invalid("remainder_tolerance_rate", "0〜0.5 で入力してください");
    const heavy = [...this.parts.values()].filter((p) => p.is_active && p.weight_g > input.pour_capacity_kg * 1000).map((p) => p.code).sort().slice(0, 5);
    if (heavy.length > 0) throw invalid("pour_capacity_kg", `湯入れ1回の量より重い部品があります(${heavy.join("、")})。先に部品を直してください`);
    this.plant = {
      pour_capacity_kg: input.pour_capacity_kg,
      remainder_tolerance_rate: input.remainder_tolerance_rate,
      default_pours_per_day: input.default_pours_per_day,
      fixed_working_days: input.fixed_working_days ?? this.plant.fixed_working_days,
      updated_at: this.now(),
    };
    return { ...this.plant, min_fill_kg: this.minFillKg() };
  }

  async getPricing(): Promise<{ current: Pricing; history: Pricing[] }> {
    await this.wait();
    return { current: clone(this.pricing[0] as Pricing), history: clone(this.pricing.slice(0, 50)) };
  }

  async updatePricing(input: PricingInput): Promise<Pricing> {
    await this.wait();
    if (input.unit_price_yen_per_kg !== null && input.unit_price_yen_per_kg < 0) throw invalid("unit_price_yen_per_kg", "0 以上で入力してください");
    if (input.remelt_loss_rate !== null && (input.remelt_loss_rate < 0 || input.remelt_loss_rate > 1)) throw invalid("remelt_loss_rate", "0〜1 で入力してください");
    const rec: Pricing = { unit_price_yen_per_kg: input.unit_price_yen_per_kg, remelt_loss_rate: input.remelt_loss_rate, note: input.note ?? null, created_at: this.now() };
    this.pricing.unshift(rec);
    return clone(rec);
  }

  // F2 計画の作成
  async createPlan(input: PlanCreateInput): Promise<Plan> {
    await this.wait();
    if (input.period_to < input.period_from) throw invalid("period_to", "period_from 以降の日付を指定してください");
    const span = Math.round((Date.parse(`${input.period_to}T00:00:00Z`) - Date.parse(`${input.period_from}T00:00:00Z`)) / 86_400_000) + 1;
    if (span > 93) throw invalid("period_to", "計画期間は 93 日以内で指定してください");
    let targets: OrderRec[];
    if (input.order_ids === null || input.order_ids === undefined) {
      targets = [...this.orders.values()].filter((o) => !o.deleted && o.status === "open");
    } else {
      targets = input.order_ids.map((id) => {
        const o = this.orders.get(id);
        if (!o || o.deleted) throw invalid("order_ids", `受注 ${id} はありません`);
        return o;
      });
    }
    if (targets.length === 0) throw invalid("order_ids", "計画の対象の受注がありません");
    let anyDay = false;
    for (let d = input.period_from; d <= input.period_to && !anyDay; d = addDays(d, 1)) anyDay = this.isAvailable(d);
    if (!anyDay) throw invalid("period_to", "期間内に湯入れできる日がありません。カレンダーを確かめてください");
    const quantities = new Map(targets.map((o) => [o.id, o.quantity]));
    const settings = this.settingsSnapshot();
    const { lots, unassigned } = this.pack(quantities, [], input.period_from, input.period_to, settings);
    const ps: PlanState = {
      id: Math.max(0, ...this.plans.map((p) => p.id)) + 1,
      settings,
      created_at: this.now(),
      period_from: input.period_from,
      period_to: input.period_to,
      base_plan_id: null,
      fixed_until: null,
      quantities,
      versions: [{ lots, unassigned }],
      adjustments: [],
      confirmedAt: null,
    };
    this.plans.push(ps);
    return this.latest(ps);
  }

  async getCalendar(from: string, to: string, planId?: number): Promise<{ days: CalendarDay[] }> {
    await this.wait();
    if (to < from) throw err(422, "VALIDATION_ERROR", "期間の指定が正しくありません");
    let plan: Plan | null = null;
    if (planId !== undefined) plan = this.latest(this.plan(planId));
    else {
      const confirmed = this.plans
        .filter((p) => p.confirmedAt)
        .sort((a, b) => ((a.confirmedAt ?? "") < (b.confirmedAt ?? "") ? 1 : -1))[0];
      if (confirmed) plan = this.latest(confirmed);
    }
    const days: CalendarDay[] = [];
    for (let d = from; d <= to; d = addDays(d, 1)) days.push(this.toCalendarDay(d, plan));
    return { days };
  }

  async setCalendarOverride(date: string, input: CalendarOverrideInput): Promise<CalendarDay> {
    await this.wait();
    const d = this.dayState(date);
    this.days.set(date, { ...d, override: { is_working: input.is_working, pour_count: input.pour_count ?? null, reason: input.reason ?? null } });
    return this.toCalendarDay(date, null);
  }

  async clearCalendarOverride(date: string): Promise<CalendarDay> {
    await this.wait();
    const d = this.dayState(date);
    this.days.set(date, { ...d, override: null });
    return this.toCalendarDay(date, null);
  }

  // ---- 祝日 ----

  async listHolidays(year: number): Promise<{ items: Holiday[] }> {
    await this.wait();
    if (!Number.isInteger(year) || year < 2026 || year > 2100) throw invalid("year", "2026〜2100 の年を指定してください");
    const items = [...this.holidays.values()].filter((h) => h.date.startsWith(`${year}-`)).sort((a, b) => (a.date < b.date ? -1 : 1));
    return { items: clone(items) };
  }

  async upsertHoliday(date: string, name: string): Promise<Holiday> {
    await this.wait();
    const n = name.trim();
    if (n === "") throw invalid("name", "名前を入力してください");
    if (n.length > 100) throw invalid("name", "100 文字以内で入力してください");
    // アプリ層と同じく、同梱の祝日の名前を変えても is_builtin はそのまま
    const cur = this.holidays.get(date);
    const rec: Holiday = { date, name: n, is_builtin: cur?.is_builtin ?? false };
    this.holidays.set(date, rec);
    return clone(rec);
  }

  async deleteHoliday(date: string): Promise<void> {
    await this.wait();
    if (!this.holidays.delete(date)) throw err(404, "NOT_FOUND", "祝日が見つかりません");
  }

  async listPlans(limit = 50, offset = 0): Promise<Page<PlanSummary>> {
    await this.wait();
    const items = [...this.plans]
      .sort((a, b) => b.id - a.id)
      .map((ps): PlanSummary => {
        const p = this.latest(ps);
        return {
          id: p.id,
          created_at: p.created_at,
          period_from: p.period_from,
          period_to: p.period_to,
          state: p.state,
          pour_count: p.evaluation.pour_count,
          unassigned_kg: p.evaluation.unassigned_kg,
          late_order_count: p.evaluation.late_order_count,
          remainder_rate: p.evaluation.remainder_rate,
          adjustment_count: ps.adjustments.length,
          confirmed_item_count: this.latest(ps).confirmed_item_count,
        };
      });
    return { items: items.slice(offset, offset + limit), total: items.length, limit, offset };
  }

  async getPlan(planId: number): Promise<Plan> {
    await this.wait();
    return this.latest(this.plan(planId));
  }

  async listAdjustments(planId: number): Promise<{ items: Adjustment[] }> {
    await this.wait();
    return { items: clone(this.plan(planId).adjustments) };
  }

  async previewAdjustment(planId: number, input: AdjustmentInput, signal?: AbortSignal): Promise<Plan> {
    await this.wait();
    if (signal?.aborted) throw new DOMException("aborted", "AbortError");
    const ps = this.plan(planId);
    const next = this.apply(ps, input);
    return this.build(ps, next, this.current(ps).version);
  }

  async createAdjustment(planId: number, input: AdjustmentInput): Promise<Plan> {
    await this.wait();
    const ps = this.plan(planId);
    const next = this.apply(ps, input);
    ps.versions.push(next);
    const version = ps.versions.length - 1;
    const { kind, reason } = input;
    const detail = (input[kind] ?? {}) as Record<string, unknown>;
    ps.adjustments.push({ id: ++this.adjustmentSeq, plan_id: planId, version, kind, detail: clone(detail), reason, created_at: this.now() });
    return this.build(ps, next, version);
  }

  async confirmPlan(planId: number, _note: string | null): Promise<Plan> {
    await this.wait();
    const ps = this.plan(planId);
    if (ps.confirmedAt) throw err(409, "CONFLICT", "この計画はすでに確定しています");
    const plan = this.latest(ps);
    if (plan.violations.length > 0) {
      throw err(409, "PLAN_HAS_VIOLATIONS", `直すところが ${plan.violations.length} 件残っているため確定できません`);
    }
    ps.confirmedAt = this.now();
    return this.latest(ps);
  }

  async replanPlan(planId: number, input: ReplanInput): Promise<Plan> {
    await this.wait();
    const ps = this.replan(this.plan(planId), input);
    this.plans.push(ps);
    return this.latest(ps);
  }

  async exportRecords(from: string, to: string): Promise<Blob> {
    await this.wait();
    if (from > to) throw err(422, "VALIDATION_ERROR", "期間の始まりが終わりより後です");
    // モックは記録を持たないので、出力の流れだけ確かめられるよう列名だけの CSV を返す
    return new Blob(["\ufeffplan_id,created_at\r\n"], { type: "text/csv" });
  }
}
