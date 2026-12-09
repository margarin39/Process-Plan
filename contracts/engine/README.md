# エンジン API 契約 v0.4.0(案)

提供: エンジン開発担当(E1 ロット編成、E2 工程スケジューリング) / 使う側: アプリ層担当

エンジンは DB と UI を知らない純粋な計算部品で、Windows で動くコマンドラインプログラム `ppos-engine` にする。
JSON を標準入力で受け取り、標準出力に JSON を1つだけ書く。ログは標準エラーへ。

## コマンド

| コマンド | 入力 | 出力 | 担当 | 用途 |
|---|---|---|---|---|
| `ppos-engine plan` | [PlanRequest](schemas/plan_request.schema.json) | [PlanResult](schemas/plan_result.schema.json) | E1+E2 | 計画を作る(アプリ層が通常使う) |
| `ppos-engine lots` | PlanRequest | [LotSet](schemas/lots.schema.json) | E1 | ロット編成だけ(E1→E2 の受け渡し形式) |
| `ppos-engine schedule` | [ScheduleRequest](schemas/schedule_request.schema.json) | PlanResult | E2 | LotSet から割り付けと改善 |
| `ppos-engine evaluate` | [EvaluateRequest](schemas/evaluate_request.schema.json) | PlanResult | E2 | カレンダー上で手直しした計画の検証と再評価(最適化しない)。守っていない箇所は `violations` に列挙する |
| `ppos-engine version` | なし | `{"name","version","contract_version"}` | 共有 | 版の確認 |

失敗したときは [EngineError](schemas/error.schema.json) を標準出力に書く。

| 終了コード | 意味 | 例 |
|---|---|---|
| 0 | 成功 | |
| 2 | 入力の誤り | INVALID_JSON, SCHEMA_VIOLATION, CONTRACT_VERSION_MISMATCH, DUPLICATE_ID, UNKNOWN_PART, UNKNOWN_ORDER, PART_TOO_HEAVY, INVALID_FIXED_POUR, UNKNOWN_COMMAND |
| 3 | 内部エラー | INTERNAL, NOT_IMPLEMENTED |

例: [examples/](examples/)。`tiny.*` では部品 C(50kg)は組み合わせが作れず「未充足」になる。
`tiny_out_of_range.*` は、手直しで湯入れが下限を割った計画を evaluate した例(violations が2件)。
`tiny_replan.*` は、1/4 の湯入れを固定したまま急な注文 O4 を足して組み直した例。
`tiny_refill.*` は、1/4 の湯入れのうち O2(部品 B)だけを確定して組み直し、残りの重さを O1 で埋めた例(v0.4.0)。

## 単位と表現

- **重量は整数の g**。120kg = `120000`、116.4kg = `116400`。浮動小数点の誤差で範囲の判定がぶれないようにするため。
  DB とアプリ API は kg(小数 3 桁)で、アプリ層が変換する。
- **日付** は `YYYY-MM-DD`。
- **遅れ日数は稼働日で数える**(オーナー確定 2026-12-06)。納期の翌日から湯入れの日までに含まれる `working_days` の日数。
  例: 金曜納期で翌週月曜に湯入れ → 1日の遅れ。稼働日はアプリ層がカレンダーから作り、ブロック解除した土曜を含み、ブロックした日は含まない。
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

**不変条件 1**: `plan` と `schedule` が出すすべてのロットの合計は `min_fill_g` 以上 `pour_capacity_g` 以下。入らない部品は `unassigned`(reason `CANNOT_FILL`)に出す。
手直し(`evaluate`)では範囲外のロットも受け取り、`violations` に `LOT_OUT_OF_RANGE` として出す。violations が残った計画はアプリ層が確定させない。
**不変条件 2**: 受注ごとに `quantity = scheduled_quantity + unassigned_quantity`。
**不変条件 3**: 納期を過ぎる部品は `schedule[].late_items` と `orders[].late_days` に必ず出す。

## 再計算(急な注文、v0.3.0)

急な注文が入ったら、アプリ層はその注文を足して `plan` をもう一度呼ぶ。そのとき、動かしたくない湯入れを
`PlanRequest.fixed_pours` で渡す(省略可、既定は空)。

