# installer — Windows 向け配布物(installer 0.1.0、持ち場: Installer+exe開発担当)

エンジン(ppos-engine.exe)、アプリ層の実行環境、UI のビルド成果物、PostgreSQL を1つのインストーラーにまとめ、
ネット接続なしの Windows PC でローカルサーバーを自動で起動する(F6)。

- v1.0 の範囲: 新規インストールとアンインストール(記録は消さない)。アップデートとデータ移行は v2.0。
- 署名鍵・配布先・公開はオーナーが決める。タグの push はしない。いまのインストーラーは署名なし(SmartScreen の警告が出る)。
- アップデートでマイグレーションを当てる前にバックアップを取る(v2.0)。

## 決めたこと

| 項目 | 決めたこと | 理由 |
|---|---|---|
| 道具 | Inno Setup 6(`ppos.iss`)。日本語の画面 | 無料、1つの exe にまとまる、CI(windows-latest)で作れる。WiX(MSI)より書く量が少ない |
| Python | 公式の埋め込み版 3.12.10(x64)を `{app}\python` に置き、`site-packages` に ppos_app と psycopg[binary] 3.2.3(libpq 入り)を入れる | PC に Python が要らない。3.12 は CI と同じ版。3.12.10 は 3.12 で Windows 用バイナリが出た最後の版 |
| PostgreSQL | 16.16(EDB の Windows 用バイナリ zip から bin/lib/share だけ) | CI と手元で 16 を確かめてきた。サポートは 2028-11 まで。EDB のインストーラーを使わず、こちらで初期化する |
| DB の起動 | Windows サービス `ppos-postgresql`(自動起動、NetworkService、失敗したら再起動)。127.0.0.1:**55432** だけで待ち受ける | PC の起動で上がる。別の PostgreSQL(5432)とぶつからない |
| ローカルサーバーの起動 | ログオン時に起動(全員のスタートアップの「ProcessPlanningOS サーバー」)。デスクトップとスタートメニューの「ProcessPlanningOS を開く」は、止まっていれば起動してから Edge で `http://127.0.0.1:8765/` を開く | サービス化の部品(WinSW など)を足さずに済む。1台1人の運用に合う |
| DB ユーザー | `db/roles.sql` で `ppos_migrator`(マイグレーション)と `ppos_app`(実行時)。パスワードはインストール時にその PC で乱数で作る | リポジトリにパスワードを置かない(_common.md 13) |
| 記録の場所 | `C:\ProgramData\ProcessPlanningOS`(`pgdata` = DB、`config`、`logs`) | プログラムの場所と分け、アンインストールで消さない |
| VC++ ランタイム | 入っていなければ Microsoft の再頒布可能パッケージを入れる(同梱) | PostgreSQL が使う。エンジンは静的リンクなので要らない |

## 入るもの

```
C:\Program Files\ProcessPlanningOS\        プログラム(アンインストールで消える)
  python\         埋め込み版 Python 3.12 + site-packages(ppos_app, psycopg, ppos_setup)
  pgsql\          PostgreSQL 16 の bin / lib / share
  engine\ppos-engine.exe
  ui\             index.html, styles.css, dist\
  db\migrations\*.up.sql, db\roles.sql   (dev_seed.sql と down は入れない)
C:\ProgramData\ProcessPlanningOS\          データ(アンインストールしても残る)
  pgdata\         PostgreSQL のデータ = すべての記録。管理者と PostgreSQL のサービスだけが読める
  config\ppos.ini     ポート(8765, 55432)とアプリ用ユーザーの接続情報
  config\admin.ini    管理ユーザー(postgres, ppos_migrator)のパスワード。管理者だけが読める。消さないこと
  logs\install.log, uninstall.log, server.log
```

## インストールで行うこと(`python -m ppos_setup install`、何度流しても同じ結果)

1. `ppos-engine version` が動くか確かめる
2. パスワードを作る(`config` があれば使い回す)。データがあるのに `admin.ini` がなければ止める
3. `pgdata` がなければ `initdb`(UTF8、照合順序 C、scram-sha-256)。`postgresql.conf` の末尾に 127.0.0.1:55432 などを書く
4. アクセス権(icacls、SID で指定するので日本語版でも同じ)
5. サービスを登録して起動(上書きインストールでは登録し直す)
6. `db/roles.sql` で DB とユーザーを作り、パスワードを設定する(途中で止まっていたら作り直す)
7. `migrate`(`ppos_app.db.migrate_up`、ppos_migrator で)、`ppos_app` で接続できるか確かめる

上書きインストールは、ファイルを置き換える前に、動いているローカルサーバーと DB を止める。

## アンインストール

