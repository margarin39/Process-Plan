-- 0003 カレンダー上の手直し(オーナー決定 2026-12-06)
-- 手直しの種類に swap_pours(2つの湯入れの入れ替え)と revert(指定した版に戻す)を足す。
-- 手直しの結果に残った violations(下限〜上限を外れた湯入れなど)の件数を持つ。確定は件数 0 のときだけ。
BEGIN;
ALTER TABLE plan_adjustments DROP CONSTRAINT plan_adjustments_kind_check;
ALTER TABLE plan_adjustments ADD CONSTRAINT plan_adjustments_kind_check
  CHECK (kind IN ('move_item', 'move_pour', 'swap_pours', 'revert'));
ALTER TABLE plan_adjustments ADD COLUMN violation_count integer NOT NULL DEFAULT 0 CHECK (violation_count >= 0);
COMMIT;
