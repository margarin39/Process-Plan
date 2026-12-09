// 入力画面のフォームの値を、アプリ API の入力の形にする(DOM を使わない。テストできるように分けている)。
// ここで確かめるのは「形」だけ(空欄、数の書式、桁数、範囲)。重複や参照先の有無などはアプリ層が確かめて返す。
// 計算はしない(下限 kg や合計は アプリ層が返した値を表示する)。

import type { OrderInput, PartInput, PlanCreateInput, PlantSettingsInput, PricingInput } from "./api.js";

/** 項目名 → 日本語のエラー文 */
export type FieldErrors = Record<string, string>;
export type Parsed<T> = { ok: true; value: T } | { ok: false; errors: FieldErrors };

/** コードの書式(契約の pattern と同じ) */
export const CODE_RE = /^[A-Za-z0-9._-]+$/;
/** 計画期間の上限(アプリ層と同じ「最長 3 か月を目安」= 93 日) */
export const MAX_PERIOD_DAYS = 93;

function result<T>(errors: FieldErrors, value: () => T): Parsed<T> {
  return Object.keys(errors).length > 0 ? { ok: false, errors } : { ok: true, value: value() };
}

/** 全角の数字・記号を半角にし、桁区切りのカンマと前後の空白を取る */
export function normalizeNumber(s: string): string {
  return s
    .replace(/[０-９．－＋]/g, (c) => String.fromCharCode(c.charCodeAt(0) - 0xfee0))
    .replace(/[,，\s]/g, "");
}

/** 小数の桁数(書式の確認用) */
function decimals(s: string): number {
  const i = s.indexOf(".");
  return i < 0 ? 0 : s.length - i - 1;
}

/**
 * 数の欄を読む。空欄は null。書式が悪ければ文字列(エラー文)を返す。
 * places は小数の桁数の上限。
 */
export function readNumber(raw: string, opts: { places: number; min?: number; max?: number; exclusiveMin?: number; integer?: boolean }): number | null | string {
  const s = normalizeNumber(raw);
  if (s === "") return null;
  if (!/^-?\d+(\.\d+)?$/.test(s)) return "数字で入力してください";
  if (opts.integer && s.includes(".")) return "整数で入力してください";
  if (decimals(s) > opts.places) return opts.places === 0 ? "整数で入力してください" : `小数は ${opts.places} 桁までで入力してください`;
  const n = Number(s);
  if (opts.exclusiveMin !== undefined && !(n > opts.exclusiveMin)) return `${opts.exclusiveMin} より大きい値を入力してください`;
  if (opts.min !== undefined && n < opts.min) return `${opts.min} 以上で入力してください`;
  if (opts.max !== undefined && n > opts.max) return `${opts.max} 以下で入力してください`;
  return n;
}

/** 百分率(3 → 0.03)。浮動小数の誤差を出さないよう小数 6 桁で丸める */
export function percentToRate(pct: number): number {
  return Number((pct / 100).toFixed(6));
}

/** 率(0.03 → "3")。表示と入力欄の初期値に使う */
export function rateToPercentText(rate: number | null): string {
  if (rate === null) return "";
  return String(Number((rate * 100).toFixed(4)));
}

/**
 * 日付を YYYY-MM-DD にする。Excel から貼り付けた 2027/2/10 や 2027-2-10 も受け付ける。
 * 読めなければ null。
 */
export function normalizeDate(raw: string): string | null {
  const m = raw.trim().match(/^(\d{4})[-/.年](\d{1,2})[-/.月](\d{1,2})日?$/);
  if (!m) return null;
  const y = Number(m[1]);
  const mo = Number(m[2]);
  const d = Number(m[3]);
  const dt = new Date(Date.UTC(y, mo - 1, d));
  if (dt.getUTCFullYear() !== y || dt.getUTCMonth() !== mo - 1 || dt.getUTCDate() !== d) return null;
  return `${String(y).padStart(4, "0")}-${String(mo).padStart(2, "0")}-${String(d).padStart(2, "0")}`;
}

function noteOrNull(s: string | undefined): string | null {
  const t = (s ?? "").trim();
  return t === "" ? null : t;
}

function checkCode(errors: FieldErrors, field: string, raw: string): string {
  const code = raw.trim();
  if (code === "") errors[field] = "入力してください";
  else if (code.length > 64) errors[field] = "64 文字までで入力してください";
  else if (!CODE_RE.test(code)) errors[field] = "半角の英数字と . _ - だけで入力してください";
  return code;
}

