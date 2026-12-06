// アプリ API のモック(UI 開発用。?mock=1 のときだけ読み込む)。
// アプリ層とエンジンができるまで、画面を契約どおりの形で動かすためのもの。
// ここの集計(合計 kg、遅れ日数、violations)は契約の説明を真似た簡易版で、本物の計算ではない。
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
  type Page,
  type Plan,
  type PlanOrder,
  type PlanSummary,
  type Pour,
  type UnassignedItem,
  type Violation,
} from "../api.js";
import { isoWeekday } from "../dates.js";
import type { MockFixture, MockOrder } from "./types.js";

interface LotState {
  lot_no: string;
  date: string;
  pour_index: number;
  items: { order_id: number; quantity: number }[];
}

interface VersionState {
  lots: LotState[];
  unassigned: { order_id: number; quantity: number; reason: "CANNOT_FILL" | "NO_AVAILABLE_DAY" }[];
}

interface DayState {
  date: string;
  holiday_name: string | null;
  override: CalendarOverrideInput | null;
}

const PLAN_ID = 1;
const CREATED_AT = "2026-12-06T09:00:00+09:00";
const WEIGHTS = { unfilled: 1_000_000, lateness: 1000, remainder: 1 };

function clone<T>(v: T): T {
  return JSON.parse(JSON.stringify(v)) as T;
}

function round3(v: number): number {
  return Math.round(v * 1000) / 1000;
}

function err(status: number, code: ApiError["code"], message: string): ApiError {
  return new ApiError(status, { error: { code, message } });
}

export interface MockOptions {
  /** 応答までの待ち時間(ms)。画面で読み込み中の表示を確かめるため */
  latencyMs?: number;
  /** 時刻(記録用)。テストで固定する */
  now?: () => string;
}

export class MockApi implements Api {
  readonly isMock = true;
  private readonly orders = new Map<number, MockOrder>();
  private readonly days = new Map<string, DayState>();
  private readonly versions: VersionState[];
  private readonly adjustments: Adjustment[] = [];
  private confirmedAt: string | null = null;
  private readonly latencyMs: number;
  private readonly now: () => string;

  constructor(private readonly fx: MockFixture, opts: MockOptions = {}) {
    this.latencyMs = opts.latencyMs ?? 0;
    this.now = opts.now ?? (() => new Date().toISOString());
    for (const o of fx.orders) this.orders.set(o.id, o);
    for (const d of fx.days) this.days.set(d.date, { ...d, override: d.override ? { ...d.override } : null });
    this.versions = [
      {
        lots: fx.lots.map((l) => ({
          lot_no: l.lot_no,
          date: l.date,
          pour_index: l.pour_index,
          items: l.items.map((it) => ({ order_id: it[0] ?? 0, quantity: it[1] ?? 0 })),
        })),
        unassigned: fx.unassigned.map((u) => ({
          order_id: u.order_id,
          quantity: u.quantity,
          reason: u.reason === "CANNOT_FILL" ? "CANNOT_FILL" : "NO_AVAILABLE_DAY",
        })),
      },
    ];
  }

  private async wait(): Promise<void> {
    if (this.latencyMs > 0) await new Promise((r) => setTimeout(r, this.latencyMs));
  }

  // ---- カレンダー ----

