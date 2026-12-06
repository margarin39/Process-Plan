// ppos-engine: JSON を標準入力で受け取り、標準出力で返すコマンドラインプログラム。
// 骨組みのみ。各コマンドの本体は E1(lots)・E2(schedule, evaluate, plan)が実装する。
// 標準出力には契約どおりの JSON だけを書く。ログは標準エラーへ。
#include <iostream>
#include <iterator>
#include <string>

#include "ppos/contract.hpp"

namespace {

void print_error(const std::string& code, const std::string& message) {
    // request_id は入力を読むまで分からないので null。本実装では入力から取り出す。
    std::cout << "{\"contract_version\":\"" << ppos::kContractVersion
              << "\",\"request_id\":null,\"status\":\"error\",\"error\":{\"code\":\"" << code
              << "\",\"message\":\"" << message << "\"}}\n";
}

int usage() {
    std::cerr << "usage: ppos-engine <version|lots|schedule|evaluate|plan> < input.json > output.json\n";
    return static_cast<int>(ppos::ExitCode::InputError);
}

}  // namespace

int main(int argc, char** argv) {
    if (argc != 2) {
        return usage();
    }
    const std::string command = argv[1];

    if (command == "version") {
        std::cout << "{\"name\":\"ppos-engine\",\"version\":\"" << PPOS_ENGINE_VERSION
                  << "\",\"contract_version\":\"" << ppos::kContractVersion << "\"}\n";
        return static_cast<int>(ppos::ExitCode::Ok);
    }

    if (command == "lots" || command == "schedule" || command == "evaluate" || command == "plan") {
        // 入力は読み捨てる(パイプを詰まらせないため)
        const std::string input((std::istreambuf_iterator<char>(std::cin)), std::istreambuf_iterator<char>());
        (void)input;
        print_error("NOT_IMPLEMENTED", command + " is not implemented yet");
        return static_cast<int>(ppos::ExitCode::InternalError);
    }

    print_error("UNKNOWN_COMMAND", "unknown command: " + command);
    return usage();
}