// ---- 部品 ----

export interface PartForm {
  code: string;
  name: string;
  weightKg: string;
  note: string;
}

/** capacityKg を渡すと、湯入れ1回の量より重い部品をエラーにする(アプリ層も確かめる) */
export function parsePartForm(f: PartForm, capacityKg?: number): Parsed<PartInput> {
  const errors: FieldErrors = {};
  const code = checkCode(errors, "code", f.code);
  const name = f.name.trim();
  if (name === "") errors.name = "入力してください";
  else if (name.length > 200) errors.name = "200 文字までで入力してください";
  const w = readNumber(f.weightKg, { places: 3, exclusiveMin: 0 });
  if (w === null) errors.weight_kg = "入力してください";
  else if (typeof w === "string") errors.weight_kg = w;
  else if (capacityKg !== undefined && w > capacityKg) errors.weight_kg = `湯入れ1回の量(${capacityKg}kg)以下で入力してください`;
  if (f.note.length > 2000) errors.note = "2000 文字までで入力してください";
  return result(errors, () => ({ code, name, weight_kg: w as number, note: noteOrNull(f.note) }));
}

// ---- 受注 ----

export interface OrderForm {
  code: string;
  /** 部品は一覧から選ぶ(部品コードで入れて ID に引き直す) */
  partId: number | null;
  quantity: string;
  dueDate: string;
  note: string;
}

export function parseOrderForm(f: OrderForm): Parsed<OrderInput> {
  const errors: FieldErrors = {};
  const code = checkCode(errors, "code", f.code);
  if (f.partId === null) errors.part_id = "部品を一覧から選んでください";
  const q = readNumber(f.quantity, { places: 0, min: 1, max: 2147483647, integer: true });
  if (q === null) errors.quantity = "入力してください";
  else if (typeof q === "string") errors.quantity = q;
  const due = f.dueDate.trim() === "" ? null : normalizeDate(f.dueDate);
  if (f.dueDate.trim() === "") errors.due_date = "入力してください";
  else if (due === null) errors.due_date = "日付を YYYY-MM-DD で入力してください";
  if (f.note.length > 2000) errors.note = "2000 文字までで入力してください";
  return result(errors, () => ({ code, part_id: f.partId as number, quantity: q as number, due_date: due as string, note: noteOrNull(f.note) }));
}

// ---- 湯入れ条件 ----

export interface PlantForm {
  capacityKg: string;
  /** 余りの許容(%)。3 なら 3% */
  tolerancePct: string;
  poursPerDay: string;
  fixedDays: string;
  note: string;
}

export function parsePlantForm(f: PlantForm): Parsed<PlantSettingsInput> {
  const errors: FieldErrors = {};
  const cap = readNumber(f.capacityKg, { places: 3, exclusiveMin: 0, max: 10000 });
  if (cap === null) errors.pour_capacity_kg = "入力してください";
  else if (typeof cap === "string") errors.pour_capacity_kg = cap;
  const tol = readNumber(f.tolerancePct, { places: 2, min: 0, max: 50 });
  if (tol === null) errors.remainder_tolerance_rate = "入力してください";
  else if (typeof tol === "string") errors.remainder_tolerance_rate = tol;
  const ppd = readNumber(f.poursPerDay, { places: 0, min: 1, max: 10, integer: true });
  if (ppd === null) errors.default_pours_per_day = "入力してください";
  else if (typeof ppd === "string") errors.default_pours_per_day = ppd;
  const fixed = readNumber(f.fixedDays, { places: 0, min: 0, max: 10, integer: true });
  if (typeof fixed === "string") errors.fixed_working_days = fixed;
  if (f.note.length > 2000) errors.note = "2000 文字までで入力してください";
  return result(errors, () => {
    const v: PlantSettingsInput = {
      pour_capacity_kg: cap as number,
      remainder_tolerance_rate: percentToRate(tol as number),
      default_pours_per_day: ppd as number,
      note: noteOrNull(f.note),
    };
    if (typeof fixed === "number") v.fixed_working_days = fixed; // 空欄なら送らない(今の値のまま)
    return v;
  });
}

// ---- 単価・損失率 ----

export interface PricingForm {
  /** 円/kg。空欄は未設定(null) */
  unitPrice: string;
  /** 再溶解の損失率(%)。空欄は未設定(null) */
  lossPct: string;
  note: string;
}

