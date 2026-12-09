# スキーマ定義書(スキーマ版 0005 / 契約案)

単位: 重量は kg の `numeric(10,3)`(g 単位まで正確。エンジン契約の整数 g とはアプリ層が変換する)。
金額は円。日付は `date`、時刻は `timestamptz`。**追記のみ** のテーブルは UPDATE/DELETE をトリガーで拒む。

| テーブル | 機能 | 追記のみ | 内容 |
|---|---|---|---|
| `parts` | F1 | | 部品マスタ。`code` 一意、`weight_kg` > 0(上限はアプリ層が湯入れ1回の量で検証)、`is_active` |
| `orders` | F1 | | 受注。部品、数量 > 0、納期、`status`(open = 計画の対象 / closed) |
| `holidays` | F8 | | 祝日。`is_builtin` = 同梱データ(0002 で 2026〜2027 年) |
| `calendar_overrides` | F8 | | 日ごとの上書き。`is_working`(false = ブロック、true = 土曜などの解除)、`pour_count`(その日の湯入れ回数、NULL = 既定)、`reason` |
| `plant_settings` | 湯入れ条件 | ✓ | `pour_capacity_kg`(既定 120)、`remainder_tolerance_rate`(既定 0.03)、`default_pours_per_day`(既定 1)、`fixed_working_days`(再計算で固定する直近の稼働日数、既定 2。0004)。最新の行が現在値 |
| `pricing_settings` | F9 | ✓ | `unit_price_yen_per_kg`、`remelt_loss_rate`(NULL = 未設定。初期値は単価 NULL・損失率 0.05)。最新の行が現在値 |
| `plan_runs` | F7 | ✓ | 計画作成の実行。エンジンへの入力の写し(`engine_request`)、カレンダーの写し、エンジンの出力、版、使った設定の ID。再計算(0004)では `base_plan_run_id`(元の計画)、`as_of`(基準日)、`fixed_until`(直近として固定した最後の日)、`locked_lot_nos`(版 0 で鍵の付いた湯入れ)、`confirmed_items`(版 0 で確定していた部品。0005) |
| `plan_adjustments` | F5, F7 | ✓ | カレンダー上の手直し。版(1〜)、種類(move_item / move_pour / swap_pours / revert / lock_pour / unlock_pour / confirm_items / unconfirm_items。鍵は 0004、部品の確定は 0005)、何をどう変えたか、理由、手直し後の計画、残った violations の件数 |
| `plan_confirmations` | F5, F7 | ✓ | 採用した計画(計画全体の確定。1 計画作成につき 1 回。violations が 0 の版だけ) |
| `confirmed_pours` | F8 | ✓ | 確定した湯入れを日・回ごとに展開したもの(カレンダー表示と CSV 用) |
| `plan_notes` | F7 | ✓ | 利用者のメモ |

## 稼働可能日の決め方(アプリ層が計算し、エンジンへ `available_days` で渡す)

1. 既定: 月〜金で `holidays` にない日は稼働(回数 = `plant_settings.default_pours_per_day`)。土日と祝日は休み。
2. `calendar_overrides` があればそれで上書きする(`pour_count` が NULL なら既定の回数)。

稼働日(遅れ日数の数え方に使う、エンジンへ `working_days` で渡す)は 1・2 で稼働となる日。湯入れできる日と同じ決め方で、
最も早い納期までさかのぼって作る。ブロック(`is_working = false`)した日は稼働日に数えない。

## 下限の計算(アプリ層)

`min_fill_g = ceil(pour_capacity_kg × 1000 × (1 − remainder_tolerance_rate))`。既定では 116400 g。

## 過去の計画の再現

部品マスタやカレンダーを後で編集しても、`plan_runs.engine_request` と `calendar_snapshot` に当時の値が残るので、
どの値で作った計画かを再現できる。

## 再計算(0004、オーナー決定 2026-12-06)

急な注文が入ったら、元の計画の湯入れのうち `as_of` から直近 `fixed_working_days` 稼働日にあるものと、鍵の付いたものを固定して
組み直した計画を、新しい `plan_runs` の行として記録する(元の計画は変えない)。鍵は `plan_adjustments` の lock_pour / unlock_pour の
履歴と `plan_runs.locked_lot_nos` から、版ごとに決まる。`as_of` より前の元の湯入れ(元が確定済みのとき)で済んだ個数は
`calendar_snapshot.replan.poured` に残す。カレンダーに出す確定した湯入れは、その日を期間に含む確定計画のうち最後に確定したもの。

## 受注・部品ごとの確定(0005、オーナー要望 2026-12-08)

計画全体の確定(`plan_confirmations`)とは別に、湯入れの中の部品(湯入れ × 受注)を確定できる。受注ごとの確定は、
その受注が入っている湯入れの部品をまとめて確定する。確定は `plan_adjustments` の confirm_items / unconfirm_items として記録し
(湯入れの中身は変えず版が上がる。元に戻せる)、版ごとの確定した部品は `plan_runs.confirmed_items` と手直しの履歴から決まる。
再計算では、確定した部品を日・回・個数を変えずに残し、その湯入れの残りの重さを他の受注で埋め直す。再計算でできた計画の
`confirmed_items` に、引き継いだ確定を残す。`as_of` より前の確定した部品は、元の計画が下書きでも「済み」として受注数量から引く。