  private dayAvailability(d: DayState): { default_working: boolean; is_available: boolean; pour_count: number } {
    const weekday = isoWeekday(d.date);
    const default_working = weekday <= 5 && d.holiday_name === null;
    const is_available = d.override ? d.override.is_working : default_working;
    const pour_count = is_available ? d.override?.pour_count ?? this.fx.settings.default_pours_per_day : 0;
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
      holiday_name: d.holiday_name,
      default_working: a.default_working,
      override: d.override,
      is_available: a.is_available,
      pour_count: a.pour_count,
      pours: (plan?.pours ?? [])
        .filter((p) => p.date === date)
        .map((p) => ({
          plan_id: PLAN_ID,
          plan_state: plan?.state ?? "draft",
          pour_index: p.pour_index,
          lot_no: p.lot_no,
          total_kg: p.total_kg,
          has_late: p.items.some((it) => it.late_days > 0),
          has_violation: bad.has(p.lot_no),
        })),
    };
  }

  private isAvailable(date: string): boolean {
    return this.dayAvailability(this.dayState(date)).is_available;
  }

  /** 納期の翌日から date までの稼働日数(モック用の近似) */
  private lateDays(due: string, date: string): number {
    if (date <= due) return 0;
    let n = 0;
    for (const d of this.days.keys()) if (d > due && d <= date && this.isAvailable(d)) n++;
    return n;
  }

  // ---- 計画の組み立て ----

  private build(vs: VersionState, version: number): Plan {
    const s = this.fx.settings;
    const cap = s.pour_capacity_kg;
    const money = (rem: number) => ({
      remelt_amount_yen: s.unit_price_yen_per_kg === null ? null : Math.round(rem * s.unit_price_yen_per_kg),
      loss_amount_yen:
        s.unit_price_yen_per_kg === null || s.remelt_loss_rate === null
          ? null
          : Math.round(rem * s.unit_price_yen_per_kg * s.remelt_loss_rate),
    });
    const order = (id: number): MockOrder => {
      const o = this.orders.get(id);
      if (!o) throw err(422, "VALIDATION_ERROR", `受注 ${id} がありません`);
      return o;
    };

    const lots = [...vs.lots].sort((a, b) => (a.date === b.date ? a.pour_index - b.pour_index : a.date < b.date ? -1 : 1));
    const pours: Pour[] = lots.map((l) => {
      const items = l.items.map((it) => {
        const o = order(it.order_id);
        return {
          order_id: o.id,
          order_code: o.code,
          part_code: o.part_code,
          part_name: o.part_name,
          quantity: it.quantity,
          weight_kg: round3((o.weight_g * it.quantity) / 1000),
          due_date: o.due_date,
          late_days: this.lateDays(o.due_date, l.date),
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
      };
    });

    const unassigned: UnassignedItem[] = vs.unassigned.map((u) => {
      const o = order(u.order_id);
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

    const orders: PlanOrder[] = [...this.orders.values()].map((o) => {
      const scheduled = pours.flatMap((p) => p.items.filter((it) => it.order_id === o.id).map((it) => ({ p, it })));
      const scheduled_quantity = scheduled.reduce((a, x) => a + x.it.quantity, 0);
      const unassigned_quantity = o.quantity - scheduled_quantity;
      const last = scheduled.reduce<string | null>((a, x) => (a === null || x.p.date > a ? x.p.date : a), null);
      const completion_date = unassigned_quantity === 0 ? last : null;
      return {
        order_id: o.id,
        order_code: o.code,
        due_date: o.due_date,
        quantity: o.quantity,
        scheduled_quantity,
        unassigned_quantity,
        completion_date,
        late_days: completion_date === null ? null : this.lateDays(o.due_date, completion_date),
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

    const evaluation = this.evaluate(pours, unassigned, orders);
    const baseline = version === 0 ? evaluation : this.build(this.versions[0] as VersionState, 0).evaluation;
    const diffYen = (a: number | null, b: number | null) => (a === null || b === null ? null : a - b);
    return {
      id: PLAN_ID,
      created_at: CREATED_AT,
      period_from: this.fx.period_from,
      period_to: this.fx.period_to,
      state: this.confirmedAt ? "confirmed" : "draft",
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
      confirmed_at: this.confirmedAt,
    };
  }

  private evaluate(pours: Pour[], unassigned: UnassignedItem[], orders: PlanOrder[]): Evaluation {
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
    const cap = this.fx.settings.pour_capacity_kg;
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

  private current(): { vs: VersionState; version: number } {
    const version = this.versions.length - 1;
    return { vs: this.versions[version] as VersionState, version };
  }

  private nextLotNo(vs: VersionState): string {
    let max = 0;
    for (const v of this.versions.concat([vs])) {
      for (const l of v.lots) max = Math.max(max, Number(l.lot_no.replace(/\D/g, "")) || 0);
    }
    return `L${String(max + 1).padStart(4, "0")}`;
  }

  /** 手直しを当てた新しい状態を返す(記録はしない) */
  private apply(planId: number, input: AdjustmentInput): VersionState {
    if (planId !== PLAN_ID) throw err(404, "NOT_FOUND", "計画が見つかりません");
    if (this.confirmedAt) throw err(409, "CONFLICT", "確定済みの計画は手直しできません");
    const { vs, version } = this.current();
    if (input.base_version !== undefined && input.base_version !== version) {
      throw err(409, "CONFLICT", "計画がほかの操作で更新されています。表示を読み直してください");
    }
    const next = clone(vs);
    const lot = (no: string) => {
      const l = next.lots.find((x) => x.lot_no === no);
      if (!l) throw err(422, "VALIDATION_ERROR", `湯入れ ${no} がありません`);
      return l;
    };
    switch (input.kind) {
      case "move_pour": {
        const m = input.move_pour;
        if (!m) throw err(422, "VALIDATION_ERROR", "move_pour がありません");
        const l = lot(m.lot_no);
        l.date = m.to_date;
        l.pour_index = m.to_pour_index;
        return next;
      }
      case "swap_pours": {
        const m = input.swap_pours;
        if (!m) throw err(422, "VALIDATION_ERROR", "swap_pours がありません");
        const a = lot(m.lot_no_a);
        const b = lot(m.lot_no_b);
        [a.date, b.date] = [b.date, a.date];
        [a.pour_index, b.pour_index] = [b.pour_index, a.pour_index];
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
        } else {
          const np = m.to_new_pour as { date: string; pour_index: number };
          to = { lot_no: this.nextLotNo(next), date: np.date, pour_index: np.pour_index, items: [] };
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
        const target = m ? this.versions[m.to_version] : undefined;
        if (!target) throw err(422, "VALIDATION_ERROR", "戻す版がありません");
        return clone(target);
      }
    }
  }

  // ---- Api ----

  async getHealth(): Promise<Health> {
    await this.wait();
    return { status: "ok", app_version: "mock", engine_version: "mock", schema_version: "0003", api_version: "0.2.1" };
  }

  async getCalendar(from: string, to: string, planId?: number): Promise<{ days: CalendarDay[] }> {
    await this.wait();
    if (to < from) throw err(422, "VALIDATION_ERROR", "期間の指定が正しくありません");
    if (planId !== undefined && planId !== PLAN_ID) throw err(404, "NOT_FOUND", "計画が見つかりません");
    const plan = planId === PLAN_ID || this.confirmedAt ? this.build(this.current().vs, this.current().version) : null;
    const days: CalendarDay[] = [];
    for (let d = from; d <= to; ) {
      days.push(this.toCalendarDay(d, plan));
      const dt = new Date(`${d}T00:00:00Z`);
      dt.setUTCDate(dt.getUTCDate() + 1);
      d = dt.toISOString().slice(0, 10);
    }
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

  async listPlans(limit = 50, offset = 0): Promise<Page<PlanSummary>> {
    await this.wait();
    const p = this.build(this.current().vs, this.current().version);
    const item: PlanSummary = {
      id: p.id,
      created_at: p.created_at,
      period_from: p.period_from,
      period_to: p.period_to,
      state: p.state,
      pour_count: p.evaluation.pour_count,
      unassigned_kg: p.evaluation.unassigned_kg,
      late_order_count: p.evaluation.late_order_count,
      remainder_rate: p.evaluation.remainder_rate,
      adjustment_count: this.adjustments.length,
    };
    return { items: offset === 0 ? [item] : [], total: 1, limit, offset };
  }

  async getPlan(planId: number): Promise<Plan> {
    await this.wait();
    if (planId !== PLAN_ID) throw err(404, "NOT_FOUND", "計画が見つかりません");
    return this.build(this.current().vs, this.current().version);
  }

  async listAdjustments(planId: number): Promise<{ items: Adjustment[] }> {
    await this.wait();
    if (planId !== PLAN_ID) throw err(404, "NOT_FOUND", "計画が見つかりません");
    return { items: clone(this.adjustments) };
  }

  async previewAdjustment(planId: number, input: AdjustmentInput, signal?: AbortSignal): Promise<Plan> {
    await this.wait();
    if (signal?.aborted) throw new DOMException("aborted", "AbortError");
    const next = this.apply(planId, input);
    return this.build(next, this.current().version);
  }

  async createAdjustment(planId: number, input: AdjustmentInput): Promise<Plan> {
    await this.wait();
    const next = this.apply(planId, input);
    this.versions.push(next);
    const version = this.versions.length - 1;
    const { kind, reason } = input;
    const detail = (input[kind] ?? {}) as Record<string, unknown>;
    this.adjustments.push({
      id: this.adjustments.length + 1,
      plan_id: planId,
      version,
      kind,
      detail: clone(detail),
      reason,
      created_at: this.now(),
    });
    return this.build(next, version);
  }

  async confirmPlan(planId: number, _note: string | null): Promise<Plan> {
    await this.wait();
    if (planId !== PLAN_ID) throw err(404, "NOT_FOUND", "計画が見つかりません");
    if (this.confirmedAt) throw err(409, "CONFLICT", "この計画はすでに確定しています");
    const { vs, version } = this.current();
    const plan = this.build(vs, version);
    if (plan.violations.length > 0) {
      throw err(409, "PLAN_HAS_VIOLATIONS", `直すところが ${plan.violations.length} 件残っているため確定できません`);
    }
    this.confirmedAt = this.now();
    return this.build(vs, version);
  }
}