- **何を固定するか**(オーナー確定 2026-12-06): 確定済みの計画のうち、今日から固定期間(設定値、既定 2 稼働日)にある湯入れと、
  利用者がカレンダーで鍵をかけた湯入れ。どれを渡すかはアプリ層が決め、エンジンは渡されたものをそのまま守る。
- エンジンは固定の湯入れを同じ枠・同じ中身で計画に入れ(`schedule[].fixed = true`)、その枠には他のロットを置かない。
  残りの数量(`quantity` − 固定分)だけを組み合わせ、空いている枠に割り付けて改善する。評価・遅れ・比較基準は固定分も含めて計算する
  (比較基準も固定の湯入れはそのまま使う)。
- `orders[].quantity` は、まだ湯入れしていない数量にする(済んだ湯入れの分はアプリ層が引き、その湯入れは渡さない)。
- 固定の湯入れは、使える枠の中で、合計が `min_fill_g`〜`pour_capacity_g`、同じ枠に2つ置かない、受注の数量を超えない。
  守っていなければ入力の誤り `INVALID_FIXED_POUR`(終了コード 2)。
- `evaluate` では、手直しで固定の湯入れを動かしたり中身を変えたりすると `FIXED_POUR_CHANGED` の violation になる。
- `lots` / `schedule` の LotSet では、固定分は lots にも unassigned にも入れない(lots + unassigned + 固定分 = quantity)。
- 固定の湯入れに `lot_id` を付けて渡すと、結果でもその lot_id のまま返す(再計算の前後で番号が変わらない)。ほかの湯入れには、それと重ならない L0001 からの番号を枠の順に振る。`lot_id` を省いた固定の湯入れも連番になる。

## 受注・部品ごとの確定(v0.4.0、案)

利用者は計画全体のほかに、受注ごと(その受注の、計画に入っている部品すべて)や部品ごと(カレンダーの1つの湯入れの中の
1つの受注)に確定できる(オーナー要望 2026-12-08)。確定していない部品は、再計算で新しい注文と一緒に組み直す。

- アプリ層は、確定した部品がある湯入れのうち、まるごと固定しない(直近の固定期間でも鍵付きでもない)ものを、
  `fixed_pours[]` に `refill: true` と確定した部品だけの `items` で渡す。`lot_id` を付ければ番号はそのまま返る。
- エンジンは確定した部品を同じ枠に同じ個数で置き、その湯入れの残りの重さ(`min_fill_g` − 確定分 〜 `pour_capacity_g` − 確定分)を、
  固定されていない受注から余りが最も少なくなる組み合わせで埋める(`best_fill`、同じ重さなら納期の早い受注)。
  その湯入れで確定した受注は足さない(確定した個数が変わらないように)。refill の湯入れは枠の昇順に1つずつ埋め、
  埋めた分も固定として扱う(改善で動かさない)。その後、残りの数量で E1・E2 を今までどおり行う。
- 結果では `schedule[].fixed = false`、`schedule[].fixed_order_ids` に確定した受注を出す(まるごと固定の湯入れは全部の受注)。
- **埋めきれないとき**(下限に届く組み合わせがない): 何も足さずに確定した部品だけで置き、`violations` に `LOT_OUT_OF_RANGE`
  (その湯入れの date / pour_index / lot_id / total_g)を出す。終了コードは 0。不変条件 1 の例外になる(オーナー確定 2026-12-09)。
  アプリ層は、violations が残る計画を確定させない(今の手直しと同じ)。
- 確定した部品の合計が `pour_capacity_g` を超える、枠が使えない、などは今までどおり `INVALID_FIXED_POUR`。
- `evaluate`: refill の湯入れは、確定した部品が同じ枠に同じ個数で残っていればよい(埋めた分は手直しで動かせる)。
  守っていなければ受注ごとに `FIXED_ITEM_CHANGED`(order_id 付き)。`fixed_order_ids` には守られている受注だけを入れる。
- `lots` / `schedule` / `evaluate` も入口で同じように埋めてから計算するので、`lots` → `schedule` は `plan` と同じ結果になり、
  `evaluate` の比較基準も `plan` と同じになる。
