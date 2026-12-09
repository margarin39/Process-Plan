// アプリ API の呼び出し口。型は contracts/app-api/openapi.yaml(v0.3.0 案。急な注文の再計算、鍵、固定)と一致させる。
// UI 0.4.0 から、部品・受注・湯入れ条件・単価・計画の作成(契約にもともとある操作)も使う。
// 画面はこのファイルの Api インターフェースだけを使う。本物(HttpApi)とモック(mock/mockApi.ts)を差し替えられる。
export const API_BASE = "/api/v1";
export const API_VERSION = "0.3.0";

export interface Health {
  status: "ok";
  app_version: string;
  engine_version: string;
  schema_version: string;
  api_version: string;
}

export type ErrorCode =
  | "VALIDATION_ERROR"
  | "NOT_FOUND"
  | "CONFLICT"
  | "ENGINE_REJECTED"
  | "PLAN_HAS_VIOLATIONS"
  | "ENGINE_FAILED"
  | "RECORDING_FAILED"
  | "INTERNAL";

export interface ApiErrorBody {
  error: {
    code: ErrorCode;
    message: string;
    fields?: { field: string; message: string }[];
    engine_error?: unknown;
  };
}

/** API が返したエラー。message は画面にそのまま出せる日本語。 */
export class ApiError extends Error {
  constructor(
    readonly status: number,
    readonly body: ApiErrorBody,
  ) {
    super(body.error.message);
  }
  get code(): ErrorCode {
    return this.body.error.code;
  }
}

/** 一覧の形 */
export interface Page<T> {
  items: T[];
  total: number;
  limit: number;
  offset: number;
}

// ---- F1 部品・受注、湯入れ条件、F9 単価・損失率(v0.4.0 の UI から使う。契約は v0.3.0 のまま) ----

export interface Part {
  id: number;
  code: string;
  name: string;
  /** 1個あたりのアルミ使用量(kg) */
  weight_kg: number;
  is_active: boolean;
  note: string | null;
  created_at: string;
  updated_at: string;
}

export interface PartInput {
  code: string;
  name: string;
  weight_kg: number;
  note?: string | null;
}

export type PartPatch = Partial<PartInput> & { is_active?: boolean };

export type OrderStatus = "open" | "closed";

export interface Order {
  id: number;
  code: string;
  part_id: number;
  part_code: string;
  part_name: string;
  quantity: number;
  due_date: string;
  status: OrderStatus;
  note: string | null;
  created_at: string;
  updated_at: string;
}

export interface OrderInput {
  code: string;
  part_id: number;
  quantity: number;
  due_date: string;
  note?: string | null;
}

export interface OrderPatch {
  part_id?: number;
  quantity?: number;
  due_date?: string;
  status?: OrderStatus;
  note?: string | null;
}

export interface OrderQuery {
  status?: OrderStatus;
  due_from?: string;
  due_to?: string;
}

export interface PlantSettings {
  pour_capacity_kg: number;
  /** 余りの許容率(0〜0.5、既定 0.03) */
  remainder_tolerance_rate: number;
  min_fill_kg: number;
  default_pours_per_day: number;
  /** 再計算で固定する直近の稼働日数(v0.3.0) */
  fixed_working_days: number;
  updated_at: string;
}

export interface PlantSettingsInput {
  pour_capacity_kg: number;
  remainder_tolerance_rate: number;
  default_pours_per_day: number;
  fixed_working_days?: number;
  note?: string | null;
}

export interface Pricing {
  /** 円/kg。null は未設定 */
  unit_price_yen_per_kg: number | null;
  /** 0〜1。null は未設定 */
  remelt_loss_rate: number | null;
  note: string | null;
  created_at: string;
}

export interface PricingInput {
  unit_price_yen_per_kg: number | null;
  remelt_loss_rate: number | null;
  note?: string | null;
}

export interface PlanCreateInput {
  period_from: string;
  period_to: string;
  /** null(または省略)なら status=open の受注すべて */
  order_ids?: number[] | null;
  note?: string | null;
}

/** 祝日(F8)。is_builtin = 同梱データ(2026〜2027 年の国民の祝日) */
export interface Holiday {
  date: string;
  name: string;
  is_builtin: boolean;
}

