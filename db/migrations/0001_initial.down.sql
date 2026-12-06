-- 0001 の取り消し。開発用。ユーザー環境では使わない(記録が消える)。
BEGIN;
DROP TABLE IF EXISTS plan_notes, confirmed_pours, plan_confirmations, plan_adjustments, plan_runs,
  pricing_settings, plant_settings, calendar_overrides, holidays, orders, parts;
DROP FUNCTION IF EXISTS reject_modification();
DROP FUNCTION IF EXISTS set_updated_at();
COMMIT;