- `refill` を使わなければ、結果は 0.3.0 と同じ(`fixed_order_ids` が増えるだけ)。

## 目的関数

```
total = weights.unfilled  × 未割り当ての重量 g
      + weights.lateness  × Σ(遅れ日数(稼働日) × その部品の重量 g)   ※ 部品ごと、遅れていなければ 0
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

**同じ入力からは、毎回同じ計画を返す**(オーナー確定 2026-12-06)。出力の JSON は `stats.elapsed_ms` を除いてバイト列まで同じにする。

- 改善は `settings.random_seed` で乱数を固定し、`settings.max_iterations` 回(またはそれ以前に改善が止まった時点)で打ち切る。
  **時間では打ち切らない**ので、PC の速さで結果は変わらない。v0.1.0 の `time_limit_ms` は廃止した。
- 60 秒以内という性能の目標は、E2 が `max_iterations` の既定値を v1.0 の上限の規模に合わせて決めることで守る。
- 並列化するときもスレッド数やスケジューリングで結果が変わらないようにする。浮動小数点は判定に使わない(重量・目的関数は整数)。
- 出力の配列の並び順はすべて決めてある(schedule は枠の昇順、orders は入力の順、unassigned は order_id の昇順)。
- 決定性テスト: `testdata/engine/` の全パターンを2回ずつ実行し、`elapsed_ms` を除いて一致すること。
  Windows と Linux のビルド間でも一致することを目標にする(標準ライブラリの乱数分布は実装で違うので使わず、乱数は自前で実装する)。

## 性能

v1.0 の上限(受注 500 行、3 か月、部品 1 ロット 1,000 個まで)で 60 秒以内。`testdata/engine/limit.plan_request.json` で測る。

## 未決事項(承認時に確認)

1. (解決 2026-12-06)決定性は「毎回同じ結果」。時間での打ち切りを廃止した。
2. (解決 2026-12-06)手直しは Outlook のようなカレンダー上で行う。範囲外になった湯入れは拒まずに `violations` で示し、カレンダー上で直してもらう。確定は violations が 0 のときだけ。
3. 116.4kg に届かない部品を次の湯入れへ回すか、在庫品で埋めるか(現場の確認、v2.0 まで)。v0.2.0 も「未充足」として表示する。
4. (解決 2026-12-06)遅れ日数は稼働日で数える。PlanRequest に `working_days` を追加した。
5. (解決 2026-12-09)確定した部品の湯入れを再計算で埋めきれないときは、計画を出して `LOT_OUT_OF_RANGE`(要修正)で示す。エラーにはしない。

## 変更履歴

- 0.4.0(2026-12-08、案): 受注・部品ごとの確定(オーナー要望 2026-12-08)。`fixed_pours[].refill`(省略可)、
  PlanResult の `schedule[].fixed_order_ids`、violation `FIXED_ITEM_CHANGED` を追加。refill を埋めきれないとき plan も
  `LOT_OUT_OF_RANGE` の violation を返す。refill を使わなければ結果は 0.3.0 と同じ。

- 0.3.0(2026-12-06): 急な注文の再計算(オーナー確定 2026-12-06)。PlanRequest に `fixed_pours`(省略可)を追加、
  PlanResult の `schedule[].fixed` を追加、エラー `INVALID_FIXED_POUR`、violation `FIXED_POUR_CHANGED` を追加。
  `fixed_pours` を使わなければ、結果は 0.2.0 と同じ(`fixed` が常に false になるだけ)。

- 0.2.0(2026-12-06): 決定性を「毎回同じ」に(`settings.time_limit_ms` を廃止、`stats.stopped_by` から `time_limit` を外し `not_optimized` を追加)。
  遅れ日数を稼働日で数える(PlanRequest に `working_days` を追加)。
  `evaluate` は範囲外などをエラーにせず `PlanResult.violations` に列挙する(エラーコード LOT_OUT_OF_RANGE / DAY_NOT_AVAILABLE / DUPLICATE_DAY / QUANTITY_MISMATCH は violation の code へ移した)。
- 0.1.0(2026-12-05): 初版。
