# e2_schedule — E2 工程スケジューリングと評価(持ち場: エンジン開発担当 E2)

ロットを湯入れの枠(`available_days[].date` × `pour_count`)に割り付け、目的関数
(未充足 ≫ 遅れ ≫ 余り)を制限内の改善で下げる。評価と金額(F4, F9)も持つ。
`ppos-engine schedule` / `evaluate` / `plan` の本体。

- 入力: ScheduleRequest, EvaluateRequest, PlanRequest / 出力: PlanResult
- 決定性: 同じ入力・同じ `random_seed`・`max_iterations` で打ち切ったときは同じ出力(`stats` を除く)

実装はまだない。最初の作業は組織・指示系統 第9節の初期指示書を見る。