export function parsePricingForm(f: PricingForm): Parsed<PricingInput> {
  const errors: FieldErrors = {};
  const price = readNumber(f.unitPrice, { places: 2, min: 0, max: 9999999999 });
  if (typeof price === "string") errors.unit_price_yen_per_kg = price;
  const loss = readNumber(f.lossPct, { places: 2, min: 0, max: 100 });
  if (typeof loss === "string") errors.remelt_loss_rate = loss;
  if (f.note.length > 2000) errors.note = "2000 文字までで入力してください";
  return result(errors, () => ({
    unit_price_yen_per_kg: price as number | null,
    remelt_loss_rate: loss === null ? null : percentToRate(loss as number),
    note: noteOrNull(f.note),
  }));
}

// ---- 計画の作成 ----

export interface PlanForm {
  periodFrom: string;
  periodTo: string;
  /** true なら対象(open)の受注すべて(order_ids = null) */
  allOpen: boolean;
  selectedIds: number[];
  note: string;
}

/** 暦日の差(to − from、日) */
export function daysBetween(from: string, to: string): number {
  return Math.round((Date.parse(`${to}T00:00:00Z`) - Date.parse(`${from}T00:00:00Z`)) / 86_400_000);
}

export function parsePlanForm(f: PlanForm): Parsed<PlanCreateInput> {
  const errors: FieldErrors = {};
  const from = normalizeDate(f.periodFrom);
  const to = normalizeDate(f.periodTo);
  if (!from) errors.period_from = "日付を入力してください";
  if (!to) errors.period_to = "日付を入力してください";
  if (from && to) {
    if (to < from) errors.period_to = "始まりより後の日にしてください";
    else if (daysBetween(from, to) + 1 > MAX_PERIOD_DAYS) errors.period_to = `期間は ${MAX_PERIOD_DAYS} 日以内にしてください`;
  }
  if (!f.allOpen && f.selectedIds.length === 0) errors.order_ids = "受注を 1 件以上選んでください";
  if (f.note.length > 2000) errors.note = "2000 文字までで入力してください";
  return result(errors, () => ({
    period_from: from as string,
    period_to: to as string,
    order_ids: f.allOpen ? null : [...f.selectedIds].sort((a, b) => a - b),
    note: noteOrNull(f.note),
  }));
}

// ---- Excel からのまとめて貼り付け ----

/** 貼り付けた表を行と列に分ける。Excel のコピー(タブ区切り)と、カンマ区切りを受け付ける。空行は飛ばす */
export function parseTable(text: string): string[][] {
  const lines = text.replace(/^﻿/, "").split(/\r?\n/).filter((l) => l.trim() !== "");
  const sep = lines.some((l) => l.includes("\t")) ? "\t" : ",";
  return lines.map((l) => l.split(sep).map((c) => c.trim().replace(/^"(.*)"$/, "$1")));
}

export interface PasteResult<T> {
  rows: { line: number; value: T }[];
  errors: { line: number; message: string }[];
}

function errorText(errors: FieldErrors, labels: Record<string, string>): string {
  return Object.entries(errors)
    .map(([k, m]) => `${labels[k] ?? k}: ${m}`)
    .join("、");
}

/** 1 行目が見出し(数の列が数として読めない)なら飛ばす */
function skipHeader(table: string[][], numericCol: number): { rows: string[][]; offset: number } {
  const first = table[0];
  if (first && typeof readNumber(first[numericCol] ?? "", { places: 6 }) !== "number") return { rows: table.slice(1), offset: 2 };
  return { rows: table, offset: 1 };
}

const PART_LABELS: Record<string, string> = { code: "部品コード", name: "名前", weight_kg: "重さ", note: "メモ" };
const ORDER_LABELS: Record<string, string> = { code: "受注コード", part_id: "部品コード", quantity: "数", due_date: "納期", note: "メモ" };

/** 部品の貼り付け: 部品コード / 名前 / 重さ(kg/個) / メモ(任意) */
export function partsFromPaste(text: string, capacityKg?: number): PasteResult<PartInput> {
  const { rows, offset } = skipHeader(parseTable(text), 2);
  const out: PasteResult<PartInput> = { rows: [], errors: [] };
  rows.forEach((cells, i) => {
    const line = i + offset;
    if (cells.length < 3) {
      out.errors.push({ line, message: "部品コード・名前・重さの 3 列が要ります" });
      return;
    }
    const r = parsePartForm({ code: cells[0] ?? "", name: cells[1] ?? "", weightKg: cells[2] ?? "", note: cells[3] ?? "" }, capacityKg);
    if (r.ok) out.rows.push({ line, value: r.value });
    else out.errors.push({ line, message: errorText(r.errors, PART_LABELS) });
  });
  return out;
}

