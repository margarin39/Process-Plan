-- 0001 初期スキーマ(契約案 v0.1.0)
-- 命名: テーブルは複数形の snake_case、主キーは id(bigint identity)、外部キーは <単数>_id。
-- 重量は kg の numeric(10,3)(= g 単位で正確)。金額は円。日付は date、時刻は timestamptz。
-- 記録(plan_* と *_settings)は追記のみ。UPDATE/DELETE はトリガーで拒む。

BEGIN;

-- 共通: updated_at の自動更新
CREATE FUNCTION set_updated_at() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
  NEW.updated_at := now();
  RETURN NEW;
END $$;

-- 共通: 追記のみのテーブルで UPDATE/DELETE を拒む
CREATE FUNCTION reject_modification() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
  RAISE EXCEPTION 'table % is append-only', TG_TABLE_NAME USING ERRCODE = 'restrict_violation';
END $$;

-- ===== F1 部品マスタと受注 =====
CREATE TABLE parts (
  id          bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
  code        text NOT NULL UNIQUE CHECK (code ~ '^[A-Za-z0-9._-]{1,64}$'),
  name        text NOT NULL CHECK (length(name) BETWEEN 1 AND 200),
  weight_kg   numeric(10,3) NOT NULL CHECK (weight_kg > 0),  -- 上限(湯入れ1回の量)はアプリ層で検証
  is_active   boolean NOT NULL DEFAULT true,
  note        text,
  created_at  timestamptz NOT NULL DEFAULT now(),
  updated_at  timestamptz NOT NULL DEFAULT now()
);
CREATE TRIGGER parts_updated_at BEFORE UPDATE ON parts FOR EACH ROW EXECUTE FUNCTION set_updated_at();

CREATE TABLE orders (
  id          bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
  code        text NOT NULL UNIQUE CHECK (code ~ '^[A-Za-z0-9._-]{1,64}$'),
  part_id     bigint NOT NULL REFERENCES parts(id) ON DELETE RESTRICT,
  quantity    integer NOT NULL CHECK (quantity > 0),
  due_date    date NOT NULL,
  status      text NOT NULL DEFAULT 'open' CHECK (status IN ('open', 'closed')),
  note        text,
  created_at  timestamptz NOT NULL DEFAULT now(),
  updated_at  timestamptz NOT NULL DEFAULT now()
);
CREATE INDEX orders_status_due_idx ON orders (status, due_date);
CREATE INDEX orders_part_idx ON orders (part_id);
CREATE TRIGGER orders_updated_at BEFORE UPDATE ON orders FOR EACH ROW EXECUTE FUNCTION set_updated_at();

-- ===== F8 カレンダー =====
-- 既定: 平日 = 稼働、土日と holidays = 休み。calendar_overrides で日ごとに上書きする。
CREATE TABLE holidays (
  day         date PRIMARY KEY,
  name        text NOT NULL CHECK (length(name) BETWEEN 1 AND 100),
  is_builtin  boolean NOT NULL DEFAULT false,  -- 同梱データ由来か
  updated_at  timestamptz NOT NULL DEFAULT now()
);
CREATE TRIGGER holidays_updated_at BEFORE UPDATE ON holidays FOR EACH ROW EXECUTE FUNCTION set_updated_at();

CREATE TABLE calendar_overrides (
  day         date PRIMARY KEY,
  is_working  boolean NOT NULL,                 -- false = ブロック、true = 土曜などのブロック解除
  pour_count  smallint CHECK (pour_count BETWEEN 1 AND 10),  -- NULL なら既定の回数
  reason      text CHECK (length(reason) <= 200),
  updated_at  timestamptz NOT NULL DEFAULT now(),
  CHECK (is_working OR pour_count IS NULL)
);
CREATE TRIGGER calendar_overrides_updated_at BEFORE UPDATE ON calendar_overrides FOR EACH ROW EXECUTE FUNCTION set_updated_at();

-- ===== 設定(追記のみ。最新の行が現在値) =====
CREATE TABLE plant_settings (
  id                        bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
  pour_capacity_kg          numeric(10,3) NOT NULL CHECK (pour_capacity_kg > 0),
  remainder_tolerance_rate  numeric(5,4)  NOT NULL CHECK (remainder_tolerance_rate BETWEEN 0 AND 0.5),
  default_pours_per_day     smallint      NOT NULL CHECK (default_pours_per_day BETWEEN 1 AND 10),
  note                      text,
  created_at                timestamptz NOT NULL DEFAULT now()
);
CREATE TRIGGER plant_settings_append_only BEFORE UPDATE OR DELETE ON plant_settings FOR EACH ROW EXECUTE FUNCTION reject_modification();
-- 既定値: 1回 120kg、余り許容 3%、1日1回
INSERT INTO plant_settings (pour_capacity_kg, remainder_tolerance_rate, default_pours_per_day, note)
VALUES (120.000, 0.0300, 1, '初期値');

