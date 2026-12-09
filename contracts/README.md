# contracts — 担当間の契約

担当どうしは、ここに置いた契約だけを介してつながる(組織・指示系統 第4節、契約先行)。
提供する側が案を書き、使う側が確認し、マネージャーが承認してから両者が並行して実装する。

| 契約 | 場所 | 提供する側 → 使う側 | 版 | 状態 |
|---|---|---|---|---|
| エンジン API(E1→E2 のロット形式を含む) | [engine/](engine/README.md) | エンジン担当 → アプリ層担当 | 0.4.0 | 案(12/9 承認予定)。0.3.0: 再計算で固定する湯入れ(fixed_pours)。0.4.0: 確定した部品だけ固定して埋め直す(refill) |
| アプリ API | [app-api/openapi.yaml](app-api/openapi.yaml) | アプリ層担当 → UI担当 | 0.4.0 | 案(12/9 承認予定)。0.2.1: 未割付の部品をドラッグで入れる(後方互換)。0.3.0: 再計算(replan)、湯入れの鍵。0.4.0: 受注・部品ごとの確定 |
| スキーマ | [../db/schema.md](../db/schema.md)、[../db/migrations/](../db/migrations/) | DB管理担当 → アプリ層担当 | 0005 | 案(12/9 承認予定)。0004: 再計算の記録と鍵、固定稼働日数。0005: 受注・部品ごとの確定 |
| ダミーデータ | [../testdata/engine/](../testdata/engine/)(`tools/gen_dummy.py` が生成) | 共通 | — | 案 |

## 版の付け方

- 契約ごとに `MAJOR.MINOR.PATCH`。1.0.0 未満の間は、後方互換のない変更でマイナーを上げる。
- 版は契約の本文(エンジン: `common.schema.json` の `contract_version`、アプリ API: `info.version`)に書き、
  使う側のコード(`ppos_app.ENGINE_CONTRACT_VERSION` など)と [COMPATIBILITY.md](../COMPATIBILITY.md) を同じ PR で揃える。
- 後方互換のない変更は版を上げ、使う側のテスト結果を添えて提案する。廃止は1版前に予告する。

## 検査

`python3 tools/validate_contracts.py`(CI の contracts ジョブ)が、Schema と OpenAPI の正しさ、
例とダミーデータが Schema に合うこと、ID の一意・参照・数量の保存・湯入れの範囲などの約束を確かめる。