export interface CalendarOverrideInput {
  is_working: boolean;
  pour_count?: number | null;
  reason?: string | null;
}

export interface CalendarPourSummary {
  plan_id: number;
  plan_state: PlanState;
  pour_index: number;
  lot_no: string;
  total_kg: number;
  has_late: boolean;
  has_violation: boolean;
  /** 利用者が鍵を付けた(v0.3.0) */
  locked: boolean;
  /** 再計算で動かさない(v0.3.0) */
  fixed: boolean;
}

export interface CalendarDay {
  date: string;
  /** ISO 曜日(1=月 … 7=日) */
  weekday: number;
  holiday_name: string | null;
  default_working: boolean;
  override: CalendarOverrideInput | null;
  is_available: boolean;
  pour_count: number;
  pours: CalendarPourSummary[];
}

export type PlanState = "draft" | "confirmed";

export interface PlanSummary {
  id: number;
  created_at: string;
  period_from: string;
  period_to: string;
  state: PlanState;
  pour_count: number;
  unassigned_kg: number;
  late_order_count: number;
  remainder_rate: number | null;
  adjustment_count: number;
  /** 受注・部品ごとに確定した部品の数(v0.4.0) */
  confirmed_item_count: number;
}

export interface PourItem {
  order_id: number;
  order_code: string;
  part_code: string;
  part_name: string;
  quantity: number;
  weight_kg: number;
  due_date: string;
  /** 遅れ日数(稼働日)。0 なら納期内 */
  late_days: number;
  /** 受注・部品ごとに確定した部品(v0.4.0)。動かせず、再計算でも日と個数が変わらない */
  confirmed: boolean;
}

export interface Pour {
  date: string;
  pour_index: number;
  lot_no: string;
  total_kg: number;
  remainder_kg: number;
  remainder_rate: number;
  items: PourItem[];
  money: { remelt_amount_yen: number | null; loss_amount_yen: number | null };
  /** 利用者が鍵を付けた(v0.3.0) */
  locked: boolean;
  /** この計画を作るときに固定として残した湯入れ(再計算でない計画では常に false。v0.3.0) */
  fixed: boolean;
  /** 固定の理由。両方に当たるときは LOCKED(v0.3.0) */
  fixed_reason: "LOCKED" | "HORIZON" | null;
}

export interface UnassignedItem {
  order_id: number;
  order_code: string;
  part_code: string;
  part_name: string;
  quantity: number;
  weight_kg: number;
  reason: "CANNOT_FILL" | "NO_AVAILABLE_DAY";
}

export interface PlanOrder {
  order_id: number;
  order_code: string;
  due_date: string;
  quantity: number;
  scheduled_quantity: number;
  unassigned_quantity: number;
  completion_date: string | null;
  /** 遅れ日数(稼働日)。未割付があり完了日が決まらなければ null */
  late_days: number | null;
  /** 受注・部品ごとに確定した個数(v0.4.0) */
  confirmed_quantity: number;
}

export interface Evaluation {
  pour_count: number;
  total_metal_kg: number;
  total_remainder_kg: number;
  remainder_rate: number | null;
  unassigned_kg: number;
  late_order_count: number;
  total_late_days: number;
  max_late_days: number;
  objective: { unfilled: number; lateness: number; remainder: number; total: number };
  remelt_amount_yen: number | null;
  loss_amount_yen: number | null;
}

export type ViolationCode =
  | "LOT_OUT_OF_RANGE"
  | "DAY_NOT_AVAILABLE"
  | "POUR_SLOT_FULL"
  | "DUPLICATE_SLOT"
  | "QUANTITY_MISMATCH"
  | "UNKNOWN_ORDER"
  | "FIXED_POUR_CHANGED"
  | "FIXED_ITEM_CHANGED";

export interface Violation {
  code: ViolationCode;
  message: string;
  date?: string | null;
  pour_index?: number | null;
  lot_no?: string | null;
  order_id?: number | null;
  total_kg?: number | null;
}

