# engine/tests

エンジンのテスト。外部のテスト枠組みは使わず、`test_main.cpp` の小さな枠組みで書く(ネットから取らない)。
入力は `testdata/engine/*.plan_request.json`(E1 と E2 で共通。`tools/gen_dummy.py` が生成)と `contracts/engine/examples/`。

```sh
cmake -S engine -B engine/build && cmake --build engine/build --config Release
ctest --test-dir engine/build -C Release --output-on-failure
```

| テスト | 確かめること |
|---|---|
| `unit_*` | JSON の読み書き、率の丸め、稼働日での遅れ日数、部分和、エラーの形、契約の例(`tiny.*`)と同じ結果 |
| `dataset_<名前>` | 各ダミーデータで plan を2回実行してバイト列が一致(`elapsed_ms` を除く)、不変条件 1〜3、枠が使える日の中、出力の並び順、目的関数が比較基準以下、`lots` → `schedule` が `plan` と同じ、`evaluate` で同じ評価と violations 0 件、60 秒以内 |
