// 数値の表示形式。計算はしない(値はアプリ API が返したものをそのまま整形する)。

export function kg(v: number | null | undefined, digits = 1): string {
  if (v === null || v === undefined) return "—";
  return `${v.toFixed(digits)}kg`;
}

export function pct(v: number | null | undefined, digits = 1): string {
  if (v === null || v === undefined) return "—";
  return `${(v * 100).toFixed(digits)}%`;
}

/** 金額。null は未設定(単価か損失率がない)。 */
export function yen(v: number | null | undefined): string {
  if (v === null || v === undefined) return "未設定";
  return `${v.toLocaleString("ja-JP")}円`;
}

/** 差(比較基準 − 計画)。正なら「防いだ」分。 */
export function signedYen(v: number | null | undefined): string {
  if (v === null || v === undefined) return "未設定";
  const s = v > 0 ? "+" : "";
  return `${s}${v.toLocaleString("ja-JP")}円`;
}