export interface Plan {
  id: number;
  created_at: string;
  period_from: string;
  period_to: string;
  state: PlanState;
  version: number;
  engine_version: string;
  settings: {
    pour_capacity_kg: number;
    min_fill_kg: number;
    unit_price_yen_per_kg: number | null;
    remelt_loss_rate: number | null;
  };
  pours: Pour[];
  unassigned: UnassignedItem[];
  orders: PlanOrder[];
  evaluation: Evaluation;
  baseline_evaluation: Evaluation;
  difference: {
    objective_total: number;
    remainder_kg: number;
    remelt_amount_yen: number | null;
    loss_amount_yen: number | null;
  };
  violations: Violation[];
  confirmed_at?: string | null;
  /** 受注・部品ごとに確定した部品(湯入れ × 受注)の数。計画全体の確定とは別(v0.4.0) */
  confirmed_item_count: number;
  /** 再計算の元にした計画(v0.3.0) */
  base_plan_id: number | null;
  /** 直近として固定した最後の日。再計算でない計画は null(v0.3.0) */
  fixed_until: string | null;
  /** 今日(as_of)から既定の稼働日数で再計算したら、直近として固定される最後の日。計画の期間外なら null(v0.3.0) */
  replan_horizon_until: string | null;
}

export type AdjustmentKind =
  | "move_item"
  | "move_pour"
  | "swap_pours"
  | "revert"
  | "lock_pour"
  | "unlock_pour"
  | "confirm_items"
  | "unconfirm_items";

/** 受注・部品ごとの確定(v0.4.0)。lot_no を省けば受注ごと、指定すればその湯入れの部品だけ */
export interface ConfirmItems {
  order_id: number;
  lot_no?: string | null;
}

export interface MoveItem {
  order_id: number;
  quantity: number;
  /** 移す元の湯入れ。null なら計画に入らなかった部品(unassigned)から(v0.2.1) */
  from_lot_no?: string | null;
  to_lot_no?: string | null;
  to_new_pour?: { date: string; pour_index: number } | null;
}

export interface AdjustmentInput {
  kind: AdjustmentKind;
  base_version?: number;
  move_item?: MoveItem;
  move_pour?: { lot_no: string; to_date: string; to_pour_index: number };
  swap_pours?: { lot_no_a: string; lot_no_b: string };
  revert?: { to_version: number };
  lock_pour?: { lot_no: string };
  unlock_pour?: { lot_no: string };
  confirm_items?: ConfirmItems;
  unconfirm_items?: ConfirmItems;
  reason: string | null;
}

/** 急な注文などで作り直す(v0.3.0)。直近 horizon 稼働日と鍵付きの湯入れを残し、ほかを作り直した新しい計画が返る */
export interface ReplanInput {
  /** 0〜10。省略すると湯入れ条件の fixed_working_days(既定 2)。null は送れない(契約は integer) */
  horizon_working_days?: number;
  /** 省略すると今日。これより前の湯入れは済みとみなす。null は送れない */
  as_of?: string;
  /** 省略すると元の計画の period_to。null は送れない */
  period_to?: string;
  note?: string | null;
}

/** 再計算のダイアログの入力から ReplanInput を作る。空欄の項目は送らない(null を送るとアプリ層が 422 を返す) */
export function replanInputFrom(form: { asOf: string; horizon: string; periodTo: string; note: string }): ReplanInput {
  const input: ReplanInput = {};
  if (form.asOf.trim() !== "") input.as_of = form.asOf.trim();
  if (form.horizon.trim() !== "") input.horizon_working_days = Number(form.horizon.trim());
  if (form.periodTo.trim() !== "") input.period_to = form.periodTo.trim();
  input.note = form.note.trim() || null;
  return input;
}

export interface Adjustment {
  id: number;
  plan_id: number;
  version: number;
  kind: AdjustmentKind;
  detail: Record<string, unknown>;
  reason: string | null;
  created_at: string;
}

