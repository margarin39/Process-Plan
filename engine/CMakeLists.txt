cmake_minimum_required(VERSION 3.20)
project(ppos_engine VERSION 0.3.0 LANGUAGES CXX)

set(CMAKE_CXX_STANDARD 17)
set(CMAKE_CXX_STANDARD_REQUIRED ON)
set(CMAKE_CXX_EXTENSIONS OFF)
if(NOT CMAKE_BUILD_TYPE AND NOT CMAKE_CONFIGURATION_TYPES)
  set(CMAKE_BUILD_TYPE Release)
endif()

# 外部ライブラリはネットから取らない(_common.md 14)。必要になったら third_party/ に同梱する。
if(MSVC)
  add_compile_options(/W4 /utf-8)
  # 配布先に VC++ ランタイムを要求しないよう静的リンクする
  set(CMAKE_MSVC_RUNTIME_LIBRARY "MultiThreaded$<$<CONFIG:Debug>:Debug>")
else()
  add_compile_options(-Wall -Wextra -Wpedantic)
  # GCC 13 の -Wdangling-reference は、引数に一時の文字列を渡して入力の JSON の中身への参照を返す関数を誤検知する
  include(CheckCXXCompilerFlag)
  check_cxx_compiler_flag(-Wno-dangling-reference PPOS_HAS_NO_DANGLING_REFERENCE)
  if(PPOS_HAS_NO_DANGLING_REFERENCE)
    add_compile_options(-Wno-dangling-reference)
  endif()
endif()

# 共有(E1・E2): 契約の定数、JSON、入力の読み取り
add_library(ppos_common STATIC common/src/json.cpp common/src/model.cpp)
target_include_directories(ppos_common PUBLIC common/include)
target_compile_definitions(ppos_common PUBLIC PPOS_ENGINE_VERSION="${PROJECT_VERSION}")

# E1 ロット編成
add_library(ppos_e1 STATIC e1_lots/src/lots.cpp)
target_include_directories(ppos_e1 PUBLIC e1_lots/include)
target_link_libraries(ppos_e1 PUBLIC ppos_common)

# E2 工程スケジューリングと評価
add_library(ppos_e2 STATIC e2_schedule/src/evaluate.cpp e2_schedule/src/search.cpp)
target_include_directories(ppos_e2 PUBLIC e2_schedule/include)
target_link_libraries(ppos_e2 PUBLIC ppos_e1)

# 入口
add_library(ppos_cli STATIC cli/run.cpp)
target_include_directories(ppos_cli PUBLIC cli)
target_link_libraries(ppos_cli PUBLIC ppos_e2)

add_executable(ppos-engine cli/main.cpp)
target_link_libraries(ppos-engine PRIVATE ppos_cli)

enable_testing()
add_test(NAME version COMMAND ppos-engine version)
set_tests_properties(version PROPERTIES PASS_REGULAR_EXPRESSION "\"contract_version\":\"0.4.0\"")
add_test(NAME unknown_command COMMAND ppos-engine no-such-command)
set_tests_properties(unknown_command PROPERTIES WILL_FAIL TRUE)

add_subdirectory(tests)
