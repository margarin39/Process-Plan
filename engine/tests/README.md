# engine/tests

エンジンの単体テスト・決定性テスト・性能テストを置く。入力は `testdata/engine/*.plan_request.json`
(E1 と E2 で共通。`tools/gen_dummy.py` が生成)。テストの枠組み(GoogleTest など)は E1/E2 が提案し、
ネットから取らずに `third_party/` へ同梱する。
