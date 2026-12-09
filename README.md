# ProcessPlanningOS

小規模なアルミ鋳物工場向けの、工程スケジュール自動作成ツール。経験のある従業員が毎回 2〜3 時間かけている
「湯入れ(1回 120kg、余り 3% 以内)に部品を組み合わせ、日に割り付ける」作業を短時間にする。

- **v1.0(2026-12-31 リリース、12-18 機能凍結)** はプロトタイプで、v2.0 に向けたデータ収集が目的
  (入力・計画・手直し・採用した計画を記録して CSV で出す)。現場での実使用は v2.0 から。
- Windows PC 1台、ネット接続なしで完結する。PC の中にローカルサーバー(127.0.0.1)と PostgreSQL を立てる。
- 設計と運用ルール: Claude Doc「ProcessPlanningOS 組織・指示系統」。共通ルールは [_common.md](_common.md)。

## 構成

```
UI (TypeScript, ブラウザ) ──アプリ API──▶ アプリ層 (Python ローカルサーバー) ──エンジン API(JSON, stdin/stdout)──▶ エンジン (C++)
                                              │
                                              └──▶ DB (PostgreSQL)
```

エンジンは DB と UI を知らない。アプリ層だけが両者をつなぐ。

## ディレクトリ構成と持ち場

各担当は自分の持ち場だけを編集する(_common.md 2)。共有の場所の変更はマネージャーの指示書を経てから。

| ディレクトリ | 内容 | 持ち場 |
|---|---|---|
| `engine/e1_lots/` | E1 ロット編成 | エンジン開発担当 E1 |
| `engine/e2_schedule/` | E2 工程スケジューリングと評価 | エンジン開発担当 E2 |
| `engine/common/`, `engine/cli/`, `engine/CMakeLists.txt` | 契約の定数、`ppos-engine` の入口 | E1・E2 共有(マネージャー承認) |
| `engine/tests/` | エンジンのテスト | E1・E2 |
| `app/` | アプリケーション層(ユースケース、API、DB アクセス) | アプリ層担当 |
| `ui/` | 画面 | UI担当 |
| `db/` | マイグレーション、スキーマ定義書、開発用 seed | DB管理担当 |
| `installer/` | Windows 向けインストーラー、受け渡し票 | Installer+exe開発担当 |
| `contracts/` | 担当間の契約(エンジン API、アプリ API) | 提供する側が案、マネージャーが承認 |
| `testdata/`, `tools/` | 共通のダミーデータと検査スクリプト | マネージャー(変更は依頼で) |
| `.github/`, `_common.md`, `COMPATIBILITY.md`, `README.md` | CI、共通ルール、互換表 | マネージャー(互換表は全員が更新) |

## 契約

[contracts/README.md](contracts/README.md) を見る。エンジン API は v0.4.0(案、受注・部品ごとの確定を追加)、アプリ API は v0.4.0(案、受注・部品ごとの確定を追加)、スキーマは 0005。

## 手元での確認

```sh
pip install -r tools/requirements.txt
python3 tools/validate_contracts.py          # 契約とダミーデータ
python3 tools/gen_dummy.py --check           # ダミーデータが生成物と一致するか
cmake -S engine -B engine/build && cmake --build engine/build && ctest --test-dir engine/build
(cd app && python3 -m pytest)
(cd ui && npm ci && npm run typecheck)
PGHOST=localhost PGUSER=postgres tools/db_check.sh   # PostgreSQL が要る
```

## CI

`.github/workflows/ci.yml`。PR と main への push で、contracts / engine(Ubuntu と Windows)/ app / ui / db の各ジョブが動く。

## ブランチとマージ

作業はブランチで行い PR で出す。main への直接 push はしない。マージとタグの push はオーナーが行う。
