# db — PostgreSQL スキーマとマイグレーション(持ち場: DB管理担当)

- `migrations/NNNN_<名前>.up.sql` と `.down.sql` を対にして置く。番号は 4 桁の連番。
  main に入ったファイルは書き換えない。変更は新しい番号で足す(_common.md 7)。
- マイグレーションの適用(案): アプリ層に同梱した `python -m ppos_app migrate` が、未適用の `.up.sql` を番号順に当てる。
  適用済みの版は golang-migrate と同じ形の表 `schema_migrations(version, dirty)` に持つので、後で golang-migrate に替えても引き継げる。
  追加の実行ファイルが要らず、Python を同梱するインストーラーからそのまま呼べる。取り消し(down)は `tools/db_check.sh` で確かめる。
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

作成スクリプト(案): [roles.sql](roles.sql)。DB の作成、2つのユーザー、既定の権限(ppos_migrator が作る表に ppos_app の
SELECT/INSERT/UPDATE/DELETE)を入れる。パスワードはインストーラーが作成後に設定し、リポジトリに置かない(_common.md 13)。
`ppos_app` で `CREATE TABLE` が拒まれ、計画の作成・確定ができることを手元で確かめた。
