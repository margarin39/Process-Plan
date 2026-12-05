# db — PostgreSQL スキーマとマイグレーション(持ち場: DB管理担当)

- `migrations/NNNN_<名前>.up.sql` と `.down.sql` を対にして置く。番号は 4 桁の連番。
  main に入ったファイルは書き換えない。変更は新しい番号で足す(_common.md 7)。
- マイグレーションツールは未定(DB管理担当が初回に候補を出し、マネージャーが決める)。
  決まるまでは `tools/db_check.sh` が psql で順に当てる。ファイル名は golang-migrate と同じ形にしてある。
- `seed/dev_seed.sql` は開発用のダミーデータ(`tools/gen_dummy.py` が生成)。配布物には入れない。
- スキーマ定義: [schema.md](schema.md)

## 確認(CI の db ジョブと同じ)

```sh
PGHOST=localhost PGUSER=postgres PGPASSWORD=postgres tools/db_check.sh
```

空 → 最新、追記のみテーブルの UPDATE 拒否、取り消し(最新 → 空)、1つ前 → 最新、seed の投入を確かめる。

## DB ユーザー(案)

| ユーザー | 権限 | 使う場面 |
|---|---|---|
| `ppos_migrator` | スキーマの所有者(DDL 可) | インストーラーがマイグレーションを当てるとき |
| `ppos_app` | テーブルの SELECT/INSERT/UPDATE/DELETE のみ(DDL 不可) | アプリ層の実行時 |

作成スクリプトとパスワードの扱いは DB管理担当と Installer担当が決める。パスワードはリポジトリに置かない(_common.md 13)。
