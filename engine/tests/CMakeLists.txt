# エンジンのテスト。枠組みは自前の小さなもの(外部ライブラリを取らない: _common.md 14)。
add_executable(ppos-engine-tests test_main.cpp)
target_link_libraries(ppos-engine-tests PRIVATE ppos_cli)
get_filename_component(PPOS_REPO_ROOT "${CMAKE_CURRENT_SOURCE_DIR}/../.." ABSOLUTE)
target_compile_definitions(ppos-engine-tests PRIVATE PPOS_REPO_ROOT="${PPOS_REPO_ROOT}")

foreach(t json rate late_days best_fill errors example_tiny example_out_of_range evaluate_violations example_replan replan_large
          example_refill refill_cannot_fill refill_large)
  add_test(NAME unit_${t} COMMAND ppos-engine-tests unit ${t})
endforeach()

# testdata/engine/ の全パターン: 不変条件、決定性(2回実行して一致)、比較基準以下、lots→schedule と plan の一致
file(GLOB PPOS_DATASETS RELATIVE "${PPOS_REPO_ROOT}/testdata/engine" "${PPOS_REPO_ROOT}/testdata/engine/*.plan_request.json")
foreach(f ${PPOS_DATASETS})
  string(REPLACE ".plan_request.json" "" name "${f}")
  add_test(NAME dataset_${name} COMMAND ppos-engine-tests dataset ${name})
  # 性能の目標は 60 秒以内(2回実行と結合の確認を含むので余裕を持たせる)
  set_tests_properties(dataset_${name} PROPERTIES TIMEOUT 600)
endforeach()

# 性能: 推奨する既定値(max_iterations = 10,000,000)で v1.0 の上限(limit)が 60 秒以内
add_test(NAME perf_limit COMMAND ppos-engine-tests perf limit)
set_tests_properties(perf_limit PROPERTIES TIMEOUT 600)
