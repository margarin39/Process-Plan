# installer — Windows 向け配布物(持ち場: Installer+exe開発担当)

エンジン(ppos-engine.exe)、アプリ層の実行環境、UI のビルド成果物、PostgreSQL を1つのインストーラーにまとめ、
ネット接続なしの Windows PC でローカルサーバーを自動で起動する(F6)。

- v1.0 の範囲: 新規インストールとアンインストール(記録は消さない)。アップデートとデータ移行は v2.0。
- インストーラーの道具(Inno Setup / WiX など)、PostgreSQL の版と同梱方法、ローカルサーバーのポートは担当が提案して決める。
- 署名鍵・配布先・公開はオーナーが決める。タグの push はしない。
- アップデートでマイグレーションを当てる前にバックアップを取る(v2.0)。

## 受け渡し票(各担当が記入し、毎リリース更新する)

組織・指示系統 第4節の票。各担当は自分の成果物の行を PR で更新する。

| 項目 | engine | app | ui | db |
|---|---|---|---|---|
| 成果物名と版(タグ) | ppos-engine 0.0.1 | ppos-app 0.0.1 | ppos-ui 0.0.1 | schema 0003 |
| ビルドのコマンドと出力先 | `cmake -S engine -B engine/build && cmake --build engine/build --config Release` → `engine/build/(Release/)ppos-engine(.exe)` | 未定 | `cd ui && npm ci && npm run build` → `ui/dist/` | `db/migrations/*.up.sql` を番号順 |
| 実行時の依存 | なし(静的リンク) | Python 3.12 以上(同梱方法は未定) | ブラウザ(Edge) | PostgreSQL(版は未定) |
| 設定項目と既定値 | なし(すべて標準入力の JSON) | ポート 8765(仮)、DB 接続先 | なし | アプリ用ユーザーとマイグレーション用ユーザーを分ける |
| DB の初期データ | — | — | — | 0001 の設定の初期値、0002 の祝日。`db/seed/dev_seed.sql` は配布物に入れない |
| 動作確認の手順 | `ppos-engine version` | `GET /api/v1/health` | 画面に「接続しました」 | `tools/db_check.sh` |