CREATE TABLE pricing_settings (
  id                     bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
  unit_price_yen_per_kg  numeric(12,2) CHECK (unit_price_yen_per_kg >= 0),   -- NULL = 未設定
  remelt_loss_rate       numeric(5,4)  CHECK (remelt_loss_rate BETWEEN 0 AND 1),  -- NULL = 未設定
  note                   text,
  created_at             timestamptz NOT NULL DEFAULT now()
);
CREATE TRIGGER pricing_settings_append_only BEFORE UPDATE OR DELETE ON pricing_settings FOR EACH ROW EXECUTE FUNCTION reject_modification();
-- 初期値: 購入単価は未設定(NULL、利用者が入力)。再溶解の損失率は 5%(ガス坩堝炉の一般的な溶解損失 4〜6% の中央。
-- 根拠は組織・指示系統 第11節。現場の値が分かれば利用者が変える)。
INSERT INTO pricing_settings (unit_price_yen_per_kg, remelt_loss_rate, note) VALUES (NULL, 0.0500, '初期値(損失率は一般値 5%)');

-- ===== F7 記録(追記のみ。v2.0 へ引き継ぐ) =====
-- 計画作成の実行。入力の写し(PlanRequest)とエンジンの出力(PlanResult または EngineError)をそのまま残す。
CREATE TABLE plan_runs (
  id                   bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
  request_id           text NOT NULL UNIQUE,
  created_at           timestamptz NOT NULL DEFAULT now(),
  period_from          date NOT NULL,
  period_to            date NOT NULL CHECK (period_to >= period_from),
  status               text NOT NULL CHECK (status IN ('succeeded', 'failed')),
  app_version          text NOT NULL,
  engine_version       text,
  contract_version     text NOT NULL,
  plant_settings_id    bigint NOT NULL REFERENCES plant_settings(id),
  pricing_settings_id  bigint NOT NULL REFERENCES pricing_settings(id),
  engine_request       jsonb NOT NULL,  -- PlanRequest(部品マスタ・受注・稼働可能日・設定の写し)
  calendar_snapshot    jsonb NOT NULL,  -- その時点の holidays と calendar_overrides(期間内)
  engine_response      jsonb NOT NULL,  -- PlanResult または EngineError
  elapsed_ms           integer,
  note                 text
);
CREATE INDEX plan_runs_created_idx ON plan_runs (created_at);
CREATE TRIGGER plan_runs_append_only BEFORE UPDATE OR DELETE ON plan_runs FOR EACH ROW EXECUTE FUNCTION reject_modification();

-- 手直しの履歴。version は 1 から。各版の計画(PlanResult、evaluate の出力)を丸ごと残す。
CREATE TABLE plan_adjustments (
  id           bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
  plan_run_id  bigint NOT NULL REFERENCES plan_runs(id),
  version      integer NOT NULL CHECK (version >= 1),
  kind         text NOT NULL CHECK (kind IN ('move_item', 'move_pour')),
  detail       jsonb NOT NULL,   -- 何をどう変えたか(AdjustmentInput)
  reason       text,             -- なぜ(空欄可)
  result       jsonb NOT NULL,   -- 手直し後の PlanResult
  created_at   timestamptz NOT NULL DEFAULT now(),
  UNIQUE (plan_run_id, version)
);
CREATE TRIGGER plan_adjustments_append_only BEFORE UPDATE OR DELETE ON plan_adjustments FOR EACH ROW EXECUTE FUNCTION reject_modification();

-- 採用した計画。1つの計画作成につき確定は1回。
CREATE TABLE plan_confirmations (
  id            bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
  plan_run_id   bigint NOT NULL UNIQUE REFERENCES plan_runs(id),
  version       integer NOT NULL CHECK (version >= 0),  -- 0 = エンジンの出力のまま
  result        jsonb NOT NULL,                         -- 採用した PlanResult
  note          text,
  confirmed_at  timestamptz NOT NULL DEFAULT now()
);
CREATE TRIGGER plan_confirmations_append_only BEFORE UPDATE OR DELETE ON plan_confirmations FOR EACH ROW EXECUTE FUNCTION reject_modification();

-- 確定した湯入れ(カレンダー表示と CSV 用に、確定時に展開して保存する)
CREATE TABLE confirmed_pours (
  id                    bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
  plan_confirmation_id  bigint NOT NULL REFERENCES plan_confirmations(id),
  day                   date NOT NULL,
  pour_index            smallint NOT NULL CHECK (pour_index BETWEEN 1 AND 10),
  lot_no                text NOT NULL,
  total_kg              numeric(10,3) NOT NULL,
  remainder_kg          numeric(10,3) NOT NULL,
  has_late              boolean NOT NULL,
  UNIQUE (plan_confirmation_id, day, pour_index)
);
CREATE INDEX confirmed_pours_day_idx ON confirmed_pours (day);
CREATE TRIGGER confirmed_pours_append_only BEFORE UPDATE OR DELETE ON confirmed_pours FOR EACH ROW EXECUTE FUNCTION reject_modification();

CREATE TABLE plan_notes (
  id           bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
  plan_run_id  bigint NOT NULL REFERENCES plan_runs(id),
  body         text NOT NULL CHECK (length(body) BETWEEN 1 AND 2000),
  created_at   timestamptz NOT NULL DEFAULT now()
);
CREATE TRIGGER plan_notes_append_only BEFORE UPDATE OR DELETE ON plan_notes FOR EACH ROW EXECUTE FUNCTION reject_modification();

COMMIT;
