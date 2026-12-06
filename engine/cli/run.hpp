// ppos-engine の入口(コマンドの振り分け)。テストからも同じ関数を呼ぶ。
#pragma once

#include <string>

namespace ppos {

struct CommandResult {
    int exit_code = 0;
    std::string output;  // 標準出力に書く JSON(末尾に改行)
};

// command と標準入力の中身から、標準出力と終了コードを作る。
// stats.elapsed_ms はここで入れる(決定性の比較ではこの値だけを除く)。
CommandResult run_command(const std::string& command, const std::string& input);

}  // namespace ppos
