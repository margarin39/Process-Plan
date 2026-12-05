-- 0002 の取り消し: 同梱の祝日だけを消す(利用者が足した祝日は残す)
BEGIN;
DELETE FROM holidays WHERE is_builtin AND day BETWEEN DATE '2026-01-01' AND DATE '2027-12-31';
COMMIT;