/** 画面が使う API。本物とモックが同じ形を満たす。 */
export interface Api {
  readonly isMock: boolean;
  getHealth(): Promise<Health>;
  listParts(opts?: { q?: string; includeInactive?: boolean; limit?: number; offset?: number }): Promise<Page<Part>>;
  createPart(input: PartInput): Promise<Part>;
  updatePart(partId: number, patch: PartPatch): Promise<Part>;
  /** 受注から参照されていれば削除せず無効化する */
  deletePart(partId: number): Promise<void>;
  listOrders(opts?: OrderQuery & { limit?: number; offset?: number }): Promise<Page<Order>>;
  createOrder(input: OrderInput): Promise<Order>;
  updateOrder(orderId: number, patch: OrderPatch): Promise<Order>;
  deleteOrder(orderId: number): Promise<void>;
  getPlantSettings(): Promise<PlantSettings>;
  updatePlantSettings(input: PlantSettingsInput): Promise<PlantSettings>;
  getPricing(): Promise<{ current: Pricing; history: Pricing[] }>;
  updatePricing(input: PricingInput): Promise<Pricing>;
  /** 計画を作る(同期。最大 60 秒ほど) */
  createPlan(input: PlanCreateInput): Promise<Plan>;
  getCalendar(from: string, to: string, planId?: number): Promise<{ days: CalendarDay[] }>;
  setCalendarOverride(date: string, input: CalendarOverrideInput): Promise<CalendarDay>;
  clearCalendarOverride(date: string): Promise<CalendarDay>;
  /** その年の祝日(日付の昇順) */
  listHolidays(year: number): Promise<{ items: Holiday[] }>;
  /** 祝日を追加する。その日がすでに祝日なら名前を変える */
  upsertHoliday(date: string, name: string): Promise<Holiday>;
  deleteHoliday(date: string): Promise<void>;
  listPlans(limit?: number, offset?: number): Promise<Page<PlanSummary>>;
  getPlan(planId: number): Promise<Plan>;
  listAdjustments(planId: number): Promise<{ items: Adjustment[] }>;
  previewAdjustment(planId: number, input: AdjustmentInput, signal?: AbortSignal): Promise<Plan>;
  createAdjustment(planId: number, input: AdjustmentInput): Promise<Plan>;
  confirmPlan(planId: number, note: string | null): Promise<Plan>;
  replanPlan(planId: number, input: ReplanInput): Promise<Plan>;
  /** 記録の ZIP(CSV、F7)。期間は計画を作った日 */
  exportRecords(from: string, to: string): Promise<Blob>;
}

/** ローカルサーバーのアプリ API を呼ぶ。 */
export class HttpApi implements Api {
  readonly isMock = false;
  constructor(private readonly base: string = API_BASE) {}

  private async request<T>(method: string, path: string, body?: unknown, signal?: AbortSignal): Promise<T> {
    const init: RequestInit = { method, headers: { Accept: "application/json" } };
    if (signal) init.signal = signal;
    if (body !== undefined) {
      init.headers = { ...init.headers, "Content-Type": "application/json" };
      init.body = JSON.stringify(body);
    }
    const res = await fetch(`${this.base}${path}`, init);
    if (!res.ok) {
      let parsed: ApiErrorBody;
      try {
        parsed = (await res.json()) as ApiErrorBody;
      } catch {
        parsed = { error: { code: "INTERNAL", message: `サーバーのエラーです(${res.status})` } };
      }
      throw new ApiError(res.status, parsed);
    }
    if (res.status === 204) return undefined as T;
    return (await res.json()) as T;
  }

