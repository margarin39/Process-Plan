// 日付の表示と並べ方だけを扱う(稼働日・遅れ日数などの計算はアプリ層とエンジンが行う)。
// 日付は "YYYY-MM-DD" の文字列で持ち、時差の影響を受けないよう UTC で計算する。

export function parseDate(iso: string): Date {
  const [y, m, d] = iso.split("-").map(Number);
  return new Date(Date.UTC(y ?? 1970, (m ?? 1) - 1, d ?? 1));
}

export function formatDate(d: Date): string {
  return d.toISOString().slice(0, 10);
}

export function addDays(iso: string, n: number): string {
  const d = parseDate(iso);
  d.setUTCDate(d.getUTCDate() + n);
  return formatDate(d);
}

/** ISO 曜日(1=月 … 7=日) */
export function isoWeekday(iso: string): number {
  const w = parseDate(iso).getUTCDay();
  return w === 0 ? 7 : w;
}

export function startOfMonth(iso: string): string {
  return `${iso.slice(0, 7)}-01`;
}

export function addMonths(iso: string, n: number): string {
  const d = parseDate(startOfMonth(iso));
  d.setUTCMonth(d.getUTCMonth() + n);
  return formatDate(d);
}

export function endOfMonth(iso: string): string {
  return addDays(addMonths(iso, 1), -1);
}

/** 週の初め(月曜) */
export function startOfWeek(iso: string): string {
  return addDays(iso, 1 - isoWeekday(iso));
}

/** 月表示の範囲: 月初を含む週の月曜〜月末を含む週の日曜 */
export function monthGridRange(iso: string): { from: string; to: string } {
  const from = startOfWeek(startOfMonth(iso));
  const to = addDays(startOfWeek(endOfMonth(iso)), 6);
  return { from, to };
}

export function eachDay(from: string, to: string): string[] {
  const out: string[] = [];
  for (let d = from; d <= to; d = addDays(d, 1)) out.push(d);
  return out;
}

export const WEEKDAY_LABELS = ["月", "火", "水", "木", "金", "土", "日"] as const;

export function weekdayLabel(iso: string): string {
  return WEEKDAY_LABELS[isoWeekday(iso) - 1] ?? "";
}

/** 例: 2027年2月 */
export function monthLabel(iso: string): string {
  const d = parseDate(iso);
  return `${d.getUTCFullYear()}年${d.getUTCMonth() + 1}月`;
}

/** 例: 2/8(月) */
export function shortDateLabel(iso: string): string {
  const d = parseDate(iso);
  return `${d.getUTCMonth() + 1}/${d.getUTCDate()}(${weekdayLabel(iso)})`;
}