/** 受注の貼り付け: 受注コード / 部品コード / 数 / 納期 / メモ(任意)。部品コードは登録済みの部品から引く */
export function ordersFromPaste(text: string, partIdByCode: Map<string, number>): PasteResult<OrderInput> {
  const { rows, offset } = skipHeader(parseTable(text), 2);
  const out: PasteResult<OrderInput> = { rows: [], errors: [] };
  rows.forEach((cells, i) => {
    const line = i + offset;
    if (cells.length < 4) {
      out.errors.push({ line, message: "受注コード・部品コード・数・納期の 4 列が要ります" });
      return;
    }
    const partCode = (cells[1] ?? "").trim();
    const partId = partIdByCode.get(partCode) ?? null;
    const r = parseOrderForm({ code: cells[0] ?? "", partId, quantity: cells[2] ?? "", dueDate: cells[3] ?? "", note: cells[4] ?? "" });
    if (r.ok) out.rows.push({ line, value: r.value });
    else {
      if (partId === null && partCode !== "") r.errors.part_id = `${partCode} は登録されていないか、無効になっています`;
      out.errors.push({ line, message: errorText(r.errors, ORDER_LABELS) });
    }
  });
  return out;
}

// ---- 祝日(F8) ----

/** 祝日をまとめて追加できる日数の上限(年末年始・お盆の休みを 1 回で入れられる長さ) */
export const MAX_HOLIDAY_SPAN_DAYS = 31;
/** アプリ API が受け付ける年(listHolidays の year と同じ範囲) */
export const HOLIDAY_YEAR_MIN = 2026;
export const HOLIDAY_YEAR_MAX = 2100;

export interface HolidayForm {
  /** 日付(終わりの日を入れれば始まりの日) */
  from: string;
  /** 終わりの日(任意。空なら 1 日だけ) */
  to?: string;
  name: string;
}

/** 祝日の追加フォームを、登録する日付の一覧と名前にする */
export function parseHolidayForm(f: HolidayForm): Parsed<{ dates: string[]; name: string }> {
  const errors: FieldErrors = {};
  const from = normalizeDate(f.from);
  const toRaw = (f.to ?? "").trim();
  const to = toRaw === "" ? from : normalizeDate(toRaw);
  if (f.from.trim() === "") errors.date = "日付を入力してください";
  else if (!from) errors.date = "日付は 2027-05-01 の形で入力してください";
  else if (Number(from.slice(0, 4)) < HOLIDAY_YEAR_MIN || Number(from.slice(0, 4)) > HOLIDAY_YEAR_MAX)
    errors.date = `${HOLIDAY_YEAR_MIN}〜${HOLIDAY_YEAR_MAX} 年の日付を入力してください`;
  if (toRaw !== "" && !to) errors.to = "日付は 2027-05-05 の形で入力してください";
  else if (from && to && !errors.date) {
    if (to < from) errors.to = "始まりの日より後の日にしてください";
    else if (Number(to.slice(0, 4)) > HOLIDAY_YEAR_MAX) errors.to = `${HOLIDAY_YEAR_MAX} 年までの日付を入力してください`;
    else if (daysBetween(from, to) + 1 > MAX_HOLIDAY_SPAN_DAYS) errors.to = `まとめて入れられるのは ${MAX_HOLIDAY_SPAN_DAYS} 日までです`;
  }
  const name = f.name.trim();
  if (name === "") errors.name = "名前を入力してください(例: 夏季休業)";
  else if (name.length > 100) errors.name = "100 文字以内で入力してください";
  return result(errors, () => {
    const dates: string[] = [];
    for (let d = from as string; d <= (to as string); d = nextDay(d)) dates.push(d);
    return { dates, name };
  });
}

function nextDay(iso: string): string {
  const [y, m, d] = iso.split("-").map(Number) as [number, number, number];
  const dt = new Date(Date.UTC(y, m - 1, d + 1));
  return dt.toISOString().slice(0, 10);
}