ローカルサーバーと DB のサービスを止め、サービスの登録とプログラムを消す。**`C:\ProgramData\ProcessPlanningOS` は消さない**。
入れ直すと、同じデータと設定をそのまま使う。記録まで消すときは、アンインストール後にこのフォルダを手で消す。

## 組み立てる(Windows、ネットにつながる PC か CI)

```powershell
cmake -S engine -B engine/build; cmake --build engine/build --config Release
cd ui; npm ci; npm run build; cd ..
python installer/build.py --strict     # Python 3.12 x64 と Inno Setup 6 が要る
# → installer/build/out/ProcessPlanningOS-Setup-0.1.0.exe
```

`versions.json` の Python と PostgreSQL は sha256 で照合する。VC++ ランタイムは Microsoft の署名で確かめる。
CI の `installer` ジョブ(windows-latest)が毎回組み立て、`ci/smoke.ps1` で
新規インストール → サービスとローカルサーバー → 記録を1件 → 上書きインストール → アンインストール(データが残る)→ 入れ直して記録が見える、を確かめ、
exe を成果物(ProcessPlanningOS-Setup)として残す。`ppos_setup` の手順は `tests/`(Linux、pg_ctl で起動)でも確かめる。

## Windows の実機で確かめる(オーナー)

CI(windows-latest = Windows Server、英語版、管理者)で通しの確認はしているが、次は実機でしか分からない。所要 15 分ほど。

1. PR の CI の「installer (Windows …)」の成果物 **ProcessPlanningOS-Setup** をダウンロードし、zip から exe を取り出して USB などで現場の PC に移す
2. **ネットを切った状態で** exe を開く。「Windows によって PC が保護されました」が出たら「詳細情報」→「実行」(署名なしのため)
3. 管理者の確認に「はい」→ 日本語の画面で「次へ」→「インストール」。最後の画面で「ProcessPlanningOS を開く」に印を付けて「完了」
   - 確かめる: 2〜3 分で終わり、エラーの画面が出ない。Edge で計画の画面が開き「接続しました」が出る
4. 計画を1つ作り、手直しを1回して確定する(記録が残るか)
5. **PC を再起動**してログオンし、デスクトップの「ProcessPlanningOS」を開く
   - 確かめる: 待たずに画面が開き、4 の計画が残っている(DB とローカルサーバーが自動で起動している)
6. 「設定」→「アプリ」から ProcessPlanningOS をアンインストールし、もう一度 exe でインストールする
   - 確かめる: 4 の計画がそのまま見える(記録が消えていない)
7. うまくいかなかったら `C:\ProgramData\ProcessPlanningOS\logs\` の中身と、画面の写真を送る

## 困ったとき

| 症状 | 見るところ |
|---|---|
| インストールの最後に「データベースの準備に失敗しました」 | `C:\ProgramData\ProcessPlanningOS\logs\install.log`。直してからインストーラーをもう一度流せばよい(記録は消えない) |
| 画面が開かない | `logs\server.log`。`"C:\Program Files\ProcessPlanningOS\python\python.exe" -m ppos_setup status` |
| DB が起動しない | サービス `ppos-postgresql` の状態、`pgdata\log\`(管理者で開く) |

## 受け渡し票(各担当が記入し、毎リリース更新する)

組織・指示系統 第4節の票。各担当は自分の成果物の行を PR で更新する。

| 項目 | engine | app | ui | db |
|---|---|---|---|---|
| 成果物名と版(タグ) | ppos-engine 0.2.0 | ppos-app 0.2.0 | ppos-ui 0.3.0 | schema 0004 |
| ビルドのコマンドと出力先 | `cmake -S engine -B engine/build && cmake --build engine/build --config Release` → `engine/build/(Release/)ppos-engine(.exe)` | `installer/build.py` が `pip wheel app` で wheel にし、同梱の Python に入れる | `cd ui && npm ci && npm run build` → `ui/dist/` | `db/migrations/*.up.sql` を番号順 |
| 実行時の依存 | なし(静的リンク) | Python 3.12(埋め込み版 3.12.10 を同梱)、psycopg[binary] 3.2.3 | ブラウザ(Edge) | PostgreSQL 16.16(同梱、127.0.0.1:55432) |
| 設定項目と既定値 | なし(すべて標準入力の JSON) | ポート 8765、DB 接続先(インストーラーが `config\ppos.ini` に書き、ランチャーが渡す) | なし | アプリ用ユーザーとマイグレーション用ユーザーを分ける |
| DB の初期データ | — | — | — | 0001 の設定の初期値、0002 の祝日。`db/seed/dev_seed.sql` は配布物に入れない |
| 動作確認の手順 | `ppos-engine version` | `GET /api/v1/health` | 画面に「接続しました」 | `tools/db_check.sh` |
