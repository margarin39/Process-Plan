# e1_lots — E1 ロット編成(持ち場: エンジン開発担当 E1)

受注を湯入れ1回分(`constraints.min_fill_g`〜`pour_capacity_g`)のロットに詰める。`ppos-engine lots` の本体。

- 入力: PlanRequest / 出力: LotSet(`contracts/engine/schemas/lots.schema.json`)
- 比較基準(baseline): 同じ受注を納期順に先頭から詰めただけの単純な計画も出す
- `ppos::is_lot_total_in_range`(`common/include/ppos/contract.hpp`)の持ち主

実装はまだない。最初の作業は組織・指示系統 第9節の初期指示書を見る。
