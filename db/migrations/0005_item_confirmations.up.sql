-- 0005 受注・部品ごとの確定(オーナー要望 2026-12-08)
-- 計画全体の確定(plan_confirmations)とは別に、湯入れの中の部品(湯入れ × 受注)を確定できる。
-- 確定した部品は、再計算で日・回・個数を変えずに残し、その湯入れの残りの重さを他の受注で埋め直す(エンジン契約 0.4.0 の refill)。
-- - plan_adjustments.kind: confirm_items / unconfirm_items。鍵と同じく湯入れは変えずに版が上がり、元に戻せる
-- - plan_runs.confirmed_items: 版 0 の時点で確定していた部品 [{"lot_no": "L0001", "order_id": "<受注コード>"}]
--   (再計算で引き継いだもの。手直しの履歴とあわせて版ごとに決まる)
BEGIN;
ALTER TABLE plan_runs ADD COLUMN confirmed_items jsonb NOT NULL DEFAULT '[]'
  CHECK (jsonb_typeof(confirmed_items) = 'array');

ALTER TABLE plan_adjustments DROP CONSTRAINT plan_adjustments_kind_check;
ALTER TABLE plan_adjustments ADD CONSTRAINT plan_adjustments_kind_check
  CHECK (kind IN ('move_item', 'move_pour', 'swap_pours', 'revert', 'lock_pour', 'unlock_pour',
                  'confirm_items', 'unconfirm_items'));
COMMIT;
