-- 0004 急な注文の再計算(オーナー決定 2026-12-06: 直近の固定稼働日と鍵付きの湯入れだけ固定して組み直す)
-- - plant_settings.fixed_working_days: 再計算で固定する直近の稼働日数(既定 2)
-- - plan_runs: 再計算の元にした計画、基準日(as_of)、直近として固定した最後の日、版 0 の時点で鍵の付いた湯入れ
-- - plan_adjustments.kind: 鍵を付ける/外す(lock_pour / unlock_pour)。手直しと同じく版が上がり、元に戻せる
BEGIN;
ALTER TABLE plant_settings ADD COLUMN fixed_working_days smallint NOT NULL DEFAULT 2
  CHECK (fixed_working_days BETWEEN 0 AND 10);

ALTER TABLE plan_runs ADD COLUMN base_plan_run_id bigint REFERENCES plan_runs(id);
ALTER TABLE plan_runs ADD COLUMN as_of date;                 -- 再計算の基準日(この日より前の元の湯入れは済み)
ALTER TABLE plan_runs ADD COLUMN fixed_until date;           -- 直近として固定した最後の日(固定なしなら NULL)
ALTER TABLE plan_runs ADD COLUMN locked_lot_nos text[] NOT NULL DEFAULT '{}';  -- 版 0 で鍵の付いた湯入れ
ALTER TABLE plan_runs ADD CONSTRAINT plan_runs_replan_check
  CHECK ((base_plan_run_id IS NULL AND as_of IS NULL) OR (base_plan_run_id IS NOT NULL AND as_of IS NOT NULL));
CREATE INDEX plan_runs_base_idx ON plan_runs (base_plan_run_id);

ALTER TABLE plan_adjustments DROP CONSTRAINT plan_adjustments_kind_check;
ALTER TABLE plan_adjustments ADD CONSTRAINT plan_adjustments_kind_check
  CHECK (kind IN ('move_item', 'move_pour', 'swap_pours', 'revert', 'lock_pour', 'unlock_pour'));
COMMIT;
