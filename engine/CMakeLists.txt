cmake_minimum_required(VERSION 3.20)
project(ppos_engine VERSION 0.0.1 LANGUAGES CXX)

set(CMAKE_CXX_STANDARD 17)
set(CMAKE_CXX_STANDARD_REQUIRED ON)
set(CMAKE_CXX_EXTENSIONS OFF)

# 外部ライブラリはネットから取らない(_common.md 14)。必要になったら third_party/ に同梱する。
if(MSVC)
  add_compile_options(/W4 /utf-8)
  # 配布先に VC++ ランタイムを要求しないよう静的リンクする
  set(CMAKE_MSVC_RUNTIME_LIBRARY "MultiThreaded$<$<CONFIG:Debug>:Debug>")
else()
  add_compile_options(-Wall -Wextra -Wpedantic)
endif()

add_library(ppos_common INTERFACE)
target_include_directories(ppos_common INTERFACE common/include)
target_compile_definitions(ppos_common INTERFACE PPOS_ENGINE_VERSION="${PROJECT_VERSION}")

add_executable(ppos-engine cli/main.cpp)
target_link_libraries(ppos-engine PRIVATE ppos_common)

enable_testing()
add_test(NAME version COMMAND ppos-engine version)
set_tests_properties(version PROPERTIES PASS_REGULAR_EXPRESSION "\"contract_version\":\"0.1.0\"")
add_test(NAME unknown_command COMMAND ppos-engine no-such-command)
set_tests_properties(unknown_command PROPERTIES WILL_FAIL TRUE)
