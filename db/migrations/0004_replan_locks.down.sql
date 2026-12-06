-- 0004 の取り消し。鍵の手直し(lock_pour / unlock_pour)の記録が残っていると、種類の制約を戻せずに失敗する(記録は消さない)。
BEGIN;
ALTER TABLE plan_adjustments DROP CONSTRAINT plan_adjustments_kind_check;
ALTER TABLE plan_adjustments ADD CONSTRAINT plan_adjustments_kind_check
  CHECK (kind IN ('move_item', 'move_pour', 'swap_pours', 'revert'));
DROP INDEX plan_runs_base_idx;
ALTER TABLE plan_runs DROP CONSTRAINT plan_runs_replan_check;
ALTER TABLE plan_runs DROP COLUMN locked_lot_nos;
ALTER TABLE plan_runs DROP COLUMN fixed_until;
ALTER TABLE plan_runs DROP COLUMN as_of;
ALTER TABLE plan_runs DROP COLUMN base_plan_run_id;
ALTER TABLE plant_settings DROP COLUMN fixed_working_days;
COMMIT;
