-- 0003 の取り消し。開発用(swap_pours / revert の行があると失敗する)。
BEGIN;
ALTER TABLE plan_adjustments DROP COLUMN violation_count;
ALTER TABLE plan_adjustments DROP CONSTRAINT plan_adjustments_kind_check;
ALTER TABLE plan_adjustments ADD CONSTRAINT plan_adjustments_kind_check
  CHECK (kind IN ('move_item', 'move_pour'));
COMMIT;
