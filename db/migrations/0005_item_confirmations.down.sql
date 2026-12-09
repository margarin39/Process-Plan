-- 0005 の取り消し。部品の確定の手直し(confirm_items / unconfirm_items)の記録が残っていると、種類の制約を戻せずに失敗する(記録は消さない)。
BEGIN;
ALTER TABLE plan_adjustments DROP CONSTRAINT plan_adjustments_kind_check;
ALTER TABLE plan_adjustments ADD CONSTRAINT plan_adjustments_kind_check
  CHECK (kind IN ('move_item', 'move_pour', 'swap_pours', 'revert', 'lock_pour', 'unlock_pour'));
ALTER TABLE plan_runs DROP COLUMN confirmed_items;
COMMIT;
