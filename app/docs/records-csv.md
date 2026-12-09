# 記録の CSV(F7)の列の定義

`GET /api/v1/exports/records.zip?from=YYYY-MM-DD&to=YYYY-MM-DD` が返す ZIP の中身。
期間は計画を作った日(PPOS_TIMEZONE、既定 Asia/Tokyo の暦日)で選ぶ。
CSV は UTF-8(BOM 付き)、改行は CRLF。空欄は値がない(未設定・該当なし)ことを表し、0 で埋めない。
ZIP の中の `columns.csv` にも同じ定義を入れる。この文書は `python -m ppos_app docs` で作り直す(手で編集しない)。

## plan_runs.csv

| 列 | 単位 | 内容 |
|---|---|---|
| plan_id |  | 計画作成の ID(アプリ API の plan_id) |
| request_id |  | エンジンへの依頼の ID |
| created_at | 日時 | 計画を作った日時(ISO 8601、タイムゾーン付き) |
| period_from | 日付 | 湯入れを置き始める日 |
| period_to | 日付 | 湯入れを置く最後の日 |
| status |  | succeeded = 計画ができた / failed = エンジンが失敗した |
| error_code |  | 失敗したときのエンジンのエラーコード |
| app_version |  | アプリ層の版 |
| engine_version |  | エンジンの版 |
| contract_version |  | エンジン API 契約の版 |
| pour_capacity_kg | kg | 湯入れ1回の上限(その時点の設定) |
| min_fill_kg | kg | 湯入れ1回の下限(その時点の設定) |
| default_pours_per_day | 回 | 1日の湯入れ回数の既定(その時点の設定) |
| unit_price_yen_per_kg | 円/kg | アルミの購入単価(空欄 = 未設定) |
| remelt_loss_rate | 率 | 再溶解の損失率(空欄 = 未設定) |
| order_count | 行 | 計画に入れた受注の行数 |
| available_day_count | 日 | 湯入れできる日の数 |
| pour_count | 回 | エンジンが出した計画(版 0)の湯入れ回数 |
| total_remainder_kg | kg | 版 0 の余りの合計 |
| remainder_rate | 率 | 版 0 の余り率 |
| unassigned_kg | kg | 版 0 で計画に入らなかった重量 |
| late_order_count | 件 | 版 0 で納期に遅れる受注の数 |
| objective_total |  | 版 0 の目的関数の値(小さいほど良い) |
| baseline_objective_total |  | 比較基準(納期順に詰めただけ)の目的関数の値 |
| remelt_amount_yen | 円 | 版 0 の再溶解に回る金額(空欄 = 単価未設定) |
| loss_amount_yen | 円 | 版 0 の損失額(空欄 = 単価か損失率が未設定) |
| elapsed_ms | ミリ秒 | エンジンの所要時間 |
| adjustment_count | 回 | 手直しの回数 |
| confirmed_version |  | 確定した版(空欄 = 確定していない) |
| note |  | 計画を作るときのメモ |
| base_plan_id |  | 再計算の元にした計画の ID(空欄 = 再計算でない) |
| as_of | 日付 | 再計算の基準日(この日より前の湯入れは済み) |
| fixed_until | 日付 | 再計算で直近として固定した最後の日 |
| fixed_pour_count | 回 | 再計算で固定した湯入れの数 |

## plan_lots.csv

| 列 | 単位 | 内容 |
|---|---|---|
| plan_id |  | 計画作成の ID |
| version |  | 版(0 = エンジンの出力、1〜 = 手直し後) |
| date | 日付 | 湯入れの日 |
| pour_index |  | その日の何回目か(1 から) |
| lot_no |  | 湯入れ(ロット)の番号 |
| total_kg | kg | 湯入れの合計 |
| remainder_kg | kg | 余り(上限 − 合計) |
| remainder_rate | 率 | 余り ÷ 上限 |
| has_late |  | 納期を過ぎる部品を含むか(true/false) |
| remelt_amount_yen | 円 | 再溶解に回る金額 |
| loss_amount_yen | 円 | 損失額 |
| fixed |  | 再計算で固定した湯入れか(true/false) |
| locked |  | その版で鍵が付いていたか(true/false) |

## plan_items.csv

| 列 | 単位 | 内容 |
|---|---|---|
| plan_id |  | 計画作成の ID |
| version |  | 版 |
| lot_no |  | 湯入れの番号(空欄 = 計画に入らなかった部品) |
| date | 日付 | 湯入れの日 |
| pour_index |  | その日の何回目か |
| order_id |  | 受注の ID |
| order_code |  | 受注コード(その時点) |
| part_code |  | 部品コード(その時点) |
| part_name |  | 部品名(その時点) |
| part_weight_kg | kg | 部品1個の重量(その時点) |
| quantity | 個 | 個数 |
| weight_kg | kg | 個数 × 1個の重量 |
| due_date | 日付 | 納期 |
| late_days | 日 | 遅れ日数(稼働日で数える。0 = 納期内) |
| unassigned_reason |  | 計画に入らなかった理由(CANNOT_FILL = 下限に届かない / NO_AVAILABLE_DAY = 枠が足りない) |
| confirmed |  | その版で受注・部品ごとに確定していたか(true/false。計画に入らなかった部品は空欄) |

## plan_adjustments.csv

| 列 | 単位 | 内容 |
|---|---|---|
| plan_id |  | 計画作成の ID |
| version |  | この手直しでできた版 |
| created_at | 日時 | 手直しした日時 |
| kind |  | move_item = 部品を移す / move_pour = 湯入れを動かす / swap_pours = 入れ替え / revert = 元に戻す / lock_pour・unlock_pour = 鍵を付ける・外す / confirm_items・unconfirm_items = 受注・部品ごとに確定する・外す |
| detail | JSON | 何をどう変えたか |
| reason |  | 手直しの理由(空欄可) |
| violation_count | 件 | 手直し後に残った、確定を妨げる箇所の数 |
| violations |  | 確定を妨げる箇所の説明(改行区切り) |
| pour_count | 回 | 手直し後の湯入れ回数 |
| total_remainder_kg | kg | 手直し後の余りの合計 |
| late_order_count | 件 | 手直し後に納期に遅れる受注の数 |
| objective_total |  | 手直し後の目的関数の値 |

## plan_confirmations.csv

| 列 | 単位 | 内容 |
|---|---|---|
| plan_id |  | 計画作成の ID |
| version |  | 確定した版 |
| confirmed_at | 日時 | 確定した日時 |
| pour_count | 回 | 確定した計画の湯入れ回数 |
| total_remainder_kg | kg | 確定した計画の余りの合計 |
| remainder_rate | 率 | 確定した計画の余り率 |
| late_order_count | 件 | 確定した計画で納期に遅れる受注の数 |
| objective_total |  | 確定した計画の目的関数の値 |
| remelt_amount_yen | 円 | 確定した計画の再溶解に回る金額 |
| loss_amount_yen | 円 | 確定した計画の損失額 |
| note |  | 確定のときのメモ |

## plan_notes.csv

| 列 | 単位 | 内容 |
|---|---|---|
| plan_id |  | 計画作成の ID |
| created_at | 日時 | メモを書いた日時 |
| body |  | メモ |