  getHealth(): Promise<Health> {
    return this.request("GET", "/health");
  }
  listParts(opts: { q?: string; includeInactive?: boolean; limit?: number; offset?: number } = {}): Promise<Page<Part>> {
    const q = new URLSearchParams({ limit: String(opts.limit ?? 500), offset: String(opts.offset ?? 0) });
    if (opts.q) q.set("q", opts.q);
    if (opts.includeInactive) q.set("include_inactive", "true");
    return this.request("GET", `/parts?${q.toString()}`);
  }
  createPart(input: PartInput): Promise<Part> {
    return this.request("POST", "/parts", input);
  }
  updatePart(partId: number, patch: PartPatch): Promise<Part> {
    return this.request("PATCH", `/parts/${partId}`, patch);
  }
  deletePart(partId: number): Promise<void> {
    return this.request("DELETE", `/parts/${partId}`);
  }
  listOrders(opts: OrderQuery & { limit?: number; offset?: number } = {}): Promise<Page<Order>> {
    const q = new URLSearchParams({ limit: String(opts.limit ?? 500), offset: String(opts.offset ?? 0) });
    if (opts.status) q.set("status", opts.status);
    if (opts.due_from) q.set("due_from", opts.due_from);
    if (opts.due_to) q.set("due_to", opts.due_to);
    return this.request("GET", `/orders?${q.toString()}`);
  }
  createOrder(input: OrderInput): Promise<Order> {
    return this.request("POST", "/orders", input);
  }
  updateOrder(orderId: number, patch: OrderPatch): Promise<Order> {
    return this.request("PATCH", `/orders/${orderId}`, patch);
  }
  deleteOrder(orderId: number): Promise<void> {
    return this.request("DELETE", `/orders/${orderId}`);
  }
  getPlantSettings(): Promise<PlantSettings> {
    return this.request("GET", "/settings/plant");
  }
  updatePlantSettings(input: PlantSettingsInput): Promise<PlantSettings> {
    return this.request("PUT", "/settings/plant", input);
  }
  getPricing(): Promise<{ current: Pricing; history: Pricing[] }> {
    return this.request("GET", "/settings/pricing");
  }
  updatePricing(input: PricingInput): Promise<Pricing> {
    return this.request("PUT", "/settings/pricing", input);
  }
  createPlan(input: PlanCreateInput): Promise<Plan> {
    return this.request("POST", "/plans", input);
  }
  getCalendar(from: string, to: string, planId?: number): Promise<{ days: CalendarDay[] }> {
    const q = new URLSearchParams({ from, to });
    if (planId !== undefined) q.set("plan_id", String(planId));
    return this.request("GET", `/calendar?${q.toString()}`);
  }
  setCalendarOverride(date: string, input: CalendarOverrideInput): Promise<CalendarDay> {
    return this.request("PUT", `/calendar/${date}`, input);
  }
  clearCalendarOverride(date: string): Promise<CalendarDay> {
    return this.request("DELETE", `/calendar/${date}`);
  }
  listHolidays(year: number): Promise<{ items: Holiday[] }> {
    return this.request("GET", `/holidays?year=${year}`);
  }
  upsertHoliday(date: string, name: string): Promise<Holiday> {
    return this.request("PUT", `/holidays/${date}`, { name });
  }
  deleteHoliday(date: string): Promise<void> {
    return this.request("DELETE", `/holidays/${date}`);
  }
  listPlans(limit = 50, offset = 0): Promise<Page<PlanSummary>> {
    return this.request("GET", `/plans?limit=${limit}&offset=${offset}`);
  }
  getPlan(planId: number): Promise<Plan> {
    return this.request("GET", `/plans/${planId}`);
  }
  listAdjustments(planId: number): Promise<{ items: Adjustment[] }> {
    return this.request("GET", `/plans/${planId}/adjustments`);
  }
  previewAdjustment(planId: number, input: AdjustmentInput, signal?: AbortSignal): Promise<Plan> {
    return this.request("POST", `/plans/${planId}/adjustments/preview`, input, signal);
  }
  createAdjustment(planId: number, input: AdjustmentInput): Promise<Plan> {
    return this.request("POST", `/plans/${planId}/adjustments`, input);
  }
  confirmPlan(planId: number, note: string | null): Promise<Plan> {
    return this.request("POST", `/plans/${planId}/confirm`, { note });
  }
  replanPlan(planId: number, input: ReplanInput): Promise<Plan> {
    return this.request("POST", `/plans/${planId}/replan`, input);
  }

  async exportRecords(from: string, to: string): Promise<Blob> {
    const q = new URLSearchParams({ from, to });
    const res = await fetch(`${this.base}/exports/records.zip?${q.toString()}`, { headers: { Accept: "application/zip, application/json" } });
    if (!res.ok) {
      let parsed: ApiErrorBody;
      try {
        parsed = (await res.json()) as ApiErrorBody;
      } catch {
        parsed = { error: { code: "INTERNAL", message: `サーバーのエラーです(${res.status})` } };
      }
      throw new ApiError(res.status, parsed);
    }
    return res.blob();
  }
}
