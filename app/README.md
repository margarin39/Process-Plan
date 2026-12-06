# app — アプリケーション層(ppos-app 0.2.0、持ち場: アプリ層担当)

UI にアプリ API([contracts/app-api/openapi.yaml](../contracts/app-api/openapi.yaml) v0.3.0)を出し、
DB(PostgreSQL、スキーマ 0004)を読み書きし、エンジン(`ppos-engine`、契約 v0.3.0)を呼ぶ。

- HTTP は標準ライブラリの `http.server`、DB ドライバは `psycopg[binary]` 3.2(Windows の wheel があり同梱できる)。
- 127.0.0.1 だけで待ち受け、外部へ接続しない。

## 動かす

```sh
pip install -e ".[dev]"
export PPOS_DATABASE_URL="host=localhost dbname=ppos user=ppos_migrator"   # パスワードは PGPASSWORD などで渡す
python -m ppos_app migrate                       # db/migrations を当てる(DDL 権限のあるユーザーで)
export PPOS_DATABASE_URL="host=localhost dbname=ppos user=ppos_app"
python -m ppos_app load-dummy calendar_busy      # 開発用: ダミーデータ9種のどれかを入れる
PPOS_ENGINE=/path/to/ppos-engine python -m ppos_app serve --port 8765
```

| 環境変数 | 既定 | 内容 |
|---|---|---|
| `PPOS_DATABASE_URL` | (空 = libpq の `PGHOST` などを使う) | PostgreSQL の接続文字列 |
| `PPOS_ENGINE` | `ppos-engine` | エンジンの実行ファイル(引数付きも可) |
| `PPOS_ENGINE_TIMEOUT_S` | 120 | エンジン1回の待ち時間の上限 |
| `PPOS_MAX_ITERATIONS` | 10000000 | エンジンの改善の反復回数(E2 の推奨値) |
| `PPOS_RANDOM_SEED` | 12345 | 乱数の種(固定。決定性) |
| `PPOS_TIMEZONE` | Asia/Tokyo | 記録の出力の期間を決める暦日 |
| `PPOS_MIGRATIONS_DIR` | `<repo>/db/migrations` | 配布物でのマイグレーションの場所 |
| `PPOS_UI_DIR` | (なし) | UI のビルド結果。指定すると `/` 以下で配る |

ダミーデータ9種: `small` `large` `limit` `small_parts_only` `heavy_mixed` `cannot_fill` `calendar_busy`
`pricing_unset` `multi_pour`(中身は [testdata/README.md](../testdata/README.md))。部品・受注・カレンダーの上書きを置き換え、
湯入れ条件と単価を履歴に足す。記録のテーブルは消さない。

## 中身

| モジュール | 内容 |
|---|---|
| `server.py` | ルーティングと HTTP。応答の形は契約どおり |
| `masters.py` | 部品・受注・カレンダー・祝日・湯入れ条件・単価(入力検証とトランザクション) |
| `calendar.py` | 稼働可能日と日ごとの湯入れ回数(`db/schema.md` の決め方)、遅れ日数を数える稼働日 |
| `plans.py` | 計画の作成・再計算・手直し・鍵・試算・元に戻す・確定・メモ。記録(plan_*)は追記のみ |
| `adjust.py` | カレンダー上の手直し(move_pour / swap_pours / move_item)を湯入れの並びに当てる純粋な計算 |
| `engine.py` | `ppos-engine` の呼び出し(stdin/stdout の JSON、終了コード 0/2/3) |
| `exports.py` | 記録の ZIP(CSV)。列の定義は [docs/records-csv.md](docs/records-csv.md) |
| `db.py` | 接続とマイグレーションの適用(`schema_migrations` は golang-migrate と同じ形) |
| `dummy.py` | ダミーデータ9種を DB に入れる(開発用) |

## 決めたこと(契約の範囲内の解釈)

- **エンジンへ渡す ID**: 受注は受注コード、部品は部品コード(その時点の値)。DB の ID と表示名は
  `plan_runs.calendar_snapshot.masters` に写しを残す(受注や部品を後で消しても、過去の計画を表示・出力できる)。
- **版**: 0 = エンジンの出力。手直しごとに 1 増える。`revert` はその版の結果をそのまま新しい版として記録する(エンジンは呼ばない。同じ入力から同じ結果なので)。
- **手直しで 422 にするもの**: 操作が成り立たないとき(ない湯入れ、移す個数が足りない、移し先の指定が両方/なし、今以降の版への revert)。
  下限〜上限を外れる、使えない日・枠に置く、枠が重なる、は受け付けて `violations` に出す(判定はエンジン)。
- **move_item の新しい湯入れの番号**: `A<版3桁>`(例: 版 4 で作れば `A004`)。
- **計画期間**: 最長 93 日(「3 か月を目安」)。受注は最大 500 行(エンジン契約の上限)。
- **violations の message**: エンジンの message は開発者向けなので、code から日本語を作る。
- **急な注文の再計算**(`POST /plans/{id}/replan`): 元の計画の最新の版から、as_of(既定は今日)以降の直近 N 稼働日
  (既定は設定の fixed_working_days = 2)の湯入れと鍵付きの湯入れを、湯入れの番号を変えずに固定し(エンジンの fixed_pours)、
  status=open の受注と固定分の受注で組み直す。as_of より前の湯入れは、元が確定済みなら済みとして受注数量から引く(再計算を重ねても前の分を引き継ぐ)。
- **鍵**: 手直しの lock_pour / unlock_pour。版が上がり、revert で戻る。湯入れを動かしても鍵はついていく。確定済みの計画には付けられない。
- **カレンダー(確定した湯入れ)**: 同じ日を期間に含む確定計画が複数あれば、最後に確定したものを出す。
- **失敗した計画作成**: `plan_runs.status = failed` で記録し、一覧(`GET /plans`)には出さない。CSV には出す。

## テスト

```sh
PGHOST=localhost PGUSER=postgres PGPASSWORD=postgres python -m pytest -q
# 本物のエンジンで回す(計画の中身を前提にしないテストはすべて通る)
PPOS_TEST_ENGINE=../engine/build/ppos-engine PGHOST=localhost PGUSER=postgres PGPASSWORD=postgres python -m pytest -q
```

テストごとに、マイグレーションを当てたひな形 DB を複製して使う。エンジンは `tests/fake_engine.py`(契約どおりの入出力をする代わり)。
すべての応答を契約の Schema で検査する(`tests/contract.py`)。PostgreSQL がなければ DB のテストを飛ばす(CI は `PPOS_REQUIRE_DB=1` で失敗にする)。
