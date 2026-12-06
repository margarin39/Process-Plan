# エンジン API 契約 v0.1.0(案)

提供: エンジン開発担当(E1 ロット編成、E2 工程スケジューリング) / 使う側: アプリ層担当

エンジンは DB と UI を知らない純粋な計算部品で、Windows で動くコマンドラインプログラム `ppos-engine` にする。
JSON を標準入力で受け取り、標準出力に JSON を1つだけ書く。ログは標準エラーへ。

## コマンド

| コマンド | 入力 | 出力 | 担当 | 用途 |
|---|---|---|---|---|
| `ppos-engine plan` | [PlanRequest](schemas/plan_request.schema.json) | [PlanResult](schemas/plan_result.schema.json) | E1+E2 | 計画を作る(アプリ層が通常使う) |
| `ppos-engine lots` | PlanRequest | [LotSet](schemas/lots.schema.json) | E1 | ロット編成だけ(E1→E2 の受け渡し形式) |
| `ppos-engine schedule` | [ScheduleRequest](schemas/schedule_request.schema.json) | PlanResult | E2 | LotSet から割り付けと改善 |
| `ppos-engine evaluate` | [EvaluateRequest](schemas/evaluate_request.schema.json) | PlanResult | E2 | 手直しした計画の検証と再評価(最適化しない) |
| `ppos-engine version` | なし | `{"name","version","contract_version"}` | 共有 | 版の確認 |

失敗したときは [EngineError](schemas/error.schema.json) を標準出力に書く。

| 終了コード | 意味 | 例 |
|---|---|---|
| 0 | 成功 | |
| 2 | 入力の誤り | INVALID_JSON, SCHEMA_VIOLATION, CONTRACT_VERSION_MISMATCH, DUPLICATE_ID, UNKNOWN_PART, UNKNOWN_ORDER, PART_TOO_HEAVY, LOT_OUT_OF_RANGE, DAY_NOT_AVAILABLE, DUPLICATE_DAY, QUANTITY_MISMATCH, UNKNOWN_COMMAND |
| 3 | 内部エラー | INTERNAL, NOT_IMPLEMENTED |

例: [examples/](examples/)(`tiny.*`)。部品 C(50kg)は組み合わせが作れず「未充足」になる。

## 単位と表現

- **重量は整数の g**。120kg = `120000`、116.4kg = `116400`。浮動小数点の誤差で範囲の判定がぶれないようにするため。
  DB とアプリ API は kg(小数 3 桁)で、アプリ層が変換する。
- **日付** は `YYYY-MM-DD`。遅れ日数は暦日の差(土日も数える)。
- **金額** は円の整数。計画全体の金額は、全体の余り g から計算して最後に1回だけ四捨五入する(ロットごとの丸めた値の合計とは一致しないことがある)。
- **率** は 0〜1 の小数、6 桁に丸める。
- 単価や損失率が未設定(null)なら、その金額も null(0 で埋めない)。

## 湯入れの条件(constraints)

工場ごとの設定値で、アプリ層が DB の `plant_settings` から渡す(オーナー決定 2026-12-05)。

| 項目 | 既定 | 説明 |
|---|---|---|
| `pour_capacity_g` | 120000 | 1回の湯入れの上限 |
| `min_fill_g` | 116400 | 下限 = ceil(上限 × (1 − 余り許容率))。余り許容率の既定は 3% |
| `default_pours_per_day` | 1 | 1日の湯入れ回数の既定 |

日ごとの湯入れ回数は `available_days[].pour_count` で渡す(カレンダーで日ごとに変えられる)。
同じ日の複数回は `pour_index`(1 から)で区別する。複数の炉は v2.0。

**不変条件 1**: すべてのロットの合計は `min_fill_g` 以上 `pour_capacity_g` 以下。入らない部品は `unassigned`(reason `CANNOT_FILL`)に出す。
**不変条件 2**: 受注ごとに `quantity = scheduled_quantity + unassigned_quantity`。
**不変条件 3**: 納期を過ぎる部品は `schedule[].late_items` と `orders[].late_days` に必ず出す。

## 目的関数

```
total = weights.unfilled  × 未割り当ての重量 g
      + weights.lateness  × Σ(ロットの日 − 納期 の遅れ日数 × その部品の重量 g)   ※ 部品ごと、遅れていなければ 0
      + weights.remainder × Σ 余り g
```

優先順位は **未充足 ≫ 遅れ ≫ 余り**(オーナー確定 2026-12-05)。重みの既定は 1000000 / 1000 / 1。
重みは設定値で、v1.0 の記録から調整する。

比較基準(baseline): E1 が同じ受注を納期順に先頭から詰めただけのロットを作り、E2 が使える枠に先頭から順に並べたもの。
`difference` = baseline − 計画(正なら「防いだ」分)。品質基準: ダミーデータで `evaluation.objective.total` ≤ `baseline.evaluation.objective.total`。

## 金額(F9)

| 指標 | 計算 |
|---|---|
| 余り率 | 余り g ÷ 上限 g(ロットごと)、余り g の合計 ÷ (湯入れ回数 × 上限 g)(計画全体) |
| 再溶解に回る金額 | 余り kg × 購入単価 |
| 損失額 | 余り kg × 購入単価 × 再溶解の損失率(既定 5%) |

## 決定性(不変条件 4)

同じ入力からは、`stats` を除いて同じ出力を返す。改善は `settings.random_seed` で乱数を固定し、`settings.max_iterations` 回で打ち切る。
`time_limit_ms`(既定 30000)は安全のための上限で、これで打ち切った場合は `stats.stopped_by = "time_limit"` になり、
PC の速さによって結果が変わりうる。v1.0 の上限の規模で `max_iterations` が時間内に終わるよう、E2 が既定値を決める。
決定性テストは `max_iterations` で打ち切る設定で行う。

## 性能

v1.0 の上限(受注 500 行、3 か月、部品 1 ロット 1,000 個まで)で 60 秒以内。`testdata/engine/limit.plan_request.json` で測る。

## 未決事項(承認時に確認)

1. 手直しで1回の湯入れが範囲を外れる場合、v0.1.0 では `evaluate` が拒む(不変条件 1 を手直しにも適用)。現場の判断で範囲外を許すかはオーナーに確認する。
2. 116.4kg に届かない部品を次の湯入れへ回すか、在庫品で埋めるか(現場の確認、v2.0 まで)。v0.1.0 は「未充足」として表示する。
3. 遅れ日数を暦日で数えるか稼働日で数えるか。v0.1.0 は暦日。
